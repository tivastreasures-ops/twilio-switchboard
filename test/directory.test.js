// Callers who don't know who to ask for: one question, a match, a menu, or a
// surprise pick.
import test from "node:test";
import assert from "node:assert/strict";
import { startApp, FakeCall } from "./helpers.js";
import { CAST, CHARACTER_IDS } from "../src/cast.js";
import { SURPRISE, directoryIds, directoryText, menuFor, surprisePick } from "../src/directory.js";
import { callContext, staticSystemPrompt, tools } from "../src/prompt.js";
import { availability } from "../src/public-api.js";

const voiceConfigs = (c) => c.received.filter((m) => m.type === "config").map((m) => m.language.voice);

test("directory: the 10 callable characters, no operators, no secret line, no Hera", () => {
  const ids = directoryIds();
  assert.equal(CHARACTER_IDS.length, 13, "all 13 characters are still in the cast");
  assert.deepEqual(ids.sort(), ["achilles", "ariadne", "circe", "demeter", "helen", "heracles", "medusa", "phaethon", "theseus", "thetis"].sort());
  for (const id of ids) assert.ok(CAST[id].callAbout, `${id} has callAbout`);
  const text = directoryText();
  assert.doesNotMatch(text, /Persephone|Hermes|Iris|Hera\b/);
  assert.match(text, /Medusa \(id: medusa, gorgon\): call about advice/);
});

test("menu: three names, changes by day, prefers people the caller hasn't met", () => {
  const d1 = new Date("2026-12-14T20:00:00Z");
  const d2 = new Date("2026-12-15T20:00:00Z");
  const m1 = menuFor({ date: d1 });
  assert.equal(m1.length, 3);
  assert.notDeepEqual(menuFor({ date: d2 }), m1);
  for (const id of m1) assert.ok(directoryIds().includes(id));
  const met = menuFor({ date: d1, met: m1 });
  assert.equal(met.filter((id) => m1.includes(id)).length, 0);
});

test("surprise pick: never the current character or the secret line, prefers new faces", () => {
  for (let i = 0; i < 50; i++) {
    const pick = surprisePick({ active: "medusa", random: () => i / 50 });
    assert.ok(directoryIds().includes(pick));
    assert.notEqual(pick, "medusa");
  }
  const all = directoryIds();
  const met = all.filter((id) => id !== "circe");
  assert.equal(surprisePick({ active: "hermes", met, random: () => 0.99 }), "circe");
});

test("prompt: the operator asks one question, then the menu, surprise only when asked", () => {
  const p = staticSystemPrompt({ allowAudioTags: false });
  assert.match(p, /What are you calling about today\?/);
  assert.match(p, /Surprise me is one choice on the menu, never the default/);
  assert.match(p, /Hera never comes to the phone and is never offered/);
  assert.match(p, /# The switchboard directory/);
  const ctx = callContext({ date: new Date("2026-12-14T20:00:00Z"), tz: "America/Los_Angeles", operatorId: "hermes", memory: null, news: [], welcomeLine: "hi", castIds: CHARACTER_IDS });
  assert.match(ctx, /Menu if they can't decide: \w+, \w+, \w+, or surprise me\./);
  const transfer = tools().find((t) => t.name === "transfer_to");
  assert.ok(transfer.input_schema.properties.character.enum.includes(SURPRISE));
});

test("call: unsure caller gets one question, a topic puts them through to the right character", async (t) => {
  const app = await startApp();
  t.after(() => app.close());
  const call = new FakeCall(app);
  await call.ring();
  await call.connect();
  let res = await call.say("hmm, I don't know who to call");
  assert.equal(res.lines[0], "What are you calling about today?");
  res = await call.say("I had a really bad day", 2);
  assert.match(res.lines[0], /job for Medusa/);
  assert.match(res.lines[1], /^Medusa/);
  assert.deepEqual(voiceConfigs(call), [CAST.medusa.voice]);
  call.hangup();
});

test("call: still unsure gets the menu, and 'surprise me' connects someone new", async (t) => {
  const app = await startApp({ random: () => 0 });
  t.after(() => app.close());
  const call = new FakeCall(app);
  await call.ring();
  await call.connect();
  await call.say("not sure");
  let res = await call.say("no idea really");
  assert.match(res.lines[0], /^No problem\. Today you could try \w+, \w+, \w+, or surprise me\./);
  res = await call.say("surprise me", 2);
  assert.match(res.lines[0], /mystery call/);
  const pick = directoryIds()[0];
  assert.match(res.lines[1], new RegExp(`^${CAST[pick].name}`));
  assert.deepEqual(voiceConfigs(call), [CAST[pick].voice]);
  call.hangup();
});

test("website API: characters carry callAbout", async () => {
  const app = await startApp();
  try {
    const res = await fetch(`${app.cfg.publicBaseUrl}/api/characters/medusa`);
    const body = await res.json();
    assert.match(body.character.callAbout, /advice/);
    assert.ok(availability(app.cfg, app.line, new Date()));
  } finally {
    await app.close();
  }
});
