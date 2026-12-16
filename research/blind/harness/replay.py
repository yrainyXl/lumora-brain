"""Replay a case's stimulus against a fresh backend with a fixed clock.

Only :class:`~harness.cases.Stimulus` comes in; expectations never do.  The
backend runs in-process behind its real HTTP API (FastAPI ``TestClient``), so
background tasks fire exactly as they do after ``POST /records``.  The
production APScheduler is off; instead the harness fires the same jobs it
would have fired:

* ``daily_plan`` at 06:00 every local day,
* ``plan_catchup`` and ``rule_scan`` at the last 30-minute boundary before
  each step, and once right after a downtime window ends (the restart catch-up),

skipping anything that falls inside a ``downtime`` window.  Intermediate
30-minute ticks on quiet days are omitted: ``ensure_daily_plan`` is idempotent
within a day, so they cannot change what the next step sees.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import time as walltime
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.proactive.rules import RuleEngine

from .cases import Step, Stimulus
from .clock import FixedClock
from .meter import Meter, Metering

TZ = ZoneInfo("Asia/Shanghai")
TODAY = "/api/v1/reminders?status=pending&today=true&include_done=true"
KEEP_FIELDS = ("id", "kind", "title", "status", "due_at", "resolved_at", "source_ids", "goal_id")


@dataclass
class ModelConfig:
    mode: str = "rules"  # rules: no model; live: OpenAI-compatible endpoint from LAB_*
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    max_calls: int = 0

    @classmethod
    def from_env(cls, mode: str, max_calls: int) -> "ModelConfig":
        if mode == "rules":
            return cls()
        if mode != "live":
            raise ValueError(f"unknown mode {mode!r}")
        missing = [name for name in ("LAB_BASE_URL", "LAB_API_KEY", "LAB_MODEL") if not os.environ.get(name)]
        if missing:
            raise SystemExit(f"live mode needs {', '.join(missing)}")
        if max_calls <= 0:
            raise SystemExit("live mode needs --max-calls > 0")
        return cls(
            mode="live",
            base_url=os.environ["LAB_BASE_URL"],
            api_key=os.environ["LAB_API_KEY"],
            model=os.environ["LAB_MODEL"],
            max_calls=max_calls,
        )


@dataclass
class Observation:
    check: str
    at: str
    items: list[dict[str, Any]]
    latency_ms: float
    error: str = ""


@dataclass
class Trace:
    case_id: str
    mode: str
    observations: list[Observation] = field(default_factory=list)
    records: dict[str, str] = field(default_factory=dict)  # key -> record id
    goals: dict[str, str] = field(default_factory=dict)  # key -> goal id
    errors: list[str] = field(default_factory=list)
    ticks: int = 0
    usage: dict[str, Any] = field(default_factory=dict)


@contextmanager
def _clean_environment() -> Iterator[None]:
    """Keep the user's LUMORA_* variables out of the replayed backend."""
    saved = {key: os.environ.pop(key) for key in list(os.environ) if key.startswith("LUMORA_")}
    try:
        yield
    finally:
        os.environ.update(saved)


def build_settings(data_dir: Path, model: ModelConfig) -> Settings:
    live = model.mode == "live"
    with _clean_environment():
        return Settings(
            _env_file=None,
            data_dir=data_dir,
            backup_dir=str(data_dir / "backups"),
            read_token=secrets.token_hex(16),
            write_token=secrets.token_hex(16),
            scheduler_enabled=False,
            timezone="Asia/Shanghai",
            log_level="WARNING",
            # Decision layer under test.
            planner_enabled=True,
            classifier_enabled=live,
            classifier_base_url=model.base_url or "http://127.0.0.1:9/v1",
            classifier_api_key=model.api_key,
            classifier_model=model.model or "none",
            # Generic AI suggestions and push are out of scope.
            ai_enabled=False,
            apns_enabled=False,
            # The legacy fixed practice goals must not leak into blind cases.
            practice_start_date="",
            practice_end_date="",
            practice_goal_id="",
            action_delay_goal_id="",
        )


