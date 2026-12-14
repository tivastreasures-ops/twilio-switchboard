// Caller memory, spending caps and the shared "Olympus news" counters.
//
// Privacy: phone numbers are never stored. Each caller is keyed by an HMAC of
// their number with MEMORY_SECRET. Callers are not recorded and their
// transcripts are not saved (the only exception is the owner's own production
// numbers, see src/production.js). A caller's note list holds at most a few short notes the
// character chose to remember (like a first name), and callers can say
// "forget me" to delete everything.

import crypto from "node:crypto";
import path from "node:path";
import { JsonStore } from "./store.js";
import { CONTENT } from "./content.js";

const MAX_NOTES = 6;
const MAX_NOTE_CHARS = 120;

// The only shared events, from content/<pack>/events.json. Fixed list, so one
// caller's words never reach another caller.
export const EVENTS = CONTENT.events;

export function dayKey(date, tz) {
  return new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: tz }).format(date);
}

export class LineState {
  constructor(cfg, now = () => new Date()) {
    this.cfg = cfg;
    this.now = now;
    this.callers = new JsonStore(path.join(cfg.dataDir, "callers.json"), {});
    this.usage = new JsonStore(path.join(cfg.dataDir, "usage.json"), { days: {} });
    this.news = new JsonStore(path.join(cfg.dataDir, "news.json"), { days: {} });
    this.active = new Map(); // callSid -> { started, key, owner, allowed }
    this.pruneOld();
  }

  callerKey(phone) {
    return crypto.createHmac("sha256", this.cfg.memorySecret).update(String(phone || "unknown")).digest("hex").slice(0, 32);
  }

  // ---------- memory ----------

  recall(key) {
    if (!this.cfg.memoryEnabled) return null;
    return this.callers.data[key] || null;
  }

  touchCaller(key, operatorId) {
    if (!this.cfg.memoryEnabled) return;
    const today = dayKey(this.now(), this.cfg.timeZone);
    const c = this.callers.data[key] || { calls: 0, met: [], found: [], notes: [], last: null, lastWith: null };
    c.calls += 1;
    c.last = today;
    c.lastWith = c.lastWith || operatorId;
    this.callers.data[key] = c;
    this.callers.save();
  }

  metCharacter(key, id) {
    const c = this.callers.data[key];
    if (!c) return;
    if (!c.met.includes(id)) c.met.push(id);
    c.lastWith = id;
    this.callers.save();
  }

  foundSecret(key, secret) {
    const c = this.callers.data[key];
    if (!c || c.found.includes(secret)) return;
    c.found.push(secret);
    this.callers.save();
  }

  remember(key, note) {
    const c = this.callers.data[key];
    if (!c) return false;
    const clean = String(note).replace(/\s+/g, " ").trim().slice(0, MAX_NOTE_CHARS);
    if (!clean) return false;
    c.notes.push(clean);
    if (c.notes.length > MAX_NOTES) c.notes.splice(0, c.notes.length - MAX_NOTES);
    this.callers.save();
    return true;
  }

  forget(key) {
    delete this.callers.data[key];
    this.callers.save();
  }

  pruneOld() {
    const cutoff = new Date(this.now().getTime() - this.cfg.memoryRetentionDays * 86400000);
    const cutoffKey = dayKey(cutoff, this.cfg.timeZone);
    for (const [k, c] of Object.entries(this.callers.data)) {
      if (!c.last || c.last < cutoffKey) delete this.callers.data[k];
    }
    this.callers.save();
    for (const store of [this.usage, this.news]) {
      for (const d of Object.keys(store.data.days)) if (d < cutoffKey) delete store.data.days[d];
      store.save();
    }
  }

  // ---------- shared news ----------

  logEvent(event) {
    if (!EVENTS[event]) return false;
    const today = dayKey(this.now(), this.cfg.timeZone);
    const day = (this.news.data.days[today] ||= {});
    day[event] = (day[event] || 0) + 1;
    this.news.save();
    return true;
  }

