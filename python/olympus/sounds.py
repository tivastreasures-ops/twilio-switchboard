"""The switchboard "connecting" sound, made in code: 8 kHz mono WAV."""

from __future__ import annotations

import math
import struct


def _js_round(x: float) -> int:
    """Math.round from JavaScript: halves round up."""
    return math.floor(x + 0.5)


def transfer_wav() -> bytes:
    rate = 8000
    parts = [
        {"f": 0, "ms": 40},
        {"f": 1200, "ms": 25, "click": True},
        {"f": 0, "ms": 60},
        {"f": 880, "ms": 110},
        {"f": 1320, "ms": 140},
        {"f": 0, "ms": 80},
    ]
    samples = []
    for p in parts:
        n = _js_round(rate * p["ms"] / 1000)
        for i in range(n):
            if not p["f"]:
                samples.append(0)
                continue
            env = min(1, i / 40, (n - i) / 40)  # soft edges, no pops
            v = math.sin(2 * math.pi * p["f"] * i / rate) * env * (0.5 if p.get("click") else 0.3)
            samples.append(_js_round(v * 32767))
    data = struct.pack(f"<{len(samples)}h", *samples)
    header = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE" + b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) + b"data" + struct.pack("<I", len(data))
    return header + data
