// One phone call. Talks to Twilio Conversation Relay over the WebSocket and to
// the AI brain, and keeps the call's state: who's on the line, the
// conversation so far, silence and time limits.

import { CAST, DEFAULT_VOICE } from "./cast.js";
import { CONTENT } from "./content.js";
import { activeNote, callContext, staticSystemPrompt, tools, validToolInput } from "./prompt.js";
import { SpeechFilter, estimateSpeechMs } from "./speech.js";
import { SURPRISE, surprisePick } from "./directory.js";

// Fixed lines and secrets come from the content pack (content/<pack>/).
const SECRETS = CONTENT.secrets;
const SPOKEN = SECRETS.spoken.map((x) => ({ ...x, re: new RegExp(x.pattern, "i") }));
const fallbackFor = (id) => CAST[id]?.fallbackLine || CONTENT.defaultFallbackLine;

export class CallSession {
  constructor({ cfg, brain, line, setup, operatorId, welcomeLine, showcase, recorder = null, onEnd = null, now = () => new Date() }) {
    this.cfg = cfg;
    this.brain = brain;
    this.line = line;
    this.now = now;
    this.showcase = showcase; // function(event) or null: live transcript page
    this.recorder = recorder; // function(event) or null: owner's production transcript
    this.onEnd = onEnd; // function(reason) or null
    this.est = cfg.estimateSpeechMs || estimateSpeechMs; // tests can speed this up
    this.callSid = setup.callSid;
    this.from = setup.from;
    this.key = line.callerKey(setup.from);
    this.operatorId = operatorId;
    this.active = operatorId;

    const memory = line.recall(this.key);
    line.touchCaller(this.key, operatorId);
    line.metCharacter(this.key, operatorId);

    this.system = [
      { type: "text", text: staticSystemPrompt(cfg), cache_control: { type: "ephemeral" } },
      {
        type: "text",
        text: callContext({
          date: now(),
          tz: cfg.timeZone,
          operatorId,
          memory,
          news: line.todaysNews(),
          welcomeLine,
          castIds: Object.keys(CAST),
        }),
      },
    ];
    this.toolDefs = tools();

    this.messages = []; // committed conversation
    this.inbox = []; // caller words and phone notes waiting for a reply
    this.toolResults = []; // tool results owed to the last assistant turn
    this.pendingSystem = activeNote(operatorId, { reason: "the operator answered the call" });
    this.mustRespond = false;

    this.ws = null;
    this.running = false;
    this.abort = null;
    this.ending = false;
    this.ended = false;
    this.failures = 0;
    this.silenceStrikes = 0;
    this.speakingUntil = 0;
    this.digits = "";
    this.digitTimer = null;
    this.silenceTimer = null;
    this.timers = [];
    this.lastSpoken = "";
    this.spokenSecrets = new Set(); // secrets said during this call

    const minutes = line.allowedMinutes(this.from, this.key, this.callSid);
    this.timers.push(setTimeout(() => this.timeUp(), Math.max(cfg.minTimeUpMs ?? 15000, (minutes - 0.5) * 60000)));
    this.timers.push(setTimeout(() => this.hardStop(), minutes * 60000 + (cfg.hardStopGraceMs ?? 45000)));
    this.emit({ speaker: CAST[operatorId].name, characterId: operatorId, text: welcomeLine });
    this.armSilence(this.est(welcomeLine));
  }

  attach(ws) {
    this.ws = ws;
  }

  send(msg) {
    if (this.ws && this.ws.readyState === 1) this.ws.send(JSON.stringify(msg));
  }

  emit(event) {
    if (!this.showcase && !this.recorder) return;
    const e = { callSid: this.callSid, at: Date.now(), ...event };
    if (this.showcase) this.showcase(e);
    if (this.recorder) this.recorder(e);
  }

  // ---------- messages from Twilio ----------

  onMessage(msg) {
    switch (msg.type) {
      case "prompt":
        if (msg.last !== false) this.onCallerSpoke(msg.voicePrompt || "");
        break;
      case "dtmf":
        this.onDigit(String(msg.digit || ""));
        break;
      case "interrupt":
        this.onInterrupt(msg.utteranceUntilInterrupt || "");
        break;
      case "error":
        this.onTwilioError(msg.description || "");
        break;
      default:
        break; // info and others need nothing
    }
  }

