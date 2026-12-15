"""Goal service — the Markdown document is authoritative for goal content.

The file holds the title, background, next action and status; SQLite keeps the
index, links, progress history and scheduling fields.  External edits are
imported before any write, so a database update can never silently overwrite a
hand-edited goal document.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..ids import new_id
from ..markdown_store import MarkdownParseError, sha256_text
from ..schemas import GoalCreate, GoalUpdate
from ..timeutil import iso, now_utc
from .base import (
    NotFound,
    snapshot_doc,
    ValidationError,
    audit,
    get_idempotent,
    goal_dict,
    put_idempotent,
    record_dict,
)
from .markdown_sync import import_goal_file

if TYPE_CHECKING:  # pragma: no cover
    from ..context import AppContext


class GoalService:
    def __init__(self, ctx: "AppContext"):
        self.ctx = ctx
        self.db = ctx.db
        self.store = ctx.store

    # -- queries -----------------------------------------------------------
    def get_row(self, goal_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM goals WHERE id = ?", (goal_id,))
        if row is None:
            raise NotFound("goal not found")
        return row

    def sync(self, goal_id: str) -> dict[str, Any]:
        """Import the Markdown file when it changed outside the service."""
        row = self.get_row(goal_id)
        path = self.store.goal_path(row)
        if path.exists():
            try:
                file_hash = sha256_text(path.read_text(encoding="utf-8"))
                if file_hash != row.get("file_hash"):
                    import_goal_file(self.ctx, path)
                    row = self.get_row(goal_id)
            except MarkdownParseError:
                # Corrupt file: keep the indexed copy, never overwrite the file.
                pass
        return row

    def list(
        self,
        *,
        status: str | None = None,
        goal_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses = ["1 = 1"]
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if goal_type:
            clauses.append("type = ?")
            params.append(goal_type)
        rows = self.db.query(
            f"SELECT * FROM goals WHERE {' AND '.join(clauses)} "
            "ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'paused' THEN 1 ELSE 2 END, "
            "updated_at DESC LIMIT ? OFFSET ?",
            [*params, max(1, min(limit, 200)), max(0, offset)],
        )
        out = []
        for row in rows:
            out.append(
                goal_dict(
                    row,
                    record_count=int(
                        self.db.scalar(
                            "SELECT count(*) FROM goal_links WHERE goal_id = ?", (row["id"],)
                        )
                        or 0
                    ),
                    pending=int(
                        self.db.scalar(
                            "SELECT count(*) FROM reminders WHERE goal_id = ? AND status IN "
                            "('pending','snoozed')",
                            (row["id"],),
                        )
                        or 0
                    ),
                )
            )
        return out

    def detail(self, goal_id: str) -> dict[str, Any]:
        row = self.sync(goal_id)
        base = goal_dict(
            row,
            record_count=int(
                self.db.scalar("SELECT count(*) FROM goal_links WHERE goal_id = ?", (goal_id,)) or 0
            ),
            pending=int(
                self.db.scalar(
                    "SELECT count(*) FROM reminders WHERE goal_id = ? AND status IN "
                    "('pending','snoozed')",
                    (goal_id,),
                )
                or 0
            ),
        )
        records = self.db.query(
            "SELECT r.* FROM records r JOIN goal_links l ON l.record_id = r.id "
            "WHERE l.goal_id = ? AND r.deleted_at IS NULL ORDER BY r.created_at DESC LIMIT 20",
            (goal_id,),
        )
        updates = self.db.query(
            "SELECT * FROM goal_updates WHERE goal_id = ? ORDER BY created_at DESC LIMIT 50",
            (goal_id,),
        )
        base["records"] = [record_dict(r) for r in records]
        base["updates"] = updates
        return base

    def get(self, goal_id: str) -> dict[str, Any]:
        return goal_dict(self.sync(goal_id))

    # -- writes (Markdown first) -------------------------------------------
    def create(
        self, payload: GoalCreate, actor: str, request_id: str | None = None
    ) -> tuple[dict[str, Any], bool]:
        if request_id:
            cached = get_idempotent(self.db, request_id, "goal.create")
            if cached is not None:
                return cached["response"], False

        now = now_utc()
        goal = {
            "id": new_id("goal", now),
            "type": payload.type,
            "title": payload.title,
            "background": payload.background,
            "status": payload.status,
            "next_action": payload.next_action,
            "review_cycle_days": payload.review_cycle_days,
            "last_reviewed_at": None,
            "last_progress_at": iso(now),
            "target_date": payload.target_date,
            "created_at": iso(now),
            "updated_at": iso(now),
            "source": "api",
            "revision": 1,
            "file_hash": "",
        }
        path, text = self.store.write_goal(goal, [], [])
        file_hash = sha256_text(text)

        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO goals(id, type, title, background, status, next_action, "
                "review_cycle_days, last_reviewed_at, last_progress_at, target_date, created_at, "
                "updated_at, source, revision, file_hash) VALUES (:id, :type, :title, :background, "
                ":status, :next_action, :review_cycle_days, :last_reviewed_at, :last_progress_at, "
                ":target_date, :created_at, :updated_at, :source, :revision, :file_hash)",
                {**goal, "file_hash": file_hash},
            )
            conn.execute(
                "INSERT INTO goal_updates(goal_id, kind, note, created_at) VALUES (?, 'created', ?, ?)",
                (goal["id"], "创建目标", iso(now)),
            )
            audit(conn, actor, "goal.create", goal["id"], {"type": payload.type})

        goal["file_hash"] = file_hash
        out = goal_dict(goal)
        out["content_source"] = "markdown"
        out["etag"] = file_hash
        if request_id:
            put_idempotent(self.db, request_id, "goal.create", 201, out)
        return out, True

    def update(self, goal_id: str, payload: GoalUpdate, actor: str) -> dict[str, Any]:
        current = self.sync(goal_id)
        provided = payload.model_fields_set
        updates: dict[str, Any] = {}
        for field in ("title", "background", "next_action", "review_cycle_days", "target_date"):
            if field in provided and getattr(payload, field) is not None:
                updates[field] = getattr(payload, field)
        if "status" in provided and payload.status is not None:
            updates["status"] = payload.status

        if not updates:
            return goal_dict(current)

        now = now_utc()
        merged = {**current, **updates, "updated_at": iso(now), "revision": int(current["revision"]) + 1}
        _path, text = self.store.write_goal(
            merged,
            self._linked_records(goal_id),
            self._updates(goal_id),
        )
        file_hash = sha256_text(text)

        sets = ", ".join(f"{key} = ?" for key in updates)
        with self.db.write() as conn:
            snapshot_doc(
                conn,
                "goal",
                goal_id,
                int(current["revision"]),
                {
                    "title": current["title"],
                    "background": current["background"],
                    "next_action": current["next_action"],
                    "status": current["status"],
                    "review_cycle_days": current["review_cycle_days"],
                    "target_date": current["target_date"],
                    "updated_at": current["updated_at"],
                },
                actor,
            )
            conn.execute(
                f"UPDATE goals SET {sets}, updated_at = ?, revision = ?, file_hash = ? WHERE id = ?",
                [*updates.values(), iso(now), merged["revision"], file_hash, goal_id],
            )
            if "status" in updates:
                conn.execute(
                    "INSERT INTO goal_updates(goal_id, kind, note, created_at) "
                    "VALUES (?, 'status', ?, ?)",
                    (goal_id, f"状态变更为 {updates['status']}", iso(now)),
                )
            audit(conn, actor, "goal.update", goal_id, {"fields": sorted(updates)})

        if updates.get("status") not in (None, "active"):
            self.ctx.planner.cancel_goal_plan(goal_id)
        return goal_dict(self.get_row(goal_id))

    def add_progress(
        self, goal_id: str, note: str, actor: str, record_id: str | None = None
    ) -> dict[str, Any]:
        self.sync(goal_id)
        if record_id:
            exists = self.db.scalar(
                "SELECT 1 FROM records WHERE id = ? AND deleted_at IS NULL", (record_id,)
            )
            if not exists:
                raise ValidationError("record_id does not exist")
        now = now_utc()
        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO goal_updates(goal_id, kind, note, record_id, created_at) "
                "VALUES (?, 'progress', ?, ?, ?)",
                (goal_id, note, record_id, iso(now)),
            )
            conn.execute(
                "UPDATE goals SET last_progress_at = ?, updated_at = ? WHERE id = ?",
                (iso(now), iso(now), goal_id),
            )
            if record_id:
                conn.execute(
                    "INSERT OR IGNORE INTO goal_links(goal_id, record_id, created_at) VALUES (?, ?, ?)",
                    (goal_id, record_id, iso(now)),
                )
                conn.execute(
                    "UPDATE records SET goal_id = ?, updated_at = ? WHERE id = ?",
                    (goal_id, iso(now), record_id),
                )
            audit(conn, actor, "goal.progress", goal_id, {"record_id": record_id})
        self._mirror(goal_id)
        return goal_dict(self.get_row(goal_id))

    def link_record(self, goal_id: str, record_id: str, actor: str) -> dict[str, Any]:
        self.sync(goal_id)
        record = self.db.query_one(
            "SELECT * FROM records WHERE id = ? AND deleted_at IS NULL", (record_id,)
        )
        if record is None:
            raise NotFound("record not found")
        now = now_utc()
        with self.db.write() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO goal_links(goal_id, record_id, created_at) VALUES (?, ?, ?)",
                (goal_id, record_id, iso(now)),
            )
            conn.execute(
                "UPDATE records SET goal_id = ?, updated_at = ? WHERE id = ?",
                (goal_id, iso(now), record_id),
            )
            conn.execute(
                "UPDATE goals SET last_progress_at = ?, updated_at = ? WHERE id = ?",
                (iso(now), iso(now), goal_id),
            )
            audit(conn, actor, "goal.link_record", goal_id, {"record_id": record_id})
        self._mirror(goal_id)
        return goal_dict(self.get_row(goal_id))

    def mark_reviewed(self, goal_id: str, actor: str, note: str = "") -> dict[str, Any]:
        self.sync(goal_id)
        now = now_utc()
        with self.db.write() as conn:
            conn.execute(
                "UPDATE goals SET last_reviewed_at = ?, updated_at = ? WHERE id = ?",
                (iso(now), iso(now), goal_id),
            )
            conn.execute(
                "INSERT INTO goal_updates(goal_id, kind, note, created_at) VALUES (?, 'review', ?, ?)",
                (goal_id, note or "完成一次目标回顾", iso(now)),
            )
            audit(conn, actor, "goal.review", goal_id, {})
        self._mirror(goal_id)
        return goal_dict(self.get_row(goal_id))

    # -- internals ---------------------------------------------------------
    def _linked_records(self, goal_id: str) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT r.* FROM records r JOIN goal_links l ON l.record_id = r.id "
            "WHERE l.goal_id = ? AND r.deleted_at IS NULL ORDER BY r.created_at DESC LIMIT 20",
            (goal_id,),
        )
        return [record_dict(row) for row in rows]

    def _updates(self, goal_id: str) -> list[dict[str, Any]]:
        return self.db.query(
            "SELECT * FROM goal_updates WHERE goal_id = ? ORDER BY created_at DESC LIMIT 30",
            (goal_id,),
        )

    def _mirror(self, goal_id: str) -> None:
        goal = self.get_row(goal_id)
        _path, text = self.store.write_goal(
            goal, self._linked_records(goal_id), self._updates(goal_id)
        )
        self.db.execute(
            "UPDATE goals SET file_hash = ? WHERE id = ?",
            (sha256_text(text), goal_id),
        )

    def stale(self, stale_days: int, tz: str) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT * FROM goals WHERE status = 'active' ORDER BY updated_at ASC"
        )
        from ..timeutil import days_between

        out = []
        for row in rows:
            days = days_between(row.get("last_progress_at") or row.get("created_at"))
            if days is not None and days >= stale_days:
                item = goal_dict(row)
                item["days_since_progress"] = days
                out.append(item)
        return out
