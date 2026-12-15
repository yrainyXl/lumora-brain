"""Records: create, markdown mirror, search, revisions, idempotency, persistence."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def test_create_and_mirror_to_markdown(client, ctx):
    response = client.post(
        "/api/v1/records",
        json={
            "content": "今天读到一段关于行动延迟的论述，值得重新审视。",
            "tags": ["阅读", "行动"],
            "source": "ios",
        },
    )
    assert response.status_code == 201, response.text
    record = response.json()
    assert record["id"].startswith("rec_")
    assert record["revision"] == 1

    path = ctx.store.record_path(record)
    assert path.exists()
    text = path.read_text(encoding="utf-8")
    assert record["id"] in text
    assert "行动延迟" in text
    assert "tags:" in text


def test_search_finds_chinese_substring(client):
    client.post("/api/v1/records", json={"content": "记录一次下班后的行动延迟观察"})
    client.post("/api/v1/records", json={"content": "关于阅读习惯的笔记"})
    result = client.get("/api/v1/records/search", params={"q": "行动延迟"}).json()
    assert result["count"] >= 1
    assert "行动延迟" in result["items"][0]["record"]["content"]


def test_short_query_falls_back_to_like(client):
    client.post("/api/v1/records", json={"content": "复盘今天的情绪"})
    result = client.get("/api/v1/records/search", params={"q": "复盘"}).json()
    assert result["count"] == 1


def test_idempotent_create(client):
    payload = {"content": "同一次保存应该只创建一条记录"}
    first = client.post("/api/v1/records", json=payload, headers={"Idempotency-Key": "req-1"})
    second = client.post("/api/v1/records", json=payload, headers={"Idempotency-Key": "req-1"})
    assert first.json()["id"] == second.json()["id"]
    listing = client.get("/api/v1/records").json()
    assert len([r for r in listing if r["id"] == first.json()["id"]]) == 1


def test_update_keeps_revision_history(client):
    created = client.post("/api/v1/records", json={"content": "原始内容"}).json()
    updated = client.patch(
        f"/api/v1/records/{created['id']}", json={"content": "修改后的内容"}
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["revision"] == 2
    revisions = client.get(f"/api/v1/records/{created['id']}/revisions").json()
    assert len(revisions) == 1
    assert revisions[0]["content"] == "原始内容"


def test_goal_link_and_counts(client):
    goal = client.post(
        "/api/v1/goals", json={"type": "short", "title": "缩短行动延迟"}
    ).json()
    record = client.post(
        "/api/v1/records",
        json={"content": "第一次实践记录", "goal_id": goal["id"]},
    ).json()
    detail = client.get(f"/api/v1/goals/{goal['id']}").json()
    assert detail["record_count"] == 1
    assert detail["records"][0]["id"] == record["id"]
    assert detail["days_since_progress"] == 0


def test_delete_is_soft_and_hidden(client, ctx):
    created = client.post("/api/v1/records", json={"content": "这条会被删除"}).json()
    assert client.delete(f"/api/v1/records/{created['id']}").status_code == 204
    assert client.get(f"/api/v1/records/{created['id']}").status_code == 404
    result = client.get("/api/v1/records/search", params={"q": "这条会被删除"}).json()
    assert result["count"] == 0
    row = ctx.db.query_one("SELECT deleted_at FROM records WHERE id = ?", (created["id"],))
    assert row["deleted_at"] is not None


def test_survives_restart(client, settings, provider):
    created = client.post("/api/v1/records", json={"content": "重启后仍应存在"}).json()
    with TestClient(create_app(settings, provider=provider)) as fresh:
        fresh.headers.update({"Authorization": client.headers["Authorization"]})
        fetched = fresh.get(f"/api/v1/records/{created['id']}")
        assert fetched.status_code == 200
        assert fetched.json()["content"] == "重启后仍应存在"


def test_validation_rejects_empty_content(client):
    assert client.post("/api/v1/records", json={"content": ""}).status_code == 422
