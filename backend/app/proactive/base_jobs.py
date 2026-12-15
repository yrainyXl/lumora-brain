"""Recurring jobs invoked by the scheduler (idempotent per local day)."""

from __future__ import annotations

import logging

from ..services.base import claim_job, finish_job
from ..timeutil import today_local
from .engine import AIDisabled, BudgetExceeded
from .provider import ProviderError

log = logging.getLogger("lumora.jobs")


async def daily_ai_job(ctx) -> dict:
    day = today_local(ctx.settings.timezone).isoformat()
    if not ctx.engine.enabled():
        return {"status": "skipped", "reason": "ai_disabled"}
    if not claim_job(ctx.db, "ai_daily", day):
        return {"status": "skipped", "reason": "already_ran"}
    try:
        summary = await ctx.engine.analyze(trigger="scheduled")
    except AIDisabled:
        finish_job(ctx.db, "ai_daily", day, "skipped", "ai_disabled")
        return {"status": "skipped", "reason": "ai_disabled"}
    except BudgetExceeded as exc:
        finish_job(ctx.db, "ai_daily", day, "skipped", exc.reason)
        return {"status": "skipped", "reason": exc.reason}
    except ProviderError as exc:
        finish_job(ctx.db, "ai_daily", day, "error", str(exc))
        log.warning("daily ai job failed: %s", exc.code)
        return {"status": "error", "reason": exc.code}
    finish_job(
        ctx.db, "ai_daily", day, "ok", f"{len(summary.suggestions)} suggestions"
    )
    return {"status": "ok", "suggestions": len(summary.suggestions)}


async def daily_backup_job(ctx) -> dict:
    day = today_local(ctx.settings.timezone).isoformat()
    if not claim_job(ctx.db, "backup_daily", day):
        return {"status": "skipped", "reason": "already_ran"}
    try:
        manifest = ctx.backup.create(label="daily")
    except Exception as exc:  # pragma: no cover - disk failures
        finish_job(ctx.db, "backup_daily", day, "error", str(exc))
        log.exception("daily backup failed")
        return {"status": "error", "reason": type(exc).__name__}
    finish_job(ctx.db, "backup_daily", day, "ok", manifest.get("archive", ""))
    return {"status": "ok", "archive": manifest.get("archive")}
