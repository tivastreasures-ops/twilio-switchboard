// Read-only JSON for a companion website: who is on the line and whether the
// line is taking calls. Nothing here is secret and nothing here is about a
// caller: no phone numbers, no transcripts, no recordings, no spending.
//
//   GET /api/characters      The cast a website can show (hidden characters left out).
//   GET /api/characters/:id  One character.
//   GET /api/availability    Open / busy / closed, who answers right now, the season.
//
// Character sheets (the prompts) and voice ids stay on the server.

import { CAST, CHARACTER_IDS, dayOperator, operatorFor } from "./cast.js";
import { CONTENT } from "./content.js";
import { seasonFor } from "./stories.js";

export const API_VERSION = 1;

function publicCharacter(id) {
  const c = CAST[id];
  return {
    id,
    name: c.name,
    kind: c.kind,
    tagline: c.tagline || "",
    role: c.operator ? "operator" : "character",
    // What a caller can say to be put through, e.g. "Helen of Troy".
    askFor: (c.aka || []).slice(0, 3),
  };
}

function visibleIds() {
  const hidden = new Set(Object.keys(CONTENT.secrets.hidden || {}));
  return CHARACTER_IDS.filter((id) => !hidden.has(id) && !CAST[id].silent);
}

export function availability(cfg, line, date) {
  let status = "open";
  let reason = null;
  const { maxConcurrentCalls, spendHardStopUsd, lineDailyMinutes } = cfg;
  if (spendHardStopUsd > 0 && line.monthSpend().estimatedUsd >= spendHardStopUsd) {
    status = "closed";
    reason = "resting";
  } else if (lineDailyMinutes > 0 && line.minutesUsed("").line >= lineDailyMinutes) {
    status = "closed";
    reason = "resting";
  } else if (maxConcurrentCalls > 0 && line.active.size >= maxConcurrentCalls) {
    status = "busy";
    reason = "all_lines_busy";
  }
  const operatorId = cfg.nightOperator ? operatorFor(date, cfg.timeZone) : dayOperator();
  const season = seasonFor(date, cfg.timeZone);
  return {
    status,
    reason,
    operatorOnDuty: { id: operatorId, name: CAST[operatorId].name },
    season: season ? { id: season.id, title: season.title } : null,
    phoneNumber: cfg.linePhoneNumber || null,
    checkedAt: date.toISOString(),
  };
}

export function publicApi({ cfg, line, now }) {
  const allowed = cfg.websiteOrigins || [];

  function cors(req, res) {
    const origin = req.headers.origin;
    if (!allowed.length) res.setHeader("access-control-allow-origin", "*");
    else if (origin && allowed.includes(origin)) {
      res.setHeader("access-control-allow-origin", origin);
      res.setHeader("vary", "origin");
    }
    res.setHeader("access-control-allow-methods", "GET, OPTIONS");
    res.setHeader("access-control-allow-headers", "content-type");
  }

  function send(res, status, body, maxAge = 0) {
    res.writeHead(status, {
      "content-type": "application/json; charset=utf-8",
      "cache-control": maxAge ? `public, max-age=${maxAge}` : "no-store",
    });
    res.end(JSON.stringify(body));
  }

  // Returns true when it handled the request.
  return function handle(req, res, url) {
    if (!url.pathname.startsWith("/api/")) return false;
    cors(req, res);
    if (req.method === "OPTIONS") {
      res.writeHead(204);
      res.end();
      return true;
    }
    if (req.method !== "GET") {
      send(res, 405, { error: "read_only" });
      return true;
    }
    const parts = url.pathname.split("/").filter(Boolean); // ["api", ...]
    if (parts[1] === "characters" && parts.length === 2) {
      send(res, 200, { version: API_VERSION, title: CONTENT.title, characters: visibleIds().map(publicCharacter) }, 300);
    } else if (parts[1] === "characters" && parts.length === 3) {
      const id = parts[2];
      if (visibleIds().includes(id)) send(res, 200, { version: API_VERSION, character: publicCharacter(id) }, 300);
      else send(res, 404, { error: "not_found" });
    } else if (parts[1] === "availability" && parts.length === 2) {
      send(res, 200, { version: API_VERSION, ...availability(cfg, line, now()) });
    } else {
      send(res, 404, { error: "not_found" });
    }
    return true;
  };
}
