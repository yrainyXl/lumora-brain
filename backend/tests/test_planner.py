"""Morning 06:00 plan library, plan extraction, completion and include_done."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.schemas import GoalCreate, RecordCreate, RecordUpdate, ReminderAction
from app.services.classifier import Classification

TZ = ZoneInfo("Asia/Shanghai")


class FakeExtractor:
    def __init__(self):
        self.calls: list[str] = []
        self.tasks_by_day: dict[str, list[dict]] = {}

    async def extract(self, records, day, goals):
        self.calls.append(day.isoformat())
        return self.tasks_by_day.get(day.isoformat(), [])


class FakeClassifier:
    def __init__(self, labels=None, goals=None, confidence=0.9, match_titles=None):
        self.labels = list(labels or [])
        self.goals = list(goals or [])
        self.confidence = confidence
        self.match_titles = list(match_titles or [])
        self.calls = 0

    async def classify(self, text, local_date, goals=None, candidates=None, history=None):
        self.calls += 1
        matched = [
            item["id"] for item in (candidates or [])
            if any(token in item["title"] for token in self.match_titles)
        ]
        return Classification(
            labels=list(self.labels), confidence=self.confidence, evidence="证据",
            model="fake", goals=list(self.goals), matched_tasks=matched,
        )


def use_clock(monkeypatch, now):
    import app.services.records as records_module

    monkeypatch.setattr(records_module, "now_utc", lambda: now)


def make_goal(ctx, title="缩短行动延迟", next_action=""):
    return ctx.goals.create(
        GoalCreate(type="project", title=title, next_action=next_action), "test"
    )[0]


def setup_goals(ctx, settings):
    action = make_goal(ctx)
    practice = make_goal(ctx, "建设并实践个人第二大脑")
    settings.action_delay_goal_id = action["id"]
    settings.practice_goal_id = practice["id"]
    settings.planner_enabled = True
    return action, practice


async def test_preview_then_ai_tasks_and_cache(ctx, settings, monkeypatch):
    action, practice = setup_goals(ctx, settings)
    extractor = FakeExtractor()
    ctx.planner.extractor = extractor

    preview = await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 14, 5, 30, tzinfo=TZ))
    assert len(preview["created"]) == 2
    assert preview["plan_tasks_created"] == 0

    items = await ctx.reminders.today_view(now=datetime(2026, 12, 14, 5, 45, tzinfo=TZ))
    assert {item["title"] for item in items} == {"记录今天的行动延迟情况", "继续推进 AI 第二大脑"}
    assert all(item["due_at"].endswith("T22:00:00Z") for item in items)  # 06:00+08

    use_clock(monkeypatch, datetime(2026, 12, 14, 5, 0, tzinfo=TZ))
    plan_record = ctx.records.create(
        RecordCreate(content="计划：吉他练习15分钟，C到G切换", source="api"),
        "test",
    )[0]
    extractor.tasks_by_day["2026-12-14"] = [
        {"title": "吉他练习15分钟", "goal_id": None, "source_ids": [plan_record["id"]],
         "confidence": 0.9}
    ]
    result = await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 14, 7, 0, tzinfo=TZ))
    assert result["plan_tasks_created"] == 1
    assert extractor.calls == ["2026-12-14"]
    task = ctx.db.query_one("SELECT * FROM reminders WHERE dedupe_key LIKE 'plan:2026-12-14:task:%'")
    assert task["kind"] == "rule"
    assert plan_record["id"] in task["source_ids"]
    assert task["due_at"] == "2026-12-13T22:00:00Z"

    again = await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 14, 7, 10, tzinfo=TZ))
    assert again["plan_tasks_created"] == 0
    assert extractor.calls == ["2026-12-14"]


async def test_weekly_plan_extraction_and_pure_interest(ctx, settings, monkeypatch):
    setup_goals(ctx, settings)
    extractor = FakeExtractor()
    ctx.planner.extractor = extractor
    use_clock(monkeypatch, datetime(2026, 12, 14, 6, 0, tzinfo=TZ))
    plan_record = ctx.records.create(
        RecordCreate(content="计划：吉他练习15分钟，C到G切换", source="api"),
        "test",
    )[0]
    extractor.tasks_by_day["2026-12-15"] = [
        {"title": "吉他练习15分钟", "source_ids": [plan_record["id"]], "confidence": 0.9},
        {"title": "C到G切换练习", "source_ids": [plan_record["id"]], "confidence": 0.8},
    ]
    result = await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 15, 7, 0, tzinfo=TZ))
    assert result["plan_tasks_created"] == 2
    titles = {
        row["title"]
        for row in ctx.db.query("SELECT title FROM reminders WHERE dedupe_key LIKE 'plan:2026-12-15:task:%'")
    }
    assert titles == {"吉他练习15分钟", "C到G切换练习"}

    # Pure interest: extractor returns no tasks; fixed items still exist.
    extractor.tasks_by_day["2026-12-16"] = []
    result = await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 16, 7, 0, tzinfo=TZ))
    assert result["plan_tasks_created"] == 0
    assert ctx.db.scalar("SELECT count(*) FROM reminders WHERE dedupe_key LIKE 'plan:2026-12-16:task:%'") == 0


async def test_other_goal_next_action_becomes_plan_item(ctx, settings):
    setup_goals(ctx, settings)
    guitar = make_goal(ctx, "吉他", "每天练习15分钟")
    result = await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 14, 5, 0, tzinfo=TZ))
    assert result["plan_tasks_created"] == 0
    row = ctx.db.query_one(
        "SELECT * FROM reminders WHERE title = ? AND meta LIKE ?",
        ("练习15分钟", '%"plan_kind":"goal_next_action"%'),
    )
    assert row is not None
    assert row["source_ids"] == "[]"


async def test_completion_includes_done_and_reverts_on_edit(ctx, settings, monkeypatch, client):
    action, practice = setup_goals(ctx, settings)
    guitar = make_goal(ctx, "吉他", "练习吉他")
    now = datetime(2026, 12, 14, 8, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    await ctx.planner.ensure_daily_plan(now=now)
    ctx.settings.classifier_enabled = True
    fake = FakeClassifier(
        labels=["practice_completed"], goals=[guitar["id"]], match_titles=["练习吉他"]
    )
    ctx.classifier.provider = fake

    record = ctx.records.create(
        RecordCreate(content="今天练了吉他15分钟", goal_id=guitar["id"], source="api"), "test"
    )[0]
    with_done = await ctx.reminders.today_view(
        now=datetime(2026, 12, 14, 9, 0, tzinfo=TZ), include_done=True
    )
    done = [item for item in with_done if item["status"] == "done"]
    assert len(done) == 1
    assert done[0]["title"] == "练习吉他"
    assert done[0]["resolved_at"] is not None
    assert done[0]["kind"] == "rule"
    assert done[0]["source_ids"] == [record["id"]]

    without_done = await ctx.reminders.today_view(
        now=datetime(2026, 12, 14, 9, 5, tzinfo=TZ), include_done=False
    )
    assert all(item["id"] != done[0]["id"] for item in without_done)

    # API contract: same array fields, include_done returns the completed item.
    import app.services.reminders as reminders_module

    monkeypatch.setattr(reminders_module, "now_utc", lambda: datetime(2026, 12, 14, 9, 10, tzinfo=TZ))
    response = client.get(
        "/api/v1/reminders",
        params={"status": "pending", "today": "true", "include_done": "true"},
    )
    assert response.status_code == 200
    body = response.json()
    completed = [item for item in body if item["id"] == done[0]["id"]]
    assert completed and completed[0]["status"] == "done"
    required = {
        "id", "kind", "title", "body", "reason", "source_ids", "priority", "status",
        "due_at", "recurrence", "snooze_until", "goal_id", "requires_confirmation",
        "feedback", "push_state", "created_at", "updated_at", "resolved_at", "is_due",
    }
    assert required <= set(completed[0])

    # Editing the evidence record reopens the task.
    fake.labels = ["thought"]
    fake.goals = []
    fake.match_titles = []
    ctx.records.update(record["id"], RecordUpdate(content="只是想了想，没有练"), "test")
    reopened = await ctx.reminders.today_view(
        now=datetime(2026, 12, 14, 9, 20, tzinfo=TZ), include_done=True
    )
    target = [item for item in reopened if item["id"] == done[0]["id"]]
    assert target and target[0]["status"] == "pending"


async def test_plan_edit_and_delete_supersede_tasks(ctx, settings, monkeypatch):
    setup_goals(ctx, settings)
    extractor = FakeExtractor()
    ctx.planner.extractor = extractor
    now = datetime(2026, 12, 14, 6, 30, tzinfo=TZ)
    use_clock(monkeypatch, now)
    plan_record = ctx.records.create(
        RecordCreate(content="计划：吉他练习15分钟", source="api"), "test"
    )[0]
    extractor.tasks_by_day["2026-12-14"] = [
        {"title": "吉他练习15分钟", "source_ids": [plan_record["id"]], "confidence": 0.9}
    ]
    await ctx.planner.ensure_daily_plan(now=now)
    old = ctx.db.query_one("SELECT * FROM reminders WHERE dedupe_key LIKE 'plan:2026-12-14:task:%'")

    extractor.tasks_by_day["2026-12-14"] = [
        {"title": "C到G切换练习", "source_ids": [plan_record["id"]], "confidence": 0.9}
    ]
    ctx.records.update(plan_record["id"], RecordUpdate(content="计划：C到G切换"), "test")
    await ctx.planner.ensure_daily_plan(now=now)
    old_row = ctx.db.query_one("SELECT status FROM reminders WHERE id = ?", (old["id"],))
    assert old_row["status"] == "ignored"
    new = ctx.db.query_one("SELECT * FROM reminders WHERE status = 'pending' AND dedupe_key LIKE 'plan:2026-12-14:task:%'")
    assert new["title"] == "C到G切换练习"

    ctx.records.delete(plan_record["id"], "test")
    await ctx.planner.ensure_daily_plan(now=now)
    assert ctx.db.scalar(
        "SELECT count(*) FROM reminders WHERE status = 'pending' AND dedupe_key LIKE 'plan:2026-12-14:task:%'"
    ) == 0


async def test_no_ai_fallback_keeps_fixed_and_next_action(ctx, settings):
    setup_goals(ctx, settings)
    make_goal(ctx, "吉他", "练习吉他")
    ctx.planner.extractor = None
    result = await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 14, 7, 0, tzinfo=TZ))
    assert result["plan_tasks_created"] == 0
    titles = {
        row["title"]
        for row in ctx.db.query("SELECT title FROM reminders WHERE meta LIKE '%plan_day%'")
    }
    assert {"记录今天的行动延迟情况", "继续推进 AI 第二大脑", "练习吉他"} <= titles


async def test_self_monitoring_completes_action_delay_plan(ctx, settings, monkeypatch):
    action, practice = setup_goals(ctx, settings)
    now = datetime(2026, 12, 14, 8, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    await ctx.planner.ensure_daily_plan(now=now)
    ctx.settings.classifier_enabled = True
    ctx.classifier.provider = FakeClassifier(labels=["action_delay_monitoring"], match_titles=["记录今天的行动延迟情况"])
    ctx.records.create(RecordCreate(content="今天又没行动，感到有点沮丧", source="api"), "test")

    items = await ctx.reminders.today_view(
        now=datetime(2026, 12, 14, 9, 0, tzinfo=TZ), include_done=True
    )
    done = [item for item in items if item["status"] == "done" and item["title"] == "记录今天的行动延迟情况"]
    assert len(done) == 1
    assert done[0]["resolved_at"] is not None


async def test_weekly_plan_is_not_completion(ctx, settings, monkeypatch):
    action, practice = setup_goals(ctx, settings)
    guitar = make_goal(ctx, "吉他", "练习吉他")
    now = datetime(2026, 12, 14, 8, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    await ctx.planner.ensure_daily_plan(now=now)
    ctx.settings.classifier_enabled = True
    ctx.classifier.provider = FakeClassifier(labels=["weekly_plan"], goals=[guitar["id"]])
    ctx.records.create(
        RecordCreate(content="计划：练习吉他15分钟", goal_id=guitar["id"]), "test"
    )

    items = await ctx.reminders.today_view(
        now=datetime(2026, 12, 14, 9, 0, tzinfo=TZ), include_done=True
    )
    task = [item for item in items if item["title"] == "练习吉他"]
    assert task and task[0]["status"] == "pending"


async def test_sunday_preview_has_three_fixed_items(ctx, settings):
    setup_goals(ctx, settings)
    now = datetime(2026, 12, 20, 5, 30, tzinfo=TZ)
    await ctx.planner.ensure_daily_plan(now=now)
    items = await ctx.reminders.today_view(now=now)
    assert {item["title"] for item in items} == {
        "记录今天的行动延迟情况",
        "继续推进 AI 第二大脑",
        "回顾本周的行动延迟实践",
    }


async def test_multi_goal_completion_and_cross_day(ctx, settings, monkeypatch):
    setup_goals(ctx, settings)
    guitar = make_goal(ctx, "吉他", "练习吉他")
    reading = make_goal(ctx, "阅读", "阅读20分钟")
    now = datetime(2026, 12, 14, 8, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    await ctx.planner.ensure_daily_plan(now=now)
    ctx.settings.classifier_enabled = True
    ctx.classifier.provider = FakeClassifier(
        labels=["practice_completed"], goals=[guitar["id"], reading["id"]],
        match_titles=["练习吉他", "阅读20分钟"],
    )
    ctx.records.create(RecordCreate(content="今天练了吉他并读了20分钟书", source="api"), "test")

    items = await ctx.reminders.today_view(
        now=datetime(2026, 12, 14, 9, 0, tzinfo=TZ), include_done=True
    )
    done_titles = {item["title"] for item in items if item["status"] == "done"}
    # Two matched candidates are ambiguous; unique evidence is required.
    assert done_titles == set()

    # Cross-day: next day does not show yesterday's completion or tasks.
    next_day = await ctx.reminders.today_view(
        now=datetime(2026, 12, 15, 9, 0, tzinfo=TZ), include_done=True
    )
    assert all(item["status"] != "done" for item in next_day)


async def test_stable_order_and_shanghai_date(ctx, settings, monkeypatch):
    setup_goals(ctx, settings)
    # 16:30 UTC on 12/13 is 00:30 on 12/14 in Shanghai.
    now_utc = datetime(2026, 12, 13, 16, 30, tzinfo=timezone.utc)
    await ctx.planner.ensure_daily_plan(now=now_utc)
    use_clock(monkeypatch, now_utc)
    before = await ctx.reminders.today_view(now=now_utc)
    ids_before = [item["id"] for item in before]
    assert {item["title"] for item in before} == {"记录今天的行动延迟情况", "继续推进 AI 第二大脑"}

    ctx.settings.classifier_enabled = True
    ctx.classifier.provider = FakeClassifier(labels=["action_delay_monitoring"], match_titles=["记录今天的行动延迟情况"])
    ctx.records.create(RecordCreate(content="今天观察到自己又拖延了", source="api"), "test")

    with_done = await ctx.reminders.today_view(now=now_utc, include_done=True)
    assert [item["id"] for item in with_done] == ids_before  # completion does not reorder
    assert sum(1 for item in with_done if item["status"] == "done") == 1

    without_done = await ctx.reminders.today_view(now=now_utc, include_done=False)
    done_ids = {item["id"] for item in with_done if item["status"] == "done"}
    assert [item["id"] for item in without_done] == [i for i in ids_before if i not in done_ids]
