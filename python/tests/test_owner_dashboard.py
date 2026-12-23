"""The owner dashboard at /owner (password login, signed cookie), the spoken
recording notice, the live page behind the same login, and the setup command
that writes the owner's number and password hash into .env."""

import re
import time

import httpx

from helpers import FakeCall, app_running, get, post_signed
from olympus import owner_setup
from olympus.owner import COOKIE, OwnerAuth, check_password, hash_password

OWNER = "+15550004242"
PASSWORD = "lamp-lights-2026"
HASH = hash_password(PASSWORD, iterations=1000)


def owner_settings(**extra):
    return dict(owner_password_hash=HASH, session_secret="test-session-secret", record_numbers=[OWNER], showcase_numbers=[OWNER], **extra)


async def login(app, password=PASSWORD, origin=None, headers=None):
    headers = dict(headers or {})
    if origin:
        headers["origin"] = origin
    async with httpx.AsyncClient() as client:
        r = await client.post(app.cfg.public_base_url + "/owner/login", data={"password": password}, headers=headers, follow_redirects=False)
    return r


def cookie_from(r) -> str:
    m = re.search(COOKIE + r"=([^;]+)", r.headers.get("set-cookie", ""))
    return m.group(1) if m else ""


def test_password_hash_checks_and_never_contains_the_password():
    assert PASSWORD not in HASH and HASH.startswith("pbkdf2_sha256$1000$")
    assert check_password(PASSWORD, HASH)
    assert not check_password("lamp-lights-2025", HASH)
    assert not check_password(PASSWORD, "garbage")


def test_cookie_is_signed_expires_and_dies_when_the_password_changes():
    now = [1_000_000.0]
    auth = OwnerAuth(HASH, "s3cret", session_days=1, clock=lambda: now[0])
    c = auth.make_cookie_value()
    assert auth.valid_cookie(c)
    exp, nonce, sig = c.split(".")
    assert not auth.valid_cookie(f"{int(exp) + 999}.{nonce}.{sig}"), "tampered expiry"
    assert not OwnerAuth(HASH, "other-secret", clock=lambda: now[0]).valid_cookie(c), "other secret"
    assert not OwnerAuth(hash_password("new-password-x", iterations=1000), "s3cret", clock=lambda: now[0]).valid_cookie(c), "password changed"
    now[0] += 86401
    assert not auth.valid_cookie(c), "expired"


def test_five_wrong_passwords_lock_that_address_for_fifteen_minutes():
    now = [0.0]
    auth = OwnerAuth(HASH, "s", clock=lambda: now[0])
    for _ in range(5):
        assert auth.try_login("nope", "1.2.3.4") == "wrong"
    assert auth.try_login(PASSWORD, "1.2.3.4") == "locked"
    assert auth.try_login(PASSWORD, "5.6.7.8") == "ok", "another address can still log in"
    now[0] += 15 * 60 + 1
    assert auth.try_login(PASSWORD, "1.2.3.4") == "ok"


async def test_dashboard_is_off_without_a_password_hash():
    async with app_running() as app:
        assert (await get(app, "/owner")).status_code == 404
        assert (await get(app, "/owner/data")).status_code == 404


async def test_login_then_dashboard_recordings_usage_and_live_page_open_with_the_cookie_only():
    async with app_running(**owner_settings()) as app:
        r = await get(app, "/owner")
        assert r.status_code == 200 and 'type="password"' in r.text and "Recorded calls" not in r.text
        assert r.headers["cache-control"] == "no-store" and r.headers["x-frame-options"] == "DENY"
        assert (await get(app, "/owner/data")).status_code == 401
        assert (await get(app, "/live")).status_code == 404
        assert (await get(app, "/usage")).status_code == 404

        bad = await login(app, "wrong-password")
        assert bad.status_code == 401 and "Wrong password" in bad.text and not cookie_from(bad)
        assert (await login(app, origin="https://evil.example")).status_code == 403

        ok = await login(app, origin=app.cfg.public_base_url)
        assert ok.status_code == 303 and ok.headers["location"] == "/owner"
        sc = ok.headers["set-cookie"]
        assert "HttpOnly" in sc and "SameSite=Strict" in sc and "Max-Age=2592000" in sc
        assert "Secure" not in sc, "plain http in tests; Secure is added on https"
        jar = {"cookie": f"{COOKIE}={cookie_from(ok)}"}

        page = await get(app, "/owner", headers=jar)
        assert "Recorded calls" in page.text and "Live transcript" in page.text
        data = (await get(app, "/owner/data", headers=jar)).json()
        assert set(data) >= {"line", "spend", "playtests", "recordings", "days", "memory", "settings"}
        assert data["settings"]["ownerNumbers"] == ["\u2022" * 8 + "4242"], "owner number is masked"
        assert OWNER not in (await get(app, "/owner/data", headers=jar)).text
        assert (await get(app, "/usage", headers=jar)).status_code == 200
        assert (await get(app, "/production", headers=jar)).json() == {"calls": []}
        live = await get(app, "/live", headers=jar)
        assert live.status_code == 200 and "EventSource" in live.text

        async with httpx.AsyncClient() as client:
            out = await client.post(app.cfg.public_base_url + "/owner/logout", headers=jar, follow_redirects=False)
        assert out.status_code == 303 and "Max-Age=0" in out.headers["set-cookie"]


