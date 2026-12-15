"""AI engine: traceable suggestions, source validation, dedupe, failure isolation."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import FailingProvider, WRITE_TOKEN


def _seed(client) -> tuple[dict, dict]:
    goal = client.post(
        "/api/v1/goals", json={"type": "short", "title": "缩短行动延迟"}
    ).json()
    record = client.post(
        "/api/v1/records",
        json={
            "content": "今天又在下班后拖延了两小时，想观察触发条件。",
            "tags": ["行动", "拖延"],
            "goal_id": goal["id"],
        },
    ).json()
    return goal, record


def _suggestion(record_id: str, *, title: str = "重新审视下班后的拖延") -> dict:
    return {
        "suggestions": [
            {
                "type": "historical_recall",
                "title": title,
                "reason": "近期记录再次出现行动延迟相关思考。",
                "source_ids": [record_id],
                "priority": "medium",
                "suggested_action": "回看这条记录，写下当时没有行动的原因。",
                "suggested_delivery": "reminder_center",
                "requires_confirmation": False,
            }
        ]
    }


def test_analysis_creates_traceable_reminder(client, provider, ctx):
    goal, record = _seed(client)
    provider.queue(_suggestion(record["id"]))
    response = client.post("/api/v1/ai/analyze", json={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["suggestions"]) == 1
    suggestion = body["suggestions"][0]
    assert suggestion["source_ids"] == [record["id"]]
    assert suggestion["sources"][0]["id"] == record["id"]

    reminders = client.get("/api/v1/reminders").json()
    ai_reminders = [r for r in reminders if r["kind"] == "ai"]
    assert len(ai_reminders) == 1
    assert ai_reminders[0]["reason"]
    assert ai_reminders[0]["source_ids"] == [record["id"]]

    runs = ctx.db.query("SELECT * FROM ai_runs")
    assert len(runs) == 1
    assert runs[0]["status"] == "ok"
    assert runs[0]["suggestion_count"] == 1


def test_fabricated_source_is_rejected(client, provider):
    _seed(client)
    provider.queue(_suggestion("rec_20990101_deadbeef"))
    body = client.post("/api/v1/ai/analyze", json={}).json()
    assert body["suggestions"] == []
    assert body["rejected"]["no_source"] == 1
    assert all(r["kind"] != "ai" for r in client.get("/api/v1/reminders").json())


def test_same_suggestion_not_duplicated(client, provider):
    _, record = _seed(client)
    provider.queue(_suggestion(record["id"]))
    provider.queue(_suggestion(record["id"]))
    first = client.post("/api/v1/ai/analyze", json={}).json()
    second = client.post("/api/v1/ai/analyze", json={}).json()
    assert len(first["suggestions"]) == 1
    assert second["suggestions"] == []
    assert second["rejected"]["duplicate"] == 1
    ai_reminders = [r for r in client.get("/api/v1/reminders").json() if r["kind"] == "ai"]
    assert len(ai_reminders) == 1


def test_invalid_type_rejected(client, provider):
    _, record = _seed(client)
    provider.queue(
        {
            "suggestions": [
                {
                    "type": "random_type",
                    "title": "无效类型",
                    "reason": "测试",
                    "source_ids": [record["id"]],
                }
            ]
        }
    )
    body = client.post("/api/v1/ai/analyze", json={}).json()
    assert body["suggestions"] == []
    assert body["rejected"]["invalid"] == 1


def test_empty_suggestions_allowed(client, provider):
    _seed(client)
    provider.queue({"suggestions": []})
    body = client.post("/api/v1/ai/analyze", json={}).json()
    assert body["suggestions"] == []


def test_feedback_updates_suggestion_and_reminder(client, provider):
    _, record = _seed(client)
    provider.queue(_suggestion(record["id"]))
    client.post("/api/v1/ai/analyze", json={})
    suggestions = client.get("/api/v1/ai/suggestions").json()
    assert suggestions
    suggestion_id = suggestions[0]["id"]

    result = client.post(
        f"/api/v1/ai/suggestions/{suggestion_id}/feedback",
        json={"signal": "valuable", "note": "有用"},
    ).json()
    assert result["status"] == "accepted"

    mute = client.post(
        f"/api/v1/ai/suggestions/{suggestion_id}/feedback", json={"signal": "mute"}
    ).json()
    assert mute["status"] == "muted"
    assert mute["reminder_id"]
    reminder = client.get(f"/api/v1/reminders/{mute['reminder_id']}").json()
    assert reminder["status"] == "dismissed"


def test_provider_failure_isolated(settings):
    provider = FailingProvider()
    app = create_app(settings, provider=provider)
    with TestClient(app) as client:
        client.headers.update({"Authorization": f"Bearer {WRITE_TOKEN}"})
        assert client.post("/api/v1/records", json={"content": "AI 挂掉也能记录"}).status_code == 201
        response = client.post("/api/v1/ai/analyze", json={})
        assert response.status_code == 502
        assert response.json()["error"] == "ai_provider_error"
        # deterministic reminders still work
        assert (
            client.post("/api/v1/reminders", json={"title": "普通提醒"}).status_code == 201
        )
        runs = app.state.ctx.db.query("SELECT * FROM ai_runs")
        assert runs and runs[0]["status"] == "error"


def test_budget_limit_returns_429(client, ctx):
    ctx.settings.ai_daily_call_limit = 0
    response = client.post("/api/v1/ai/analyze", json={})
    assert response.status_code == 429
    assert response.json()["error"] == "ai_budget_exceeded"


def test_ai_disabled_returns_409(settings, provider):
    settings.ai_enabled = False
    app = create_app(settings, provider=provider)
    with TestClient(app) as client:
        client.headers.update({"Authorization": f"Bearer {WRITE_TOKEN}"})
        response = client.post("/api/v1/ai/analyze", json={})
        assert response.status_code == 409
        assert response.json()["error"] == "ai_disabled"
