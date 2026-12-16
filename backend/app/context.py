"""Application context: wires settings, storage, services and engines together."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .config import Settings
from .db import Database
from .markdown_store import MarkdownStore
from .notify.push import PushService
from .proactive.engine import AIEngine
from .search import SearchIndex
from .services.backup import BackupService
from .services.classifier import Classifier
from .services.planner import Planner
from .services.goals import GoalService
from .services.records import RecordService
from .services.reminders import ReminderService
from .services.reviews import ReviewService
from .services.sleep import SleepService

if TYPE_CHECKING:  # pragma: no cover
    from .proactive.provider import LLMProvider


class AppContext:
    """Single composition root.  Services keep a reference to it and only touch
    attributes when a request is handled, which keeps wiring free of circular
    imports."""

    def __init__(self, settings: Settings, provider: "LLMProvider | None" = None):
        self.settings = settings
        settings.ensure_dirs()
        self.db = Database(settings.db_path)
        self.db.init_schema()
        self.store = MarkdownStore(settings.brain_dir)
        self.store.ensure_layout()
        self.search = SearchIndex(self.db)

        self.records = RecordService(self)
        self.goals = GoalService(self)
        self.reminders = ReminderService(self)
        self.reviews = ReviewService(self)
        self.sleep = SleepService(self)
        self.backup = BackupService(self)
        self.push = PushService(self)
        self.engine = AIEngine(self, provider=provider)
        self.classifier = Classifier(self)
        self.planner = Planner(self)

    def close(self) -> None:
        pass


def build_context(settings: Settings, provider: "LLMProvider | None" = None) -> AppContext:
    return AppContext(settings, provider=provider)
