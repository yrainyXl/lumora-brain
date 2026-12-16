"""A fixed clock for the backend.

Backend modules import ``now_utc`` by name, so the clock replaces that name in
every loaded ``app`` module (and in ``app.timeutil`` itself, which other time
helpers call).  Modules imported later are covered because every ``set`` call
patches again.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

import app.timeutil as timeutil

ORIGINAL = timeutil.now_utc


class FixedClock:
    def __init__(self, start: datetime):
        self.now = start.astimezone(timezone.utc)
        self._patched: list[object] = []

    def __call__(self) -> datetime:
        return self.now

    def set(self, moment: datetime) -> None:
        moment = moment.astimezone(timezone.utc)
        if moment < self.now:
            raise ValueError(f"clock cannot go back: {moment} < {self.now}")
        self.now = moment
        self._patch()

    def _patch(self) -> None:
        for name, module in list(sys.modules.items()):
            if name != "app" and not name.startswith("app."):
                continue
            if getattr(module, "now_utc", None) in (ORIGINAL, self) and module not in self._patched:
                setattr(module, "now_utc", self)
                self._patched.append(module)

    def install(self) -> "FixedClock":
        self._patch()
        return self

    def uninstall(self) -> None:
        for module in self._patched:
            setattr(module, "now_utc", ORIGINAL)
        self._patched.clear()

    def __enter__(self) -> "FixedClock":
        return self.install()

    def __exit__(self, *exc) -> None:
        self.uninstall()
