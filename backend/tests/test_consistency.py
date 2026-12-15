"""Markdown is authoritative: verify reports drift, reindex imports it."""

from __future__ import annotations

from app.services.consistency import verify_consistency


def test_verify_clean_after_create(client, ctx):
    client.post("/api/v1/records", json={"content": "一致性基线记录"})
    report = verify_consistency(ctx)
    assert report["ok"] is True, report
    assert report["authority"] == "markdown"
    assert report["records"]["scanned"] == 1
    assert report["fts_matches_records"] is True


def test_external_edit_is_imported_by_reindex(client, ctx):
    record = client.post("/api/v1/records", json={"content": "原始正文"}).json()
    path = ctx.store.record_path(record)
    path.write_text(
        path.read_text(encoding="utf-8").replace("原始正文", "外部改写的正文"),
        encoding="utf-8",
    )

    report = verify_consistency(ctx)
    assert record["id"] in report["records"]["pending_sync"]
    assert report["ok"] is False

    client.post("/api/v1/admin/reindex")
    assert verify_consistency(ctx)["ok"] is True

    row = ctx.db.query_one("SELECT * FROM records WHERE id = ?", (record["id"],))
    assert row["content"] == "外部改写的正文"
    revisions = client.get(f"/api/v1/records/{record['id']}/revisions").json()
    assert any("原始正文" in item["content"] for item in revisions)
    hits = client.get("/api/v1/records/search", params={"q": "外部改写"}).json()
    assert hits["count"] >= 1


def test_empty_index_is_rebuilt_from_markdown(client, ctx):
    record = client.post("/api/v1/records", json={"content": "只存在于 Markdown"}).json()
    with ctx.db.write() as conn:
        conn.execute("DELETE FROM records_fts")
        conn.execute("DELETE FROM records")
        conn.execute("DELETE FROM record_revisions")
    assert ctx.db.scalar("SELECT count(*) FROM records") == 0

    result = client.post("/api/v1/admin/reindex").json()
    assert result["records"]["created"] == 1
    assert ctx.db.scalar("SELECT count(*) FROM records") == 1
    fetched = client.get(f"/api/v1/records/{record['id']}").json()
    assert fetched["content"] == "只存在于 Markdown"
    assert client.get("/api/v1/records/search", params={"q": "只存在于"}).json()["count"] == 1


def test_fts_row_count_tracks_records(client, ctx):
    for index in range(3):
        client.post("/api/v1/records", json={"content": f"记录 {index}"})
    report = verify_consistency(ctx)
    assert report["fts_rows"] == 3
    assert report["ok"] is True
