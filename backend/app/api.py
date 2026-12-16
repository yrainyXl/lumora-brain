"""REST API (all endpoints under /api/v1)."""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Header, Query, Request, Response, status

from .auth import AuthInfo, require_read, require_write
from .schemas import (
    AnalyzeRequest,
    DeviceRegister,
    GoalCreate,
    GoalProgress,
    GoalUpdate,
    RecordCreate,
    RecordUpdate,
    ReminderAction,
    ReminderCreate,
    ReviewConfirm,
    ReviewCreate,
    SleepCreate,
    SleepEnd,
    SleepStart,
    SleepUpdate,
    SuggestionFeedback,
)
from .services.base import NotFound

router = APIRouter(prefix="/api/v1")


def ctx_of(request: Request):
    return request.app.state.ctx


def actor_of(request: Request) -> str:
    info: AuthInfo | None = getattr(request.state, "auth", None)
    client = request.headers.get("X-Client", "api")[:24]
    return f"{client}:{info.label if info else 'anon'}"


IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", max_length=100)]


# --------------------------------------------------------------------------
# meta / auth
# --------------------------------------------------------------------------
@router.get("/meta")
async def meta(request: Request, _auth=Depends(require_read)) -> dict[str, Any]:
    ctx = ctx_of(request)
    s = ctx.settings
    return {
        "name": "Lumora Brain",
        "version": request.app.version,
        "timezone": s.timezone,
        "server_time": datetime.now().astimezone().isoformat(),
        "ai": {
            "enabled": ctx.engine.enabled(),
            "model": s.ai_model if ctx.engine.enabled() else None,
            "daily_call_limit": s.ai_daily_call_limit,
            "daily_token_budget": s.ai_daily_token_budget,
            "daily_push_cap": s.ai_daily_push_cap,
        },
        "apns_enabled": s.apns_enabled,
        "mcp": {"read_write": "/mcp", "read_only": "/mcp-read"},
        "features": {"sleep": True},
        "scheduler": {"enabled": s.scheduler_enabled, "scan_interval_seconds": s.scan_interval_seconds},
    }


@router.get("/auth/whoami")
async def whoami(request: Request, auth: AuthInfo = Depends(require_read)) -> dict[str, Any]:
    return {"label": auth.label, "scopes": sorted(auth.scopes)}


# --------------------------------------------------------------------------
# sleep (docs/SLEEP.md) – structured time data, no Markdown, no AI
# --------------------------------------------------------------------------
@router.post("/sleep/start", status_code=status.HTTP_201_CREATED)
async def sleep_start(
    request: Request,
    response: Response,
    payload: SleepStart | None = Body(default=None),
    idempotency_key: IdempotencyKey = None,
    _auth=Depends(require_write),
) -> dict[str, Any]:
    payload = payload or SleepStart()
    out, code = ctx_of(request).sleep.start(
        at=payload.at,
        close_previous=payload.close_previous,
        request_id=idempotency_key,
        actor=actor_of(request),
    )
    response.status_code = code
    return out


@router.post("/sleep/end")
async def sleep_end(
    request: Request,
    payload: SleepEnd | None = Body(default=None),
    idempotency_key: IdempotencyKey = None,
    _auth=Depends(require_write),
) -> dict[str, Any]:
    payload = payload or SleepEnd()
    return ctx_of(request).sleep.end(
        at=payload.at,
        session_id=payload.session_id,
        request_id=idempotency_key,
        actor=actor_of(request),
    )


@router.get("/sleep/current")
async def sleep_current(request: Request, _auth=Depends(require_read)) -> dict[str, Any]:
    return ctx_of(request).sleep.current()


