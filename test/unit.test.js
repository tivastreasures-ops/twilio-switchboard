import test from "node:test";
import assert from "node:assert/strict";
import { expectedSignature, validSignature, connectTwiml, closedTwiml, welcomeLine } from "../src/twilio.js";
import { SpeechFilter } from "../src/speech.js";
import { seasonFor, todaysBeats } from "../src/stories.js";
import { CAST, CHARACTER_IDS, operatorFor } from "../src/cast.js";
import { tools, validToolInput, staticSystemPrompt } from "../src/prompt.js";
import { transferWav } from "../src/sounds.js";

test("webhook signature: accepts a correct one, rejects tampering", () => {
  const params = { CallSid: "CA1", From: "+15551112222", To: "+15553334444" };
  const sig = expectedSignature("tok", "https://x.test/voice", params);
  assert.ok(validSignature("tok", "https://x.test/voice", params, sig));
  assert.ok(!validSignature("tok", "https://x.test/voice", { ...params, From: "+1999" }, sig));
  assert.ok(!validSignature("other", "https://x.test/voice", params, sig));
  assert.ok(!validSignature("tok", "https://x.test/voice", params, undefined));
});

test("TwiML: connects to Conversation Relay with ElevenLabs and escapes text", () => {
  const xml = connectTwiml({ wsUrl: "wss://h/relay", actionUrl: "https://h/action", operatorId: "hermes", welcome: `Hi "there" & <you>`, callToken: "abc" });
  assert.match(xml, /<ConversationRelay url="wss:\/\/h\/relay"/);
  assert.match(xml, /ttsProvider="ElevenLabs"/);
  assert.match(xml, new RegExp(`voice="${CAST.hermes.voice}"`));
  assert.match(xml, /welcomeGreeting="Hi &quot;there&quot; &amp; &lt;you&gt;"/);
  assert.match(xml, /<Parameter name="callToken" value="abc"\/>/);
  assert.match(closedTwiml("busy"), /<Hangup\/>/);
});

test("every greeting says the line is AI", () => {
  for (const operatorId of ["hermes", "iris"]) for (const returning of [true, false]) assert.match(welcomeLine({ operatorId, returning }), /\bAI\b/);
});

test("speech filter drops stage directions, brackets, markdown and emoji, even split across pieces", () => {
  const f = new SpeechFilter();
  const out = ["  *adjusts wings* Hel", "lo [la", "ughs] there 🎉 **friend**", " # done_"].map((p) => f.push(p)).join("");
  assert.equal(out, "Hello  there  friend  done");
  const tags = new SpeechFilter({ allowTags: true });
  assert.equal(tags.push("[laughs] hi"), "[laughs] hi");
});

test("stories: holiday season in December, advancing day by day", () => {
  const d1 = new Date("2026-12-02T20:00:00Z");
  const d2 = new Date("2026-12-03T20:00:00Z");
  assert.match(seasonFor(d1).title, /holiday/i);
  const a = todaysBeats(d1, CHARACTER_IDS);
  const b = todaysBeats(d2, CHARACTER_IDS);
  for (const id of CHARACTER_IDS) assert.ok(a.beats[id], `beat for ${id}`);
  assert.notDeepEqual(a.beats, b.beats);
  // Wraps across New Year: Jan 3 still holidays
  assert.match(seasonFor(new Date("2027-01-03T20:00:00Z")).title, /holiday/i);
  assert.ok(todaysBeats(new Date("2027-01-03T20:00:00Z"), CHARACTER_IDS).beats.persephone);
});

test("night operator: Iris at night, Hermes by day (Los Angeles time)", () => {
  assert.equal(operatorFor(new Date("2026-12-02T20:00:00Z")), "hermes"); // noon PT
  assert.equal(operatorFor(new Date("2026-12-03T07:00:00Z")), "iris"); // 11pm PT
});

test("cast: 13 characters, each with a v4 ElevenLabs voice and a sheet, Persephone hidden", () => {
  assert.equal(CHARACTER_IDS.length, 13);
  for (const id of CHARACTER_IDS) {
    assert.match(CAST[id].voice, /^[A-Za-z0-9]{20}-v4$/, id);
    assert.ok(CAST[id].sheet.length > 200, id);
  }
  assert.ok(CAST.persephone.hidden);
  const voices = CHARACTER_IDS.map((id) => CAST[id].voice);
  assert.equal(new Set(voices).size, voices.length, "no two characters share a voice");
});

test("prompt: keeps Disney names and the owner's own characters out", () => {
  const p = staticSystemPrompt({ allowAudioTags: false });
  assert.match(p, /AI/);
  assert.doesNotMatch(p, /Sebastian|Memory Line|Off the Hook/i);
});

test("tools: strict schemas and input checks", () => {
  for (const t of tools()) {
    assert.equal(t.strict, true, t.name);
    assert.equal(t.input_schema.additionalProperties, false, t.name);
  }
  assert.ok(validToolInput("transfer_to", { character: "medusa" }));
  assert.ok(!validToolInput("transfer_to", { character: "zeus" }));
  assert.ok(!validToolInput("transfer_to", { character: "medusa", extra: 1 }));
  assert.ok(!validToolInput("nope", {}));
});

test("transfer sound is a valid 8 kHz mono WAV", () => {
  const w = transferWav();
  assert.equal(w.toString("ascii", 0, 4), "RIFF");
  assert.equal(w.readUInt32LE(24), 8000);
  assert.equal(w.readUInt16LE(22), 1);
  assert.equal(w.readUInt32LE(40), w.length - 44);
});
