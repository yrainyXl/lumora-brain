"""Backup and restore: checksum, sqlite integrity, markdown preserved."""

from __future__ import annotations

from pathlib import Path

import pytest


def test_backup_verify_and_restore(client, ctx, tmp_path):
    client.post("/api/v1/records", json={"content": "备份前的一条记录"})
    client.post("/api/v1/goals", json={"type": "long", "title": "备份测试目标"})

    manifest = client.post("/api/v1/admin/backup").json()
    archive = Path(ctx.settings.backup_dir) / manifest["archive"]
    assert archive.exists()
    assert manifest["sqlite_integrity"] == "ok"
    assert manifest["counts"]["records"] == 1

    verified = ctx.backup.verify(archive, manifest["archive_sha256"])
    assert verified["sha256_ok"] is True
    assert verified["has_db"] is True
    assert verified["has_brain"] is True

    target = tmp_path / "restore-target"
    result = ctx.backup.restore(archive, target)
    assert result["sqlite_integrity"] == "ok"
    assert result["records"] == 1
    assert (target / "brain-data" / "AGENTS.md").exists()


def test_restore_refuses_non_empty_target(client, ctx, tmp_path):
    manifest = client.post("/api/v1/admin/backup").json()
    archive = Path(ctx.settings.backup_dir) / manifest["archive"]
    target = tmp_path / "occupied"
    target.mkdir()
    (target / "keep.txt").write_text("do not overwrite", encoding="utf-8")
    with pytest.raises(ValueError):
        ctx.backup.restore(archive, target)
    assert (target / "keep.txt").read_text(encoding="utf-8") == "do not overwrite"


def test_backups_listed(client):
    client.post("/api/v1/admin/backup")
    items = client.get("/api/v1/admin/backups").json()
    assert len(items) >= 1
    assert items[0]["sha256"]


def test_reindex_rebuilds_fts(client, ctx):
    client.post("/api/v1/records", json={"content": "重建索引后仍可检索"})
    response = client.post("/api/v1/admin/reindex")
    assert response.status_code == 200
    assert response.json()["indexed"] >= 1
    hits = client.get("/api/v1/records/search", params={"q": "重建索引"}).json()
    assert hits["count"] == 1
