// The AI brain, on the Claude API. Streams the reply so the voice can start
// speaking before the whole sentence is written.
//
// It yields events:
//   { type: "text", text }              words to speak, as they arrive
//   { type: "tool", id, name, input }   a tool call, after the reply ends
//   { type: "done", content }           the full assistant content to keep

import Anthropic from "@anthropic-ai/sdk";

export class AnthropicBrain {
  constructor(cfg) {
    this.cfg = cfg;
    this.client = new Anthropic({ maxRetries: 1, timeout: 30000 });
  }

  async *turn({ system, messages, tools, signal }) {
    const stream = this.client.beta.messages.stream(
      {
        model: this.cfg.llmModel,
        max_tokens: 2048,
        output_config: { effort: this.cfg.llmEffort },
        // If the model declines a request, the API retries it on another
        // model inside the same call instead of leaving the caller in silence.
        betas: ["server-side-fallback-2026-07-01"],
        fallbacks: "default",
        system,
        messages,
        tools,
      },
      { signal },
    );

    for await (const event of stream) {
      if (event.type === "content_block_delta" && event.delta.type === "text_delta") {
        yield { type: "text", text: event.delta.text };
      }
    }
    const message = await stream.finalMessage();
    if (message.stop_reason === "refusal") {
      yield { type: "refusal" };
    }
    if (message.stop_reason !== "max_tokens" && message.stop_reason !== "refusal") {
      for (const block of message.content) {
        if (block.type === "tool_use") yield { type: "tool", id: block.id, name: block.name, input: block.input };
      }
    }
    yield { type: "done", content: message.content, stopReason: message.stop_reason };
  }
}
