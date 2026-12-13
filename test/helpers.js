// A fake Twilio for tests: signs the /voice webhook like Twilio does, then
// opens the Conversation Relay WebSocket and plays the caller.

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import WebSocket from "ws";
import { createServer } from "../src/server.js";
import { expectedSignature } from "../src/twilio.js";

export const AUTH = "test-auth-token";
let sid = 0;

export async function startApp(overrides = {}) {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "olympus-"));
  const app = await createServer({
    brain: "mock",
    dataDir,
    twilioAuthToken: AUTH,
    validateTwilioSignature: true,
    memorySecret: "test-secret",
    memoryEnabled: true,
    unlimitedNumbers: [],
    showcaseNumbers: [],
    showcaseKey: "",
    nightOperator: false,
    estimateSpeechMs: () => 50,
    silenceNudgeSeconds: 30,
    silenceHangupSeconds: 30,
    ...overrides,
  });
  const port = await app.listen(0);
  app.cfg.publicBaseUrl = `http://127.0.0.1:${port}`;
  app.dataDir = dataDir;
  return app;
}

export async function postSigned(app, pathname, params, { badSignature = false } = {}) {
  const url = app.cfg.publicBaseUrl + pathname;
  const sig = badSignature ? "nope" : expectedSignature(AUTH, url, params);
  const res = await fetch(url, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded", "x-twilio-signature": sig },
    body: new URLSearchParams(params),
  });
  return { status: res.status, text: await res.text() };
}

export class FakeCall {
  constructor(app, from = "+15551230000") {
    this.app = app;
    this.from = from;
    this.callSid = `CA${String(++sid).padStart(32, "0")}`;
    this.received = [];
    this.waiters = [];
    this.closed = false;
  }

  // Ring the line. Returns the TwiML Twilio would get.
  // Rings the line. If the robocall gate answers, presses a key (unless
  // pressKey is false) and returns what the line does next.
  async ring({ pressKey = true } = {}) {
    const params = { CallSid: this.callSid, From: this.from, To: "+15550001111", AccountSid: "ACtest" };
    let r = await postSigned(this.app, "/voice", params);
    this.gate = /<Gather/.test(r.text) ? r.text : null;
    if (this.gate) r = await postSigned(this.app, "/voice/gate", pressKey ? { ...params, Digits: "1" } : params);
    this.twiml = r.text;
    return r;
  }

  async connect({ token } = {}) {
    const wsUrl = /<ConversationRelay url="([^"]+)"/.exec(this.twiml)[1].replace(/&amp;/g, "&");
    const callToken = token ?? /name="callToken" value="([^"]+)"/.exec(this.twiml)[1];
    this.ws = new WebSocket(wsUrl);
    this.ws.on("message", (raw) => {
      const msg = JSON.parse(raw.toString());
      this.received.push(msg);
      this.check();
    });
    this.ws.on("close", () => {
      this.closed = true;
      this.check();
    });
    await new Promise((r, j) => {
      this.ws.once("open", r);
      this.ws.once("error", j);
    });
    this.send({ type: "setup", sessionId: "VXtest", callSid: this.callSid, from: this.from, to: "+15550001111", direction: "inbound", customParameters: { callToken } });
  }

  send(msg) {
    this.ws.send(JSON.stringify(msg));
  }

  check() {
    for (const w of [...this.waiters]) {
      const hit = w.test();
      if (hit) {
        this.waiters.splice(this.waiters.indexOf(w), 1);
        clearTimeout(w.timer);
        w.resolve(hit);
      }
    }
  }

  // Wait until test() returns something truthy.
  waitFor(test, ms = 3000, what = "message") {
    const hit = test();
    if (hit) return Promise.resolve(hit);
    return new Promise((resolve, reject) => {
      const w = { test, resolve };
      w.timer = setTimeout(() => {
        this.waiters.splice(this.waiters.indexOf(w), 1);
        reject(new Error(`timed out waiting for ${what}; got ${JSON.stringify(this.received.slice(-6))}`));
      }, ms);
      this.waiters.push(w);
    });
  }

  // Full spoken lines (text tokens joined up to last:true), from index `from`.
  lines(from = 0) {
    const out = [];
    let cur = "";
    for (const m of this.received.slice(from)) {
      if (m.type !== "text") continue;
      cur += m.token;
      if (m.last) {
        if (cur.trim()) out.push(cur.trim());
        cur = "";
      }
    }
    return out;
  }

  // Wait for the n-th spoken line after mark (1-based).
  async line(mark, n = 1, ms = 3000) {
    return this.waitFor(() => this.lines(mark)[n - 1], ms, `spoken line ${n}`);
  }

  mark() {
    return this.received.length;
  }

  async say(text, n = 1) {
    const m = this.mark();
    this.send({ type: "prompt", voicePrompt: text, lang: "en-US", last: true });
    await this.line(m, n);
    return { mark: m, lines: this.lines(m) };
  }

  async press(digits) {
    for (const d of digits) this.send({ type: "dtmf", digit: d });
  }

  hangup() {
    if (!this.closed) this.ws.close();
  }
}

export function readJson(app, name) {
  app.line.flush();
  return JSON.parse(fs.readFileSync(path.join(app.dataDir, name), "utf8"));
}
