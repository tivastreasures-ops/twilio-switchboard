"""Whole calls over a real WebSocket, with a fake Twilio and the scripted brain
(same tests as test/calls.test.js)."""

import asyncio
import json
import re

import httpx

from helpers import FakeCall, app_running, post_signed, read_json, voice_configs
from olympus.cast import CAST


async def test_a_call_operator_answers_transfer_switches_voice_new_character_greets_goodbye_ends_the_call():
    async with app_running() as app:
        call = FakeCall(app)
        status, text = await call.ring()
        assert status == 200
        assert re.search(r"<ConversationRelay", text)
        await call.connect()

        _, lines = await call.say("hi, put me through to Hercules please", 2)
        assert re.search(r"Putting you through to Heracles", lines[0])
        assert re.search(r"^Heracles speaking", lines[1])
        assert voice_configs(call) == [CAST["heracles"]["voice"]]
        assert any(m["type"] == "play" and m["source"].endswith("/sounds/transfer.wav") for m in call.received)

        _, lines = await call.say("ok bye!")
        assert re.search(r"Goodbye from Heracles", lines[0])
        end = await call.wait_for(lambda: next((m for m in call.received if m["type"] == "end"), None), 4000, "end")
        assert json.loads(end["handoffData"])["reason"] == "caller_goodbye"

        # Twilio then calls the action URL; we answer with Hangup.
        _, action = await post_signed(app, "/action", {"CallSid": call.call_sid, "AccountSid": "ACtest"})
        assert re.search(r"<Hangup/>", action)
        assert len(app.line.active) == 0
        await call.hangup()


async def test_keypad_6293_goes_straight_to_ariadne_0_back_to_the_operator():
    async with app_running() as app:
        call = FakeCall(app)
        await call.ring()
        await call.connect()
        m = call.mark()
        await call.press("6293")
        assert re.search(r"^Ariadne speaking", await call.line(m))
        assert voice_configs(call) == [CAST["ariadne"]["voice"]]
        m = call.mark()
        await call.press("0")
        assert re.search(r"^Hermes speaking", await call.line(m))
        assert voice_configs(call) == [CAST["ariadne"]["voice"], CAST["hermes"]["voice"]]
        saved = read_json(app, "callers.json")
        assert "labyrinth code" in list(saved.values())[0]["found"]
        await call.hangup()


async def test_persephones_line_stays_locked_until_the_caller_says_pomegranate():
    # A brain that always tries to put the caller through to Persephone.
    seen = []

    class Brain:
        async def turn(self, system, messages, tools=None, signal=None):
            seen.append(messages[-1])
            last = [x for x in messages if x["role"] == "user"][-1]
            results = [b for b in last["content"] if b.get("type") == "tool_result"]
            if results:
                yield {"type": "text", "text": "Hmm. "}
                yield {"type": "done", "content": [{"type": "text", "text": "Hmm. "}], "stopReason": "end_turn"}
                return
            tu = {"type": "tool_use", "id": f"toolu_{len(seen)}", "name": "transfer_to", "input": {"character": "persephone"}}
            yield {"type": "text", "text": "Let me try. "}
            yield {"type": "tool", "id": tu["id"], "name": tu["name"], "input": tu["input"]}
            yield {"type": "done", "content": [{"type": "text", "text": "Let me try. "}, tu], "stopReason": "tool_use"}

    async with app_running(brain_instance=Brain()) as app:
        call = FakeCall(app)
        await call.ring()
        await call.connect()
        await call.say("Persephone please")
        await call.say("hello?")
        assert voice_configs(call) == [], "no transfer without the word"
        session = list(app.sessions.values())[0]
        refused = next(
            b for x in session.messages for b in (x["content"] if isinstance(x["content"], list) else []) if b.get("type") == "tool_result"
        )
        assert re.search(r"needs the secret word", refused["content"])

        await call.say("pomegranate")
        await call.wait_for(lambda: len(voice_configs(call)) == 1, 3000, "Persephone voice")
        assert voice_configs(call) == [CAST["persephone"]["voice"]]
        await call.hangup()


async def test_caller_memory_remembers_a_first_name_welcomes_them_back_and_forget_me_deletes_it():
    async with app_running() as app:
        a = FakeCall(app, "+15550009999")
        await a.ring()
        assert re.search(r"heads up", a.twiml)  # first-time greeting
        await a.connect()
        await a.say("my name is Zoe")
        saved = read_json(app, "callers.json")
        rec = list(saved.values())[0]
        assert rec["notes"] == ["Caller's first name is zoe"]
        assert "5550009999" not in json.dumps(saved), "phone number is never stored"
        await a.hangup()

        b = FakeCall(app, "+15550009999")
        await b.ring()
        assert re.search(r"look who&#?\w*;?s back|look who's back", b.twiml)
        await b.connect()
        await b.say("forget me")
        saved = read_json(app, "callers.json")
        assert saved == {}
        await b.hangup()


