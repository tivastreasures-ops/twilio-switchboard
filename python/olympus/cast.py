"""The cast of the line, read from the content pack."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from .content import CONTENT

DEFAULT_VOICE = CONTENT["defaultVoice"]
CAST: dict = CONTENT["characters"]
CHARACTER_IDS: list[str] = CONTENT["ids"]


def operator_for(date: datetime, tz: str = "America/Los_Angeles") -> str:
    """Day operator or night operator (line time zone)."""
    ops = CONTENT["operators"]
    day, night = ops.get("day"), ops.get("night")
    starts, ends = ops.get("nightStartsHour", 22), ops.get("nightEndsHour", 6)
    if not night:
        return day
    hour = date.astimezone(ZoneInfo(tz)).hour
    is_night = (hour >= starts or hour < ends) if starts > ends else (starts <= hour < ends)
    return night if is_night else day


def day_operator() -> str:
    return CONTENT["operators"]["day"]
