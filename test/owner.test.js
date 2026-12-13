// Production recording, the owner's pages, the spending watch, the website
// API and the content pack.

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { startApp, postSigned, FakeCall } from "./helpers.js";
import { loadContent, DEFAULT_CONTENT_DIR } from "../src/content.js";
import { CHARACTER_IDS } from "../src/cast.js";

const OWNER = "+15550004242";
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
const get = (app, p, headers = {}) => fetch(app.cfg.publicBaseUrl + p, { headers });

async function shortCall(app, from, { wait = 0, words = "hello" } = {}) {
  const call = new FakeCall(app, from);
  await call.ring();
  await call.connect();
  await call.say(words);
  if (wait) await pause(wait);
  await postSigned(app, "/action", { CallSid: call.callSid });
  call.hangup();
  return call;
}

test("recording: only calls from RECORD_NUMBERS get <Recording>, everyone else is never recorded", async (t) => {
  const app = await startApp({ recordNumbers: [OWNER] });
  t.after(() => app.close());
  const owner = new FakeCall(app, OWNER);
  await owner.ring();
  assert.match(owner.twiml, /<Start>\s*<Recording [^>]*channels="dual"[^>]*\/>\s*<\/Start>\s*<Connect/);
  assert.match(owner.twiml, /recordingStatusCallback="http:\/\/127\.0\.0\.1:\d+\/recording-status"/);
  const stranger = new FakeCall(app, "+15550007777");
  await stranger.ring();
  assert.doesNotMatch(stranger.twiml, /Recording/);
  assert.match(stranger.twiml, /<ConversationRelay/);
});

test("recording: the owner's call gets a transcript folder, a stranger's call leaves nothing", async (t) => {
  const app = await startApp({ recordNumbers: [OWNER] });
  t.after(() => app.close());
  await shortCall(app, "+15550007777", { words: "secret stranger words" });
  const dir = path.join(app.dataDir, "production");
  assert.ok(!fs.existsSync(dir) || fs.readdirSync(dir).length === 0, "stranger's call is not saved");

  const call = await shortCall(app, OWNER, { words: "put me through to Medusa" });
  const [folder] = fs.readdirSync(dir);
  assert.ok(folder.endsWith(`_${call.callSid}`));
  const txt = fs.readFileSync(path.join(dir, folder, "transcript.txt"), "utf8");
  assert.match(txt, /\] Caller: put me through to Medusa/);
  assert.match(txt, /\] Hermes: /);
  const meta = JSON.parse(fs.readFileSync(path.join(dir, folder, "call.json"), "utf8"));
  assert.equal(meta.status, "ended");
  assert.ok(!JSON.stringify(meta).includes(OWNER.slice(2)), "the phone number is not written to the folder");
  const lines = JSON.parse(fs.readFileSync(path.join(dir, folder, "transcript.json"), "utf8")).lines;
  assert.ok(lines.some((l) => l.character === "hermes"));
});

test("recording: Twilio's status callback saves the audio with the account's credentials", async (t) => {
  const app = await startApp({ recordNumbers: [OWNER] });
  t.after(() => app.close());
  const seen = [];
  app.production.fetch = async (url, opts) => {
    seen.push({ url, auth: opts.headers.authorization });
    return new Response(Buffer.from("RIFFfakewav"), { status: 200 });
  };
  const call = await shortCall(app, OWNER);
  const r = await postSigned(app, "/recording-status", {
    CallSid: call.callSid,
    AccountSid: "ACtest",
    RecordingSid: "RE123",
    RecordingStatus: "completed",
    RecordingDuration: "12",
    RecordingChannels: "2",
    RecordingUrl: "https://api.twilio.com/2010-04-01/Accounts/ACtest/Recordings/RE123",
  });
  assert.equal(r.status, 204);
  await pause(100);
  assert.equal(seen.length, 1);
  assert.equal(seen[0].url, "https://api.twilio.com/2010-04-01/Accounts/ACtest/Recordings/RE123.wav");
  assert.equal(seen[0].auth, `Basic ${Buffer.from("ACtest:test-auth-token").toString("base64")}`);
  const dir = path.join(app.dataDir, "production");
  const [folder] = fs.readdirSync(dir);
  assert.equal(fs.readFileSync(path.join(dir, folder, "audio.wav"), "utf8"), "RIFFfakewav");

  // A media address that isn't Twilio's is never fetched.
  await postSigned(app, "/recording-status", { CallSid: call.callSid, AccountSid: "ACtest", RecordingStatus: "completed", RecordingUrl: "https://evil.example/x" });
  await pause(50);
  assert.equal(seen.length, 1);

  // An unsigned callback is refused.
  const bad = await postSigned(app, "/recording-status", { CallSid: call.callSid }, { badSignature: true });
  assert.equal(bad.status, 403);
});

