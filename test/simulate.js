// Talk to the line from your terminal, no phone needed.
//   npm run simulate                 scripted test brain, free
//   ANTHROPIC_API_KEY=... npm run simulate   the real characters (uses API credit)
// Type what you'd say. Type digits like "#6293" to press keys, "quit" to stop.

import readline from "node:readline";
import { startApp, FakeCall } from "./helpers.js";

const app = await startApp({ brain: process.env.ANTHROPIC_API_KEY ? "anthropic" : "mock", estimateSpeechMs: undefined, silenceNudgeSeconds: 60, silenceHangupSeconds: 60 });
const call = new FakeCall(app, process.env.CALLER || "+15550100000");
await call.ring();
console.log(`(brain: ${app.cfg.brain})\nOPERATOR: ${/welcomeGreeting="([^"]+)"/.exec(call.twiml)[1].replace(/&#?\w+;/g, "'")}`);
await call.connect();

let printed = 0;
let voice = "";
setInterval(() => {
  for (const m of call.received.slice(printed)) {
    if (m.type === "config") voice = ` [voice ${m.language.voice}]`;
    if (m.type === "play") process.stdout.write("\n  ~ click-chirp ~\n");
    if (m.type === "end") {
      console.log("\n(call ended)");
      process.exit(0);
    }
  }
  const lines = call.lines(0);
  const said = lines.slice(call.saidCount || 0);
  call.saidCount = lines.length;
  for (const l of said) console.log(`LINE${voice}: ${l}`);
  printed = call.received.length;
}, 100);

const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
rl.on("line", async (text) => {
  if (text.trim() === "quit") {
    await app.close();
    process.exit(0);
  }
  if (text.startsWith("#")) return call.press(text.slice(1));
  call.send({ type: "prompt", voicePrompt: text, lang: "en-US", last: true });
});