def _tick_times(current: datetime, target: datetime, downtime: list[tuple[datetime, datetime]]) -> list[datetime]:
    if target <= current:
        return []
    ticks: set[datetime] = set()
    local_current = current.astimezone(TZ)
    local_target = target.astimezone(TZ)
    day = local_current.date()
    while day <= local_target.date():
        six = datetime.combine(day, time(6, 0), tzinfo=TZ)
        if current < six <= target:
            ticks.add(six)
        day += timedelta(days=1)
    boundary = local_target.replace(minute=(local_target.minute // 30) * 30, second=0, microsecond=0)
    if current < boundary <= target:
        ticks.add(boundary)
    for _start, end in downtime:
        if current < end <= target:
            ticks.add(end)
    return sorted(t for t in ticks if not any(start <= t < end for start, end in downtime))


class Runner:
    def __init__(self, stimulus: Stimulus, model: ModelConfig, workdir: Path):
        self.stimulus = stimulus
        self.model = model
        self.data_dir = workdir / stimulus.case_id
        if self.data_dir.exists():
            shutil.rmtree(self.data_dir)
        self.settings = build_settings(self.data_dir, model)
        self.trace = Trace(case_id=stimulus.case_id, mode=model.mode)
        self.meter = Meter(max_calls=model.max_calls)
        self.clock = FixedClock(stimulus.steps[0].at - timedelta(minutes=1))
        self.downtime: list[tuple[datetime, datetime]] = []
        self.client: TestClient | None = None

    # -- app lifecycle ---------------------------------------------------
    def _start(self) -> None:
        app = create_app(self.settings)
        self.client = TestClient(app)
        self.client.__enter__()
        self.client.headers.update({"Authorization": f"Bearer {self.settings.write_token}"})
        self.ctx = app.state.ctx
        self.rules = RuleEngine(self.ctx)

    def _stop(self) -> None:
        if self.client is not None:
            self.client.__exit__(None, None, None)
            self.client = None

    # -- time ------------------------------------------------------------
    def _advance(self, target: datetime) -> None:
        for tick in _tick_times(self.clock.now, target, self.downtime):
            self.clock.set(tick)
            self.trace.ticks += 1
            for name, job in (("plan", self.ctx.planner.ensure_daily_plan), ("scan", self.rules.scan)):
                try:
                    self.client.portal.call(job)  # type: ignore[union-attr]
                except Exception as exc:  # the real scheduler logs and carries on
                    self.trace.errors.append(f"{tick.isoformat()} tick {name}: {type(exc).__name__}: {exc}")
        self.clock.set(target)

    # -- steps -----------------------------------------------------------
    def _call(self, method: str, url: str, step: Step, **kwargs) -> Any:
        response = self.client.request(method, url, **kwargs)  # type: ignore[union-attr]
        if response.status_code >= 400:
            self.trace.errors.append(
                f"{step.at.isoformat()} {step.op} {step.key}: HTTP {response.status_code} {response.text[:200]}"
            )
            return None
        return response.json() if response.content else {}

    def _today(self) -> tuple[list[dict[str, Any]], float, str]:
        started = walltime.perf_counter()
        response = self.client.get(TODAY)  # type: ignore[union-attr]
        latency = (walltime.perf_counter() - started) * 1000
        if response.status_code != 200:
            return [], latency, f"HTTP {response.status_code}"
        items = [{name: item.get(name) for name in KEEP_FIELDS} for item in response.json()]
        return items, latency, ""

    def _apply(self, step: Step) -> None:
        trace = self.trace
        if step.op == "goal":
            body = {"type": "project", "title": step.title, "next_action": step.next_action or ""}
            goal = self._call("POST", "/api/v1/goals", step, json=body)
            if goal:
                trace.goals[step.key] = goal["id"]
        elif step.op == "goal_update":
            body = {k: v for k, v in (("status", step.status), ("next_action", step.next_action)) if v is not None}
            self._call("PATCH", f"/api/v1/goals/{trace.goals[step.key]}", step, json=body)
        elif step.op == "record":
            body: dict[str, Any] = {"content": step.text, "source": "api"}
            if step.goal:
                body["goal_id"] = trace.goals[step.goal]
            record = self._call("POST", "/api/v1/records", step, json=body)
            if record:
                trace.records[step.key] = record["id"]
        elif step.op == "edit":
            self._call("PATCH", f"/api/v1/records/{trace.records[step.key]}", step, json={"content": step.text})
        elif step.op == "delete":
            self._call("DELETE", f"/api/v1/records/{trace.records[step.key]}", step)
        elif step.op == "act":
            items, _, _ = self._today()
            pattern = re.compile(step.match)
            hits = [i for i in items if i["status"] == "pending" and pattern.search(i["title"] or "")]
            if len(hits) != 1:
                trace.errors.append(f"{step.at.isoformat()} act {step.match!r}: {len(hits)} pending matches")
                return
            body = {"action": step.action}
            if step.action == "snooze":
                body["snooze_until"] = (step.at + timedelta(hours=2)).isoformat()
            self._call("POST", f"/api/v1/reminders/{hits[0]['id']}/action", step, json=body)
        elif step.op == "check":
            items, latency, error = self._today()
            trace.observations.append(
                Observation(check=step.key, at=step.at.isoformat(), items=items, latency_ms=round(latency, 1), error=error)
            )
        elif step.op == "restart":
            self._stop()
            self._start()
        elif step.op == "downtime":
            self.downtime.append((step.at, step.until))  # type: ignore[arg-type]
        elif step.op == "model":
            self.meter.down = step.state == "down"

    def run(self) -> Trace:
        with self.clock, Metering(self.meter):
            self._start()
            try:
                for step in self.stimulus.steps:
                    self._advance(step.at)
                    self._apply(step)
            finally:
                self._stop()
        self.trace.usage = {
            **self.meter.snapshot(),
            "ticks": self.trace.ticks,
            "storage_bytes": sum(p.stat().st_size for p in self.data_dir.rglob("*") if p.is_file()),
        }
        return self.trace


def replay(stimulus: Stimulus, model: ModelConfig, workdir: Path) -> Trace:
    return Runner(stimulus, model, workdir).run()