@router.get("/sleep/sessions")
async def sleep_sessions(
    request: Request,
    date_from: str | None = Query(None, alias="from", pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(None, alias="to", pattern=r"^\d{4}-\d{2}-\d{2}$"),
    limit: int = Query(30, ge=1, le=400),
    _auth=Depends(require_read),
) -> list[dict[str, Any]]:
    return ctx_of(request).sleep.list(date_from=date_from, date_to=date_to, limit=limit)


@router.post("/sleep/sessions", status_code=status.HTTP_201_CREATED)
async def sleep_create(
    request: Request,
    response: Response,
    payload: SleepCreate,
    idempotency_key: IdempotencyKey = None,
    _auth=Depends(require_write),
) -> dict[str, Any]:
    out, code = ctx_of(request).sleep.create_manual(
        sleep_at=payload.sleep_at,
        wake_at=payload.wake_at,
        request_id=idempotency_key,
        actor=actor_of(request),
    )
    response.status_code = code
    return out


@router.get("/sleep/sessions/{session_id}")
async def sleep_get(request: Request, session_id: str, _auth=Depends(require_read)) -> dict[str, Any]:
    return ctx_of(request).sleep.get(session_id)


@router.patch("/sleep/sessions/{session_id}")
async def sleep_update(
    request: Request, session_id: str, payload: SleepUpdate, _auth=Depends(require_write)
) -> dict[str, Any]:
    return ctx_of(request).sleep.update(
        session_id,
        revision=payload.revision,
        sleep_at=payload.sleep_at,
        wake_at=payload.wake_at,
        status=payload.status,
        actor=actor_of(request),
    )


@router.delete("/sleep/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def sleep_delete(request: Request, session_id: str, _auth=Depends(require_write)) -> Response:
    ctx_of(request).sleep.delete(session_id, actor_of(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------
# records
# --------------------------------------------------------------------------
@router.post("/records", status_code=status.HTTP_201_CREATED)
async def create_record(
    request: Request,
    payload: RecordCreate,
    background: BackgroundTasks,
    idempotency_key: IdempotencyKey = None,
    _auth=Depends(require_write),
) -> dict[str, Any]:
    ctx = ctx_of(request)
    record, _created = ctx.records.create(payload, actor_of(request), idempotency_key)
    background.add_task(ctx.classifier.classify_record, record["id"])
    background.add_task(ctx.planner.ensure_daily_plan)
    return record


@router.get("/records")
async def list_records(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    goal_id: str | None = None,
    source: str | None = None,
    tag: str | None = None,
    since: str | None = None,
    until: str | None = None,
    _auth=Depends(require_read),
) -> list[dict[str, Any]]:
    return ctx_of(request).records.list(
        limit=limit,
        offset=offset,
        goal_id=goal_id,
        source=source,
        tag=tag,
        since=since,
        until=until,
    )


@router.get("/records/search")
async def search_records(
    request: Request,
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    goal_id: str | None = None,
    tag: str | None = None,
    since: str | None = None,
    until: str | None = None,
    _auth=Depends(require_read),
) -> dict[str, Any]:
    hits = ctx_of(request).records.search_text(
        q, limit=limit, offset=offset, goal_id=goal_id, tag=tag, since=since, until=until
    )
    return {"query": q, "count": len(hits), "items": hits}


@router.get("/records/{record_id}")
async def get_record(
    request: Request,
    record_id: str,
    response: Response,
    _auth=Depends(require_read),
) -> dict[str, Any]:
    record = ctx_of(request).records.get(record_id)
    etag = record.get("etag")
    if etag:
        response.headers["ETag"] = f'"{etag}"'
    return record


@router.patch("/records/{record_id}")
async def update_record(
    request: Request,
    record_id: str,
    payload: RecordUpdate,
    background: BackgroundTasks,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
    _auth=Depends(require_write),
) -> dict[str, Any]:
    ctx = ctx_of(request)
    updated = ctx.records.update(
        record_id, payload, actor_of(request), if_match=if_match
    )
    background.add_task(ctx.classifier.classify_record, record_id)
    background.add_task(ctx.planner.ensure_daily_plan)
    return updated


@router.delete("/records/{record_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_record(
    request: Request, record_id: str, _auth=Depends(require_write)
) -> Response:
    ctx = ctx_of(request)
    ctx.records.delete(record_id, actor_of(request))
    ctx.classifier.invalidate(record_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/records/{record_id}/revisions")
async def record_revisions(
    request: Request, record_id: str, _auth=Depends(require_read)
) -> list[dict[str, Any]]:
    return ctx_of(request).records.revisions(record_id)


# --------------------------------------------------------------------------
# goals
# --------------------------------------------------------------------------
@router.post("/goals", status_code=status.HTTP_201_CREATED)
async def create_goal(
    request: Request,
    payload: GoalCreate,
    idempotency_key: IdempotencyKey = None,
    _auth=Depends(require_write),
) -> dict[str, Any]:
    goal, _created = ctx_of(request).goals.create(payload, actor_of(request), idempotency_key)
    return goal


@router.get("/goals")
async def list_goals(
    request: Request,
    status_filter: str | None = Query(None, alias="status"),
    goal_type: str | None = Query(None, alias="type"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _auth=Depends(require_read),
) -> list[dict[str, Any]]:
    return ctx_of(request).goals.list(
        status=status_filter, goal_type=goal_type, limit=limit, offset=offset
    )


@router.get("/goals/{goal_id}")
async def get_goal(request: Request, goal_id: str, _auth=Depends(require_read)) -> dict[str, Any]:
    return ctx_of(request).goals.detail(goal_id)


@router.patch("/goals/{goal_id}")
async def update_goal(
    request: Request, goal_id: str, payload: GoalUpdate, _auth=Depends(require_write)
) -> dict[str, Any]:
    return ctx_of(request).goals.update(goal_id, payload, actor_of(request))


@router.post("/goals/{goal_id}/progress")
async def add_goal_progress(
    request: Request,
    goal_id: str,
    payload: GoalProgress,
    _auth=Depends(require_write),
) -> dict[str, Any]:
    return ctx_of(request).goals.add_progress(
        goal_id, payload.note, actor_of(request), payload.record_id
    )


@router.post("/goals/{goal_id}/records")
async def link_goal_record(
    request: Request,
    goal_id: str,
    record_id: Annotated[str, Body(embed=True)],
    _auth=Depends(require_write),
) -> dict[str, Any]:
    return ctx_of(request).goals.link_record(goal_id, record_id, actor_of(request))


@router.post("/goals/{goal_id}/review")
async def mark_goal_reviewed(
    request: Request,
    goal_id: str,
    note: Annotated[str, Body(embed=True)] = "",
    _auth=Depends(require_write),
) -> dict[str, Any]:
    return ctx_of(request).goals.mark_reviewed(goal_id, actor_of(request), note)


# --------------------------------------------------------------------------
# reminders
# --------------------------------------------------------------------------
@router.post("/reminders", status_code=status.HTTP_201_CREATED)
async def create_reminder(
    request: Request,
    payload: ReminderCreate,
    idempotency_key: IdempotencyKey = None,
    _auth=Depends(require_write),
) -> dict[str, Any]:
    ctx = ctx_of(request)
    reminder, created = ctx.reminders.create(
        payload, actor_of(request), kind="manual", request_id=idempotency_key
    )
    if created and _is_due_now(reminder):
        await ctx.push.notify(reminder, reminder.get("snooze_until") or reminder.get("due_at"))
    return ctx.reminders.get(reminder["id"])


@router.get("/reminders")
async def list_reminders(
    request: Request,
    status_filter: str = Query("pending", alias="status"),
    kind: str | None = None,
    goal_id: str | None = None,
    today: bool = Query(False),
    include_done: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _auth=Depends(require_read),
) -> list[dict[str, Any]]:
    ctx = ctx_of(request)
    if today:
        return await ctx.reminders.today_view(
            limit=limit, offset=offset, include_done=include_done
        )
    return ctx.reminders.list(
        status=status_filter, kind=kind, goal_id=goal_id, limit=limit, offset=offset
    )


@router.get("/reminders/{reminder_id}")
async def get_reminder(
    request: Request, reminder_id: str, _auth=Depends(require_read)
) -> dict[str, Any]:
    return ctx_of(request).reminders.get(reminder_id)


@router.post("/reminders/{reminder_id}/action")
async def act_on_reminder(
    request: Request, reminder_id: str, payload: ReminderAction, _auth=Depends(require_write)
) -> dict[str, Any]:
    return ctx_of(request).reminders.act(reminder_id, payload, actor_of(request))


# --------------------------------------------------------------------------
# AI
# --------------------------------------------------------------------------
@router.post("/ai/analyze")
async def analyze(
    request: Request,
    payload: AnalyzeRequest | None = Body(default=None),
    _auth=Depends(require_write),
) -> dict[str, Any]:
    ctx = ctx_of(request)
    payload = payload or AnalyzeRequest()
    summary = await ctx.engine.analyze(
        trigger="manual", focus=payload.focus, dry_run=payload.dry_run
    )
    return dataclasses.asdict(summary)


@router.get("/ai/suggestions")
async def list_suggestions(
    request: Request,
    status_filter: str | None = Query(None, alias="status"),
    limit: int = Query(20, ge=1, le=100),
    _auth=Depends(require_read),
) -> list[dict[str, Any]]:
    return ctx_of(request).engine.list_suggestions(status=status_filter, limit=limit)


@router.post("/ai/suggestions/{suggestion_id}/feedback")
async def suggestion_feedback(
    request: Request,
    suggestion_id: str,
    payload: SuggestionFeedback,
    _auth=Depends(require_write),
) -> dict[str, Any]:
    return ctx_of(request).engine.feedback(
        suggestion_id, payload.signal, payload.note, actor_of(request)
    )


@router.get("/ai/usage")
async def ai_usage(request: Request, _auth=Depends(require_read)) -> dict[str, Any]:
    ctx = ctx_of(request)
    usage = ctx.engine.usage_today()
    runs = ctx.db.query(
        "SELECT id, started_at, finished_at, status, trigger, prompt_tokens, completion_tokens, "
        "suggestion_count FROM ai_runs ORDER BY started_at DESC LIMIT 10"
    )
    return {
        "enabled": ctx.engine.enabled(),
        "model": ctx.settings.ai_model if ctx.engine.enabled() else None,
        "today": usage,
        "limits": {
            "calls": ctx.settings.ai_daily_call_limit,
            "tokens": ctx.settings.ai_daily_token_budget,
            "push_cap": ctx.settings.ai_daily_push_cap,
        },
        "recent_runs": runs,
    }


# --------------------------------------------------------------------------
# reviews
# --------------------------------------------------------------------------
@router.post("/reviews", status_code=status.HTTP_201_CREATED)
async def create_review(
    request: Request, payload: ReviewCreate, _auth=Depends(require_write)
) -> dict[str, Any]:
    ctx = ctx_of(request)
    review, created = ctx.reviews.create(
        payload.period_type,
        payload.period_start,
        actor=actor_of(request),
        generate_ai=payload.generate_ai,
    )
    if created and payload.generate_ai:
        try:
            review = await ctx.reviews.generate_ai_draft(review["id"])
        except Exception as exc:  # degrade gracefully: deterministic draft kept
            review["ai_error"] = type(exc).__name__
    return review


@router.get("/reviews")
async def list_reviews(
    request: Request,
    status_filter: str | None = Query(None, alias="status"),
    limit: int = Query(20, ge=1, le=100),
    _auth=Depends(require_read),
) -> list[dict[str, Any]]:
    return ctx_of(request).reviews.list(limit=limit, status=status_filter)


@router.get("/reviews/{review_id}")
async def get_review(
    request: Request, review_id: str, _auth=Depends(require_read)
) -> dict[str, Any]:
    return ctx_of(request).reviews.get(review_id)


@router.post("/reviews/{review_id}/ai-draft")
async def generate_review_draft(
    request: Request, review_id: str, _auth=Depends(require_write)
) -> dict[str, Any]:
    return await ctx_of(request).reviews.generate_ai_draft(review_id)


@router.post("/reviews/{review_id}/confirm")
async def confirm_review(
    request: Request,
    review_id: str,
    payload: ReviewConfirm,
    _auth=Depends(require_write),
) -> dict[str, Any]:
    return ctx_of(request).reviews.confirm(review_id, payload.content_md, actor_of(request))


@router.post("/reviews/{review_id}/skip")
async def skip_review(
    request: Request, review_id: str, _auth=Depends(require_write)
) -> dict[str, Any]:
    return ctx_of(request).reviews.skip(review_id, actor_of(request))


# --------------------------------------------------------------------------
# devices (APNs)
# --------------------------------------------------------------------------
@router.post("/devices", status_code=status.HTTP_201_CREATED)
async def register_device(
    request: Request, payload: DeviceRegister, _auth=Depends(require_write)
) -> dict[str, Any]:
    ctx = ctx_of(request)
    now = datetime.now().astimezone().isoformat()
    from .ids import new_id

    existing = ctx.db.query_one("SELECT id FROM devices WHERE token = ?", (payload.token,))
    if existing:
        ctx.db.execute(
            "UPDATE devices SET environment = ?, last_seen_at = ?, revoked_at = NULL WHERE id = ?",
            (payload.environment, now, existing["id"]),
        )
        return {"id": existing["id"], "updated": True}
    device_id = new_id("device")
    ctx.db.execute(
        "INSERT INTO devices(id, token, platform, environment, created_at, last_seen_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (device_id, payload.token, payload.platform, payload.environment, now, now),
    )
    return {"id": device_id, "updated": False}


@router.delete("/devices/{device_token}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_device(
    request: Request, device_token: str, _auth=Depends(require_write)
) -> Response:
    ctx_of(request).db.execute(
        "UPDATE devices SET revoked_at = ? WHERE token = ?",
        (datetime.now().astimezone().isoformat(), device_token),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------
# admin / operations
# --------------------------------------------------------------------------
@router.post("/admin/backup", status_code=status.HTTP_201_CREATED)
async def create_backup(request: Request, _auth=Depends(require_write)) -> dict[str, Any]:
    return ctx_of(request).backup.create(label="manual")


@router.get("/admin/backups")
async def list_backups(request: Request, _auth=Depends(require_read)) -> list[dict[str, Any]]:
    return ctx_of(request).backup.list()


@router.post("/admin/reindex")
async def reindex_endpoint(request: Request, _auth=Depends(require_write)) -> dict[str, Any]:
    from .services.consistency import reindex

    return reindex(ctx_of(request))


@router.get("/admin/verify")
async def verify(request: Request, _auth=Depends(require_read)) -> dict[str, Any]:
    from .services.consistency import verify_consistency

    return verify_consistency(ctx_of(request))


@router.post("/admin/scan")
async def run_scan(request: Request, _auth=Depends(require_write)) -> dict[str, Any]:
    scheduler = getattr(request.app.state, "scheduler", None)
    if scheduler is None:
        return {"status": "disabled"}
    return await scheduler.scan_now()


@router.get("/health/details")
async def health_details(request: Request, _auth=Depends(require_read)) -> dict[str, Any]:
    ctx = ctx_of(request)
    return {
        "records": int(ctx.db.scalar("SELECT count(*) FROM records WHERE deleted_at IS NULL") or 0),
        "goals": int(ctx.db.scalar("SELECT count(*) FROM goals") or 0),
        "pending_reminders": ctx.reminders.unresolved_count(),
        "devices": int(ctx.db.scalar("SELECT count(*) FROM devices WHERE revoked_at IS NULL") or 0),
        "fts_enabled": ctx.search.fts_enabled,
        "ai_enabled": ctx.engine.enabled(),
        "apns_enabled": ctx.settings.apns_enabled,
    }


def _is_due_now(reminder: dict[str, Any]) -> bool:
    from .timeutil import now_utc, parse_iso

    due = parse_iso(reminder.get("snooze_until") or reminder.get("due_at"))
    return bool(due and due <= now_utc())
