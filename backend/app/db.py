"""SQLite access layer (stdlib only) with WAL, FTS5 and a tiny migration list."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

SCHEMA_VERSION = 8

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS records (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    occurred_at TEXT,
    source TEXT NOT NULL DEFAULT 'api',
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '[]',
    goal_id TEXT,
    deleted_at TEXT,
    revision INTEGER NOT NULL DEFAULT 1,
    client_request_id TEXT,
    content_hash TEXT NOT NULL DEFAULT '',
    file_hash TEXT NOT NULL DEFAULT '',
    ai_summary TEXT,
    ai_category TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_records_client_req
    ON records(client_request_id) WHERE client_request_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_records_created ON records(created_at DESC);
CREATE INDEX IF NOT EXISTS ix_records_goal ON records(goal_id);
CREATE INDEX IF NOT EXISTS ix_records_source ON records(source);

CREATE TABLE IF NOT EXISTS record_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '[]',
    goal_id TEXT,
    editor TEXT NOT NULL DEFAULT 'user',
    created_at TEXT NOT NULL,
    UNIQUE(record_id, revision)
);

CREATE TABLE IF NOT EXISTS goals (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL CHECK (type IN ('long', 'short', 'project')),
    title TEXT NOT NULL,
    background TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'paused', 'completed', 'abandoned')),
    next_action TEXT NOT NULL DEFAULT '',
    review_cycle_days INTEGER,
    last_reviewed_at TEXT,
    last_progress_at TEXT,
    target_date TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'api',
    revision INTEGER NOT NULL DEFAULT 1,
    file_hash TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_goals_status ON goals(status, type);

CREATE TABLE IF NOT EXISTS goal_links (
    goal_id TEXT NOT NULL,
    record_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (goal_id, record_id)
);

CREATE TABLE IF NOT EXISTS goal_updates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    goal_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'progress',
    note TEXT NOT NULL DEFAULT '',
    record_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_goal_updates_goal ON goal_updates(goal_id, created_at DESC);

CREATE TABLE IF NOT EXISTS reminders (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'manual',
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    source_ids TEXT NOT NULL DEFAULT '[]',
    priority TEXT NOT NULL DEFAULT 'medium',
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'done', 'snoozed', 'ignored', 'dismissed')),
    due_at TEXT,
    recurrence TEXT,
    snooze_until TEXT,
    goal_id TEXT,
    dedupe_key TEXT,
    requires_confirmation INTEGER NOT NULL DEFAULT 0,
    feedback TEXT,
    push_state TEXT NOT NULL DEFAULT 'none',
    notified_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    resolved_at TEXT,
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_reminders_dedupe
    ON reminders(dedupe_key) WHERE dedupe_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_reminders_status_due ON reminders(status, due_at);
CREATE INDEX IF NOT EXISTS ix_reminders_kind ON reminders(kind);

CREATE TABLE IF NOT EXISTS reminder_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reminder_id TEXT NOT NULL,
    occurrence TEXT NOT NULL,
    event TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(reminder_id, occurrence, event)
);

CREATE TABLE IF NOT EXISTS push_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reminder_id TEXT,
    occurrence TEXT,
    device_id TEXT,
    ok INTEGER NOT NULL DEFAULT 0,
    status_code INTEGER,
    error TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,
    token TEXT NOT NULL UNIQUE,
    platform TEXT NOT NULL DEFAULT 'ios',
    environment TEXT NOT NULL DEFAULT 'production',
    created_at TEXT NOT NULL,
    last_seen_at TEXT,
    revoked_at TEXT
);

CREATE TABLE IF NOT EXISTS ai_runs (
    id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    trigger TEXT NOT NULL DEFAULT 'scheduled',
    model TEXT,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    context_hash TEXT,
    suggestion_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_ai_runs_started ON ai_runs(started_at DESC);

CREATE TABLE IF NOT EXISTS ai_suggestions (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    reason TEXT NOT NULL,
    source_ids TEXT NOT NULL DEFAULT '[]',
    priority TEXT NOT NULL DEFAULT 'medium',
    suggested_action TEXT NOT NULL DEFAULT '',
    suggested_delivery TEXT NOT NULL DEFAULT 'reminder_center',
    requires_confirmation INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'proposed'
        CHECK (status IN ('proposed', 'accepted', 'rejected', 'expired', 'muted')),
    dedupe_key TEXT,
    created_at TEXT NOT NULL,
    reminder_id TEXT,
    feedback TEXT
);
CREATE INDEX IF NOT EXISTS ix_ai_suggestions_created ON ai_suggestions(created_at DESC);

CREATE TABLE IF NOT EXISTS ai_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    suggestion_id TEXT,
    record_id TEXT,
    reminder_id TEXT,
    signal TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reviews (
    id TEXT PRIMARY KEY,
    period_type TEXT NOT NULL CHECK (period_type IN ('weekly', 'monthly')),
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'confirmed', 'skipped')),
    content_md TEXT NOT NULL DEFAULT '',
    ai_draft_md TEXT,
    stats TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    confirmed_at TEXT,
    revision INTEGER NOT NULL DEFAULT 1,
    file_hash TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_reviews_period ON reviews(period_type, period_start);

CREATE TABLE IF NOT EXISTS jobs (
    key TEXT PRIMARY KEY,
    last_run_at TEXT,
    last_status TEXT,
    detail TEXT
);

CREATE TABLE IF NOT EXISTS idempotency (
    request_id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS record_classifications (
    record_id TEXT NOT NULL,
    local_date TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    labels TEXT NOT NULL DEFAULT '[]',
    confidence REAL NOT NULL DEFAULT 0,
    evidence TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    goals TEXT NOT NULL DEFAULT '[]',
    matched_tasks TEXT NOT NULL DEFAULT '[]',
    candidate_hash TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ok',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (record_id, local_date)
);
CREATE INDEX IF NOT EXISTS ix_classifications_date ON record_classifications(local_date, status);

CREATE TABLE IF NOT EXISTS plan_extractions (
    record_id TEXT NOT NULL,
    local_date TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    tasks TEXT NOT NULL DEFAULT '[]',
    model TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ok',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (record_id, local_date)
);

CREATE TABLE IF NOT EXISTS evidence_consumptions (
    record_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    reminder_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (record_id, content_hash)
);

CREATE TABLE IF NOT EXISTS task_completions (
    reminder_id TEXT PRIMARY KEY,
    record_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    evidence TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS doc_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_type TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    payload TEXT NOT NULL,
    editor TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(doc_type, doc_id, revision)
);
CREATE INDEX IF NOT EXISTS ix_doc_revisions_doc ON doc_revisions(doc_type, doc_id, revision DESC);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    meta TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- v8: sleep check-ins (docs/SLEEP.md).  SQLite is authoritative; no Markdown, no AI.
CREATE TABLE IF NOT EXISTS sleep_sessions (
    id               TEXT PRIMARY KEY,
    sleep_at         TEXT NOT NULL,
    wake_at          TEXT,
    night_date       TEXT NOT NULL,
    duration_min     INTEGER,
    status           TEXT NOT NULL DEFAULT 'sleeping'
                     CHECK (status IN ('sleeping', 'completed', 'incomplete')),
    sleep_source     TEXT NOT NULL DEFAULT 'tap',
    wake_source      TEXT,
    sleep_request_id TEXT,
    wake_request_id  TEXT,
    revision         INTEGER NOT NULL DEFAULT 1,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    deleted_at       TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_sleep_open
    ON sleep_sessions(status) WHERE status = 'sleeping' AND deleted_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_sleep_req
    ON sleep_sessions(sleep_request_id) WHERE sleep_request_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_wake_req
    ON sleep_sessions(wake_request_id) WHERE wake_request_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_sleep_night ON sleep_sessions(night_date DESC);
"""


