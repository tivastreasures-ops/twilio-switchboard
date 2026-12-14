"""A tiny JSON-file store (see src/store.js). Saves are debounced and atomic
(write to a temp file, then rename)."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys


class JsonStore:
    def __init__(self, file: str, initial):
        self.file = file
        self.data = initial
        self._timer = None
        try:
            with open(file, encoding="utf-8") as f:
                self.data = json.load(f)
        except FileNotFoundError:
            pass
        except Exception as err:  # noqa: BLE001
            print(f"store: could not read {file}, starting empty: {err}", file=sys.stderr)

    def save(self):
        if self._timer:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.flush()
            return
        self._timer = loop.call_later(0.25, self._fire)

    def _fire(self):
        self._timer = None
        self.flush()

    def flush(self):
        if self._timer:
            self._timer.cancel()
            self._timer = None
        os.makedirs(os.path.dirname(self.file) or ".", exist_ok=True)
        tmp = f"{self.file}.{secrets.token_hex(4)}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, self.file)
