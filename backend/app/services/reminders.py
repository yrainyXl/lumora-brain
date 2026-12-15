"""Reminder service: manual / rule / AI / review reminders with recurrence."""

from __future__ import annotations

import logging
import sqlite3
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from ..ids import new_id
from ..schemas import ReminderAction, ReminderCreate
from ..timeutil import iso, now_utc, parse_iso
from ..timeutil import day_bounds_utc, local_zone
from .base import (
    NotFound,
    ValidationError,
    audit,
    dump_json,
    get_idempotent,
    load_json,
    paginate,
    put_idempotent,
    reminder_dict,
    set_setting,
)

if TYPE_CHECKING:  # pragma: no cover
    from ..context import AppContext

log = logging.getLogger("lumora.reminders")


class ReminderService:
    def __init__(self, ctx: "AppContext"):
        self.ctx = ctx
        self.db = ctx.db
        self.settings = ctx.settings

    # -- queries -----------------------------------------------------------
    def get(self, reminder_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM reminders WHERE id = ?", (reminder_id,))
        if row is None:
            raise NotFound("reminder not found")
        return self._present(row)

    def list(
        self,
        *,
        status: str = "pending",
        kind: str | None = None,
        goal_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        limit, offset = paginate(limit, offset)
        clauses: list[str] = []
        params: list[Any] = []
        if status == "pending":
            clauses.append("status IN ('pending','snoozed')")
        elif status == "resolved":
            clauses.append("status IN ('done','ignored','dismissed')")
        elif status != "all":
            clauses.append("status = ?")
            params.append(status)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if goal_id:
            clauses.append("goal_id = ?")
            params.append(goal_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.db.query(
            f"SELECT * FROM reminders {where} ORDER BY "
            "CASE WHEN due_at IS NULL THEN 1 ELSE 0 END, due_at ASC, created_at DESC "
            "LIMIT ? OFFSET ?",
            [*params, limit, offset],
        )
        items = [
            self._present(row)
            for row in rows
            if not load_json(row.get("meta"), {}).get("superseded")
        ]
        if status == "pending":
            items = [
                item
                for item in items
                if not (self._is_practice(item) and not self._goal_active(item.get("goal_id")))
            ]
        return items

    def due(self, now: datetime | None = None) -> list[dict[str, Any]]:
        now = now or now_utc()
        rows = self.db.query(
            "SELECT * FROM reminders WHERE status IN ('pending','snoozed') "
            "AND COALESCE(snooze_until, due_at) IS NOT NULL "
            "AND COALESCE(snooze_until, due_at) <= ? ORDER BY due_at ASC",
            (iso(now),),
        )
        return [
            self._present(row)
            for row in rows
            if not load_json(row.get("meta"), {}).get("superseded")
        ]

    def unresolved_count(self) -> int:
        return int(
            self.db.scalar(
                "SELECT count(*) FROM reminders WHERE status IN ('pending','snoozed') "
                "AND meta NOT LIKE '%\"superseded\":true%'"
            )
            or 0
        )

    def _is_practice(self, row: dict[str, Any]) -> bool:
        return row.get("goal_id") in {
            self.settings.action_delay_goal_id,
            self.settings.practice_goal_id,
        }

    @staticmethod
    def _effective_due(row: dict[str, Any]) -> datetime | None:
        return parse_iso(row.get("snooze_until")) or parse_iso(row.get("due_at"))

    def _goal_active(self, goal_id: str | None) -> bool:
        if not goal_id:
            return False
        row = self.db.query_one("SELECT status FROM goals WHERE id = ?", (goal_id,))
        return bool(row and row["status"] == "active")

    async def today_view(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        now: datetime | None = None,
        include_done: bool = False,
    ) -> list[dict[str, Any]]:
        """Today's reminders, including the morning plan library.

        Plan items are due at 06:00 and remain visible as a preview before
        06:00.  ``include_done`` adds items finished today with ``status=done``
        and ``resolved_at``.  Ordinary manual reminders keep their old semantics;
        only this practice's items are restricted to the current day.
        """
        limit, offset = paginate(limit, offset)
        tz = local_zone(self.settings.timezone)
        now = now or now_utc()
        day = now.astimezone(tz).date()
        start, end = day_bounds_utc(day, self.settings.timezone)

        if self.ctx.planner.enabled():
            try:
                await self.ctx.planner.ensure_daily_plan(now)
            except Exception:  # pragma: no cover - planner failure must not block
                log.exception("daily plan ensure failed; serving existing reminders")

        try:
            await self.ctx.classifier.ensure_today(now)
        except Exception:  # pragma: no cover - classifier must never block reminders
            log.exception("classifier batch failed; keeping reminders visible")
        try:
            self.ctx.planner.sync_completions(day, now)
        except Exception:  # pragma: no cover
            log.exception("completion sync failed")

        rows = self.db.query(
            "SELECT * FROM reminders WHERE status IN ('pending','snoozed') "
            "OR (status = 'done' AND (resolved_at >= ? AND resolved_at < ? "
            "OR meta LIKE ?)) "
            "ORDER BY COALESCE(snooze_until, due_at) ASC, created_at DESC, id ASC",
            (iso(start), iso(end), f'%"plan_day":"{day.isoformat()}"%'),
        )

        selected: list[dict[str, Any]] = []
        for row in rows:
            meta = load_json(row.get("meta"), {})
            if meta.get("superseded"):
                continue
            plan_day = meta.get("plan_day")
            # Any plan row with a plan_day must match today exactly; a pending
            # row without goal_id must never leak into the next day.
            if plan_day and plan_day != day.isoformat():
                continue
            done = row["status"] == "done"
            if done and not include_done:
                continue
            due = self._effective_due(row)
            snooze = parse_iso(row.get("snooze_until"))
            is_plan = meta.get("plan_day") == day.isoformat()

            if is_plan:
                if due is None:
                    continue
                if due.astimezone(tz).date() != day:
                    continue
                if not done and snooze is not None and snooze > now:
                    continue
                if not done and self._is_practice(row) and not self._goal_active(row.get("goal_id")):
                    continue
                if not done and self._suppressed(row, day):
                    continue
                selected.append(row)
                continue

            if done:
                selected.append(row)
                continue

            if snooze is not None and snooze > now:
                continue
            if self._is_practice(row):
                if not self._goal_active(row.get("goal_id")):
                    continue
                if row.get("goal_id") == self.settings.practice_goal_id and not self.ctx.classifier.in_practice_window(day):
                    continue
                if due is None or due > now:
                    continue
                if due.astimezone(tz).date() != day:
                    continue
                if self._suppressed(row, day):
                    continue
            else:
                if due is not None and due > now:
                    continue
            selected.append(row)

        def sort_key(row: dict[str, Any]) -> tuple[int, str, str, str]:
            # Stable: status/resolved_at never participate; completing an item
            # must not move it in the list.
            due = self._effective_due(row)
            return (
                0 if due is None else 1,
                iso(due) if due is not None else "",
                row.get("created_at") or "",
                row["id"],
            )

        selected.sort(key=sort_key)
        return [self._present(row) for row in selected[offset : offset + limit]]

    def _present(self, row: dict[str, Any]) -> dict[str, Any]:
        out = reminder_dict(row, tz=self.settings.timezone)
        out["title"] = self._display_title(row)
        if self._is_practice(row):
            # Never surface original question bodies to the reminder center.
            out["body"] = ""
        return out

    def _display_title(self, row: dict[str, Any]) -> str:
        title = row.get("title") or ""
        goal_id = row.get("goal_id")
        if goal_id == self.settings.action_delay_goal_id:
            if "周复盘" in title or "回顾本周" in title or row.get("kind") == "review":
                return "回顾本周的行动延迟实践"
            if "哪件事" in title or "行动延迟" in title:
                return "记录今天的行动延迟情况"
        if goal_id == self.settings.practice_goal_id and "第二大脑" in title:
            return "继续推进 AI 第二大脑"
        return title

    def _suppressed(self, row: dict[str, Any], day: date) -> bool:
        goal_id = row.get("goal_id")
        classifier = self.ctx.classifier
        title = row.get("title") or ""
        if goal_id == self.settings.practice_goal_id:
            if not classifier.in_practice_window(day):
                return True
            if not self._goal_active(goal_id):
                return True
            if self._goal_progress_today(goal_id, day):
                return True
            if classifier.has_evidence(day, {"second_brain_progress"}):
                return True
            return False
        if goal_id == self.settings.action_delay_goal_id:
            if not self._goal_active(goal_id):
                return True
            if "周复盘" in title or row.get("kind") == "review":
                week_start = day - timedelta(days=day.isoweekday() - 1)
                if classifier.has_evidence_range(
                    week_start, day, {"weekly_review_actual"}
                ):
                    return True
                if self._weekly_review_confirmed(day):
                    return True
                return False
            if classifier.has_evidence(day, {"action_delay_monitoring", "not_started", "rest"}):
                return True
        return False

    def _goal_progress_today(self, goal_id: str, day: date) -> bool:
        start, end = day_bounds_utc(day, self.settings.timezone)
        row = self.db.query_one(
            "SELECT 1 FROM goal_updates WHERE goal_id = ? AND kind = 'progress' "
            "AND created_at >= ? AND created_at < ? LIMIT 1",
            (goal_id, iso(start), iso(end)),
        )
        return row is not None

    def _weekly_review_confirmed(self, day: date) -> bool:
        start, _end, _label = self.ctx.reviews.bounds(
            "weekly",
            anchor=datetime.combine(
                day, datetime.min.time(), tzinfo=local_zone(self.settings.timezone)
            ),
        )
        row = self.db.query_one(
            "SELECT 1 FROM reviews WHERE period_type = 'weekly' AND period_start = ? "
            "AND status = 'confirmed' LIMIT 1",
            (iso(start),),
        )
        return row is not None

    # -- writes ------------------------------------------------------------
    def create(
        self,
        payload: ReminderCreate,
        actor: str,
        *,
        kind: str = "manual",
        request_id: str | None = None,
        dedupe_key: str | None = None,
        reason: str = "",
        source_ids: list[str] | None = None,
        requires_confirmation: bool = False,
        meta: dict[str, Any] | None = None,
        goal_id: str | None = None,
        status: str = "pending",
    ) -> tuple[dict[str, Any], bool]:
        if request_id:
            cached = get_idempotent(self.db, request_id, "reminder.create")
            if cached is not None:
                return cached["response"], False

        if dedupe_key:
            existing = self.db.query_one(
                "SELECT * FROM reminders WHERE dedupe_key = ?", (dedupe_key,)
            )
            if existing is not None:
                return reminder_dict(existing, tz=self.settings.timezone), False

        goal = goal_id if goal_id is not None else payload.goal_id
        if goal and not self.db.scalar("SELECT 1 FROM goals WHERE id = ?", (goal,)):
            raise ValidationError("goal_id does not exist")

        now = now_utc()
        recurrence = payload.recurrence.model_dump() if payload.recurrence else None
        if payload.due_at is not None:
            due_at = payload.due_at.astimezone(now.tzinfo)
        elif recurrence:
            due_at = self.next_occurrence(recurrence, now)
        else:
            due_at = now

        reminder = {
            "id": new_id("reminder", now),
            "kind": kind,
            "title": payload.title,
            "body": payload.body,
            "reason": reason,
            "source_ids": source_ids if source_ids is not None else payload.source_ids,
            "priority": payload.priority,
            "status": status,
            "due_at": iso(due_at),
            "recurrence": dump_json(recurrence) if recurrence else None,
            "snooze_until": None,
            "goal_id": goal,
            "dedupe_key": dedupe_key,
            "requires_confirmation": 1 if requires_confirmation else 0,
            "feedback": None,
            "push_state": "none",
            "notified_at": None,
            "created_at": iso(now),
            "updated_at": iso(now),
            "resolved_at": None,
            "meta": dump_json(meta or {}),
        }
        try:
            with self.db.write() as conn:
                conn.execute(
                    "INSERT INTO reminders(id, kind, title, body, reason, source_ids, priority, "
                    "status, due_at, recurrence, snooze_until, goal_id, dedupe_key, "
                    "requires_confirmation, feedback, push_state, notified_at, created_at, "
                    "updated_at, resolved_at, meta) VALUES (:id, :kind, :title, :body, :reason, "
                    ":source_ids, :priority, :status, :due_at, :recurrence, :snooze_until, "
                    ":goal_id, :dedupe_key, :requires_confirmation, :feedback, :push_state, "
                    ":notified_at, :created_at, :updated_at, :resolved_at, :meta)",
                    {**reminder, "source_ids": dump_json(reminder["source_ids"])},
                )
                audit(conn, actor, "reminder.create", reminder["id"], {"kind": kind})
        except sqlite3.IntegrityError:
            if dedupe_key:
                existing = self.db.query_one(
                    "SELECT * FROM reminders WHERE dedupe_key = ?", (dedupe_key,)
                )
                if existing is not None:
                    return reminder_dict(existing, tz=self.settings.timezone), False
            raise

        out = reminder_dict(reminder, tz=self.settings.timezone)
        if request_id:
            put_idempotent(self.db, request_id, "reminder.create", 201, out)
        return out, True

    def act(self, reminder_id: str, payload: ReminderAction, actor: str) -> dict[str, Any]:
        current = self.get(reminder_id)
        if current["status"] in ("done", "ignored", "dismissed") and payload.action != "done":
            return current
        now = now_utc()
        action = payload.action
        updates: dict[str, Any] = {
            "updated_at": iso(now),
            "feedback": payload.feedback or action,
        }

        if action == "done":
            recurrence = current.get("recurrence")
            if recurrence:
                next_due = self.next_occurrence(recurrence, now)
                updates.update(
                    {
                        "status": "pending",
                        "due_at": iso(next_due),
                        "snooze_until": None,
                        "resolved_at": iso(now),
                        "notified_at": None,
                        "push_state": "none",
                    }
                )
            else:
                updates.update({"status": "done", "resolved_at": iso(now), "snooze_until": None})
        elif action == "snooze":
            until = payload.snooze_until
            if until is None:
                until = now + timedelta(hours=1)
            if until.tzinfo is None:
                until = until.replace(tzinfo=now.tzinfo)
            updates.update({"status": "snoozed", "snooze_until": iso(until), "notified_at": None})
        elif action == "ignore":
            updates.update({"status": "ignored", "resolved_at": iso(now)})
        elif action == "dismiss":
            updates.update({"status": "dismissed", "resolved_at": iso(now)})
            if current.get("kind") == "ai" and current.get("dedupe_key"):
                set_setting(self.db, f"muted:{current['dedupe_key']}", "1")
        else:  # pragma: no cover - schema prevents this
            raise ValidationError("unsupported action")

        sets = ", ".join(f"{key} = ?" for key in updates)
        with self.db.write() as conn:
            conn.execute(
                f"UPDATE reminders SET {sets} WHERE id = ?",
                [*updates.values(), reminder_id],
            )
            conn.execute(
                "INSERT OR IGNORE INTO reminder_events(reminder_id, occurrence, event, created_at) "
                "VALUES (?, ?, ?, ?)",
                (reminder_id, str(current.get("due_at")), action, iso(now)),
            )
            audit(conn, actor, f"reminder.{action}", reminder_id, {})
        return self.get(reminder_id)

    def mark_notified(self, reminder_id: str, state: str, occurrence: str | None) -> None:
        self.db.execute(
            "UPDATE reminders SET notified_at = ?, push_state = ?, updated_at = ? WHERE id = ?",
            (iso(now_utc()), state, iso(now_utc()), reminder_id),
        )

    # -- recurrence --------------------------------------------------------
    def next_occurrence(self, recurrence: dict[str, Any], after: datetime) -> datetime:
        tz = local_zone(self.settings.timezone)
        local = after.astimezone(tz)
        hour, minute = (int(part) for part in str(recurrence.get("time", "09:00")).split(":"))
        freq = recurrence.get("freq", "daily")
        interval = max(1, int(recurrence.get("interval", 1)))
        base = local.replace(hour=hour, minute=minute, second=0, microsecond=0)

        if freq == "daily":
            candidate = base
            if candidate <= local:
                candidate = base + timedelta(days=interval)
        elif freq == "weekly":
            weekdays = recurrence.get("weekdays") or [local.isoweekday()]
            candidate = None
            for delta in range(0, 7 * interval + 1):
                day = (local + timedelta(days=delta)).replace(
                    hour=hour, minute=minute, second=0, microsecond=0
                )
                if day <= local:
                    continue
                if day.isoweekday() in weekdays:
                    candidate = day
                    break
            if candidate is None:  # pragma: no cover - defensive
                candidate = base + timedelta(days=7)
        else:  # monthly
            day_of_month = min(local.day, 28)
            candidate = local.replace(
                day=day_of_month, hour=hour, minute=minute, second=0, microsecond=0
            )
            if candidate <= local:
                month = local.month - 1 + interval
                year = local.year + month // 12
                month = month % 12 + 1
                candidate = local.replace(
                    year=year,
                    month=month,
                    day=min(day_of_month, 28),
                    hour=hour,
                    minute=minute,
                    second=0,
                    microsecond=0,
                )
        return candidate.astimezone(now_utc().tzinfo)
