"""The switchboard directory: who a caller can be put through to when they
don't know who to ask for (see src/directory.js)."""

from __future__ import annotations

import math
import random as _random
from datetime import date as Date, datetime, timezone
from zoneinfo import ZoneInfo

from .cast import CAST, CHARACTER_IDS
from .content import CONTENT

SURPRISE = "surprise"


def directory_ids() -> list[str]:
    hidden = set((CONTENT["secrets"].get("hidden") or {}).keys())
    return [id for id in CHARACTER_IDS if not CAST[id].get("operator") and id not in hidden and not CAST[id].get("silent")]


def _day_number(d: datetime, tz: str) -> int:
    local = d.astimezone(ZoneInfo(tz)).date()
    return (local - Date(1970, 1, 1)).days


def menu_for(date: datetime | None = None, tz: str = "America/Los_Angeles", met=(), size: int = 3) -> list[str]:
    """A short menu for a caller who still can't decide: a different set each
    day, preferring people the caller hasn't met yet."""
    date = date or datetime.now(timezone.utc)
    ids = directory_ids()
    if not ids:
        return []
    start = _day_number(date, tz) % len(ids)
    rotated = ids[start:] + ids[:start]
    seen = set(met or [])
    ordered = [i for i in rotated if i not in seen] + [i for i in rotated if i in seen]
    return ordered[: min(size, len(ordered))]


def surprise_pick(active=None, met=(), random=None):
    """"Surprise me": a random character from the directory, never the one the
    caller is talking to, preferring someone they haven't met."""
    random = random or _random.random
    ids = [i for i in directory_ids() if i != active]
    if not ids:
        return None
    seen = set(met or [])
    fresh = [i for i in ids if i not in seen]
    pool = fresh or ids
    return pool[min(len(pool) - 1, math.floor(random() * len(pool)))]


def directory_text() -> str:
    lines = []
    for id in directory_ids():
        c = CAST[id]
        about = f"call about {c['callAbout']}" if c.get("callAbout") else c.get("tagline") or ""
        lines.append(f"- {c['name']} (id: {id}, {c.get('kind')}): {about}.")
    return "\n".join(lines)