  todaysNews() {
    const today = dayKey(this.now(), this.cfg.timeZone);
    const day = this.news.data.days[today] || {};
    return Object.entries(day).map(([e, n]) => `${n} ${EVENTS[e]} today`);
  }

  // ---------- spending caps ----------

  unlimited(phone) {
    return this.cfg.unlimitedNumbers.includes(phone);
  }

  minutesUsed(key) {
    const today = dayKey(this.now(), this.cfg.timeZone);
    const day = this.usage.data.days[today] || { line: 0, callers: {} };
    return { line: day.line, caller: day.callers[key] || 0 };
  }

  // Returns null if the call may go ahead, or a reason string. A limit set to
  // 0 is off. Numbers in UNLIMITED_NUMBERS (the owner) skip every check,
  // the spending cap included, so the owner can still test a closed line.
  checkCaps(phone, key) {
    if (this.unlimited(phone)) return null;
    const { maxConcurrentCalls, lineDailyMinutes, callerDailyMinutes } = this.cfg;
    if (this.spendStopped()) return "spend_stop";
    if (maxConcurrentCalls > 0 && this.active.size >= maxConcurrentCalls) return "busy";
    const used = this.minutesUsed(key);
    if (lineDailyMinutes > 0 && used.line >= lineDailyMinutes) return "line_closed";
    if (callerDailyMinutes > 0 && used.caller >= callerDailyMinutes) return "caller_limit";
    return null;
  }

  // True when this month's spending cap is reached: by the server's own
  // estimate (finished calls plus the time held for calls in progress), or
  // because a Twilio usage trigger reported real spend over the limit.
  spendStopped() {
    if (this.twilioStop()) return true;
    return this.budgetMinutes() - this.graceMinutes() < 1;
  }

  // Call minutes left under SPEND_HARD_STOP_USD this month, after finished
  // calls and the minutes already held for calls in progress (each call holds
  // its whole time limit, so calls running at once can't overshoot the cap).
  // Infinity when no cap is set.
  budgetMinutes(excludeCallSid = null) {
    const { spendHardStopUsd, costPerMinuteUsd } = this.cfg;
    if (!(spendHardStopUsd > 0) || !(costPerMinuteUsd > 0)) return Infinity;
    let held = 0;
    for (const [sid, a] of this.active) {
      if (sid === excludeCallSid || (a.owner && !this.cfg.ownerCountsTowardCap)) continue;
      held += (a.allowed ?? this.cfg.maxCallMinutes ?? 0) + this.graceMinutes();
    }
    return spendHardStopUsd / costPerMinuteUsd - this.monthSpend().minutes - held;
  }

  // A call past its time limit gets this long to say goodbye before it is cut.
  graceMinutes() {
    return (this.cfg.hardStopGraceMs ?? 45000) / 60000;
  }

  // Minutes this call may run, given today's caps and the spending cap.
  allowedMinutes(phone, key, callSid = null) {
    const max = this.cfg.maxCallMinutes > 0 ? this.cfg.maxCallMinutes : 60;
    let minutes = max;
    if (!this.unlimited(phone)) {
      const used = this.minutesUsed(key);
      const left = [max, this.budgetMinutes(callSid) - this.graceMinutes()];
      if (this.cfg.lineDailyMinutes > 0) left.push(this.cfg.lineDailyMinutes - used.line);
      if (this.cfg.callerDailyMinutes > 0) left.push(this.cfg.callerDailyMinutes - used.caller);
      minutes = Math.max(Math.min(1, max), Math.min(...left));
    }
    const a = callSid && this.active.get(callSid);
    if (a) a.allowed = minutes;
    return minutes;
  }

  // ---------- Twilio usage trigger (backstop) ----------

