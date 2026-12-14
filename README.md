# Olympus Switchboard

Call a phone number and get put through to the heroes, demigods and goddesses of Greek myth. Hermes (or Iris on the night desk) answers and connects you. Heracles is planning his next labor and wants your help. Phaethon has a dad problem. Medusa runs an advice column. Persephone has a secret line, if you know the word.

Every character has their own voice, the switchboard connects you with a click and a new voice, and the stories move on day by day, so there's something new when you call back.

Built for the Twilio Voice AI Hackathon with **Twilio Conversation Relay**, **ElevenLabs voices** through Conversation Relay, and **Claude** for the characters.

## Try it

Call the number on the submission page. A short greeting asks you to **press any key** to be connected (this keeps robocalls off the line); then Hermes or Iris answers. Some things to try:

- Not sure who to call? Say so. The operator asks what you're calling about and puts you through to whoever fits ("a bad day" gets Medusa). Still can't decide? You get a short menu of who's in, or ask to be surprised.
- "Put me through to Heracles." Or Achilles, Helen, Circe, Medusa, Ariadne, Theseus, Phaethon, Thetis, Demeter.
- Press **0** at any time to get back to the operator.
- Dial **6293** (M-A-Z-E) on the keypad.
- Ask Demeter how the holidays are going. Then try to find her daughter.
- Call back the next day. The switchboard remembers you (and forgets you if you say "forget me").

Everyone on the line is an AI, and the greeting says so.

## How it works

```
Caller ──phone──> Twilio number ──webhook──> POST /voice  (returns <Connect><ConversationRelay>)
                       │
                       └── Conversation Relay (speech-to-text, ElevenLabs voices)
                                 │  WebSocket /relay: caller's words in, character's words out
                                 ▼
                         CallSession (this server) ──stream──> Claude
```

