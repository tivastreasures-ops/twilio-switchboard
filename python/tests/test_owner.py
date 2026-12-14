"""Production recording, the owner's pages, the spending watch, the website
API and the content pack (same tests as test/owner.test.js)."""

import base64
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone

import pytest

from helpers import FakeCall, app_running, get, pause, post_signed, raw_get
from olympus.cast import CHARACTER_IDS
from olympus.content import DEFAULT_CONTENT_DIR, load_content
from olympus.stories import season_for

OWNER = "+15550004242"


async def short_call(app, frm, wait=0, words="hello"):
    call = FakeCall(app, frm)
    await call.ring()
    await call.connect()
    await call.say(words)
    if wait:
        await pause(wait)
    await post_signed(app, "/action", {"CallSid": call.call_sid})
    await call.hangup()
    return call


async def test_recording_only_calls_from_record_numbers_get_recording_everyone_else_is_never_recorded():
    async with app_running(record_numbers=[OWNER]) as app:
        owner = FakeCall(app, OWNER)
        await owner.ring()
        assert re.search(r'<Start>\s*<Recording [^>]*channels="dual"[^>]*/>\s*</Start>\s*<Connect', owner.twiml)
        assert re.search(r'recordingStatusCallback="http://127\.0\.0\.1:\d+/recording-status"', owner.twiml)
        stranger = FakeCall(app, "+15550007777")
        await stranger.ring()
        assert "Recording" not in stranger.twiml
        assert re.search(r"<ConversationRelay", stranger.twiml)


async def test_recording_the_owners_call_gets_a_transcript_folder_a_strangers_call_leaves_nothing():
    async with app_running(record_numbers=[OWNER]) as app:
        await short_call(app, "+15550007777", words="secret stranger words")
        d = os.path.join(app.data_dir, "production")
        assert not os.path.exists(d) or len(os.listdir(d)) == 0, "stranger's call is not saved"

        call = await short_call(app, OWNER, words="put me through to Medusa")
        [folder] = os.listdir(d)
        assert folder.endswith(f"_{call.call_sid}")
        txt = open(os.path.join(d, folder, "transcript.txt"), encoding="utf-8").read()
        assert re.search(r"\] Caller: put me through to Medusa", txt)
        assert re.search(r"\] Hermes: ", txt)
        meta = json.load(open(os.path.join(d, folder, "call.json"), encoding="utf-8"))
        assert meta["status"] == "ended"
        assert OWNER[2:] not in json.dumps(meta), "the phone number is not written to the folder"
        lines = json.load(open(os.path.join(d, folder, "transcript.json"), encoding="utf-8"))["lines"]
        assert any(l["character"] == "hermes" for l in lines)


async def test_recording_twilios_status_callback_saves_the_audio_with_the_accounts_credentials():
    async with app_running(record_numbers=[OWNER]) as app:
        seen = []

        async def fake_fetch(url, headers):
            seen.append({"url": url, "auth": headers.get("authorization")})
            return 200, b"RIFFfakewav"

        app.production.fetch = fake_fetch
        call = await short_call(app, OWNER)
        status, _ = await post_signed(
            app,
            "/recording-status",
            {
                "CallSid": call.call_sid,
                "AccountSid": "ACtest",
                "RecordingSid": "RE123",
                "RecordingStatus": "completed",
                "RecordingDuration": "12",
                "RecordingChannels": "2",
                "RecordingUrl": "https://api.twilio.com/2010-04-01/Accounts/ACtest/Recordings/RE123",
            },
        )
        assert status == 204
        await pause(100)
        assert len(seen) == 1
        assert seen[0]["url"] == "https://api.twilio.com/2010-04-01/Accounts/ACtest/Recordings/RE123.wav"
        assert seen[0]["auth"] == "Basic " + base64.b64encode(b"ACtest:test-auth-token").decode()
        d = os.path.join(app.data_dir, "production")
        [folder] = os.listdir(d)
        assert open(os.path.join(d, folder, "audio.wav"), encoding="utf-8").read() == "RIFFfakewav"

        # A media address that isn't Twilio's is never fetched.
        await post_signed(app, "/recording-status", {"CallSid": call.call_sid, "AccountSid": "ACtest", "RecordingStatus": "completed", "RecordingUrl": "https://evil.example/x"})
        await pause(50)
        assert len(seen) == 1

        # An unsigned callback is refused.
        bad, _ = await post_signed(app, "/recording-status", {"CallSid": call.call_sid}, bad_signature=True)
        assert bad == 403


