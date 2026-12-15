"""Reviews: deterministic draft, AI draft, confirm and skip."""

from __future__ import annotations

from app.timeutil import iso, now_utc


def test_review_draft_and_confirm(client, ctx):
    client.post("/api/v1/records", json={"content": "本周的一次真实记录", "tags": ["复盘"]})
    created = client.post("/api/v1/reviews", json={"period_type": "weekly"})
    assert created.status_code == 201, created.text
    review = created.json()
    assert review["status"] == "draft"
    assert "本周的一次真实记录" in review["content_md"]

    path = ctx.store.review_path(review)
    assert path.exists()
    assert "draft" in path.read_text(encoding="utf-8")

    confirmed = client.post(
        f"/api/v1/reviews/{review['id']}/confirm",
        json={"content_md": "# 周复盘\n\n确认后的正式内容"},
    ).json()
    assert confirmed["status"] == "confirmed"
    assert confirmed["confirmed_at"] is not None
    assert "确认后的正式内容" in path.read_text(encoding="utf-8")


def test_review_skip(client):
    review = client.post("/api/v1/reviews", json={"period_type": "monthly"}).json()
    skipped = client.post(f"/api/v1/reviews/{review['id']}/skip").json()
    assert skipped["status"] == "skipped"


def test_review_context_contains_real_data(client):
    client.post("/api/v1/records", json={"content": "上下文里的记录"})
    review = client.post("/api/v1/reviews", json={"period_type": "weekly"}).json()
    assert review["stats"]["records"] >= 1


def test_review_generation_is_idempotent_per_period(client):
    first = client.post("/api/v1/reviews", json={"period_type": "weekly"}).json()
    second = client.post("/api/v1/reviews", json={"period_type": "weekly"}).json()
    assert first["id"] == second["id"]


def test_ai_draft_uses_provider(client, provider):
    client.post("/api/v1/records", json={"content": "用来生成 AI 复盘的记录"})
    provider.queue(
        {
            "suggestions": [
                {
                    "type": "weekly_review",
                    "title": "本周复盘",
                    "reason": "有记录",
                    "source_ids": [],
                }
            ]
        }
    )
    # review_draft uses plain text output; queue plain markdown as next response
    provider.responses.pop()
    provider.responses.append("# AI 复盘草稿\n\n- 本期记录较少")
    review = client.post(
        "/api/v1/reviews", json={"period_type": "weekly", "generate_ai": True}
    ).json()
    assert review["ai_draft_md"].startswith("# AI 复盘草稿")
