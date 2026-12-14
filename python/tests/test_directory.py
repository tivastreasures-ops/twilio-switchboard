"""Callers who don't know who to ask for: one question, a match, a menu, or a
surprise pick (same tests as test/directory.test.js)."""

import re
from datetime import datetime, timezone

from helpers import FakeCall, app_running, get, voice_configs
from olympus.cast import CAST, CHARACTER_IDS
from olympus.directory import SURPRISE, directory_ids, directory_text, menu_for, surprise_pick
from olympus.prompt import call_context, static_system_prompt, tools
from olympus.public_api import availability


def utc(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def test_directory_the_10_callable_characters_no_operators_no_secret_line_no_hera():
    ids = directory_ids()
    assert len(CHARACTER_IDS) == 13, "all 13 characters are still in the cast"
    assert sorted(ids) == sorted(["achilles", "ariadne", "circe", "demeter", "helen", "heracles", "medusa", "phaethon", "theseus", "thetis"])
    for id in ids:
        assert CAST[id].get("callAbout"), f"{id} has callAbout"
    text = directory_text()
    assert not re.search(r"Persephone|Hermes|Iris|Hera\b", text)
    assert re.search(r"Medusa \(id: medusa, gorgon\): call about advice", text)


def test_menu_three_names_changes_by_day_prefers_people_the_caller_hasnt_met():
    d1 = utc("2026-12-14T20:00:00Z")
    d2 = utc("2026-12-15T20:00:00Z")
    m1 = menu_for(date=d1)
    assert len(m1) == 3
    assert menu_for(date=d2) != m1
    for id in m1:
        assert id in directory_ids()
    met = menu_for(date=d1, met=m1)
    assert len([id for id in met if id in m1]) == 0


def test_surprise_pick_never_the_current_character_or_the_secret_line_prefers_new_faces():
    for i in range(50):
        pick = surprise_pick(active="medusa", random=lambda i=i: i / 50)
        assert pick in directory_ids()
        assert pick != "medusa"
    all_ids = directory_ids()
    met = [id for id in all_ids if id != "circe"]
    assert surprise_pick(active="hermes", met=met, random=lambda: 0.99) == "circe"


def test_prompt_the_operator_asks_one_question_then_the_menu_surprise_only_when_asked():
    p = static_system_prompt(False)
    assert re.search(r"What are you calling about today\?", p)
    assert re.search(r"Surprise me is one choice on the menu, never the default", p)
    assert re.search(r"Hera never comes to the phone and is never offered", p)
    assert re.search(r"# The switchboard directory", p)
    ctx = call_context(utc("2026-12-14T20:00:00Z"), "America/Los_Angeles", "hermes", None, [], "hi", CHARACTER_IDS)
    assert re.search(r"Menu if they can't decide: \w+, \w+, \w+, or surprise me\.", ctx)
    transfer = next(t for t in tools() if t["name"] == "transfer_to")
    assert SURPRISE in transfer["input_schema"]["properties"]["character"]["enum"]


async def test_call_unsure_caller_gets_one_question_a_topic_puts_them_through_to_the_right_character():
    async with app_running() as app:
        call = FakeCall(app)
        await call.ring()
        await call.connect()
        _, lines = await call.say("hmm, I don't know who to call")
        assert lines[0] == "What are you calling about today?"
        _, lines = await call.say("I had a really bad day", 2)
        assert re.search(r"job for Medusa", lines[0])
        assert re.search(r"^Medusa", lines[1])
        assert voice_configs(call) == [CAST["medusa"]["voice"]]
        await call.hangup()


async def test_call_still_unsure_gets_the_menu_and_surprise_me_connects_someone_new():
    async with app_running(random=lambda: 0) as app:
        call = FakeCall(app)
        await call.ring()
        await call.connect()
        await call.say("not sure")
        _, lines = await call.say("no idea really")
        assert re.search(r"^No problem\. Today you could try \w+, \w+, \w+, or surprise me\.", lines[0])
        _, lines = await call.say("surprise me", 2)
        assert re.search(r"mystery call", lines[0])
        pick = directory_ids()[0]
        assert re.search("^" + CAST[pick]["name"], lines[1])
        assert voice_configs(call) == [CAST[pick]["voice"]]
        await call.hangup()


async def test_website_api_characters_carry_callabout():
    async with app_running() as app:
        body = (await get(app, "/api/characters/medusa")).json()
        assert re.search(r"advice", body["character"]["callAbout"])
        assert availability(app.cfg, app.line, datetime.now(timezone.utc))
