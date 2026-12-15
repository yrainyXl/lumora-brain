"""Markdown knowledge store — **authoritative for document content**.

Design (plan §6.3):
* Markdown files are the source of truth for record bodies, goal documents and
  review documents.
* SQLite is an index + runtime state (ids, revisions, links, reminders, FTS).
* `markdown_sync` imports Markdown into SQLite/FTS; the database never rewrites
  a file that changed outside the service.

Parsing is deliberately strict: malformed front matter raises
``MarkdownParseError`` and the caller must keep the file untouched.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from .timeutil import parse_iso

AGENTS_MD = """# Lumora Brain – 数据目录约定

本目录是个人第二大脑的权威知识副本。**Markdown 是记录正文、目标与复盘的权威来源**；
SQLite 只保存索引、修订历史、关联关系、提醒与运行状态。

## 信息边界（必须遵守）

- `records/` 与 `journals/` 中的内容属于**原始记忆**：用户真实记录的想法与经历，任何 AI 不得改写。
- `knowledge/`、`profile/` 属于**个人认知**：只有用户确认过的观点与原则才应写入。
- `insights/` 属于**AI 洞察**：AI 生成的分析与建议，未经用户确认前不得视为个人认知。

## 文件格式

所有文档使用 YAML Front Matter + Markdown 正文。不要手工修改 `id`；
其他字段（标题、正文、标签、目标、状态、背景、下一步）都可以直接编辑，
系统会在同步时以文件为准更新索引。若文件与索引冲突，系统不会用索引覆盖文件。

## 目录