test("owner pages: /usage and /production need ADMIN_KEY and never serve files outside the folder", async (t) => {
  const app = await startApp({ recordNumbers: [OWNER], adminKey: "k3y" });
  t.after(() => app.close());
  await shortCall(app, OWNER);
  assert.equal((await get(app, "/usage")).status, 404);
  assert.equal((await get(app, "/production")).status, 404);
  assert.equal((await get(app, "/usage?key=wrong")).status, 404);
  const usage = await (await get(app, "/usage?key=k3y")).json();
  assert.equal(usage.ownerCalls, 1, "the owner's call is tracked apart");
  assert.equal(usage.calls, 0, "and doesn't use up the cap");
  assert.equal((await get(app, "/usage", { authorization: "Bearer k3y" })).status, 200);
  assert.equal((await get(app, "/usage", { authorization: "Bearer nope" })).status, 404);
  assert.equal(usage.costPerMinuteUsd, 0.15);
  const list = await (await get(app, "/production?key=k3y")).json();
  assert.equal(list.calls.length, 1);
  const { folder } = list.calls[0];
  const file = await get(app, `/production/${folder}/transcript.txt?key=k3y`);
  assert.equal(file.status, 200);
  assert.match(await file.text(), /Caller: hello/);
  assert.equal((await get(app, `/production/..%2F..%2Fetc/passwd?key=k3y`)).status, 404);
  assert.equal((await get(app, `/production/${folder}/..?key=k3y`)).status, 404);

  // With no ADMIN_KEY set, the pages don't exist at all.
  const app2 = await startApp({ adminKey: "" });
  t.after(() => app2.close());
  assert.equal((await get(app2, "/usage?key=")).status, 404);
});

test("spending watch: one alert a month at SPEND_ALERT_USD, and an optional hard stop", async (t) => {
  const app = await startApp({ costPerMinuteUsd: 1, spendAlertUsd: 0.005 });
  t.after(() => app.close());
  const alerts = [];
  app.line.onSpendAlert = (s) => alerts.push(s);
  await shortCall(app, "+15550000011", { wait: 700 });
  await shortCall(app, "+15550000012", { wait: 700 });
  assert.equal(alerts.length, 1);
  assert.ok(alerts[0].estimatedUsd >= 0.005);
  // Alerts don't close the line.
  assert.match((await new FakeCall(app).ring()).text, /<ConversationRelay/);

});

test("spending cap: calls in progress hold their time, so the line closes before the cap, owner exempt", async (t) => {
  // $1 a minute, $4 cap, 1-minute calls plus 45 s to say goodbye: two calls at
  // once hold 3.5 minutes, which leaves too little for a third.
  const app = await startApp({ costPerMinuteUsd: 1, spendHardStopUsd: 4, maxCallMinutes: 1, unlimitedNumbers: [OWNER] });
  t.after(() => app.close());
  const a = new FakeCall(app, "+15550000021");
  await a.ring();
  await a.connect();
  await a.say("hello");
  const b = new FakeCall(app, "+15550000022");
  await b.ring();
  await b.connect();
  await b.say("hello");
  assert.ok(app.line.spendStopped());
  assert.match((await new FakeCall(app, "+15550000023").ring()).text, /closed for now[\s\S]*<Hangup\/>/);
  assert.equal((await (await get(app, "/api/availability")).json()).status, "closed");
  assert.match((await new FakeCall(app, OWNER).ring()).text, /<ConversationRelay/);
  await postSigned(app, "/action", { CallSid: a.callSid });
  await postSigned(app, "/action", { CallSid: b.callSid });
  a.hangup();
  b.hangup();
  assert.match((await new FakeCall(app, "+15550000023").ring()).text, /<ConversationRelay/);
});

