"""Twilio helpers: webhook signature check and TwiML (see src/twilio.js)."""

from __future__ import annotations

import base64
import hashlib
import hmac

from .cast import CAST, CHARACTER_IDS
from .content import CONTENT


def expected_signature(auth_token: str, url: str, params: dict) -> str:
    """Twilio signs each webhook: HMAC-SHA1 over the full URL plus the POST
    parameters sorted by name, keyed with the account's auth token.
    https://www.twilio.com/docs/usage/security#validating-requests"""
    data = url + "".join(k + str(params[k]) for k in sorted(params))
    digest = hmac.new(auth_token.encode("utf-8"), data.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def valid_signature(auth_token: str, url: str, params: dict, signature) -> bool:
    if not auth_token or not signature:
        return False
    return hmac.compare_digest(expected_signature(auth_token, url, params).encode(), str(signature).encode())


def esc(s) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def welcome_line(operator_id: str, returning: bool) -> str:
    """The operator's opening line. Every greeting must say the line is AI."""
    c = CAST[operator_id]
    w = c.get("welcome") or {}
    line = (returning and w.get("returning")) or w.get("first") or f"{c['name']} speaking. Everyone on this line is an AI. Who can I put you through to?"
    return line.replace("{name}", c["name"])


HINTS = ",".join(
    [
        *(CAST[id]["name"] for id in CHARACTER_IDS),
        *(n for id in CHARACTER_IDS for n in (CAST[id].get("nicknames") or [])[:1]),
        *CONTENT["secrets"]["speechHints"],
    ]
)


def connect_twiml(ws_url, action_url, operator_id, welcome, call_token, recording_callback_url=None) -> str:
    record = (
        f"""
  <Start>
    <Recording name="production" channels="dual" track="both" trim="do-not-trim" recordingStatusCallback="{esc(recording_callback_url)}" recordingStatusCallbackEvent="completed absent"/>
  </Start>"""
        if recording_callback_url
        else ""
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>{record}
  <Connect action="{esc(action_url)}">
    <ConversationRelay url="{esc(ws_url)}" welcomeGreeting="{esc(welcome)}" welcomeGreetingInterruptible="any" ttsProvider="ElevenLabs" voice="{esc(CAST[operator_id]['voice'])}" language="en-US" interruptible="any" dtmfDetection="true" applicationReconnect="true" hints="{esc(HINTS)}">
      <Parameter name="callToken" value="{esc(call_token)}"/>
      <Parameter name="operator" value="{esc(operator_id)}"/>
    </ConversationRelay>
  </Connect>
</Response>"""


def gate_twiml(action_url: str, timeout_seconds=8) -> str:
    """The robocall gate: callers press a key before the AI line opens."""
    try:
        t = int(float(timeout_seconds)) or 8
    except (TypeError, ValueError):
        t = 8
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Gather input="dtmf" numDigits="1" timeout="{t}" action="{esc(action_url)}" method="POST">
    <Say voice="Polly.Matthew">Olympus Switchboard. To be connected, press any key on your phone now.</Say>
  </Gather>
  <Say voice="Polly.Matthew">No key pressed. Goodbye!</Say>
  <Hangup/>
</Response>"""


CLOSED_LINES = {
    "busy": "Olympus Switchboard. All our lines are busy with other mortals right now. Please call back in a few minutes!",
    "line_closed": "Olympus Switchboard. The gods have gone to dinner and the switchboard is closed for today. Call back tomorrow!",
    "spend_stop": "Olympus Switchboard. The switchboard is closed for now. Please call back another day!",
    "caller_limit": "Olympus Switchboard. You've used up today's time on the line, you legend. Call back tomorrow, there'll be new gossip!",
    "error": "Olympus Switchboard. The line to Olympus is down for a moment. Please call back soon!",
}


def closed_twiml(reason: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Say voice="Polly.Matthew">{esc(CLOSED_LINES.get(reason) or CLOSED_LINES["error"])}</Say>
  <Hangup/>
</Response>"""


HANGUP_TWIML = """<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Hangup/>
</Response>"""
