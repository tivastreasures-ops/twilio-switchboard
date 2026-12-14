// All settings come from environment variables. See .env.example.

function num(name, fallback) {
  const v = process.env[name];
  if (v === undefined || v === "") return fallback;
  const n = Number(v);
  if (!Number.isFinite(n)) throw new Error(`${name} must be a number`);
  return n;
}

function bool(name, fallback) {
  const v = process.env[name];
  if (v === undefined || v === "") return fallback;
  return ["1", "true", "yes", "on"].includes(v.toLowerCase());
}

function list(name) {
  return (process.env[name] || "")
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

export function loadConfig() {
  const brain = process.env.BRAIN || (process.env.ANTHROPIC_API_KEY ? "anthropic" : "mock");
  const cfg = {
    port: num("PORT", 8080),
    // Public https address of this server, e.g. https://olympus.example.com
    publicBaseUrl: (process.env.PUBLIC_BASE_URL || "").replace(/\/$/, ""),
    timeZone: process.env.LINE_TIME_ZONE || "America/Los_Angeles",
    dataDir: process.env.DATA_DIR || "./data",

    // Twilio
    twilioAuthToken: process.env.TWILIO_AUTH_TOKEN || "",
    validateTwilioSignature: bool("VALIDATE_TWILIO_SIGNATURE", true),

    // AI brain
    brain, // "anthropic" or "mock"
    llmModel: process.env.LLM_MODEL || "claude-opus-5-5",
    llmEffort: process.env.LLM_EFFORT || "low",
    llmFirstTokenTimeoutMs: num("LLM_FIRST_TOKEN_TIMEOUT_MS", 8000),

    // Caller memory. The secret scrambles phone numbers before they are stored.
    memoryEnabled: bool("CALLER_MEMORY", true),
    memorySecret: process.env.MEMORY_SECRET || "",
    memoryRetentionDays: num("MEMORY_RETENTION_DAYS", 90),

    // Call limits. 0 turns a limit off. The judges' line runs with no daily
    // caps (the rules ask for free, unrestricted access during judging); the
    // per-call limit, the limit on calls at once and the monthly spending cap
    // stop runaway costs.
    maxCallMinutes: num("MAX_CALL_MINUTES", 15),
    callerDailyMinutes: num("CALLER_DAILY_MINUTES", 0),
    lineDailyMinutes: num("LINE_DAILY_MINUTES", 0),
    maxConcurrentCalls: num("MAX_CONCURRENT_CALLS", 3),
    // Robocall gate: callers press any key before the AI answers. No key within
    // GATE_TIMEOUT_SECONDS and the call hangs up. UNLIMITED_NUMBERS and
    // RECORD_NUMBERS skip it.
    keypressGate: bool("CALLER_KEYPRESS_GATE", true),
    gateTimeoutSeconds: num("GATE_TIMEOUT_SECONDS", 8),
    // Numbers that skip every cap (the owner's phone). E.164.
    unlimitedNumbers: list("UNLIMITED_NUMBERS"),

    // Spending. The server estimates what each minute costs (Twilio plus
    // Claude) and keeps a monthly total. At SPEND_ALERT_USD it logs a warning
    // and, if set, posts to ALERT_WEBHOOK_URL once a month. SPEND_HARD_STOP_USD
    // is a hard cap: new calls get a short "closed for now" message and calls
    // in progress are cut short so the month's estimate stays under it.
    // UNLIMITED_NUMBERS skip it. 0 turns the cap off. Raise it before judging.
    costPerMinuteUsd: num("COST_PER_MINUTE_USD", 0.15),
    spendAlertUsd: num("SPEND_ALERT_USD", 15),
    spendHardStopUsd: num("SPEND_HARD_STOP_USD", 20),
    alertWebhookUrl: process.env.ALERT_WEBHOOK_URL || "",
    // Secret for the Twilio usage trigger callback address, as a second way to
    // prove a request came from the owner's Twilio account (see server.js).
    usageTriggerToken: process.env.USAGE_TRIGGER_TOKEN || "",
    // The owner's own calls are tracked apart and, by default, don't use up
    // the cap (so production calls can't close the line to the judges).
    ownerCountsTowardCap: bool("OWNER_COUNTS_TOWARD_CAP", false),

    // Production recordings. Only calls FROM these numbers are recorded (audio
    // through Twilio, plus a transcript). Every other caller is never recorded.
    // Files are written under DATA_DIR/production on the host, never in the repo.
    recordNumbers: list("RECORD_NUMBERS"),
    productionDir: process.env.PRODUCTION_DIR || "",
    downloadRecordings: bool("DOWNLOAD_RECORDINGS", true),

    // Read-only /api for a companion website. Origins allowed to read it from
    // a browser (comma list); empty = any origin. LINE_PHONE_NUMBER is the
    // number the website should show, e.g. +18885550100. Empty = not shown.
    websiteOrigins: list("WEBSITE_ORIGINS"),
    linePhoneNumber: process.env.LINE_PHONE_NUMBER || "",

    // Key for the owner's pages: /usage and /production. Empty = pages off.
    adminKey: process.env.ADMIN_KEY || "",

    // Silence handling
    silenceNudgeSeconds: num("SILENCE_NUDGE_SECONDS", 12),
    silenceHangupSeconds: num("SILENCE_HANGUP_SECONDS", 10),

    // Live on-screen transcript for filming the demo video. Only calls from
    // these numbers are shown, nothing is saved to disk. Empty = off.
    showcaseNumbers: list("SHOWCASE_NUMBERS"),
    showcaseKey: process.env.SHOWCASE_KEY || "",

    transferSound: bool("TRANSFER_SOUND", true),
    // ElevenLabs audio tags like [laughs]. Off unless tested on a real call,
    // because an unsupported tag would be read aloud.
    allowAudioTags: bool("ALLOW_AUDIO_TAGS", false),
    nightOperator: bool("NIGHT_OPERATOR", true),
  };

  if (cfg.brain === "anthropic" && !process.env.ANTHROPIC_API_KEY && !process.env.ANTHROPIC_AUTH_TOKEN) {
    throw new Error("BRAIN=anthropic needs ANTHROPIC_API_KEY");
  }
  if (cfg.memoryEnabled && !cfg.memorySecret) {
    if (process.env.NODE_ENV === "production") throw new Error("CALLER_MEMORY needs MEMORY_SECRET");
    cfg.memorySecret = "dev-only-secret";
  }
  if (cfg.validateTwilioSignature && !cfg.twilioAuthToken && process.env.NODE_ENV === "production") {
    throw new Error("VALIDATE_TWILIO_SIGNATURE needs TWILIO_AUTH_TOKEN");
  }
  for (const n of [...cfg.recordNumbers, ...cfg.unlimitedNumbers]) {
    if (!/^\+[1-9]\d{6,14}$/.test(n)) throw new Error(`${n} must be an E.164 phone number like +15551234567`);
  }
  if (cfg.recordNumbers.length && cfg.validateTwilioSignature && !cfg.twilioAuthToken && process.env.NODE_ENV === "production") {
    throw new Error("RECORD_NUMBERS needs TWILIO_AUTH_TOKEN");
  }
  return cfg;
}
