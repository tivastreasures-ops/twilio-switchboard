"""A scripted stand-in for the AI brain, so the whole call flow can be tested
with no API key and no cost (see src/brain/mock.js for the phrases it knows)."""

from __future__ import annotations

import asyncio
import itertools
import re

from ..cast import CAST, CHARACTER_IDS, day_operator
from ..content import CONTENT
from ..directory import SURPRISE, directory_ids, find_named


def _texts(m) -> list[str]:
    c = m["content"]
    if isinstance(c, str):
        return [c]
    return [b["text"] for b in c if b.get("type") == "text"]


def _last_assistant_text(messages) -> str:
    for m in reversed(messages):
        if m["role"] == "assistant":
            return " ".join(_texts(m))
    return ""


def _menu_names(system) -> str:
    text = "\n".join(b.get("text", "") for b in system) if isinstance(system, list) else str(system)
    hit = re.search(r"Menu if they can't decide: ([^\n]*)", text)
    return hit.group(1) if hit else "surprise me."


def _last_user_text(messages) -> str:
    for m in reversed(messages):
        if m["role"] != "user":
            continue
        parts = _texts(m)
        if parts:
            return " ".join(parts)
    return ""


def _active_character(messages) -> str:
    for m in reversed(messages):
        if m["role"] == "system":
            hit = re.search(r"\(id: (\w+)\)", m["content"])
            if hit:
                return hit.group(1)
    return day_operator()


def _locked_for(target, text) -> bool:
    """Mimics a model that respects hidden lines: only tries once the secret is said."""
    hidden = CONTENT["secrets"]["hidden"].get(target)
    if not hidden:
        return False
    secret = next((x for x in CONTENT["secrets"]["spoken"] if x["id"] == hidden["unlockedBy"]), None)
    return not secret or not re.search(secret["pattern"], text, re.I)


_n = itertools.count(1)


class MockBrain:
    def __init__(self, cfg=None):
        d = getattr(cfg, "mock_delay_ms", None) if cfg is not None else None
        self.delay = (5 if d is None else d) / 1000

    async def turn(self, system, messages, tools=None, signal=None):
        text = _last_user_text(messages).lower()
        me = _active_character(messages)
        name = CAST[me]["name"]
        content = []

        def new_id():
            return f"toolu_mock_{next(_n)}"

        async def speak(line):
            content.append({"type": "text", "text": line})
            for word in re.split(r"(?<= )", line):
                if not word:
                    continue
                await asyncio.sleep(self.delay)
                yield {"type": "text", "text": word}

        def tool(name_, input_):
            t = {"type": "tool_use", "id": new_id(), "name": name_, "input": input_}
            content.append(t)
            return {"type": "tool", "id": t["id"], "name": name_, "input": input_}

        if "[mock-fail]" in text:
            raise RuntimeError("mock brain failure")

        just_transferred = re.match(r"^\[(transferred|connected)", text) is not None
        target = next((cid for cid in CHARACTER_IDS if cid != me and any(a in text for a in CAST[cid]["aka"]) and not just_transferred), None)
        if not target and not just_transferred:
            target = next((cid for cid, _ in find_named(text) if cid != me), None)
        is_operator = bool(CAST[me].get("operator"))
        topic_match = (
            next((cid for cid in directory_ids() if any(t.lower() in text for t in (CAST[cid].get("topics") or []))), None)
            if is_operator and not just_transferred and not target
            else None
        )
        asked_about = re.search(r"calling about", _last_assistant_text(messages), re.I) is not None
        unsure = re.search(r"\b(don'?t know|not sure|no idea|anyone|whoever|can'?t decide|dunno)\b", text) is not None

        if is_operator and not just_transferred and "surprise me" in text:
            async for e in speak("Ooh, a mystery call. Hold please!"):
                yield e
            yield tool("transfer_to", {"character": SURPRISE})
        elif topic_match:
            async for e in speak(f"That sounds like a job for {CAST[topic_match]['name']}. Putting you through!"):
                yield e
            yield tool("transfer_to", {"character": topic_match})
        elif is_operator and not just_transferred and not target and unsure and asked_about:
            async for e in speak(f"No problem. Today you could try {_menu_names(system)}"):
                yield e
        elif is_operator and not just_transferred and not target and unsure:
            async for e in speak("What are you calling about today?"):
                yield e
        elif just_transferred:
            async for e in speak(f"{name} here. What can I do for you?"):
                yield e
        elif re.search(r"\b(bye|goodbye|hang up)\b", text) or "time is up" in text:
            async for e in speak(f"Goodbye from {name}! Call back tomorrow."):
                yield e
            yield tool("end_call", {"reason": "caller_goodbye"})
        elif "forget me" in text:
            async for e in speak("Done, you're forgotten."):
                yield e
            yield tool("forget_caller", {})
        elif re.search(r"my name is (\w+)", text):
            who = re.search(r"my name is (\w+)", text).group(1)
            async for e in speak(f"Nice to meet you, {who}."):
                yield e
            yield tool("remember", {"note": f"Caller's first name is {who}"})
        elif "i escaped" in text:
            async for e in speak("You escaped! Brilliant."):
                yield e
            yield tool("log_event", {"event": "labyrinth_escaped"})
        elif target and not _locked_for(target, text):
            async for e in speak(f"Putting you through to {CAST[target]['name']}!"):
                yield e
            yield tool("transfer_to", {"character": target})
        else:
            async for e in speak(f"{name} speaking. Tell me more."):
                yield e
        stop = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
        yield {"type": "done", "content": content, "stopReason": stop}
