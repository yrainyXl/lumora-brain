"""Deterministic rule engine: the part that must keep working without any AI.

Rules implemented:
* dispatch due manual / rule / review reminders
* goal without progress for N days (once per ISO week)
* goal review cycle reached (once per cycle occurrence)
* weekly / monthly review preparation (once per period)
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from ..schemas import ReminderCreate
from ..timeutil import iso, local_zone, now_utc, parse_iso
from ..services.base import claim_job, finish_job

if TYPE_CHECKING:  # pragma: no cover
    from ..context import AppContext

log = logging.getLogger("lumora.rules")


class RuleEngine:
    def __init__(self, ctx: "AppContext"):
        self.ctx = ctx
        self.db = ctx.db
        self.settings = ctx.settings

    async def scan(self) -> dict[str, int]:
        stats = {"notified": 0, "goal_stale": 0, "goal_review": 0, "weekly": 0, "monthly": 0}
        await self._dispatch_due(stats)
        self._goal_staleness(stats)
        self._goal_review_cycle(stats)
        await self._periodic_reviews(stats)
        await self._dispatch_due(stats)
        return stats

    # -- due dispatch ------------------------------------------------------
    async def _dispatch_due(self, stats: dict[str, int]) -> None:
        for reminder in self.ctx.reminders.due():
            if reminder.get("requires_confirmation"):
                continue
            goal_id = reminder.get("goal_id")
            if goal_id in (
                self.settings.action_delay_goal_id,
                self.settings.practice_goal_id,
            ):
                goal = self.db.query_one("SELECT status FROM goals WHERE id = ?", (goal_id,))
                if goal is None or goal["status"] != "active":
                    continue
            occurrence = reminder.get("snooze_until") or reminder.get("due_at")
            if self._already_notified(reminder, occurrence):
                continue
            state = await self.ctx.push.notify(reminder, occurrence)
            self.ctx.reminders.mark_notified(reminder["id"], state, occurrence)
            stats["notified"] += 1

    @staticmethod
    def _already_notified(reminder: dict[str, Any], occurrence: str | None) -> bool:
        notified = parse_iso(reminder.get("notified_at"))
        due = parse_iso(occurrence)
        if notified is None:
            return False
        if due is None:
            return True
        return notified >= due

    # -- goal rules --------------------------------------------------------
    def _goal_staleness(self, stats: dict[str, int]) -> None:
        week = now_utc().astimezone(local_zone(self.settings.timezone)).isocalendar()
        week_key = f"{week.year}W{week.week:02d}"
        for goal in self.ctx.goals.stale(self.settings.goal_stale_days, self.settings.timezone):
            key = f"goal_stale:{goal['id']}:{week_key}"
            records = self.db.query(
                "SELECT id FROM records WHERE goal_id = ? AND deleted_at IS NULL "
                "ORDER BY created_at DESC LIMIT 3",
                (goal["id"],),
            )
            payload = ReminderCreate(
                title=f"目标《{goal['title'][:40]}》已 {goal['days_since_progress']} 天没有进展",
                body="可以补充一条进展，或调整下一步行动，也可以让它先暂停。",
                due_at=now_utc(),
                priority="medium",
                goal_id=goal["id"],
                source_ids=[row["id"] for row in records],
            )
            try:
                _reminder, created = self.ctx.reminders.create(
                    payload,
                    actor="rule-engine",
                    kind="rule",
                    dedupe_key=key,
                    reason=f"目标已连续 {goal['days_since_progress']} 天没有记录进展",
                    goal_id=goal["id"],
                )
            except Exception:  # pragma: no cover - defensive
                log.exception("failed to create staleness reminder")
                continue
            if created:
                stats["goal_stale"] += 1

    def _goal_review_cycle(self, stats: dict[str, int]) -> None:
        now = now_utc()
        rows = self.db.query(
            "SELECT * FROM goals WHERE status = 'active' AND review_cycle_days IS NOT NULL"
        )
        for goal in rows:
            cycle = int(goal["review_cycle_days"] or 0)
            if cycle <= 0:
                continue
            anchor = parse_iso(goal.get("last_reviewed_at")) or parse_iso(goal.get("created_at"))
            if anchor is None:
                continue
            due = anchor + timedelta(days=cycle)
            if due > now:
                continue
            key = f"goal_review:{goal['id']}:{due.date().isoformat()}"
            payload = ReminderCreate(
                title=f"回顾目标《{goal['title'][:40]}》",
                body="按设定的回顾周期，检查它是否仍然重要、下一步是否清晰。",
                due_at=now,
                priority="medium",
                goal_id=goal["id"],
            )
            try:
                _reminder, created = self.ctx.reminders.create(
                    payload,
                    actor="rule-engine",
                    kind="rule",
                    dedupe_key=key,
                    reason=f"距离上次回顾已超过 {cycle} 天",
                    goal_id=goal["id"],
                )
            except Exception:  # pragma: no cover
                log.exception("failed to create review-cycle reminder")
                continue
            if created:
                stats["goal_review"] += 1

    # -- periodic reviews --------------------------------------------------
    async def _periodic_reviews(self, stats: dict[str, int]) -> None:
        tz = local_zone(self.settings.timezone)
        local_now = now_utc().astimezone(tz)

        if self.settings.weekly_review_enabled:
            hour, minute = (int(part) for part in self.settings.weekly_review_time.split(":"))
            if (
                local_now.isoweekday() == self.settings.weekly_review_weekday
                and (local_now.hour, local_now.minute) >= (hour, minute)
            ):
                week = local_now.isocalendar()
                window = f"{week.year}W{week.week:02d}"
                if claim_job(self.db, "weekly_review", window):
                    try:
                        await self._prepare_review("weekly", local_now, stats)
                        finish_job(self.db, "weekly_review", window, "ok")
                    except Exception as exc:  # pragma: no cover
                        finish_job(self.db, "weekly_review", window, "error", str(exc))
                        log.exception("weekly review preparation failed")

        if local_now.day == self.settings.monthly_review_day:
            hour, minute = (int(part) for part in self.settings.monthly_review_time.split(":"))
            if (local_now.hour, local_now.minute) >= (hour, minute):
                window = local_now.strftime("%Y-%m")
                if claim_job(self.db, "monthly_review", window):
                    try:
                        await self._prepare_review("monthly", local_now, stats)
                        finish_job(self.db, "monthly_review", window, "ok")
                    except Exception as exc:  # pragma: no cover
                        finish_job(self.db, "monthly_review", window, "error", str(exc))
                        log.exception("monthly review preparation failed")

    async def _prepare_review(
        self, period_type: str, local_now: datetime, stats: dict[str, int]
    ) -> None:
        review, created = self.ctx.reviews.create(
            period_type=period_type, anchor=local_now, actor="rule-engine"
        )
        if self.ctx.engine.enabled():
            try:
                await self.ctx.reviews.generate_ai_draft(review["id"])
            except Exception:
                log.warning("AI review draft unavailable; deterministic draft kept")
        if not created:
            return
        label = review["period_start"][:10]
        payload = ReminderCreate(
            title=f"{label} 的{'周' if period_type == 'weekly' else '月'}复盘已准备好",
            body="打开查看复盘草稿，确认后保存。",
            due_at=now_utc(),
            priority="medium",
            source_ids=[],
        )
        self.ctx.reminders.create(
            payload,
            actor="rule-engine",
            kind="review",
            dedupe_key=f"review:{period_type}:{review['period_start']}",
            reason="到了设定的复盘时间",
        )
        stats["weekly" if period_type == "weekly" else "monthly"] += 1
