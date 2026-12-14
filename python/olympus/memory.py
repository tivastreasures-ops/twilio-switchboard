"""Caller memory, spending caps and the shared news counters (see
src/memory.js).

Privacy: phone numbers are never stored. Each caller is keyed by an HMAC of
their number with MEMORY_SECRET. Callers are not recorded and their
transcripts are not saved (except the owner's own production numbers, see
production.py).
"""

from __future__ import annotations

import hashlib
import hmac
import math
import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .content import CONTENT
from .store import JsonStore
from .util import iso, round2

MAX_NOTES = 6
MAX_NOTE_CHARS = 120

# The only shared events. Fixed list, so one caller's words never reach another.
EVENTS: dict = CONTENT["events"]


def day_key(d: datetime, tz: str) -> str:
    return d.astimezone(ZoneInfo(tz)).strftime("%Y-%m-%d")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class LineState:
    def __init__(self, cfg, now=None):
        self.cfg = cfg
        self.now = now or _utcnow
        self.callers = JsonStore(os.path.join(cfg.data_dir, "callers.json"), {})
        self.usage = JsonStore(os.path.join(cfg.data_dir, "usage.json"), {"days": {}})
        self.news = JsonStore(os.path.join(cfg.data_dir, "news.json"), {"days": {}})
        self.active: dict = {}  # callSid -> {started, key, owner, allowed}
        self.on_spend_alert = None
        self.prune_old()

    def caller_key(self, phone) -> str:
        return hmac.new(self.cfg.memory_secret.encode(), str(phone or "unknown").encode(), hashlib.sha256).hexdigest()[:32]

    # ---------- memory ----------

    def recall(self, key):
        if not self.cfg.memory_enabled:
            return None
        return self.callers.data.get(key)

    def touch_caller(self, key, operator_id):
        if not self.cfg.memory_enabled:
            return
        today = day_key(self.now(), self.cfg.time_zone)
        c = self.callers.data.get(key) or {"calls": 0, "met": [], "found": [], "notes": [], "last": None, "lastWith": None}
        c["calls"] += 1
        c["last"] = today
        c["lastWith"] = c.get("lastWith") or operator_id
        self.callers.data[key] = c
        self.callers.save()

    def met_character(self, key, id):
        c = self.callers.data.get(key)
        if not c:
            return
        if id not in c["met"]:
            c["met"].append(id)
        c["lastWith"] = id
        self.callers.save()

    def found_secret(self, key, secret):
        c = self.callers.data.get(key)
        if not c or secret in c["found"]:
            return
        c["found"].append(secret)
        self.callers.save()

    def remember(self, key, note) -> bool:
        c = self.callers.data.get(key)
        if not c:
            return False
        clean = re.sub(r"\s+", " ", str(note)).strip()[:MAX_NOTE_CHARS]
        if not clean:
            return False
        c["notes"].append(clean)
        if len(c["notes"]) > MAX_NOTES:
            del c["notes"][: len(c["notes"]) - MAX_NOTES]
        self.callers.save()
        return True

    def forget(self, key):
        self.callers.data.pop(key, None)
        self.callers.save()

    def prune_old(self):
        cutoff = self.now() - timedelta(days=self.cfg.memory_retention_days)
        cutoff_key = day_key(cutoff, self.cfg.time_zone)
        for k in list(self.callers.data.keys()):
            c = self.callers.data[k]
            if not c.get("last") or c["last"] < cutoff_key:
                del self.callers.data[k]
        self.callers.save()
        for store in (self.usage, self.news):
            days = store.data.setdefault("days", {})
            for d in list(days.keys()):
                if d < cutoff_key:
                    del days[d]
            store.save()

    # ---------- shared news ----------

    def log_event(self, event) -> bool:
        if event not in EVENTS:
            return False
        today = day_key(self.now(), self.cfg.time_zone)
        day = self.news.data["days"].setdefault(today, {})
        day[event] = day.get(event, 0) + 1
        self.news.save()
        return True

    def todays_news(self) -> list[str]:
        today = day_key(self.now(), self.cfg.time_zone)
        day = self.news.data["days"].get(today) or {}
        return [f"{n} {EVENTS[e]} today" for e, n in day.items()]

    # ---------- spending caps ----------

    def unlimited(self, phone) -> bool:
        return phone in self.cfg.unlimited_numbers

    def minutes_used(self, key):
        today = day_key(self.now(), self.cfg.time_zone)
        day = self.usage.data["days"].get(today) or {"line": 0, "callers": {}}
        return {"line": day["line"], "caller": day["callers"].get(key, 0)}

    def check_caps(self, phone, key):
        """None if the call may go ahead, or a reason string. A limit set to 0
        is off. The owner's numbers skip every check, the spending cap too."""
        if self.unlimited(phone):
            return None
        cfg = self.cfg
        if self.spend_stopped():
            return "spend_stop"
        if cfg.max_concurrent_calls > 0 and len(self.active) >= cfg.max_concurrent_calls:
            return "busy"
        used = self.minutes_used(key)
        if cfg.line_daily_minutes > 0 and used["line"] >= cfg.line_daily_minutes:
            return "line_closed"
        if cfg.caller_daily_minutes > 0 and used["caller"] >= cfg.caller_daily_minutes:
            return "caller_limit"
        return None

    def spend_stopped(self) -> bool:
        """True when this month's spending cap is reached, by the server's own
        estimate or because a Twilio usage trigger reported real spend."""
        if self.twilio_stop():
            return True
        return self.budget_minutes() - self.grace_minutes() < 1

    def budget_minutes(self, exclude_call_sid=None) -> float:
        """Call minutes left under SPEND_HARD_STOP_USD this month, after finished
        calls and the minutes held for calls in progress. inf with no cap."""
        stop, cost = self.cfg.spend_hard_stop_usd, self.cfg.cost_per_minute_usd
        if not (stop and stop > 0) or not (cost and cost > 0):
            return math.inf
        held = 0.0
        for sid, a in self.active.items():
            if sid == exclude_call_sid or (a.get("owner") and not self.cfg.owner_counts_toward_cap):
                continue
            allowed = a.get("allowed")
            held += (allowed if allowed is not None else (self.cfg.max_call_minutes or 0)) + self.grace_minutes()
        return stop / cost - self.month_spend()["minutes"] - held

    def grace_minutes(self) -> float:
        """A call past its time limit gets this long to say goodbye."""
        g = getattr(self.cfg, "hard_stop_grace_ms", None)
        return (45000 if g is None else g) / 60000

    def allowed_minutes(self, phone, key, call_sid=None) -> float:
        cfg = self.cfg
        mx = cfg.max_call_minutes if cfg.max_call_minutes > 0 else 60
        minutes = mx
        if not self.unlimited(phone):
            used = self.minutes_used(key)
            left = [mx, self.budget_minutes(call_sid) - self.grace_minutes()]
            if cfg.line_daily_minutes > 0:
                left.append(cfg.line_daily_minutes - used["line"])
            if cfg.caller_daily_minutes > 0:
                left.append(cfg.caller_daily_minutes - used["caller"])
            minutes = max(min(1, mx), min(left))
        a = call_sid and self.active.get(call_sid)
        if a:
            a["allowed"] = minutes
        return minutes

    # ---------- Twilio usage trigger (backstop) ----------

    def _month(self, create=False):
        months = self.usage.data.setdefault("months", {}) if create else (self.usage.data.get("months") or {})
        if create:
            return months.setdefault(self.month_key(), {"minutes": 0, "calls": 0})
        return months.get(self.month_key())

    def set_twilio_stop(self, info: dict):
        m = self._month(create=True)
        m["twilioStop"] = {"at": iso(self.now()), **info}
        self.usage.save()

    def twilio_stop(self):
        return (self._month() or {}).get("twilioStop")

    def reopen(self):
        m = self._month()
        if m and m.get("twilioStop"):
            del m["twilioStop"]
            self.usage.save()

    # ---------- monthly spending watch ----------

    def month_key(self) -> str:
        return day_key(self.now(), self.cfg.time_zone)[:7]

    def month_spend(self, month=None) -> dict:
        """minutes/calls/estimatedUsd count toward the cap; owner* are the
        owner's own calls, tracked apart."""
        month = month or self.month_key()
        m = (self.usage.data.get("months") or {}).get(month) or {"minutes": 0, "calls": 0}
        owner_minutes = m.get("ownerMinutes", 0)
        cost = self.cfg.cost_per_minute_usd
        count_owner = self.cfg.owner_counts_toward_cap
        minutes = round2(m["minutes"] + (owner_minutes if count_owner else 0))
        return {
            "month": month,
            "minutes": minutes,
            "calls": m["calls"] + (m.get("ownerCalls", 0) if count_owner else 0),
            "estimatedUsd": round2(minutes * cost),
            "ownerMinutes": owner_minutes,
            "ownerCalls": m.get("ownerCalls", 0),
            "ownerEstimatedUsd": round2(owner_minutes * cost),
            "totalEstimatedUsd": round2((m["minutes"] + owner_minutes) * cost),
            "alerted": bool(m.get("alerted")),
        }

    def is_owner(self, phone) -> bool:
        return self.unlimited(phone) or phone in (self.cfg.record_numbers or [])

    def add_to_month(self, minutes, owner=False) -> dict:
        m = self._month(create=True)
        if owner:
            m["ownerMinutes"] = round2(m.get("ownerMinutes", 0) + minutes)
            m["ownerCalls"] = m.get("ownerCalls", 0) + 1
        else:
            m["minutes"] = round2(m["minutes"] + minutes)
            m["calls"] += 1
        spend = self.month_spend()
        crossed = False
        if self.cfg.spend_alert_usd > 0 and spend["estimatedUsd"] >= self.cfg.spend_alert_usd and not m.get("alerted"):
            m["alerted"] = True
            crossed = True
        self.usage.save()
        return {**spend, "crossed": crossed}

    def call_started(self, call_sid, key, owner=False):
        self.active[call_sid] = {"started": self.now().timestamp() * 1000, "key": key, "owner": owner}

    def call_ended(self, call_sid) -> float:
        a = self.active.pop(call_sid, None)
        if not a:
            return 0
        minutes = max(0.0, (self.now().timestamp() * 1000 - a["started"]) / 60000)
        today = day_key(self.now(), self.cfg.time_zone)
        day = self.usage.data["days"].setdefault(today, {"line": 0, "callers": {}})
        day["line"] = round2(day["line"] + minutes)
        day["callers"][a["key"]] = round2(day["callers"].get(a["key"], 0) + minutes)
        spend = self.add_to_month(minutes, a["owner"])
        if spend["crossed"] and self.on_spend_alert:
            self.on_spend_alert(spend)
        return minutes

    def flush(self):
        self.callers.flush()
        self.usage.flush()
        self.news.flush()
