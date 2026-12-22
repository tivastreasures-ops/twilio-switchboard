"""One phone call (see src/session.js). Talks to Twilio Conversation Relay
over the WebSocket and to the AI brain, and keeps the call's state: who's on
the line, the conversation so far, silence and time limits."""

from __future__ import annotations

import asyncio
import re
import sys
import traceback

from .cast import CAST, DEFAULT_VOICE
from .content import CONTENT
from .directory import SURPRISE, nickname_notes, surprise_pick
from .prompt import active_note, call_context, static_system_prompt, tools, valid_tool_input
from .speech import SpeechFilter, estimate_speech_ms
from .util import now_ms, to_json

SECRETS = CONTENT["secrets"]
SPOKEN = [{**x, "re": re.compile(x["pattern"], re.I)} for x in SECRETS["spoken"]]


def fallback_for(id):
    return (CAST.get(id) or {}).get("fallbackLine") or CONTENT["defaultFallbackLine"]


class AbortSignal:
    """Like JavaScript's AbortController: abort() once, with an optional reason."""

    def __init__(self):
        self.aborted = False
        self.reason = None
        self._event = asyncio.Event()

    def abort(self, reason=None):
        if self.aborted:
            return
        self.aborted = True
        self.reason = reason
        self._event.set()

    async def wait(self):
        await self._event.wait()


async def _until_aborted(gen, signal: AbortSignal):
    """Yields the brain's events until it ends or the turn is aborted. An abort
    stops a brain that is waiting, even one that ignores the signal."""
    stop = asyncio.ensure_future(signal.wait())
    try:
        while True:
            nxt = asyncio.ensure_future(gen.__anext__())
            done, _ = await asyncio.wait({nxt, stop}, return_when=asyncio.FIRST_COMPLETED)
            if nxt not in done:
                nxt.cancel()
                try:
                    await nxt
                except BaseException:  # noqa: BLE001
                    pass
                return
            try:
                ev = nxt.result()
            except StopAsyncIteration:
                return
            yield ev
    finally:
        stop.cancel()
        try:
            await gen.aclose()
        except BaseException:  # noqa: BLE001
            pass