  // Called when a Twilio usage trigger fires (real charges, not an estimate).
  // Closes the line to everyone but the owner until the month ends or the
  // owner reopens it.
  setTwilioStop(info) {
    const months = (this.usage.data.months ||= {});
    const m = (months[this.monthKey()] ||= { minutes: 0, calls: 0 });
    m.twilioStop = { at: this.now().toISOString(), ...info };
    this.usage.save();
  }

  twilioStop() {
    return ((this.usage.data.months || {})[this.monthKey()] || {}).twilioStop || null;
  }

  reopen() {
    const m = (this.usage.data.months || {})[this.monthKey()];
    if (m && m.twilioStop) {
      delete m.twilioStop;
      this.usage.save();
    }
  }

  // ---------- monthly spending watch ----------

  monthKey() {
    return dayKey(this.now(), this.cfg.timeZone).slice(0, 7);
  }

  // minutes/calls/estimatedUsd are the callers' calls, which the spending cap
  // counts. owner* are the owner's own calls (UNLIMITED_NUMBERS and
  // RECORD_NUMBERS), tracked apart: they skip the cap and, unless
  // OWNER_COUNTS_TOWARD_CAP is on, don't use it up either.
  monthSpend(month = this.monthKey()) {
    const m = (this.usage.data.months || {})[month] || { minutes: 0, calls: 0 };
    const ownerMinutes = m.ownerMinutes || 0;
    const cost = this.cfg.costPerMinuteUsd;
    const countOwner = this.cfg.ownerCountsTowardCap;
    const minutes = round(m.minutes + (countOwner ? ownerMinutes : 0));
    return {
      month,
      minutes,
      calls: m.calls + (countOwner ? m.ownerCalls || 0 : 0),
      estimatedUsd: round(minutes * cost),
      ownerMinutes,
      ownerCalls: m.ownerCalls || 0,
      ownerEstimatedUsd: round(ownerMinutes * cost),
      totalEstimatedUsd: round((m.minutes + ownerMinutes) * cost),
      alerted: Boolean(m.alerted),
    };
  }

  isOwner(phone) {
    return this.unlimited(phone) || (this.cfg.recordNumbers || []).includes(phone);
  }

  // Adds a finished call to this month's totals. Returns the month's numbers
  // and whether this call just crossed the alert level.
  addToMonth(minutes, owner = false) {
    const months = (this.usage.data.months ||= {});
    const m = (months[this.monthKey()] ||= { minutes: 0, calls: 0 });
    if (owner) {
      m.ownerMinutes = round((m.ownerMinutes || 0) + minutes);
      m.ownerCalls = (m.ownerCalls || 0) + 1;
    } else {
      m.minutes = round(m.minutes + minutes);
      m.calls += 1;
    }
    const spend = this.monthSpend();
    let crossed = false;
    if (this.cfg.spendAlertUsd > 0 && spend.estimatedUsd >= this.cfg.spendAlertUsd && !m.alerted) {
      m.alerted = true;
      crossed = true;
    }
    this.usage.save();
    return { ...spend, crossed };
  }

  callStarted(callSid, key, { owner = false } = {}) {
    this.active.set(callSid, { started: this.now().getTime(), key, owner });
  }

  callEnded(callSid) {
    const a = this.active.get(callSid);
    if (!a) return 0;
    this.active.delete(callSid);
    const minutes = Math.max(0, (this.now().getTime() - a.started) / 60000);
    const today = dayKey(this.now(), this.cfg.timeZone);
    const day = (this.usage.data.days[today] ||= { line: 0, callers: {} });
    day.line = round(day.line + minutes);
    day.callers[a.key] = round((day.callers[a.key] || 0) + minutes);
    const spend = this.addToMonth(minutes, a.owner);
    if (spend.crossed && this.onSpendAlert) this.onSpendAlert(spend);
    return minutes;
  }

  flush() {
    this.callers.flush();
    this.usage.flush();
    this.news.flush();
  }
}

function round(n) {
  return Math.round(n * 100) / 100;
}
