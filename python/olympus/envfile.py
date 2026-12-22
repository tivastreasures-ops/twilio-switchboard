"""Reads settings from a .env file before the app starts.

PythonAnywhere's ASGI websites are started from one command and have no page
for environment variables, so the settings live in a file instead. The file
is ENV_FILE if that is set, otherwise python/.env, otherwise the repo's .env.
Lines are NAME=value; blank lines and lines starting with # are skipped, and
values may be wrapped in single or double quotes. A variable that is already
set in the real environment is never replaced."""

from __future__ import annotations

import os
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def candidates() -> list[Path]:
    if os.environ.get("ENV_FILE"):
        return [Path(os.environ["ENV_FILE"]).expanduser()]
    return [_HERE.parent / ".env", _HERE.parents[1] / ".env"]


def parse(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, value = line.split("=", 1)
        name, value = name.strip(), value.strip()
        if not name:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        out[name] = value
    return out


def load(paths: list[Path] | None = None) -> Path | None:
    """Loads the first file that exists. Returns its path, or None."""
    for path in paths if paths is not None else candidates():
        if path.is_file():
            for name, value in parse(path.read_text(encoding="utf-8")).items():
                os.environ.setdefault(name, value)
            return path
    return None
