"""Import Markdown into SQLite/FTS — the authoritative direction.

Rules:
* Markdown files win. The database never rewrites a file that changed outside
  the service; callers compare ``file_hash`` first.
* Every imported external change is snapshotted into revision/history tables
  before the index row is updated, so nothing is silently lost.
* Corrupt files are reported and left untouched; missing files are reported and
  never lead to deleting the index row.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..markdown_store import (
    MarkdownParseError,
    normalize_content,
    parse_goal,
    parse_record,
    parse_review,
    sha256_text,
)
from ..timeutil import iso, now_utc
from .base import audit, record_dict, snapshot_doc

if TYPE_CHECKING:  # pragma: no cover
    from ..context import AppContext


def _derive_title(content: str) -> str:
    first = content.strip().splitlines()[0] if content.strip() else ""
    return (first[:80] or "未命名记录")


def _rel(ctx: "AppContext", path: Path) -> str:
    try:
        return str(path.relative_to(ctx.store.root))
    except ValueError:  # pragma: no cover
        return path.name


def import_record_file(ctx: "AppContext", path: Path) -> dict[str, Any]:
    """Import one record file.  Idempotent when ``file_hash`` is unchanged."""
    text = path.read_text(encoding="utf-8")
    parsed = parse_record(text)
    file_hash = sha256_text(text)
    row = ctx.db.query_one("SELECT * FROM records WHERE id = ?", (parsed["id"],))
    now = now_utc()
    content = normalize_content(parsed["content"])
    content_hash = sha256_text(content)
    title = parsed["title"] or _derive_title(content)
    tags = parsed["tags"]
    goal_id = parsed["goal_id"]
    deleted_at = iso(now) if parsed["deleted"] else None

    if row is None:
        created_at = parsed["created_at"] or iso(now)
        updated_at = parsed["updated_at"] or created_at
        occurred_at = parsed["occurred_at"] or created_at
        with ctx.db.write() as conn:
            conn.execute(
                "INSERT INTO records(id, created_at, updated_at, occurred_at, source, title, "
                "content, tags, goal_id, deleted_at, revision, client_request_id, content_hash, "
                "file_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)",
                (
                    parsed["id"],
                    created_at,
                    updated_at,
                    occurred_at,
                    parsed["source"],
                    title,
                    content,
                    json.dumps(tags, ensure_ascii=False),
                    goal_id,
                    deleted_at,
                    max(1, parsed["revision"]),
                    content_hash,
                    file_hash,
                ),
            )
            if not parsed["deleted"]:
                ctx.search.index(conn, {"id": parsed["id"], "title": title,
                                        "content": content, "tags": tags})
            if goal_id:
                conn.execute(
                    "INSERT OR IGNORE INTO goal_links(goal_id, record_id, created_at) "
                    "VALUES (?, ?, ?)",
                    (goal_id, parsed["id"], iso(now)),
                )
            audit(conn, "markdown-sync", "record.import_create", parsed["id"], {})
        return {"action": "created", "id": parsed["id"]}

    if row["file_hash"] == file_hash and row["content_hash"] == content_hash:
        return {"action": "unchanged", "id": parsed["id"]}

    with ctx.db.write() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO record_revisions(record_id, revision, title, content, tags, "
            "goal_id, editor, created_at) VALUES (?, ?, ?, ?, ?, ?, 'markdown-sync', ?)",
            (
                row["id"],
                int(row["revision"]),
                row["title"],
                row["content"],
                row["tags"],
                row["goal_id"],
                iso(now),
            ),
        )
        conn.execute(
            "UPDATE records SET title = ?, content = ?, tags = ?, goal_id = ?, deleted_at = ?, "
            "revision = ?, updated_at = ?, content_hash = ?, file_hash = ? WHERE id = ?",
            (
                title,
                content,
                json.dumps(tags, ensure_ascii=False),
                goal_id,
                deleted_at,
                max(int(row["revision"]) + 1, parsed["revision"]),
                parsed["updated_at"] or iso(now),
                content_hash,
                file_hash,
                row["id"],
            ),
        )
        if parsed["deleted"]:
            ctx.search.remove(conn, row["id"])
        else:
            ctx.search.index(
                conn,
                {"id": row["id"], "title": title, "content": content, "tags": tags},
            )
        if goal_id:
            conn.execute(
                "INSERT OR IGNORE INTO goal_links(goal_id, record_id, created_at) VALUES (?, ?, ?)",
                (goal_id, row["id"], iso(now)),
            )
        audit(conn, "markdown-sync", "record.import_update", row["id"], {})
    return {"action": "updated", "id": parsed["id"]}


def import_goal_file(ctx: "AppContext", path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    parsed = parse_goal(text)
    file_hash = sha256_text(text)
    row = ctx.db.query_one("SELECT * FROM goals WHERE id = ?", (parsed["id"],))
    now = now_utc()
    goal_type = parsed["type"] if parsed["type"] in ("long", "short", "project") else "short"
    status = parsed["status"] if parsed["status"] in (
        "active",
        "paused",
        "completed",
        "abandoned",
    ) else "active"

    if row is None:
        with ctx.db.write() as conn:
            conn.execute(
                "INSERT INTO goals(id, type, title, background, status, next_action, "
                "review_cycle_days, last_reviewed_at, last_progress_at, target_date, created_at, "
                "updated_at, source, revision, file_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                "'markdown', ?, ?)",
                (
                    parsed["id"],
                    goal_type,
                    parsed["title"] or "未命名目标",
                    parsed["background"],
                    status,
                    parsed["next_action"],
                    parsed["review_cycle_days"],
                    parsed["last_reviewed_at"],
                    parsed["last_progress_at"],
                    parsed["target_date"],
                    parsed["created_at"] or iso(now),
                    parsed["updated_at"] or iso(now),
                    max(1, parsed["revision"]),
                    file_hash,
                ),
            )
            audit(conn, "markdown-sync", "goal.import_create", parsed["id"], {})
        return {"action": "created", "id": parsed["id"]}

    if row["file_hash"] == file_hash:
        return {"action": "unchanged", "id": parsed["id"]}

    with ctx.db.write() as conn:
        snapshot_doc(
            conn,
            "goal",
            row["id"],
            int(row["revision"]),
            {
                "title": row["title"],
                "background": row["background"],
                "next_action": row["next_action"],
                "status": row["status"],
                "review_cycle_days": row["review_cycle_days"],
                "target_date": row["target_date"],
                "last_reviewed_at": row["last_reviewed_at"],
                "last_progress_at": row["last_progress_at"],
                "updated_at": row["updated_at"],
            },
            "markdown-sync",
        )
        conn.execute(
            "INSERT INTO goal_updates(goal_id, kind, note, created_at) VALUES (?, 'import', ?, ?)",
            (row["id"], "从 Markdown 导入外部修改", iso(now)),
        )
        conn.execute(
            "UPDATE goals SET type = ?, title = ?, background = ?, status = ?, next_action = ?, "
            "review_cycle_days = ?, last_reviewed_at = ?, last_progress_at = ?, target_date = ?, "
            "updated_at = ?, revision = ?, file_hash = ? WHERE id = ?",
            (
                goal_type,
                parsed["title"] or row["title"],
                parsed["background"],
                status,
                parsed["next_action"],
                parsed["review_cycle_days"],
                parsed["last_reviewed_at"],
                parsed["last_progress_at"],
                parsed["target_date"],
                parsed["updated_at"] or iso(now),
                max(int(row["revision"]) + 1, parsed["revision"]),
                file_hash,
                row["id"],
            ),
        )
        audit(conn, "markdown-sync", "goal.import_update", row["id"], {})
    return {"action": "updated", "id": parsed["id"]}


def import_review_file(ctx: "AppContext", path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    parsed = parse_review(text)
    file_hash = sha256_text(text)
    row = ctx.db.query_one("SELECT * FROM reviews WHERE id = ?", (parsed["id"],))
    now = now_utc()
    status = parsed["status"] if parsed["status"] in ("draft", "confirmed", "skipped") else "draft"

    if row is None:
        with ctx.db.write() as conn:
            conn.execute(
                "INSERT INTO reviews(id, period_type, period_start, period_end, status, "
                "content_md, ai_draft_md, stats, created_at, updated_at, confirmed_at, revision, "
                "file_hash) VALUES (?, ?, ?, ?, ?, ?, NULL, '{}', ?, ?, ?, ?, ?)",
                (
                    parsed["id"],
                    parsed["period_type"] if parsed["period_type"] in ("weekly", "monthly") else "weekly",
                    parsed["period_start"] or iso(now),
                    parsed["period_end"] or iso(now),
                    status,
                    parsed["content_md"],
                    parsed["created_at"] or iso(now),
                    parsed["updated_at"] or iso(now),
                    parsed["confirmed_at"],
                    max(1, parsed["revision"]),
                    file_hash,
                ),
            )
            audit(conn, "markdown-sync", "review.import_create", parsed["id"], {})
        return {"action": "created", "id": parsed["id"]}

    if row["file_hash"] == file_hash:
        return {"action": "unchanged", "id": parsed["id"]}

    with ctx.db.write() as conn:
        snapshot_doc(
            conn,
            "review",
            row["id"],
            int(row["revision"]),
            {
                "content_md": row["content_md"],
                "status": row["status"],
                "confirmed_at": row["confirmed_at"],
                "period_type": row["period_type"],
                "period_start": row["period_start"],
                "updated_at": row["updated_at"],
            },
            "markdown-sync",
        )
        conn.execute(
            "UPDATE reviews SET content_md = ?, status = ?, confirmed_at = ?, updated_at = ?, "
            "revision = ?, file_hash = ? WHERE id = ?",
            (
                parsed["content_md"],
                status,
                parsed["confirmed_at"],
                parsed["updated_at"] or iso(now),
                max(int(row["revision"]) + 1, parsed["revision"]),
                file_hash,
                row["id"],
            ),
        )
        audit(conn, "markdown-sync", "review.import_update", row["id"], {})
    return {"action": "updated", "id": parsed["id"]}


def rebuild_fts(ctx: "AppContext") -> int:
    rows = ctx.db.query("SELECT * FROM records WHERE deleted_at IS NULL")
    with ctx.db.write() as conn:
        conn.execute("DELETE FROM records_fts")
        for row in rows:
            item = dict(row)
            item["tags"] = json.loads(item.get("tags") or "[]")
            ctx.search.index(conn, item)
    return len(rows)


def sync_records(ctx: "AppContext") -> dict[str, Any]:
    stats: dict[str, Any] = {"scanned": 0, "created": 0, "updated": 0, "corrupt": [], "missing": []}
    seen: set[str] = set()
    root = ctx.store.root / "records"
    paths = sorted(root.rglob("*.md")) if root.exists() else []
    for path in paths:
        stats["scanned"] += 1
        try:
            result = import_record_file(ctx, path)
        except MarkdownParseError as exc:
            stats["corrupt"].append({"file": _rel(ctx, path), "error": str(exc)})
            _audit_corrupt(ctx, path, str(exc))
            continue
        except OSError as exc:
            stats["corrupt"].append({"file": _rel(ctx, path), "error": type(exc).__name__})
            _audit_corrupt(ctx, path, type(exc).__name__)
            continue
        seen.add(result["id"])
        if result["action"] == "created":
            stats["created"] += 1
        elif result["action"] == "updated":
            stats["updated"] += 1

    for row in ctx.db.query("SELECT id FROM records WHERE deleted_at IS NULL"):
        if row["id"] not in seen:
            stats["missing"].append(row["id"])
    return stats


def sync_goals(ctx: "AppContext") -> dict[str, Any]:
    stats: dict[str, Any] = {"scanned": 0, "created": 0, "updated": 0, "corrupt": [], "missing": []}
    seen: set[str] = set()
    root = ctx.store.root / "goals"
    paths = sorted(root.glob("*.md")) if root.exists() else []
    for path in paths:
        stats["scanned"] += 1
        try:
            result = import_goal_file(ctx, path)
        except MarkdownParseError as exc:
            stats["corrupt"].append({"file": _rel(ctx, path), "error": str(exc)})
            _audit_corrupt(ctx, path, str(exc))
            continue
        except OSError as exc:
            stats["corrupt"].append({"file": _rel(ctx, path), "error": type(exc).__name__})
            _audit_corrupt(ctx, path, type(exc).__name__)
            continue
        seen.add(result["id"])
        if result["action"] == "created":
            stats["created"] += 1
        elif result["action"] == "updated":
            stats["updated"] += 1
    for row in ctx.db.query("SELECT id FROM goals"):
        if row["id"] not in seen:
            stats["missing"].append(row["id"])
    return stats


def sync_reviews(ctx: "AppContext") -> dict[str, Any]:
    stats: dict[str, Any] = {"scanned": 0, "created": 0, "updated": 0, "corrupt": [], "missing": []}
    seen: set[str] = set()
    root = ctx.store.root / "reviews"
    paths = sorted(root.rglob("*.md")) if root.exists() else []
    for path in paths:
        stats["scanned"] += 1
        try:
            result = import_review_file(ctx, path)
        except MarkdownParseError as exc:
            stats["corrupt"].append({"file": _rel(ctx, path), "error": str(exc)})
            _audit_corrupt(ctx, path, str(exc))
            continue
        except OSError as exc:
            stats["corrupt"].append({"file": _rel(ctx, path), "error": type(exc).__name__})
            _audit_corrupt(ctx, path, type(exc).__name__)
            continue
        seen.add(result["id"])
        if result["action"] == "created":
            stats["created"] += 1
        elif result["action"] == "updated":
            stats["updated"] += 1
    for row in ctx.db.query("SELECT id FROM reviews"):
        if row["id"] not in seen:
            stats["missing"].append(row["id"])
    return stats


def sync_all(ctx: "AppContext") -> dict[str, Any]:
    records = sync_records(ctx)
    goals = sync_goals(ctx)
    reviews = sync_reviews(ctx)
    fts_rows = rebuild_fts(ctx)
    return {
        "indexed": fts_rows,
        "fts_rows": fts_rows,
        "records": records,
        "goals": goals,
        "reviews": reviews,
    }


def _audit_corrupt(ctx: "AppContext", path: Path, error: str) -> None:
    with ctx.db.write() as conn:
        audit(conn, "markdown-sync", "markdown.corrupt", _rel(ctx, path), {"error": error[:200]})


def record_file_state(ctx: "AppContext", row: dict[str, Any]) -> tuple[Path, str | None]:
    """Return (path, current_file_hash_or_None) without parsing."""
    path = ctx.store.record_path(row)
    if not path.exists():
        return path, None
    return path, sha256_text(path.read_text(encoding="utf-8"))


def record_row_dict(row: dict[str, Any]) -> dict[str, Any]:
    return record_dict(row)
