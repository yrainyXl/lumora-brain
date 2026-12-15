"""Review corrections: long-term planner, specific matching, evidence, E2E."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.schemas import GoalCreate, GoalUpdate, RecordCreate
from app.services.classifier import Classification
from app.services.planner import PlanError, extract_scheduled_actions

TZ = ZoneInfo("Asia/Shanghai")


class FakeExtractor:
    def __init__(self):
        self.calls: list[str] = []
        self.tasks_by_day: dict[str, list[dict]] = {}
        self.fail = False

    async def extract(self, records, day, goals):
        self.calls.append(day.isoformat())
        if self.fail:
            raise PlanError("timeout")
        return self.tasks_by_day.get(day.isoformat(), [])


class FakeClassifier:
    def __init__(self, labels=None, goals=None, match_titles=None):
        self.labels = list(labels or [])
        self.goals = list(goals or [])
        self.match_titles = list(match_titles or [])

    async def classify(self, text, local_date, goals=None, candidates=None, history=None):
        matched = [
            item["id"] for item in (candidates or [])
            if any(token in item["title"] for token in self.match_titles)
        ]
        return Classification(
            labels=list(self.labels), confidence=0.9, evidence="合成证据",
            model="fake", goals=list(self.goals), matched_tasks=matched,
        )


def use_clock(monkeypatch, now):
    import app.services.records as records_module

    monkeypatch.setattr(records_module, "now_utc", lambda: now)


def goals(ctx, settings):
    action = ctx.goals.create(GoalCreate(type="project", title="缩短行动延迟"), "t")[0]
    practice = ctx.goals.create(GoalCreate(type="project", title="建设并实践个人第二大脑"), "t")[0]
    settings.action_delay_goal_id = action["id"]
    settings.practice_goal_id = practice["id"]
    settings.planner_enabled = True
    return action, practice


async def test_next_action_weekday_extraction(ctx, settings):
    assert extract_scheduled_actions(
        "本周二练C-G，周四分解", datetime(2026, 12, 14).date(), datetime(2026, 12, 15).date()
    ) == ["练C-G"]
    assert extract_scheduled_actions(
        "本周二练C-G，周四分解", datetime(2026, 12, 14).date(), datetime(2026, 12, 17).date()
    ) == ["分解"]


async def test_goal_next_action_only_on_scheduled_day(ctx, settings):
    goals(ctx, settings)
    guitar = ctx.goals.create(
        GoalCreate(type="project", title="吉他", next_action="本周二练C-G，周四分解"), "t"
    )[0]
    ctx.db.execute(
        "UPDATE goals SET created_at = '2026-12-14T00:00:00Z' WHERE id = ?", (guitar["id"],)
    )
    await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 15, 7, 0, tzinfo=TZ))
    tuesday = {
        row["title"] for row in ctx.db.query(
            "SELECT title FROM reminders WHERE goal_id = ? AND status = 'pending'", (guitar["id"],)
        )
    }
    assert tuesday == {"练C-G"}

    await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 16, 7, 0, tzinfo=TZ))
    wednesday = {
        row["title"] for row in ctx.db.query(
            "SELECT title FROM reminders WHERE goal_id = ? AND status = 'pending'", (guitar["id"],)
        )
    }
    assert wednesday == set()


async def test_specific_task_matching_does_not_complete_all_goal_tasks(ctx, settings, monkeypatch):
    goals(ctx, settings)
    guitar = ctx.goals.create(
        GoalCreate(type="project", title="吉他", next_action="每天练吉他15分钟"), "t"
    )[0]
    now = datetime(2026, 12, 14, 8, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    extractor = FakeExtractor()
    extractor.tasks_by_day["2026-12-14"] = [
        {"title": "分解", "goal_id": guitar["id"], "source_ids": ["rec_syn"], "confidence": 0.9}
    ]
    ctx.planner.extractor = extractor
    plan = ctx.records.create(
        RecordCreate(content="计划：分解练习", source="api"), "t"
    )[0]
    await ctx.planner.ensure_daily_plan(now=now)
    ctx.settings.classifier_enabled = True
    # Ensure the extracted task points at the synthetic record.
    ctx.db.execute(
        "UPDATE reminders SET source_ids = ? WHERE title = '分解练习'",
        (f'["{plan["id"]}"]',),
    )
    ctx.classifier.provider = FakeClassifier(
        labels=["practice_completed"], goals=[guitar["id"]], match_titles=["练吉他15分钟"]
    )
    ctx.records.create(RecordCreate(content="今天练了吉他15分钟", source="api"), "t")
    items = await ctx.reminders.today_view(now=datetime(2026, 12, 14, 9, 0, tzinfo=TZ), include_done=True)
    done = {item["title"] for item in items if item["status"] == "done"}
    assert done == {"练吉他15分钟"}
    assert any(item["title"] == "分解" and item["status"] == "pending" for item in items)


async def test_weekly_review_uses_whole_week_evidence(ctx, settings, monkeypatch):
    action, practice = goals(ctx, settings)
    saturday = datetime(2026, 12, 19, 20, 0, tzinfo=TZ)
    use_clock(monkeypatch, saturday)
    ctx.settings.classifier_enabled = True
    ctx.classifier.provider = FakeClassifier(labels=["weekly_review_actual"])
    record = ctx.records.create(RecordCreate(content="本周行动延迟实践复盘完成", source="api"), "t")[0]
    await ctx.reminders.today_view(now=saturday)
    assert ctx.db.query_one(
        "SELECT 1 FROM record_classifications WHERE record_id = ? AND labels LIKE '%weekly_review_actual%'",
        (record["id"],),
    ) is not None

    sunday = datetime(2026, 12, 20, 9, 0, tzinfo=TZ)
    items = await ctx.reminders.today_view(now=sunday, include_done=True)
    weekly = [item for item in items if item["title"] == "回顾本周的行动延迟实践"]
    assert weekly and weekly[0]["status"] == "done"
    assert weekly[0]["source_ids"] == [record["id"]]
    assert weekly[0]["resolved_at"] == record["created_at"]


async def test_after_practice_window_other_plans_still_work(ctx, settings, monkeypatch):
    goals(ctx, settings)  # fixed items only for 12/14-20
    guitar = ctx.goals.create(
        GoalCreate(type="project", title="吉他", next_action="每天练习15分钟"), "t"
    )[0]
    now = datetime(2026, 12, 21, 7, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    result = await ctx.planner.ensure_daily_plan(now=now)
    assert result["in_window"] is False
    task = ctx.db.query_one(
        "SELECT * FROM reminders WHERE goal_id = ? AND status = 'pending'", (guitar["id"],)
    )
    assert task is not None and task["title"] == "练习15分钟"
    fixed = ctx.db.scalar(
        "SELECT count(*) FROM reminders WHERE dedupe_key LIKE 'plan:2026-12-21:fixed:%'"
    )
    assert fixed == 0

    ctx.settings.classifier_enabled = True
    ctx.classifier.provider = FakeClassifier(labels=["thought"])
    ctx.records.create(RecordCreate(content="今天只是想了想", source="api"), "t")
    classified = await ctx.reminders.today_view(now=datetime(2026, 12, 21, 9, 0, tzinfo=TZ))
    assert any(item["id"] == task["id"] for item in classified)


async def test_extractor_error_cooldown(ctx, settings, monkeypatch):
    goals(ctx, settings)
    now = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    ctx.records.create(RecordCreate(content="计划：练习吉他", source="api"), "t")
    extractor = FakeExtractor()
    extractor.fail = True
    ctx.planner.extractor = extractor
    first = await ctx.planner.ensure_daily_plan(now=now)
    second = await ctx.planner.ensure_daily_plan(now=now)
    assert first["errors"] == 1
    assert second["errors"] == 1
    assert extractor.calls == ["2026-12-14"]  # cooldown prevents repeat charge


async def test_sensitive_next_action_not_planned(ctx, settings, monkeypatch):
    goals(ctx, settings)
    guitar = ctx.goals.create(
        GoalCreate(type="project", title="吉他", next_action="sk-abcdefghijklmnopqrstuvwx 练习吉他"), "t"
    )[0]
    await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 14, 7, 0, tzinfo=TZ))
    assert ctx.db.scalar(
        "SELECT count(*) FROM reminders WHERE goal_id = ? AND status = 'pending'", (guitar["id"],)
    ) == 0


async def test_pause_cancels_and_reactivates_plan(ctx, settings):
    goals(ctx, settings)
    guitar = ctx.goals.create(
        GoalCreate(type="project", title="吉他", next_action="每天练习15分钟"), "t"
    )[0]
    await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 14, 7, 0, tzinfo=TZ))
    task = ctx.db.query_one(
        "SELECT * FROM reminders WHERE goal_id = ? AND status = 'pending'", (guitar["id"],)
    )
    ctx.goals.update(guitar["id"], GoalUpdate(status="paused"), "t")
    assert ctx.db.query_one("SELECT status FROM reminders WHERE id = ?", (task["id"],))["status"] == "ignored"
    await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 14, 8, 0, tzinfo=TZ))
    assert ctx.db.query_one("SELECT status FROM reminders WHERE id = ?", (task["id"],))["status"] == "ignored"
    ctx.goals.update(guitar["id"], GoalUpdate(status="active"), "t")
    await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 14, 9, 0, tzinfo=TZ))
    assert ctx.db.query_one("SELECT status FROM reminders WHERE id = ?", (task["id"],))["status"] == "pending"


async def test_end_to_end_synthetic_week_plan(ctx, settings, monkeypatch):
    goals(ctx, settings)
    monday = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)
    use_clock(monkeypatch, monday)
    plan = ctx.records.create(
        RecordCreate(content="本周二练C-G，周四分解", source="api"), "t"
    )[0]
    extractor = FakeExtractor()
    extractor.tasks_by_day["2026-12-15"] = [
        {"title": "练C-G", "goal_id": None, "source_ids": [plan["id"]], "confidence": 0.9}
    ]
    extractor.tasks_by_day["2026-12-17"] = [
        {"title": "分解", "goal_id": None, "source_ids": [plan["id"]], "confidence": 0.9}
    ]
    ctx.planner.extractor = extractor

    await ctx.planner.ensure_daily_plan(now=monday)
    monday_items = await ctx.reminders.today_view(now=monday)
    assert not any(item["title"] in {"练C-G", "分解"} for item in monday_items)

    tuesday = datetime(2026, 12, 15, 7, 0, tzinfo=TZ)
    await ctx.planner.ensure_daily_plan(now=tuesday)
    tuesday_items = await ctx.reminders.today_view(now=tuesday)
    task = next(item for item in tuesday_items if item["title"] == "练C-G")
    assert not any(item["title"] == "分解" for item in tuesday_items)

    use_clock(monkeypatch, datetime(2026, 12, 15, 8, 0, tzinfo=TZ))
    ctx.settings.classifier_enabled = True
    ctx.classifier.provider = FakeClassifier(labels=["practice_completed"], match_titles=["C-G"])
    done_record = ctx.records.create(RecordCreate(content="今天练完C-G切换", source="api"), "t")[0]
    with_done = await ctx.reminders.today_view(now=datetime(2026, 12, 15, 9, 0, tzinfo=TZ), include_done=True)
    done = next(item for item in with_done if item["id"] == task["id"])
    assert done["status"] == "done"
    assert done["source_ids"] == [done_record["id"]]
    assert done["resolved_at"] == done_record["created_at"]

    pending = await ctx.reminders.today_view(now=datetime(2026, 12, 15, 9, 5, tzinfo=TZ))
    assert all(item["id"] != task["id"] for item in pending)

    thursday = datetime(2026, 12, 17, 7, 0, tzinfo=TZ)
    await ctx.planner.ensure_daily_plan(now=thursday)
    thursday_items = await ctx.reminders.today_view(now=thursday)
    assert any(item["title"] == "分解" for item in thursday_items)
    assert not any(item["title"] == "练C-G" for item in thursday_items)


async def test_same_plan_from_goal_and_record_is_deduped(ctx, settings, monkeypatch):
    goals(ctx, settings)
    guitar = ctx.goals.create(
        GoalCreate(type="project", title="吉他", next_action="每天练吉他"), "t"
    )[0]
    now = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    extractor = FakeExtractor()
    ctx.planner.extractor = extractor
    plan = ctx.records.create(RecordCreate(content="本周每天练吉他", source="api"), "t")[0]
    extractor.tasks_by_day["2026-12-14"] = [
        {"title": "练吉他", "goal_id": guitar["id"], "source_ids": [plan["id"]], "confidence": 0.9}
    ]
    await ctx.planner.ensure_daily_plan(now=now)
    rows = ctx.db.query("SELECT * FROM reminders WHERE title = '练吉他'")
    assert len(rows) == 1
    assert guitar["id"] not in rows[0]["source_ids"]
    assert plan["id"] in rows[0]["source_ids"]


async def test_sensitive_plan_record_is_not_sent(ctx, settings, monkeypatch):
    goals(ctx, settings)
    now = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    extractor = FakeExtractor()
    ctx.planner.extractor = extractor
    ctx.records.create(
        RecordCreate(content="sk-abcdefghijklmnopqrstuvwx 本周每天练吉他", source="api"), "t"
    )
    await ctx.planner.ensure_daily_plan(now=now)
    assert extractor.calls == []
    assert ctx.db.scalar("SELECT count(*) FROM reminders WHERE meta LIKE '%plan_task%'") == 0


async def test_today_skips_foreign_plan_day_without_goal(ctx, settings):
    from app.schemas import ReminderCreate

    now = datetime(2026, 12, 15, 9, 0, tzinfo=TZ)
    yesterday = datetime(2026, 12, 14, 18, 0, tzinfo=TZ)
    reminder, _ = ctx.reminders.create(
        ReminderCreate(title="昨日无目标计划", due_at=yesterday),
        actor="test", kind="rule",
        dedupe_key="plan:2026-12-14:task:foreign",
        source_ids=[], meta={"plan_day": "2026-12-14", "plan_kind": "plan_task"},
    )
    assert all(item["id"] != reminder["id"] for item in await ctx.reminders.today_view(now=now, include_done=True))


async def test_fixed_plan_source_ids_empty_and_reactivate(ctx, settings):
    action, practice = goals(ctx, settings)
    now = datetime(2026, 12, 14, 5, 30, tzinfo=TZ)
    await ctx.planner.ensure_daily_plan(now=now)
    fixed = ctx.db.query_one(
        "SELECT * FROM reminders WHERE dedupe_key = 'plan:2026-12-14:fixed:action_delay'"
    )
    assert fixed["source_ids"] == "[]"

    ctx.goals.update(action["id"], GoalUpdate(status="paused"), "t")
    assert ctx.db.query_one("SELECT status FROM reminders WHERE id = ?", (fixed["id"],))["status"] == "ignored"
    await ctx.planner.ensure_daily_plan(now=now)
    ctx.goals.update(action["id"], GoalUpdate(status="active"), "t")
    await ctx.planner.ensure_daily_plan(now=now)
    row = ctx.db.query_one("SELECT status, source_ids FROM reminders WHERE id = ?", (fixed["id"],))
    assert row["status"] == "pending"
    assert row["source_ids"] == "[]"


async def test_explicit_record_weekday_includes_thursday(ctx, settings, monkeypatch):
    goals(ctx, settings)
    monday = datetime(2026, 12, 14, 8, 0, tzinfo=TZ)
    use_clock(monkeypatch, monday)
    record = ctx.records.create(
        RecordCreate(
            content="我的周计划：本周二练习吉他 C 到 G 的和弦切换十五分钟，周四练分解和弦。",
            source="api",
        ),
        "t",
    )[0]
    ctx.planner.extractor = None  # deterministic parser must cover explicit weekdays

    tuesday = datetime(2026, 12, 15, 7, 0, tzinfo=TZ)
    await ctx.planner.ensure_daily_plan(now=tuesday)
    tuesday_titles = {
        row["title"] for row in ctx.db.query(
            "SELECT title FROM reminders WHERE status = 'pending' AND source_ids LIKE ?",
            (f'%{record["id"]}%',),
        )
    }
    assert any("C 到 G" in title for title in tuesday_titles)
    assert "练分解和弦" not in tuesday_titles

    thursday = datetime(2026, 12, 17, 7, 0, tzinfo=TZ)
    await ctx.planner.ensure_daily_plan(now=thursday)
    thursday_titles = {
        row["title"] for row in ctx.db.query(
            "SELECT title FROM reminders WHERE status = 'pending' AND source_ids LIKE ?",
            (f'%{record["id"]}%',),
        )
    }
    assert "练分解和弦" in thursday_titles
    assert not any("C 到 G" in title for title in thursday_titles)


async def test_completed_and_self_observation_are_not_planned(ctx, settings, monkeypatch):
    goals(ctx, settings)
    now = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    extractor = FakeExtractor()
    extractor.tasks_by_day["2026-12-14"] = [
        {"title": "我已经练了15分钟吉他", "source_ids": ["rec_syn"], "confidence": 0.9}
    ]
    ctx.planner.extractor = extractor
    ctx.records.create(
        RecordCreate(content="我今天已经练了15分钟吉他，专门练习了从 C 到 G 的和弦切换。", source="api"),
        "t",
    )
    await ctx.planner.ensure_daily_plan(now=now)
    assert ctx.db.scalar("SELECT count(*) FROM reminders WHERE meta LIKE '%plan_task%'") == 0
    assert extractor.calls == []

    ctx.records.create(
        RecordCreate(content="今天担心同事挑出我的方案漏洞，坐了半小时也没有开始改稿。", source="api"),
        "t",
    )
    await ctx.planner.ensure_daily_plan(now=now)
    assert ctx.db.scalar("SELECT count(*) FROM reminders WHERE meta LIKE '%plan_task%'") == 0
    assert extractor.calls == []


async def test_mixed_record_keeps_only_future_plan(ctx, settings, monkeypatch):
    goals(ctx, settings)
    now = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    ctx.records.create(
        RecordCreate(
            content="今天已经练了15分钟，明天练C-G切换。", source="api"
        ),
        "t",
    )
    await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 15, 7, 0, tzinfo=TZ))
    titles = {
        row["title"] for row in ctx.db.query(
            "SELECT title FROM reminders WHERE status = 'pending' AND meta LIKE '%plan_task%'"
        )
    }
    assert "练C-G切换" in titles
    assert all("已经练了" not in title for title in titles)


async def test_model_output_completed_clause_is_rejected(ctx, settings, monkeypatch):
    goals(ctx, settings)
    now = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    extractor = FakeExtractor()
    extractor.tasks_by_day["2026-12-14"] = [
        {"title": "我已经练了15分钟吉他", "source_ids": ["rec_syn"], "confidence": 0.9}
    ]
    ctx.planner.extractor = extractor
    ctx.records.create(RecordCreate(content="计划：练习吉他", source="api"), "t")
    await ctx.planner.ensure_daily_plan(now=now)
    assert ctx.db.scalar("SELECT count(*) FROM reminders WHERE meta LIKE '%plan_task%'") == 0


async def test_unexecuted_intention_not_planned_but_still_classified(ctx, settings, monkeypatch):
    goals(ctx, settings)
    monday = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)
    use_clock(monkeypatch, monday)
    extractor = FakeExtractor()
    extractor.tasks_by_day["2026-12-14"] = [
        {"title": "下午练吉他", "source_ids": ["rec_syn"], "confidence": 0.9}
    ]
    ctx.planner.extractor = extractor
    ctx.settings.classifier_enabled = True
    ctx.classifier.provider = FakeClassifier(labels=["thought"])
    record = ctx.records.create(
        RecordCreate(content="我打算下午练吉他，但还没练。", source="api"), "t"
    )[0]
    await ctx.reminders.today_view(now=monday)
    assert ctx.db.scalar("SELECT count(*) FROM reminders WHERE meta LIKE '%plan_task%'") == 0
    assert extractor.calls == []
    assert ctx.db.query_one(
        "SELECT 1 FROM record_classifications WHERE record_id = ?", (record["id"],)
    ) is not None

    thursday = datetime(2026, 12, 17, 7, 0, tzinfo=TZ)
    await ctx.planner.ensure_daily_plan(now=thursday)
    assert ctx.db.scalar(
        "SELECT count(*) FROM reminders WHERE status = 'pending' AND meta LIKE '%plan_task%'"
    ) == 0


async def test_relative_today_afternoon_is_not_reextracted_next_day(ctx, settings, monkeypatch):
    goals(ctx, settings)
    monday = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)
    use_clock(monkeypatch, monday)
    extractor = FakeExtractor()
    extractor.tasks_by_day["2026-12-14"] = [
        {"title": "下午练吉他", "source_ids": ["rec_syn"], "confidence": 0.9}
    ]
    ctx.planner.extractor = extractor
    ctx.records.create(RecordCreate(content="我打算下午练吉他。", source="api"), "t")
    await ctx.planner.ensure_daily_plan(now=monday)
    assert ctx.db.scalar(
        "SELECT count(*) FROM reminders WHERE status = 'pending' AND title = '下午练吉他'"
    ) == 1

    for day in (15, 17):
        await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, day, 7, 0, tzinfo=TZ))
        assert ctx.db.scalar(
            "SELECT count(*) FROM reminders WHERE status = 'pending' AND title = '下午练吉他'"
        ) == 0


async def test_mixed_unexecuted_keeps_only_explicit_future(ctx, settings, monkeypatch):
    goals(ctx, settings)
    monday = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)
    use_clock(monkeypatch, monday)
    ctx.records.create(
        RecordCreate(
            content="我打算下午练吉他，但还没练；明天练C-G切换。", source="api"
        ),
        "t",
    )
    await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 15, 7, 0, tzinfo=TZ))
    titles = {
        row["title"] for row in ctx.db.query(
            "SELECT title FROM reminders WHERE status = 'pending' AND meta LIKE '%plan_task%'"
        )
    }
    assert "练C-G切换" in titles
    assert all("下午练吉他" not in title for title in titles)


async def test_full_action_segment_not_duration_only(ctx, settings, monkeypatch):
    goals(ctx, settings)
    now = datetime(2026, 12, 14, 9, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    ctx.records.create(
        RecordCreate(
            content="今天计划花25分钟，梳理一下我的阳台花园采购清单，确定需要购买的种子",
            source="api",
        ),
        "t",
    )
    await ctx.planner.ensure_daily_plan(now=now)
    tasks = [
        row["title"] for row in ctx.db.query(
            "SELECT title FROM reminders WHERE status = 'pending' AND meta LIKE '%plan_task%'"
        )
    ]
    assert len(tasks) == 1
    assert "25分钟" in tasks[0]
    assert "阳台花园采购清单" in tasks[0]
    assert "种子" in tasks[0]
    assert tasks[0] != "计划花25分钟"


async def test_duration_only_is_not_a_task(ctx, settings, monkeypatch):
    goals(ctx, settings)
    now = datetime(2026, 12, 14, 9, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    ctx.records.create(RecordCreate(content="今天计划花25分钟", source="api"), "t")
    await ctx.planner.ensure_daily_plan(now=now)
    assert ctx.db.scalar(
        "SELECT count(*) FROM reminders WHERE status = 'pending' AND meta LIKE '%plan_task%'"
    ) == 0


async def test_completed_garden_statement_and_observe_decision_are_not_tasks(ctx, settings, monkeypatch):
    goals(ctx, settings)
    now = datetime(2026, 12, 14, 10, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    ctx.records.create(
        RecordCreate(
            content="今天完成花园的清单整理，目前决定先观察一周再考虑下一步",
            source="api",
        ),
        "t",
    )
    await ctx.planner.ensure_daily_plan(now=now)
    assert ctx.db.scalar(
        "SELECT count(*) FROM reminders WHERE status = 'pending' AND meta LIKE '%plan_task%'"
    ) == 0


async def test_unknown_weekday_does_not_fall_back_daily(ctx, settings, monkeypatch):
    goals(ctx, settings)
    guitar = ctx.goals.create(
        GoalCreate(type="project", title="吉他", next_action="周八练吉他"), "t"
    )[0]
    await ctx.planner.ensure_daily_plan(now=datetime(2026, 12, 14, 9, 0, tzinfo=TZ))
    assert ctx.db.scalar(
        "SELECT count(*) FROM reminders WHERE status = 'pending' AND goal_id = ?",
        (guitar["id"],),
    ) == 0


class RecordingClassifier:
    def __init__(self, match_titles=None):
        self.calls = 0
        self.seen_candidates = []
        self.seen_history = []
        self.match_titles = list(match_titles or [])

    async def classify(self, text, local_date, goals=None, candidates=None, history=None):
        self.calls += 1
        self.seen_candidates.append(list(candidates or []))
        self.seen_history.append(list(history or []))
        matched = [
            item["id"] for item in (candidates or [])
            if any(token in item["title"] for token in self.match_titles)
        ]
        return Classification(
            labels=["thought"], confidence=0.9, evidence="合成证据", model="fake",
            goals=[], matched_tasks=matched,
        )


async def test_candidate_change_reclassifies_cache(ctx, settings, monkeypatch):
    from app.schemas import ReminderCreate

    now = datetime(2026, 12, 14, 8, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    ctx.settings.classifier_enabled = True
    fake = RecordingClassifier()
    ctx.classifier.provider = fake
    ctx.records.create(RecordCreate(content="今天只是想了想", source="api"), "t")
    await ctx.reminders.today_view(now=now)
    assert fake.calls == 1
    assert fake.seen_candidates[0] == []

    task, _ = ctx.reminders.create(
        ReminderCreate(title="整理阳台清单", due_at=now),
        actor="test", kind="rule", dedupe_key="candidate-change-test",
        source_ids=[], meta={"plan_day": "2026-12-14", "plan_kind": "plan_task"},
    )
    await ctx.reminders.today_view(now=now)
    assert fake.calls == 2
    assert any(item["id"] == task["id"] for item in fake.seen_candidates[1])


async def test_self_referencing_task_is_not_a_candidate(ctx, settings, monkeypatch):
    goals(ctx, settings)
    now = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    extractor = FakeExtractor()
    extractor.tasks_by_day["2026-12-14"] = [
        {"title": "练吉他", "source_ids": ["rec_syn"], "confidence": 0.9}
    ]
    ctx.planner.extractor = extractor
    record = ctx.records.create(RecordCreate(content="计划：练吉他", source="api"), "t")[0]
    await ctx.planner.ensure_daily_plan(now=now)
    task = ctx.db.query_one("SELECT * FROM reminders WHERE title = '练吉他' AND status = 'pending'")
    assert task is not None

    ctx.settings.classifier_enabled = True
    fake = RecordingClassifier()
    ctx.classifier.provider = fake
    await ctx.reminders.today_view(now=now)
    assert all(task["id"] != item["id"] for group in fake.seen_candidates for item in group)


async def test_time_ordered_context_includes_plan_source(ctx, settings, monkeypatch):
    goals(ctx, settings)
    monday = datetime(2026, 12, 14, 8, 0, tzinfo=TZ)
    use_clock(monkeypatch, monday)
    extractor = FakeExtractor()
    extractor.tasks_by_day["2026-12-15"] = [
        {"title": "练C-G切换", "source_ids": ["rec_syn"], "confidence": 0.9}
    ]
    ctx.planner.extractor = extractor
    plan = ctx.records.create(
        RecordCreate(content="计划：明天练C-G切换，注意慢速", source="api"), "t"
    )[0]
    tuesday = datetime(2026, 12, 15, 8, 0, tzinfo=TZ)
    use_clock(monkeypatch, tuesday)
    await ctx.planner.ensure_daily_plan(now=tuesday)
    ctx.records.create(RecordCreate(content="今天练了C-G切换", source="api"), "t")
    ctx.settings.classifier_enabled = True
    fake = RecordingClassifier()
    ctx.classifier.provider = fake
    await ctx.reminders.today_view(now=tuesday)
    all_context = " ".join(
        item["text"] for group in fake.seen_history for item in group
    )
    assert "慢速" in all_context


async def test_targeted_refresh_dry_run_and_apply(ctx, settings, monkeypatch, capsys):
    import app.cli as cli
    from types import SimpleNamespace

    goals(ctx, settings)
    now = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    extractor = FakeExtractor()
    extractor.tasks_by_day["2026-12-14"] = [
        {"title": "旧错误任务", "source_ids": ["rec_syn"], "confidence": 0.9}
    ]
    ctx.planner.extractor = extractor
    record = ctx.records.create(RecordCreate(content="计划：旧错误任务", source="api"), "t")[0]
    await ctx.planner.ensure_daily_plan(now=now)
    task = ctx.db.query_one("SELECT * FROM reminders WHERE title = '旧错误任务' AND status = 'pending'")
    assert task is not None
    assert ctx.db.scalar(
        "SELECT count(*) FROM plan_extractions WHERE record_id = ?", (record["id"],)
    ) == 1

    monkeypatch.setattr(cli, "_ctx", lambda: ctx)
    dry = SimpleNamespace(record_id=record["id"], apply=False)
    assert cli.cmd_refresh_plan(dry) == 0
    assert "dry_run" in capsys.readouterr().out
    assert ctx.db.query_one("SELECT status FROM reminders WHERE id = ?", (task["id"],))["status"] == "pending"

    apply = SimpleNamespace(record_id=record["id"], apply=True)
    assert cli.cmd_refresh_plan(apply) == 0
    assert ctx.db.scalar(
        "SELECT count(*) FROM plan_extractions WHERE record_id = ?", (record["id"],)
    ) == 0
    assert ctx.db.query_one("SELECT status FROM reminders WHERE id = ?", (task["id"],))["status"] == "ignored"


async def test_later_plan_source_is_not_a_candidate(ctx, settings, monkeypatch):
    from app.schemas import ReminderCreate

    now = datetime(2026, 12, 14, 10, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    early = ctx.records.create(RecordCreate(content="今天做了点事", source="api"), "t")[0]
    ctx.db.execute("UPDATE records SET created_at = '2026-12-14T00:00:00Z' WHERE id = ?", (early["id"],))
    late = ctx.records.create(RecordCreate(content="计划：明天练吉他", source="api"), "t")[0]
    ctx.db.execute("UPDATE records SET created_at = '2026-12-14T02:00:00Z' WHERE id = ?", (late["id"],))
    task, _ = ctx.reminders.create(
        ReminderCreate(title="练吉他", due_at=now),
        actor="test", kind="rule", dedupe_key="later-source-test",
        source_ids=[late["id"]], meta={"plan_day": "2026-12-14", "plan_kind": "plan_task"},
    )
    fixed, _ = ctx.reminders.create(
        ReminderCreate(title="固定实践项", due_at=now),
        actor="test", kind="rule", dedupe_key="fixed-source-test",
        source_ids=[], meta={"plan_day": "2026-12-14", "plan_kind": "action_delay"},
    )
    ctx.settings.classifier_enabled = True
    fake = RecordingClassifier()
    ctx.classifier.provider = fake
    await ctx.reminders.today_view(now=now, include_done=True)
    assert all(task["id"] != item["id"] for group in fake.seen_candidates for item in group)
    assert any(fixed["id"] == item["id"] for group in fake.seen_candidates for item in group)


async def test_consumed_evidence_cannot_complete_second_task_after_refresh(ctx, settings, monkeypatch):
    from app.schemas import ReminderCreate

    now = datetime(2026, 12, 14, 9, 0, tzinfo=TZ)
    use_clock(monkeypatch, now)
    settings.planner_enabled = True
    task_a, _ = ctx.reminders.create(
        ReminderCreate(title="任务A", due_at=now), actor="test", kind="rule",
        dedupe_key="evidence-a", source_ids=[],
        meta={"plan_day": "2026-12-14", "plan_kind": "plan_task"},
    )
    task_b, _ = ctx.reminders.create(
        ReminderCreate(title="任务B", due_at=now), actor="test", kind="rule",
        dedupe_key="evidence-b", source_ids=[],
        meta={"plan_day": "2026-12-14", "plan_kind": "plan_task"},
    )
    record = ctx.records.create(RecordCreate(content="今天完成了任务A", source="api"), "t")[0]
    ctx.settings.classifier_enabled = True
    ctx.classifier.provider = RecordingClassifier(match_titles=["任务A"])
    await ctx.reminders.today_view(now=now, include_done=True)
    assert ctx.db.query_one("SELECT status FROM reminders WHERE id = ?", (task_a["id"],))["status"] == "done"
    assert ctx.db.scalar("SELECT count(*) FROM evidence_consumptions") == 1

    # Simulate refresh: completion row reopens, task A disappears, matched B appears.
    ctx.planner.recompute_record(record["id"])
    ctx.db.execute("UPDATE reminders SET status = 'ignored' WHERE id = ?", (task_a["id"],))
    ctx.db.execute(
        "UPDATE record_classifications SET matched_tasks = ? WHERE record_id = ?",
        (f'["{task_b["id"]}"]', record["id"]),
    )
    ctx.planner.sync_completions(datetime(2026, 12, 14).date(), now)
    assert ctx.db.query_one("SELECT status FROM reminders WHERE id = ?", (task_b["id"],))["status"] == "pending"
    assert ctx.db.scalar("SELECT count(*) FROM evidence_consumptions") == 1
