"""Easy nicknames for the cast: callers who can't say the Greek names can ask
for Herc, Sunny, Ace and the rest."""

import re
from datetime import datetime, timezone

from helpers import FakeCall, app_running, voice_configs

from olympus.cast import CAST, CHARACTER_IDS
from olympus.directory import callable_ids, directory_ids, directory_text, easy_name, find_named, nickname_notes
from olympus.prompt import call_context, static_system_prompt
from olympus.public_api import public_character
from olympus.twilio import HINTS, welcome_line


def utc(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def test_every_callable_character_has_a_distinct_easy_nickname():
    names = {}
    for id in callable_ids():
        nick = easy_name(id)
        assert nick, f"{id} has a nickname"
        assert len(nick) <= 8, f"{id}'s nickname {nick} is short"
        assert nick.lower() not in names, f"{nick} is used twice"
        names[nick.lower()] = id
    assert names["herc"] == "heracles" and names["sunny"] == "phaethon" and names["ace"] == "achilles"


def test_find_named_matches_whole_words_any_case_in_the_order_said():
    assert find_named("Can I talk to SUNNY please?") == [("phaethon", "Sunny")]
    assert find_named("put me through to herc") == [("heracles", "Herc")]
    assert find_named("I want Ace, no wait, Ari") == [("achilles", "Ace"), ("ariadne", "Ari")]
    assert find_named("cee cee please") == [("circe", "Cee Cee")]
    assert find_named("I'd like Maddie") == [("medusa", "Maddie")]
    # Not inside other words
    assert find_named("what a place, I need tea and a dose of various things") == []
    assert find_named("it's not a sunnyside egg") == []


def test_secret_line_has_no_nickname_shortcut():
    assert "persephone" not in directory_ids()
    assert find_named("can I talk to Percy") == []


def test_nickname_notes_name_the_character_unless_the_real_name_was_said_or_already_on_the_line():
    assert nickname_notes("Sunny please", active="hermes") == ['[Nickname note: "Sunny" is the nickname for Phaethon (id: phaethon).]']
    assert nickname_notes("Phaethon, the one called Sunny", active="hermes") == []
    assert nickname_notes("hi Sunny!", active="phaethon") == []


def test_greetings_menu_directory_and_prompt_mention_the_nicknames():
    for op in ("hermes", "iris"):
        assert re.search(r"Nicknames (work too|are fine), like Herc, Ace or Sunny\.", welcome_line(op, False))
        assert re.search(r"Nicknames (work too|are fine)", welcome_line(op, True))
    assert re.search(r'Phaethon \(id: phaethon, [^)]*\): call about .*\. Nickname: "Sunny"\.', directory_text())
    p = static_system_prompt(False)
    assert "# Nicknames" in p
    assert re.search(r'### Heracles \(id: heracles\), nickname "Herc"', p)
    ctx = call_context(utc("2026-12-14T20:00:00Z"), "America/Los_Angeles", "hermes", None, [], "hi", CHARACTER_IDS)
    assert re.search(r"Say the menu with nicknames: \w+ \(\w+\), \w+ \(\w+\), \w+ \(\w+\)\.", ctx)
    for nick in ("Herc", "Sunny", "Ace", "Cece"):
        assert nick in HINTS.split(",")
    assert public_character("phaethon")["nickname"] == "Sunny"


async def test_call_asking_by_nickname_puts_the_caller_through():
    async with app_running() as app:
        call = FakeCall(app)
        await call.ring()
        await call.connect()
        _, lines = await call.say("um, can I talk to Sunny?", 2)
        assert re.search(r"^Phaethon", lines[1])
        assert voice_configs(call) == [CAST["phaethon"]["voice"]]
        _, lines = await call.say("actually can I get Ace instead", 2)
        assert re.search(r"^Achilles", lines[1])
        assert voice_configs(call) == [CAST["phaethon"]["voice"], CAST["achilles"]["voice"]]
        await call.hangup()
