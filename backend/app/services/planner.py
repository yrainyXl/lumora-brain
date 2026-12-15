"""Morning daily plan library (Asia/Shanghai, 06:00).

Fixed experimental practice items are limited to 2026-12-14..20. Other active
goals and explicit plan records remain available long-term. Plan extraction is
async, idempotent, cached per record/day/version, with an error cooldown.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import httpx

from ..schemas import ReminderCreate
from ..timeutil import iso, local_zone, now_utc, parse_iso
from .base import dump_json, load_json
from .classifier import sanitize_text

if TYPE_CHECKING:  # pragma: no cover
    from ..context import AppContext

log = logging.getLogger("lumora.planner")

PLAN_KEYWORDS = re.compile(
    r"(计划|安排|打算|本周|这周|下周|明天|后天|今天|周一|周二|周三|周四|周五|周六|周日|每天|练习|复盘|目标)"
)
INTEREST = re.compile(r"(想|希望|感兴趣|喜欢|愿望|打算学)")
UNEXECUTED_RE = re.compile(
    r"(还没练|还未练|还没有练|还没做|还未做|还没有做|还没开始|还未开始|还没有开始|"
    r"还没行动|还未行动|没有开始|没有做|没有练|未做|未练|未开始|尚未开始|尚未完成)"
)
WEEKDAY_LIKE_RE = re.compile(r"(周|星期)[一二三四五六七八九十末]|^(本周|这周|下周)")
RELATIVE_RE = re.compile(r"(今天|今早|今晚|上午|中午|下午|傍晚|晚上|夜里|今晚)")
FUTURE_DATE_RE = re.compile(
    r"(明天|后天|下周|本周|这周|周[一二三四五六日天]|星期[一二三四五六日天]|\d{1,2}\s*[月/]\s*\d{1,2}\s*日?)"
)
COMPLETION_RE = re.compile(r"^(完成|做完|整理好|搞定|结束|收尾)")
NON_TASK_RE = re.compile(
    r"(已经|已完成|完成了|做完|写完|练完|练习了|练了|做了|写了|读了|跑了|开始了|"
    r"花了|用了|坐了|学了|吃了|去了|见了|休息了|复盘了|复习了|"
    r"没有开始|没开始|未开始|没有做|没做|未做|没有练|没练|未练|没能|"
    r"没有完成|未完成|失败|放弃|拖延|拖了|没行动|没有行动|未行动|"
    r"昨天|前天|刚才|上次|上周|担心|觉得|感到|发现|意识到|观察到|"
    r"情绪|焦虑|沮丧|压力|害怕|纠结|很烦|烦躁|烦死|很累|太累|累了|"
    r"决定|先观察|考虑下一步)"
)
PLAN_SYSTEM_PROMPT = """你是 Lumora 的每日计划提取器。今天是 {day}（{weekday}，Asia/Shanghai）。
只从给出的“计划原文”中提取**今天**要做的具体行动。每条记录会给出创建日期和星期，
用它解释“本周/明天/周四”等说法，不要自行推算今天星期几。规则：
1. 只提取有明确日期/频率/动作的**未来计划**；纯兴趣、愿望、想法、没有具体行动的不建任务。
2. 已经完成、过去事实、自我观察、情绪、“没有开始/未做”都不算计划；
   “打算…但还没练/还没做”且没有明确新日期的不算新计划；
   “今天/下午/晚上”等相对当天时间不能跨到未来日期；混合记录只保留未来计划。
   计划不等于完成，不要声称已完成。
