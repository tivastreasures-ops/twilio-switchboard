"""Cleans the AI's words before they're spoken (see src/speech.js)."""

from __future__ import annotations

import re

from .util import js_round

EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")


class SpeechFilter:
    def __init__(self, allow_tags: bool = False):
        self.allow_tags = allow_tags
        self.in_bracket = False
        self.in_stars = False
        self.started = False

    def push(self, piece: str) -> str:
        out = []
        for ch in piece:
            if ch == "*":
                self.in_stars = not self.in_stars
                continue
            if self.in_stars:
                continue
            if not self.allow_tags:
                if ch == "[":
                    self.in_bracket = True
                    continue
                if self.in_bracket:
                    if ch == "]":
                        self.in_bracket = False
                    continue
            if ch in "#_`":
                continue
            out.append(ch)
        text = EMOJI.sub("", "".join(out))
        if not self.started:
            text = text.lstrip()
            if text:
                self.started = True
        return text

    def flush(self) -> str:
        return ""


def estimate_speech_ms(text: str) -> int:
    """Rough time the voice needs to say a line on the phone: about 12
    characters a second, plus 1.5 seconds for the phone line's delay. Kept on
    the slow side, so the silence clock starts only after the caller has
    really heard the whole line."""
    return js_round(len(str(text)) / 12 * 1000) + 1500
