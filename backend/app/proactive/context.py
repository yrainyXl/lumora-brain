"""Builds the bounded analysis context for the AI engine.

Only the data needed for one analysis is included: recent records, active goals,
pending reminders, recent reviews, feedback signals and a small retrieval set of
older records.  Every record id in the rendered context becomes an allowed
source; the model can never cite anything else.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from ..ids import content_hash
from ..timeutil import iso, now_utc

if TYPE_CHECKING:  # pragma: no cover
    from ..context import AppContext

MAX_CONTENT_CHARS = 500
MAX_RENDER_CHARS = 16000


def _record_view(row: dict[str, Any]) -> dict[str, Any]:
    content = (row.get("content") or "").strip().replace("\r", "")
    if len(content) > MAX_CONTENT_CHARS:
        content = content[:MAX_CONTENT_CHARS] + "…"
    tags = row.get("tags") or []
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except ValueError:
            tags = []
    return {
        "id": row["id"],
        "created_at": row.get("created_at"),
        "title": row.get("title") or "",
        "content": content,
        "tags": tags,
        "goal_id": row.get("goal_id"),
        "source": row.get("source"),
    }


@dataclass
class AnalysisContext:
    recent_records: list[dict[str, Any]] = field(default_factory=list)
    historical_records: list[dict[str, Any]] = field(default_factory=list)
    goal_linked_records: list[dict[str, Any]] = field(default_factory=list)
    goals: list[dict[str, Any]] = field(default_factory=list)
    pending_reminders: list[dict[str, Any]] = field(default_factory=list)
    recent_reviews: list[dict[str, Any]] = field(default_factory=list)
    feedback: dict[str, Any] = field(default_factory=dict)
    focus: str | None = None
    generated_at: str = ""

    def _all_records(self) -> list[dict[str, Any]]:
        seen: dict[str, dict[str, Any]] = {}
        for group in (self.recent_records, self.goal_linked_records, self.historical_records):
            for record in group:
                seen.setdefault(record["id"], record)
        return list(seen.values())

    def allowed_ids(self) -> set[str]:
        return {record["id"] for record in self._all_records()}

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "focus": self.focus,
            "allowed_source_ids": sorted(self.allowed_ids()),
            "recent_records": self.recent_records,
            "historical_records": self.historical_records,
            "goal_linked_records": self.goal_linked_records,
            "goals": self.goals,
            "pending_reminders": self.pending_reminders,
            "recent_reviews": self.recent_reviews,
            "feedback": self.feedback,
        }

    def render(self) -> str:
        data = self.to_dict()
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        if len(text) <= MAX_RENDER_CHARS:
            return text
        # Trim the least important lists first, then recompute.
        for key in ("recent_reviews", "historical_records", "goal_linked_records"):
            while data[key] and len(text) > MAX_RENDER_CHARS:
                data[key].pop()
                text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        while data["recent_records"] and len(text) > MAX_RENDER_CHARS:
            data["recent_records"].pop(0)
            text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        return text

    def hash(self) -> str:
        return content_hash(self.render())


class ContextBuilder:
    def __init__(self, ctx: "AppContext"):
        self.ctx = ctx
        self.db = ctx.db
        self.settings = ctx.settings

    def build(self, focus: str | None = None) -> AnalysisContext:
        now = now_utc()
        recent_since = iso(now - timedelta(days=7))
        old_start = iso(now - timedelta(days=540))
        old_end = iso(now - timedelta(days=180))

        recent_rows = self.db.query(
            "SELECT * FROM records WHERE deleted_at IS NULL AND created_at >= ? "
            "ORDER BY created_at DESC LIMIT 30",
            (recent_since,),
        )
        recent = [_record_view(row) for row in recent_rows]

        goals_rows = self.db.query(
            "SELECT * FROM goals WHERE status IN ('active','paused') "
            "ORDER BY updated_at DESC LIMIT 20"
        )
        goals = []
        for row in goals_rows:
            from ..timeutil import days_between

            goals.append(
                {
                    "id": row["id"],
                    "type": row["type"],
                    "title": row["title"],
                    "status": row["status"],
                    "next_action": (row.get("next_action") or "")[:200],
                    "background": (row.get("background") or "")[:300],
                    "days_since_progress": days_between(
                        row.get("last_progress_at") or row.get("created_at")
                    ),
                    "last_reviewed_at": row.get("last_reviewed_at"),
                }
            )

        pending_rows = self.db.query(
            "SELECT id, kind, title, due_at, priority, goal_id FROM reminders "
            "WHERE status IN ('pending','snoozed') ORDER BY due_at ASC LIMIT 15"
        )

        review_rows = self.db.query(
            "SELECT id, period_type, period_start, period_end, content_md, confirmed_at "
            "FROM reviews WHERE status = 'confirmed' ORDER BY period_start DESC LIMIT 2"
        )
        reviews = [
            {
                "id": row["id"],
                "period_type": row["period_type"],
                "period_start": row["period_start"],
                "period_end": row["period_end"],
                "content": (row.get("content_md") or "")[:900],
            }
            for row in review_rows
        ]

        feedback = self._feedback_summary()
        historical = self._historical_records(recent, old_start, old_end)
        linked = self._goal_linked_records()
        return AnalysisContext(
            recent_records=recent,
            historical_records=historical,
            goal_linked_records=linked,
            goals=goals,
            pending_reminders=[dict(row) for row in pending_rows],
            recent_reviews=reviews,
            feedback=feedback,
            focus=focus,
            generated_at=iso(now),
        )

    # -- retrieval ---------------------------------------------------------
    def _historical_records(
        self, recent: list[dict[str, Any]], start: str, end: str
    ) -> list[dict[str, Any]]:
        tags: list[str] = []
        for record in recent:
            for tag in record.get("tags") or []:
                if tag not in tags:
                    tags.append(tag)
        tags = tags[:4]

        chosen: dict[str, dict[str, Any]] = {}
        for tag in tags:
            rows = self.db.query(
                "SELECT * FROM records WHERE deleted_at IS NULL AND created_at BETWEEN ? AND ? "
                "AND tags LIKE ? ORDER BY created_at DESC LIMIT 3",
                (start, end, f'%"{tag}"%'),
            )
            for row in rows:
                chosen.setdefault(row["id"], _record_view(row))

        # Goal-linked history older than the recent window.
        rows = self.db.query(
            "SELECT * FROM records WHERE deleted_at IS NULL AND created_at BETWEEN ? AND ? "
            "AND goal_id IS NOT NULL ORDER BY created_at DESC LIMIT 5",
            (start, end),
        )
        for row in rows:
            chosen.setdefault(row["id"], _record_view(row))
        return list(chosen.values())[:10]

    def _goal_linked_records(self) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT r.* FROM records r JOIN goals g ON g.id = r.goal_id "
            "WHERE g.status = 'active' AND r.deleted_at IS NULL AND r.created_at < ? "
            "ORDER BY r.created_at DESC LIMIT 10",
            (iso(now_utc() - timedelta(days=7)),),
        )
        return [_record_view(row) for row in rows]

    def _feedback_summary(self) -> dict[str, Any]:
        since = iso(now_utc() - timedelta(days=60))
        rows = self.db.query(
            "SELECT signal, count(*) AS n FROM ai_feedback WHERE created_at >= ? GROUP BY signal",
            (since,),
        )
        counts = {row["signal"]: row["n"] for row in rows}
        notes = self.db.query(
            "SELECT signal, note FROM ai_feedback WHERE created_at >= ? AND note != '' "
            "ORDER BY created_at DESC LIMIT 5",
            (since,),
        )
        muted = self.db.query(
            "SELECT count(*) AS n FROM settings WHERE key LIKE 'muted:%'"
        )
        return {
            "signals_60d": counts,
            "recent_notes": [dict(row) for row in notes],
            "muted_suggestions": int((muted[0]["n"] if muted else 0) or 0),
        }
