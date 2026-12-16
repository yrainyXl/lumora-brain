"""Sleep check-ins (docs/SLEEP.md).

Structured time data with SQLite as the authority.  Nothing here writes Markdown, creates
records or reaches the classifier, planner, reminders or AI engine.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from ..ids import new_id
from ..timeutil import iso, now_utc, parse_iso, to_local
from .base import audit, dump_json, load_json, snapshot_doc

if TYPE_CHECKING:  # pragma: no cover
    from ..context import AppContext

DEDUPE_WINDOW = timedelta(minutes=10)
STALE_AFTER = timedelta(hours=16)
MAX_DURATION = timedelta(hours=20)
FUTURE_TOLERANCE = timedelta(minutes=5)
OFFLINE_WINDOW = timedelta(days=7)
OFFLINE_THRESHOLD = timedelta(minutes=2)
OPEN_END = "9999-12-31T00:00:00Z"

_PUBLIC = (
    "id", "sleep_at", "wake_at", "night_date", "duration_min", "status",
    "sleep_source", "wake_source", "revision", "created_at", "updated_at",
)


def _utc(value: datetime | None) -> datetime | None:
    """Naive datetimes are taken as UTC, like every stored timestamp."""
    if value is None:
        return None
    return parse_iso(value.isoformat())


class SleepError(Exception):
    """Carries the machine-readable error code documented in docs/SLEEP.md §3."""

    def __init__(self, status_code: int, code: str, detail: str, current: dict | None = None):
        super().__init__(detail)
        self.status_code = status_code
        self.code = code
        self.detail = detail
        self.current = current


def session_out(row: dict[str, Any] | sqlite3.Row, **flags: bool) -> dict[str, Any]:
    data = dict(row)
    out = {key: data.get(key) for key in _PUBLIC}
    out.update({"replayed": False, "deduped": False})
    out.update(flags)
    return out


class SleepService:
    def __init__(self, ctx: "AppContext"):
        self.ctx = ctx

    @property
    def db(self):
        return self.ctx.db

    @property
    def tz(self) -> str:
        return self.ctx.settings.timezone

    # -- helpers ----------------------------------------------------------
    def night_date(self, sleep_at: datetime) -> str:
        """§3.1: local date of (sleep_at − 12 h)."""
        local = to_local(sleep_at, self.tz)
        assert local is not None
        return (local - timedelta(hours=12)).date().isoformat()

    @staticmethod
    def _duration(start: datetime, end: datetime) -> int:
        return int((end - start).total_seconds() // 60)

    def _check_time(self, at: datetime, now: datetime) -> None:
        if at > now + FUTURE_TOLERANCE:
            raise SleepError(422, "future_time", "打卡时间晚于服务器时间")
        if at < now - OFFLINE_WINDOW:
            raise SleepError(422, "too_old", "离线打卡最多补发 7 天内的时间，更早的请补录")

    @staticmethod
    def _check_range(start: datetime, end: datetime) -> None:
        if end <= start or end - start > MAX_DURATION:
            raise SleepError(422, "invalid_range", "起床时间必须晚于入睡时间，且不超过 20 小时")

    def _check_overlap(
        self, conn: sqlite3.Connection, start: str, end: str, exclude: str | None = None
    ) -> None:
        """Half-open intervals; an open session extends to infinity, an incomplete one is a point."""
        row = conn.execute(
            "SELECT * FROM sleep_sessions WHERE deleted_at IS NULL AND id != ? "
            "AND sleep_at < ? "
            "AND (CASE WHEN wake_at IS NOT NULL THEN wake_at "
            "          WHEN status = 'sleeping' THEN ? ELSE sleep_at END) > ? "
            "ORDER BY sleep_at LIMIT 1",
            (exclude or "", end, OPEN_END, start),
        ).fetchone()
        if row is None and start == end:
            # A point (incomplete) still collides with a completed interval that contains it.
            row = conn.execute(
                "SELECT * FROM sleep_sessions WHERE deleted_at IS NULL AND id != ? "
                "AND sleep_at <= ? AND wake_at > ? LIMIT 1",
                (exclude or "", start, start),
            ).fetchone()
        if row is not None:
            raise SleepError(422, "overlap", "与已有的睡眠记录时间重叠", session_out(row))

    def _open(self, conn: sqlite3.Connection) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM sleep_sessions WHERE status = 'sleeping' AND deleted_at IS NULL"
        ).fetchone()

    def _snapshot(self, conn: sqlite3.Connection, row: sqlite3.Row, actor: str) -> None:
        snapshot_doc(conn, "sleep", row["id"], row["revision"], session_out(row), actor)

    @staticmethod
    def _idempotent(conn: sqlite3.Connection, request_id: str | None, scope: str) -> dict | None:
        if not request_id:
            return None
        row = conn.execute(
            "SELECT scope, response FROM idempotency WHERE request_id = ?", (request_id,)
        ).fetchone()
        if row is None:
            return None
        if row["scope"] != scope:
            raise SleepError(422, "idempotency_key_reused", "Idempotency-Key 已用于其他操作")
        return load_json(row["response"], {})

    @staticmethod
    def _remember(conn: sqlite3.Connection, request_id: str | None, scope: str, code: int, out: dict) -> None:
        if request_id:
            conn.execute(
                "INSERT OR REPLACE INTO idempotency(request_id, scope, status_code, response, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (request_id, scope, code, dump_json(out), iso(now_utc())),
            )

    def _latest(self, conn: sqlite3.Connection, session_id: str) -> dict[str, Any]:
        row = conn.execute("SELECT * FROM sleep_sessions WHERE id = ?", (session_id,)).fetchone()
        return session_out(row)

    @staticmethod
    def _source(at: datetime, now: datetime, explicit: bool) -> str:
        return "offline" if explicit and now - at > OFFLINE_THRESHOLD else "tap"

    def _close_incomplete(self, conn: sqlite3.Connection, row: sqlite3.Row, actor: str, now: str) -> None:
        self._snapshot(conn, row, actor)
        conn.execute(
            "UPDATE sleep_sessions SET status = 'incomplete', wake_at = NULL, duration_min = NULL, "
            "revision = revision + 1, updated_at = ? WHERE id = ?",
            (now, row["id"]),
        )
        audit(conn, actor, "sleep.incomplete", row["id"])

    # -- check-in ---------------------------------------------------------
    def start(
        self,
        *,
        at: datetime | None,
        close_previous: str | None,
        request_id: str | None,
        actor: str,
    ) -> tuple[dict[str, Any], int]:
        now = now_utc()
        when = _utc(at) or now
        self._check_time(when, now)
        with self.db.write() as conn:
            cached = self._idempotent(conn, request_id, "sleep.start")
            if cached is not None:
                return {**self._latest(conn, cached["id"]), "replayed": True}, 200

            current = self._open(conn)
            if current is not None:
                started = parse_iso(current["sleep_at"])
                assert started is not None
                if abs(when - started) < DEDUPE_WINDOW:
                    out = session_out(current, deduped=True)
                    self._remember(conn, request_id, "sleep.start", 200, out)
                    return out, 200
                if close_previous != "incomplete":
                    raise SleepError(409, "sleep_open", "上一次睡眠还没有起床打卡", session_out(current))
                self._close_incomplete(conn, current, actor, iso(now))

            start = iso(when)
            self._check_overlap(conn, start, OPEN_END)
            session_id = new_id("sleep", when)
            stamp = iso(now)
            conn.execute(
                "INSERT INTO sleep_sessions(id, sleep_at, night_date, status, sleep_source, "
                "sleep_request_id, revision, created_at, updated_at) "
                "VALUES (?, ?, ?, 'sleeping', ?, ?, 1, ?, ?)",
                (session_id, start, self.night_date(when), self._source(when, now, at is not None),
                 request_id, stamp, stamp),
            )
            audit(conn, actor, "sleep.start", session_id)
            out = self._latest(conn, session_id)
            self._remember(conn, request_id, "sleep.start", 201, out)
            return out, 201

    def end(
        self,
        *,
        at: datetime | None,
        session_id: str | None,
        request_id: str | None,
        actor: str,
    ) -> dict[str, Any]:
        now = now_utc()
        when = _utc(at) or now
        self._check_time(when, now)
        with self.db.write() as conn:
            cached = self._idempotent(conn, request_id, "sleep.end")
            if cached is not None:
                return {**self._latest(conn, cached["id"]), "replayed": True}

            current = self._open(conn)
            if current is not None and session_id and current["id"] != session_id:
                current = None
            if current is None:
                recent = conn.execute(
                    "SELECT * FROM sleep_sessions WHERE status = 'completed' AND deleted_at IS NULL "
                    "AND wake_at IS NOT NULL ORDER BY wake_at DESC LIMIT 1"
                ).fetchone()
                if recent is not None and (not session_id or recent["id"] == session_id):
                    woke = parse_iso(recent["wake_at"])
                    if woke is not None and abs(when - woke) < DEDUPE_WINDOW:
                        out = session_out(recent, deduped=True)
                        self._remember(conn, request_id, "sleep.end", 200, out)
                        return out
                raise SleepError(409, "no_open_session", "没有进行中的睡眠")

            started = parse_iso(current["sleep_at"])
            assert started is not None
            self._check_range(started, when)
            self._check_overlap(conn, current["sleep_at"], iso(when), exclude=current["id"])
            self._snapshot(conn, current, actor)
            conn.execute(
                "UPDATE sleep_sessions SET wake_at = ?, duration_min = ?, status = 'completed', "
                "wake_source = ?, wake_request_id = ?, revision = revision + 1, updated_at = ? "
                "WHERE id = ?",
                (iso(when), self._duration(started, when), self._source(when, now, at is not None),
                 request_id, iso(now), current["id"]),
            )
            audit(conn, actor, "sleep.end", current["id"])
            out = self._latest(conn, current["id"])
            self._remember(conn, request_id, "sleep.end", 200, out)
            return out

    def current(self) -> dict[str, Any]:
        row = self.db.query_one(
            "SELECT * FROM sleep_sessions WHERE status = 'sleeping' AND deleted_at IS NULL"
        )
        if row is None:
            return {"session": None, "stale": False}
        started = parse_iso(row["sleep_at"])
        stale = started is not None and now_utc() - started > STALE_AFTER
        return {"session": session_out(row), "stale": stale}

    # -- history ----------------------------------------------------------
    def list(self, *, date_from: str | None, date_to: str | None, limit: int) -> list[dict[str, Any]]:
        clauses = ["deleted_at IS NULL"]
        params: list[Any] = []
        if date_from:
            clauses.append("night_date >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("night_date <= ?")
            params.append(date_to)
        params.append(max(1, min(int(limit), 400)))
        rows = self.db.query(
            f"SELECT * FROM sleep_sessions WHERE {' AND '.join(clauses)} "
            "ORDER BY night_date DESC, sleep_at DESC LIMIT ?",
            params,
        )
        return [session_out(row) for row in rows]

    def get(self, session_id: str) -> dict[str, Any]:
        row = self.db.query_one(
            "SELECT * FROM sleep_sessions WHERE id = ? AND deleted_at IS NULL", (session_id,)
        )
        if row is None:
            raise SleepError(404, "not_found", "睡眠记录不存在")
        return session_out(row)

    def create_manual(
        self, *, sleep_at: datetime, wake_at: datetime, request_id: str | None, actor: str
    ) -> tuple[dict[str, Any], int]:
        now = now_utc()
        sleep_at, wake_at = _utc(sleep_at), _utc(wake_at)
        assert sleep_at is not None and wake_at is not None
        self._check_range(sleep_at, wake_at)
        if wake_at > now + FUTURE_TOLERANCE:
            raise SleepError(422, "future_time", "起床时间晚于服务器时间")
        with self.db.write() as conn:
            cached = self._idempotent(conn, request_id, "sleep.create")
            if cached is not None:
                return {**self._latest(conn, cached["id"]), "replayed": True}, 200
            start, end = iso(sleep_at), iso(wake_at)
            self._check_overlap(conn, start, end)
            session_id = new_id("sleep", sleep_at)
            stamp = iso(now)
            conn.execute(
                "INSERT INTO sleep_sessions(id, sleep_at, wake_at, night_date, duration_min, status, "
                "sleep_source, wake_source, sleep_request_id, revision, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'completed', 'manual', 'manual', ?, 1, ?, ?)",
                (session_id, start, end, self.night_date(sleep_at), self._duration(sleep_at, wake_at),
                 request_id, stamp, stamp),
            )
            audit(conn, actor, "sleep.create", session_id)
            out = self._latest(conn, session_id)
            self._remember(conn, request_id, "sleep.create", 201, out)
            return out, 201

    def update(
        self,
        session_id: str,
        *,
        revision: int,
        sleep_at: datetime | None,
        wake_at: datetime | None,
        status: str | None,
        actor: str,
    ) -> dict[str, Any]:
        now = now_utc()
        sleep_at, wake_at = _utc(sleep_at), _utc(wake_at)
        with self.db.write() as conn:
            row = conn.execute(
                "SELECT * FROM sleep_sessions WHERE id = ? AND deleted_at IS NULL", (session_id,)
            ).fetchone()
            if row is None:
                raise SleepError(404, "not_found", "睡眠记录不存在")
            if int(row["revision"]) != int(revision):
                raise SleepError(409, "revision_conflict", "记录已在其他设备修改", session_out(row))

            start = sleep_at or parse_iso(row["sleep_at"])
            assert start is not None
            end = wake_at or parse_iso(row["wake_at"])
            new_status = status or ("completed" if end is not None else row["status"])
            if new_status == "incomplete":
                end = None
            elif new_status == "completed":
                if end is None:
                    raise SleepError(422, "invalid_range", "完成的记录需要起床时间")
                self._check_range(start, end)
            elif new_status == "sleeping" and end is not None:
                raise SleepError(422, "invalid_range", "睡眠中的记录不能有起床时间")
            for moment in (start, end):
                if moment is not None and moment > now + FUTURE_TOLERANCE:
                    raise SleepError(422, "future_time", "时间晚于服务器时间")

            start_s = iso(start)
            end_s = iso(end) if end is not None else (OPEN_END if new_status == "sleeping" else start_s)
            self._check_overlap(conn, start_s, end_s, exclude=session_id)
            self._snapshot(conn, row, actor)
            manual = "manual"
            conn.execute(
                "UPDATE sleep_sessions SET sleep_at = ?, wake_at = ?, night_date = ?, duration_min = ?, "
                "status = ?, sleep_source = ?, wake_source = ?, revision = revision + 1, updated_at = ? "
                "WHERE id = ?",
                (
                    start_s,
                    iso(end) if end is not None else None,
                    self.night_date(start),
                    self._duration(start, end) if end is not None else None,
                    new_status,
                    manual if sleep_at is not None else row["sleep_source"],
                    (manual if wake_at is not None else row["wake_source"]) if end is not None else None,
                    iso(now),
                    session_id,
                ),
            )
            audit(conn, actor, "sleep.update", session_id, {"status": new_status})
            return self._latest(conn, session_id)

    def delete(self, session_id: str, actor: str) -> None:
        now = iso(now_utc())
        with self.db.write() as conn:
            row = conn.execute(
                "SELECT * FROM sleep_sessions WHERE id = ? AND deleted_at IS NULL", (session_id,)
            ).fetchone()
            if row is None:
                raise SleepError(404, "not_found", "睡眠记录不存在")
            self._snapshot(conn, row, actor)
            conn.execute(
                "UPDATE sleep_sessions SET deleted_at = ?, updated_at = ?, revision = revision + 1 "
                "WHERE id = ?",
                (now, now, session_id),
            )
            audit(conn, actor, "sleep.delete", session_id)
