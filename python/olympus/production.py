"""Production recordings: the owner's own calls, saved for animation (see
src/production.js).

Only calls FROM a number in RECORD_NUMBERS are recorded. Files are written on
the host under PRODUCTION_DIR (default DATA_DIR/production), one folder per
call, never into the code repository.
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
from datetime import datetime, timezone

import httpx

from .util import iso, js_round, now_ms

SAFE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*")  # no slashes, no leading dot (so no "..")


def _safe(s) -> bool:
    return bool(s) and SAFE.fullmatch(s) is not None


async def default_fetch(url: str, headers: dict):
    """Returns (status, body bytes)."""
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        r = await client.get(url, headers=headers)
        return r.status_code, r.content


def _format_time(sec: float) -> str:
    return f"{int(sec // 60):02d}:{int(sec % 60):02d}"


class ProductionRecorder:
    def __init__(self, cfg, fetch=None):
        self.cfg = cfg
        self.dir = cfg.production_dir or os.path.join(cfg.data_dir or "./data", "production")
        self.fetch = fetch or default_fetch
        self.calls: dict = {}

    def should_record(self, frm) -> bool:
        return frm in self.cfg.record_numbers

    def folder_for(self, call_sid, started_at: datetime) -> str:
        stamp = started_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S")
        return f"{stamp}_{call_sid}"

    def start(self, call_sid, started_at=None, operator_id=None):
        if not _safe(call_sid):
            return None
        started_at = started_at or datetime.now(timezone.utc)
        folder = self.folder_for(call_sid, started_at)
        rec = {"folder": folder, "lines": [], "started": iso(started_at), "startedMs": started_at.timestamp() * 1000, "operatorId": operator_id, "characters": [operator_id] if operator_id else []}
        self.calls[call_sid] = rec
        os.makedirs(os.path.join(self.dir, folder), exist_ok=True)
        self.write_json(folder, "call.json", {"callSid": call_sid, "started": rec["started"], "operator": operator_id, "status": "in progress"})
        return rec

    def line(self, call_sid, event: dict):
        rec = self.calls.get(call_sid)
        text = event.get("text")
        if not rec or not text:
            return
        cid = event.get("characterId")
        if cid and cid not in rec["characters"]:
            rec["characters"].append(cid)
        at = event.get("at") or now_ms()
        offset = max(0, js_round((at - rec["startedMs"]) / 100) / 10)
        rec["lines"].append({"t": offset, "speaker": event.get("speaker"), "character": cid, "text": text})

    def finish(self, call_sid, reason="ended"):
        rec = self.calls.pop(call_sid, None)
        if not rec:
            return None
        chars = rec["characters"]
        self.write_json(rec["folder"], "transcript.json", {"callSid": call_sid, "started": rec["started"], "characters": chars, "lines": rec["lines"]})
        txt = "\n".join(f"[{_format_time(l['t'])}] {l['speaker']}: {l['text']}" for l in rec["lines"])
        with open(os.path.join(self.dir, rec["folder"], "transcript.txt"), "w", encoding="utf-8") as f:
            f.write(f"Call {call_sid}\nStarted {rec['started']}\nCharacters: {', '.join(chars)}\n\n{txt}\n")
        meta = self.read_json(rec["folder"], "call.json") or {}
        self.write_json(rec["folder"], "call.json", {**meta, "callSid": call_sid, "started": rec["started"], "ended": iso(datetime.now(timezone.utc)), "reason": reason, "characters": chars, "status": "ended"})
        return rec["folder"]

    async def recording_status(self, params: dict):
        """Twilio's recordingStatusCallback."""
        call_sid = params.get("CallSid")
        if not call_sid or not _safe(call_sid):
            return
        folder = self.find_folder(call_sid)
        if not folder:
            print(f"production: recording status for an unknown call {call_sid}", file=sys.stderr)
            return
        info = {
            "recordingSid": params.get("RecordingSid") or None,
            "status": params.get("RecordingStatus") or None,
            "durationSec": float(params["RecordingDuration"]) if params.get("RecordingDuration") else None,
            "channels": int(params["RecordingChannels"]) if params.get("RecordingChannels") else None,
            "track": params.get("RecordingTrack") or None,
            "source": params.get("RecordingSource") or None,
            # The recording also stays in the Twilio console under Monitor > Call recordings.
            "twilioMediaUrl": params.get("RecordingUrl") or None,
            "received": iso(datetime.now(timezone.utc)),
        }
        self.write_json(folder, "recording.json", info)
        if info["status"] == "completed" and info["twilioMediaUrl"] and self.cfg.download_recordings:
            await self.download(folder, info["twilioMediaUrl"], params.get("AccountSid"))

    async def download(self, folder, media_url, account_sid):
        try:
            if not re.match(r"^https://api\.twilio\.com/", media_url):
                raise ValueError("not a Twilio media address")
            headers = {}
            if account_sid and self.cfg.twilio_auth_token:
                headers["authorization"] = "Basic " + base64.b64encode(f"{account_sid}:{self.cfg.twilio_auth_token}".encode()).decode()
            status, body = await self.fetch(f"{media_url}.wav", headers)
            if not (200 <= status < 300):
                raise ValueError(f"HTTP {status}")
            with open(os.path.join(self.dir, folder, "audio.wav"), "wb") as f:
                f.write(body)
        except Exception as err:  # noqa: BLE001
            print(f"production: could not download the recording for {folder}: {err}. It is still in the Twilio console.", file=sys.stderr)

    def find_folder(self, call_sid):
        live = self.calls.get(call_sid)
        if live:
            return live["folder"]
        if not os.path.isdir(self.dir):
            return None
        return next((f for f in os.listdir(self.dir) if f.endswith(f"_{call_sid}")), None)

    def list(self):
        if not os.path.isdir(self.dir):
            return []
        folders = sorted((f for f in os.listdir(self.dir) if _safe(f) and os.path.isdir(os.path.join(self.dir, f))), reverse=True)
        return [{"folder": f, **(self.read_json(f, "call.json") or {}), "files": os.listdir(os.path.join(self.dir, f))} for f in folders]

    def file_path(self, folder, file):
        """Path of one file, or None if the name is not safe or it doesn't exist."""
        if not _safe(folder or "") or not _safe(file or ""):
            return None
        p = os.path.join(self.dir, folder, file)
        return p if os.path.isfile(p) else None

    def write_json(self, folder, name, data):
        with open(os.path.join(self.dir, folder, name), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def read_json(self, folder, name):
        try:
            with open(os.path.join(self.dir, folder, name), encoding="utf-8") as f:
                return json.load(f)
        except Exception:  # noqa: BLE001
            return None
