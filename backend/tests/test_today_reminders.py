"""Today view: due filtering, titles, practice nudge and classifier suppression."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.schemas import GoalCreate, GoalUpdate, RecordCreate, RecordUpdate, ReminderAction, ReminderCreate
from app.services.classifier import Classification, ClassifierError, sanitize_text
from app.timeutil import iso

TZ = ZoneInfo("Asia/Shanghai")


class FakeClassifier:
    def __init__(self, labels=None, confidence=0.9, sleep=0.0, error=False):
        self.labels = list(labels or [])
        self.confidence = confidence
        self.sleep = sleep
        self.error = error
        self.calls = 0

    async def classify(self, text, local_date, goals=None, candidates=None, history=None):
        self.calls += 1
        if self.sleep:
            await asyncio.sleep(self.sleep)
        if self.error:
            raise ClassifierError("timeout")
        return Classification(
            labels=list(self.labels),
            confidence=self.confidence,
            evidence="原文证据",
            model="fake",
        )


def enable(ctx, fake):
    ctx.settings.classifier_enabled = True
    ctx.classifier.provider = fake


def remind(ctx, title, due, goal_id=None, kind="manual"):
    reminder, _ = ctx.reminders.create(
        ReminderCreate(title=title, due_at=due, goal_id=goal_id), actor="test", kind=kind
    )
    return reminder


def goal(ctx, title="缩短行动延迟"):
    return ctx.goals.create(GoalCreate(type="project", title=title), actor="test")[0]


def use_clock(monkeypatch, now):
    import app.services.records as records_module

    monkeypatch.setattr(records_module, "now_utc", lambda: now)


async def test_today_filters_future_snoozed_old_and_tomorrow(ctx, settings):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    now = datetime(2026, 12, 14, 21, 0, tzinfo=TZ)
    due = remind(ctx, "今天，哪件事让你想开始？", datetime(2026, 12, 14, 20, 20, tzinfo=TZ), action_goal["id"])
    remind(ctx, "今天，哪件事让你想开始？", datetime(2026, 12, 14, 23, 0, tzinfo=TZ), action_goal["id"])
    remind(ctx, "今天，哪件事让你想开始？", datetime(2026, 12, 15, 20, 20, tzinfo=TZ), action_goal["id"])
    remind(ctx, "今天，哪件事让你想开始？", datetime(2026, 12, 13, 20, 20, tzinfo=TZ), action_goal["id"])
    snoozed = remind(ctx, "今天，哪件事让你想开始？", datetime(2026, 12, 14, 19, 0, tzinfo=TZ), action_goal["id"])
    ctx.reminders.act(
        snoozed["id"],
        ReminderAction(action="snooze", snooze_until=now + timedelta(hours=2)),
        "test",
    )

    items = await ctx.reminders.today_view(now=now)
    assert [item["id"] for item in items] == [due["id"]]
    assert items[0]["title"] == "记录今天的行动延迟情况"


async def test_weekly_review_title_and_suppression(ctx, settings):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    now = datetime(2026, 12, 20, 21, 30, tzinfo=TZ)
    weekly = remind(ctx, "周复盘 · 缩短行动延迟", datetime(2026, 12, 20, 21, 0, tzinfo=TZ), action_goal["id"])

    items = await ctx.reminders.today_view(now=now)
    assert [item["id"] for item in items] == [weekly["id"]]
    assert items[0]["title"] == "回顾本周的行动延迟实践"


async def test_practice_nudge_window_progress_and_pause(ctx, settings):
    practice = goal(ctx, "建设并实践个人第二大脑")
    settings.practice_goal_id = practice["id"]
    due = datetime(2026, 12, 14, 20, 30, tzinfo=TZ)
    reminder = remind(ctx, "继续推进 AI 第二大脑", due, practice["id"], kind="rule")

    assert [item["id"] for item in await ctx.reminders.today_view(now=due + timedelta(minutes=10))] == [reminder["id"]]

    # Progress recorded that day hides it.
    ctx.db.execute(
        "INSERT INTO goal_updates(goal_id, kind, note, created_at) VALUES (?, 'progress', ?, ?)",
        (practice["id"], "当天实际推进", "2026-12-14T12:40:00Z"),
    )
    assert await ctx.reminders.today_view(now=due + timedelta(minutes=20)) == []

    # Paused goals are hidden even without progress.
    ctx.db.execute("UPDATE goals SET status = 'paused' WHERE id = ?", (practice["id"],))
    ctx.db.execute("DELETE FROM goal_updates WHERE goal_id = ?", (practice["id"],))
    assert await ctx.reminders.today_view(now=due + timedelta(minutes=30)) == []

    # Outside the practice window it is hidden.
    ctx.db.execute("UPDATE goals SET status = 'active' WHERE id = ?", (practice["id"],))
    assert await ctx.reminders.today_view(now=datetime(2026, 12, 13, 21, 0, tzinfo=TZ)) == []


async def test_not_started_and_thought_labels(ctx, settings, monkeypatch):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    now = datetime(2026, 12, 14, 21, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    fake = FakeClassifier(labels=["not_started"])
    enable(ctx, fake)

    first = ctx.records.create(RecordCreate(content="今天没有开始，先休息。"), "test")[0]
    reminder = remind(ctx, "今天，哪件事让你想开始？", now - timedelta(minutes=10), action_goal["id"])
    assert await ctx.reminders.today_view(now=now) == []

    # A pure thought does not close the reminder.
    ctx.records.delete(first["id"], "test")
    fake.labels = ["thought"]
    ctx.records.create(RecordCreate(content="我在想是不是应该开始写东西。"), "test")
    items = await ctx.reminders.today_view(now=now)
    assert [item["id"] for item in items] == [reminder["id"]]


async def test_weekly_review_label_suppresses_weekly_reminder(ctx, settings, monkeypatch):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    now = datetime(2026, 12, 20, 21, 30, tzinfo=TZ)
    use_clock(monkeypatch, now)
    enable(ctx, FakeClassifier(labels=["weekly_review_actual"]))
    ctx.records.create(RecordCreate(content="今天完成了本周复盘。"), "test")
    remind(ctx, "周复盘 · 缩短行动延迟", now - timedelta(minutes=30), action_goal["id"])
    assert await ctx.reminders.today_view(now=now) == []


async def test_cache_reuses_and_edit_reclassifies(ctx, settings, monkeypatch):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    now = datetime(2026, 12, 14, 21, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    fake = FakeClassifier(labels=["thought"])
    enable(ctx, fake)

    created = ctx.records.create(RecordCreate(content="一个普通想法"), "test")[0]
    remind(ctx, "今天，哪件事让你想开始？", now - timedelta(minutes=10), action_goal["id"])

    await ctx.reminders.today_view(now=now)
    await ctx.reminders.today_view(now=now)
    assert fake.calls == 1

    fake.labels = ["action_delay_monitoring"]
    ctx.records.update(created["id"], RecordUpdate(content="今天实际拖了两小时才动手"), "test")
    assert await ctx.reminders.today_view(now=now) == []
    assert fake.calls == 2

    ctx.records.delete(created["id"], "test")
    row = ctx.db.query_one(
        "SELECT 1 FROM record_classifications WHERE record_id = ?", (created["id"],)
    )
    assert row is None


async def test_cross_day_record_does_not_suppress_next_day(ctx, settings, monkeypatch):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    day1 = datetime(2026, 12, 14, 21, 0, tzinfo=TZ)
    use_clock(monkeypatch, day1)
    enable(ctx, FakeClassifier(labels=["action_delay_monitoring"]))
    ctx.records.create(RecordCreate(content="14 日实际拖延记录"), "test")
    await ctx.reminders.today_view(now=day1)

    day2 = datetime(2026, 12, 15, 21, 0, tzinfo=TZ)
    reminder = remind(ctx, "今天，哪件事让你想开始？", day2 - timedelta(minutes=10), action_goal["id"])
    assert [item["id"] for item in await ctx.reminders.today_view(now=day2)] == [reminder["id"]]


async def test_classifier_failure_and_timeout_keep_reminders(ctx, settings, monkeypatch):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    now = datetime(2026, 12, 14, 21, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    fake = FakeClassifier(error=True)
    enable(ctx, fake)
    ctx.records.create(RecordCreate(content="分类会失败的记录"), "test")
    reminder = remind(ctx, "今天，哪件事让你想开始？", now - timedelta(minutes=10), action_goal["id"])
    assert [item["id"] for item in await ctx.reminders.today_view(now=now)] == [reminder["id"]]

    # Timeout is also non-blocking and keeps the reminder.
    settings.classifier_total_timeout_seconds = 0.05
    slow = FakeClassifier(labels=["action_delay_monitoring"], sleep=0.2)
    enable(ctx, slow)
    ctx.records.create(RecordCreate(content="很慢的记录"), "test")
    assert [item["id"] for item in await ctx.reminders.today_view(now=now)] == [reminder["id"]]


async def test_concurrent_classification_runs_once(ctx, settings, monkeypatch):
    now = datetime(2026, 12, 14, 21, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    fake = FakeClassifier(labels=["thought"], sleep=0.05)
    enable(ctx, fake)
    ctx.records.create(RecordCreate(content="并发分类记录"), "test")

    await asyncio.gather(
        ctx.classifier.ensure_today(now),
        ctx.classifier.ensure_today(now),
        ctx.classifier.ensure_today(now),
    )
    assert fake.calls == 1


async def test_confidence_below_threshold_does_not_suppress(ctx, settings, monkeypatch):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    now = datetime(2026, 12, 14, 21, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    enable(ctx, FakeClassifier(labels=["action_delay_monitoring"], confidence=0.3))
    ctx.records.create(RecordCreate(content="不确定的记录"), "test")
    reminder = remind(ctx, "今天，哪件事让你想开始？", now - timedelta(minutes=10), action_goal["id"])
    assert [item["id"] for item in await ctx.reminders.today_view(now=now)] == [reminder["id"]]


async def test_default_list_keeps_future_items_and_maps_titles(ctx, settings):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    future = remind(
        ctx,
        "今天，哪件事让你想开始？",
        datetime(2026, 12, 16, 20, 20, tzinfo=TZ),
        action_goal["id"],
    )
    items = ctx.reminders.list(status="pending")
    assert [item["id"] for item in items] == [future["id"]]
    assert items[0]["title"] == "记录今天的行动延迟情况"
    assert await ctx.reminders.today_view(now=datetime(2026, 12, 14, 21, 0, tzinfo=TZ)) == []


async def test_api_today_parameter(monkeypatch, client, ctx, settings):
    import app.services.reminders as reminders_module

    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    remind(
        ctx,
        "今天，哪件事让你想开始？",
        datetime(2026, 12, 14, 20, 20, tzinfo=TZ),
        action_goal["id"],
    )
    remind(
        ctx,
        "今天，哪件事让你想开始？",
        datetime(2026, 12, 15, 20, 20, tzinfo=TZ),
        action_goal["id"],
    )
    monkeypatch.setattr(reminders_module, "now_utc", lambda: datetime(2026, 12, 14, 21, 0, tzinfo=TZ))

    today = client.get("/api/v1/reminders", params={"today": "true"})
    assert today.status_code == 200
    assert isinstance(today.json(), list)
    assert len(today.json()) == 1
    assert today.json()[0]["title"] == "记录今天的行动延迟情况"

    default = client.get("/api/v1/reminders", params={"status": "pending"}).json()
    assert len(default) == 2


async def test_ordinary_reminders_keep_no_due_overdue_and_snoozed(ctx, settings):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    now = datetime(2026, 12, 14, 21, 0, tzinfo=TZ)

    no_due = remind(ctx, "无日期普通提醒", now)
    ctx.db.execute("UPDATE reminders SET due_at = NULL WHERE id = ?", (no_due["id"],))
    overdue = remind(ctx, "昨天普通提醒", datetime(2026, 12, 13, 9, 0, tzinfo=TZ))
    snoozed = remind(ctx, "延后到期普通提醒", datetime(2026, 12, 14, 18, 0, tzinfo=TZ))
    ctx.db.execute(
        "UPDATE reminders SET status = 'snoozed', snooze_until = ? WHERE id = ?",
        (iso(now - timedelta(minutes=30)), snoozed["id"]),
    )
    future = remind(ctx, "未来普通提醒", now + timedelta(hours=2))
    snoozed_future = remind(ctx, "未来延后普通提醒", now + timedelta(hours=1), None)
    ctx.db.execute(
        "UPDATE reminders SET status = 'snoozed', snooze_until = ? WHERE id = ?",
        (iso(now + timedelta(hours=2)), snoozed_future["id"]),
    )
    practice_yesterday = remind(
        ctx, "今天，哪件事让你想开始？", datetime(2026, 12, 13, 20, 20, tzinfo=TZ), action_goal["id"]
    )

    items = await ctx.reminders.today_view(now=now)
    ids = {item["id"] for item in items}
    assert {no_due["id"], overdue["id"], snoozed["id"]} <= ids
    assert future["id"] not in ids
    assert snoozed_future["id"] not in ids
    assert practice_yesterday["id"] not in ids


async def test_both_practice_goals_paused_hide_reminders(ctx, settings):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    now = datetime(2026, 12, 14, 21, 0, tzinfo=TZ)
    reminder = remind(ctx, "今天，哪件事让你想开始？", now - timedelta(minutes=10), action_goal["id"])
    ctx.goals.update(action_goal["id"], GoalUpdate(status="paused"), "test")
    assert await ctx.reminders.today_view(now=now) == []

    practice = goal(ctx, "建设并实践个人第二大脑")
    settings.practice_goal_id = practice["id"]
    nudge = remind(ctx, "继续推进 AI 第二大脑", now, practice["id"], kind="rule")
    ctx.goals.update(practice["id"], GoalUpdate(status="completed"), "test")
    assert await ctx.reminders.today_view(now=now) == []


async def test_weekly_review_evidence_from_saturday_suppresses_sunday(ctx, settings, monkeypatch):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    saturday = datetime(2026, 12, 19, 20, 0, tzinfo=TZ)
    use_clock(monkeypatch, saturday)
    enable(ctx, FakeClassifier(labels=["weekly_review_actual"]))
    ctx.records.create(RecordCreate(content="周六完成本周行动延迟实践复盘"), "test")
    weekly = remind(ctx, "周复盘 · 缩短行动延迟", datetime(2026, 12, 20, 21, 0, tzinfo=TZ), action_goal["id"])

    await ctx.reminders.today_view(now=datetime(2026, 12, 19, 21, 0, tzinfo=TZ))
    assert await ctx.reminders.today_view(now=datetime(2026, 12, 20, 21, 30, tzinfo=TZ)) == []
    assert weekly["id"] not in {item["id"] for item in await ctx.reminders.today_view(now=datetime(2026, 12, 20, 21, 30, tzinfo=TZ))}


async def test_non_user_sources_are_not_sent_to_model(ctx, settings, monkeypatch):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    now = datetime(2026, 12, 14, 21, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    fake = FakeClassifier(labels=["action_delay_monitoring"])
    enable(ctx, fake)
    for source in ("codex", "notion", "system"):
        ctx.records.create(RecordCreate(content="今天拖了很久才动手", source=source), "test")
    reminder = remind(ctx, "今天，哪件事让你想开始？", now - timedelta(minutes=10), action_goal["id"])

    items = await ctx.reminders.today_view(now=now)
    assert [item["id"] for item in items] == [reminder["id"]]
    assert fake.calls == 0
    assert ctx.db.scalar("SELECT count(*) FROM record_classifications") == 0


async def test_secret_like_record_is_skipped_not_sent(ctx, settings, monkeypatch):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    now = datetime(2026, 12, 14, 21, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    fake = FakeClassifier(labels=["action_delay_monitoring"])
    enable(ctx, fake)
    ctx.records.create(RecordCreate(content="我的 key 是 sk-abcdefghijklmnopqrstuvwx，今天没有开始。"), "test")
    reminder = remind(ctx, "今天，哪件事让你想开始？", now - timedelta(minutes=10), action_goal["id"])

    items = await ctx.reminders.today_view(now=now)
    assert [item["id"] for item in items] == [reminder["id"]]
    assert fake.calls == 0
    row = ctx.db.query_one("SELECT status FROM record_classifications LIMIT 1")
    assert row["status"] == "skipped"

    redacted, secret = sanitize_text("邮箱 test@example.com 电话 13800138000 今天没有开始。")
    assert secret is False
    assert "test@example.com" not in redacted
    assert "13800138000" not in redacted


def test_practice_reminder_body_is_not_exposed(ctx, settings):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    due = datetime(2026, 12, 14, 20, 20, tzinfo=TZ)
    reminder, _ = ctx.reminders.create(
        ReminderCreate(
            title="今天，哪件事让你想开始？",
            body="今天，哪件事让你想开始？",
            due_at=due,
            goal_id=action_goal["id"],
        ),
        actor="test",
    )
    fetched = ctx.reminders.get(reminder["id"])
    assert fetched["title"] == "记录今天的行动延迟情况"
    assert fetched["body"] == ""
    assert ctx.reminders.list()[0]["body"] == ""


async def test_planner_creates_morning_preview_items(ctx, settings):
    action_goal = goal(ctx)
    practice = goal(ctx, "建设并实践个人第二大脑")
    settings.action_delay_goal_id = action_goal["id"]
    settings.practice_goal_id = practice["id"]
    settings.planner_enabled = True

    first = await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 14, 5, 30, tzinfo=TZ))
    assert len(first["created"]) == 2  # action delay + second brain preview
    second = await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 14, 5, 40, tzinfo=TZ))
    assert second["created"] == []
    assert len(second["existing"]) == 2
    rows = ctx.db.query("SELECT due_at, title FROM reminders WHERE meta LIKE '%plan_day%' ORDER BY due_at")
    assert {row["title"] for row in rows} == {"记录今天的行动延迟情况", "继续推进 AI 第二大脑"}
    assert all(row["due_at"].endswith("T22:00:00Z") for row in rows)  # 06:00 +08:00 == 22:00Z previous day


async def test_scheduler_registers_plan_jobs(ctx):
    from app.scheduler import Scheduler

    scheduler = Scheduler(ctx)
    scheduler.start()
    try:
        assert scheduler.scheduler.get_job("plan_catchup") is not None
        assert scheduler.scheduler.get_job("daily_plan") is not None
    finally:
        scheduler.shutdown()


async def test_confirmed_weekly_review_suppresses_sunday(ctx, settings):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    saturday = datetime(2026, 12, 19, 20, 0, tzinfo=TZ)
    review, _ = ctx.reviews.create("weekly", anchor=saturday, actor="test")
    ctx.reviews.confirm(review["id"], "本周行动延迟实践复盘", "test")
    remind(ctx, "周复盘 · 缩短行动延迟", datetime(2026, 12, 20, 21, 0, tzinfo=TZ), action_goal["id"])
    assert await ctx.reminders.today_view(now=datetime(2026, 12, 20, 21, 30, tzinfo=TZ)) == []


def test_paused_goal_reminders_hidden_from_pending_list(ctx, settings):
    action_goal = goal(ctx)
    settings.action_delay_goal_id = action_goal["id"]
    remind(ctx, "今天，哪件事让你想开始？", datetime(2026, 12, 14, 20, 20, tzinfo=TZ), action_goal["id"])
    assert len(ctx.reminders.list(status="pending")) == 1
    ctx.goals.update(action_goal["id"], GoalUpdate(status="paused"), "test")
    assert ctx.reminders.list(status="pending") == []
