"""Runtime configuration for Lumora Brain.

All settings come from environment variables with the ``LUMORA_`` prefix so the
container never needs a writable config file.  Secrets (tokens, provider keys)
are supplied through the compose ``.env`` file which is git-ignored.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LUMORA_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- storage -----------------------------------------------------------
    data_dir: Path = Path("/data")
    db_filename: str = "lumora.sqlite3"
    brain_subdir: str = "brain-data"

    # --- auth --------------------------------------------------------------
    # Both tokens are generated at bootstrap.  The write token can do
    # everything; the read token can only call safe read endpoints.
    read_token: str = ""
    write_token: str = ""

    # --- runtime -----------------------------------------------------------
    timezone: str = "Asia/Shanghai"
    scheduler_enabled: bool = True
    scan_interval_seconds: int = 60
    markdown_sync_seconds: int = 300
    log_level: str = "INFO"
    public_base_url: str = ""
    allowed_hosts: str = "*"

    # --- rule engine -------------------------------------------------------
    goal_stale_days: int = 14
    weekly_review_weekday: int = 5  # ISO weekday, 5 = Friday
    weekly_review_time: str = "20:00"
    monthly_review_day: int = 1
    monthly_review_time: str = "09:00"
    weekly_review_enabled: bool = True

    # --- AI provider -------------------------------------------------------
    ai_enabled: bool = False
    ai_base_url: str = "https://api.deepseek.com/v1"
    ai_api_key: str = ""
    ai_model: str = "deepseek-chat"
    ai_daily_hour: int = 8
    ai_daily_call_limit: int = 8
    ai_daily_token_budget: int = 40_000
    ai_daily_push_cap: int = 2
    ai_max_suggestions: int = 3
    ai_cooldown_days: int = 14
    ai_timeout_seconds: float = 90.0
    ai_temperature: float = 0.2

    # --- record classifier (independent of ai_enabled) --------------------
    classifier_enabled: bool = False
    classifier_api_key: str = ""
    classifier_base_url: str = "https://api.deepseek.com/v1"
    classifier_model: str = "deepseek-flash"
    classifier_timeout_seconds: float = 8.0
    classifier_total_timeout_seconds: float = 10.0
    classifier_min_confidence: float = 0.6
    classifier_max_records: int = 20
    classifier_max_chars: int = 600
    classifier_allowed_sources: str = "api,ios,mcp"

    # --- morning daily plan library (Asia/Shanghai) -----------------------
    planner_enabled: bool = False
    planner_time: str = "06:00"
    planner_lookback_days: int = 7
    planner_max_plan_records: int = 8
    planner_max_chars: int = 400
    planner_min_confidence: float = 0.5

    # --- practice window (Asia/Shanghai) ---------------------------------
    practice_start_date: str = "2026-12-14"
    practice_end_date: str = "2026-12-20"
    practice_goal_id: str = "goal_sample_practice"
    action_delay_goal_id: str = "goal_sample_delay"
    practice_due_time: str = "20:30"

    # --- APNs --------------------------------------------------------------
    apns_enabled: bool = False
    apns_key_path: str = ""
    apns_key_id: str = ""
    apns_team_id: str = ""
    apns_bundle_id: str = ""
    apns_environment: str = "production"

    # --- backup ------------------------------------------------------------
    backup_dir: str = "/data/backups"
    backup_retention: int = 14

    @field_validator("data_dir", mode="before")
    @classmethod
    def _expand(cls, value: object) -> object:
        if isinstance(value, str):
            return Path(os.path.expanduser(value))
        return value

    # -- derived paths ------------------------------------------------------
    @property
    def db_path(self) -> Path:
        return self.data_dir / self.db_filename

    @property
    def brain_dir(self) -> Path:
        return self.data_dir / self.brain_subdir

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def ai_configured(self) -> bool:
        return bool(self.ai_enabled and self.ai_api_key and self.ai_model)

    @property
    def classifier_key(self) -> str:
        return self.classifier_api_key or self.ai_api_key

    @property
    def classifier_configured(self) -> bool:
        return bool(self.classifier_enabled and self.classifier_key and self.classifier_model)

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.brain_dir, self.log_dir, Path(self.backup_dir)):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
