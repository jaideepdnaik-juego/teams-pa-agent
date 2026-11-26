"""Conversions between the naive-UTC datetimes stored in the database and local (settings.tz) time."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo


def to_local(naive_utc: datetime, tz: ZoneInfo) -> datetime:
    """Naive UTC (as stored) -> aware local time."""
    return naive_utc.replace(tzinfo=UTC).astimezone(tz)


def to_naive_utc(dt: datetime, tz: ZoneInfo) -> datetime:
    """Aware datetime, or naive *local* time in `tz`, -> naive UTC for storage."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(UTC).replace(tzinfo=None)


def aware_to_naive_utc(dt: datetime | None) -> datetime | None:
    """An aware timestamp (e.g. activity.timestamp) -> naive UTC. Naive input is assumed to be UTC already."""
    if dt is None:
        return None
    return dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo else dt


def fmt_local(naive_utc: datetime, tz: ZoneInfo, now_utc: datetime | None = None) -> str:
    """Human-friendly local time: 'today 5:00 PM', 'tomorrow 11:00 AM', 'Mon 30 Nov 6:30 PM'."""
    local = to_local(naive_utc, tz)
    clock = local.strftime("%I:%M %p").lstrip("0")
    if now_utc is not None:
        days = (local.date() - to_local(now_utc, tz).date()).days
        if days == 0:
            return f"today {clock}"
        if days == 1:
            return f"tomorrow {clock}"
        if days == -1:
            return f"yesterday {clock}"
    return f"{local.strftime('%a')} {local.day} {local.strftime('%b')} {clock}"
