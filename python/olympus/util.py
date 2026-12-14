"""Small helpers shared by the modules."""

from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone


def js_round(x: float) -> int:
    """Math.round from JavaScript: halves round up (Python's round() doesn't)."""
    return math.floor(x + 0.5)


def round2(n: float) -> float:
    """Two decimal places, the way the Node version rounds money and minutes."""
    v = math.floor(n * 100 + 0.5) / 100
    return int(v) if float(v).is_integer() else v


def iso(d: datetime) -> str:
    """Like JavaScript's toISOString(): UTC with milliseconds and a Z."""
    return d.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def now_ms() -> float:
    return time.time() * 1000


def to_json(data, indent=None) -> str:
    if indent:
        return json.dumps(data, ensure_ascii=False, indent=indent)
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))
