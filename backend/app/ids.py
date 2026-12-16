"""ID helpers – human readable prefixes + random suffix, collision checked by PK."""

from __future__ import annotations

import secrets
from datetime import datetime

_PREFIX = {
    "record": "rec",
    "goal": "goal",
    "reminder": "rem",
    "review": "rev",
    "run": "run",
    "suggestion": "sug",
    "device": "dev",
    "sleep": "slp",
}


def new_id(kind: str, when: datetime | None = None) -> str:
    prefix = _PREFIX.get(kind, kind)
    day = (when or datetime.utcnow()).strftime("%Y%m%d")
    return f"{prefix}_{day}_{secrets.token_hex(4)}"


def content_hash(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()
