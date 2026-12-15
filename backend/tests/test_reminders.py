"""Reminders: manual, recurring, snooze, done, dedupe and markdown-independent state."""

from __future__ import annotations

from datetime import timedelta

from app.timeutil import iso, now_utc


def test_create_due_reminder_and_resolve(client):
    response = client.post(
        "/api/v1/reminders",
        json={"title": "给 Mac mini 配置备份", "due_at": iso(now_utc() - timedelta(minutes=1))},
    )
    assert response.status_code == 201, response.text
    reminder = response.json()
    assert reminder["status"] == "pending"
    assert reminder["is_due"] is True

    listed = client.get("/api/v1/reminders").json()
    assert any(item["id"] == reminder["id"] for item in listed)

    done = client.post(
        f"/api/v1/reminders/{reminder['id']}/action", json={"action": "done"}
    ).json()
    assert done["status"] == "done"
    assert done["resolved_at"] is not None


def test_snooze_then_ignore(client):
    reminder = client.post(
        "/api/v1/reminders", json={"title": "稍后处理", "due_at": iso(now_utc())}
    ).json()
    snoozed = client.post(
        f"/api/v1/reminders/{reminder['id']}/action",
        json={"action": "snooze", "snooze_until": iso(now_utc() + timedelta(hours=2))},
    ).json()
    assert snoozed["status"] == "snoozed"
    assert snoozed["is_due"] is False

    ignored = client.post(
        f"/api/v1/reminders/{reminder['id']}/action", json={"action": "ignore"}
    ).json()
    assert ignored["status"] == "ignored"


def test_recurring_reminder_advances_after_done(client):
    payload = {
        "title": "每周复盘提醒",
        "due_at": iso(now_utc() - timedelta(days=1)),
        "recurrence": {"freq": "weekly", "weekdays": [5], "time": "20:00"},
    }
    reminder = client.post("/api/v1/reminders", json=payload).json()
    assert reminder["recurrence"]["freq"] == "weekly"
    first_due = reminder["due_at"]

    done = client.post(
        f"/api/v1/reminders/{reminder['id']}/action", json={"action": "done"}
    ).json()
    assert done["status"] == "pending"
    assert done["due_at"] != first_due


def test_dedupe_key_prevents_duplicates(ctx):
    from app.schemas import ReminderCreate

    payload = ReminderCreate(title="去重提醒")
    first, created_first = ctx.reminders.create(payload, actor="test", dedupe_key="dedupe-1")
    second, created_second = ctx.reminders.create(payload, actor="test", dedupe_key="dedupe-1")
    assert created_first is True
    assert created_second is False
    assert first["id"] == second["id"]


def test_ai_reminder_dismissal_is_muted(ctx):
    from app.schemas import ReminderAction, ReminderCreate

    reminder, _ = ctx.reminders.create(
        ReminderCreate(title="AI 建议"),
        actor="ai",
        kind="ai",
        dedupe_key="ai:abc",
        requires_confirmation=True,
    )
    ctx.reminders.act(reminder["id"], ReminderAction(action="dismiss"), "test")
    row = ctx.db.query_one("SELECT 1 FROM settings WHERE key = ?", ("muted:ai:abc",))
    assert row is not None


async def test_scan_dispatches_due_manual_reminder(ctx):
    from app.schemas import ReminderCreate
    from app.proactive.rules import RuleEngine

    reminder, _ = ctx.reminders.create(
        ReminderCreate(title="到期提醒", due_at=now_utc() - timedelta(minutes=5)),
        actor="test",
    )
    stats = await RuleEngine(ctx).scan()
    assert stats["notified"] >= 1
    refreshed = ctx.reminders.get(reminder["id"])
    assert refreshed["notified_at"] is not None
    assert refreshed["push_state"] in {"disabled", "no_device", "queued", "sent"}


async def test_weekly_review_job_creates_draft(ctx):
    from app.proactive.rules import RuleEngine
    from app.timeutil import local_zone

    settings = ctx.settings
    now_local = now_utc().astimezone(local_zone(settings.timezone))
    settings.weekly_review_weekday = now_local.isoweekday()
    settings.weekly_review_time = "00:00"
    stats = await RuleEngine(ctx).scan()
    assert stats["weekly"] == 1
    reviews = ctx.reviews.list()
    assert len(reviews) == 1
    assert reviews[0]["status"] == "draft"
    reminders = ctx.reminders.list()
    assert any(item["kind"] == "review" for item in reminders)
