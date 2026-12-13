// Olympus Switchboard: the web server Twilio talks to.
//
//   POST /voice          Twilio's "a call came in" webhook. Returns TwiML that
//                        connects the call to Conversation Relay.
//   WS   /relay          Conversation Relay's WebSocket for the live call.
//   POST /action         Called when the Conversation Relay session ends.
//   GET  /sounds/...     The transfer sound.
//   GET  /live           Optional live transcript page for filming the demo.
//   GET  /health         For the host's health check.

import http from "node:http";
import crypto from "node:crypto";
import { WebSocketServer } from "ws";
import { loadConfig } from "./config.js";
import { makeBrain } from "./brain/index.js";
import { LineState } from "./memory.js";
import { CallSession } from "./session.js";
import { dayOperator, operatorFor } from "./cast.js";
import { closedTwiml, connectTwiml, hangupTwiml, validSignature, welcomeLine } from "./twilio.js";
import { transferWav } from "./sounds.js";
import { livePage } from "./live.js";

export async function createServer(overrides = {}) {
  const cfg = { ...loadConfig(), ...overrides };
  const brain = overrides.brainInstance || (await makeBrain(cfg));
  const line = overrides.lineState || new LineState(cfg, overrides.now);
  const now = overrides.now || (() => new Date());
  const wav = transferWav();

  const tokens = new Map(); // callSid -> { token, from, operatorId, welcome, exp }
  const sessions = new Map(); // callSid -> CallSession
  const liveClients = new Set();

  const showcaseFor = (from) =>
    cfg.showcaseKey && cfg.showcaseNumbers.includes(from)
      ? (event) => {
          const data = `data: ${JSON.stringify(event)}\n\n`;
          for (const res of liveClients) res.write(data);
        }
      : null;

  function readBody(req) {
    return new Promise((resolve, reject) => {
      let body = "";
      req.on("data", (c) => {
        body += c;
        if (body.length > 64 * 1024) {
          reject(new Error("body too large"));
          req.destroy();
        }
      });
      req.on("end", () => resolve(body));
      req.on("error", reject);
    });
  }

  function publicUrl(req) {
    const base = cfg.publicBaseUrl || `http://${req.headers.host}`;
    return base + req.url;
  }

  async function twilioParams(req, res) {
    const body = await readBody(req);
    const params = Object.fromEntries(new URLSearchParams(body));
    if (cfg.validateTwilioSignature && !validSignature(cfg.twilioAuthToken, publicUrl(req), params, req.headers["x-twilio-signature"])) {
      res.writeHead(403).end("forbidden");
      return null;
    }
    return params;
  }

  function sendXml(res, xml) {
    res.writeHead(200, { "Content-Type": "text/xml" }).end(xml);
  }

  const server = http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url, "http://x");
      if (req.method === "GET" && url.pathname === "/health") {
        return res.writeHead(200, { "Content-Type": "application/json" }).end(JSON.stringify({ ok: true, calls: line.active.size }));
      }
      if (req.method === "GET" && url.pathname === "/sounds/transfer.wav") {
        return res.writeHead(200, { "Content-Type": "audio/wav", "Content-Length": wav.length, "Cache-Control": "public, max-age=86400" }).end(wav);
      }
      if (req.method === "POST" && url.pathname === "/voice") {
        const p = await twilioParams(req, res);
        if (!p) return;
        const from = p.From || "unknown";
        const callSid = p.CallSid;
        if (!callSid) return res.writeHead(400).end("missing CallSid");
        const key = line.callerKey(from);
        const blocked = line.checkCaps(from, key);
        if (blocked) return sendXml(res, closedTwiml(blocked));
        const operatorId = cfg.nightOperator ? operatorFor(now(), cfg.timeZone) : dayOperator();
        const returning = Boolean(line.recall(key));
        const welcome = welcomeLine({ operatorId, returning });
        const token = crypto.randomBytes(16).toString("hex");
        tokens.set(callSid, { token, from, operatorId, welcome, exp: Date.now() + 60000 });
        const base = cfg.publicBaseUrl || `http://${req.headers.host}`;
        const wsUrl = base.replace(/^http/, "ws") + "/relay";
        return sendXml(res, connectTwiml({ wsUrl, actionUrl: `${base}/action`, operatorId, welcome, callToken: token }));
      }
      if (req.method === "POST" && url.pathname === "/action") {
        const p = await twilioParams(req, res);
        if (!p) return;
        const s = sessions.get(p.CallSid);
        if (s) {
          s.finish();
          sessions.delete(p.CallSid);
        }
        return sendXml(res, hangupTwiml);
      }
      if (req.method === "GET" && (url.pathname === "/live" || url.pathname === "/live/events")) {
        if (!cfg.showcaseKey || url.searchParams.get("key") !== cfg.showcaseKey) return res.writeHead(404).end("not found");
        if (url.pathname === "/live") return res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" }).end(livePage());
        res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache", Connection: "keep-alive" });
        res.write(": connected\n\n");
        liveClients.add(res);
        req.on("close", () => liveClients.delete(res));
        return;
      }
      res.writeHead(404).end("not found");
    } catch (err) {
      console.error("http error:", err);
      if (!res.headersSent) res.writeHead(500).end("error");
    }
  });

  const wss = new WebSocketServer({ server, path: "/relay" });
  wss.on("connection", (ws) => {
    let session = null;
    const setupTimer = setTimeout(() => !session && ws.close(), 10000);

    ws.on("message", (raw) => {
      let msg;
      try {
        msg = JSON.parse(raw.toString());
      } catch {
        return;
      }
      if (!session) {
        if (msg.type !== "setup") return;
        clearTimeout(setupTimer);
        const existing = sessions.get(msg.callSid);
        if (msg.connectionType === "reconnect" && existing && !existing.ended) {
          session = existing;
          session.attach(ws);
          return;
        }
        // Only calls that came through our signed /voice webhook get in.
        const t = tokens.get(msg.callSid);
        const given = msg.customParameters?.callToken;
        if (!t || t.exp < Date.now() || !given || given !== t.token) {
          console.error(`relay: rejected setup for ${msg.callSid}`);
          ws.close();
          return;
        }
        tokens.delete(msg.callSid);
        line.callStarted(msg.callSid, line.callerKey(t.from));
        session = new CallSession({
          cfg,
          brain,
          line,
          now,
          setup: { ...msg, from: t.from },
          operatorId: t.operatorId,
          welcomeLine: t.welcome,
          showcase: showcaseFor(t.from),
        });
        session.attach(ws);
        sessions.set(msg.callSid, session);
        return;
      }
      session.onMessage(msg);
    });

    ws.on("close", () => {
      clearTimeout(setupTimer);
      if (!session || session.ended) return;
      // Conversation Relay may reconnect; give it a moment before closing out.
      const s = session;
      setTimeout(() => {
        if (s.ws === ws && !s.ended) {
          s.finish();
          sessions.delete(s.callSid);
        }
      }, 15000);
    });
  });

  // Expire unused call tokens.
  const sweeper = setInterval(() => {
    for (const [sid, t] of tokens) if (t.exp < Date.now()) tokens.delete(sid);
  }, 30000);
  sweeper.unref();

  return {
    cfg,
    server,
    line,
    sessions,
    listen: (port = cfg.port) => new Promise((r) => server.listen(port, () => r(server.address().port))),
    close: async () => {
      clearInterval(sweeper);
      for (const s of sessions.values()) s.finish();
      for (const c of wss.clients) c.terminate();
      for (const res of liveClients) res.end();
      line.flush();
      await new Promise((r) => server.close(r));
    },
  };
}

// Run directly: node src/server.js
if (import.meta.url === `file://${process.argv[1]}`) {
  const app = await createServer();
  const port = await app.listen();
  console.log(`Olympus Switchboard listening on port ${port} (brain: ${app.cfg.brain})`);
  const stop = async () => {
    await app.close();
    process.exit(0);
  };
  process.on("SIGTERM", stop);
  process.on("SIGINT", stop);
}