  onCallerSpoke(text) {
    if (this.ended || !text.trim()) return;
    this.silenceStrikes = 0;
    this.clearSilence();
    this.emit({ speaker: "Caller", text });
    if (this.ending) return; // goodbye is already playing
    const notes = [];
    for (const secret of SPOKEN) {
      if (!secret.re.test(text)) continue;
      notes.push(secret.note);
      this.line.foundSecret(this.key, secret.id);
      this.spokenSecrets.add(secret.id);
    }
    this.inbox.push({ type: "text", text: [...notes, text].join("\n") });
    if (this.running) this.abortTurn();
    this.kick();
  }

  onDigit(d) {
    if (this.ended || this.ending) return;
    this.silenceStrikes = 0;
    this.clearSilence();
    clearTimeout(this.digitTimer);
    this.digits = (this.digits + d).slice(-8);
    this.digitTimer = setTimeout(() => (this.digits = ""), 5000);

    const code = SECRETS.keypad.find((k) => this.digits.endsWith(k.code));
    if (code) {
      this.digits = "";
      this.line.foundSecret(this.key, code.id);
      this.serverTransfer(code.transferTo, code.note);
    } else if (d === "0" && this.digits.length === 1 && this.active !== this.operatorId) {
      this.digits = "";
      this.serverTransfer(this.operatorId, "[Phone system: the caller pressed 0 to get back to the operator.]");
    }
  }

  onInterrupt(heard) {
    this.clearSilence();
    this.speakingUntil = 0;
    this.inbox.push({
      type: "text",
      text: `[Phone system: the caller started talking over you. They heard only: "${heard.slice(0, 300)}"]`,
    });
    if (this.running) this.abortTurn();
    // The caller's words arrive next as a prompt; if they don't, the silence
    // timer picks this up.
    this.armSilence(0);
  }

  onTwilioError(description) {
    console.error(`call ${this.callSid}: Twilio error: ${description}`);
    if (/voice|64106|64101|tts/i.test(description)) {
      // The voice was refused: carry on with the default voice.
      this.send({ type: "config", language: { voice: DEFAULT_VOICE } });
    }
  }

  // ---------- turns ----------

  abortTurn() {
    if (this.abort) this.abort.abort();
  }

  kick() {
    if (this.running || this.ended) return;
    this.running = true;
    (async () => {
      try {
        while (!this.ended && !this.ending && (this.inbox.length || this.mustRespond)) {
          this.mustRespond = false;
          const ok = await this.runTurn();
          if (!ok) break;
        }
      } finally {
        this.running = false;
      }
      // After a failure, wait for the caller to say it again instead of retrying at once.
      const hold = this.holdAfterFailure;
      this.holdAfterFailure = false;
      if (!hold && !this.ended && !this.ending && (this.inbox.length || this.mustRespond)) this.kick();
      else if (!this.ended && !this.ending) this.armSilence(Math.max(0, this.speakingUntil - Date.now()));
    })();
  }

