"""Sets up the owner's number and dashboard password in python/.env, on the
host itself, so no secret ever goes through a chat or into git.

    python -m olympus.owner_setup                  # number + password
    python -m olympus.owner_setup --password-only  # change the password

It asks for the owner's phone number (recorded calls, live transcript, no
limits) and a dashboard password (typed twice, never shown). It writes
RECORD_NUMBERS, UNLIMITED_NUMBERS, SHOWCASE_NUMBERS and OWNER_PASSWORD_HASH,
and creates SESSION_SECRET and ADMIN_KEY if they are missing. Every other line
of .env is kept as it was. Changing the password signs out every browser."""

from __future__ import annotations

import getpass
import os
import re
import secrets
import sys
from pathlib import Path

from .owner import hash_password

ENV = Path(__file__).resolve().parent.parent / ".env"


def normalize_number(raw: str) -> str | None:
    """E.164 (+15551234567). A 10-digit US number gets +1 in front."""
    s = re.sub(r"[\s().-]", "", raw or "")
    if re.fullmatch(r"\d{10}", s):
        s = "+1" + s
    elif re.fullmatch(r"1\d{10}", s):
        s = "+" + s
    return s if re.fullmatch(r"\+[1-9]\d{6,14}", s) else None


def update_env(path: Path, values: dict, keep_if_set=()) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    current = {}
    for line in lines:
        m = re.match(r"^\s*([A-Z_][A-Z0-9_]*)=(.*)$", line)
        if m:
            current[m.group(1)] = m.group(2).strip()
    out, done = [], set()
    for line in lines:
        m = re.match(r"^\s*([A-Z_][A-Z0-9_]*)=", line)
        name = m.group(1) if m else None
        if name in values and not (name in keep_if_set and current.get(name)):
            if name not in done:
                out.append(f"{name}={values[name]}")
                done.add(name)
            continue
        out.append(line)
    for name, value in values.items():
        if name not in done and not (name in keep_if_set and current.get(name)):
            out.append(f"{name}={value}")
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def ask_password(ask=getpass.getpass) -> str:
    while True:
        a = ask("Choose a dashboard password (at least 10 characters): ")
        if len(a) < 10:
            print("That's shorter than 10 characters. Try again.")
            continue
        if ask("Type the same password again: ") != a:
            print("Those didn't match. Try again.")
            continue
        return a


def main(argv=None, ask=input, ask_secret=getpass.getpass, env_path: Path = ENV) -> int:
    argv = sys.argv[1:] if argv is None else argv
    values = {}
    if "--password-only" not in argv:
        while True:
            number = normalize_number(ask("Your phone number, the one you'll call from (like 310 555 1234): "))
            if number:
                break
            print("That doesn't look like a phone number. Try again with the area code.")
        values.update({"RECORD_NUMBERS": number, "UNLIMITED_NUMBERS": number, "SHOWCASE_NUMBERS": number})
    values["OWNER_PASSWORD_HASH"] = hash_password(ask_password(ask_secret))
    values["SESSION_SECRET"] = secrets.token_urlsafe(32)
    values["ADMIN_KEY"] = secrets.token_urlsafe(32)
    update_env(env_path, values, keep_if_set=("SESSION_SECRET", "ADMIN_KEY"))
    print(f"Saved to {env_path}. Nothing secret was printed.")
    if "RECORD_NUMBERS" in values:
        print(f"Your number ending in {values['RECORD_NUMBERS'][-4:]} is now recorded (with a spoken notice), shown on the live page and has no limits.")
    print("Restart the site so it takes effect.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
