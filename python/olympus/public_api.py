"""Read-only JSON for a companion website (see src/public-api.js). Nothing
here is secret and nothing here is about a caller."""

from __future__ import annotations

from starlette.responses import JSONResponse, Response

from .cast import CAST, CHARACTER_IDS, day_operator, operator_for
from .content import CONTENT
from .stories import season_for
from .util import iso

API_VERSION = 1


def public_character(id):
    c = CAST[id]
    return {
        "id": id,
        "name": c["name"],
        "kind": c.get("kind"),
        "tagline": c.get("tagline") or "",
        "callAbout": c.get("callAbout") or "",
        "nickname": ((c.get("nicknames") or [None])[0]) or "",
        "role": "operator" if c.get("operator") else "character",
    }


def visible_ids():
    hidden = set((CONTENT["secrets"].get("hidden") or {}).keys())
    return [id for id in CHARACTER_IDS if id not in hidden and not CAST[id].get("silent")]


def availability(cfg, line, date) -> dict:
    status, reason = "open", None
    if line.spend_stopped():
        status, reason = "closed", "resting"
    elif cfg.line_daily_minutes > 0 and line.minutes_used("")["line"] >= cfg.line_daily_minutes:
        status, reason = "closed", "resting"
    elif cfg.max_concurrent_calls > 0 and len(line.active) >= cfg.max_concurrent_calls:
        status, reason = "busy", "all_lines_busy"
    operator_id = operator_for(date, cfg.time_zone) if cfg.night_operator else day_operator()
    season = season_for(date, cfg.time_zone)
    return {
        "status": status,
        "reason": reason,
        "operatorOnDuty": {"id": operator_id, "name": CAST[operator_id]["name"]},
        "season": {"id": season["id"], "title": season["title"]} if season else None,
        "phoneNumber": cfg.line_phone_number or None,
        "checkedAt": iso(date),
    }


def public_api(cfg, line, now):
    allowed = cfg.website_origins or []

    def cors_headers(request) -> dict:
        h = {}
        origin = request.headers.get("origin")
        if not allowed:
            h["access-control-allow-origin"] = "*"
        elif origin and origin in allowed:
            h["access-control-allow-origin"] = origin
            h["vary"] = "origin"
        h["access-control-allow-methods"] = "GET, OPTIONS"
        h["access-control-allow-headers"] = "content-type"
        return h

    def send(request, status, body, max_age=0):
        headers = cors_headers(request)
        headers["cache-control"] = f"public, max-age={max_age}" if max_age else "no-store"
        return JSONResponse(body, status_code=status, headers=headers, media_type="application/json; charset=utf-8")

    def handle(request, path: str):
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=cors_headers(request))
        if request.method != "GET":
            return send(request, 405, {"error": "read_only"})
        parts = [p for p in path.split("/") if p]  # ["api", ...]
        if len(parts) == 2 and parts[1] == "characters":
            return send(request, 200, {"version": API_VERSION, "title": CONTENT["title"], "characters": [public_character(i) for i in visible_ids()]}, 300)
        if len(parts) == 3 and parts[1] == "characters":
            if parts[2] in visible_ids():
                return send(request, 200, {"version": API_VERSION, "character": public_character(parts[2])}, 300)
            return send(request, 404, {"error": "not_found"})
        if len(parts) == 2 and parts[1] == "availability":
            return send(request, 200, {"version": API_VERSION, **availability(cfg, line, now())})
        return send(request, 404, {"error": "not_found"})

    return handle
