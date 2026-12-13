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
    this.active = new Map(); // callSid -> { started, key }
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
  // 0 is off.
  checkCaps(phone, key) {
    if (this.unlimited(phone)) return null;
    const { maxConcurrentCalls, lineDailyMinutes, callerDailyMinutes, spendHardStopUsd } = this.cfg;
    if (maxConcurrentCalls > 0 && this.active.size >= maxConcurrentCalls) return "busy";
    if (spendHardStopUsd > 0 && this.monthSpend().estimatedUsd >= spendHardStopUsd) return "spend_stop";
    const used = this.minutesUsed(key);
    if (lineDailyMinutes > 0 && used.line >= lineDailyMinutes) return "line_closed";
    if (callerDailyMinutes > 0 && used.caller >= callerDailyMinutes) return "caller_limit";
    return null;
  }

  // Minutes this call may run, given today's caps.
  allowedMinutes(phone, key) {
    const max = this.cfg.maxCallMinutes > 0 ? this.cfg.maxCallMinutes : 60;
    if (this.unlimited(phone)) return max;
    const used = this.minutesUsed(key);
    const left = [max];
    if (this.cfg.lineDailyMinutes > 0) left.push(this.cfg.lineDailyMinutes - used.line);
    if (this.cfg.callerDailyMinutes > 0) left.push(this.cfg.callerDailyMinutes - used.caller);
    return Math.max(Math.min(1, max), Math.min(...left));
  }

  // ---------- monthly spending watch ----------

  monthKey() {
    return dayKey(this.now(), this.cfg.timeZone).slice(0, 7);
  }

  monthSpend(month = this.monthKey()) {
    const m = (this.usage.data.months || {})[month] || { minutes: 0, calls: 0 };
    return { month, minutes: m.minutes, calls: m.calls, estimatedUsd: round(m.minutes * this.cfg.costPerMinuteUsd), alerted: Boolean(m.alerted) };
  }

  // Adds a finished call to this month's total. Returns the month's numbers
  // and whether this call just crossed the alert level.
  addToMonth(minutes) {
    const months = (this.usage.data.months ||= {});
    const m = (months[this.monthKey()] ||= { minutes: 0, calls: 0 });
    m.minutes = round(m.minutes + minutes);
    m.calls += 1;
    const spend = this.monthSpend();
    let crossed = false;
    if (this.cfg.spendAlertUsd > 0 && spend.estimatedUsd >= this.cfg.spendAlertUsd && !m.alerted) {
      m.alerted = true;
      crossed = true;
    }
    this.usage.save();
    return { ...spend, crossed };
  }

  callStarted(callSid, key) {
    this.active.set(callSid, { started: this.now().getTime(), key });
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
    const spend = this.addToMonth(minutes);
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