test("spending cap: a call that ends early gives its held minutes back", async (t) => {
  const app = await startApp({ costPerMinuteUsd: 1, spendHardStopUsd: 10, maxCallMinutes: 5 });
  t.after(() => app.close());
  const before = app.line.budgetMinutes();
  const a = new FakeCall(app, "+15550000041");
  await a.ring();
  await a.connect();
  await a.say("hello");
  assert.ok(app.line.budgetMinutes() <= before - 5, "a 5-minute call holds 5 minutes plus goodbye time");
  await postSigned(app, "/action", { CallSid: a.callSid });
  a.hangup();
  assert.equal(app.line.active.size, 0);
  assert.ok(before - app.line.budgetMinutes() < 0.1, "only the seconds actually used stay counted");
});

test("owner's calls: tracked apart, skip the cap and the robocall gate, and don't use the cap up", async (t) => {
  const app = await startApp({ costPerMinuteUsd: 1, spendHardStopUsd: 3, maxCallMinutes: 1, recordNumbers: [OWNER] });
  t.after(() => app.close());
  const owner = new FakeCall(app, OWNER);
  await owner.ring();
  assert.equal(owner.gate, null, "no keypress gate for the owner");
  await owner.connect();
  await owner.say("hello");
  const before = app.line.budgetMinutes();
  assert.equal(before, 3, "the owner's live call holds nothing against the cap");
  await postSigned(app, "/action", { CallSid: owner.callSid });
  owner.hangup();
  const spend = app.line.monthSpend();
  assert.equal(spend.ownerCalls, 1);
  assert.equal(spend.calls, 0);
  // With OWNER_COUNTS_TOWARD_CAP on, the same call would count.
  app.cfg.ownerCountsTowardCap = true;
  assert.equal(app.line.monthSpend().calls, 1);
});

test("robocall gate: no keypress, no AI; a keypress connects", async (t) => {
  const app = await startApp();
  t.after(() => app.close());
  const robot = new FakeCall(app, "+15550000051");
  await robot.ring({ pressKey: false });
  assert.match(robot.gate, /<Gather input="dtmf" numDigits="1" timeout="8" action="http:\/\/127\.0\.0\.1:\d+\/voice\/gate"/);
  assert.match(robot.gate, /press any key[\s\S]*<\/Gather>[\s\S]*<Hangup\/>/);
  assert.doesNotMatch(robot.gate, /ConversationRelay/);
  assert.doesNotMatch(robot.twiml, /ConversationRelay/);
  assert.match(robot.twiml, /<Hangup\/>/);
  const person = new FakeCall(app, "+15550000052");
  await person.ring();
  assert.ok(person.gate);
  assert.match(person.twiml, /<ConversationRelay/);
  const off = await startApp({ keypressGate: false });
  t.after(() => off.close());
  const direct = new FakeCall(off, "+15550000053");
  await direct.ring();
  assert.equal(direct.gate, null);
  assert.match(direct.twiml, /<ConversationRelay/);
});

test("spending cap: a call is cut short to fit what's left under the cap", async (t) => {
  // $1 a minute, $2.35 cap: 2.35 minutes minus 0.75 to say goodbye = 1.6.
  const app = await startApp({ costPerMinuteUsd: 1, spendHardStopUsd: 2.35, maxCallMinutes: 15 });
  t.after(() => app.close());
  const a = new FakeCall(app, "+15550000031");
  await a.ring();
  await a.connect();
  await a.say("hello");
  assert.ok(Math.abs(app.line.active.get(a.callSid).allowed - 1.6) < 1e-9);
  assert.match((await new FakeCall(app, "+15550000032").ring()).text, /closed for now/);
  a.hangup();
});

