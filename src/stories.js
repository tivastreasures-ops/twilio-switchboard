// Running stories: what each character is up to today.
//
// Each season has a date window (Los Angeles time) and, per character, a list
// of beats. The beat moves forward one step a day through the window, so a
// caller who rings back tomorrow hears what happened next. After the last beat
// the story stays on its last beat until the season ends.

import { CONTENT } from "./content.js";

// Seasons come from content/<pack>/seasons/*.json, default beats from
// content/<pack>/default-beats.json.
const SEASONS = CONTENT.seasons;
const DEFAULT_BEATS = CONTENT.defaultBeats;

// Month-day string like "12-25" for a date in a time zone.
function monthDay(date, tz) {
  const parts = new Intl.DateTimeFormat("en-US", { month: "2-digit", day: "2-digit", timeZone: tz }).formatToParts(date);
  const m = parts.find((p) => p.type === "month").value;
  const d = parts.find((p) => p.type === "day").value;
  return `${m}-${d}`;
}

function yearOf(date, tz) {
  return Number(new Intl.DateTimeFormat("en-US", { year: "numeric", timeZone: tz }).format(date));
}

function inWindow(md, from, to) {
  return from <= to ? md >= from && md <= to : md >= from || md <= to;
}

// Days since the season started (wraps across New Year).
function daysIntoSeason(date, season, tz) {
  const y = yearOf(date, tz);
  const md = monthDay(date, tz);
  const [fm, fd] = season.from.split("-").map(Number);
  let startYear = y;
  if (season.from > season.to && md <= season.to) startYear = y - 1;
  const start = Date.UTC(startYear, fm - 1, fd);
  const [cm, cd] = md.split("-").map(Number);
  const today = Date.UTC(y, cm - 1, cd);
  return Math.max(0, Math.round((today - start) / 86400000));
}

export function seasonFor(date, tz = "America/Los_Angeles") {
  const md = monthDay(date, tz);
  return SEASONS.find((s) => inWindow(md, s.from, s.to)) || null;
}

// Today's beat for every character, as { characterId: "..." }.
export function todaysBeats(date, castIds, tz = "America/Los_Angeles") {
  const season = seasonFor(date, tz);
  const day = season ? daysIntoSeason(date, season, tz) : 0;
  const out = {};
  for (const id of castIds) {
    const list = (season && season.beats[id]) || DEFAULT_BEATS[id] || [CONTENT.ordinaryDayBeat];
    out[id] = list[Math.min(day, list.length - 1)];
  }
  return { season: season ? season.title : CONTENT.ordinaryWeekTitle, beats: out };
}