class CallSession:
    def __init__(self, cfg, brain, line, setup, operator_id, welcome_line, showcase=None, recorder=None, on_end=None, now=None):
        self.cfg = cfg
        self.brain = brain
        self.line = line
        self.now = now
        self.showcase = showcase  # function(event) or None: live transcript page
        self.recorder = recorder  # function(event) or None: owner's production transcript
        self.on_end = on_end  # function(reason) or None
        self.est = getattr(cfg, "estimate_speech_ms", None) or estimate_speech_ms  # tests can speed this up
        self.call_sid = setup["callSid"]
        self.frm = setup.get("from")
        self.key = line.caller_key(self.frm)
        self.operator_id = operator_id
        self.active = operator_id
        self.loop = asyncio.get_running_loop()
        self._tasks = set()

        memory = line.recall(self.key)
        line.touch_caller(self.key, operator_id)
        line.met_character(self.key, operator_id)

        self.system = [
            {"type": "text", "text": static_system_prompt(cfg.allow_audio_tags), "cache_control": {"type": "ephemeral"}},
            {
                "type": "text",
                "text": call_context(now(), cfg.time_zone, operator_id, memory, line.todays_news(), welcome_line, list(CAST.keys())),
            },
        ]
        self.tool_defs = tools()

        self.messages = []  # committed conversation
        self.inbox = []  # caller words and phone notes waiting for a reply
        self.tool_results = []  # tool results owed to the last assistant turn
        self.pending_system = active_note(operator_id, "the operator answered the call")
        self.must_respond = False

        self.ws = None
        self.running = False
        self.abort = None
        self.ending = False
        self.ended = False
        self.end_reason = None
        self.hold_after_failure = False
        self.failures = 0
        self.silence_strikes = 0
        self.speaking_until = 0
        self.digits = ""
        self.digit_timer = None
        self.silence_timer = None
        self.timers = []
        self.last_spoken = ""
        self.spoken_secrets = set()  # secrets said during this call

        minutes = line.allowed_minutes(self.frm, self.key, self.call_sid)
        min_time_up = getattr(cfg, "min_time_up_ms", None)
        min_time_up = 15000 if min_time_up is None else min_time_up
        grace = getattr(cfg, "hard_stop_grace_ms", None)
        grace = 45000 if grace is None else grace
        self._later(max(min_time_up, (minutes - 0.5) * 60000), self.time_up)
        self._later(minutes * 60000 + grace, self.hard_stop)
        self.emit({"speaker": CAST[operator_id]["name"], "characterId": operator_id, "text": welcome_line})
        self.arm_silence(self.est(welcome_line))

    # ---------- plumbing ----------

    def _later(self, ms, fn, keep=True):
        h = self.loop.call_later(max(0, ms) / 1000, fn)
        if keep:
            self.timers.append(h)
        return h

    def _spawn(self, coro):
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        return t

    def attach(self, ws):
        self.ws = ws

    def send(self, msg):
        if self.ws is not None and self.ws.open:
            self.ws.send(to_json(msg))

    def emit(self, event):
        if not self.showcase and not self.recorder:
            return
        e = {"callSid": self.call_sid, "at": now_ms(), **event}
        if self.showcase:
            self.showcase(e)
        if self.recorder:
            self.recorder(e)

    # ---------- messages from Twilio ----------

    def on_message(self, msg):
        t = msg.get("type")
        if t == "prompt":
            if msg.get("last") is not False:
                self.on_caller_spoke(msg.get("voicePrompt") or "")
        elif t == "dtmf":
            self.on_digit(str(msg.get("digit") or ""))
        elif t == "interrupt":
            self.on_interrupt(msg.get("utteranceUntilInterrupt") or "")
        elif t == "error":
            self.on_twilio_error(msg.get("description") or "")

    def on_caller_spoke(self, text):
        if self.ended or not text.strip():
            return
        self.silence_strikes = 0
        self.clear_silence()
        self.emit({"speaker": "Caller", "text": text})
        if self.ending:
            return  # goodbye is already playing
        notes = nickname_notes(text, self.active)
        for secret in SPOKEN:
            if not secret["re"].search(text):
                continue
            notes.append(secret["note"])
            self.line.found_secret(self.key, secret["id"])
            self.spoken_secrets.add(secret["id"])
        self.inbox.append({"type": "text", "text": "\n".join([*notes, text])})
        if self.running:
            self.abort_turn()
        self.kick()

    def _clear_digits(self):
        self.digits = ""

    def on_digit(self, d):
        if self.ended or self.ending:
            return
        self.silence_strikes = 0
        self.clear_silence()
        if self.digit_timer:
            self.digit_timer.cancel()
        self.digits = (self.digits + d)[-8:]
        self.digit_timer = self._later(5000, self._clear_digits, keep=False)

        code = next((k for k in SECRETS["keypad"] if self.digits.endswith(k["code"])), None)
        if code:
            self.digits = ""
            self.line.found_secret(self.key, code["id"])
            self.server_transfer(code["transferTo"], code["note"])
        elif d == "0" and len(self.digits) == 1 and self.active != self.operator_id:
            self.digits = ""
            self.server_transfer(self.operator_id, "[Phone system: the caller pressed 0 to get back to the operator.]")

    def on_interrupt(self, heard):
        self.clear_silence()
        self.speaking_until = 0
        self.inbox.append({"type": "text", "text": f'[Phone system: the caller started talking over you. They heard only: "{heard[:300]}"]'})
        if self.running:
            self.abort_turn()
        # The caller's words arrive next as a prompt; if they don't, the
        # silence timer picks this up.
        self.arm_silence(0)

    def on_twilio_error(self, description):
        print(f"call {self.call_sid}: Twilio error: {description}", file=sys.stderr)
        if re.search(r"voice|64106|64101|tts", description, re.I):
            # The voice was refused: carry on with the default voice.
            self.send({"type": "config", "language": {"voice": DEFAULT_VOICE}})

    # ---------- turns ----------

    def abort_turn(self):
        if self.abort:
            self.abort.abort()

    def kick(self):
        if self.running or self.ended:
            return
        self.running = True
        self._spawn(self._drive())

    async def _drive(self):
        try:
            while not self.ended and not self.ending and (self.inbox or self.must_respond):
                self.must_respond = False
                ok = await self.run_turn()
                if not ok:
                    break
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        finally:
            self.running = False
        # After a failure, wait for the caller to say it again instead of retrying at once.
        hold = self.hold_after_failure
        self.hold_after_failure = False
        if not hold and not self.ended and not self.ending and (self.inbox or self.must_respond):
            self.kick()
        elif not self.ended and not self.ending:
            self.arm_silence(max(0, self.speaking_until - now_ms()))

    async def run_turn(self) -> bool:
        """Returns False when the loop should wait for the caller."""
        user_content = [*self.tool_results, *self.inbox]
        if not user_content:
            user_content.append({"type": "text", "text": "[Phone system: continue.]"})
        inbox, owed = self.inbox, self.tool_results
        self.inbox, self.tool_results = [], []
        system = self.pending_system
        request = [*self.messages, {"role": "user", "content": user_content}]
        if system:
            request.append({"role": "system", "content": system})

        controller = AbortSignal()
        self.abort = controller
        filt = SpeechFilter(allow_tags=self.cfg.allow_audio_tags)
        spoken = ""
        sent_any = False
        got_anything = False
        calls = []
        content = None
        stop_reason = None
        refused = False

        def first_token_timeout():
            if not got_anything:
                controller.abort("first token timeout")

        first_token_timer = self._later(self.cfg.llm_first_token_timeout_ms, first_token_timeout, keep=False)
        try:
            gen = self.brain.turn(self.system, request, self.tool_defs, controller)
            async for ev in _until_aborted(gen, controller):
                if controller.aborted:
                    break
                got_anything = True
                t = ev.get("type")
                if t == "text":
                    out = filt.push(ev["text"])
                    if out:
                        spoken += out
                        sent_any = True
                        self.send({"type": "text", "token": out, "last": False})
                elif t == "tool":
                    calls.append(ev)
                elif t == "refusal":
                    refused = True
                elif t == "done":
                    content = ev.get("content")
                    stop_reason = ev.get("stopReason")
        except Exception as err:  # noqa: BLE001
            if not controller.aborted:
                print(f"call {self.call_sid}: brain error: {err}", file=sys.stderr)
                controller.abort("failed")
            content = None
        finally:
            first_token_timer.cancel()
            self.abort = None
        tail = filt.flush()
        if tail and not controller.aborted:
            spoken += tail
            sent_any = True
            self.send({"type": "text", "token": tail, "last": False})

        failed = controller.aborted and re.search(r"timeout|failed", str(controller.reason or "")) is not None
        interrupted = controller.aborted and not failed

        if interrupted:
            # Keep what was said, so the conversation stays in order.
            if spoken.strip():
                self.send({"type": "text", "token": "", "last": True})
                self.commit(user_content, system, [{"type": "text", "text": spoken}])
            else:
                # Nothing was said: put everything back for the next turn.
                self.inbox = [*inbox, *self.inbox]
                self.tool_results = owed
            return True

        if failed or not content or refused:
            self.failures += 1
            self.inbox = [*inbox, *self.inbox]
            self.tool_results = owed
            line = CONTENT["giveUpLine"] if self.failures >= 3 else fallback_for(self.active)
            if not sent_any:
                self.say(line)
            else:
                self.send({"type": "text", "token": "", "last": True})
            if self.failures >= 3:
                self.hang_up("errors")
            self.hold_after_failure = True
            return False

        self.failures = 0
        self.send({"type": "text", "token": "", "last": True})
        if spoken.strip():
            self.last_spoken = spoken
            self.speaking_until = now_ms() + self.est(spoken)
            self.emit({"speaker": CAST[self.active]["name"], "characterId": self.active, "text": spoken.strip()})

        # A reply cut off with an unfinished tool call can't be kept as is.
        has_tool_use = any(b.get("type") == "tool_use" for b in content)
        if stop_reason == "max_tokens" and has_tool_use:
            self.commit(user_content, system, [{"type": "text", "text": spoken if spoken.strip() else "..."}])
            return False
        self.commit(user_content, system, content)

        transfer_to = None
        transfer_reason = None
        end_reason = None
        for call in calls:
            ok = valid_tool_input(call["name"], call.get("input"))
            result = "ok"
            if not ok:
                result = "invalid input"
            elif call["name"] == "transfer_to":
                target = call["input"]["character"]
                surprise = False
                if target == SURPRISE:
                    surprise = True
                    target = surprise_pick(active=self.active, met=(self.line.recall(self.key) or {}).get("met") or [], random=getattr(self.cfg, "random", None))
                hidden = target and SECRETS["hidden"].get(target)
                if not target:
                    result = "Nobody else is free for a surprise. Suggest someone instead."
                elif hidden and not self.unlocked(hidden["unlockedBy"]):
                    result = hidden.get("refusal") or "Refused: that line needs a secret first."
                elif target == self.active:
                    result = "Already connected to that character."
                else:
                    transfer_to = target
                    transfer_reason = "a surprise pick: the caller asked the operator to surprise them" if surprise else None
                    result = f"Connected{' (surprise pick)' if surprise else ''}. {CAST[target]['name']} is on the line now."
            elif call["name"] == "end_call":
                end_reason = call["input"]["reason"]
                result = "Call ending."
            elif call["name"] == "remember":
                result = "Saved." if self.cfg.memory_enabled and self.line.remember(self.key, call["input"]["note"]) else "Memory is off."
            elif call["name"] == "forget_caller":
                self.line.forget(self.key)
                result = "Everything about this caller is deleted."
            elif call["name"] == "log_event":
                result = "Counted." if self.line.log_event(call["input"]["event"]) else "Unknown event."
            tr = {"type": "tool_result", "tool_use_id": call["id"], "content": result}
            if not ok:
                tr["is_error"] = True
            self.tool_results.append(tr)

        if end_reason:
            self.hang_up(end_reason)
            return False
        if transfer_to:
            self.switch_to(transfer_to, transfer_reason)
            self.must_respond = True  # the new character greets the caller
            return True
        if calls and not spoken.strip():
            self.must_respond = True  # tools first, words next
            return True
        return True

    def unlocked(self, secret_id) -> bool:
        """A secret counts if it was said in this call or found on an earlier call."""
        return secret_id in self.spoken_secrets or secret_id in ((self.line.recall(self.key) or {}).get("found") or [])

    def commit(self, user_content, system, assistant_content):
        self.messages.append({"role": "user", "content": user_content})
        if system:
            self.messages.append({"role": "system", "content": system})
            self.pending_system = None
        self.messages.append({"role": "assistant", "content": assistant_content})

    def say(self, line):
        """Speak a fixed line (no AI)."""
        self.send({"type": "text", "token": line, "last": True})
        self.speaking_until = now_ms() + self.est(line)
        self.emit({"speaker": CAST[self.active]["name"], "characterId": self.active, "text": line})

    def switch_to(self, id, reason=None):
        if id not in CAST:
            return
        if self.cfg.transfer_sound and self.cfg.public_base_url:
            self.send({"type": "play", "source": f"{self.cfg.public_base_url}/sounds/transfer.wav", "loop": 1, "interruptible": True})
        self.send({"type": "config", "language": {"voice": CAST[id]["voice"]}})
        self.active = id
        self.pending_system = active_note(id, reason)
        self.line.met_character(self.key, id)
        found = (SECRETS["hidden"].get(id) or {}).get("foundEvent")
        if found:
            self.line.log_event(found)
        self.emit({"speaker": "Switchboard", "text": f"Connecting {CAST[id]['name']}"})

    def server_transfer(self, id, note):
        """A transfer the phone system makes itself (keypad)."""
        if self.running:
            self.abort_turn()
        if id != self.active:
            self.switch_to(id, "keypad")
        self.inbox.append({"type": "text", "text": note})
        self.kick()

    # ---------- silence and time ----------

    def clear_silence(self):
        if self.silence_timer:
            self.silence_timer.cancel()
        self.silence_timer = None

    def arm_silence(self, after_ms):
        self.clear_silence()
        if self.ended or self.ending:
            return
        secs = self.cfg.silence_nudge_seconds if self.silence_strikes == 0 else self.cfg.silence_hangup_seconds
        self.silence_timer = self._later(after_ms + secs * 1000, self.on_silence, keep=False)

    def on_silence(self):
        if self.ended or self.ending or self.running:
            return
        self.silence_strikes += 1
        if self.silence_strikes == 1:
            self.inbox.append({"type": "text", "text": "[Phone system: the caller has gone quiet. Check they're still there, in character, in one short line.]"})
        elif self.silence_strikes == 2:
            self.inbox.append({"type": "text", "text": "[Phone system: still silent. Say a short goodbye and call end_call.]"})
            # If the goodbye doesn't come, hang up anyway.
            self._later(20000, lambda: self.hang_up("silence", "Looks like we lost you. Call back any time. Goodbye!"))
        self.kick()

    def time_up(self):
        if self.ended or self.ending:
            return
        self.inbox.append({"type": "text", "text": "[Phone system: the time limit for this call is reached. Say goodbye now in one or two sentences and call end_call.]"})
        if self.running:
            return  # the loop picks it up next
        self.kick()

    def hard_stop(self):
        if self.ended:
            return
        self.hang_up("time_up", None if self.ending else CONTENT["timeUpLine"])

    def hang_up(self, reason, final_line=None):
        """Say an optional last line, wait for it to play, then end the session."""
        if self.ended:
            return
        self.end_reason = self.end_reason or reason
        if self.ending and not final_line:
            return
        self.ending = True
        self.clear_silence()
        self.abort_turn()
        if final_line:
            self.say(final_line)
        wait = max(0, self.speaking_until - now_ms()) + 1200

        def end():
            self.send({"type": "end", "handoffData": to_json({"reason": reason})})
            self.finish()

        self._later(wait, end)

    def finish(self):
        if self.ended:
            return
        self.ended = True
        self.ending = True
        self.clear_silence()
        if self.digit_timer:
            self.digit_timer.cancel()
        for t in self.timers:
            t.cancel()
        self.abort_turn()
        self.line.call_ended(self.call_sid)
        self.emit({"speaker": "Switchboard", "text": "Call ended"})
        if self.on_end:
            self.on_end(self.end_reason or "caller_hung_up")