async def test_owner_pages_usage_and_production_need_admin_key_and_never_serve_files_outside_the_folder():
    async with app_running(record_numbers=[OWNER], admin_key="k3y") as app:
        await short_call(app, OWNER)
        assert (await get(app, "/usage")).status_code == 404
        assert (await get(app, "/production")).status_code == 404
        assert (await get(app, "/usage?key=wrong")).status_code == 404
        usage = (await get(app, "/usage?key=k3y")).json()
        assert usage["ownerCalls"] == 1, "the owner's call is tracked apart"
        assert usage["calls"] == 0, "and doesn't use up the cap"
        assert (await get(app, "/usage", {"authorization": "Bearer k3y"})).status_code == 200
        assert (await get(app, "/usage", {"authorization": "Bearer nope"})).status_code == 404
        assert usage["costPerMinuteUsd"] == 0.15
        lst = (await get(app, "/production?key=k3y")).json()
        assert len(lst["calls"]) == 1
        folder = lst["calls"][0]["folder"]
        f = await get(app, f"/production/{folder}/transcript.txt?key=k3y")
        assert f.status_code == 200
        assert re.search(r"Caller: hello", f.text)
        assert await raw_get(app, "/production/..%2F..%2Fetc/passwd?key=k3y") == 404
        # Sent as written: a browser or Node would tidy this to /production/ first.
        assert await raw_get(app, f"/production/{folder}/..?key=k3y") == 404
        assert await raw_get(app, "/production/?key=k3y") == 404

        # With no ADMIN_KEY set, the pages don't exist at all.
        async with app_running(admin_key="") as app2:
            assert (await get(app2, "/usage?key=")).status_code == 404


async def test_spending_watch_one_alert_a_month_at_spend_alert_usd_and_an_optional_hard_stop():
    async with app_running(cost_per_minute_usd=1, spend_alert_usd=0.005) as app:
        alerts = []
        app.line.on_spend_alert = alerts.append
        await short_call(app, "+15550000011", wait=700)
        await short_call(app, "+15550000012", wait=700)
        assert len(alerts) == 1
        assert alerts[0]["estimatedUsd"] >= 0.005
        # Alerts don't close the line.
        assert re.search(r"<ConversationRelay", (await FakeCall(app).ring())[1])


async def test_spending_cap_calls_in_progress_hold_their_time_so_the_line_closes_before_the_cap_owner_exempt():
    # $1 a minute, $4 cap, 1-minute calls plus 45 s to say goodbye: two calls at
    # once hold 3.5 minutes, which leaves too little for a third.
    async with app_running(cost_per_minute_usd=1, spend_hard_stop_usd=4, max_call_minutes=1, unlimited_numbers=[OWNER]) as app:
        a = FakeCall(app, "+15550000021")
        await a.ring()
        await a.connect()
        await a.say("hello")
        b = FakeCall(app, "+15550000022")
        await b.ring()
        await b.connect()
        await b.say("hello")
        assert app.line.spend_stopped()
        assert re.search(r"closed for now[\s\S]*<Hangup/>", (await FakeCall(app, "+15550000023").ring())[1])
        assert (await get(app, "/api/availability")).json()["status"] == "closed"
        assert re.search(r"<ConversationRelay", (await FakeCall(app, OWNER).ring())[1])
        await post_signed(app, "/action", {"CallSid": a.call_sid})
        await post_signed(app, "/action", {"CallSid": b.call_sid})
        await a.hangup()
        await b.hangup()
        assert re.search(r"<ConversationRelay", (await FakeCall(app, "+15550000023").ring())[1])


