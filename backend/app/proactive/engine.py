"""AI cognition engine: context → LLM → validated, traceable suggestions → reminders.

Failure of the provider never affects records or deterministic reminders: the run
is marked failed, the job stays resumable and the API keeps serving.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, ValidationError

from ..ids import new_id
from ..schemas import ReminderAction, ReminderCreate
from ..timeutil import day_bounds_utc, iso, now_utc, today_local
from .context import AnalysisContext, ContextBuilder
from .prompts import build_user_prompt, render_system_prompt
from .provider import LLMProvider, ProviderError, build_provider

if TYPE_CHECKING:  # pragma: no cover
    from ..context import AppContext

log = logging.getLogger("lumora.ai")


class AIDisabled(Exception):
    pass


class BudgetExceeded(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Candidate(BaseModel):
    type: Literal[
        "historical_recall", "goal_followup", "connection", "practice_followup", "weekly_review"
    ]
    title: str = Field(min_length=2, max_length=80)
    reason: str = Field(min_length=4, max_length=600)
    source_ids: list[str] = Field(min_length=1, max_length=8)
    priority: Literal["low", "medium", "high"] = "medium"
    suggested_action: str = Field(default="", max_length=300)
    suggested_delivery: Literal["reminder_center", "weekly_review"] = "reminder_center"
    requires_confirmation: bool = True


@dataclass
class RunSummary:
    run_id: str
    status: str
    model: str
    suggestions: list[dict[str, Any]]
    rejected: dict[str, int]
    usage: dict[str, int]
    duration_ms: int
    context_chars: int


def _dedupe_key(candidate: Candidate, source_ids: list[str]) -> str:
    raw = f"{candidate.type}|{'|'.join(sorted(source_ids))}|{candidate.title.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _extract_json(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no json object in provider output")
    return json.loads(text[start : end + 1])


class AIEngine:
    def __init__(self, ctx: "AppContext", provider: LLMProvider | None = None):
        self.ctx = ctx
        self.db = ctx.db
        self.settings = ctx.settings
        self.provider = provider if provider is not None else build_provider(ctx.settings)
        self.context_builder = ContextBuilder(ctx)

    # -- budget ------------------------------------------------------------
    def usage_today(self) -> dict[str, int]:
        start, end = day_bounds_utc(today_local(self.settings.timezone), self.settings.timezone)
        row = self.db.query_one(
            "SELECT count(*) AS calls, COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS tokens "
            "FROM ai_runs WHERE started_at >= ? AND started_at < ?",
            (iso(start), iso(end)),
        ) or {"calls": 0, "tokens": 0}
        return {"calls": int(row["calls"] or 0), "tokens": int(row["tokens"] or 0)}

    def enabled(self) -> bool:
        return self.provider is not None and self.settings.ai_enabled

    # -- main entry --------------------------------------------------------
    async def analyze(
        self, trigger: str = "manual", focus: str | None = None, dry_run: bool = False
    ) -> RunSummary:
        if not self.enabled() or self.provider is None:
            raise AIDisabled("AI provider is not configured")
        usage_before = self.usage_today()
        if usage_before["calls"] >= self.settings.ai_daily_call_limit:
            raise BudgetExceeded("daily_call_limit")
        if usage_before["tokens"] >= self.settings.ai_daily_token_budget:
            raise BudgetExceeded("daily_token_budget")

        started = time.monotonic()
        analysis = self.context_builder.build(focus=focus)
        rendered = analysis.render()
        run_id = new_id("run")
        model = getattr(self.provider, "model", getattr(self.provider, "name", "unknown"))

        if not dry_run:
            self.db.execute(
                "INSERT INTO ai_runs(id, started_at, status, trigger, model, context_hash) "
                "VALUES (?, ?, 'running', ?, ?, ?)",
                (run_id, iso(now_utc()), trigger[:32], str(model), analysis.hash()),
            )

        try:
            result = await asyncio.wait_for(
                self.provider.complete(
                    render_system_prompt(self.settings.ai_max_suggestions),
                    build_user_prompt(rendered, self.settings.ai_max_suggestions, focus),
                ),
                timeout=self.settings.ai_timeout_seconds + 5,
            )
        except (ProviderError, asyncio.TimeoutError) as exc:
            message = getattr(exc, "code", None) or type(exc).__name__
            if not dry_run:
                self.db.execute(
                    "UPDATE ai_runs SET finished_at = ?, status = 'error', error = ? WHERE id = ?",
                    (iso(now_utc()), message[:200], run_id),
                )
            raise ProviderError(f"AI analysis failed: {message}", str(message)) from exc

        rejected = {"invalid": 0, "no_source": 0, "duplicate": 0, "muted": 0, "capped": 0}
        suggestions: list[dict[str, Any]] = []
        try:
            payload = _extract_json(result.text)
            raw_items = payload.get("suggestions") or []
            if not isinstance(raw_items, list):
                raw_items = []
        except (ValueError, json.JSONDecodeError):
            raw_items = []
            rejected["invalid"] += 1

        allowed = analysis.allowed_ids()
        for item in raw_items[: self.settings.ai_max_suggestions * 3]:
            try:
                candidate = Candidate.model_validate(item)
            except ValidationError:
                rejected["invalid"] += 1
                continue
            source_ids = [sid for sid in candidate.source_ids if sid in allowed]
            if not source_ids:
                rejected["no_source"] += 1
                continue
            key = _dedupe_key(candidate, source_ids)
            if self._is_muted(key):
                rejected["muted"] += 1
                continue
            if self._recently_suggested(key):
                rejected["duplicate"] += 1
                continue
            if len(suggestions) >= self.settings.ai_max_suggestions:
                rejected["capped"] += 1
                continue

            out = {
                "type": candidate.type,
                "title": candidate.title.strip(),
                "reason": candidate.reason.strip(),
                "source_ids": source_ids,
                "priority": candidate.priority,
                "suggested_action": candidate.suggested_action.strip(),
                "suggested_delivery": candidate.suggested_delivery,
                "requires_confirmation": candidate.requires_confirmation,
                "dedupe_key": key,
            }
            if not dry_run:
                out.update(self._persist_suggestion(run_id, out, analysis, trigger))
            suggestions.append(out)

        if not dry_run:
            self.db.execute(
                "UPDATE ai_runs SET finished_at = ?, status = 'ok', prompt_tokens = ?, "
                "completion_tokens = ?, suggestion_count = ? WHERE id = ?",
                (
                    iso(now_utc()),
                    result.prompt_tokens,
                    result.completion_tokens,
                    len(suggestions),
                    run_id,
                ),
            )
        duration_ms = int((time.monotonic() - started) * 1000)
        return RunSummary(
            run_id=run_id,
            status="completed",
            model=result.model,
            suggestions=[self._public_suggestion(item) for item in suggestions],
            rejected=rejected,
            usage={
                "prompt_tokens": result.prompt_tokens,
                "completion_tokens": result.completion_tokens,
                "calls_today": usage_before["calls"] + 1,
                "tokens_today": usage_before["tokens"] + result.total_tokens,
            },
            duration_ms=duration_ms,
            context_chars=len(rendered),
        )

    async def review_draft(self, analysis: AnalysisContext, period_label: str) -> tuple[str, dict[str, int]]:
        if not self.enabled() or self.provider is None:
            raise AIDisabled("AI provider is not configured")
        from .prompts import REVIEW_SYSTEM_PROMPT, build_review_prompt

        result = await asyncio.wait_for(
            self.provider.complete(
                REVIEW_SYSTEM_PROMPT,
                build_review_prompt(analysis.render(), period_label),
                json_mode=False,
            ),
            timeout=self.settings.ai_timeout_seconds + 5,
        )
        return result.text.strip(), {
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
        }

    # -- persistence -------------------------------------------------------
    def _persist_suggestion(
        self,
        run_id: str,
        suggestion: dict[str, Any],
        analysis: AnalysisContext,
        trigger: str,
    ) -> dict[str, Any]:
        reminder_id: str | None = None
        if suggestion["suggested_delivery"] == "reminder_center":
            payload = ReminderCreate(
                title=suggestion["title"][:200],
                body=suggestion["suggested_action"][:2000],
                due_at=now_utc(),
                priority=suggestion["priority"],
                source_ids=suggestion["source_ids"],
            )
            reminder, created = self.ctx.reminders.create(
                payload,
                actor="ai",
                kind="ai",
                dedupe_key=f"ai:{suggestion['dedupe_key']}",
                reason=suggestion["reason"],
                source_ids=suggestion["source_ids"],
                requires_confirmation=suggestion["requires_confirmation"],
                meta={
                    "type": suggestion["type"],
                    "run_id": run_id,
                    "trigger": trigger,
                    "goal_ids": sorted(
                        {
                            record.get("goal_id")
                            for record in analysis._all_records()
                            if record["id"] in suggestion["source_ids"] and record.get("goal_id")
                        }
                    ),
                },
            )
            reminder_id = reminder["id"]

        sug_id = new_id("suggestion")
        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO ai_suggestions(id, run_id, type, title, reason, source_ids, priority, "
                "suggested_action, suggested_delivery, requires_confirmation, status, dedupe_key, "
                "created_at, reminder_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'proposed', ?, ?, ?)",
                (
                    sug_id,
                    run_id,
                    suggestion["type"],
                    suggestion["title"],
                    suggestion["reason"],
                    json.dumps(suggestion["source_ids"], ensure_ascii=False),
                    suggestion["priority"],
                    suggestion["suggested_action"],
                    suggestion["suggested_delivery"],
                    1 if suggestion["requires_confirmation"] else 0,
                    suggestion["dedupe_key"],
                    iso(now_utc()),
                    reminder_id,
                ),
            )
        suggestion["id"] = sug_id
        suggestion["run_id"] = run_id
        suggestion["status"] = "proposed"
        suggestion["reminder_id"] = reminder_id
        return suggestion

    # -- lookups -----------------------------------------------------------
    def _is_muted(self, dedupe_key: str) -> bool:
        row = self.db.query_one(
            "SELECT 1 FROM settings WHERE key = ?", (f"muted:{dedupe_key}",)
        )
        return row is not None

    def _recently_suggested(self, dedupe_key: str) -> bool:
        from datetime import timedelta

        since = iso(now_utc() - timedelta(days=self.settings.ai_cooldown_days))
        row = self.db.query_one(
            "SELECT 1 FROM ai_suggestions WHERE dedupe_key = ? AND created_at >= ? "
            "AND status IN ('proposed','accepted')",
            (dedupe_key, since),
        )
        return row is not None

    def _public_suggestion(self, item: dict[str, Any]) -> dict[str, Any]:
        out = dict(item)
        out.pop("dedupe_key", None)
        out["sources"] = self._source_summaries(item.get("source_ids") or [])
        return out

    def _source_summaries(self, ids: list[str]) -> list[dict[str, Any]]:
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        rows = self.db.query(
            f"SELECT id, title, created_at, content FROM records WHERE id IN ({placeholders})",
            ids,
        )
        return [
            {
                "id": row["id"],
                "title": row["title"],
                "created_at": row["created_at"],
                "excerpt": (row["content"] or "")[:120],
            }
            for row in rows
        ]

    def list_suggestions(self, *, status: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        clauses = ""
        params: list[Any] = []
        if status:
            clauses = "WHERE status = ?"
            params.append(status)
        rows = self.db.query(
            f"SELECT * FROM ai_suggestions {clauses} ORDER BY created_at DESC LIMIT ?",
            [*params, max(1, min(limit, 100))],
        )
        out = []
        for row in rows:
            item = dict(row)
            item["source_ids"] = json.loads(item.get("source_ids") or "[]")
            item["requires_confirmation"] = bool(item.get("requires_confirmation"))
            item["sources"] = self._source_summaries(item["source_ids"])
            out.append(item)
        return out

    def get_suggestion(self, suggestion_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM ai_suggestions WHERE id = ?", (suggestion_id,))
        if row is None:
            raise KeyError(suggestion_id)
        item = dict(row)
        item["source_ids"] = json.loads(item.get("source_ids") or "[]")
        item["requires_confirmation"] = bool(item.get("requires_confirmation"))
        item["sources"] = self._source_summaries(item["source_ids"])
        return item

    # -- feedback ----------------------------------------------------------
    def feedback(self, suggestion_id: str, signal: str, note: str, actor: str) -> dict[str, Any]:
        item = self.get_suggestion(suggestion_id)
        status_map = {
            "valuable": "accepted",
            "done": "accepted",
            "not_valuable": "rejected",
            "inaccurate": "rejected",
            "later": "proposed",
            "mute": "muted",
        }
        new_status = status_map.get(signal, item["status"])
        self.db.execute(
            "UPDATE ai_suggestions SET status = ?, feedback = ? WHERE id = ?",
            (new_status, signal, suggestion_id),
        )
        self.db.execute(
            "INSERT INTO ai_feedback(suggestion_id, reminder_id, signal, note, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (suggestion_id, item.get("reminder_id"), signal, note[:500], iso(now_utc())),
        )
        reminder_id = item.get("reminder_id")
        if reminder_id:
            try:
                if signal in ("not_valuable", "inaccurate", "mute"):
                    self.ctx.reminders.act(
                        reminder_id, ReminderAction(action="dismiss", feedback=signal), actor
                    )
                elif signal == "done":
                    self.ctx.reminders.act(
                        reminder_id, ReminderAction(action="done", feedback=signal), actor
                    )
                elif signal == "later":
                    from datetime import timedelta

                    self.ctx.reminders.act(
                        reminder_id,
                        ReminderAction(
                            action="snooze",
                            snooze_until=now_utc() + timedelta(days=1),
                            feedback=signal,
                        ),
                        actor,
                    )
                else:
                    self.db.execute(
                        "UPDATE reminders SET feedback = ? WHERE id = ?", (signal, reminder_id)
                    )
            except Exception:  # pragma: no cover - reminder may already be resolved
                log.warning("failed to sync reminder feedback for %s", suggestion_id)
        return self.get_suggestion(suggestion_id)
