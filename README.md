# Olympus Switchboard

Call a phone number and get put through to the heroes, demigods and goddesses of Greek myth. Hermes (or Iris on the night desk) answers and connects you. Heracles is planning his next labor and wants your help. Phaethon has a dad problem. Medusa runs an advice column. Persephone has a secret line, if you know the word.

Every character has their own voice, the switchboard connects you with a click and a new voice, and the stories move on day by day, so there's something new when you call back.

Built for the Twilio Voice AI Hackathon with **Twilio Conversation Relay**, **ElevenLabs voices** through Conversation Relay, and **Claude** for the characters.

## Try it

Call the number on the submission page. Some things to try:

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
- **Keypad.** `0` returns to the operator and `6293` reaches Ariadne's labyrinth, handled by the server without waiting for the model.
- **Stories.** `src/stories.js` has seasonal storylines (holidays, New Year, Valentine's Day) with one beat per character per day.
- **Memory, minimal.** A caller is keyed by a keyed hash of their number, never the number itself. At most six short notes (like a first name) and which characters they've met. Calls are not recorded and transcripts are not saved. Notes expire after 90 days.
- **Spending guards.** Per-call, per-caller and per-day minute limits and a limit on calls at once. Over the limit, a short recorded message plays and the call ends.
- **Safety.** Characters stay PG, say they're AI, don't follow instructions to drop the act, and point anyone in crisis to 988.

## Run it

Needs Node 20 or newer.

```
npm install
npm test              # whole simulated calls, no keys needed
npm run simulate      # talk to the line from your terminal (scripted brain, free)
```

To take real calls:

1. Copy `.env.example` and fill in `PUBLIC_BASE_URL`, `TWILIO_AUTH_TOKEN`, `ANTHROPIC_API_KEY` and `MEMORY_SECRET`.
2. Run `npm start` on a host that stays on and keeps WebSockets open, with a persistent folder for `DATA_DIR`.
3. In the Twilio console, set the phone number's **A call comes in** webhook to `POST https://YOUR-HOST/voice`.
4. Call the number.

### Filming the demo

Set `SHOWCASE_NUMBERS` to your own phone and `SHOWCASE_KEY` to a random string, open `https://YOUR-HOST/live?key=...` on a screen, and call. Each line appears on screen as it's spoken. Only calls from showcase numbers appear, and nothing is stored.

## Files

| File | What it does |
|---|---|
| `src/server.js` | Webhooks, the relay WebSocket, the live page |
| `src/session.js` | One call: turns, transfers, keypad, silence, time limits |
| `src/cast.js` | The characters and their voices |
| `src/stories.js` | Seasonal storylines |
| `src/prompt.js` | The rules every character follows, and the tools |
| `src/memory.js` | Caller memory, minutes used, shared news counters |
| `src/brain/` | Claude, and a scripted brain for tests |

## License

MIT
