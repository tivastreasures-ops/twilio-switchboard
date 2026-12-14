"""Running stories: what each character is up to today (see src/stories.js)."""

from __future__ import annotations

from datetime import date as Date, datetime
from zoneinfo import ZoneInfo

from .content import CONTENT

SEASONS = CONTENT["seasons"]
DEFAULT_BEATS = CONTENT["defaultBeats"]


def _local(d: datetime, tz: str) -> datetime:
    return d.astimezone(ZoneInfo(tz))


def _month_day(d: datetime, tz: str) -> str:
    return _local(d, tz).strftime("%m-%d")


def _in_window(md: str, frm: str, to: str) -> bool:
    return (frm <= md <= to) if frm <= to else (md >= frm or md <= to)


def _days_into_season(d: datetime, season: dict, tz: str) -> int:
    local = _local(d, tz)
    y = local.year
    md = local.strftime("%m-%d")
    fm, fd = (int(x) for x in season["from"].split("-"))
    start_year = y - 1 if season["from"] > season["to"] and md <= season["to"] else y
    start = Date(start_year, fm, fd)
    today = Date(y, local.month, local.day)
    return max(0, (today - start).days)


def season_for(d: datetime, tz: str = "America/Los_Angeles"):
    md = _month_day(d, tz)
    return next((s for s in SEASONS if _in_window(md, s["from"], s["to"])), None)


def todays_beats(d: datetime, cast_ids, tz: str = "America/Los_Angeles") -> dict:
    season = season_for(d, tz)
    day = _days_into_season(d, season, tz) if season else 0
    out = {}
    for id in cast_ids:
        lst = (season and (season.get("beats") or {}).get(id)) or DEFAULT_BEATS.get(id) or [CONTENT["ordinaryDayBeat"]]
        out[id] = lst[min(day, len(lst) - 1)]
    return {"season": season["title"] if season else CONTENT["ordinaryWeekTitle"], "beats": out}
