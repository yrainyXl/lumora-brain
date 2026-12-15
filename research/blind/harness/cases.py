"""Case files: loading, validation, freezing and the stimulus/expectation split.

A case is a YAML file with a chronological list of ``steps`` (what the user
does and when the harness looks) and an ``expect`` map keyed by checkpoint.
:func:`split` separates them so that the replay side can only ever receive
:class:`Stimulus`; expectations reach the scorer after observations exist.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

TZ = ZoneInfo("Asia/Shanghai")
MANIFEST = "MANIFEST.sha256"

OPS = {"goal", "goal_update", "record", "edit", "delete", "act", "check", "restart", "downtime", "model"}
STATUSES = {"pending", "done", "any"}
ABSENT_KINDS = {"premature", "revived", "false_task", "duplicate", "false_done", "stale"}


class CaseError(ValueError):
    pass


@dataclass(frozen=True)
class Step:
    at: datetime
    op: str
    key: str = ""
    text: str = ""
    goal: str = ""
    title: str = ""
    next_action: str | None = None
    status: str | None = None
    match: str = ""
    action: str = ""
    until: datetime | None = None
    state: str = ""


@dataclass(frozen=True)
class Stimulus:
    """Everything the system under test may see. No expectations, notes or tags."""

    case_id: str
    steps: tuple[Step, ...]


@dataclass(frozen=True)
class Expectation:
    present: tuple[dict[str, Any], ...] = ()
    absent: tuple[dict[str, Any], ...] = ()
    why: str = ""


@dataclass(frozen=True)
class Case:
    id: str
    title: str
    tags: tuple[str, ...]
    path: Path
    stimulus: Stimulus
    expect: dict[str, Expectation] = field(default_factory=dict)


def parse_time(value: Any, where: str) -> datetime:
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).strip())
        except ValueError as exc:
            raise CaseError(f"{where}: bad time {value!r}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt


def _check_regex(pattern: str, where: str) -> None:
    if not pattern:
        raise CaseError(f"{where}: empty match")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise CaseError(f"{where}: bad regex {pattern!r}: {exc}") from exc


def load(path: Path) -> Case:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CaseError(f"{path.name}: not a mapping")
    case_id = str(data.get("id") or "")
    if not case_id:
        raise CaseError(f"{path.name}: missing id")
    raw_steps = data.get("steps") or []
    steps: list[Step] = []
    goal_keys: set[str] = set()
    record_keys: set[str] = set()
    check_keys: list[str] = []
    last: datetime | None = None
    for index, raw in enumerate(raw_steps):
        where = f"{case_id} step {index}"
        if not isinstance(raw, dict) or raw.get("op") not in OPS:
            raise CaseError(f"{where}: unknown op {raw!r}")
        at = parse_time(raw.get("at"), where)
        if last is not None and at < last:
            raise CaseError(f"{where}: steps must be chronological")
        last = at
        op = raw["op"]
        key = str(raw.get("key") or "")
        until = parse_time(raw["until"], where) if raw.get("until") is not None else None
        if op == "goal":
            if not key or not raw.get("title"):
                raise CaseError(f"{where}: goal needs key and title")
            goal_keys.add(key)
        elif op == "goal_update":
            if key not in goal_keys:
                raise CaseError(f"{where}: unknown goal {key!r}")
        elif op == "record":
            if not key or not raw.get("text") or key in record_keys:
                raise CaseError(f"{where}: record needs a new key and text")
            if raw.get("goal") and raw["goal"] not in goal_keys:
                raise CaseError(f"{where}: unknown goal {raw['goal']!r}")
            record_keys.add(key)
        elif op in ("edit", "delete"):
            if key not in record_keys:
                raise CaseError(f"{where}: unknown record {key!r}")
            if op == "edit" and not raw.get("text"):
                raise CaseError(f"{where}: edit needs text")
        elif op == "act":
            _check_regex(str(raw.get("match") or ""), where)
            if raw.get("action") not in ("done", "dismiss", "snooze"):
                raise CaseError(f"{where}: act needs action done|dismiss|snooze")
        elif op == "check":
            if not key or key in check_keys:
                raise CaseError(f"{where}: check needs a new key")
            check_keys.append(key)
        elif op == "downtime":
            if until is None or until <= at:
                raise CaseError(f"{where}: downtime needs a later until")
        elif op == "model":
            if raw.get("state") not in ("down", "up"):
                raise CaseError(f"{where}: model state is down|up")
        steps.append(
            Step(
                at=at,
                op=op,
                key=key,
                text=str(raw.get("text") or ""),
                goal=str(raw.get("goal") or ""),
                title=str(raw.get("title") or ""),
                next_action=raw.get("next_action"),
                status=raw.get("status"),
                match=str(raw.get("match") or ""),
                action=str(raw.get("action") or ""),
                until=until,
                state=str(raw.get("state") or ""),
            )
        )
    # Nothing may happen while the server is down.
    for i, step in enumerate(steps):
        if step.op == "downtime":
            for other in steps[i + 1 :]:
                if other.at < step.until:  # type: ignore[operator]
                    raise CaseError(f"{case_id}: {other.op} at {other.at} falls inside downtime")
    if not check_keys:
        raise CaseError(f"{case_id}: no checkpoints")

    raw_expect = data.get("expect") or {}
    if set(raw_expect) != set(check_keys):
        raise CaseError(f"{case_id}: expect keys {sorted(raw_expect)} != checks {check_keys}")
    expect: dict[str, Expectation] = {}
    for check, body in raw_expect.items():
        body = body or {}
        present = tuple(body.get("present") or ())
        absent = tuple(body.get("absent") or ())
        for item in present:
            where = f"{case_id} {check} present"
            _check_regex(str(item.get("match") or ""), where)
            if item.get("status", "pending") not in STATUSES - {"any"}:
                raise CaseError(f"{where}: status pending|done")
            unknown = set(item.get("sources") or ()) - record_keys
            if unknown:
                raise CaseError(f"{where}: unknown sources {sorted(unknown)}")
        for item in absent:
            where = f"{case_id} {check} absent"
            _check_regex(str(item.get("match") or ""), where)
            if item.get("kind") not in ABSENT_KINDS:
                raise CaseError(f"{where}: kind must be one of {sorted(ABSENT_KINDS)}")
            if item.get("status", "any") not in STATUSES:
                raise CaseError(f"{where}: status pending|done|any")
        if not present and not absent:
            raise CaseError(f"{case_id} {check}: empty expectation")
        expect[check] = Expectation(present=present, absent=absent, why=str(body.get("why") or ""))

    return Case(
        id=case_id,
        title=str(data.get("title") or ""),
        tags=tuple(data.get("tags") or ()),
        path=path,
        stimulus=Stimulus(case_id=case_id, steps=tuple(steps)),
        expect=expect,
    )


def load_dir(directory: Path, *, verify: bool = True) -> list[Case]:
    files = sorted(directory.glob("*.yaml"))
    if not files:
        raise CaseError(f"no cases in {directory}")
    if verify:
        verify_manifest(directory)
    cases = [load(path) for path in files]
    ids = [case.id for case in cases]
    if len(ids) != len(set(ids)):
        raise CaseError("duplicate case ids")
    return cases


def split(case: Case) -> tuple[Stimulus, dict[str, Expectation]]:
    return case.stimulus, case.expect


# -- freezing -------------------------------------------------------------
def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_manifest(directory: Path) -> Path:
    files = sorted(directory.glob("*.yaml"))
    for path in files:
        load(path)  # never freeze an invalid case
    lines = [f"{_digest(path)}  {path.name}" for path in files]
    target = directory / MANIFEST
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def verify_manifest(directory: Path) -> None:
    target = directory / MANIFEST
    if not target.exists():
        raise CaseError(f"{directory} is not frozen (no {MANIFEST})")
    frozen = {}
    for line in target.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(None, 1)
            frozen[name.strip()] = digest
    actual = {path.name: _digest(path) for path in directory.glob("*.yaml")}
    if frozen != actual:
        changed = sorted(
            name for name in set(frozen) | set(actual) if frozen.get(name) != actual.get(name)
        )
        raise CaseError(f"frozen cases changed: {changed}")
