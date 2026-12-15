"""Scheduler: rule engine scan, daily AI analysis, daily backup.

APScheduler provides the ticks; all jobs are also idempotent through the
``jobs`` table so a restart (or double firing) never duplicates reminders.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from .proactive.base_jobs import daily_ai_job, daily_backup_job
from .proactive.rules import RuleEngine
from .timeutil import local_zone

if TYPE_CHECKING:  # pragma: no cover
    from .context import AppContext

log = logging.getLogger("lumora.scheduler")


class Scheduler:
    def __init__(self, ctx: "AppContext"):
        self.ctx = ctx
        self.settings = ctx.settings
        self.tz = local_zone(ctx.settings.timezone)
        self.scheduler = AsyncIOScheduler(timezone=self.tz)
        self.rules = RuleEngine(ctx)
        self.running = False

    def start(self) -> None:
        if self.running:
            return
        self.scheduler.add_job(
            self._scan,
            IntervalTrigger(seconds=max(30, self.settings.scan_interval_seconds), timezone=self.tz),
            id="rule_scan",
            max_instances=1,
            coalesce=True,
            next_run_time=datetime.now(self.tz) + timedelta(seconds=10),
        )
        self.scheduler.add_job(
            self._daily_ai,
            CronTrigger(hour=self.settings.ai_daily_hour, minute=0, timezone=self.tz),
            id="daily_ai",
            max_instances=1,
            coalesce=True,
        )
        self.scheduler.add_job(
            self._plan_catchup,
            IntervalTrigger(seconds=1800, timezone=self.tz),
            id="plan_catchup",
            max_instances=1,
            coalesce=True,
            next_run_time=datetime.now(self.tz) + timedelta(seconds=10),
        )
        self.scheduler.add_job(
            self._daily_plan,
            CronTrigger(hour=6, minute=0, timezone=self.tz),
            id="daily_plan",
            max_instances=1,
            coalesce=True,
        )
        self.scheduler.add_job(
            self._markdown_sync,
            IntervalTrigger(seconds=max(30, self.settings.markdown_sync_seconds), timezone=self.tz),
            id="markdown_sync",
            max_instances=1,
            coalesce=True,
            next_run_time=datetime.now(self.tz) + timedelta(seconds=20),
        )
        self.scheduler.add_job(
            self._daily_backup,
            CronTrigger(hour=3, minute=30, timezone=self.tz),
            id="daily_backup",
            max_instances=1,
            coalesce=True,
        )
        self.scheduler.start()
        self.running = True
        log.info("scheduler started (timezone=%s)", self.tz)

    def shutdown(self) -> None:
        if not self.running:
            return
        try:
            self.scheduler.shutdown(wait=False)
        finally:
            self.running = False
            log.info("scheduler stopped")

    async def scan_now(self) -> dict[str, int]:
        return await self._scan()

    async def _scan(self) -> dict[str, int]:
        try:
            stats = await self.rules.scan()
            if any(stats.values()):
                log.info("rule scan: %s", stats)
            return stats
        except Exception:  # pragma: no cover - never kill the scheduler
            log.exception("rule scan failed")
            return {}

    async def _plan_catchup(self) -> None:
        await self._ensure_plan()

    async def _daily_plan(self) -> None:
        await self._ensure_plan()

    async def _ensure_plan(self) -> None:
        try:
            stats = await self.ctx.planner.ensure_daily_plan()
            if stats.get("plan_tasks_created") or stats.get("created"):
                log.info(
                    "daily plan ensured: %s fixed, %s tasks",
                    len(stats.get("created", [])),
                    stats.get("plan_tasks_created", 0),
                )
        except Exception:  # pragma: no cover - never kill the scheduler
            log.exception("daily plan setup failed")

    async def _markdown_sync(self) -> None:
        from .services.markdown_sync import sync_all

        try:
            stats = sync_all(self.ctx)
            changed = (
                stats["records"]["created"]
                + stats["records"]["updated"]
                + stats["goals"]["created"]
                + stats["goals"]["updated"]
                + stats["reviews"]["created"]
                + stats["reviews"]["updated"]
            )
            if changed:
                log.info("markdown sync imported %s change(s)", changed)
        except Exception:  # pragma: no cover - never kill the scheduler
            log.exception("markdown sync failed")

    async def _daily_ai(self) -> None:
        await daily_ai_job(self.ctx)

    async def _daily_backup(self) -> None:
        await daily_backup_job(self.ctx)
