"""A fake Twilio for tests (see test/helpers.js): signs the /voice webhook like
Twilio does, then opens the Conversation Relay WebSocket and plays the caller."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import tempfile

import httpx
from websockets.asyncio.client import connect as ws_connect

from olympus.server import build_app
from olympus.twilio import expected_signature

AUTH = "test-auth-token"
_sid = 0


@contextlib.asynccontextmanager
async def app_running(**overrides):
    app = await start_app(**overrides)
    try:
        yield app
    finally:
        await app.close()


async def start_app(**overrides):
    data_dir = tempfile.mkdtemp(prefix="olympus-")
    settings = dict(
        brain="mock",
        data_dir=data_dir,
        twilio_auth_token=AUTH,
        validate_twilio_signature=True,
        memory_secret="test-secret",
        memory_enabled=True,
        unlimited_numbers=[],
        showcase_numbers=[],
        showcase_key="",
        night_operator=False,
        estimate_speech_ms=lambda text: 50,
        silence_nudge_seconds=30,
        silence_hangup_seconds=30,
    )
    settings.update(overrides)
    app = build_app(**settings)
    port = await app.listen(0)
    app.cfg.public_base_url = f"http://127.0.0.1:{port}"
    app.data_dir = data_dir
    return app


async def post_signed(app, pathname, params, bad_signature=False):
    url = app.cfg.public_base_url + pathname
    sig = "nope" if bad_signature else expected_signature(AUTH, url, params)
    async with httpx.AsyncClient() as client:
        r = await client.post(url, data=params, headers={"x-twilio-signature": sig})
    return r.status_code, r.text


async def get(app, path, headers=None, method="GET", content=None):
    async with httpx.AsyncClient() as client:
        return await client.request(method, app.cfg.public_base_url + path, headers=headers or {}, content=content)


class FakeCall:
    def __init__(self, app, frm="+15551230000"):
        global _sid
        _sid += 1
        self.app = app
        self.frm = frm
        self.call_sid = "CA" + str(_sid).rjust(32, "0")
        self.received: list = []
        self.closed = False
        self.gate = None
        self.twiml = None
        self.ws = None
        self._reader = None

    async def ring(self, press_key=True):
        """Rings the line. If the robocall gate answers, presses a key (unless
        press_key is False) and returns what the line does next."""
        params = {"CallSid": self.call_sid, "From": self.frm, "To": "+15550001111", "AccountSid": "ACtest"}
        status, text = await post_signed(self.app, "/voice", params)
        self.gate = text if "<Gather" in text else None
        if self.gate:
            status, text = await post_signed(self.app, "/voice/gate", {**params, "Digits": "1"} if press_key else params)
        self.twiml = text
        return status, text

    async def connect(self, token=None):
        ws_url = re.search(r'<ConversationRelay url="([^"]+)"', self.twiml).group(1).replace("&amp;", "&")
        call_token = token if token is not None else re.search(r'name="callToken" value="([^"]+)"', self.twiml).group(1)
        self.ws = await ws_connect(ws_url)

        async def read():
            try:
                async for raw in self.ws:
                    self.received.append(json.loads(raw))
            except Exception:  # noqa: BLE001
                pass
            self.closed = True

        self._reader = asyncio.ensure_future(read())
        await self.send(
            {"type": "setup", "sessionId": "VXtest", "callSid": self.call_sid, "from": self.frm, "to": "+15550001111", "direction": "inbound", "customParameters": {"callToken": call_token}}
        )

    async def send(self, msg):
        await self.ws.send(json.dumps(msg))

    async def wait_for(self, test, ms=3000, what="message"):
        """Wait until test() returns something truthy."""
        deadline = asyncio.get_running_loop().time() + ms / 1000
        while True:
            hit = test()
            if hit:
                return hit
            if asyncio.get_running_loop().time() > deadline:
                raise AssertionError(f"timed out waiting for {what}; got {json.dumps(self.received[-6:])}")
            await asyncio.sleep(0.01)

    def lines(self, frm=0):
        """Full spoken lines (text tokens joined up to last:true), from index frm."""
        out, cur = [], ""
        for m in self.received[frm:]:
            if m.get("type") != "text":
                continue
            cur += m["token"]
            if m.get("last"):
                if cur.strip():
                    out.append(cur.strip())
                cur = ""
        return out

    async def line(self, mark, n=1, ms=3000):
        """Wait for the n-th spoken line after mark (1-based)."""

        def hit():
            ls = self.lines(mark)
            return ls[n - 1] if len(ls) >= n else None

        return await self.wait_for(hit, ms, f"spoken line {n}")

    def mark(self):
        return len(self.received)

    async def say(self, text, n=1):
        m = self.mark()
        await self.send({"type": "prompt", "voicePrompt": text, "lang": "en-US", "last": True})
        await self.line(m, n)
        return m, self.lines(m)

    async def press(self, digits):
        for d in digits:
            await self.send({"type": "dtmf", "digit": d})

    async def hangup(self):
        if not self.closed and self.ws is not None:
            await self.ws.close()
            await asyncio.sleep(0.02)


def read_json(app, name):
    app.line.flush()
    with open(os.path.join(app.data_dir, name), encoding="utf-8") as f:
        return json.load(f)


def voice_configs(call):
    return [m["language"]["voice"] for m in call.received if m.get("type") == "config"]


async def pause(ms):
    await asyncio.sleep(ms / 1000)


async def raw_get(app, path):
    """GET a path exactly as written (httpx would tidy up '..' first).
    Returns the status code."""
    host, port = app.cfg.public_base_url.split("//")[1].split(":")
    reader, writer = await asyncio.open_connection(host, int(port))
    writer.write(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
    await writer.drain()
    status_line = await reader.readline()
    writer.close()
    return int(status_line.split()[1])
