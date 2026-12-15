"""Review service — the Markdown file is authoritative for review content.

SQLite keeps the period index, status, stats and AI draft.  Confirming or
skipping writes the Markdown file first; external edits are imported on read.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from ..ids import new_id
from ..markdown_store import MarkdownParseError, normalize_content, sha256_text
from ..proactive.context import AnalysisContext, _record_view
from ..timeutil import iso, local_zone, now_utc
from .base import NotFound, audit, dump_json, snapshot_doc
from .markdown_sync import import_review_file

if TYPE_CHECKING:  # pragma: no cover
    from ..context import AppContext


def _week_bounds(anchor: date) -> tuple[date, date]:
    monday = anchor - timedelta(days=anchor.isoweekday() - 1)
    return monday, monday + timedelta(days=7)


def _month_bounds(anchor: date) -> tuple[date, date]:
    first = anchor.replace(day=1)
    if first.month == 12:
        nxt = date(first.year + 1, 1, 1)
    else:
        nxt = date(first.year, first.month + 1, 1)
    return first, nxt


class ReviewService:
    def __init__(self, ctx: "AppContext"):
        self.ctx = ctx
        self.db = ctx.db
        self.settings = ctx.settings
        self.store = ctx.store

    # -- periods -----------------------------------------------------------
    def bounds(self, period_type: str, anchor: datetime | None = None) -> tuple[datetime, datetime, str]:
        tz = local_zone(self.settings.timezone)
        local_day = (anchor.astimezone(tz) if anchor else now_utc().astimezone(tz)).date()
        if period_type == "weekly":
            start_day, end_day = _week_bounds(local_day)
            iso_cal = start_day.isocalendar()
            label = f"{iso_cal.year}-W{iso_cal.week:02d}"
        else:
            start_day, end_day = _month_bounds(local_day)
            label = start_day.strftime("%Y-%m")
        start = datetime(start_day.year, start_day.month, start_day.day, tzinfo=tz)
        end = datetime(end_day.year, end_day.month, end_day.day, tzinfo=tz)
        return start.astimezone(now_utc().tzinfo), end.astimezone(now_utc().tzinfo), label

    # -- data gathering ----------------------------------------------------
    def gather(self, period_type: str, anchor: datetime | None = None) -> dict[str, Any]:
        start, end, label = self.bounds(period_type, anchor)
        records = self.db.query(
            "SELECT * FROM records WHERE deleted_at IS NULL AND created_at >= ? AND created_at < ? "
            "ORDER BY created_at ASC",
            (iso(start), iso(end)),
        )
        goals = self.db.query(
            "SELECT * FROM goals WHERE status IN ('active','paused','completed') ORDER BY updated_at DESC"
        )
        updates = self.db.query(
            "SELECT * FROM goal_updates WHERE created_at >= ? AND created_at < ? "
            "ORDER BY created_at ASC",
            (iso(start), iso(end)),
        )
        pending = self.db.query(
            "SELECT id, title, due_at, kind FROM reminders WHERE status IN ('pending','snoozed') "
            "ORDER BY due_at ASC LIMIT 20"
        )
        suggestions = self.db.query(
            "SELECT id, type, title, reason, source_ids, priority, status FROM ai_suggestions "
            "WHERE created_at >= ? AND created_at < ? ORDER BY created_at ASC",
            (iso(start), iso(end)),
        )
        tag_counts: dict[str, int] = {}
        for row in records:
            try:
                tags = json.loads(row.get("tags") or "[]")
            except ValueError:
                tags = []
            for tag in tags:
                tag_counts[tag] = tag_counts.get(tag, 0) + 1
        return {
            "period_type": period_type,
            "label": label,
            "start": iso(start),
            "end": iso(end),
            "records": [_record_view(row) for row in records],
            "goals": [
                {
                    "id": row["id"],
                    "type": row["type"],
                    "title": row["title"],
                    "status": row["status"],
                    "next_action": row.get("next_action") or "",
                }
                for row in goals
            ],
            "goal_updates": [dict(row) for row in updates],
            "pending_reminders": [dict(row) for row in pending],
            "ai_suggestions": [
                {**dict(row), "source_ids": json.loads(row.get("source_ids") or "[]")}
                for row in suggestions
            ],
            "tags": sorted(tag_counts.items(), key=lambda item: -item[1])[:8],
        }

    # -- create / confirm --------------------------------------------------
    def create(
        self,
        period_type: str = "weekly",
        anchor: datetime | None = None,
        actor: str = "system",
        generate_ai: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        start, end, label = self.bounds(period_type, anchor)
        existing = self.db.query_one(
            "SELECT * FROM reviews WHERE period_type = ? AND period_start = ?",
            (period_type, iso(start)),
        )
        if existing is not None:
            return self.get(existing["id"]), False

        data = self.gather(period_type, anchor)
        content = self._render_draft(data)
        stats_obj = {
            "records": len(data["records"]),
            "goal_updates": len(data["goal_updates"]),
            "pending_reminders": len(data["pending_reminders"]),
            "ai_suggestions": len(data["ai_suggestions"]),
        }
        review = {
            "id": new_id("review"),
            "period_type": period_type,
            "period_start": iso(start),
            "period_end": iso(end),
            "status": "draft",
            "content_md": content,
            "ai_draft_md": None,
            "stats": dump_json(stats_obj),
            "created_at": iso(now_utc()),
            "updated_at": iso(now_utc()),
            "confirmed_at": None,
            "revision": 1,
            "file_hash": "",
        }

        _path, text = self.store.write_review(review, content)
        file_hash = sha256_text(text)

        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO reviews(id, period_type, period_start, period_end, status, content_md, "
                "ai_draft_md, stats, created_at, updated_at, confirmed_at, revision, file_hash) "
                "VALUES (:id, :period_type, :period_start, :period_end, :status, :content_md, "
                ":ai_draft_md, :stats, :created_at, :updated_at, :confirmed_at, :revision, :file_hash)",
                {**review, "file_hash": file_hash},
            )
            audit(conn, actor, "review.create", review["id"], {"period": label})

        out = dict(review)
        out["file_hash"] = file_hash
        out["stats"] = stats_obj
        return out, True

    async def generate_ai_draft(self, review_id: str) -> dict[str, Any]:
        review = self.get(review_id)
        data = self.gather(
            review["period_type"], anchor=self._parse(review["period_start"])
        )
        analysis = AnalysisContext(
            recent_records=data["records"],
            goals=data["goals"],
            pending_reminders=data["pending_reminders"],
            goal_linked_records=[],
            recent_reviews=[],
            feedback={},
            focus=f"{data['label']} 复盘",
            generated_at=iso(now_utc()),
        )
        text, usage = await self.ctx.engine.review_draft(analysis, data["label"])
        self.db.execute(
            "UPDATE reviews SET ai_draft_md = ?, updated_at = ? WHERE id = ?",
            (text, iso(now_utc()), review_id),
        )
        return {**self.get(review_id), "usage": usage}

    def confirm(self, review_id: str, content_md: str, actor: str) -> dict[str, Any]:
        review = self.get(review_id)
        now = now_utc()
        content = normalize_content(content_md)
        merged = {
            **review,
            "content_md": content,
            "status": "confirmed",
            "confirmed_at": iso(now),
            "updated_at": iso(now),
            "revision": int(review.get("revision", 1)) + 1,
        }
        _path, text = self.store.write_review(merged, content)
        file_hash = sha256_text(text)
        with self.db.write() as conn:
            snapshot_doc(
                conn,
                "review",
                review_id,
                int(review.get("revision", 1)),
                {
                    "content_md": review.get("content_md", ""),
                    "status": review.get("status", "draft"),
                    "confirmed_at": review.get("confirmed_at"),
                },
                actor,
            )
            conn.execute(
                "UPDATE reviews SET content_md = ?, status = 'confirmed', confirmed_at = ?, "
                "updated_at = ?, revision = ?, file_hash = ? WHERE id = ?",
                (content, iso(now), iso(now), merged["revision"], file_hash, review_id),
            )
            audit(conn, actor, "review.confirm", review_id, {})
        return self.get(review_id)

    def skip(self, review_id: str, actor: str) -> dict[str, Any]:
        review = self.get(review_id)
        now = now_utc()
        merged = {
            **review,
            "status": "skipped",
            "updated_at": iso(now),
            "revision": int(review.get("revision", 1)) + 1,
        }
        _path, text = self.store.write_review(merged, merged["content_md"])
        file_hash = sha256_text(text)
        with self.db.write() as conn:
            snapshot_doc(
                conn,
                "review",
                review_id,
                int(review.get("revision", 1)),
                {
                    "content_md": review.get("content_md", ""),
                    "status": review.get("status", "draft"),
                    "confirmed_at": review.get("confirmed_at"),
                },
                actor,
            )
            conn.execute(
                "UPDATE reviews SET status = 'skipped', updated_at = ?, revision = ?, file_hash = ? "
                "WHERE id = ?",
                (iso(now), merged["revision"], file_hash, review_id),
            )
            audit(conn, actor, "review.skip", review_id, {})
        return self.get(review_id)

    # -- queries -----------------------------------------------------------
    def sync(self, review_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM reviews WHERE id = ?", (review_id,))
        if row is None:
            raise NotFound("review not found")
        path = self.store.review_path(row)
        if path.exists():
            try:
                file_hash = sha256_text(path.read_text(encoding="utf-8"))
                if file_hash != row.get("file_hash"):
                    import_review_file(self.ctx, path)
                    row = self.db.query_one("SELECT * FROM reviews WHERE id = ?", (review_id,))
            except MarkdownParseError:
                pass
        out = dict(row)
        out["stats"] = json.loads(out.get("stats") or "{}")
        return out

    def get(self, review_id: str) -> dict[str, Any]:
        return self.sync(review_id)

    def find_period(self, period_type: str, anchor: datetime | None = None) -> dict[str, Any] | None:
        start, _end, _label = self.bounds(period_type, anchor)
        row = self.db.query_one(
            "SELECT id FROM reviews WHERE period_type = ? AND period_start = ?",
            (period_type, iso(start)),
        )
        if row is None:
            return None
        return self.get(row["id"])

    def list(self, *, limit: int = 20, status: str | None = None) -> list[dict[str, Any]]:
        params: list[Any] = []
        where = ""
        if status:
            where = "WHERE status = ?"
            params.append(status)
        rows = self.db.query(
            f"SELECT * FROM reviews {where} ORDER BY period_start DESC LIMIT ?",
            [*params, max(1, min(limit, 100))],
        )
        out = []
        for row in rows:
            item = dict(row)
            item["stats"] = json.loads(item.get("stats") or "{}")
            out.append(item)
        return out

    def context(self, period_type: str = "weekly", anchor: datetime | None = None) -> dict[str, Any]:
        return self.gather(period_type, anchor)

    # -- helpers -----------------------------------------------------------
    def _audit(self, actor: str, action: str, target: str) -> None:
        with self.db.write() as conn:
            audit(conn, actor, action, target, {})

    @staticmethod
    def _parse(value: str) -> datetime | None:
        from ..timeutil import parse_iso

        return parse_iso(value)

    def _render_draft(self, data: dict[str, Any]) -> str:
        records = data["records"]
        lines = [f"# {data['label']} {'周' if data['period_type'] == 'weekly' else '月'}复盘（草稿）", ""]
        lines.append(f"周期：{data['start'][:10]} → {data['end'][:10]}")
        lines.append("")
        lines.append(f"## 本期记录（{len(records)} 条）")
        lines.append("")
        if records:
            for record in records[:20]:
                stamp = (record.get("created_at") or "")[:10]
                lines.append(f"- {stamp} {record.get('title') or record['content'][:40]}")
            lines.append("")
            if data["tags"]:
                lines.append("主要主题：" + "、".join(f"{tag}({count})" for tag, count in data["tags"]))
        else:
            lines.append("本期记录较少。")
        lines.append("")
        lines.append("## 目标进展")
        lines.append("")
        updates_by_goal: dict[str, list[dict[str, Any]]] = {}
        for update in data["goal_updates"]:
            updates_by_goal.setdefault(update["goal_id"], []).append(update)
        if data["goals"]:
            for goal in data["goals"][:10]:
                notes = updates_by_goal.get(goal["id"], [])
                if notes:
                    lines.append(f"- **{goal['title']}**（{goal['status']}）：{notes[-1]['note'][:120]}")
                elif goal["status"] == "active":
                    lines.append(f"- **{goal['title']}**（进行中）：本期无进展记录")
        else:
            lines.append("暂无目标。")
        lines.append("")
        lines.append("## 尚未处理的事项")
        lines.append("")
        if data["pending_reminders"]:
            for reminder in data["pending_reminders"][:10]:
                lines.append(f"- {reminder['title']}")
        else:
            lines.append("无待处理提醒。")
        lines.append("")
        lines.append("## 值得重新关注")
        lines.append("")
        if data["ai_suggestions"]:
            for suggestion in data["ai_suggestions"][:10]:
                lines.append(f"- [{suggestion['priority']}] {suggestion['title']}：{suggestion['reason'][:100]}")
        else:
            lines.append("本期无 AI 建议。")
        lines.append("")
        lines.append("## 下周建议关注")
        lines.append("")
        lines.append("- （待用户确认：这里需要你自己填写真正重要的一件事）")
        lines.append("")
        lines.append("> 这是系统根据真实数据生成的复盘草稿，确认后才会成为正式复盘。")
        return "\n".join(lines)