async def test_spending_cap_a_call_that_ends_early_gives_its_held_minutes_back():
    async with app_running(cost_per_minute_usd=1, spend_hard_stop_usd=10, max_call_minutes=5) as app:
        before = app.line.budget_minutes()
        a = FakeCall(app, "+15550000041")
        await a.ring()
        await a.connect()
        await a.say("hello")
        assert app.line.budget_minutes() <= before - 5, "a 5-minute call holds 5 minutes plus goodbye time"
        await post_signed(app, "/action", {"CallSid": a.call_sid})
        await a.hangup()
        assert len(app.line.active) == 0
        assert before - app.line.budget_minutes() < 0.1, "only the seconds actually used stay counted"


async def test_owners_calls_tracked_apart_skip_the_cap_and_the_robocall_gate_and_dont_use_the_cap_up():
    async with app_running(cost_per_minute_usd=1, spend_hard_stop_usd=3, max_call_minutes=1, record_numbers=[OWNER]) as app:
        owner = FakeCall(app, OWNER)
        await owner.ring()
        assert owner.gate is None, "no keypress gate for the owner"
        await owner.connect()
        await owner.say("hello")
        before = app.line.budget_minutes()
        assert before == 3, "the owner's live call holds nothing against the cap"
        await post_signed(app, "/action", {"CallSid": owner.call_sid})
        await owner.hangup()
        spend = app.line.month_spend()
        assert spend["ownerCalls"] == 1
        assert spend["calls"] == 0
        # With OWNER_COUNTS_TOWARD_CAP on, the same call would count.
        app.cfg.owner_counts_toward_cap = True
        assert app.line.month_spend()["calls"] == 1


async def test_robocall_gate_no_keypress_no_ai_a_keypress_connects():
    async with app_running() as app:
        robot = FakeCall(app, "+15550000051")
        await robot.ring(press_key=False)
        assert re.search(r'<Gather input="dtmf" numDigits="1" timeout="8" action="http://127\.0\.0\.1:\d+/voice/gate"', robot.gate)
        assert re.search(r"press any key[\s\S]*</Gather>[\s\S]*<Hangup/>", robot.gate)
        assert "ConversationRelay" not in robot.gate
        assert "ConversationRelay" not in robot.twiml
        assert re.search(r"<Hangup/>", robot.twiml)
        person = FakeCall(app, "+15550000052")
        await person.ring()
        assert person.gate
        assert re.search(r"<ConversationRelay", person.twiml)
        async with app_running(keypress_gate=False) as off:
            direct = FakeCall(off, "+15550000053")
            await direct.ring()
            assert direct.gate is None
            assert re.search(r"<ConversationRelay", direct.twiml)


async def test_spending_cap_a_call_is_cut_short_to_fit_whats_left_under_the_cap():
    # $1 a minute, $2.35 cap: 2.35 minutes minus 0.75 to say goodbye = 1.6.
    async with app_running(cost_per_minute_usd=1, spend_hard_stop_usd=2.35, max_call_minutes=15) as app:
        a = FakeCall(app, "+15550000031")
        await a.ring()
        await a.connect()
        await a.say("hello")
        assert abs(app.line.active[a.call_sid]["allowed"] - 1.6) < 1e-9
        assert re.search(r"closed for now", (await FakeCall(app, "+15550000032").ring())[1])
        await a.hangup()


