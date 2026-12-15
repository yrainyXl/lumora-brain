"""Consistency audit — Markdown is authoritative, SQLite is the index.

``verify`` never writes: it reports corrupt files, unindexed files, files whose
index is stale, records whose file disappeared, and FTS row-count drift.
``reindex`` (markdown_sync.sync_all) imports the Markdown tree into SQLite/FTS.
"""

from __future__ import annotations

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
from .base import audit

if TYPE_CHECKING:  # pragma: no cover
    from ..context import AppContext


def _rel(ctx: "AppContext", path: Path) -> str:
    try:
        return str(path.relative_to(ctx.store.root))
    except ValueError:  # pragma: no cover
        return path.name


def _scan(
    ctx: "AppContext",
    root: Path,
    parser,
    table: str,
    hash_column: str = "file_hash",
) -> dict[str, Any]:
    corrupt: list[dict[str, str]] = []
    unindexed: list[str] = []
    mismatched: list[str] = []
    seen: set[str] = set()
    paths = sorted(root.rglob("*.md")) if root.exists() else []
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
            parsed = parser(text)
        except MarkdownParseError as exc:
            corrupt.append({"file": _rel(ctx, path), "error": str(exc)})
            continue
        except OSError as exc:
            corrupt.append({"file": _rel(ctx, path), "error": type(exc).__name__})
            continue
        seen.add(parsed["id"])
        row = ctx.db.query_one(f"SELECT * FROM {table} WHERE id = ?", (parsed["id"],))
        if row is None:
            unindexed.append(parsed["id"])
            continue
        file_hash = sha256_text(text)
        content_mismatch = False
        if table == "records":
            content_mismatch = row["content_hash"] != sha256_text(
                normalize_content(parsed["content"])
            )
        if row.get(hash_column) != file_hash or content_mismatch:
            mismatched.append(parsed["id"])
    return {
        "scanned": len(paths),
        "corrupt": corrupt,
        "unindexed": unindexed,
        "mismatched": mismatched,
        "seen": seen,
    }


def verify_consistency(ctx: "AppContext") -> dict[str, Any]:
    records_scan = _scan(ctx, ctx.store.root / "records", parse_record, "records")
    goals_scan = _scan(ctx, ctx.store.root / "goals", parse_goal, "goals")
    reviews_scan = _scan(ctx, ctx.store.root / "reviews", parse_review, "reviews")

    missing_records = [
        row["id"]
        for row in ctx.db.query("SELECT id FROM records WHERE deleted_at IS NULL")
        if row["id"] not in records_scan["seen"]
    ]
    missing_goals = [
        row["id"]
        for row in ctx.db.query("SELECT id FROM goals")
        if row["id"] not in goals_scan["seen"]
    ]
    missing_reviews = [
        row["id"]
        for row in ctx.db.query("SELECT id FROM reviews")
        if row["id"] not in reviews_scan["seen"]
    ]

    fts_rows = int(ctx.db.scalar("SELECT count(*) FROM records_fts") or 0)
    live_records = int(
        ctx.db.scalar("SELECT count(*) FROM records WHERE deleted_at IS NULL") or 0
    )

    report = {
        "authority": "markdown",
        "records": {
            "scanned": records_scan["scanned"],
            "corrupt": records_scan["corrupt"],
            "unindexed": records_scan["unindexed"],
            "pending_sync": records_scan["mismatched"],
            "missing_files": missing_records,
        },
        "goals": {
            "scanned": goals_scan["scanned"],
            "corrupt": goals_scan["corrupt"],
            "unindexed": goals_scan["unindexed"],
            "pending_sync": goals_scan["mismatched"],
            "missing_files": missing_goals,
        },
        "reviews": {
            "scanned": reviews_scan["scanned"],
            "corrupt": reviews_scan["corrupt"],
            "unindexed": reviews_scan["unindexed"],
            "pending_sync": reviews_scan["mismatched"],
            "missing_files": missing_reviews,
        },
        "fts_rows": fts_rows,
        "fts_matches_records": fts_rows == live_records,
        "ok": (
            not records_scan["corrupt"]
            and not goals_scan["corrupt"]
            and not reviews_scan["corrupt"]
            and not records_scan["unindexed"]
            and not goals_scan["unindexed"]
            and not reviews_scan["unindexed"]
            and not records_scan["mismatched"]
            and not goals_scan["mismatched"]
            and not reviews_scan["mismatched"]
            and not missing_records
            and not missing_goals
            and not missing_reviews
            and fts_rows == live_records
        ),
    }
    return report


def reindex(ctx: "AppContext") -> dict[str, Any]:
    """Compatibility shim: reindex means "import Markdown", never rewrite files."""
    from .markdown_sync import sync_all

    return sync_all(ctx)


def audit_corrupt(ctx: "AppContext", path: Path, error: str) -> None:
    with ctx.db.write() as conn:
        audit(conn, "markdown-sync", "markdown.corrupt", _rel(ctx, path), {"error": error[:200]})
        conn.execute("SELECT 1")
    _ = iso(now_utc())
