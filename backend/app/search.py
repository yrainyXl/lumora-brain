"""Full text search over records using SQLite FTS5 (trigram) with a LIKE fallback.

The trigram tokenizer gives usable Chinese substring search; queries shorter
than three characters and FTS misses fall back to LIKE so the app still works
for two-character terms such as "复盘".
"""

from __future__ import annotations

import sqlite3
from typing import Any

from .db import Database


def _fts_query(text: str) -> str:
    # Quote the whole phrase so user input cannot inject FTS syntax.
    escaped = text.replace('"', '""')
    return f'"{escaped}"'


def _snippet(content: str, needle: str, width: int = 60) -> str:
    if not needle:
        return content[:width * 2].replace("\n", " ")
    idx = content.lower().find(needle.lower())
    if idx < 0:
        return content[:width * 2].replace("\n", " ")
    start = max(0, idx - width)
    end = min(len(content), idx + len(needle) + width)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(content) else ""
    return prefix + content[start:end].replace("\n", " ") + suffix


class SearchIndex:
    def __init__(self, db: Database):
        self.db = db
        self._fts = db.fts_available()

    @property
    def fts_enabled(self) -> bool:
        return self._fts

    # -- indexing ----------------------------------------------------------
    def index(self, conn: sqlite3.Connection, record: dict[str, Any]) -> None:
        if not self._fts:
            return
        conn.execute("DELETE FROM records_fts WHERE record_id = ?", (record["id"],))
        conn.execute(
            "INSERT INTO records_fts(record_id, title, content, tags) VALUES (?, ?, ?, ?)",
            (
                record["id"],
                record.get("title", ""),
                record.get("content", ""),
                " ".join(record.get("tags", [])),
            ),
        )

    def remove(self, conn: sqlite3.Connection, record_id: str) -> None:
        if not self._fts:
            return
        conn.execute("DELETE FROM records_fts WHERE record_id = ?", (record_id,))

    # -- querying ----------------------------------------------------------
    def search(
        self,
        text: str,
        *,
        limit: int = 20,
        offset: int = 0,
        goal_id: str | None = None,
        tag: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> list[dict[str, Any]]:
        text = (text or "").strip()
        if not text:
            return []
        if self._fts and len(text) >= 3:
            rows = self._search_fts(text, limit, offset, goal_id, tag, since, until)
            if rows:
                return rows
        return self._search_like(text, limit, offset, goal_id, tag, since, until)

    def _filters(
        self,
        goal_id: str | None,
        tag: str | None,
        since: str | None,
        until: str | None,
        alias: str = "r",
    ) -> tuple[str, list[Any]]:
        clauses = [f"{alias}.deleted_at IS NULL"]
        params: list[Any] = []
        if goal_id:
            clauses.append(f"{alias}.goal_id = ?")
            params.append(goal_id)
        if tag:
            clauses.append(f"{alias}.tags LIKE ?")
            params.append(f'%"{tag}"%')
        if since:
            clauses.append(f"{alias}.created_at >= ?")
            params.append(since)
        if until:
            clauses.append(f"{alias}.created_at <= ?")
            params.append(until)
        return " AND ".join(clauses), params

    def _search_fts(
        self,
        text: str,
        limit: int,
        offset: int,
        goal_id: str | None,
        tag: str | None,
        since: str | None,
        until: str | None,
    ) -> list[dict[str, Any]]:
        if not self._fts or len(text) < 3:
            return []
        where, params = self._filters(goal_id, tag, since, until)
        sql = (
            "SELECT r.*, snippet(records_fts, 2, '⟨', '⟩', '…', 16) AS snip "
            "FROM records_fts JOIN records r ON r.id = records_fts.record_id "
            f"WHERE records_fts MATCH ? AND {where} "
            "ORDER BY r.created_at DESC LIMIT ? OFFSET ?"
        )
        try:
            return self.db.query(sql, [_fts_query(text), *params, limit, offset])
        except sqlite3.OperationalError:
            return []

    def _search_like(
        self,
        text: str,
        limit: int,
        offset: int,
        goal_id: str | None,
        tag: str | None,
        since: str | None,
        until: str | None,
    ) -> list[dict[str, Any]]:
        where, params = self._filters(goal_id, tag, since, until)
        like = f"%{text}%"
        sql = (
            "SELECT r.*, '' AS snip FROM records r "
            f"WHERE {where} AND (r.content LIKE ? OR r.title LIKE ?) "
            "ORDER BY r.created_at DESC LIMIT ? OFFSET ?"
        )
        rows = self.db.query(sql, [*params, like, like, limit, offset])
        for row in rows:
            row["snip"] = _snippet(row.get("content", ""), text)
        return rows