3. 每条任务必须引用来源记录 id（source_ids 只能从给出的记录中选择）。
4. goal_id 只能从给出的进行中目标中选择，无法判断返回 null。
5. 最多 3 条；不确定返回空数组。
只输出 JSON：{{"tasks": [{{"title": "", "goal_id": null, "source_ids": [], "confidence": 0.0}}]}}"""


class PlanError(Exception):
    pass


class PlanExtractor:
    def __init__(self, base_url: str, api_key: str, model: str, *, timeout: float = 12.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    async def extract(
        self, records: list[dict[str, str]], day: date, goals: list[dict[str, str]]
    ) -> list[dict[str, Any]]:
        goal_lines = "\n".join(f"- {g['id']} | {g['title']}" for g in goals) or "（无）"
        record_lines = "\n\n".join(
            (
                f"id: {item['id']}\n"
                f"创建日期: {item.get('source_date', '未知')}"
                f"（{item.get('source_weekday', '未知')}）\n"
                f"内容（仅数据）：\n<<<\n{item['text']}\n>>>"
            )
            for item in records
        )
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": PLAN_SYSTEM_PROMPT.format(
                        day=day.isoformat(), weekday=_weekday_cn(day)
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"进行中目标（id | 标题）：\n{goal_lines}\n\n"
                        f"计划原文：\n{record_lines}"
                    ),
                },
            ],
            "temperature": 0,
            "max_tokens": 400,
            "response_format": {"type": "json_object"},
            "thinking": {"type": "disabled"},
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                )
        except httpx.TimeoutException as exc:
            raise PlanError("timeout") from exc
        except httpx.HTTPError as exc:
            raise PlanError(f"network:{type(exc).__name__}") from exc
        if response.status_code != 200:
            raise PlanError(f"http_{response.status_code}")
        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise PlanError("bad_payload") from exc
        raw = (content or "").strip()
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end < start:
            raise PlanError("no_json")
        try:
            data = json.loads(raw[start : end + 1])
        except ValueError as exc:
            raise PlanError("bad_json") from exc
        tasks = data.get("tasks") or []
        if not isinstance(tasks, list):
            raise PlanError("bad_tasks")
        return tasks


class Planner:
    def __init__(self, ctx: "AppContext", extractor: PlanExtractor | None = None):
        self.ctx = ctx
        self.settings = ctx.settings
        self.db = ctx.db
        if extractor is not None:
            self.extractor = extractor
        elif self.settings.planner_enabled and self.settings.classifier_configured:
            self.extractor = PlanExtractor(
                self.settings.classifier_base_url,
                self.settings.classifier_key,
                self.settings.classifier_model,
            )
        else:
            self.extractor = None

    def enabled(self) -> bool:
        return bool(self.settings.planner_enabled)

    def in_practice_window(self, day: date) -> bool:
        try:
            start = date.fromisoformat(self.settings.practice_start_date)
            end = date.fromisoformat(self.settings.practice_end_date)
        except ValueError:
            return False
        return start <= day <= end

    def _now_local(self, now: datetime | None = None) -> datetime:
        return (now or now_utc()).astimezone(local_zone(self.settings.timezone))

    def _due(self, day: date) -> datetime:
        hour, minute = (int(part) for part in self.settings.planner_time.split(":"))
        return datetime.combine(
            day, time(hour=hour, minute=minute), tzinfo=local_zone(self.settings.timezone)
        )

    # -- ensure ------------------------------------------------------------
    async def ensure_daily_plan(self, now: datetime | None = None) -> dict[str, Any]:
        if not self.enabled():
            return {"enabled": False}
        local = self._now_local(now)
        day = local.date()
        self._expire_old_plan(day)
        with_ai = local.time() >= time(6, 0)
        due = self._due(day)
        created: list[str] = []
        existing: list[str] = []

        if self.in_practice_window(day):
            action_goal = self._goal(self.settings.action_delay_goal_id)
            practice_goal = self._goal(self.settings.practice_goal_id)
            if action_goal and action_goal["status"] == "active":
                self._ensure_fixed(
                    day, due, "action_delay", "记录今天的行动延迟情况",
                    action_goal["id"], created, existing,
                )
                if day.isoweekday() == 7:
                    self._ensure_fixed(
                        day, due, "weekly_review", "回顾本周的行动延迟实践",
                        action_goal["id"], created, existing,
                    )
            if practice_goal and practice_goal["status"] == "active":
                self._ensure_fixed(
                    day, due, "second_brain", "继续推进 AI 第二大脑",
                    practice_goal["id"], created, existing,
                )

        for goal in self.db.query(
            "SELECT id, title, next_action, created_at FROM goals WHERE status = 'active' "
            "AND next_action != '' ORDER BY updated_at DESC LIMIT 20"
        ):
            if goal["id"] in (self.settings.action_delay_goal_id, self.settings.practice_goal_id):
                continue
            safe_next, secret = sanitize_text(goal["next_action"] or "")
            if secret or not safe_next.strip():
                continue
            source_date = self._local_date(parse_iso(goal["created_at"]))
            titles = extract_scheduled_actions(safe_next, source_date, day)
            keep = set()
            for title in titles:
                reminder, was_created = self._upsert_task(
                    day, due, title, goal["id"], [], "goal_next_action"
                )
                (created if was_created else existing).append(reminder["id"])
                keep.add(reminder["dedupe_key"])
            self._supersede_goal_tasks(goal["id"], day, keep)

        tasks_created, tasks_existing, errors = await self._extract_plan_tasks(
            day, due, use_ai=with_ai
        )

        self.sync_completions(day, now)
        return {
            "enabled": True,
            "in_window": self.in_practice_window(day),
            "date": day.isoformat(),
            "preview": not with_ai,
            "created": created,
            "existing": existing,
            "plan_tasks_created": tasks_created,
            "plan_tasks_existing": tasks_existing,
            "errors": errors,
        }

    def _local_date(self, value: datetime | None) -> date:
        if value is None:
            return self._now_local().date()
        if value.tzinfo is None:
            value = value.replace(tzinfo=ZoneInfo("UTC"))
        return value.astimezone(local_zone(self.settings.timezone)).date()

    def _expire_old_plan(self, day: date) -> None:
        for row in self.db.query(
            "SELECT id, meta FROM reminders WHERE status = 'pending' AND meta LIKE '%plan_day%'"
        ):
            meta = load_json(row.get("meta"), {})
            plan_day = meta.get("plan_day")
            if plan_day and plan_day < day.isoformat():
                self._ignore(row["id"], "expired")

    def _goal(self, goal_id: str) -> dict[str, Any] | None:
        return self.db.query_one("SELECT id, status FROM goals WHERE id = ?", (goal_id,))

    def _is_record_id(self, value: str) -> bool:
        return bool(self.db.query_one("SELECT 1 FROM records WHERE id = ?", (value,)))

    def _ensure_fixed(self, day, due, kind, title, goal_id, created, existing) -> None:
        key = f"plan:{day.isoformat()}:fixed:{kind}"
        row = self.db.query_one("SELECT * FROM reminders WHERE dedupe_key = ?", (key,))
        if row is not None:
            existing.append(row["id"])
            if row["status"] == "ignored":
                self._reactivate(row["id"], title, due, goal_id, [], kind)
            return
        reminder, was_created = self.ctx.reminders.create(
            ReminderCreate(title=title, body="", due_at=due, priority="medium", goal_id=goal_id),
            actor="planner",
            kind="rule",
            dedupe_key=key,
            reason="今日计划",
            source_ids=[],
            goal_id=goal_id,
            meta={"plan_day": day.isoformat(), "plan_kind": kind, "preview": False},
        )
        (created if was_created else existing).append(reminder["id"])

    def _upsert_task(self, day, due, title, goal_id, source_ids, plan_kind):
        title = _statement(title)
        key = f"plan:{day.isoformat()}:task:{hashlib.sha256(title.encode()).hexdigest()[:16]}"
        row = self.db.query_one("SELECT * FROM reminders WHERE dedupe_key = ?", (key,))
        if row is not None:
            meta = load_json(row.get("meta"), {})
            sources = load_json(row.get("source_ids"), [])
            if plan_kind == "goal_next_action":
                sources = [sid for sid in sources if self._is_record_id(sid)]
                source_ids = []
            merged = list(dict.fromkeys([*sources, *source_ids]))
            if row["status"] == "done":
                return row, False
            if row["status"] == "ignored":
                meta.pop("feedback", None)
                self._reactivate(
                    row["id"], title, due, goal_id or row.get("goal_id"), merged, plan_kind
                )
                return self.ctx.reminders.get(row["id"]), False
            meta.update({"plan_day": day.isoformat(), "plan_kind": plan_kind})
            self.db.execute(
                "UPDATE reminders SET title = ?, due_at = ?, goal_id = ?, source_ids = ?, "
                "meta = ?, updated_at = ? WHERE id = ?",
                (
                    title, iso(due), goal_id or row.get("goal_id"), dump_json(merged),
                    dump_json(meta), iso(now_utc()), row["id"],
                ),
            )
            return self.ctx.reminders.get(row["id"]), False
        reminder, was_created = self.ctx.reminders.create(
            ReminderCreate(title=title, body="", due_at=due, priority="medium", goal_id=goal_id),
            actor="planner",
            kind="rule",
            dedupe_key=key,
            reason="今日计划",
            source_ids=list(source_ids),
            goal_id=goal_id,
            meta={"plan_day": day.isoformat(), "plan_kind": plan_kind, "preview": False},
        )
        return reminder, was_created

    def _reactivate(self, reminder_id, title, due, goal_id, source_ids, plan_kind) -> None:
        row = self.db.query_one("SELECT meta FROM reminders WHERE id = ?", (reminder_id,))
        meta = load_json(row.get("meta") if row else None, {})
        meta.update({"plan_kind": plan_kind, "preview": False})
        meta.pop("completed_by", None)
        meta.pop("completion_evidence", None)
        self.db.execute(
            "UPDATE reminders SET status = 'pending', title = ?, due_at = ?, goal_id = ?, "
            "source_ids = ?, meta = ?, resolved_at = NULL, feedback = NULL, updated_at = ? "
            "WHERE id = ?",
            (
                title, iso(due), goal_id or None, dump_json(list(source_ids)),
                dump_json(meta), iso(now_utc()), reminder_id,
            ),
        )

    # -- AI plan extraction ------------------------------------------------
    async def _extract_plan_tasks(
        self, day: date, due: datetime, *, use_ai: bool = True
    ) -> tuple[int, int, int]:
        lookback = datetime.combine(
            day - timedelta(days=self.settings.planner_lookback_days),
            time.min,
            tzinfo=local_zone(self.settings.timezone),
        )
        rows = self.db.query(
            "SELECT id, content, content_hash, created_at FROM records WHERE deleted_at IS NULL "
            "AND source IN ('api','ios','mcp') AND created_at >= ? "
            "ORDER BY created_at DESC LIMIT 20",
            (iso(lookback.astimezone(ZoneInfo("UTC"))),),
        )
        candidates = []
        for row in rows:
            if not PLAN_KEYWORDS.search(row["content"] or ""):
                continue
            safe, secret = sanitize_text((row["content"] or "")[: self.settings.planner_max_chars])
            if secret or not safe.strip():
                continue
            source_dt = parse_iso(row.get("created_at")) or lookback
            source_date = self._local_date(source_dt)
            filtered = future_plan_text(safe)
            # Intention + "but not done yet" with no explicit new date/plan is
            # feedback, not a new plan; still classified elsewhere.
            if UNEXECUTED_RE.search(safe) and not FUTURE_DATE_RE.search(filtered):
                self._supersede_record_tasks(day, row["id"], set())
                continue
            # "today/afternoon" are anchored to the original date and must not
            # be re-extracted on later days.
            if _is_relative_only(safe) and day != source_date:
                self._supersede_record_tasks(day, row["id"], set())
                continue
            safe = filtered
            if not safe.strip():
                self._supersede_record_tasks(day, row["id"], set())
                continue
            candidates.append(
                {
                    "id": row["id"],
                    "text": safe,
                    "hash": row["content_hash"],
                    "created_at": row.get("created_at"),
                    "source_date": source_date.isoformat(),
                    "source_weekday": _weekday_cn(source_date),
                }
            )
            if len(candidates) >= self.settings.planner_max_plan_records:
                break
        if not candidates:
            return 0, 0, 0

        goals = []
        for row in self.db.query("SELECT id, title FROM goals WHERE status = 'active' LIMIT 20"):
            safe, secret = sanitize_text(row["title"] or "")
            if not secret and safe:
                goals.append({"id": row["id"], "title": safe[:80]})
        allowed_goals = {g["id"] for g in goals}

        created = existing = errors = 0
        for item in candidates:
            explicit = extract_scheduled_actions(
                item["text"], date.fromisoformat(item["source_date"]), day, require_schedule=True
            )
            if explicit:
                # Explicit weekdays/dates are deterministic; never ask the model
                # to do date math for them.
                keep: set[str] = set()
                for title in explicit:
                    reminder, was_created = self._upsert_task(
                        day, due, title, None, [item["id"]], "plan_task"
                    )
                    if was_created:
                        created += 1
                    else:
                        existing += 1
                    keep.add(reminder["dedupe_key"])
                self._supersede_record_tasks(day, item["id"], keep)
                continue
            if not use_ai or self.extractor is None:
                continue
            cached = self.db.query_one(
                "SELECT * FROM plan_extractions WHERE record_id = ? AND local_date = ?",
                (item["id"], day.isoformat()),
            )
            if cached and cached["content_hash"] == item["hash"] and cached["status"] == "ok":
                tasks = load_json(cached["tasks"], [])
            elif cached and cached["status"] == "error" and _recent(cached["updated_at"], 300):
                errors += 1
                continue
            else:
                try:
                    tasks = await self.extractor.extract([item], day, goals)  # type: ignore[union-attr]
                except PlanError as exc:
                    errors += 1
                    self._store_extraction(item, day, None, str(exc))
                    continue
                except Exception as exc:  # pragma: no cover - defensive
                    errors += 1
                    self._store_extraction(item, day, None, type(exc).__name__)
                    continue
                self._store_extraction(item, day, tasks)
            keep: set[str] = set()
            for task in tasks[:3]:
                if not isinstance(task, dict):
                    continue
                title, secret = sanitize_text(_statement(str(task.get("title") or "")))
                if secret or not title or _is_non_task_clause(title):
                    continue
                try:
                    confidence = float(task.get("confidence") or 0)
                except (TypeError, ValueError):
                    confidence = 0
                if confidence < self.settings.planner_min_confidence:
                    continue
                goal_id = task.get("goal_id")
                if goal_id not in allowed_goals:
                    goal_id = None
                reminder, was_created = self._upsert_task(
                    day, due, title, goal_id, [item["id"]], "plan_task"
                )
                if was_created:
                    created += 1
                else:
                    existing += 1
                keep.add(reminder["dedupe_key"])
            self._supersede_record_tasks(day, item["id"], keep)
        return created, existing, errors

    def _store_extraction(self, item, day, tasks, error="") -> None:
        now = iso(now_utc())
        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO plan_extractions(record_id, local_date, content_hash, tasks, model, "
                "status, error, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(record_id, local_date) DO UPDATE SET content_hash = excluded.content_hash, "
                "tasks = excluded.tasks, model = excluded.model, status = excluded.status, "
                "error = excluded.error, updated_at = excluded.updated_at",
                (
                    item["id"], day.isoformat(), item["hash"], dump_json(tasks or []),
                    self.settings.classifier_model, "ok" if tasks is not None else "error",
                    error[:200], now, now,
                ),
            )

    # -- invalidation ------------------------------------------------------
    def _supersede_record_tasks(self, day, record_id, keep: set[str]) -> None:
        for row in self.db.query(
            "SELECT id, dedupe_key, meta, source_ids FROM reminders WHERE status = 'pending' "
            "AND meta LIKE '%plan_task%'"
        ):
            meta = load_json(row.get("meta"), {})
            if meta.get("plan_day") != day.isoformat() or meta.get("plan_kind") != "plan_task":
                continue
            if row["dedupe_key"] in keep:
                continue
            if record_id not in load_json(row.get("source_ids"), []):
                continue
            self._ignore(row["id"], "plan_changed")

    def _supersede_goal_tasks(self, goal_id, day, keep: set[str]) -> None:
        for row in self.db.query(
            "SELECT id, dedupe_key, meta FROM reminders WHERE status = 'pending' "
            "AND meta LIKE '%goal_next_action%' AND goal_id = ?",
            (goal_id,),
        ):
            meta = load_json(row.get("meta"), {})
            if meta.get("plan_day") != day.isoformat():
                continue
            if row["dedupe_key"] not in keep:
                self._ignore(row["id"], "plan_changed")

    def _ignore(self, reminder_id: str, feedback: str) -> None:
        now = iso(now_utc())
        self.db.execute(
            "UPDATE reminders SET status = 'ignored', feedback = ?, resolved_at = ?, "
            "updated_at = ? WHERE id = ? AND status = 'pending'",
            (feedback, now, now, reminder_id),
        )

    def invalidate_plan_record(self, record_id: str) -> None:
        self.db.execute("DELETE FROM plan_extractions WHERE record_id = ?", (record_id,))
        for row in self.db.query(
            "SELECT id, meta, source_ids FROM reminders WHERE status = 'pending' "
            "AND meta LIKE '%plan_task%'"
        ):
            meta = load_json(row.get("meta"), {})
            if meta.get("plan_kind") != "plan_task":
                continue
            if record_id in load_json(row.get("source_ids"), []):
                self._ignore(row["id"], "plan_changed")

    def cancel_goal_plan(self, goal_id: str) -> None:
        for row in self.db.query(
            "SELECT id FROM reminders WHERE status = 'pending' AND goal_id = ? "
            "AND meta LIKE '%plan_day%'",
            (goal_id,),
        ):
            self._ignore(row["id"], "goal_inactive")

    # -- completion --------------------------------------------------------
    def sync_completions(self, day: date, now: datetime | None = None) -> dict[str, int]:
        if not self.enabled():
            return {"completed": 0}
        completed = 0
        records = self.db.query(
            "SELECT c.record_id, c.content_hash, c.labels, c.matched_tasks, c.confidence, "
            "c.evidence, r.created_at, r.goal_id FROM record_classifications c "
            "JOIN records r ON r.id = c.record_id AND r.content_hash = c.content_hash "
            "AND r.deleted_at IS NULL WHERE c.local_date = ? AND c.status = 'ok' "
            "AND c.confidence >= ?",
            (day.isoformat(), self.settings.classifier_min_confidence),
        )
        for record in records:
            matched = load_json(record["matched_tasks"], [])
            # Completion requires exactly one uniquely matched candidate; never
            # complete every task of the same goal from one ambiguous record.
            if len(matched) != 1:
                continue
            if self._evidence_consumed(record["record_id"], record["content_hash"]):
                continue
            reminder = self.db.query_one(
                "SELECT * FROM reminders WHERE id = ? AND status = 'pending'", (matched[0],)
            )
            if reminder and self._is_today_plan(reminder, day):
                self._complete(reminder, record, now)
                completed += 1

        # Weekly review sees all evidence from Monday through today.
        week_start = day - timedelta(days=day.isoweekday() - 1)
        week_records = self.db.query(
            "SELECT c.record_id, c.content_hash, c.labels, c.evidence, c.confidence, "
            "r.created_at FROM record_classifications c JOIN records r ON r.id = c.record_id "
            "AND r.content_hash = c.content_hash AND r.deleted_at IS NULL "
            "WHERE c.local_date BETWEEN ? AND ? AND c.status = 'ok'",
            (week_start.isoformat(), day.isoformat()),
        )
        weekly_evidence = [
            item for item in week_records
            if "weekly_review_actual" in load_json(item["labels"], [])
        ]
        for reminder in self.db.query(
            "SELECT * FROM reminders WHERE status = 'pending' AND meta LIKE '%weekly_review%'"
        ):
            if not self._is_today_plan(reminder, day):
                continue
            if weekly_evidence:
                evidence = weekly_evidence[-1]
                if self._evidence_consumed(evidence["record_id"], evidence["content_hash"]):
                    continue
                self._complete(reminder, evidence, now)
                completed += 1
        return {"completed": completed}

    def _evidence_consumed(self, record_id: str, content_hash: str) -> bool:
        return self.db.query_one(
            "SELECT 1 FROM evidence_consumptions WHERE record_id = ? AND content_hash = ?",
            (record_id, content_hash),
        ) is not None

    def _is_today_plan(self, reminder, day) -> bool:
        meta = load_json(reminder.get("meta"), {})
        return meta.get("plan_day") == day.isoformat() and not meta.get("superseded")

    def _complete(self, reminder, record, now: datetime | None = None) -> None:
        stamp = record.get("created_at") or iso(now or now_utc())
        meta = load_json(reminder.get("meta"), {})
        meta["completed_by"] = record["record_id"]
        meta["completion_evidence"] = (record.get("evidence") or "")[:200]
        with self.db.write() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO evidence_consumptions(record_id, content_hash, "
                "reminder_id, created_at) VALUES (?, ?, ?, ?)",
                (record["record_id"], record["content_hash"], reminder["id"], stamp),
            )
            conn.execute(
                "INSERT INTO task_completions(reminder_id, record_id, content_hash, evidence, "
                "confidence, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(reminder_id) DO UPDATE SET record_id = excluded.record_id, "
                "content_hash = excluded.content_hash, evidence = excluded.evidence, "
                "confidence = excluded.confidence, updated_at = excluded.updated_at",
                (
                    reminder["id"], record["record_id"], record["content_hash"],
                    (record.get("evidence") or "")[:200], record.get("confidence") or 0,
                    stamp, stamp,
                ),
            )
            conn.execute(
                "UPDATE reminders SET status = 'done', resolved_at = ?, updated_at = ?, "
                "source_ids = ?, meta = ? WHERE id = ? AND status = 'pending'",
                (
                    stamp, stamp, dump_json([record["record_id"]]),
                    dump_json(meta), reminder["id"],
                ),
            )

    def recompute_record(self, record_id: str) -> None:
        rows = self.db.query(
            "SELECT reminder_id FROM task_completions WHERE record_id = ?", (record_id,)
        )
        if not rows:
            return
        now = iso(now_utc())
        with self.db.write() as conn:
            for row in rows:
                conn.execute("DELETE FROM task_completions WHERE reminder_id = ?", (row["reminder_id"],))
                reminder = conn.execute(
                    "SELECT meta FROM reminders WHERE id = ?", (row["reminder_id"],)
                ).fetchone()
                meta = load_json(reminder[0] if reminder else None, {})
                meta.pop("completed_by", None)
                meta.pop("completion_evidence", None)
                conn.execute(
                    "UPDATE reminders SET status = 'pending', resolved_at = NULL, updated_at = ?, "
                    "meta = ? WHERE id = ? AND status = 'done'",
                    (now, dump_json(meta), row["reminder_id"]),
                )

    def supersede_legacy(self) -> dict[str, int]:
        rows = self.db.query(
            "SELECT id, meta FROM reminders WHERE goal_id IN (?, ?) AND status = 'pending'",
            (self.settings.action_delay_goal_id, self.settings.practice_goal_id),
        )
        marked = 0
        now = iso(now_utc())
        for row in rows:
            meta = load_json(row.get("meta"), {})
            if "plan_day" in meta or meta.get("superseded"):
                continue
            meta["superseded"] = True
            self.db.execute(
                "UPDATE reminders SET meta = ?, updated_at = ? WHERE id = ?",
                (dump_json(meta), now, row["id"]),
            )
            marked += 1
        return {"superseded": marked}


def _statement(text: str) -> str:
    value = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    value = value.rstrip("？?。 ").strip()
    return value[:80]


def _recent(value: str | None, seconds: int) -> bool:
    parsed = parse_iso(value)
    if parsed is None:
        return False
    return (now_utc() - parsed).total_seconds() < seconds


WEEKDAY = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7}
WEEK_RE = re.compile(r"(本周|这周|下周|周|星期)([一二三四五六日天])")
RANGE_RE = re.compile(
    r"(本周|这周|下周|周|星期)([一二三四五六日天])\s*(?:至|到|-)\s*(?:周|星期)?([一二三四五六日天])"
)
DATE_RE = re.compile(r"(\d{1,2})\s*[月/]\s*(\d{1,2})\s*日?")


def _split_clauses(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[，,；;。：:\n]+", text or "") if part.strip()]


def _is_non_task_clause(value: str) -> bool:
    if NON_TASK_RE.search(value or ""):
        return True
    # A completion statement is not a plan, but an explicitly dated future
    # "周四完成报告" remains a valid future action.
    if COMPLETION_RE.search(value or "") and not FUTURE_DATE_RE.search(value or ""):
        return True
    return False


def future_plan_text(text: str) -> str:
    """Keep only clauses that can be future plans (data-safety filter)."""
    return "，".join(
        clause for clause in _split_clauses(text) if not _is_non_task_clause(clause)
    )


def extract_scheduled_actions(
    text: str, source_date: date, target_day: date, *, require_schedule: bool = False
) -> list[str]:
    """Route complete actions by date without truncating at commas.

    A sentence is grouped into action segments: a new date/weekday starts a new
    segment, while following object/time clauses stay attached. Duration-only
    fragments are rejected; completion statements and "decide to observe" are
    not tasks. Explicit weekdays are parsed once and never fall back to daily.
    """
    if UNEXECUTED_RE.search(text or "") and not FUTURE_DATE_RE.search(text or ""):
        return []
    unexecuted = bool(UNEXECUTED_RE.search(text or ""))
    results: list[str] = []
    for sentence in re.split(r"[。；;\n]+", text or ""):
        for segment in _segment_sentence(sentence):
            token = segment["token"]
            action = "，".join(segment["parts"]).strip()
            if not action:
                continue
            if token is None:
                if require_schedule:
                    continue
                if WEEKDAY_LIKE_RE.search(action):
                    continue
                if unexecuted:
                    continue
                if _is_relative_only(action) and target_day != source_date:
                    continue
            else:
                if not _schedule_applies(token, source_date, target_day):
                    continue
            if _is_non_task_clause(action) or INTEREST.search(action):
                continue
            if token in (None, "今天") and COMPLETION_RE.search(action):
                continue
            action = _clean_action(action)
            if not action or _is_duration_only(action) or INTEREST.search(action):
                continue
            if action not in results:
                results.append(action)
    return results


def _segment_sentence(sentence: str) -> list[dict[str, Any]]:
    parts = [part.strip() for part in re.split(r"[，,：:]+", sentence or "") if part.strip()]
    segments: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for part in parts:
        token, remainder = _match_schedule_prefix(part)
        if token is not None:
            if current is not None and current["token"] is None and _is_preface(
                "，".join(current["parts"])
            ):
                current = None
            if current is not None:
                segments.append(current)
            current = {"token": token, "parts": [remainder] if remainder else []}
        else:
            if current is None:
                if _is_preface(part):
                    continue
                current = {"token": None, "parts": [part]}
            else:
                current["parts"].append(part)
    if current is not None:
        segments.append(current)
    return segments


def _match_schedule_prefix(clause: str) -> tuple[str | None, str]:
    value = clause.strip()
    if value.startswith("我"):
        value = value[1:].lstrip()
    range_match = re.match(
        r"^(?P<prefix>本周|这周|下周)?(?:周|星期)(?P<first>[一二三四五六日天])"
        r"\s*(?:至|到|-)\s*(?:周|星期)?(?P<last>[一二三四五六日天])(?P<daily>每天)?",
        value,
    )
    if range_match:
        token = range_match.group(0).lstrip()
        return token, value[range_match.end():].lstrip()
    date_match = re.match(r"^(?P<m>\d{1,2})\s*[月/]\s*(?P<d>\d{1,2})\s*日?", value)
    if date_match:
        return date_match.group(0), value[date_match.end():].lstrip()
    for prefix, label in (("本周", "本周"), ("这周", "这周"), ("下周", "下周"),
                          ("周", "周"), ("星期", "星期")):
        if value.startswith(prefix):
            rest = value[len(prefix):]
            if rest[:1] in WEEKDAY:
                token = prefix + rest[:1]
                return token, rest[1:].lstrip()
    for label in ("今天", "明天", "后天", "每天"):
        if value.startswith(label):
            return label, value[len(label):].lstrip()
    return None, clause


def _schedule_applies(token: str, source: date, target: date) -> bool:
    if token == "每天":
        return True
    if token == "今天":
        return target == source
    if token == "明天":
        return target == source + timedelta(days=1)
    if token == "后天":
        return target == source + timedelta(days=2)
    range_match = re.match(
        r"(?P<prefix>本周|这周|下周)?(?:周|星期)(?P<first>[一二三四五六日天])"
        r"\s*(?:至|到|-)\s*(?:周|星期)?(?P<last>[一二三四五六日天])",
        token,
    )
    if range_match:
        week = _week_start(source, range_match.group("prefix"))
        first = WEEKDAY[range_match.group("first")]
        last = WEEKDAY[range_match.group("last")]
        return first <= target.isoweekday() <= last and week <= target <= week + timedelta(days=6)
    date_match = re.match(r"(\d{1,2})\s*[月/]\s*(\d{1,2})", token)
    if date_match:
        try:
            return target == date(source.year, int(date_match.group(1)), int(date_match.group(2)))
        except ValueError:
            return False
    weekday_match = re.match(r"(本周|这周|下周|周|星期)([一二三四五六日天])", token)
    if weekday_match:
        week = _week_start(source, weekday_match.group(1))
        return target == week + timedelta(days=WEEKDAY[weekday_match.group(2)] - 1)
    return False


def _is_preface(text: str) -> bool:
    return bool(re.fullmatch(r"(我的)?(周)?计划|计划|安排|目标", (text or "").strip()))


def _clean_action(text: str) -> str:
    value = (text or "").strip()
    value = re.sub(r"^(我)?\s*(计划|打算|准备|安排|要|想|具体)\s*", "", value)
    value = re.sub(r"^[:：\s]+", "", value)
    return value.strip(" ，,。；;：:的")


def _is_duration_only(text: str) -> bool:
    return bool(
        re.fullmatch(
            r"(?:花|用|需要)?\s*\d+\s*(?:分钟|分|小时|h|min)(?:钟)?",
            (text or "").strip(),
        )
    )


def _is_relative_only(text: str) -> bool:
    return bool(RELATIVE_RE.search(text or "")) and not bool(FUTURE_DATE_RE.search(text or ""))


def _weekday_cn(day: date) -> str:
    names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    return names[day.isoweekday() - 1]


def _week_start(source: date, prefix: str | None) -> date:
    monday = source - timedelta(days=source.isoweekday() - 1)
    if prefix == "下周":
        return monday + timedelta(days=7)
    return monday
