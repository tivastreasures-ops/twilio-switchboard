// Loads the line's "content pack": the cast, their storylines, secrets and
// shared news events. Everything a caller hears that is specific to one show
// lives in a folder of JSON files, not in the code:
//
//   content/<pack>/cast.json            characters, voices, operator shifts, fixed lines
//   content/<pack>/seasons/*.json       one file per seasonal storyline (date window + daily beats)
//   content/<pack>/default-beats.json   what each character is up to outside any season
//   content/<pack>/secrets.json         secret words, keypad codes, hidden characters
//   content/<pack>/events.json          the shared "Olympus news" counters
//
// CONTENT_DIR picks the pack (default: content/olympus). To change a season,
// add, edit or remove a file in seasons/ and restart the server. No rebuild,
// no code change. A private pack can live outside this repository: point
// CONTENT_DIR at it on the host.

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
export const DEFAULT_CONTENT_DIR = path.join(ROOT, "content", "olympus");

function readJson(file, fallback) {
  if (!fs.existsSync(file)) {
    if (fallback !== undefined) return fallback;
    throw new Error(`content: missing ${file}`);
  }
  try {
    return JSON.parse(fs.readFileSync(file, "utf8"));
  } catch (err) {
    throw new Error(`content: ${file} is not valid JSON (${err.message})`);
  }
}

export function loadContent(dir = process.env.CONTENT_DIR || DEFAULT_CONTENT_DIR) {
  const castFile = readJson(path.join(dir, "cast.json"));
  const characters = castFile.characters || {};
  const ids = Object.keys(characters);
  const seasonsDir = path.join(dir, "seasons");
  const seasons = fs.existsSync(seasonsDir)
    ? fs
        .readdirSync(seasonsDir)
        .filter((f) => f.endsWith(".json"))
        .sort()
        .map((f) => ({ id: path.basename(f, ".json"), ...readJson(path.join(seasonsDir, f)) }))
        .filter((s) => s.enabled !== false)
    : [];
  const content = {
    dir,
    title: castFile.title || "Switchboard",
    showIntro: castFile.showIntro || "You are the cast of a comedy phone line.",
    sharedTone: castFile.sharedTone || "",
    safetyRules: castFile.safetyRules || [],
    bulletinName: castFile.bulletinName || "bulletin",
    defaultVoice: castFile.defaultVoice,
    defaultFallbackLine: castFile.defaultFallbackLine || "Sorry, the line just crackled. Could you say that again?",
    giveUpLine: castFile.giveUpLine || "The line is having a stormy day. Please call back a little later. Goodbye for now!",
    timeUpLine: castFile.timeUpLine || "That's all the time we have for this call. Call back soon. Goodbye!",
    ordinaryWeekTitle: castFile.ordinaryWeekTitle || "An ordinary week",
    ordinaryDayBeat: castFile.ordinaryDayBeat || "Having an ordinary day.",
    operators: castFile.operators || {},
    characters,
    ids,
    seasons,
    defaultBeats: readJson(path.join(dir, "default-beats.json"), {}),
    events: readJson(path.join(dir, "events.json"), {}),
    secrets: { spoken: [], keypad: [], hidden: {}, promptRules: [], speechHints: [], ...readJson(path.join(dir, "secrets.json"), {}) },
  };
  validate(content);
  return content;
}

// Fails fast at startup with a clear message, so a typo in a seasonal file
// never reaches a live call.
export function validate(c) {
  const problems = [];
  if (!c.ids.length) problems.push("cast.json has no characters");
  if (!c.defaultVoice) problems.push("cast.json needs defaultVoice");
  for (const [id, ch] of Object.entries(c.characters)) {
    if (!/^[a-z][a-z0-9_]*$/.test(id)) problems.push(`character id "${id}" must be lowercase letters, digits or _`);
    for (const k of ["name", "voice", "sheet"]) if (!ch[k]) problems.push(`character ${id} needs ${k}`);
    if (!Array.isArray(ch.aka) || !ch.aka.length) problems.push(`character ${id} needs aka (names callers might say)`);
    if (ch.callAbout !== undefined && typeof ch.callAbout !== "string") problems.push(`character ${id}: callAbout must be text`);
    if (ch.topics !== undefined && (!Array.isArray(ch.topics) || ch.topics.some((t) => typeof t !== "string" || !t))) problems.push(`character ${id}: topics must be a list of words`);
  }
  const { day, night } = c.operators;
  if (!c.characters[day]) problems.push(`operators.day "${day}" is not a character`);
  if (night && !c.characters[night]) problems.push(`operators.night "${night}" is not a character`);
  for (const op of [day, night].filter(Boolean)) {
    if (c.characters[op] && !c.characters[op].welcome?.first) problems.push(`operator ${op} needs welcome.first`);
  }
  const dateRe = /^\d{2}-\d{2}$/;
  for (const s of c.seasons) {
    if (!dateRe.test(s.from || "") || !dateRe.test(s.to || "")) problems.push(`season ${s.id} needs from/to like "12-01"`);
    for (const id of Object.keys(s.beats || {})) if (!c.characters[id]) problems.push(`season ${s.id} has beats for unknown character "${id}"`);
  }
  const secretIds = new Set(c.secrets.spoken.map((s) => s.id));
  for (const s of c.secrets.spoken) {
    try {
      new RegExp(s.pattern, "i");
    } catch {
      problems.push(`secret ${s.id} has a bad pattern`);
    }
  }
  for (const k of c.secrets.keypad) {
    if (!/^[0-9*#]{2,8}$/.test(k.code || "")) problems.push(`keypad code ${k.id} must be 2 to 8 keypad digits`);
    if (k.code === "0") problems.push("keypad code 0 is reserved for the operator");
    if (!c.characters[k.transferTo]) problems.push(`keypad code ${k.id} goes to unknown character "${k.transferTo}"`);
  }
  for (const [id, h] of Object.entries(c.secrets.hidden)) {
    if (!c.characters[id]) problems.push(`hidden character "${id}" is not in the cast`);
    if (!secretIds.has(h.unlockedBy)) problems.push(`hidden character ${id} is unlocked by unknown secret "${h.unlockedBy}"`);
    if (h.foundEvent && !c.events[h.foundEvent]) problems.push(`hidden character ${id} logs unknown event "${h.foundEvent}"`);
  }
  if (problems.length) throw new Error(`content pack ${c.dir} has problems:\n- ${problems.join("\n- ")}`);
}

export const CONTENT = loadContent();
