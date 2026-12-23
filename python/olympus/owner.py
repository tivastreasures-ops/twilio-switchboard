"""The owner's private dashboard: one bookmarkable address, /owner, behind a
password login.

- The password is never stored, only a salted PBKDF2-SHA256 hash
  (OWNER_PASSWORD_HASH in .env, written by `python -m olympus.owner_setup`).
- A login sets a signed, HttpOnly, SameSite=Strict cookie (Secure on https)
  that lasts OWNER_SESSION_DAYS. It is signed with SESSION_SECRET and tied to
  the current password hash, so changing the password signs every browser out.
- Failed logins are slowed down: 5 per address and 20 in all per 15 minutes.
- The same login opens /usage, /production (recordings and transcripts) and
  /live, so no key ever has to go in an address."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time

COOKIE = "olympus_owner"
PBKDF2_ITERATIONS = 390000
WINDOW_S = 15 * 60
MAX_PER_ADDRESS = 5
MAX_IN_ALL = 20


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${_b64(salt)}${_b64(dk)}"


def check_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt, want = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        got = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), _unb64(salt), int(iters))
        return hmac.compare_digest(got, _unb64(want))
    except (ValueError, TypeError):
        return False


class OwnerAuth:
    def __init__(self, password_hash: str, session_secret: str, session_days: float = 30, clock=time.time):
        self.password_hash = password_hash or ""
        self.secret = (session_secret or "").encode()
        self.session_s = max(60, int(float(session_days) * 86400))
        self.clock = clock
        self.failures: list[tuple[float, str]] = []

    @property
    def enabled(self) -> bool:
        return bool(self.password_hash and self.secret)

    def _sig(self, body: str) -> str:
        bound = hashlib.sha256(self.password_hash.encode()).hexdigest()[:16]
        return _b64(hmac.new(self.secret, f"{body}.{bound}".encode(), hashlib.sha256).digest())

    def make_cookie_value(self) -> str:
        body = f"{int(self.clock()) + self.session_s}.{secrets.token_hex(8)}"
        return f"{body}.{self._sig(body)}"

    def valid_cookie(self, value) -> bool:
        if not self.enabled or not value:
            return False
        try:
            exp, nonce, sig = str(value).split(".")
            body = f"{exp}.{nonce}"
            if not hmac.compare_digest(sig, self._sig(body)):
                return False
            return int(exp) > self.clock()
        except ValueError:
            return False

    def logged_in(self, request) -> bool:
        return self.valid_cookie(request.cookies.get(COOKIE))

    # ---------- login attempts ----------

    def _recent(self):
        cutoff = self.clock() - WINDOW_S
        self.failures = [f for f in self.failures if f[0] >= cutoff]
        return self.failures

    def locked(self, address: str) -> bool:
        recent = self._recent()
        return len(recent) >= MAX_IN_ALL or sum(1 for _, a in recent if a == address) >= MAX_PER_ADDRESS

    def try_login(self, password: str, address: str) -> str:
        """"ok", "wrong" or "locked"."""
        if not self.enabled:
            return "wrong"
        if self.locked(address):
            return "locked"
        if check_password(password or "", self.password_hash):
            return "ok"
        self.failures.append((self.clock(), address))
        return "wrong"


def cookie_header(value: str, max_age: int, secure: bool) -> str:
    parts = [f"{COOKIE}={value}", "Path=/", f"Max-Age={max_age}", "HttpOnly", "SameSite=Strict"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; media-src 'self'; frame-ancestors 'none'; form-action 'self'",
}

_STYLE = """
  :root { --bg:#0e1020; --panel:#171a33; --text:#f4f1e8; --muted:#a9a6c2; --gold:#e7c35a; --line:#2a2e55; --bad:#ff8a80; --good:#7fd3c4; }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--text); font:16px/1.5 system-ui, -apple-system, Segoe UI, sans-serif; }
  header { padding:18px 22px; border-bottom:1px solid var(--line); display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap; }
  h1 { margin:0; font:600 20px Georgia, serif; letter-spacing:.06em; color:var(--gold); }
  h2 { font:600 15px system-ui; text-transform:uppercase; letter-spacing:.1em; color:var(--gold); margin:0 0 10px; }
  main { padding:18px 22px 60px; max-width:1000px; margin:0 auto; display:grid; gap:16px; }
  section { background:var(--panel); border-radius:14px; padding:16px 18px; }
  .stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; }
  .stat b { display:block; font-size:22px; } .stat span { color:var(--muted); font-size:13px; }
  table { width:100%; border-collapse:collapse; font-size:14px; } th, td { text-align:left; padding:6px 8px; border-bottom:1px solid var(--line); vertical-align:top; }
  th { color:var(--muted); font-weight:500; }
  a, button.link { color:var(--gold); } button { font:inherit; cursor:pointer; }
  button.link { background:none; border:0; padding:0; text-decoration:underline; }
  .muted { color:var(--muted); } .bad { color:var(--bad); } .good { color:var(--good); }
  pre { white-space:pre-wrap; background:#0b0d1a; padding:12px; border-radius:10px; max-height:420px; overflow:auto; font-size:14px; }
  form.login { max-width:340px; margin:80px auto; background:var(--panel); padding:24px; border-radius:14px; display:grid; gap:12px; }
  input { font:inherit; padding:10px; border-radius:8px; border:1px solid var(--line); background:#0b0d1a; color:var(--text); }
  .btn { background:var(--gold); color:#1b1b1b; border:0; padding:10px 14px; border-radius:8px; font-weight:600; }
  audio { width:100%; margin-top:6px; }
"""


def login_page(message: str = "") -> str:
    from html import escape

    note = f'<p class="bad">{escape(message)}</p>' if message else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Olympus Switchboard: owner</title><style>{_STYLE}</style></head>
<body><form class="login" method="post" action="/owner/login">
<h1>OLYMPUS SWITCHBOARD</h1><p class="muted">Owner dashboard</p>{note}
<input type="password" name="password" autocomplete="current-password" placeholder="Password" required autofocus>
<button class="btn" type="submit">Log in</button>
</form></body></html>"""


DASHBOARD_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Olympus Switchboard: owner</title><style>@@STYLE@@</style></head>
<body>
<header><h1>OLYMPUS SWITCHBOARD</h1>
<span><a href="/live" target="_blank" rel="noopener">Live transcript</a> &nbsp;
<form method="post" action="/owner/logout" style="display:inline"><button class="link" type="submit">Log out</button></form></span></header>
<main>
<section><h2>Line now</h2><div class="stats" id="line"></div></section>
<section><h2>Spending this month (estimate)</h2><div class="stats" id="spend"></div><p class="muted" id="spendnote"></p></section>
<section><h2>Playtests (your own calls)</h2><div class="stats" id="play"></div></section>
<section><h2>Recorded calls</h2><div id="recs" class="muted">Loading...</div><div id="viewer"></div></section>
<section><h2>Usage by day</h2><div id="days"></div></section>
<section><h2>Settings in use</h2><div id="settings"></div></section>
</main>
<script>
const $ = (id) => document.getElementById(id);
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; };
function stats(box, items) { box.replaceChildren(...items.map(([label, value, cls]) => { const d = el("div", null, "stat"); d.append(el("b", value, cls), el("span", label)); return d; })); }
const usd = (n) => n == null ? "none" : "$" + Number(n).toFixed(2);
const mins = (n) => n == null ? "-" : Number(n).toFixed(1) + " min";
const dur = (s) => s == null ? "-" : Math.floor(s / 60) + ":" + String(Math.round(s % 60)).padStart(2, "0");
const when = (iso) => iso ? new Date(iso).toLocaleString() : "-";
function table(rows, head) {
  const t = el("table"); const tr = el("tr"); head.forEach((h) => tr.append(el("th", h))); t.append(tr);
  rows.forEach((r) => { const row = el("tr"); r.forEach((c) => { const td = el("td"); if (c instanceof Node) td.append(c); else td.textContent = c; row.append(td); }); t.append(row); });
  return t;
}
async function showTranscript(folder) {
  const v = $("viewer"); v.replaceChildren(el("p", "Loading transcript...", "muted"));
  const r = await fetch("/production/" + encodeURIComponent(folder) + "/transcript.json", { credentials: "same-origin" });
  if (!r.ok) { v.replaceChildren(el("p", "No transcript yet for this call.", "muted")); return; }
  const tr = await r.json();
  const lines = (tr.lines || []).map((l) => "[" + dur(l.t) + "] " + l.speaker + ": " + l.text).join("\\n");
  v.replaceChildren(el("h2", "Transcript " + when(tr.started)), el("pre", lines || "(empty)"));
  v.scrollIntoView({ behavior: "smooth" });
}
async function load() {
  const r = await fetch("/owner/data", { credentials: "same-origin" });
  if (r.status === 401) { location.reload(); return; }
  const d = await r.json();
  stats($("line"), [
    ["Calls on the line", String(d.line.callsNow)],
    ["Line status", d.line.closed ? "Closed" : "Open", d.line.closed ? "bad" : "good"],
    ["Phone number", d.line.phoneNumber || "not set"],
  ]);
  const s = d.spend;
  stats($("spend"), [
    ["Callers (counts toward cap)", usd(s.estimatedUsd) + " / " + mins(s.minutes)],
    ["Your playtests (tracked apart)", usd(s.ownerEstimatedUsd)],
    ["Everything together", usd(s.totalEstimatedUsd)],
    ["Hard cap", usd(s.hardStopAtUsd)],
    ["Alert at", usd(s.alertAtUsd)],
    ["Minutes left under cap", s.minutesLeftUnderCap == null ? "no cap" : String(s.minutesLeftUnderCap)],
  ]);
  $("spendnote").textContent = "Estimated at " + usd(s.costPerMinuteUsd) + " a minute. The Twilio console and the Claude Console show the real charges." + (s.closedBySpendCap ? " The spending cap has closed the line to callers." : "");
  const p = d.playtests;
  const chars = Object.entries(p.characters).sort((a, b) => b[1] - a[1]).map(([n, c]) => n + " (" + c + ")").join(", ") || "none yet";
  stats($("play"), [
    ["Your calls this month", String(s.ownerCalls)],
    ["Your minutes this month", mins(s.ownerMinutes)],
    ["Recorded calls kept", String(p.recordings)],
    ["Callers the line remembers", String(d.memory.callers)],
  ]);
  $("play").append(el("p", "Characters in your recorded calls: " + chars, "muted"));
  const recs = d.recordings;
  if (!recs.length) { $("recs").textContent = "No recorded calls yet. Only calls from your number are recorded."; }
  else {
    $("recs").replaceChildren(table(recs.map((c) => {
      const links = el("div");
      const view = el("button", "Read", "link"); view.onclick = () => showTranscript(c.folder); links.append(view);
      for (const [f, label] of [["transcript.txt", "Text"], ["transcript.json", "JSON"], ["audio.wav", "Audio"]]) {
        if (!c.files.includes(f)) continue;
        const a = el("a", label); a.href = "/production/" + encodeURIComponent(c.folder) + "/" + f; links.append(" \\u00b7 ", a);
      }
      if (c.files.includes("audio.wav")) { const au = el("audio"); au.controls = true; au.preload = "none"; au.src = "/production/" + encodeURIComponent(c.folder) + "/audio.wav"; links.append(au); }
      return [when(c.started), dur(c.durationSec), (c.characters || []).join(", "), c.status === "ended" ? (c.reason || "ended") : (c.status || "-"), links];
    }), ["Started", "Length", "Characters", "Ended by", "Files"]));
  }
  $("days").replaceChildren(table(d.days.map((x) => [x.date, mins(x.minutes), String(x.callers)]), ["Day", "Minutes", "Callers"]));
  const st = d.settings;
  $("settings").replaceChildren(table([
    ["Longest call", st.maxCallMinutes ? st.maxCallMinutes + " min" : "no limit"],
    ["Calls at once", st.maxConcurrentCalls || "no limit"],
    ["Press-a-key robocall guard", st.keypressGate ? "on" : "off"],
    ["Per-caller daily minutes", st.callerDailyMinutes || "off"],
    ["Whole-line daily minutes", st.lineDailyMinutes || "off"],
    ["Your numbers (recorded, no limits)", st.ownerNumbers.join(", ") || "none"],
    ["Recording notice", st.recordingNotice],
  ], ["Setting", "Value"]));
}
load(); setInterval(load, 30000);
</script>
</body></html>"""


def dashboard_page() -> str:
    return DASHBOARD_PAGE.replace("@@STYLE@@", _STYLE)


def mask_number(n: str) -> str:
    return ("\u2022" * max(0, len(n) - 4)) + n[-4:] if n else ""
