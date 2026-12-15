"""Markdown authority: conflicts, missing/corrupt files, goals and reviews."""

from __future__ import annotations

from pathlib import Path


def test_patch_conflicts_when_markdown_changed_externally(client, ctx):
    record = client.post("/api/v1/records", json={"content": "原始正文"}).json()
    path = ctx.store.record_path(record)
    path.write_text(
        path.read_text(encoding="utf-8").replace("原始正文", "外部直接编辑"),
        encoding="utf-8",
    )

    conflict = client.patch(
        f"/api/v1/records/{record['id']}", json={"content": "应用内修改"}
    )
    assert conflict.status_code == 409
    body = conflict.json()
    assert "外部直接编辑" in body["current"]["content"]
    assert "外部直接编辑" in path.read_text(encoding="utf-8")

    accepted = client.patch(
        f"/api/v1/records/{record['id']}",
        json={"content": "应用内修改"},
        headers={"If-Match": body["current"]["etag"]},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["content"] == "应用内修改"
    revisions = client.get(f"/api/v1/records/{record['id']}/revisions").json()
    assert any("外部直接编辑" in item["content"] for item in revisions)


def test_missing_file_is_reported_and_not_deleted(client, ctx):
    record = client.post("/api/v1/records", json={"content": "文件会丢失"}).json()
    path = ctx.store.record_path(record)
    path.unlink()

    fetched = client.get(f"/api/v1/records/{record['id']}").json()
    assert fetched["content_source"] == "index-missing"
    assert fetched["warning"]

    client.post("/api/v1/admin/reindex")
    assert ctx.db.scalar("SELECT count(*) FROM records WHERE id = ?", (record["id"],)) == 1
    report = client.get("/api/v1/admin/verify").json()
    assert record["id"] in report["records"]["missing_files"]


def test_corrupt_file_is_reported_and_left_untouched(client, ctx):
    ctx.store.ensure_layout()
    bad = ctx.store.root / "records" / "2026" / "12" / "bad.md"
    bad.parent.mkdir(parents=True, exist_ok=True)
    text = "---\ntags: [unclosed\n---\n正文\n"
    bad.write_text(text, encoding="utf-8")

    result = client.post("/api/v1/admin/reindex").json()
    corrupt = result["records"]["corrupt"]
    assert any(item["file"].endswith("bad.md") for item in corrupt)
    assert bad.read_text(encoding="utf-8") == text


def test_goal_body_edit_is_imported_without_overwrite(client, ctx):
    goal = client.post(
        "/api/v1/goals",
        json={"type": "short", "title": "目标标题", "background": "原背景", "next_action": "原下一步"},
    ).json()
    path = ctx.store.goal_path(goal)
    text = path.read_text(encoding="utf-8")
    text = text.replace("原背景", "外部编辑的背景").replace("原下一步", "外部编辑的下一步")
    path.write_text(text, encoding="utf-8")

    client.post("/api/v1/admin/reindex")
    detail = client.get(f"/api/v1/goals/{goal['id']}").json()
    assert detail["background"] == "外部编辑的背景"
    assert detail["next_action"] == "外部编辑的下一步"
    assert path.read_text(encoding="utf-8") == text


def test_review_body_edit_is_imported(client, ctx):
    review = client.post("/api/v1/reviews", json={"period_type": "weekly"}).json()
    path = ctx.store.review_path(review)
    text = path.read_text(encoding="utf-8") + "\n外部追加的复盘结论\n"
    path.write_text(text, encoding="utf-8")

    client.post("/api/v1/admin/reindex")
    fetched = client.get(f"/api/v1/reviews/{review['id']}").json()
    assert "外部追加的复盘结论" in fetched["content_md"]


def test_goal_write_does_not_overwrite_external_edit(client, ctx):
    goal = client.post(
        "/api/v1/goals",
        json={"type": "short", "title": "目标", "background": "原背景", "next_action": "原下一步"},
    ).json()
    path = ctx.store.goal_path(goal)
    path.write_text(
        path.read_text(encoding="utf-8").replace("原背景", "外部背景"),
        encoding="utf-8",
    )

    client.patch(f"/api/v1/goals/{goal['id']}", json={"next_action": "应用内下一步"})
    text = path.read_text(encoding="utf-8")
    assert "外部背景" in text
    assert "应用内下一步" in text


def test_interrupted_write_is_recovered_from_markdown(client, ctx):
    record = client.post("/api/v1/records", json={"content": "崩溃前已写入文件"}).json()
    with ctx.db.write() as conn:
        conn.execute("DELETE FROM records_fts")
        conn.execute("DELETE FROM record_revisions")
        conn.execute("DELETE FROM records WHERE id = ?", (record["id"],))

    result = client.post("/api/v1/admin/reindex").json()
    assert result["records"]["created"] == 1
    fetched = client.get(f"/api/v1/records/{record['id']}").json()
    assert fetched["content"] == "崩溃前已写入文件"


def test_goal_snapshots_preserve_external_edit(client, ctx):
    goal = client.post(
        "/api/v1/goals",
        json={"type": "short", "title": "目标", "background": "原背景", "next_action": "原下一步"},
    ).json()
    path = ctx.store.goal_path(goal)
    path.write_text(
        path.read_text(encoding="utf-8").replace("原背景", "外部背景"),
        encoding="utf-8",
    )

    client.post("/api/v1/admin/reindex")
    client.patch(f"/api/v1/goals/{goal['id']}", json={"next_action": "应用内下一步"})

    revisions = ctx.db.query(
        "SELECT * FROM doc_revisions WHERE doc_type = 'goal' AND doc_id = ? ORDER BY revision",
        (goal["id"],),
    )
    assert any("原背景" in item["payload"] for item in revisions)


def test_backup_restore_rebuilds_index_from_markdown(client, ctx, settings, tmp_path):
    from app.context import build_context
    from app.services.markdown_sync import sync_all

    record = client.post("/api/v1/records", json={"content": "备份中的权威正文"}).json()
    manifest = client.post("/api/v1/admin/backup").json()
    target = tmp_path / "restored"
    result = ctx.backup.restore(Path(ctx.settings.backup_dir) / manifest["archive"], target)
    assert result["records"] == 1

    restored_settings = settings.model_copy(
        update={"data_dir": target, "backup_dir": str(target / "backups")}
    )
    restored = build_context(restored_settings)
    with restored.db.write() as conn:
        conn.execute("DELETE FROM records_fts")
        conn.execute("DELETE FROM records")
    sync_all(restored)
    row = restored.db.query_one("SELECT content FROM records WHERE id = ?", (record["id"],))
    assert row["content"] == "备份中的权威正文"


def test_corrupt_record_file_falls_back_to_indexed_copy(client, ctx):
    record = client.post("/api/v1/records", json={"content": "索引中的副本"}).json()
    path = ctx.store.record_path(record)
    path.write_text("---\nid: [broken\n---\n", encoding="utf-8")

    fetched = client.get(f"/api/v1/records/{record['id']}").json()
    assert fetched["content_source"] == "index-corrupt"
    assert fetched["content"] == "索引中的副本"
    assert "corrupt" in fetched["warning"]

    report = client.get("/api/v1/admin/verify").json()
    assert any(item["file"].endswith(path.name) for item in report["records"]["corrupt"])
    assert ctx.db.scalar("SELECT count(*) FROM records WHERE id = ?", (record["id"],)) == 1
