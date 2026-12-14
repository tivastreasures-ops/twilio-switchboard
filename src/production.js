// Production recordings: the owner's own calls, saved for animation.
//
// Only calls FROM a number in RECORD_NUMBERS are recorded. For those calls:
//   - Twilio records the audio (<Start><Recording>, two channels: the caller on
//     one, the characters on the other, so voices can be cut apart cleanly).
//   - This server keeps a transcript: who spoke, which character, what was said,
//     and when.
//   - When Twilio says the recording is ready, the server downloads the audio
//     next to the transcript (DOWNLOAD_RECORDINGS=true).
//
// Everything is written on the host under PRODUCTION_DIR (default
// DATA_DIR/production), one folder per call. Nothing is ever written into the
// code repository. Calls from any other number are never recorded and no
// transcript is kept.
//
// The owner fetches the files with the admin key:
//   GET /production?key=ADMIN_KEY                 list of recorded calls
//   GET /production/<folder>/<file>?key=ADMIN_KEY one file (transcript.txt,
//                                                 transcript.json, audio.wav,
//                                                 recording.json)
// or runs `npm run pull-production` (scripts/pull-production.js).

import fs from "node:fs";
import path from "node:path";

const SAFE = /^[A-Za-z0-9_-][A-Za-z0-9._-]*$/; // no slashes, no leading dot (so no "..")

export class ProductionRecorder {
  constructor(cfg, { fetchImpl = fetch } = {}) {
    this.cfg = cfg;
    this.dir = cfg.productionDir || path.join(cfg.dataDir || "./data", "production");
    this.fetch = fetchImpl;
    this.calls = new Map(); // callSid -> { folder, lines, started, from, characters }
  }

  shouldRecord(from) {
    return this.cfg.recordNumbers.includes(from);
  }

  folderFor(callSid, startedAt) {
    // Date first so folders sort by time; the CallSid keeps them unique.
    const stamp = startedAt.toISOString().replace(/[:]/g, "-").replace(/\..+$/, "");
    return `${stamp}_${callSid}`;
  }

  start(callSid, { startedAt = new Date(), operatorId } = {}) {
    if (!SAFE.test(callSid)) return null;
    const folder = this.folderFor(callSid, startedAt);
    const rec = { folder, lines: [], started: startedAt.toISOString(), operatorId, characters: new Set(operatorId ? [operatorId] : []) };
    this.calls.set(callSid, rec);
    fs.mkdirSync(path.join(this.dir, folder), { recursive: true });
    this.writeJson(folder, "call.json", { callSid, started: rec.started, operator: operatorId || null, status: "in progress" });
    return rec;
  }

  // One spoken line. speaker is "Caller" or a character's display name.
  line(callSid, { speaker, characterId = null, text, at = Date.now() }) {
    const rec = this.calls.get(callSid);
    if (!rec || !text) return;
    if (characterId) rec.characters.add(characterId);
    const offsetSec = Math.max(0, Math.round((at - Date.parse(rec.started)) / 100) / 10);
    rec.lines.push({ t: offsetSec, speaker, character: characterId, text });
  }

  finish(callSid, { reason = "ended" } = {}) {
    const rec = this.calls.get(callSid);
    if (!rec) return null;
    this.calls.delete(callSid);
    const characters = [...rec.characters];
    this.writeJson(rec.folder, "transcript.json", { callSid, started: rec.started, characters, lines: rec.lines });
    const txt = rec.lines.map((l) => `[${formatTime(l.t)}] ${l.speaker}: ${l.text}`).join("\n");
    fs.writeFileSync(path.join(this.dir, rec.folder, "transcript.txt"), `Call ${callSid}\nStarted ${rec.started}\nCharacters: ${characters.join(", ")}\n\n${txt}\n`);
    const meta = this.readJson(rec.folder, "call.json") || {};
    this.writeJson(rec.folder, "call.json", { ...meta, callSid, started: rec.started, ended: new Date().toISOString(), reason, characters, status: "ended" });
    return rec.folder;
  }

  // Twilio's recordingStatusCallback. params are the POSTed fields.
  async recordingStatus(params) {
    const callSid = params.CallSid;
    if (!callSid || !SAFE.test(callSid)) return;
    const folder = this.findFolder(callSid);
    if (!folder) {
      console.error(`production: recording status for an unknown call ${callSid}`);
      return;
    }
    const info = {
      recordingSid: params.RecordingSid || null,
      status: params.RecordingStatus || null,
      durationSec: params.RecordingDuration ? Number(params.RecordingDuration) : null,
      channels: params.RecordingChannels ? Number(params.RecordingChannels) : null,
      track: params.RecordingTrack || null,
      source: params.RecordingSource || null,
      // The recording also stays in the Twilio console under Monitor > Call recordings.
      twilioMediaUrl: params.RecordingUrl || null,
      received: new Date().toISOString(),
    };
    this.writeJson(folder, "recording.json", info);
    if (info.status === "completed" && info.twilioMediaUrl && this.cfg.downloadRecordings) {
      await this.download(folder, info.twilioMediaUrl, params.AccountSid);
    }
  }

  async download(folder, mediaUrl, accountSid) {
    // Twilio media URLs need the account's credentials when "HTTP auth on media
    // URLs" is on (the default for new accounts).
    try {
      if (!/^https:\/\/api\.twilio\.com\//.test(mediaUrl)) throw new Error("not a Twilio media address");
      const headers = {};
      if (accountSid && this.cfg.twilioAuthToken) headers.authorization = `Basic ${Buffer.from(`${accountSid}:${this.cfg.twilioAuthToken}`).toString("base64")}`;
      const res = await this.fetch(`${mediaUrl}.wav`, { headers });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const buf = Buffer.from(await res.arrayBuffer());
      fs.writeFileSync(path.join(this.dir, folder, "audio.wav"), buf);
    } catch (err) {
      console.error(`production: could not download the recording for ${folder}: ${err.message}. It is still in the Twilio console.`);
    }
  }

  findFolder(callSid) {
    const live = this.calls.get(callSid);
    if (live) return live.folder;
    if (!fs.existsSync(this.dir)) return null;
    return fs.readdirSync(this.dir).find((f) => f.endsWith(`_${callSid}`)) || null;
  }

  list() {
    if (!fs.existsSync(this.dir)) return [];
    return fs
      .readdirSync(this.dir)
      .filter((f) => SAFE.test(f) && fs.statSync(path.join(this.dir, f)).isDirectory())
      .sort()
      .reverse()
      .map((folder) => ({ folder, ...(this.readJson(folder, "call.json") || {}), files: fs.readdirSync(path.join(this.dir, folder)) }));
  }

  // Path of one file, or null if the name is not safe or it doesn't exist.
  filePath(folder, file) {
    if (!SAFE.test(folder || "") || !SAFE.test(file || "")) return null;
    const p = path.join(this.dir, folder, file);
    return fs.existsSync(p) ? p : null;
  }

  writeJson(folder, name, data) {
    fs.writeFileSync(path.join(this.dir, folder, name), JSON.stringify(data, null, 2));
  }

  readJson(folder, name) {
    try {
      return JSON.parse(fs.readFileSync(path.join(this.dir, folder, name), "utf8"));
    } catch {
      return null;
    }
  }
}

function formatTime(sec) {
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}
