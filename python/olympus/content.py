"""Loads the line's "content pack": the cast, storylines, secrets and shared
news events. Same files as the Node version (../content/<pack>/), so both
versions always speak the same lines. CONTENT_DIR picks the pack.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONTENT_DIR = str(ROOT / "content" / "olympus")

_MISSING = object()


def _read_json(file: Path, fallback=_MISSING):
    if not file.exists():
        if fallback is not _MISSING:
            return fallback
        raise ValueError(f"content: missing {file}")
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        raise ValueError(f"content: {file} is not valid JSON ({err})") from None


def load_content(dir: str | None = None) -> dict:
    dir = dir or os.environ.get("CONTENT_DIR") or DEFAULT_CONTENT_DIR
    d = Path(dir)
    cast_file = _read_json(d / "cast.json")
    characters = cast_file.get("characters") or {}
    ids = list(characters.keys())
    seasons_dir = d / "seasons"
    seasons = []
    if seasons_dir.exists():
        for f in sorted(p.name for p in seasons_dir.iterdir() if p.name.endswith(".json")):
            s = {"id": f[: -len(".json")], **_read_json(seasons_dir / f)}
            if s.get("enabled") is not False:
                seasons.append(s)
    secrets = {"spoken": [], "keypad": [], "hidden": {}, "promptRules": [], "speechHints": []}
    secrets.update(_read_json(d / "secrets.json", {}))
    content = {
        "dir": dir,
        "title": cast_file.get("title") or "Switchboard",
        "showIntro": cast_file.get("showIntro") or "You are the cast of a comedy phone line.",
        "sharedTone": cast_file.get("sharedTone") or "",
        "safetyRules": cast_file.get("safetyRules") or [],
        "bulletinName": cast_file.get("bulletinName") or "bulletin",
        "defaultVoice": cast_file.get("defaultVoice"),
        "defaultFallbackLine": cast_file.get("defaultFallbackLine") or "Sorry, the line just crackled. Could you say that again?",
        "giveUpLine": cast_file.get("giveUpLine") or "The line is having a stormy day. Please call back a little later. Goodbye for now!",
        "timeUpLine": cast_file.get("timeUpLine") or "That's all the time we have for this call. Call back soon. Goodbye!",
        "ordinaryWeekTitle": cast_file.get("ordinaryWeekTitle") or "An ordinary week",
        "ordinaryDayBeat": cast_file.get("ordinaryDayBeat") or "Having an ordinary day.",
        "operators": cast_file.get("operators") or {},
        "characters": characters,
        "ids": ids,
        "seasons": seasons,
        "defaultBeats": _read_json(d / "default-beats.json", {}),
        "events": _read_json(d / "events.json", {}),
        "secrets": secrets,
    }
    validate(content)
    return content


def validate(c: dict) -> None:
    """Fails fast at startup with a clear message."""
    problems = []
    if not c["ids"]:
        problems.append("cast.json has no characters")
    if not c["defaultVoice"]:
        problems.append("cast.json needs defaultVoice")
    for id, ch in c["characters"].items():
        if not re.fullmatch(r"[a-z][a-z0-9_]*", id):
            problems.append(f'character id "{id}" must be lowercase letters, digits or _')
        for k in ("name", "voice", "sheet"):
            if not ch.get(k):
                problems.append(f"character {id} needs {k}")
        if not isinstance(ch.get("aka"), list) or not ch.get("aka"):
            problems.append(f"character {id} needs aka (names callers might say)")
        if "nicknames" in ch and (not isinstance(ch["nicknames"], list) or any(not isinstance(n, str) or not n.strip() for n in ch["nicknames"])):
            problems.append(f"character {id}: nicknames must be a list of names, the easy one to say first")
        if "callAbout" in ch and not isinstance(ch["callAbout"], str):
            problems.append(f"character {id}: callAbout must be text")
        if "topics" in ch and (not isinstance(ch["topics"], list) or any(not isinstance(t, str) or not t for t in ch["topics"])):
            problems.append(f"character {id}: topics must be a list of words")
    day = c["operators"].get("day")
    night = c["operators"].get("night")
    if day not in c["characters"]:
        problems.append(f'operators.day "{day}" is not a character')
    if night and night not in c["characters"]:
        problems.append(f'operators.night "{night}" is not a character')
    for op in [x for x in (day, night) if x]:
        if op in c["characters"] and not (c["characters"][op].get("welcome") or {}).get("first"):
            problems.append(f"operator {op} needs welcome.first")
    for s in c["seasons"]:
        if not re.fullmatch(r"\d{2}-\d{2}", s.get("from") or "") or not re.fullmatch(r"\d{2}-\d{2}", s.get("to") or ""):
            problems.append(f'season {s["id"]} needs from/to like "12-01"')
        for id in (s.get("beats") or {}):
            if id not in c["characters"]:
                problems.append(f'season {s["id"]} has beats for unknown character "{id}"')
    secret_ids = {s["id"] for s in c["secrets"]["spoken"]}
    for s in c["secrets"]["spoken"]:
        try:
            re.compile(s["pattern"], re.I)
        except (re.error, KeyError, TypeError):
            problems.append(f"secret {s.get('id')} has a bad pattern")
    for k in c["secrets"]["keypad"]:
        if not re.fullmatch(r"[0-9*#]{2,8}", k.get("code") or ""):
            problems.append(f"keypad code {k.get('id')} must be 2 to 8 keypad digits")
        if k.get("code") == "0":
            problems.append("keypad code 0 is reserved for the operator")
        if k.get("transferTo") not in c["characters"]:
            problems.append(f'keypad code {k.get("id")} goes to unknown character "{k.get("transferTo")}"')
    for id, h in c["secrets"]["hidden"].items():
        if id not in c["characters"]:
            problems.append(f'hidden character "{id}" is not in the cast')
        if h.get("unlockedBy") not in secret_ids:
            problems.append(f'hidden character {id} is unlocked by unknown secret "{h.get("unlockedBy")}"')
        if h.get("foundEvent") and h["foundEvent"] not in c["events"]:
            problems.append(f'hidden character {id} logs unknown event "{h["foundEvent"]}"')
    if problems:
        raise ValueError(f"content pack {c['dir']} has problems:\n- " + "\n- ".join(problems))


CONTENT = load_content()