test("spending cap: a Twilio usage trigger closes the line until the owner reopens it", async (t) => {
  const app = await startApp({ adminKey: "k3y", unlimitedNumbers: [OWNER] });
  t.after(() => app.close());
  assert.equal((await postSigned(app, "/usage-trigger", { UsageCategory: "totalprice" }, { badSignature: true })).status, 403);
  const forged = await fetch(app.cfg.publicBaseUrl + "/usage-trigger?token=guess", { method: "POST", body: "UsageCategory=totalprice" });
  assert.equal(forged.status, 403);
  const r = await postSigned(app, "/usage-trigger", { AccountSid: "ACtest", UsageCategory: "totalprice", TriggerValue: "20", CurrentValue: "20.31" });
  assert.equal(r.status, 204);
  assert.match((await new FakeCall(app).ring()).text, /closed for now/);
  assert.match((await new FakeCall(app, OWNER).ring()).text, /<ConversationRelay/);
  const usage = await (await get(app, "/usage?key=k3y")).json();
  assert.equal(usage.closedByTwilioTrigger.currentValue, "20.31");
  assert.equal((await fetch(app.cfg.publicBaseUrl + "/usage/reopen", { method: "POST" })).status, 404);
  await fetch(app.cfg.publicBaseUrl + "/usage/reopen?key=k3y", { method: "POST" });
  assert.match((await new FakeCall(app).ring()).text, /<ConversationRelay/);
});

test("website API: public cast without prompts or voices, availability, CORS, read-only", async (t) => {
  const app = await startApp({ maxConcurrentCalls: 1, websiteOrigins: ["https://site.example"], linePhoneNumber: "+18885550100" });
  t.after(() => app.close());
  const r = await get(app, "/api/characters", { origin: "https://site.example" });
  assert.equal(r.status, 200);
  assert.equal(r.headers.get("access-control-allow-origin"), "https://site.example");
  const body = await r.json();
  const ids = body.characters.map((c) => c.id);
  assert.equal(ids.length, CHARACTER_IDS.length - 1, "the hidden character is left out");
  assert.ok(!ids.includes("persephone"));
  assert.ok(ids.includes("hermes") && ids.includes("iris") && ids.includes("medusa"));
  const raw = JSON.stringify(body);
  assert.ok(!/sheet|voice|-v4|pomegran/i.test(raw), "no prompts, voices or secrets");
  assert.equal((await get(app, "/api/characters/persephone")).status, 404);
  assert.equal((await (await get(app, "/api/characters/medusa")).json()).character.name, "Medusa");

  const other = await get(app, "/api/characters", { origin: "https://other.example" });
  assert.equal(other.headers.get("access-control-allow-origin"), null);

  let a = await (await get(app, "/api/availability")).json();
  assert.equal(a.status, "open");
  assert.equal(a.operatorOnDuty.id, "hermes");
  assert.equal(a.phoneNumber, "+18885550100");
  assert.equal(a.season?.id, (await import("../src/stories.js")).seasonFor(new Date(), app.cfg.timeZone)?.id);

  const call = new FakeCall(app);
  await call.ring();
  await call.connect();
  a = await (await get(app, "/api/availability")).json();
  assert.equal(a.status, "busy");
  assert.ok(!JSON.stringify(a).includes(call.from), "no caller numbers");
  call.hangup();

  const post = await fetch(app.cfg.publicBaseUrl + "/api/characters", { method: "POST" });
  assert.equal(post.status, 405);
  const pre = await fetch(app.cfg.publicBaseUrl + "/api/availability", { method: "OPTIONS", headers: { origin: "https://site.example" } });
  assert.equal(pre.status, 204);
});

test("content pack: the shipped pack loads, and a broken pack is refused with a clear error", () => {
  const c = loadContent(DEFAULT_CONTENT_DIR);
  assert.equal(c.ids.length, 13);
  assert.ok(c.seasons.length >= 1);

  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "pack-"));
  fs.cpSync(DEFAULT_CONTENT_DIR, dir, { recursive: true });
  const castFile = path.join(dir, "cast.json");
  const cast = JSON.parse(fs.readFileSync(castFile, "utf8"));
  delete cast.characters.medusa.voice;
  fs.writeFileSync(castFile, JSON.stringify(cast));
  assert.throws(() => loadContent(dir), /medusa/);

  // A new season is just a new file.
  fs.cpSync(DEFAULT_CONTENT_DIR, dir, { recursive: true });
  fs.writeFileSync(
    path.join(dir, "seasons", "spring.json"),
    JSON.stringify({ title: "Spring on Olympus", from: "03-01", to: "03-31", beats: { medusa: ["Planting snake-friendly herbs."] } }),
  );
  const withSpring = loadContent(dir);
  assert.ok(withSpring.seasons.some((s) => s.id === "spring" && s.title === "Spring on Olympus"));
});