| 目录 | 用途 |
|---|---|
| `records/` | 按年月归档的原始记录（权威正文） |
| `goals/` | 目标与阶段项目（权威文档） |
| `reviews/` | 周/月复盘（权威正文） |
| `inbox/` | 待整理的外部导入 |
| `areas/` | 长期责任领域 |
| `projects/` | 具体实践项目 |
| `knowledge/` | 书籍 / 文章 / 概念笔记 |
| `journals/` | 日记 |
| `insights/` | AI 洞察草稿 |
| `archive/` | 归档 |
| `attachments/` | 附件 |
"""


class MarkdownParseError(Exception):
    pass


_FRONT_RE = re.compile(r"^---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n){0,2}", re.DOTALL)
_H1_RE = re.compile(r"^#[ \t]+(.+?)[ \t]*$", re.MULTILINE)
_H2_RE = re.compile(r"^##[ \t]+(.+?)[ \t]*$", re.MULTILINE)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_content(text: str | None) -> str:
    if not text:
        return ""
    return str(text).replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")


def parse_document(text: str) -> tuple[dict[str, Any], str]:
    match = _FRONT_RE.match(text)
    if match is None:
        return {}, text
    try:
        front = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        raise MarkdownParseError(f"invalid YAML front matter: {exc.__class__.__name__}") from exc
    if not isinstance(front, dict):
        raise MarkdownParseError("front matter must be a mapping")
    return front, text[match.end():]


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return []


def _h1(body: str) -> str:
    match = _H1_RE.search(body)
    return match.group(1).strip() if match else ""


def _sections(body: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    for line in body.splitlines():
        match = _H2_RE.match(line)
        if match:
            if current is not None:
                sections[current] = "\n".join(buffer).strip()
            current = match.group(1).strip()
            buffer = []
        elif current is not None:
            buffer.append(line)
    if current is not None:
        sections[current] = "\n".join(buffer).strip()
    return sections


def parse_record(text: str) -> dict[str, Any]:
    front, body = parse_document(text)
    record_id = str(front.get("id") or "").strip()
    if not record_id:
        raise MarkdownParseError("missing id")
    return {
        "id": record_id,
        "created_at": str(front.get("created_at") or "").strip(),
        "updated_at": str(front.get("updated_at") or "").strip(),
        "occurred_at": (str(front.get("occurred_at")).strip() if front.get("occurred_at") else None),
        "source": str(front.get("source") or "markdown").strip(),
        "title": str(front.get("title") or "").strip(),
        "content": normalize_content(body),
        "tags": _as_list(front.get("tags")),
        "goal_id": (str(front.get("goal_id")).strip() if front.get("goal_id") else None),
        "revision": int(front.get("revision") or 1),
        "deleted": bool(front.get("deleted") or False),
    }


def parse_goal(text: str) -> dict[str, Any]:
    front, body = parse_document(text)
    goal_id = str(front.get("id") or "").strip()
    if not goal_id:
        raise MarkdownParseError("missing id")
    sections = _sections(body)
    title = _h1(body) or str(front.get("title") or "").strip()
    return {
        "id": goal_id,
        "type": str(front.get("goal_type") or front.get("type") or "short").strip(),
        "title": title,
        "background": sections.get("背景与目的", "").strip()
        or str(front.get("background") or "").strip(),
        "next_action": sections.get("下一步行动", "").strip()
        or str(front.get("next_action") or "").strip(),
        "status": str(front.get("status") or "active").strip(),
        "review_cycle_days": (
            int(front["review_cycle_days"]) if front.get("review_cycle_days") is not None else None
        ),
        "last_reviewed_at": (
            str(front.get("last_reviewed_at")) if front.get("last_reviewed_at") else None
        ),
        "last_progress_at": (
            str(front.get("last_progress_at")) if front.get("last_progress_at") else None
        ),
        "target_date": str(front.get("target_date")) if front.get("target_date") else None,
        "created_at": str(front.get("created_at") or "").strip(),
        "updated_at": str(front.get("updated_at") or "").strip(),
        "revision": int(front.get("revision") or 1),
    }


def parse_review(text: str) -> dict[str, Any]:
    front, body = parse_document(text)
    review_id = str(front.get("id") or "").strip()
    if not review_id:
        raise MarkdownParseError("missing id")
    return {
        "id": review_id,
        "period_type": str(front.get("period_type") or "weekly").strip(),
        "period_start": str(front.get("period_start") or "").strip(),
        "period_end": str(front.get("period_end") or "").strip(),
        "status": str(front.get("status") or "draft").strip(),
        "created_at": str(front.get("created_at") or "").strip(),
        "updated_at": str(front.get("updated_at") or "").strip(),
        "confirmed_at": str(front.get("confirmed_at")) if front.get("confirmed_at") else None,
        "revision": int(front.get("revision") or 1),
        "content_md": normalize_content(body),
    }


def _yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, dict)):
        import json

        return json.dumps(value, ensure_ascii=False)
    return yaml.safe_dump(str(value), allow_unicode=True, default_style='"').strip()


class MarkdownStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    # -- layout ------------------------------------------------------------
    def ensure_layout(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        for sub in (
            "profile",
            "inbox",
            "areas",
            "goals",
            "projects",
            "knowledge/books",
            "knowledge/articles",
            "knowledge/concepts",
            "journals",
            "reviews/weekly",
            "reviews/monthly",
            "insights",
            "archive",
            "attachments",
            "records",
        ):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        agents = self.root / "AGENTS.md"
        if not agents.exists():
            self.write_text(agents, AGENTS_MD)
        marker = self.root / ".gitignore"
        if not marker.exists():
            self.write_text(marker, "*.sqlite3*\n*.tmp\n.DS_Store\n")

    # -- paths -------------------------------------------------------------
    def record_path(self, record: dict[str, Any]) -> Path:
        dt = parse_iso(record.get("created_at")) or datetime.utcnow()
        return self.root / "records" / dt.strftime("%Y") / dt.strftime("%m") / f"{record['id']}.md"

    def goal_path(self, goal: dict[str, Any]) -> Path:
        return self.root / "goals" / f"{goal['id']}.md"

    def review_path(self, review: dict[str, Any]) -> Path:
        start = parse_iso(review["period_start"]) or datetime.utcnow()
        if review["period_type"] == "weekly":
            iso = start.isocalendar()
            name = f"{iso.year}-W{iso.week:02d}.md"
        else:
            name = f"{start.strftime('%Y-%m')}.md"
        return self.root / "reviews" / ("weekly" if review["period_type"] == "weekly" else "monthly") / name

    # -- rendering ---------------------------------------------------------
    def render_record(self, record: dict[str, Any], deleted: bool | None = None) -> str:
        content = normalize_content(record.get("content", ""))
        is_deleted = bool(record.get("deleted_at")) if deleted is None else deleted
        front = {
            "id": record["id"],
            "type": "record",
            "created_at": record["created_at"],
            "updated_at": record["updated_at"],
            "occurred_at": record.get("occurred_at"),
            "source": record.get("source", "api"),
            "title": record.get("title", ""),
            "tags": record.get("tags", []),
            "goal_id": record.get("goal_id"),
            "revision": int(record.get("revision", 1)),
            "deleted": is_deleted,
            "content_hash": sha256_text(content),
        }
        if record.get("ai_summary"):
            front["ai_summary"] = record["ai_summary"]
        if record.get("ai_category"):
            front["ai_category"] = record["ai_category"]
        return self._render(front, content)

    def render_goal(
        self,
        goal: dict[str, Any],
        records: list[dict[str, Any]] | None = None,
        updates: list[dict[str, Any]] | None = None,
    ) -> str:
        front = {
            "id": goal["id"],
            "type": "goal",
            "goal_type": goal["type"],
            "status": goal["status"],
            "review_cycle_days": goal.get("review_cycle_days"),
            "last_reviewed_at": goal.get("last_reviewed_at"),
            "last_progress_at": goal.get("last_progress_at"),
            "target_date": goal.get("target_date"),
            "created_at": goal["created_at"],
            "updated_at": goal["updated_at"],
            "revision": int(goal.get("revision", 1)),
        }
        parts = [f"# {goal['title']}", ""]
        parts += ["## 背景与目的", "", goal.get("background") or "", ""]
        parts += ["## 当前状态", "", f"状态：`{goal['status']}`", ""]
        parts += ["## 下一步行动", "", goal.get("next_action") or "", ""]
        if records:
            parts += ["## 关联记录", ""]
            for rec in records:
                parts.append(
                    f"- `{rec['id']}` {rec.get('occurred_at') or rec['created_at']} "
                    f"{rec.get('title') or rec['content'][:40]}"
                )
            parts.append("")
        if updates:
            parts += ["## 历史进展", ""]
            for upd in updates:
                parts.append(f"- {upd['created_at']} [{upd['kind']}] {upd['note']}")
            parts.append("")
        return self._render(front, "\n".join(parts))

    def render_review(self, review: dict[str, Any], content_md: str | None = None) -> str:
        body = normalize_content(
            review.get("content_md", "") if content_md is None else content_md
        )
        front = {
            "id": review["id"],
            "type": "review",
            "period_type": review["period_type"],
            "period_start": review["period_start"],
            "period_end": review["period_end"],
            "status": review["status"],
            "created_at": review["created_at"],
            "confirmed_at": review.get("confirmed_at"),
            "revision": int(review.get("revision", 1)),
        }
        return self._render(front, body)

    # -- writing -----------------------------------------------------------
    def write_record(self, record: dict[str, Any], deleted: bool | None = None) -> tuple[Path, str]:
        path = self.record_path(record)
        text = self.render_record(record, deleted=deleted)
        self.write_text(path, text)
        return path, text

    def write_goal(
        self,
        goal: dict[str, Any],
        records: list[dict[str, Any]] | None = None,
        updates: list[dict[str, Any]] | None = None,
    ) -> tuple[Path, str]:
        path = self.goal_path(goal)
        text = self.render_goal(goal, records, updates)
        self.write_text(path, text)
        return path, text

    def write_review(self, review: dict[str, Any], content_md: str | None = None) -> tuple[Path, str]:
        path = self.review_path(review)
        text = self.render_review(review, content_md)
        self.write_text(path, text)
        return path, text

    def write_text(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".md")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    # -- helpers -----------------------------------------------------------
    def _render(self, front: dict[str, Any], body: str) -> str:
        lines = ["---"]
        for key, value in front.items():
            lines.append(f"{key}: {_yaml_scalar(value)}")
        lines.append("---")
        lines.append("")
        body = normalize_content(body)
        if body:
            lines.append(body)
        lines.append("")
        return "\n".join(lines)
