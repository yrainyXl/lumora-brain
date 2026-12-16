"""Request/response schemas (pydantic v2)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

GoalType = Literal["long", "short", "project"]
GoalStatus = Literal["active", "paused", "completed", "abandoned"]
ReminderKind = Literal["manual", "rule", "ai", "review"]
ReminderStatus = Literal["pending", "done", "snoozed", "ignored", "dismissed"]
Priority = Literal["low", "medium", "high"]
SuggestionType = Literal[
    "historical_recall", "goal_followup", "connection", "practice_followup", "weekly_review"
]
FeedbackSignal = Literal["valuable", "not_valuable", "inaccurate", "later", "done", "mute"]


def _clean_tags(value: list[str] | None) -> list[str]:
    if not value:
        return []
    out: list[str] = []
    for tag in value:
        tag = tag.strip()
        if tag and tag not in out:
            out.append(tag[:40])
    return out[:20]


class RecordCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    content: str = Field(min_length=1, max_length=20000)
    title: str | None = Field(default=None, max_length=200)
    occurred_at: datetime | None = None
    tags: list[str] = Field(default_factory=list)
    goal_id: str | None = None
    source: str = "api"

    @field_validator("tags")
    @classmethod
    def _tags(cls, value: list[str]) -> list[str]:
        return _clean_tags(value)

    @field_validator("source")
    @classmethod
    def _source(cls, value: str) -> str:
        value = re.sub(r"[^a-z0-9_\-]", "", value.lower())[:24]
        return value or "api"


class RecordUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str | None = Field(default=None, max_length=200)
    content: str | None = Field(default=None, min_length=1, max_length=20000)
    tags: list[str] | None = None
    goal_id: str | None = None

    @field_validator("tags")
    @classmethod
    def _tags(cls, value: list[str] | None) -> list[str] | None:
        return _clean_tags(value) if value is not None else None


class RecordOut(BaseModel):
    id: str
    title: str
    content: str
    created_at: str
    updated_at: str
    occurred_at: str | None = None
    source: str
    tags: list[str] = Field(default_factory=list)
    goal_id: str | None = None
    revision: int = 1
    ai_summary: str | None = None
    ai_category: str | None = None


class SearchHit(BaseModel):
    record: RecordOut
    snippet: str = ""
    score: float | None = None


class GoalCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    type: GoalType
    title: str = Field(min_length=1, max_length=200)
    background: str = Field(default="", max_length=8000)
    next_action: str = Field(default="", max_length=2000)
    status: GoalStatus = "active"
    review_cycle_days: int | None = Field(default=None, ge=1, le=365)
    target_date: str | None = None


class GoalUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=200)
    background: str | None = Field(default=None, max_length=8000)
    next_action: str | None = Field(default=None, max_length=2000)
    status: GoalStatus | None = None
    review_cycle_days: int | None = Field(default=None, ge=1, le=365)
    target_date: str | None = None


class GoalProgress(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    note: str = Field(min_length=1, max_length=4000)
    record_id: str | None = None


class GoalOut(BaseModel):
    id: str
    type: GoalType
    title: str
    background: str
    status: GoalStatus
    next_action: str
    review_cycle_days: int | None = None
    last_reviewed_at: str | None = None
    last_progress_at: str | None = None
    target_date: str | None = None
    created_at: str
    updated_at: str
    days_since_progress: int | None = None
    record_count: int = 0
    pending_reminders: int = 0


class GoalDetail(GoalOut):
    records: list[RecordOut] = Field(default_factory=list)
    updates: list[dict[str, Any]] = Field(default_factory=list)


class Recurrence(BaseModel):
    freq: Literal["daily", "weekly", "monthly"]
    interval: int = Field(default=1, ge=1, le=30)
    weekdays: list[int] = Field(default_factory=list)  # ISO 1..7, weekly only
    time: str = Field(default="09:00", pattern=r"^\d{2}:\d{2}$")

    @field_validator("weekdays")
    @classmethod
    def _weekdays(cls, value: list[int]) -> list[int]:
        return sorted({d for d in value if 1 <= d <= 7})


class ReminderCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=2000)
    due_at: datetime | None = None
    recurrence: Recurrence | None = None
    priority: Priority = "medium"
    goal_id: str | None = None
    source_ids: list[str] = Field(default_factory=list)


class ReminderAction(BaseModel):
    action: Literal["done", "snooze", "ignore", "dismiss"]
    snooze_until: datetime | None = None
    feedback: str | None = Field(default=None, max_length=500)


class ReminderOut(BaseModel):
    id: str
    kind: ReminderKind
    title: str
    body: str = ""
    reason: str = ""
    source_ids: list[str] = Field(default_factory=list)
    priority: Priority = "medium"
    status: ReminderStatus
    due_at: str | None = None
    recurrence: dict[str, Any] | None = None
    snooze_until: str | None = None
    goal_id: str | None = None
    requires_confirmation: bool = False
    feedback: str | None = None
    push_state: str = "none"
    created_at: str
    updated_at: str
    resolved_at: str | None = None
    is_due: bool = False


class DeviceRegister(BaseModel):
    token: str = Field(min_length=32, max_length=400, pattern=r"^[0-9a-fA-F]+$")
    environment: Literal["production", "sandbox"] = "production"
    platform: Literal["ios"] = "ios"


class SuggestionOut(BaseModel):
    id: str
    run_id: str
    type: str
    title: str
    reason: str
    source_ids: list[str] = Field(default_factory=list)
    priority: str
    suggested_action: str = ""
    suggested_delivery: str = "reminder_center"
    requires_confirmation: bool = False
    status: str
    created_at: str
    reminder_id: str | None = None
    sources: list[dict[str, Any]] = Field(default_factory=list)


class SuggestionFeedback(BaseModel):
    signal: FeedbackSignal
    note: str = Field(default="", max_length=1000)


class AnalyzeRequest(BaseModel):
    focus: str | None = Field(default=None, max_length=500)
    dry_run: bool = False


class ReviewCreate(BaseModel):
    period_type: Literal["weekly", "monthly"] = "weekly"
    period_start: datetime | None = None
    generate_ai: bool = False


class ReviewConfirm(BaseModel):
    content_md: str = Field(min_length=1, max_length=60000)


# --------------------------------------------------------------------------
# sleep (docs/SLEEP.md §4)
# --------------------------------------------------------------------------
class SleepStart(BaseModel):
    model_config = ConfigDict(extra="ignore")

    at: datetime | None = None
    close_previous: Literal["incomplete"] | None = None


class SleepEnd(BaseModel):
    model_config = ConfigDict(extra="ignore")

    at: datetime | None = None
    session_id: str | None = Field(default=None, max_length=64)


class SleepCreate(BaseModel):
    sleep_at: datetime
    wake_at: datetime


class SleepUpdate(BaseModel):
    sleep_at: datetime | None = None
    wake_at: datetime | None = None
    status: Literal["completed", "incomplete"] | None = None
    revision: int = Field(ge=1)