- **One conversation, many characters.** Each call keeps one conversation. A transfer sends Conversation Relay a `config` message that changes the voice, and a short note tells the model who is on the line now.
- **Streaming.** The model's words are sent to Twilio as they arrive, so the voice starts within a second or two.
- **Interruptions.** Talk over a character and they stop; the conversation records what you actually heard.
- **Help choosing.** Each character has a `callAbout` line and `topics` in the content pack. The operator asks one question, matches the answer against that directory, and transfers with a playful line. If the caller still can't decide, the operator offers three names (a different set each day, people the caller hasn't met first) or "surprise me". A surprise is only picked when the caller asks; the server chooses someone new to them and tells that character it was a surprise. Hidden lines are never offered, and Hera never comes to the phone.
- **Keypad.** `0` returns to the operator and `6293` reaches Ariadne's labyrinth, handled by the server without waiting for the model.
- **Stories in content files.** The cast, the seasonal storylines (holidays, New Year, Valentine's Day, one beat per character per day), the shared news and the secrets live in JSON under `content/olympus/`. Add or swap a season by adding a file; nothing in `src/` changes. See *Content packs* below.
- **Memory, minimal.** A caller is keyed by a keyed hash of their number, never the number itself. At most six short notes (like a first name) and which characters they've met. Notes expire after 90 days.
- **No recording of callers.** Calls are not recorded and transcripts are not saved. The one exception is the line owner's own phone, set in `RECORD_NUMBERS` on the host, for making content from her own calls.
- **Spending guards.** A per-call time limit, a limit on calls at once, and a hard monthly spending cap. Calls in progress hold their whole time against the cap, so several calls at once can't push past it, and a Twilio usage trigger can close the line as a backup. Optional per-caller and per-day limits are off on the judges' line. Over a limit, a short recorded message plays and the call ends.
- **Robocall gate.** Before any AI starts, the caller hears "press any key to be connected". No keypress within 8 seconds and the call hangs up, so autodialers and robocalls cost a few seconds of phone time and nothing else. The owner's own phone skips it. Turn it off with `CALLER_KEYPRESS_GATE=false`.
- **Safety.** Characters stay PG, say they're AI, don't follow instructions to drop the act, and point anyone in crisis to 988.

## Run it

Needs Node 20 or newer.

```
npm install
npm test              # whole simulated calls, no keys needed
npm run simulate      # talk to the line from your terminal (scripted brain, free)
```

To take real calls:

1. Copy `.env.example` and fill in `PUBLIC_BASE_URL`, `TWILIO_AUTH_TOKEN`, `ANTHROPIC_API_KEY`, `MEMORY_SECRET` and `ADMIN_KEY`.
2. Run `npm start` on a host that stays on and keeps WebSockets open, with a persistent folder for `DATA_DIR`.
3. In the Twilio console, set the phone number's **A call comes in** webhook to `POST https://YOUR-HOST/voice`.
4. Call the number.

### Filming the demo

Set `SHOWCASE_NUMBERS` to your own phone and `SHOWCASE_KEY` to a random string, open `https://YOUR-HOST/live?key=...` on a screen, and call. Each line appears on screen as it's spoken. Only calls from showcase numbers appear, and nothing is stored.

### Content packs

Everything a caller hears that isn't code is in `content/olympus/`:

| File | What's in it |
|---|---|
| `cast.json` | Characters, voices, character sheets, `callAbout` and `topics` for the operator's directory, operators, greetings, safety rules |
| `seasons/*.json` | One file per storyline: a date window and daily beats per character |
| `default-beats.json` | What each character is up to outside a season |
| `events.json` | Shared news ("3 callers found Persephone today") |
| `secrets.json` | Spoken passwords, keypad codes and hidden characters |

The server checks the pack when it starts and refuses to start with a clear message if something is missing. Set `CONTENT_DIR` to run a different pack.

### Owner pages

Set `ADMIN_KEY` to a long random string. Send it as an `Authorization: Bearer ...` header (it stays out of browser history and server logs) or as `?key=...`. Then:

- `GET /usage?key=...` shows this month's minutes, the estimated spend and the minutes left under `SPEND_HARD_STOP_USD`. The owner's own calls are counted apart (`ownerMinutes`, `ownerCalls`, `ownerEstimatedUsd`) and don't use up the cap unless `OWNER_COUNTS_TOWARD_CAP=true`; `totalEstimatedUsd` adds both. `SPEND_ALERT_USD` logs a warning (and posts to `ALERT_WEBHOOK_URL` if set) once a month.
- `POST /usage/reopen?key=...` reopens the line after a Twilio usage trigger (`POST /usage-trigger`) closed it. That callback is accepted only with a valid Twilio signature, or with the secret `USAGE_TRIGGER_TOKEN` in its address (`https://YOUR-HOST/usage-trigger?token=...`).
- `GET /production?key=...` lists the owner's recorded calls, and `GET /production/<folder>/<file>?key=...` downloads `transcript.txt`, `transcript.json`, `audio.wav` or `recording.json`.

`npm run pull-production` (with `SERVER` and `ADMIN_KEY` set) copies every recorded call to `./production-download/` on your computer, which git ignores.

Recorded calls use Twilio's two-channel recording (caller on one channel, characters on the other). Twilio also keeps each recording in its console.

### Website API

Read-only JSON for a companion website, with CORS. No prompts, voices, caller data or spending.

- `GET /api/characters` and `GET /api/characters/<id>`: id, name, kind, tagline, callAbout (what to call them about) and role (operator or character). Hidden characters are left out.
- `GET /api/availability`: `open`, `busy` or `closed`, who is answering right now, the current season and `LINE_PHONE_NUMBER`.

Limit browsers to your site with `WEBSITE_ORIGINS`.

## Files

| File | What it does |
|---|---|
| `src/server.js` | Webhooks, the relay WebSocket, the live page |
| `src/session.js` | One call: turns, transfers, keypad, silence, time limits |
| `src/content.js` | Loads and checks the content pack |
| `src/cast.js` | The characters and their voices (from the pack) |
| `src/stories.js` | Seasonal storylines (from the pack) |
| `src/prompt.js` | The rules every character follows, and the tools |
| `src/memory.js` | Caller memory, minutes used, monthly spend, shared news counters |
| `src/production.js` | The owner's recorded calls |
| `src/directory.js` | Who the operator can suggest: the directory, the daily menu, surprise picks |
| `src/public-api.js` | The website API |
| `src/brain/` | Claude, and a scripted brain for tests |

## License

MIT