async def test_spending_cap_a_twilio_usage_trigger_closes_the_line_until_the_owner_reopens_it():
    async with app_running(admin_key="k3y", unlimited_numbers=[OWNER]) as app:
        assert (await post_signed(app, "/usage-trigger", {"UsageCategory": "totalprice"}, bad_signature=True))[0] == 403
        forged = await get(app, "/usage-trigger?token=guess", method="POST", content=b"UsageCategory=totalprice")
        assert forged.status_code == 403
        status, _ = await post_signed(app, "/usage-trigger", {"AccountSid": "ACtest", "UsageCategory": "totalprice", "TriggerValue": "20", "CurrentValue": "20.31"})
        assert status == 204
        assert re.search(r"closed for now", (await FakeCall(app).ring())[1])
        assert re.search(r"<ConversationRelay", (await FakeCall(app, OWNER).ring())[1])
        usage = (await get(app, "/usage?key=k3y")).json()
        assert usage["closedByTwilioTrigger"]["currentValue"] == "20.31"
        assert (await get(app, "/usage/reopen", method="POST")).status_code == 404
        await get(app, "/usage/reopen?key=k3y", method="POST")
        assert re.search(r"<ConversationRelay", (await FakeCall(app).ring())[1])


async def test_website_api_public_cast_without_prompts_or_voices_availability_cors_read_only():
    async with app_running(max_concurrent_calls=1, website_origins=["https://site.example"], line_phone_number="+18885550100") as app:
        r = await get(app, "/api/characters", {"origin": "https://site.example"})
        assert r.status_code == 200
        assert r.headers.get("access-control-allow-origin") == "https://site.example"
        body = r.json()
        ids = [c["id"] for c in body["characters"]]
        assert len(ids) == len(CHARACTER_IDS) - 1, "the hidden character is left out"
        assert "persephone" not in ids
        assert "hermes" in ids and "iris" in ids and "medusa" in ids
        raw = json.dumps(body)
        assert not re.search(r"sheet|voice|-v4|pomegran", raw, re.I), "no prompts, voices or secrets"
        assert (await get(app, "/api/characters/persephone")).status_code == 404
        assert (await get(app, "/api/characters/medusa")).json()["character"]["name"] == "Medusa"

        other = await get(app, "/api/characters", {"origin": "https://other.example"})
        assert other.headers.get("access-control-allow-origin") is None

        a = (await get(app, "/api/availability")).json()
        assert a["status"] == "open"
        assert a["operatorOnDuty"]["id"] == "hermes"
        assert a["phoneNumber"] == "+18885550100"
        season = season_for(datetime.now(timezone.utc), app.cfg.time_zone)
        assert (a.get("season") or {}).get("id") == (season or {}).get("id")

        call = FakeCall(app)
        await call.ring()
        await call.connect()
        a = (await get(app, "/api/availability")).json()
        assert a["status"] == "busy"
        assert call.frm not in json.dumps(a), "no caller numbers"
        await call.hangup()

        post = await get(app, "/api/characters", method="POST")
        assert post.status_code == 405
        pre = await get(app, "/api/availability", {"origin": "https://site.example"}, method="OPTIONS")
        assert pre.status_code == 204


def test_content_pack_the_shipped_pack_loads_and_a_broken_pack_is_refused_with_a_clear_error():
    c = load_content(DEFAULT_CONTENT_DIR)
    assert len(c["ids"]) == 13
    assert len(c["seasons"]) >= 1

    d = tempfile.mkdtemp(prefix="pack-")
    shutil.copytree(DEFAULT_CONTENT_DIR, d, dirs_exist_ok=True)
    cast_file = os.path.join(d, "cast.json")
    cast = json.load(open(cast_file, encoding="utf-8"))
    del cast["characters"]["medusa"]["voice"]
    with open(cast_file, "w", encoding="utf-8") as f:
        json.dump(cast, f)
    with pytest.raises(Exception, match="medusa"):
        load_content(d)

    # A new season is just a new file.
    shutil.copytree(DEFAULT_CONTENT_DIR, d, dirs_exist_ok=True)
    with open(os.path.join(d, "seasons", "spring.json"), "w", encoding="utf-8") as f:
        json.dump({"title": "Spring on Olympus", "from": "03-01", "to": "03-31", "beats": {"medusa": ["Planting snake-friendly herbs."]}}, f)
    with_spring = load_content(d)
    assert any(s["id"] == "spring" and s["title"] == "Spring on Olympus" for s in with_spring["seasons"])
