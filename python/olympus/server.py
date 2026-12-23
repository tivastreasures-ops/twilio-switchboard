"""Olympus Switchboard: the web server Twilio talks to (see src/server.js).

  POST /voice          Twilio's "a call came in" webhook. Asks the caller to
                       press a key (robocall gate), then /voice/gate returns
                       TwiML that connects the call to Conversation Relay.
  WS   /relay          Conversation Relay's WebSocket for the live call.
  POST /action         Called when the Conversation Relay session ends.
  GET  /sounds/...     The transfer sound.
  POST /recording-status  Twilio reports a finished production recording.
  GET  /live           Optional live transcript page for filming the demo.
  GET  /api/...        Read-only line info for a companion website.
  GET  /usage          Owner: this month's minutes and estimated spend (ADMIN_KEY).
  POST /usage/reopen   Owner: reopen the line after a Twilio usage trigger closed it (ADMIN_KEY).
  POST /usage-trigger  Twilio usage trigger callback: closes the line (owner exempt).
  GET  /production     Owner: recorded production calls and their files (ADMIN_KEY).
  GET  /health         For the host's health check.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import math
import re
import secrets
import socket
import sys
import time
import traceback
from datetime import datetime, timezone
from urllib.parse import parse_qs, parse_qsl

from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import FileResponse, Response, StreamingResponse
from starlette.websockets import WebSocket

from .brain import make_brain
from .cast import CAST, day_operator, operator_for
from .config import load_config
from .live import live_page
from .memory import LineState
from .owner import PAGE_HEADERS, OwnerAuth, cookie_header, dashboard_page, login_page, mask_number
from .production import ProductionRecorder
from .public_api import public_api
from .session import CallSession
from .sounds import transfer_wav
from .twilio import HANGUP_TWIML, closed_twiml, connect_twiml, gate_twiml, valid_signature, welcome_line
from .util import to_json

MAX_BODY = 64 * 1024


class _BodyTooLarge(Exception):
    pass


class Conn:
    """A WebSocket the call session can write to without waiting
    (like the ws package in Node: send() queues the message)."""

    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.open = True
        self._q: asyncio.Queue = asyncio.Queue()
        self._writer = asyncio.ensure_future(self._write())

    def send(self, text: str):
        if self.open:
            self._q.put_nowait(text)

    def close(self):
        if self.open:
            self.open = False
            self._q.put_nowait(None)

    def gone(self):
        """The other side closed the socket."""
        self.open = False
        self._q.put_nowait(None)

    async def _write(self):
        while True:
            item = await self._q.get()
            if item is None:
                try:
                    await self.ws.close()
                except Exception:  # noqa: BLE001
                    pass
                return
            try:
                await self.ws.send_text(item)
            except Exception:  # noqa: BLE001
                self.open = False
                return


def _same_secret(given, secret) -> bool:
    if not secret or not given:
        return False
    a = hashlib.sha256(str(given).encode()).digest()
    b = hashlib.sha256(str(secret).encode()).digest()
    return hmac.compare_digest(a, b)


def _text(body, status=200, media_type="text/plain; charset=utf-8", headers=None):
    return Response(body, status_code=status, media_type=media_type, headers=headers)


def _xml(xml):
    return Response(xml, status_code=200, media_type="text/xml")


def _json(data, status=200, headers=None):
    return Response(to_json(data), status_code=status, media_type="application/json", headers=headers)


class App:
    def __init__(self, **overrides):
        cfg = load_config()
        for k, v in overrides.items():
            if k not in ("brain_instance", "line_state", "now", "production"):
                setattr(cfg, k, v)
        self.cfg = cfg
        self.brain = overrides.get("brain_instance") or make_brain(cfg)
        self.now = overrides.get("now") or (lambda: datetime.now(timezone.utc))
        self.line = overrides.get("line_state") or LineState(cfg, overrides.get("now"))
        self.wav = transfer_wav()
        self.production = overrides.get("production") or ProductionRecorder(cfg)
        self.api = public_api(cfg, self.line, self.now)
        self.owner = OwnerAuth(cfg.owner_password_hash, cfg.session_secret, cfg.owner_session_days)
        self.tokens: dict = {}  # callSid -> {token, from, operatorId, welcome, record, exp}
        self.sessions: dict = {}  # callSid -> CallSession
        self.live_clients: set = set()  # asyncio.Queue per open /live/events stream
        self.conns: set = set()
        self._server = None
        self._task = None
        self._bg: set = set()
        self.line.on_spend_alert = self._on_spend_alert

    # ---------- helpers ----------

    def _spawn(self, coro):
        t = asyncio.ensure_future(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)

    def _on_spend_alert(self, spend):
        cfg = self.cfg
        msg = (
            f"Spending alert: about ${spend['estimatedUsd']:.2f} estimated for {spend['month']} "
            f"({spend['minutes']} minutes, {spend['calls']} calls), over the ${cfg.spend_alert_usd} alert level."
        )
        print(msg, file=sys.stderr)
        if cfg.alert_webhook_url:

            async def post():
                try:
                    import httpx

                    async with httpx.AsyncClient(timeout=10) as client:
                        await client.post(cfg.alert_webhook_url, json={"text": msg, **spend})
                except Exception as err:  # noqa: BLE001
                    print(f"spend alert webhook failed: {err}", file=sys.stderr)

            try:
                self._spawn(post())
            except RuntimeError:
                pass

    def _showcase_for(self, frm):
        if not ((self.cfg.showcase_key or self.owner.enabled) and frm in self.cfg.showcase_numbers):
            return None

        def show(event):
            data = f"data: {to_json(event)}\n\n"
            for q in list(self.live_clients):
                q.put_nowait(data)

        return show

    @staticmethod
    async def _read_body(request: Request) -> str:
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                raise _BodyTooLarge()
        return body.decode("utf-8", "replace")

    def _base(self, request: Request) -> str:
        return self.cfg.public_base_url or f"http://{request.headers.get('host', '')}"

    @staticmethod
    def _raw_url(request: Request) -> str:
        raw = request.scope.get("raw_path") or request.scope["path"].encode()
        qs = request.scope.get("query_string") or b""
        return raw.decode("latin-1") + (("?" + qs.decode("latin-1")) if qs else "")

    async def _twilio_params(self, request: Request):
        body = await self._read_body(request)
        params = dict(parse_qsl(body, keep_blank_values=True))
        url = self._base(request) + self._raw_url(request)
        if self.cfg.validate_twilio_signature and not valid_signature(
            self.cfg.twilio_auth_token, url, params, request.headers.get("x-twilio-signature")
        ):
            return None, _text("forbidden", 403)
        return params, None

    def _is_admin(self, request: Request, query: dict) -> bool:
        if self.owner.logged_in(request):
            return True
        auth = re.match(r"^Bearer (.+)$", request.headers.get("authorization") or "")
        given = auth.group(1) if auth else (query.get("key") or [None])[0]
        return _same_secret(given, self.cfg.admin_key)

    def _secure_cookie(self, request: Request) -> bool:
        return self._base(request).startswith("https://")

    @staticmethod
    def _address(request: Request) -> str:
        fwd = request.headers.get("x-real-ip") or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        return fwd or (request.client.host if request.client else "unknown")

    def _same_origin(self, request: Request) -> bool:
        """A POST from the dashboard itself (blocks other sites' forms).
        Browsers say where a form came from in Sec-Fetch-Site; some send
        "Origin: null" on a form post, so that header alone can't decide."""
        site = (request.headers.get("sec-fetch-site") or "").lower()
        if site:
            return site in ("same-origin", "none")
        origin = request.headers.get("origin")
        if origin is None:
            return True
        return origin != "null" and origin.rstrip("/") == self._base(request).rstrip("/")

    def owner_data(self) -> dict:
        cfg, line, production = self.cfg, self.line, self.production
        spend = line.month_spend()
        budget = line.budget_minutes()
        recordings = []
        characters: dict = {}
        for c in production.list():
            rec = production.read_json(c["folder"], "recording.json") or {}
            seconds = rec.get("durationSec")
            if seconds is None and c.get("started") and c.get("ended"):
                try:
                    seconds = (datetime.fromisoformat(c["ended"].replace("Z", "+00:00")) - datetime.fromisoformat(c["started"].replace("Z", "+00:00"))).total_seconds()
                except ValueError:
                    seconds = None
            names = [CAST[i]["name"] if i in CAST else i for i in (c.get("characters") or [])]
            for n in names:
                characters[n] = characters.get(n, 0) + 1
            recordings.append(
                {
                    "folder": c["folder"],
                    "started": c.get("started"),
                    "ended": c.get("ended"),
                    "status": c.get("status"),
                    "reason": c.get("reason"),
                    "characters": names,
                    "durationSec": seconds,
                    "files": sorted(c.get("files") or []),
                }
            )
        days = sorted(line.usage.data.get("days", {}).items(), reverse=True)[:14]
        callers = line.callers.data if cfg.memory_enabled else {}
        owners = sorted(set(cfg.record_numbers) | set(cfg.unlimited_numbers))
        return {
            "line": {
                "callsNow": len(line.active),
                "closed": bool(line.spend_stopped()),
                "phoneNumber": cfg.line_phone_number or None,
            },
            "spend": {
                **spend,
                "costPerMinuteUsd": cfg.cost_per_minute_usd,
                "alertAtUsd": cfg.spend_alert_usd or None,
                "hardStopAtUsd": cfg.spend_hard_stop_usd or None,
                "minutesLeftUnderCap": max(0, math.floor(budget)) if math.isfinite(budget) else None,
                "closedBySpendCap": line.spend_stopped(),
                "closedByTwilioTrigger": bool(line.twilio_stop()),
            },
            "playtests": {"recordings": len(recordings), "characters": characters},
            "recordings": recordings,
            "days": [{"date": d, "minutes": v.get("line", 0), "callers": len(v.get("callers") or {})} for d, v in days],
            "memory": {"callers": len(callers), "calls": sum(c.get("calls", 0) for c in callers.values())},
            "settings": {
                "maxCallMinutes": cfg.max_call_minutes,
                "maxConcurrentCalls": cfg.max_concurrent_calls,
                "keypressGate": cfg.keypress_gate,
                "callerDailyMinutes": cfg.caller_daily_minutes,
                "lineDailyMinutes": cfg.line_daily_minutes,
                "ownerNumbers": [mask_number(n) for n in owners],
                "recordingNotice": cfg.recording_notice,
            },
        }

    def _sweep_tokens(self):
        t = time.time() * 1000
        for sid in [s for s, v in self.tokens.items() if v["exp"] < t]:
            del self.tokens[sid]

    # ---------- HTTP ----------

    async def handle_http(self, request: Request) -> Response:
        cfg, line, production = self.cfg, self.line, self.production
        method = request.method
        raw = self._raw_url(request)
        pathname = raw.split("?", 1)[0]
        query = parse_qs(request.scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)

        if method == "GET" and pathname == "/health":
            return _json({"ok": True, "calls": len(line.active)})
        if method == "GET" and pathname == "/sounds/transfer.wav":
            return Response(self.wav, media_type="audio/wav", headers={"Cache-Control": "public, max-age=86400"})
        if method == "POST" and pathname in ("/voice", "/voice/gate"):
            p, err = await self._twilio_params(request)
            if err:
                return err
            self._sweep_tokens()
            frm = p.get("From") or "unknown"
            call_sid = p.get("CallSid")
            if not call_sid:
                return _text("missing CallSid", 400)
            key = line.caller_key(frm)
            blocked = line.check_caps(frm, key)
            if blocked:
                return _xml(closed_twiml(blocked))
            base = self._base(request)
            exempt = line.unlimited(frm) or production.should_record(frm)
            if cfg.keypress_gate and not exempt:
                # First ask for a keypress; only a caller who presses one reaches the AI.
                if pathname == "/voice":
                    return _xml(gate_twiml(f"{base}/voice/gate", cfg.gate_timeout_seconds))
                if not p.get("Digits"):
                    return _xml(HANGUP_TWIML)
            operator_id = operator_for(self.now(), cfg.time_zone) if cfg.night_operator else day_operator()
            returning = bool(line.recall(key))
            welcome = welcome_line(operator_id, returning)
            token = secrets.token_hex(16)
            record = production.should_record(frm)
            if record and cfg.recording_notice:
                welcome = f"{cfg.recording_notice} {welcome}"
            self.tokens[call_sid] = {
                "token": token,
                "from": frm,
                "operatorId": operator_id,
                "welcome": welcome,
                "record": record,
                "exp": time.time() * 1000 + 60000,
            }
            ws_url = re.sub(r"^http", "ws", base) + "/relay"
            return _xml(
                connect_twiml(
                    ws_url,
                    f"{base}/action",
                    operator_id,
                    welcome,
                    token,
                    f"{base}/recording-status" if record else None,
                )
            )
        if method == "POST" and pathname == "/action":
            p, err = await self._twilio_params(request)
            if err:
                return err
            s = self.sessions.get(p.get("CallSid"))
            if s:
                s.finish()
                self.sessions.pop(p.get("CallSid"), None)
            return _xml(HANGUP_TWIML)
        if method == "POST" and pathname == "/recording-status":
            p, err = await self._twilio_params(request)
            if err:
                return err
            return Response(status_code=204, background=BackgroundTask(production.recording_status, p))
        if pathname.startswith("/api/"):
            return self.api(request, pathname)
        if pathname in ("/owner", "/owner/", "/owner/login", "/owner/logout", "/owner/data"):
            return await self.owner_route(request, method, pathname)
        if method == "POST" and pathname == "/usage-trigger":
            # Twilio usage trigger callback: real charges crossed the owner's
            # limit in the Twilio console. Close the line (owner exempt).
            # Accepted only with a valid Twilio signature, or with the secret
            # USAGE_TRIGGER_TOKEN in the callback address (?token=...).
            body = await self._read_body(request)
            p = dict(parse_qsl(body, keep_blank_values=True))
            signed = valid_signature(cfg.twilio_auth_token, self._base(request) + raw, p, request.headers.get("x-twilio-signature"))
            if not signed and not _same_secret((query.get("token") or [None])[0], cfg.usage_trigger_token):
                return _text("forbidden", 403)
            line.set_twilio_stop(
                {"category": p.get("UsageCategory") or None, "triggerValue": p.get("TriggerValue") or None, "currentValue": p.get("CurrentValue") or None}
            )
            print(
                f"Twilio usage trigger fired ({p.get('UsageCategory')} {p.get('CurrentValue')} >= {p.get('TriggerValue')}). "
                "The line is closed to callers until reopened.",
                file=sys.stderr,
            )
            return Response(status_code=204)
        if method == "POST" and pathname == "/usage/reopen":
            if not self._is_admin(request, query):
                return _text("not found", 404)
            line.reopen()
            return _json({"reopened": True, "closed": line.spend_stopped()})
        if method == "GET" and pathname == "/usage":
            if not self._is_admin(request, query):
                return _text("not found", 404)
            spend = line.month_spend()
            budget = line.budget_minutes()
            return _json(
                {
                    **spend,
                    "note": "Estimated from call minutes at COST_PER_MINUTE_USD. minutes/estimatedUsd count toward the cap; owner* are the owner's own calls, tracked apart. Twilio's console and the Claude Console show the real charges.",
                    "costPerMinuteUsd": cfg.cost_per_minute_usd,
                    "alertAtUsd": cfg.spend_alert_usd,
                    "hardStopAtUsd": cfg.spend_hard_stop_usd or None,
                    "minutesLeftUnderCap": max(0, math.floor(budget)) if math.isfinite(budget) else None,
                    "closedBySpendCap": line.spend_stopped(),
                    "closedByTwilioTrigger": line.twilio_stop(),
                    "callsNow": len(line.active),
                }
            )
        if method == "GET" and (pathname == "/production" or pathname.startswith("/production/")):
            if not self._is_admin(request, query):
                return _text("not found", 404)
            if pathname == "/production":
                return _json({"calls": production.list()})
            parts = pathname.split("/")
            folder = parts[2] if len(parts) > 2 else ""
            file = parts[3] if len(parts) > 3 else ""
            path = production.file_path(folder, file)
            if not path:
                return _text("not found", 404)
            kind = "audio/wav" if file.endswith(".wav") else "application/json" if file.endswith(".json") else "text/plain; charset=utf-8"
            return FileResponse(path, media_type=kind, headers={"Content-Disposition": f'attachment; filename="{folder}_{file}"'})
        if method == "GET" and pathname in ("/live", "/live/events"):
            keyed = bool(cfg.showcase_key) and _same_secret((query.get("key") or [None])[0], cfg.showcase_key)
            if not keyed and not self.owner.logged_in(request):
                return _text("not found", 404)
            if pathname == "/live":
                return _text(live_page(), media_type="text/html; charset=utf-8")
            q: asyncio.Queue = asyncio.Queue()
            self.live_clients.add(q)

            async def stream():
                try:
                    yield ": connected\n\n"
                    while True:
                        item = await q.get()
                        if item is None:
                            return
                        yield item
                finally:
                    self.live_clients.discard(q)

            return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "Connection": "keep-alive"})
        return _text("not found", 404)

    async def owner_route(self, request: Request, method: str, pathname: str) -> Response:
        owner = self.owner
        if not owner.enabled:
            return _text("not found", 404)
        if pathname in ("/owner", "/owner/") and method == "GET":
            page = dashboard_page() if owner.logged_in(request) else login_page()
            return _text(page, media_type="text/html; charset=utf-8", headers=PAGE_HEADERS)
        if pathname == "/owner/data" and method == "GET":
            if not owner.logged_in(request):
                return _json({"error": "login"}, 401, headers={"Cache-Control": "no-store"})
            return _json(self.owner_data(), headers={"Cache-Control": "no-store"})
        if pathname == "/owner/login" and method == "POST":
            if not self._same_origin(request):
                return _text("forbidden", 403)
            try:
                body = await self._read_body(request)
            except _BodyTooLarge:
                return _text("too large", 413)
            password = dict(parse_qsl(body, keep_blank_values=True)).get("password", "")
            result = owner.try_login(password, self._address(request))
            if result != "ok":
                msg = "Too many tries. Wait 15 minutes and try again." if result == "locked" else "Wrong password. Try again."
                return _text(login_page(msg), status=429 if result == "locked" else 401, media_type="text/html; charset=utf-8", headers=PAGE_HEADERS)
            headers = {**PAGE_HEADERS, "Location": "/owner", "Set-Cookie": cookie_header(owner.make_cookie_value(), owner.session_s, self._secure_cookie(request))}
            return Response(status_code=303, headers=headers)
        if pathname == "/owner/logout" and method == "POST":
            if not self._same_origin(request):
                return _text("forbidden", 403)
            headers = {**PAGE_HEADERS, "Location": "/owner", "Set-Cookie": cookie_header("", 0, self._secure_cookie(request))}
            return Response(status_code=303, headers=headers)
        return _text("not found", 404)

    # ---------- WebSocket ----------

    async def handle_ws(self, ws: WebSocket):
        if ws.scope["path"] != "/relay":
            await ws.close()
            return
        await ws.accept()
        conn = Conn(ws)
        self.conns.add(conn)
        state = {"session": None}
        loop = asyncio.get_running_loop()

        def setup_timeout():
            if not state["session"]:
                conn.close()

        setup_timer = loop.call_later(10, setup_timeout)
        try:
            while True:
                try:
                    raw = await ws.receive_text()
                except Exception:  # noqa: BLE001  (closed, or a binary frame)
                    if ws.client_state.name != "CONNECTED" or ws.application_state.name != "CONNECTED":
                        break
                    continue
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if state["session"] is None:
                    self._setup(conn, msg, state, setup_timer)
                    continue
                state["session"].on_message(msg)
        finally:
            setup_timer.cancel()
            conn.gone()
            self.conns.discard(conn)
            s = state["session"]
            if s and not s.ended:
                # Conversation Relay may reconnect; give it a moment before closing out.
                def close_out():
                    if s.ws is conn and not s.ended:
                        s.finish()
                        self.sessions.pop(s.call_sid, None)

                loop.call_later(15, close_out)

    def _setup(self, conn, msg, state, setup_timer):
        if msg.get("type") != "setup":
            return
        setup_timer.cancel()
        call_sid = msg.get("callSid")
        existing = self.sessions.get(call_sid)
        if msg.get("connectionType") == "reconnect" and existing and not existing.ended:
            state["session"] = existing
            existing.attach(conn)
            return
        # Only calls that came through our signed /voice webhook get in.
        t = self.tokens.get(call_sid)
        given = (msg.get("customParameters") or {}).get("callToken")
        if not t or t["exp"] < time.time() * 1000 or not given or given != t["token"]:
            print(f"relay: rejected setup for {call_sid}", file=sys.stderr)
            conn.close()
            return
        del self.tokens[call_sid]
        line, production = self.line, self.production
        line.call_started(call_sid, line.caller_key(t["from"]), owner=line.is_owner(t["from"]))
        recorded = t["record"] and production.start(call_sid, started_at=self.now(), operator_id=t["operatorId"])
        session = CallSession(
            cfg=self.cfg,
            brain=self.brain,
            line=line,
            now=self.now,
            setup={**msg, "from": t["from"]},
            operator_id=t["operatorId"],
            welcome_line=t["welcome"],
            showcase=self._showcase_for(t["from"]),
            recorder=(lambda e: production.line(call_sid, e)) if recorded else None,
            on_end=(lambda reason: production.finish(call_sid, reason)) if recorded else None,
        )
        session.attach(conn)
        self.sessions[call_sid] = session
        state["session"] = session

    # ---------- ASGI ----------

    async def asgi(self, scope, receive, send):
        if scope["type"] == "http":
            request = Request(scope, receive)
            try:
                response = await self.handle_http(request)
            except _BodyTooLarge:
                response = _text("error", 500)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                response = _text("error", 500)
            await response(scope, receive, send)
        elif scope["type"] == "websocket":
            await self.handle_ws(WebSocket(scope, receive, send))
        elif scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    self.shutdown()
                    await send({"type": "lifespan.shutdown.complete"})
                    return

    # ---------- run and stop ----------

    async def listen(self, port=None, host="127.0.0.1") -> int:
        import uvicorn

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, self.cfg.port if port is None else port))
        config = uvicorn.Config(self.asgi, lifespan="off", log_level="warning", interface="asgi3", ws="websockets-sansio", timeout_graceful_shutdown=2)
        self._server = uvicorn.Server(config)
        self._task = asyncio.ensure_future(self._server.serve(sockets=[sock]))
        while not self._server.started:
            if self._task.done():
                self._task.result()
            await asyncio.sleep(0.01)
        return sock.getsockname()[1]

    def shutdown(self):
        for s in list(self.sessions.values()):
            s.finish()
        for c in list(self.conns):
            c.close()
        for q in list(self.live_clients):
            q.put_nowait(None)
        self.line.flush()

    async def close(self):
        self.shutdown()
        if self._server:
            self._server.should_exit = True
            await self._task


def build_app(**overrides) -> App:
    return App(**overrides)


async def _main():
    app = build_app()
    port = await app.listen(host="0.0.0.0")
    print(f"Olympus Switchboard listening on port {port} (brain: {app.cfg.brain})", file=sys.stderr)
    # uvicorn stops on SIGTERM/SIGINT; then end the calls and save.
    await app._task
    app.shutdown()


if __name__ == "__main__":
    asyncio.run(_main())
