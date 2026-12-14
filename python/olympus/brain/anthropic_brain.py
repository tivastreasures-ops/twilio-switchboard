"""The AI brain, on the Claude API (see src/brain/anthropic.js). Streams the
reply so the voice can start speaking before the whole sentence is written.

It yields events:
  {"type": "text", "text"}                  words to speak, as they arrive
  {"type": "tool", "id", "name", "input"}   a tool call, after the reply ends
  {"type": "refusal"}                       the model declined
  {"type": "done", "content", "stopReason"} the full assistant content to keep
"""

from __future__ import annotations

from anthropic import AsyncAnthropic


class AnthropicBrain:
    def __init__(self, cfg):
        self.cfg = cfg
        self.client = AsyncAnthropic(max_retries=1, timeout=30.0)

    async def turn(self, system, messages, tools, signal=None):
        async with self.client.beta.messages.stream(
            model=self.cfg.llm_model,
            max_tokens=2048,
            output_config={"effort": self.cfg.llm_effort},
            # If the model declines a request, the API retries it on another
            # model inside the same call instead of leaving the caller in silence.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=system,
            messages=messages,
            tools=tools,
        ) as stream:
            async for event in stream:
                if event.type == "content_block_delta" and event.delta.type == "text_delta":
                    yield {"type": "text", "text": event.delta.text}
            message = await stream.get_final_message()
        # Keep every block as the API sent it (thinking blocks included), so
        # the next turn can pass them back unchanged.
        content = [b.model_dump(mode="json", exclude_none=True) for b in message.content]
        if message.stop_reason == "refusal":
            yield {"type": "refusal"}
        if message.stop_reason not in ("max_tokens", "refusal"):
            for b in message.content:
                if b.type == "tool_use":
                    yield {"type": "tool", "id": b.id, "name": b.name, "input": b.input}
        yield {"type": "done", "content": content, "stopReason": message.stop_reason}
