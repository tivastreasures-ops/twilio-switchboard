import { MockBrain } from "./mock.js";

export async function makeBrain(cfg) {
  if (cfg.brain === "anthropic") {
    const { AnthropicBrain } = await import("./anthropic.js");
    return new AnthropicBrain(cfg);
  }
  return new MockBrain(cfg);
}
