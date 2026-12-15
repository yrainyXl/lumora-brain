"""Shared service helpers: row mapping, audit, idempotency, job claims."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any, Sequence

from ..db import Database
from ..timeutil import iso, now_utc


class NotFound(Exception):
    pass


class Conflict(Exception):
    def __init__(self, message: str, current: dict | None = None):
        super().__init__(message)
        self.current = current or {}


class ValidationError(Exception):
    pass


def load_json(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def audit(
    conn: sqlite3.Connection,
    actor: str,
    action: str,
    target: str = "",
    meta: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        "INSERT INTO audit_log(at, actor, action, target, meta) VALUES (?, ?, ?, ?, ?)",
        (iso(now_utc()), actor[:64], action[:80], target[:120], dump_json(meta or {})),
    )


def snapshot_doc(
    conn: sqlite3.Connection,
    doc_type: str,
    doc_id: str,
    revision: int,
    payload: dict[str, Any],
    editor: str,
) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO doc_revisions(doc_type, doc_id, revision, payload, editor, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (doc_type, doc_id, max(1, int(revision)), dump_json(payload), editor[:64], iso(now_utc())),
    )


def record_dict(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out["tags"] = load_json(out.get("tags"), [])
    return out


def goal_dict(row: dict[str, Any], *, record_count: int = 0, pending: int = 0) -> dict[str, Any]:
    from ..timeutil import days_between

    out = dict(row)
    out["days_since_progress"] = days_between(out.get("last_progress_at") or out.get("created_at"))
    out["record_count"] = record_count
    out["pending_reminders"] = pending
    return out


def reminder_dict(row: dict[str, Any], *, tz: str = "Asia/Shanghai") -> dict[str, Any]:
    from ..timeutil import parse_iso

    out = dict(row)
    out["source_ids"] = load_json(out.get("source_ids"), [])
    out["recurrence"] = load_json(out.get("recurrence"), None)
    out["meta"] = load_json(out.get("meta"), {})
    out["requires_confirmation"] = bool(out.get("requires_confirmation"))
    due = parse_iso(out.get("due_at"))
    snooze = parse_iso(out.get("snooze_until"))
    now = now_utc()
    effective = snooze or due
    out["is_due"] = bool(
        out.get("status") in ("pending", "snoozed") and effective is not None and effective <= now
    )
    return out


def get_idempotent(db: Database, request_id: str, scope: str) -> dict[str, Any] | None:
    row = db.query_one(
        "SELECT status_code, response FROM idempotency WHERE request_id = ? AND scope = ?",
        (request_id, scope),
    )
    if row is None:
        return None
    return {"status_code": row["status_code"], "response": load_json(row["response"], {})}


def put_idempotent(
    db: Database, request_id: str, scope: str, status_code: int, response: dict[str, Any]
) -> None:
    db.execute(
        "INSERT OR REPLACE INTO idempotency(request_id, scope, status_code, response, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (request_id, scope, status_code, dump_json(response), iso(now_utc())),
    )


def claim_job(db: Database, key: str, window: str) -> bool:
    """Return True exactly once per ``key``/``window`` (restart safe, no duplicates)."""
    full_key = f"{key}:{window}"
    with db.write() as conn:
        cur = conn.execute(
            "INSERT INTO jobs(key, last_run_at, last_status, detail) VALUES (?, ?, 'running', '') "
            "ON CONFLICT(key) DO NOTHING",
            (full_key, iso(now_utc())),
        )
        return cur.rowcount == 1


def finish_job(db: Database, key: str, window: str, status: str, detail: str = "") -> None:
    db.execute(
        "UPDATE jobs SET last_status = ?, detail = ? WHERE key = ?",
        (status, detail[:500], f"{key}:{window}"),
    )


def get_setting(db: Database, key: str) -> str | None:
    row = db.query_one("SELECT value FROM settings WHERE key = ?", (key,))
    return row["value"] if row else None


def set_setting(db: Database, key: str, value: str) -> None:
    db.execute(
        "INSERT INTO settings(key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, value, iso(now_utc())),
    )


def paginate(limit: int, offset: int) -> tuple[int, int]:
    return max(1, min(int(limit), 200)), max(0, int(offset))


def parse_day(value: str | None) -> datetime | None:
    from ..timeutil import parse_iso

    return parse_iso(value)


def truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def rows_to_out(rows: Sequence[dict[str, Any]], mapper) -> list[dict[str, Any]]:
    return [mapper(dict(row)) for row in rows]
