"""The switchboard directory: who a caller can be put through to when they
don't know who to ask for (see src/directory.js)."""

from __future__ import annotations

import math
import random as _random
import re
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


def easy_name(id: str) -> str | None:
    """The nickname the line tells callers about (the first in nicknames)."""
    names = CAST[id].get("nicknames") or []
    return names[0] if names else None


def callable_ids() -> list[str]:
    """Who a caller can ask for by name: the directory plus the operators."""
    return [id for id in CHARACTER_IDS if CAST[id].get("operator") or id in directory_ids()]


def _norm(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", str(text).lower().replace("'", "").replace("\u2019", "")).strip() + " "


def find_named(text: str, ids=None) -> list[tuple[str, str]]:
    """Characters the caller asked for by nickname, as (id, the nickname heard),
    in the order they were said. Whole words only, any case, so "Ace" matches
    "put me through to ace" but not "place"."""
    said = _norm(text)
    hits = []
    for id in ids if ids is not None else callable_ids():
        for nick in CAST[id].get("nicknames") or []:
            pos = said.find(_norm(nick))
            if pos >= 0:
                hits.append((pos, id, nick))
                break
    return [(id, nick) for _, id, nick in sorted(hits)]


def nickname_notes(text: str, active: str | None = None) -> list[str]:
    """Phone-system notes for the AI when the caller used a nickname, so the
    right character is put through even if the real name wasn't said."""
    notes = []
    said = _norm(text)
    for id, nick in find_named(text):
        if id == active or _norm(CAST[id]["name"]) in said:
            continue
        notes.append(f'[Nickname note: "{nick}" is the nickname for {CAST[id]["name"]} (id: {id}).]')
    return notes


def directory_text() -> str:
    lines = []
    for id in directory_ids():
        c = CAST[id]
        about = f"call about {c['callAbout']}" if c.get("callAbout") else c.get("tagline") or ""
        nick = easy_name(id)
        lines.append(f"- {c['name']} (id: {id}, {c.get('kind')}): {about}." + (f' Nickname: "{nick}".' if nick else ""))
    return "\n".join(lines)
