"""All settings come from environment variables. See ../.env.example.

Same names and defaults as the Node version (src/config.js), so one list of
settings works for either.
"""

from __future__ import annotations

import math
import os
import re
from types import SimpleNamespace


def _num(name: str, fallback: float) -> float:
    v = os.environ.get(name)
    if v is None or v == "":
        return fallback
    try:
        n = float(v)
    except ValueError:
        raise ValueError(f"{name} must be a number") from None
    if not math.isfinite(n):
        raise ValueError(f"{name} must be a number")
    return int(n) if n.is_integer() else n


def _bool(name: str, fallback: bool) -> bool:
    v = os.environ.get(name)
    if v is None or v == "":
        return fallback
    return v.lower() in ("1", "true", "yes", "on")


def _list(name: str) -> list[str]:
    return [s.strip() for s in (os.environ.get(name) or "").split(",") if s.strip()]


def load_config() -> SimpleNamespace:
    env = os.environ.get
    brain = env("BRAIN") or ("anthropic" if env("ANTHROPIC_API_KEY") else "mock")
    cfg = SimpleNamespace(
        port=int(_num("PORT", 8080)),
        # Public https address of this server, e.g. https://olympus.example.com
        public_base_url=(env("PUBLIC_BASE_URL") or "").rstrip("/"),
        time_zone=env("LINE_TIME_ZONE") or "America/Los_Angeles",
        data_dir=env("DATA_DIR") or "./data",
        # Twilio
        twilio_auth_token=env("TWILIO_AUTH_TOKEN") or "",
        validate_twilio_signature=_bool("VALIDATE_TWILIO_SIGNATURE", True),
        # AI brain
        brain=brain,  # "anthropic" or "mock"
        llm_model=env("LLM_MODEL") or "claude-opus-5-5",
        llm_effort=env("LLM_EFFORT") or "low",
        llm_first_token_timeout_ms=_num("LLM_FIRST_TOKEN_TIMEOUT_MS", 8000),
        # Caller memory. The secret scrambles phone numbers before they are stored.
        memory_enabled=_bool("CALLER_MEMORY", True),
        memory_secret=env("MEMORY_SECRET") or "",
        memory_retention_days=_num("MEMORY_RETENTION_DAYS", 90),
        # Call limits. 0 turns a limit off (see src/config.js for the reasons).
        max_call_minutes=_num("MAX_CALL_MINUTES", 15),
        caller_daily_minutes=_num("CALLER_DAILY_MINUTES", 0),
        line_daily_minutes=_num("LINE_DAILY_MINUTES", 0),
        max_concurrent_calls=_num("MAX_CONCURRENT_CALLS", 3),
        # Robocall gate: callers press any key before the AI answers.
        keypress_gate=_bool("CALLER_KEYPRESS_GATE", True),
        gate_timeout_seconds=_num("GATE_TIMEOUT_SECONDS", 8),
        # Numbers that skip every cap (the owner's phone). E.164.
        unlimited_numbers=_list("UNLIMITED_NUMBERS"),
        # Spending: estimate per minute, alert level, hard cap.
        cost_per_minute_usd=_num("COST_PER_MINUTE_USD", 0.15),
        spend_alert_usd=_num("SPEND_ALERT_USD", 15),
        spend_hard_stop_usd=_num("SPEND_HARD_STOP_USD", 20),
        alert_webhook_url=env("ALERT_WEBHOOK_URL") or "",
        usage_trigger_token=env("USAGE_TRIGGER_TOKEN") or "",
        owner_counts_toward_cap=_bool("OWNER_COUNTS_TOWARD_CAP", False),
        # Production recordings: only calls FROM these numbers are recorded.
        record_numbers=_list("RECORD_NUMBERS"),
        production_dir=env("PRODUCTION_DIR") or "",
        download_recordings=_bool("DOWNLOAD_RECORDINGS", True),
        # Read-only /api for a companion website.
        website_origins=_list("WEBSITE_ORIGINS"),
        line_phone_number=env("LINE_PHONE_NUMBER") or "",
        # Key for the owner's pages: /usage and /production. Empty = pages off.
        admin_key=env("ADMIN_KEY") or "",
        # Owner dashboard at /owner: password hash (python -m olympus.owner_setup
        # writes it), the secret that signs the login cookie, and how long a
        # login lasts. Empty hash = dashboard off.
        owner_password_hash=env("OWNER_PASSWORD_HASH") or "",
        session_secret=env("SESSION_SECRET") or "",
        owner_session_days=_num("OWNER_SESSION_DAYS", 30),
        # Spoken first on recorded calls (California needs everyone's consent).
        recording_notice=env("RECORDING_NOTICE") or "Heads up, this call is being recorded.",
        # Silence handling
        # Quiet time after a character finishes before "are you still there?",
        # then before the goodbye. Generous, so callers have time to think.
        silence_nudge_seconds=_num("SILENCE_NUDGE_SECONDS", 20),
        silence_hangup_seconds=_num("SILENCE_HANGUP_SECONDS", 15),
        # Live on-screen transcript for filming the demo video.
        showcase_numbers=_list("SHOWCASE_NUMBERS"),
        showcase_key=env("SHOWCASE_KEY") or "",
        transfer_sound=_bool("TRANSFER_SOUND", True),
        allow_audio_tags=_bool("ALLOW_AUDIO_TAGS", False),
        night_operator=_bool("NIGHT_OPERATOR", True),
    )

    production = env("NODE_ENV") == "production" or env("APP_ENV") == "production"
    if cfg.brain == "anthropic" and not env("ANTHROPIC_API_KEY") and not env("ANTHROPIC_AUTH_TOKEN"):
        raise ValueError("BRAIN=anthropic needs ANTHROPIC_API_KEY")
    if cfg.memory_enabled and not cfg.memory_secret:
        if production:
            raise ValueError("CALLER_MEMORY needs MEMORY_SECRET")
        cfg.memory_secret = "dev-only-secret"
    if cfg.validate_twilio_signature and not cfg.twilio_auth_token and production:
        raise ValueError("VALIDATE_TWILIO_SIGNATURE needs TWILIO_AUTH_TOKEN")
    for n in [*cfg.record_numbers, *cfg.unlimited_numbers]:
        if not re.fullmatch(r"\+[1-9]\d{6,14}", n):
            raise ValueError(f"{n} must be an E.164 phone number like +15551234567")
    if cfg.owner_password_hash and not cfg.session_secret:
        if production:
            raise ValueError("OWNER_PASSWORD_HASH needs SESSION_SECRET")
        cfg.session_secret = "dev-only-session-secret"
    for n in cfg.showcase_numbers:
        if not re.fullmatch(r"\+[1-9]\d{6,14}", n):
            raise ValueError(f"{n} must be an E.164 phone number like +15551234567")
    if cfg.record_numbers and cfg.validate_twilio_signature and not cfg.twilio_auth_token and production:
        raise ValueError("RECORD_NUMBERS needs TWILIO_AUTH_TOKEN")
    return cfg