async def test_caps_busy_when_lines_are_full_closed_when_todays_time_is_used_owners_number_skips_both():
    async with app_running(max_concurrent_calls=1, unlimited_numbers=["+15550000001"]) as app:
        first = FakeCall(app)
        await first.ring()
        await first.connect()
        await first.say("hello")
        second = FakeCall(app, "+15550000002")
        assert re.search(r"lines are busy[\s\S]*<Hangup/>", (await second.ring())[1])
        owner = FakeCall(app, "+15550000001")
        assert re.search(r"<ConversationRelay", (await owner.ring())[1])
        await first.hangup()

    # A daily caller limit (off on the judges' line) ends the day for that caller.
    async with app_running(caller_daily_minutes=0.005) as app2:
        c1 = FakeCall(app2, "+15550000003")
        await c1.ring()
        await c1.connect()
        await c1.say("hello")
        await asyncio.sleep(0.7)
        await post_signed(app2, "/action", {"CallSid": c1.call_sid})
        await c1.hangup()
        assert re.search(r"used up today's time", (await FakeCall(app2, "+15550000003").ring())[1])

    # With every daily cap at 0 (the judges' default) the line stays open.
    async with app_running(caller_daily_minutes=0, line_daily_minutes=0) as app3:
        assert re.search(r"<ConversationRelay", (await FakeCall(app3).ring())[1])


async def test_security_a_bad_webhook_signature_gets_403_a_relay_connection_without_our_token_is_dropped():
    async with app_running() as app:
        status, _ = await post_signed(app, "/voice", {"CallSid": "CAx", "From": "+1555"}, bad_signature=True)
        assert status == 403
        call = FakeCall(app)
        await call.ring()
        await call.connect(token="wrong")
        await call.wait_for(lambda: call.closed, 2000, "socket close")
        assert len(app.sessions) == 0


async def test_errors_a_failing_brain_gets_an_in_character_line_and_after_three_failures_the_call_ends_politely():
    async with app_running() as app:
        call = FakeCall(app)
        await call.ring()
        await call.connect()
        _, lines = await call.say("[mock-fail] hello")
        assert re.search(r"wings got tangled", lines[0])
        await call.say("[mock-fail] again")
        _, lines = await call.say("[mock-fail] once more")
        assert re.search(r"stormy day", lines[0])
        await call.wait_for(lambda: next((m for m in call.received if m["type"] == "end"), None), 3000, "end")
        await call.hangup()


async def test_silence_one_nudge_then_goodbye_and_hang_up():
    async with app_running(silence_nudge_seconds=0.2, silence_hangup_seconds=0.2) as app:
        call = FakeCall(app)
        await call.ring()
        await call.connect()
        end = await call.wait_for(lambda: next((m for m in call.received if m["type"] == "end"), None), 6000, "end")
        assert len(call.lines()) >= 1, "said something before hanging up"
        assert json.loads(end["handoffData"])["reason"] in ("silence", "caller_goodbye")
        await call.hangup()


async def test_time_limit_the_character_is_told_to_wrap_up_then_the_call_ends():
    async with app_running(max_call_minutes=0.01, min_time_up_ms=300, hard_stop_grace_ms=2000) as app:
        call = FakeCall(app)
        await call.ring()
        await call.connect()
        end = await call.wait_for(lambda: next((m for m in call.received if m["type"] == "end"), None), 5000, "end")
        assert json.loads(end["handoffData"])["reason"] in ("caller_goodbye", "time_up")
        used = read_json(app, "usage.json")
        assert list(used["days"].values())[0]["line"] > 0, "minutes counted"
        await call.hangup()


async def test_live_transcript_page_shows_showcase_calls_only():
    async with app_running(showcase_numbers=["+15557770000"], showcase_key="k") as app:
        base = app.cfg.public_base_url
        async with httpx.AsyncClient() as client:
            assert (await client.get(base + "/live?key=wrong")).status_code == 404
            assert re.search(r"OLYMPUS SWITCHBOARD", (await client.get(base + "/live?key=k")).text)

        events = []

        async def listen():
            async with httpx.AsyncClient(timeout=None) as client:
                async with client.stream("GET", base + "/live/events?key=k") as res:
                    async for chunk in res.aiter_text():
                        events.append(chunk)

        listener = asyncio.ensure_future(listen())
        await asyncio.sleep(0.1)

        other = FakeCall(app, "+15551110000")
        await other.ring()
        await other.connect()
        await other.say("secret stuff from a stranger")
        await other.hangup()

        star = FakeCall(app, "+15557770000")
        await star.ring()
        await star.connect()
        await star.say("hello from the showcase phone")
        await asyncio.sleep(0.1)
        everything = "".join(events)
        assert re.search(r"hello from the showcase phone", everything)
        assert not re.search(r"secret stuff", everything)
        await star.hangup()
        listener.cancel()