async def test_owners_call_starts_with_the_recording_notice_and_shows_up_on_the_dashboard():
    async with app_running(**owner_settings()) as app:
        stranger = FakeCall(app, "+15550007777")
        await stranger.ring()
        assert "being recorded" not in stranger.twiml

        call = FakeCall(app, OWNER)
        await call.ring()
        assert re.search(r'welcomeGreeting="Heads up, this call is being recorded\. Olympus Switchboard', call.twiml)
        assert "<Gather" not in call.twiml, "the owner skips the robocall guard"
        await call.connect()
        assert app._showcase_for(OWNER) is not None, "owner's calls go to the live page"
        await call.say("can I talk to Sunny?", 2)
        await post_signed(app, "/action", {"CallSid": call.call_sid})
        await call.hangup()

        ok = await login(app)
        jar = {"cookie": f"{COOKIE}={cookie_from(ok)}"}
        data = (await get(app, "/owner/data", headers=jar)).json()
        [rec] = data["recordings"]
        assert rec["status"] == "ended" and "transcript.txt" in rec["files"] and "Phaethon" in rec["characters"]
        assert rec["durationSec"] is not None
        assert data["playtests"]["characters"]["Phaethon"] == 1
        assert data["spend"]["ownerCalls"] == 1, "the owner's call is tracked apart from the cap"
        t = await get(app, f"/production/{rec['folder']}/transcript.json", headers=jar)
        assert t.status_code == 200 and t.json()["lines"][0]["text"].startswith("Heads up, this call is being recorded.")


async def test_recording_notice_can_be_reworded():
    async with app_running(**owner_settings(recording_notice="This call is recorded for the show.")) as app:
        call = FakeCall(app, OWNER)
        await call.ring()
        assert 'welcomeGreeting="This call is recorded for the show. Olympus' in call.twiml


def test_setup_normalizes_us_numbers():
    assert owner_setup.normalize_number("(310) 555-1234") == "+13105551234"
    assert owner_setup.normalize_number("1 310 555 1234") == "+13105551234"
    assert owner_setup.normalize_number("+44 20 7946 0958") == "+442079460958"
    assert owner_setup.normalize_number("555-1234") is None


def test_setup_writes_number_and_hash_keeps_everything_else(tmp_path, capsys):
    env = tmp_path / ".env"
    env.write_text("APP_ENV=production\nTWILIO_AUTH_TOKEN=keepme\nSESSION_SECRET=already-here\nRECORD_NUMBERS=\n")
    answers = iter(["310 555 1234"])
    secrets_ = iter(["short", "short", "a-long-password", "a-long-password"])
    owner_setup.main([], ask=lambda _: next(answers), ask_secret=lambda _: next(secrets_), env_path=env)
    text = env.read_text()
    assert "TWILIO_AUTH_TOKEN=keepme" in text and "SESSION_SECRET=already-here" in text
    assert text.count("RECORD_NUMBERS=") == 1 and "RECORD_NUMBERS=+13105551234" in text
    assert "UNLIMITED_NUMBERS=+13105551234" in text and "SHOWCASE_NUMBERS=+13105551234" in text
    assert re.search(r"ADMIN_KEY=\S{20,}", text)
    h = re.search(r"OWNER_PASSWORD_HASH=(\S+)", text).group(1)
    assert check_password("a-long-password", h)
    out = capsys.readouterr().out
    assert "a-long-password" not in out and h not in out and "1234" in out
    assert (env.stat().st_mode & 0o777) == 0o600

    secrets_ = iter(["another-password", "another-password"])
    owner_setup.main(["--password-only"], ask=lambda _: "never asked", ask_secret=lambda _: next(secrets_), env_path=env)
    text2 = env.read_text()
    assert "RECORD_NUMBERS=+13105551234" in text2
    assert check_password("another-password", re.search(r"OWNER_PASSWORD_HASH=(\S+)", text2).group(1))


async def test_a_real_browser_form_post_logs_in_even_with_origin_null():
    """Chrome sends "Origin: null" on a form post from a page with a strict
    referrer policy; Sec-Fetch-Site says it came from the dashboard itself."""
    async with app_running(**owner_settings()) as app:
        r = await get(app, "/owner")
        assert r.headers["referrer-policy"] == "same-origin"
        ok = await login(app, headers={"origin": "null", "sec-fetch-site": "same-origin", "sec-fetch-mode": "navigate"})
        assert ok.status_code == 303 and cookie_from(ok)
        typed = await login(app, headers={"sec-fetch-site": "none"})
        assert typed.status_code == 303
        assert (await login(app, headers={"origin": "https://evil.example", "sec-fetch-site": "cross-site"})).status_code == 403
        assert (await login(app, headers={"sec-fetch-site": "same-site"})).status_code == 403
        assert (await login(app, headers={"origin": "null"})).status_code == 403
        jar = {"cookie": f"{COOKIE}={cookie_from(ok)}", "origin": "null", "sec-fetch-site": "same-origin"}
        async with httpx.AsyncClient() as client:
            out = await client.post(app.cfg.public_base_url + "/owner/logout", headers=jar, follow_redirects=False)
        assert out.status_code == 303
