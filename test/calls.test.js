// Whole calls over a real WebSocket, with a fake Twilio and the scripted brain.
import test from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import { startApp, postSigned, FakeCall, readJson } from "./helpers.js";
import { CAST } from "../src/cast.js";

const voiceConfigs = (c) => c.received.filter((m) => m.type === "config").map((m) => m.language.voice);

test("a call: operator answers, transfer switches voice, new character greets, goodbye ends the call", async (t) => {
  const app = await startApp();
  t.after(() => app.close());
  const call = new FakeCall(app);
  const r = await call.ring();
  assert.equal(r.status, 200);
  assert.match(r.text, /<ConversationRelay/);
  await call.connect();

  let res = await call.say("hi, put me through to Hercules please", 2);
  assert.match(res.lines[0], /Putting you through to Heracles/);
  assert.match(res.lines[1], /^Heracles speaking/);
  assert.deepEqual(voiceConfigs(call), [CAST.heracles.voice]);
  assert.ok(call.received.some((m) => m.type === "play" && m.source.endsWith("/sounds/transfer.wav")));

  res = await call.say("ok bye!");
  assert.match(res.lines[0], /Goodbye from Heracles/);
  const end = await call.waitFor(() => call.received.find((m) => m.type === "end"), 4000, "end");
  assert.equal(JSON.parse(end.handoffData).reason, "caller_goodbye");

  // Twilio then calls the action URL; we answer with Hangup.
  const action = await postSigned(app, "/action", { CallSid: call.callSid, AccountSid: "ACtest" });
  assert.match(action.text, /<Hangup\/>/);
  assert.equal(app.line.active.size, 0);
  call.hangup();
});

test("keypad: 6293 goes straight to Ariadne, 0 back to the operator", async (t) => {
  const app = await startApp();
  t.after(() => app.close());
  const call = new FakeCall(app);
  await call.ring();
  await call.connect();
  let m = call.mark();
  await call.press("6293");
  assert.match(await call.line(m), /^Ariadne speaking/);
  assert.deepEqual(voiceConfigs(call), [CAST.ariadne.voice]);
  m = call.mark();
  await call.press("0");
  assert.match(await call.line(m), /^Hermes speaking/);
  assert.deepEqual(voiceConfigs(call), [CAST.ariadne.voice, CAST.hermes.voice]);
  const saved = readJson(app, "callers.json");
  assert.ok(Object.values(saved)[0].found.includes("labyrinth code"));
  call.hangup();
});

test("Persephone's line stays locked until the caller says pomegranate", async (t) => {
  // A brain that always tries to put the caller through to Persephone.
  const seen = [];
  const brain = {
    async *turn({ messages }) {
      seen.push(messages[messages.length - 1]);
      const last = messages.filter((x) => x.role === "user").at(-1);
      const results = last.content.filter((b) => b.type === "tool_result");
      if (results.length) {
        yield { type: "text", text: "Hmm. " };
        yield { type: "done", content: [{ type: "text", text: "Hmm. " }], stopReason: "end_turn" };
        return;
      }
      const tu = { type: "tool_use", id: `toolu_${seen.length}`, name: "transfer_to", input: { character: "persephone" } };
      yield { type: "text", text: "Let me try. " };
      yield { type: "tool", id: tu.id, name: tu.name, input: tu.input };
      yield { type: "done", content: [{ type: "text", text: "Let me try. " }, tu], stopReason: "tool_use" };
    },
  };
  const app = await startApp({ brainInstance: brain });
  t.after(() => app.close());
  const call = new FakeCall(app);
  await call.ring();
  await call.connect();
  await call.say("Persephone please");
  await call.say("hello?");
  assert.deepEqual(voiceConfigs(call), [], "no transfer without the word");
  const session = [...app.sessions.values()][0];
  const refused = session.messages.flatMap((x) => (Array.isArray(x.content) ? x.content : [])).find((b) => b.type === "tool_result");
  assert.match(refused.content, /needs the secret word/);

  await call.say("pomegranate");
  await call.waitFor(() => voiceConfigs(call).length === 1, 3000, "Persephone voice");
  assert.deepEqual(voiceConfigs(call), [CAST.persephone.voice]);
  call.hangup();
});

