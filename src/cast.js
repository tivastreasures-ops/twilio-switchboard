// The cast of the line, read from the content pack (see src/content.js).
//
// Characters, voices and character sheets live in content/<pack>/cast.json.
// Voices are ElevenLabs library voices, written the way Conversation Relay
// expects: "<voiceId>-<model>". If Twilio rejects a voice, the call falls back
// to the pack's defaultVoice automatically and keeps going.

import { CONTENT } from "./content.js";

export const DEFAULT_VOICE = CONTENT.defaultVoice;
export const CAST = CONTENT.characters;
export const CHARACTER_IDS = CONTENT.ids;

// Day operator and night operator (line time zone). Without a night operator,
// the day operator answers around the clock.
export function operatorFor(date, tz = "America/Los_Angeles") {
  const { day, night, nightStartsHour = 22, nightEndsHour = 6 } = CONTENT.operators;
  if (!night) return day;
  const hour = Number(new Intl.DateTimeFormat("en-US", { hour: "numeric", hourCycle: "h23", timeZone: tz }).format(date));
  const isNight = nightStartsHour > nightEndsHour ? hour >= nightStartsHour || hour < nightEndsHour : hour >= nightStartsHour && hour < nightEndsHour;
  return isNight ? night : day;
}

export function dayOperator() {
  return CONTENT.operators.day;
}
