// A scripted stand-in for the AI brain, so the whole call flow can be tested
// with no API key and no cost. It understands a few phrases:
//   "put me through to <name>" / "<name> please"  -> transfer
//   "bye" / "goodbye"                               -> goodbye + end_call
//   "my name is <name>"                             -> remember
//   "forget me"                                     -> forget_caller
//   "I escaped"                                      -> log_event
//   to the operator: "I don't know" -> asks what the call is about; a topic word
//   (from the pack's topics) -> transfer; still unsure -> the menu; "surprise
//   me" -> transfer_to "surprise"
// Anything else gets a short in-character line.

import { CAST, CHARACTER_IDS, dayOperator } from "../cast.js";
import { CONTENT } from "../content.js";
import { SURPRISE, directoryIds } from "../directory.js";

function lastAssistantText(messages) {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.role !== "assistant") continue;
    const parts = typeof m.content === "string" ? [m.content] : m.content.filter((b) => b.type === "text").map((b) => b.text);
    return parts.join(" ");
  }
  return "";
}

function menuNames(system = []) {
  const text = (Array.isArray(system) ? system.map((b) => b.text || "") : [String(system)]).join("\n");
  const hit = /Menu if they can't decide: ([^\n]*)/.exec(text);
  return hit ? hit[1] : "surprise me.";
}

function lastUserText(messages) {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.role !== "user") continue;
    const parts = typeof m.content === "string" ? [m.content] : m.content.filter((b) => b.type === "text").map((b) => b.text);
    if (parts.length) return parts.join(" ");
  }
  return "";
}

function activeCharacter(messages) {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.role === "system") {
      const match = /\(id: (\w+)\)/.exec(m.content);
      if (match) return match[1];
    }
  }
  return dayOperator();
}

// Mimics a model that respects hidden lines: only tries once the secret is said.
function lockedFor(target, text) {
  const hidden = CONTENT.secrets.hidden[target];
  if (!hidden) return false;
  const secret = CONTENT.secrets.spoken.find((x) => x.id === hidden.unlockedBy);
  return !secret || !new RegExp(secret.pattern, "i").test(text);
}

let n = 0;

export class MockBrain {
  constructor(cfg = {}) {
    this.delayMs = cfg.mockDelayMs ?? 5;
  }

  async *turn({ system, messages }) {
    const text = lastUserText(messages).toLowerCase();
    const me = activeCharacter(messages);
    const name = CAST[me].name;
    const id = () => `toolu_mock_${++n}`;
    const say = async function* (line) {
      for (const word of line.split(/(?<= )/)) {
        await new Promise((r) => setTimeout(r, this.delayMs));
        yield { type: "text", text: word };
      }
    }.bind(this);

    const content = [];
    const speak = async function* (line) {
      content.push({ type: "text", text: line });
      yield* say(line);
    };

    if (text.includes("[mock-fail]")) throw new Error("mock brain failure");

    const justTransferred = /^\[(transferred|connected)/.test(text);
    const target = CHARACTER_IDS.find(
      (cid) => cid !== me && CAST[cid].aka.some((a) => text.includes(a)) && !justTransferred,
    );

    const isOperator = Boolean(CAST[me].operator);
    const topicMatch =
      isOperator && !justTransferred && !target
        ? directoryIds().find((cid) => (CAST[cid].topics || []).some((t) => text.includes(t.toLowerCase())))
        : null;
    const askedAbout = /calling about/i.test(lastAssistantText(messages));
    const unsure = /\b(don'?t know|not sure|no idea|anyone|whoever|can'?t decide|dunno)\b/.test(text);

    if (isOperator && !justTransferred && /surprise me/.test(text)) {
      yield* speak("Ooh, a mystery call. Hold please!");
      const t = { type: "tool_use", id: id(), name: "transfer_to", input: { character: SURPRISE } };
      content.push(t);
      yield { type: "tool", id: t.id, name: t.name, input: t.input };
    } else if (topicMatch) {
      yield* speak(`That sounds like a job for ${CAST[topicMatch].name}. Putting you through!`);
      const t = { type: "tool_use", id: id(), name: "transfer_to", input: { character: topicMatch } };
      content.push(t);
      yield { type: "tool", id: t.id, name: t.name, input: t.input };
    } else if (isOperator && !justTransferred && !target && unsure && askedAbout) {
      yield* speak(`No problem. Today you could try ${menuNames(system)}`);
    } else if (isOperator && !justTransferred && !target && unsure) {
      yield* speak("What are you calling about today?");
    } else if (justTransferred) {
      yield* speak(`${name} here. What can I do for you?`);
    } else if (/\b(bye|goodbye|hang up)\b/.test(text) || text.includes("time is up")) {
      yield* speak(`Goodbye from ${name}! Call back tomorrow.`);
      const t = { type: "tool_use", id: id(), name: "end_call", input: { reason: "caller_goodbye" } };
      content.push(t);
      yield { type: "tool", id: t.id, name: t.name, input: t.input };
    } else if (text.includes("forget me")) {
      yield* speak("Done, you're forgotten.");
      const t = { type: "tool_use", id: id(), name: "forget_caller", input: {} };
      content.push(t);
      yield { type: "tool", id: t.id, name: t.name, input: t.input };
    } else if (/my name is (\w+)/.test(text)) {
      const who = /my name is (\w+)/.exec(text)[1];
      yield* speak(`Nice to meet you, ${who}.`);
      const t = { type: "tool_use", id: id(), name: "remember", input: { note: `Caller's first name is ${who}` } };
      content.push(t);
      yield { type: "tool", id: t.id, name: t.name, input: t.input };
    } else if (text.includes("i escaped")) {
      yield* speak("You escaped! Brilliant.");
      const t = { type: "tool_use", id: id(), name: "log_event", input: { event: "labyrinth_escaped" } };
      content.push(t);
      yield { type: "tool", id: t.id, name: t.name, input: t.input };
    } else if (target && !lockedFor(target, text)) {
      yield* speak(`Putting you through to ${CAST[target].name}!`);
      const t = { type: "tool_use", id: id(), name: "transfer_to", input: { character: target } };
      content.push(t);
      yield { type: "tool", id: t.id, name: t.name, input: t.input };
    } else {
      yield* speak(`${name} speaking. Tell me more.`);
    }
    yield { type: "done", content, stopReason: content.some((b) => b.type === "tool_use") ? "tool_use" : "end_turn" };
  }
}
