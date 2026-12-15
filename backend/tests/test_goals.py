"""Goals: three types, status changes, progress and review cycle."""

from __future__ import annotations

from datetime import timedelta

from app.schemas import GoalCreate
from app.timeutil import iso, now_utc
from app.proactive.rules import RuleEngine


def test_create_three_goal_types(client):
    for goal_type, title in [
        ("long", "建立长期稳定的内在秩序"),
        ("short", "改善下班后的行动延迟"),
        ("project", "完成并使用第二大脑系统"),
    ]:
        response = client.post(
            "/api/v1/goals", json={"type": goal_type, "title": title}
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["type"] == goal_type
        assert body["status"] == "active"
        assert body["days_since_progress"] == 0

    listing = client.get("/api/v1/goals").json()
    assert {goal["type"] for goal in listing} == {"long", "short", "project"}


def test_goal_update_and_status_history(client):
    goal = client.post(
        "/api/v1/goals", json={"type": "short", "title": "观察行动延迟"}
    ).json()
    updated = client.patch(
        f"/api/v1/goals/{goal['id']}",
        json={"status": "paused", "next_action": "每天记录一次延迟"},
    ).json()
    assert updated["status"] == "paused"
    detail = client.get(f"/api/v1/goals/{goal['id']}").json()
    assert any(item["kind"] == "status" for item in detail["updates"])
    assert detail["next_action"] == "每天记录一次延迟"


def test_progress_and_review(client, ctx):
    goal = client.post(
        "/api/v1/goals", json={"type": "project", "title": "第二大脑"}
    ).json()
    response = client.post(
        f"/api/v1/goals/{goal['id']}/progress", json={"note": "完成 P0 部署"}
    )
    assert response.status_code == 200
    detail = client.get(f"/api/v1/goals/{goal['id']}").json()
    assert any(item["note"] == "完成 P0 部署" for item in detail["updates"])

    reviewed = client.post(f"/api/v1/goals/{goal['id']}/review", json={"note": "回顾一次"})
    assert reviewed.status_code == 200
    assert reviewed.json()["last_reviewed_at"] is not None


def test_goal_mirror_written(client, ctx):
    goal = client.post(
        "/api/v1/goals", json={"type": "long", "title": "内在秩序", "background": "长期方向"}
    ).json()
    path = ctx.store.goal_path(goal)
    assert path.exists()
    text = path.read_text(encoding="utf-8")
    assert "内在秩序" in text
    assert "长期方向" in text


async def test_rule_engine_creates_stale_goal_reminder_once(ctx):
    goal, _ = ctx.goals.create(
        GoalCreate(type="short", title="停滞的目标", review_cycle_days=None), actor="test"
    )
    old = iso(now_utc() - timedelta(days=40))
    ctx.db.execute(
        "UPDATE goals SET last_progress_at = ?, updated_at = ? WHERE id = ?",
        (old, old, goal["id"]),
    )
    engine = RuleEngine(ctx)
    first = await engine.scan()
    assert first["goal_stale"] == 1
    second = await engine.scan()
    assert second["goal_stale"] == 0
    reminders = ctx.reminders.list()
    stale = [r for r in reminders if r["dedupe_key"] == f"goal_stale:{goal['id']}:{_week_key()}"]
    assert len(stale) == 1
    assert stale[0]["kind"] == "rule"
    assert stale[0]["goal_id"] == goal["id"]


async def test_review_cycle_reminder(ctx):
    goal, _ = ctx.goals.create(
        GoalCreate(type="short", title="有回顾周期的目标", review_cycle_days=7), actor="test"
    )
    old = iso(now_utc() - timedelta(days=30))
    ctx.db.execute(
        "UPDATE goals SET last_reviewed_at = ?, created_at = ? WHERE id = ?",
        (old, old, goal["id"]),
    )
    stats = await RuleEngine(ctx).scan()
    assert stats["goal_review"] == 1
    reminders = ctx.reminders.list()
    assert any(r["dedupe_key"].startswith(f"goal_review:{goal['id']}") for r in reminders)


def _week_key() -> str:
    from app.timeutil import local_zone

    cal = now_utc().astimezone(local_zone("Asia/Shanghai")).isocalendar()
    return f"{cal.year}W{cal.week:02d}"
