// The switchboard directory: who a caller can be put through to when they
// don't know who to ask for. Built from the content pack (callAbout, topics).
//
// Left out: the operators (they're the ones asking), hidden characters (their
// lines are secrets), and anyone marked silent. Hera is not a character at
// all: she never comes to the phone.

import { CAST, CHARACTER_IDS } from "./cast.js";
import { CONTENT } from "./content.js";

export const SURPRISE = "surprise";

export function directoryIds() {
  const hidden = new Set(Object.keys(CONTENT.secrets.hidden || {}));
  return CHARACTER_IDS.filter((id) => !CAST[id].operator && !hidden.has(id) && !CAST[id].silent);
}

function dayNumber(date, tz) {
  const ymd = new Intl.DateTimeFormat("en-CA", { timeZone: tz }).format(date); // 2026-12-14
  return Math.floor(Date.parse(`${ymd}T00:00:00Z`) / 86400000);
}

// A short menu for a caller who still can't decide: `size` characters, a
// different set each day, preferring people the caller hasn't met yet.
export function menuFor({ date = new Date(), tz = "America/Los_Angeles", met = [], size = 3 } = {}) {
  const ids = directoryIds();
  if (!ids.length) return [];
  const start = ((dayNumber(date, tz) % ids.length) + ids.length) % ids.length;
  const rotated = [...ids.slice(start), ...ids.slice(0, start)];
  const seen = new Set(met);
  const ordered = [...rotated.filter((id) => !seen.has(id)), ...rotated.filter((id) => seen.has(id))];
  return ordered.slice(0, Math.min(size, ordered.length));
}

// "Surprise me": a random character from the directory, never the one the
// caller is talking to, preferring someone they haven't met.
export function surprisePick({ active, met = [], random = Math.random } = {}) {
  const ids = directoryIds().filter((id) => id !== active);
  if (!ids.length) return null;
  const seen = new Set(met);
  const fresh = ids.filter((id) => !seen.has(id));
  const pool = fresh.length ? fresh : ids;
  return pool[Math.min(pool.length - 1, Math.floor(random() * pool.length))];
}

// The directory as the operators see it in their instructions.
export function directoryText() {
  return directoryIds()
    .map((id) => {
      const c = CAST[id];
      const about = c.callAbout ? `call about ${c.callAbout}` : c.tagline || "";
      return `- ${c.name} (id: ${id}, ${c.kind}): ${about}.`;
    })
    .join("\n");
}