test("caller memory: remembers a first name, welcomes them back, and 'forget me' deletes it", async (t) => {
  const app = await startApp();
  t.after(() => app.close());
  const a = new FakeCall(app, "+15550009999");
  await a.ring();
  assert.match(a.twiml, /heads up/); // first-time greeting
  await a.connect();
  await a.say("my name is Zoe");
  let saved = readJson(app, "callers.json");
  const rec = Object.values(saved)[0];
  assert.deepEqual(rec.notes, ["Caller's first name is zoe"]);
  assert.ok(!JSON.stringify(saved).includes("5550009999"), "phone number is never stored");
  a.hangup();

  const b = new FakeCall(app, "+15550009999");
  await b.ring();
  assert.match(b.twiml, /look who&#?\w*;?s back|look who's back/);
  await b.connect();
  await b.say("forget me");
  saved = readJson(app, "callers.json");
  assert.deepEqual(saved, {});
  b.hangup();
});

test("caps: busy when lines are full, closed when today's time is used, owner's number skips both", async (t) => {
  const app = await startApp({ maxConcurrentCalls: 1, unlimitedNumbers: ["+15550000001"] });
  t.after(() => app.close());
  const first = new FakeCall(app);
  await first.ring();
  await first.connect();
  await first.say("hello");
  const second = new FakeCall(app, "+15550000002");
  assert.match((await second.ring()).text, /lines are busy[\s\S]*<Hangup\/>/);
  const owner = new FakeCall(app, "+15550000001");
  assert.match((await owner.ring()).text, /<ConversationRelay/);
  first.hangup();

  // A daily caller limit (off on the judges' line) ends the day for that caller.
  const app2 = await startApp({ callerDailyMinutes: 0.005 });
  t.after(() => app2.close());
  const c1 = new FakeCall(app2, "+15550000003");
  await c1.ring();
  await c1.connect();
  await c1.say("hello");
  await new Promise((r) => setTimeout(r, 700));
  await postSigned(app2, "/action", { CallSid: c1.callSid });
  c1.hangup();
  assert.match((await new FakeCall(app2, "+15550000003").ring()).text, /used up today's time/);

  // With every daily cap at 0 (the judges' default) the line stays open.
  const app3 = await startApp({ callerDailyMinutes: 0, lineDailyMinutes: 0 });
  t.after(() => app3.close());
  assert.match((await new FakeCall(app3).ring()).text, /<ConversationRelay/);
});

test("security: a bad webhook signature gets 403, a relay connection without our token is dropped", async (t) => {
  const app = await startApp();
  t.after(() => app.close());
  const r = await postSigned(app, "/voice", { CallSid: "CAx", From: "+1555" }, { badSignature: true });
  assert.equal(r.status, 403);
  const call = new FakeCall(app);
  await call.ring();
  await call.connect({ token: "wrong" });
  await call.waitFor(() => call.closed, 2000, "socket close");
  assert.equal(app.sessions.size, 0);
});

test("errors: a failing brain gets an in-character line, and after three failures the call ends politely", async (t) => {
  const app = await startApp();
  t.after(() => app.close());
  const call = new FakeCall(app);
  await call.ring();
  await call.connect();
  let res = await call.say("[mock-fail] hello");
  assert.match(res.lines[0], /wings got tangled/);
  await call.say("[mock-fail] again");
  res = await call.say("[mock-fail] once more");
  assert.match(res.lines[0], /stormy day/);
  await call.waitFor(() => call.received.find((m) => m.type === "end"), 3000, "end");
  call.hangup();
});

test("silence: one nudge, then goodbye and hang up", async (t) => {
  const app = await startApp({ silenceNudgeSeconds: 0.2, silenceHangupSeconds: 0.2 });
  t.after(() => app.close());
  const call = new FakeCall(app);
  await call.ring();
  await call.connect();
  const end = await call.waitFor(() => call.received.find((m) => m.type === "end"), 6000, "end");
  assert.ok(call.lines().length >= 1, "said something before hanging up");
  assert.ok(["silence", "caller_goodbye"].includes(JSON.parse(end.handoffData).reason));
  call.hangup();
});

test("time limit: the character is told to wrap up, then the call ends", async (t) => {
  const app = await startApp({ maxCallMinutes: 0.01, minTimeUpMs: 300, hardStopGraceMs: 2000 });
  t.after(() => app.close());
  const call = new FakeCall(app);
  await call.ring();
  await call.connect();
  const end = await call.waitFor(() => call.received.find((m) => m.type === "end"), 5000, "end");
  assert.ok(["caller_goodbye", "time_up"].includes(JSON.parse(end.handoffData).reason));
  const used = readJson(app, "usage.json");
  assert.ok(Object.values(used.days)[0].line > 0, "minutes counted");
  call.hangup();
});

test("live transcript page shows showcase calls only", async (t) => {
  const app = await startApp({ showcaseNumbers: ["+15557770000"], showcaseKey: "k" });
  t.after(() => app.close());
  assert.equal((await fetch(app.cfg.publicBaseUrl + "/live?key=wrong")).status, 404);
  assert.match(await (await fetch(app.cfg.publicBaseUrl + "/live?key=k")).text(), /OLYMPUS SWITCHBOARD/);

  const events = [];
  const req = http.get(app.cfg.publicBaseUrl + "/live/events?key=k", (res) => res.on("data", (d) => events.push(d.toString())));
  t.after(() => req.destroy());
  await new Promise((r) => setTimeout(r, 100));

  const other = new FakeCall(app, "+15551110000");
  await other.ring();
  await other.connect();
  await other.say("secret stuff from a stranger");
  other.hangup();

  const star = new FakeCall(app, "+15557770000");
  await star.ring();
  await star.connect();
  await star.say("hello from the showcase phone");
  await new Promise((r) => setTimeout(r, 100));
  const all = events.join("");
  assert.match(all, /hello from the showcase phone/);
  assert.doesNotMatch(all, /secret stuff/);
  star.hangup();
});
