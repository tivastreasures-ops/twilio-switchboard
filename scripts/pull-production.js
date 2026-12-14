// Downloads the owner's recorded calls from the running server to this computer.
//
//   SERVER=https://your-host.example.com ADMIN_KEY=... npm run pull-production
//
// Files go to ./production-download/<folder>/ (ignored by git). Folders already
// downloaded with their audio are skipped.

import fs from "node:fs";
import path from "node:path";

const server = (process.env.SERVER || process.env.PUBLIC_BASE_URL || "").replace(/\/$/, "");
const key = process.env.ADMIN_KEY || "";
const out = process.env.OUT_DIR || "./production-download";
if (server && !server.startsWith("https://") && !/^http:\/\/(localhost|127\.0\.0\.1)(:|$)/.test(server)) {
  console.error("SERVER must start with https:// so the key isn't sent in the clear.");
  process.exit(1);
}
const SAFE = /^[A-Za-z0-9_-][A-Za-z0-9._-]*$/;

if (!server || !key) {
  console.error("Set SERVER (the line's https address) and ADMIN_KEY.");
  process.exit(1);
}

const headers = { authorization: `Bearer ${key}` };
const res = await fetch(`${server}/production`, { headers });
if (!res.ok) {
  console.error(`The server answered ${res.status}. Check SERVER and ADMIN_KEY.`);
  process.exit(1);
}
const { calls } = await res.json();
let got = 0;
for (const call of calls) {
  if (!SAFE.test(call.folder)) continue;
  const dir = path.join(out, call.folder);
  if (fs.existsSync(path.join(dir, "audio.wav")) || (fs.existsSync(dir) && !call.files.includes("audio.wav") && call.status === "ended" && fs.existsSync(path.join(dir, "transcript.txt")))) continue;
  fs.mkdirSync(dir, { recursive: true });
  for (const file of call.files) {
    if (!SAFE.test(file)) continue;
    const r = await fetch(`${server}/production/${call.folder}/${file}`, { headers });
    if (!r.ok) {
      console.error(`  ${call.folder}/${file}: ${r.status}`);
      continue;
    }
    fs.writeFileSync(path.join(dir, file), Buffer.from(await r.arrayBuffer()));
  }
  got += 1;
  console.log(`${call.folder}: ${call.files.join(", ")}`);
}
console.log(got ? `Saved ${got} call(s) to ${out}` : "Nothing new.");