  // Returns false when the loop should wait for the caller.
  async runTurn() {
    const userContent = [...this.toolResults, ...this.inbox];
    if (!userContent.length) userContent.push({ type: "text", text: "[Phone system: continue.]" });
    const inbox = this.inbox;
    const owed = this.toolResults;
    this.inbox = [];
    this.toolResults = [];
    const system = this.pendingSystem;
    const request = [...this.messages, { role: "user", content: userContent }];
    if (system) request.push({ role: "system", content: system });

    const controller = new AbortController();
    this.abort = controller;
    const filter = new SpeechFilter({ allowTags: this.cfg.allowAudioTags });
    let spoken = "";
    let sentAny = false;
    let gotAnything = false;
    const calls = [];
    let content = null;
    let stopReason = null;
    let refused = false;
    const firstTokenTimer = setTimeout(() => {
      if (!gotAnything) controller.abort(new Error("first token timeout"));
    }, this.cfg.llmFirstTokenTimeoutMs);

    try {
      for await (const ev of this.brain.turn({ system: this.system, messages: request, tools: this.toolDefs, signal: controller.signal })) {
        if (controller.signal.aborted) break;
        gotAnything = true;
        if (ev.type === "text") {
          const out = filter.push(ev.text);
          if (out) {
            spoken += out;
            sentAny = true;
            this.send({ type: "text", token: out, last: false });
          }
        } else if (ev.type === "tool") {
          calls.push(ev);
        } else if (ev.type === "refusal") {
          refused = true;
        } else if (ev.type === "done") {
          content = ev.content;
          stopReason = ev.stopReason;
        }
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        console.error(`call ${this.callSid}: brain error: ${err?.message || err}`);
        controller.abort(new Error("failed"));
      }
      content = null;
    } finally {
      clearTimeout(firstTokenTimer);
      this.abort = null;
    }
    const tail = filter.flush();
    if (tail && !controller.signal.aborted) {
      spoken += tail;
      sentAny = true;
      this.send({ type: "text", token: tail, last: false });
    }

    const failed = controller.signal.aborted && /timeout|failed/.test(String(controller.signal.reason?.message || ""));
    const interrupted = controller.signal.aborted && !failed;

    if (interrupted) {
      // Keep what was said, so the conversation stays in order.
      if (spoken.trim()) {
        this.send({ type: "text", token: "", last: true });
        this.commit(userContent, system, [{ type: "text", text: spoken }]);
      } else {
        // Nothing was said: put everything back for the next turn.
        this.inbox = [...inbox, ...this.inbox];
        this.toolResults = owed;
      }
      return true;
    }

    if (failed || !content || refused) {
      this.failures += 1;
      this.inbox = [...inbox, ...this.inbox];
      this.toolResults = owed;
      const line = this.failures >= 3 ? CONTENT.giveUpLine : fallbackFor(this.active);
      if (!sentAny) this.say(line);
      else this.send({ type: "text", token: "", last: true });
      if (this.failures >= 3) this.hangUp("errors");
      this.holdAfterFailure = true;
      return false;
    }

    this.failures = 0;
    this.send({ type: "text", token: "", last: true });
    if (spoken.trim()) {
      this.lastSpoken = spoken;
      this.speakingUntil = Date.now() + this.est(spoken);
      this.emit({ speaker: CAST[this.active].name, characterId: this.active, text: spoken.trim() });
    }

    // A reply cut off with an unfinished tool call can't be kept as is.
    const hasToolUse = content.some((b) => b.type === "tool_use");
    if (stopReason === "max_tokens" && hasToolUse) {
      this.commit(userContent, system, spoken.trim() ? [{ type: "text", text: spoken }] : [{ type: "text", text: "..." }]);
      return false;
    }
    this.commit(userContent, system, content);

    let transferTo = null;
    let transferReason = null;
    let endReason = null;
    for (const call of calls) {
      const ok = validToolInput(call.name, call.input);
      let result = "ok";
      if (!ok) result = "invalid input";
      else if (call.name === "transfer_to") {
        let target = call.input.character;
        let surprise = false;
        if (target === SURPRISE) {
          surprise = true;
          target = surprisePick({ active: this.active, met: this.line.recall(this.key)?.met || [], random: this.cfg.random });
        }
        const hidden = target && SECRETS.hidden[target];
        if (!target) result = "Nobody else is free for a surprise. Suggest someone instead.";
        else if (hidden && !this.unlocked(hidden.unlockedBy)) result = hidden.refusal || "Refused: that line needs a secret first.";
        else if (target === this.active) result = "Already connected to that character.";
        else {
          transferTo = target;
          transferReason = surprise ? "a surprise pick: the caller asked the operator to surprise them" : null;
          result = `Connected${surprise ? " (surprise pick)" : ""}. ${CAST[target].name} is on the line now.`;
        }
      } else if (call.name === "end_call") {
        endReason = call.input.reason;
        result = "Call ending.";
      } else if (call.name === "remember") {
        result = this.cfg.memoryEnabled && this.line.remember(this.key, call.input.note) ? "Saved." : "Memory is off.";
      } else if (call.name === "forget_caller") {
        this.line.forget(this.key);
        result = "Everything about this caller is deleted.";
      } else if (call.name === "log_event") {
        result = this.line.logEvent(call.input.event) ? "Counted." : "Unknown event.";
      }
      this.toolResults.push({ type: "tool_result", tool_use_id: call.id, content: result, ...(ok ? {} : { is_error: true }) });
    }

    if (endReason) {
      this.hangUp(endReason);
      return false;
    }
    if (transferTo) {
      this.switchTo(transferTo, transferReason || undefined);
      this.mustRespond = true; // the new character greets the caller
      return true;
    }
    if (calls.length && !spoken.trim()) {
      this.mustRespond = true; // tools first, words next
      return true;
    }
    return true;
  }

