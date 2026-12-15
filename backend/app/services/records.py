"""Record service — Markdown is authoritative for the body, SQLite indexes it.

* create: write the Markdown file first, then index it.
* read: prefer the file; import external changes before returning.
* update: requires an If-Match when the file changed outside the service;
  otherwise the caller gets 409 with the current file content (no silent loss).
* delete: keep the body in Markdown with ``deleted: true``; soft-delete the index.
"""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING, Any

from ..ids import content_hash as body_hash
from ..ids import new_id
from ..markdown_store import (
    MarkdownParseError,
    normalize_content,
    parse_record,
    sha256_text,
)
from ..schemas import RecordCreate, RecordUpdate
from ..timeutil import iso, now_utc
from .base import (
    Conflict,
    NotFound,
    ValidationError,
    audit,
    dump_json,
    paginate,
    record_dict,
    truncate,
)
from .markdown_sync import import_record_file

if TYPE_CHECKING:  # pragma: no cover
    from ..context import AppContext


class RecordService:
    def __init__(self, ctx: "AppContext"):
        self.ctx = ctx
        self.db = ctx.db
        self.store = ctx.store
        self.search = ctx.search

    # -- queries -----------------------------------------------------------
    def _row(self, record_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM records WHERE id = ?", (record_id,))
        if row is None:
            raise NotFound("record not found")
        return row

    def get(self, record_id: str) -> dict[str, Any]:
        row = self._row(record_id)
        path = self.store.record_path(row)
        if not path.exists():
            if row["deleted_at"]:
                raise NotFound("record not found")
            out = record_dict(row)
            out["content_source"] = "index-missing"
            out["etag"] = row["content_hash"]
            out["warning"] = "markdown file is missing; serving the last indexed copy"
            return out

        text = path.read_text(encoding="utf-8")
        file_hash = sha256_text(text)
        if file_hash != row["file_hash"]:
            try:
                import_record_file(self.ctx, path)
            except MarkdownParseError as exc:
                out = record_dict(row)
                out["content_source"] = "index-corrupt"
                out["etag"] = row["content_hash"]
                out["warning"] = (
                    f"markdown file is corrupt ({exc}); serving the last indexed copy"
                )
                return out
            row = self._row(record_id)
            text = path.read_text(encoding="utf-8")
            file_hash = sha256_text(text)

        if row["deleted_at"]:
            raise NotFound("record not found")

        try:
            parsed = parse_record(text)
        except MarkdownParseError as exc:
            out = record_dict(row)
            out["content_source"] = "index-corrupt"
            out["etag"] = row["content_hash"]
            out["warning"] = f"markdown file is corrupt ({exc}); serving the last indexed copy"
            return out
        out = record_dict(row)
        out.update(
            {
                "title": parsed["title"] or row["title"],
                "content": parsed["content"],
                "tags": parsed["tags"],
                "goal_id": parsed["goal_id"],
                "occurred_at": parsed["occurred_at"] or row["occurred_at"],
                "updated_at": parsed["updated_at"] or row["updated_at"],
                "revision": max(int(row["revision"]), parsed["revision"]),
                "content_source": "markdown",
                "etag": file_hash,
            }
        )
        return out

    def list(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        goal_id: str | None = None,
        source: str | None = None,
        tag: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> list[dict[str, Any]]:
        limit, offset = paginate(limit, offset)
        clauses = ["deleted_at IS NULL"]
        params: list[Any] = []
        if goal_id:
            clauses.append("goal_id = ?")
            params.append(goal_id)
        if source:
            clauses.append("source = ?")
            params.append(source)
        if tag:
            clauses.append("tags LIKE ?")
            params.append(f'%"{tag}"%')
        if since:
            clauses.append("created_at >= ?")
            params.append(since)
        if until:
            clauses.append("created_at <= ?")
            params.append(until)
        rows = self.db.query(
            f"SELECT * FROM records WHERE {' AND '.join(clauses)} "
            "ORDER BY created_at DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        )
        return [record_dict(row) for row in rows]

    def search_text(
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
        limit, offset = paginate(limit, offset)
        rows = self.search.search(
            text, limit=limit, offset=offset, goal_id=goal_id, tag=tag, since=since, until=until
        )
        hits: list[dict[str, Any]] = []
        for row in rows:
            record = record_dict(row)
            hits.append({"record": record, "snippet": row.get("snip") or "", "score": None})
        return hits

    def revisions(self, record_id: str) -> list[dict[str, Any]]:
        self.get(record_id)
        return self.db.query(
            "SELECT * FROM record_revisions WHERE record_id = ? ORDER BY revision DESC",
            (record_id,),
        )

    def count_since(self, since_iso: str) -> int:
        return int(
            self.db.scalar(
                "SELECT count(*) FROM records WHERE deleted_at IS NULL AND created_at >= ?",
                (since_iso,),
            )
            or 0
        )

    # -- writes (Markdown first) -------------------------------------------
    def create(
        self, payload: RecordCreate, actor: str, request_id: str | None = None
    ) -> tuple[dict[str, Any], bool]:
        if request_id:
            existing = self.db.query_one(
                "SELECT * FROM records WHERE client_request_id = ?", (request_id,)
            )
            if existing is not None:
                return record_dict(existing), False

        if payload.goal_id and not self._goal_exists(payload.goal_id):
            raise ValidationError("goal_id does not exist")

        now = now_utc()
        content = normalize_content(payload.content)
        occurred = payload.occurred_at or now
        title = (payload.title or "").strip() or self._derive_title(content)
        record = {
            "id": new_id("record", now),
            "created_at": iso(now),
            "updated_at": iso(now),
            "occurred_at": iso(occurred),
            "source": payload.source,
            "title": truncate(title, 200),
            "content": content,
            "tags": payload.tags,
            "goal_id": payload.goal_id,
            "deleted_at": None,
            "revision": 1,
            "client_request_id": request_id,
            "content_hash": body_hash(content),
            "file_hash": "",
        }

        # 1) authoritative Markdown first (atomic write).
        path = self.store.record_path(record)
        text = self.store.render_record(record)
        self.store.write_text(path, text)
        file_hash = sha256_text(text)
        record["file_hash"] = file_hash

        try:
            with self.db.write() as conn:
                conn.execute(
                    "INSERT INTO records(id, created_at, updated_at, occurred_at, source, title, "
                    "content, tags, goal_id, deleted_at, revision, client_request_id, content_hash, "
                    "file_hash) VALUES (:id, :created_at, :updated_at, :occurred_at, :source, "
                    ":title, :content, :tags, :goal_id, :deleted_at, :revision, :client_request_id, "
                    ":content_hash, :file_hash)",
                    {**record, "tags": dump_json(record["tags"])},
                )
                self.search.index(conn, record)
                if payload.goal_id:
                    self._link_goal(conn, payload.goal_id, record["id"], now)
                audit(conn, actor, "record.create", record["id"], {"source": payload.source})
        except sqlite3.IntegrityError:
            if request_id:
                existing = self.db.query_one(
                    "SELECT * FROM records WHERE client_request_id = ?", (request_id,)
                )
                if existing is not None:
                    # The file we just wrote is an orphan with a fresh id; sync will
                    # import it as a separate record only if it has a valid id, so
                    # remove the duplicate body to avoid a phantom record.
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:  # pragma: no cover
                        pass
                    return record_dict(existing), False
            raise

        out = record_dict(record)
        out["content_source"] = "markdown"
        out["etag"] = file_hash
        return out, True

    def update(
        self,
        record_id: str,
        payload: RecordUpdate,
        actor: str,
        if_match: str | None = None,
    ) -> dict[str, Any]:
        row = self._row(record_id)
        if row["deleted_at"]:
            raise NotFound("record not found")

        path = self.store.record_path(row)
        file_hash: str | None = None
        text: str | None = None
        if path.exists():
            text = path.read_text(encoding="utf-8")
            file_hash = sha256_text(text)

        expected = (if_match or "").strip().strip('"') or None

        if text is not None and file_hash != row["file_hash"]:
            # External edit: only allow overwrite when the caller proves they saw it.
            if expected == file_hash:
                try:
                    import_record_file(self.ctx, path)
                except MarkdownParseError as exc:
                    raise Conflict(
                        f"markdown file is corrupt; fix the file before editing ({exc})",
                        current={
                            "id": record_id,
                            "revision": int(row["revision"]),
                            "etag": file_hash,
                            "content": row["content"],
                            "title": row["title"],
                        },
                    ) from exc
                row = self._row(record_id)
                text = path.read_text(encoding="utf-8")
                file_hash = sha256_text(text)
            else:
                try:
                    parsed = parse_record(text)
                except MarkdownParseError as exc:
                    raise Conflict(
                        f"markdown file is corrupt; fix the file before editing ({exc})",
                        current={
                            "id": record_id,
                            "revision": int(row["revision"]),
                            "etag": file_hash,
                            "content": row["content"],
                            "title": row["title"],
                        },
                    ) from exc
                raise Conflict(
                    "markdown changed outside the service; pass If-Match with the current ETag",
                    current={
                        "id": record_id,
                        "revision": max(int(row["revision"]), parsed["revision"]),
                        "etag": file_hash,
                        "content": parsed["content"],
                        "title": parsed["title"],
                    },
                )
        elif expected is not None and expected != (file_hash or row["content_hash"]):
            raise Conflict(
                "If-Match does not match the current record",
                current={
                    "id": record_id,
                    "revision": int(row["revision"]),
                    "etag": file_hash or row["content_hash"],
                    "content": row["content"],
                    "title": row["title"],
                },
            )

        current = record_dict(row)
        provided = payload.model_fields_set
        new_title = (
            payload.title
            if "title" in provided and payload.title is not None
            else current["title"]
        )
        new_content = (
            normalize_content(payload.content)
            if "content" in provided and payload.content is not None
            else normalize_content(current["content"])
        )
        new_tags = (
            payload.tags if "tags" in provided and payload.tags is not None else current["tags"]
        )
        new_goal = payload.goal_id if "goal_id" in provided else current["goal_id"]
        if new_goal and not self._goal_exists(new_goal):
            raise ValidationError("goal_id does not exist")

        changed = (
            new_title != current["title"]
            or new_content != normalize_content(current["content"])
            or new_tags != current["tags"]
            or new_goal != current["goal_id"]
        )
        if not changed:
            return self.get(record_id)

        now = now_utc()
        revision = int(current["revision"]) + 1
        updated = {
            **current,
            "title": truncate(new_title, 200),
            "content": new_content,
            "tags": new_tags,
            "goal_id": new_goal,
            "revision": revision,
            "updated_at": iso(now),
            "content_hash": body_hash(new_content),
        }
        text = self.store.render_record(updated)
        self.store.write_text(path, text)
        new_file_hash = sha256_text(text)

        with self.db.write() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO record_revisions(record_id, revision, title, content, "
                "tags, goal_id, editor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record_id,
                    current["revision"],
                    current["title"],
                    current["content"],
                    dump_json(current["tags"]),
                    current["goal_id"],
                    actor[:64],
                    iso(now),
                ),
            )
            conn.execute(
                "UPDATE records SET title = ?, content = ?, tags = ?, goal_id = ?, revision = ?, "
                "updated_at = ?, content_hash = ?, file_hash = ? WHERE id = ?",
                (
                    updated["title"],
                    updated["content"],
                    dump_json(new_tags),
                    new_goal,
                    revision,
                    iso(now),
                    updated["content_hash"],
                    new_file_hash,
                    record_id,
                ),
            )
            self.search.index(conn, updated)
            if new_goal:
                self._link_goal(conn, new_goal, record_id, now)
            audit(conn, actor, "record.update", record_id, {"revision": revision})

        self.ctx.planner.recompute_record(record_id)
        self.ctx.planner.invalidate_plan_record(record_id)
        return self.get(record_id)

    def delete(self, record_id: str, actor: str) -> None:
        row = self._row(record_id)
        if row["deleted_at"]:
            return
        now = now_utc()
        record = record_dict(row)
        path = self.store.record_path(row)
        text = self.store.render_record(record, deleted=True)
        self.store.write_text(path, text)
        file_hash = sha256_text(text)
        with self.db.write() as conn:
            conn.execute(
                "UPDATE records SET deleted_at = ?, updated_at = ?, file_hash = ? WHERE id = ?",
                (iso(now), iso(now), file_hash, record_id),
            )
            self.search.remove(conn, record_id)
            audit(conn, actor, "record.delete", record_id, {})
        self.ctx.classifier.invalidate(record_id)
        self.ctx.planner.recompute_record(record_id)
        self.ctx.planner.invalidate_plan_record(record_id)

    # -- internals ---------------------------------------------------------
    def _goal_exists(self, goal_id: str) -> bool:
        return bool(self.db.scalar("SELECT 1 FROM goals WHERE id = ?", (goal_id,)))

    def _link_goal(
        self, conn: sqlite3.Connection, goal_id: str, record_id: str, now
    ) -> None:
        conn.execute(
            "INSERT OR IGNORE INTO goal_links(goal_id, record_id, created_at) VALUES (?, ?, ?)",
            (goal_id, record_id, iso(now)),
        )
        conn.execute(
            "UPDATE goals SET last_progress_at = ?, updated_at = ? WHERE id = ?",
            (iso(now), iso(now), goal_id),
        )

    @staticmethod
    def _derive_title(content: str) -> str:
        first = content.strip().splitlines()[0] if content.strip() else ""
        return truncate(first, 80) or "未命名记录"
