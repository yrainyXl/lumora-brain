"""Time helpers.  Everything is stored as UTC ISO-8601, rendered in Asia/Shanghai."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc


def now_utc() -> datetime:
    return datetime.now(tz=UTC)


def iso(dt: datetime) -> str:
    """Serialise a datetime as UTC with a ``Z`` suffix (second precision)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def local_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception:  # pragma: no cover - bad config fallback
        return ZoneInfo("Asia/Shanghai")


def to_local(dt: datetime | None, tz_name: str = "Asia/Shanghai") -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(local_zone(tz_name))


def today_local(tz_name: str = "Asia/Shanghai") -> date:
    return now_utc().astimezone(local_zone(tz_name)).date()


def day_bounds_utc(day: date, tz_name: str = "Asia/Shanghai") -> tuple[datetime, datetime]:
    tz = local_zone(tz_name)
    start = datetime(day.year, day.month, day.day, tzinfo=tz)
    return start.astimezone(UTC), (start + timedelta(days=1)).astimezone(UTC)


def days_between(earlier: str | None, later: datetime | None = None) -> int | None:
    dt = parse_iso(earlier)
    if dt is None:
        return None
    later = later or now_utc()
    return max(0, (later - dt).days)


def human_duration_cn(seconds: float) -> str:
    if seconds < 90:
        return f"{int(seconds)} 秒"
    if seconds < 3600:
        return f"{int(seconds / 60)} 分钟"
    if seconds < 86400:
        return f"{seconds / 3600:.1f} 小时"
    return f"{seconds / 86400:.1f} 天"