  // A secret counts if it was said in this call or found on an earlier call.
  unlocked(secretId) {
    return this.spokenSecrets.has(secretId) || Boolean(this.line.recall(this.key)?.found.includes(secretId));
  }

  commit(userContent, system, assistantContent) {
    this.messages.push({ role: "user", content: userContent });
    if (system) {
      this.messages.push({ role: "system", content: system });
      this.pendingSystem = null;
    }
    this.messages.push({ role: "assistant", content: assistantContent });
  }

  // Speak a fixed line (no AI).
  say(line) {
    this.send({ type: "text", token: line, last: true });
    this.speakingUntil = Date.now() + this.est(line);
    this.emit({ speaker: CAST[this.active].name, characterId: this.active, text: line });
  }

  switchTo(id, reason) {
    if (!CAST[id]) return;
    if (this.cfg.transferSound && this.cfg.publicBaseUrl) {
      this.send({ type: "play", source: `${this.cfg.publicBaseUrl}/sounds/transfer.wav`, loop: 1, interruptible: true });
    }
    this.send({ type: "config", language: { voice: CAST[id].voice } });
    this.active = id;
    this.pendingSystem = activeNote(id, reason ? { reason } : {});
    this.line.metCharacter(this.key, id);
    const found = SECRETS.hidden[id]?.foundEvent;
    if (found) this.line.logEvent(found);
    this.emit({ speaker: "Switchboard", text: `Connecting ${CAST[id].name}` });
  }

  // A transfer the phone system makes itself (keypad).
  serverTransfer(id, note) {
    if (this.running) this.abortTurn();
    if (id !== this.active) this.switchTo(id, "keypad");
    this.inbox.push({ type: "text", text: note });
    this.kick();
  }

  // ---------- silence and time ----------

  clearSilence() {
    clearTimeout(this.silenceTimer);
    this.silenceTimer = null;
  }

  armSilence(afterMs) {
    this.clearSilence();
    if (this.ended || this.ending) return;
    const wait = afterMs + (this.silenceStrikes === 0 ? this.cfg.silenceNudgeSeconds : this.cfg.silenceHangupSeconds) * 1000;
    this.silenceTimer = setTimeout(() => this.onSilence(), wait);
  }

  onSilence() {
    if (this.ended || this.ending || this.running) return;
    this.silenceStrikes += 1;
    if (this.silenceStrikes === 1) {
      this.inbox.push({ type: "text", text: "[Phone system: the caller has gone quiet. Check they're still there, in character, in one short line.]" });
    } else if (this.silenceStrikes === 2) {
      this.inbox.push({ type: "text", text: "[Phone system: still silent. Say a short goodbye and call end_call.]" });
      // If the goodbye doesn't come, hang up anyway.
      this.timers.push(setTimeout(() => this.hangUp("silence", "Looks like we lost you. Call back any time. Goodbye!"), 20000));
    }
    this.kick();
  }

  timeUp() {
    if (this.ended || this.ending) return;
    this.inbox.push({ type: "text", text: "[Phone system: the time limit for this call is reached. Say goodbye now in one or two sentences and call end_call.]" });
    if (this.running) return; // the loop picks it up next
    this.kick();
  }

  hardStop() {
    if (this.ended) return;
    this.hangUp("time_up", this.ending ? null : CONTENT.timeUpLine);
  }

  // Say an optional last line, wait for it to play, then end the session.
  hangUp(reason, finalLine) {
    if (this.ended) return;
    this.endReason = this.endReason || reason;
    if (this.ending && !finalLine) return;
    this.ending = true;
    this.clearSilence();
    this.abortTurn();
    if (finalLine) this.say(finalLine);
    const wait = Math.max(0, this.speakingUntil - Date.now()) + 1200;
    this.timers.push(
      setTimeout(() => {
        this.send({ type: "end", handoffData: JSON.stringify({ reason }) });
        this.finish();
      }, wait),
    );
  }

  finish() {
    if (this.ended) return;
    this.ended = true;
    this.ending = true;
    this.clearSilence();
    clearTimeout(this.digitTimer);
    for (const t of this.timers) clearTimeout(t);
    this.abortTurn();
    this.line.callEnded(this.callSid);
    this.emit({ speaker: "Switchboard", text: "Call ended" });
    if (this.onEnd) this.onEnd(this.endReason || "caller_hung_up");
  }
}