class Database:
    """Small wrapper.  One connection per operation keeps thread-safety simple."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    # -- connections -------------------------------------------------------
    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 15000")
        return conn

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self.connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    # -- helpers -----------------------------------------------------------
    def query(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        with self.read() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        with self.read() as conn:
            row = conn.execute(sql, params).fetchone()
        return dict(row) if row is not None else None

    def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        with self.read() as conn:
            row = conn.execute(sql, params).fetchone()
        return row[0] if row is not None else None

    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        with self.write() as conn:
            cur = conn.execute(sql, params)
            return cur.rowcount

    def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> None:
        with self.write() as conn:
            conn.executemany(sql, rows)

    # -- schema ------------------------------------------------------------
    def init_schema(self) -> None:
        with self.write() as conn:
            conn.executescript(SCHEMA)
            self._migrate(conn)
        self._init_fts()

    def _migrate(self, conn: sqlite3.Connection) -> None:
        """Additive migrations for databases created before Markdown authority."""

        def columns(table: str) -> set[str]:
            return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}

        classification_cols = columns("record_classifications")
        if "goals" not in classification_cols:
            conn.execute(
                "ALTER TABLE record_classifications ADD COLUMN goals TEXT NOT NULL DEFAULT '[]'"
            )
        if "matched_tasks" not in classification_cols:
            conn.execute(
                "ALTER TABLE record_classifications "
                "ADD COLUMN matched_tasks TEXT NOT NULL DEFAULT '[]'"
            )
        if "candidate_hash" not in classification_cols:
            conn.execute(
                "ALTER TABLE record_classifications "
                "ADD COLUMN candidate_hash TEXT NOT NULL DEFAULT ''"
            )
        if "file_hash" not in columns("records"):
            conn.execute("ALTER TABLE records ADD COLUMN file_hash TEXT NOT NULL DEFAULT ''")
        goal_cols = columns("goals")
        if "revision" not in goal_cols:
            conn.execute("ALTER TABLE goals ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
        if "file_hash" not in goal_cols:
            conn.execute("ALTER TABLE goals ADD COLUMN file_hash TEXT NOT NULL DEFAULT ''")
        review_cols = columns("reviews")
        if "revision" not in review_cols:
            conn.execute("ALTER TABLE reviews ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
        if "file_hash" not in review_cols:
            conn.execute("ALTER TABLE reviews ADD COLUMN file_hash TEXT NOT NULL DEFAULT ''")
        conn.execute(
            "INSERT INTO schema_meta(key, value) VALUES('version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(SCHEMA_VERSION),),
        )

    def _init_fts(self) -> None:
        with self.write() as conn:
            try:
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS records_fts USING fts5("
                    "record_id UNINDEXED, title, content, tags, tokenize='trigram')"
                )
            except sqlite3.OperationalError:
                # Older SQLite without trigram support: fall back to unicode61.
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS records_fts USING fts5("
                    "record_id UNINDEXED, title, content, tags)"
                )

    def fts_available(self) -> bool:
        try:
            with self.read() as conn:
                conn.execute("SELECT count(*) FROM records_fts").fetchone()
            return True
        except sqlite3.Error:
            return False

    def backup_to(self, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            src = self.connect()
            dst = sqlite3.connect(target)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
