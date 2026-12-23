"""Same tests as test/unit.test.js."""

import re
import struct
from datetime import datetime, timezone

from olympus.cast import CAST, CHARACTER_IDS, operator_for
from olympus.prompt import static_system_prompt, tools, valid_tool_input
from olympus.sounds import transfer_wav
from olympus.speech import SpeechFilter
from olympus.stories import season_for, todays_beats
from olympus.twilio import closed_twiml, connect_twiml, expected_signature, valid_signature, welcome_line


def utc(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def test_webhook_signature_accepts_a_correct_one_rejects_tampering():
    params = {"CallSid": "CA1", "From": "+15551112222", "To": "+15553334444"}
    sig = expected_signature("tok", "https://x.test/voice", params)
    assert valid_signature("tok", "https://x.test/voice", params, sig)
    assert not valid_signature("tok", "https://x.test/voice", {**params, "From": "+1999"}, sig)
    assert not valid_signature("other", "https://x.test/voice", params, sig)
    assert not valid_signature("tok", "https://x.test/voice", params, None)


def test_twiml_connects_to_conversation_relay_with_elevenlabs_and_escapes_text():
    xml = connect_twiml("wss://h/relay", "https://h/action", "hermes", 'Hi "there" & <you>', "abc")
    assert re.search(r'<ConversationRelay url="wss://h/relay"', xml)
    assert re.search(r'ttsProvider="ElevenLabs"', xml)
    assert f'voice="{CAST["hermes"]["voice"]}"' in xml
    assert re.search(r'welcomeGreeting="Hi &quot;there&quot; &amp; &lt;you&gt;"', xml)
    assert re.search(r'<Parameter name="callToken" value="abc"/>', xml)
    assert re.search(r"<Hangup/>", closed_twiml("busy"))


def test_every_greeting_says_the_line_is_ai():
    for operator_id in ("hermes", "iris"):
        for returning in (True, False):
            assert re.search(r"\bAI\b", welcome_line(operator_id, returning))


def test_speech_filter_drops_stage_directions_brackets_markdown_and_emoji_even_split_across_pieces():
    f = SpeechFilter()
    out = "".join(f.push(p) for p in ["  *adjusts wings* Hel", "lo [la", "ughs] there 🎉 **friend**", " # done_"])
    assert out == "Hello  there  friend  done"
    tags = SpeechFilter(allow_tags=True)
    assert tags.push("[laughs] hi") == "[laughs] hi"


def test_stories_holiday_season_in_december_advancing_day_by_day():
    d1 = utc("2026-12-02T20:00:00Z")
    d2 = utc("2026-12-03T20:00:00Z")
    assert re.search(r"holiday", season_for(d1)["title"], re.I)
    a = todays_beats(d1, CHARACTER_IDS)
    b = todays_beats(d2, CHARACTER_IDS)
    for id in CHARACTER_IDS:
        assert a["beats"].get(id), f"beat for {id}"
    assert a["beats"] != b["beats"]
    # Wraps across New Year: Jan 3 still holidays
    assert re.search(r"holiday", season_for(utc("2027-01-03T20:00:00Z"))["title"], re.I)
    assert todays_beats(utc("2027-01-03T20:00:00Z"), CHARACTER_IDS)["beats"].get("persephone")


def test_night_operator_iris_at_night_hermes_by_day_los_angeles_time():
    assert operator_for(utc("2026-12-02T20:00:00Z")) == "hermes"  # noon PT
    assert operator_for(utc("2026-12-03T07:00:00Z")) == "iris"  # 11pm PT


def test_cast_13_characters_each_with_a_v4_elevenlabs_voice_and_a_sheet_persephone_hidden():
    assert len(CHARACTER_IDS) == 13
    for id in CHARACTER_IDS:
        assert re.fullmatch(r"[A-Za-z0-9]{20}-v4", CAST[id]["voice"]), id
        assert len(CAST[id]["sheet"]) > 200, id
    assert CAST["persephone"].get("hidden")
    voices = [CAST[id]["voice"] for id in CHARACTER_IDS]
    assert len(set(voices)) == len(voices), "no two characters share a voice"


def test_prompt_keeps_disney_names_and_the_owners_own_characters_out():
    p = static_system_prompt(False)
    assert re.search(r"AI", p)
    assert not re.search(r"Sebastian|Memory Line|Off the Hook", p, re.I)


def test_tools_strict_schemas_and_input_checks():
    for t in tools():
        assert t["strict"] is True, t["name"]
        assert t["input_schema"]["additionalProperties"] is False, t["name"]
    assert valid_tool_input("transfer_to", {"character": "medusa"})
    assert not valid_tool_input("transfer_to", {"character": "zeus"})
    assert not valid_tool_input("transfer_to", {"character": "medusa", "extra": 1})
    assert not valid_tool_input("nope", {})


def test_transfer_sound_is_a_valid_8_khz_mono_wav():
    w = transfer_wav()
    assert w[0:4] == b"RIFF"
    assert struct.unpack_from("<I", w, 24)[0] == 8000
    assert struct.unpack_from("<H", w, 22)[0] == 1
    assert struct.unpack_from("<I", w, 40)[0] == len(w) - 44


def test_callers_get_time_to_answer_before_are_you_there():
    import os

    from olympus.config import load_config
    from olympus.speech import estimate_speech_ms

    saved = {k: os.environ.pop(k, None) for k in ("SILENCE_NUDGE_SECONDS", "SILENCE_HANGUP_SECONDS")}
    try:
        cfg = load_config()
    finally:
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v
    assert cfg.silence_nudge_seconds == 20, "20 quiet seconds before the check-in"
    assert cfg.silence_hangup_seconds == 15, "15 more before the goodbye"
    greeting = "Olympus Switchboard, Hermes speaking! Quick heads up, everyone on this line is an AI. Who can I put you through to? Nicknames work too, like Herc, Ace or Sunny."
    assert estimate_speech_ms(greeting) >= len(greeting) / 12 * 1000 + 1500 - 1
