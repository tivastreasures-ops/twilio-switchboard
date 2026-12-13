// Twilio helpers: webhook signature check and TwiML.

import crypto from "node:crypto";
import { CAST, CHARACTER_IDS } from "./cast.js";
import { CONTENT } from "./content.js";

// Twilio signs each webhook: HMAC-SHA1 over the full URL plus the POST
// parameters sorted by name, keyed with the account's auth token.
// https://www.twilio.com/docs/usage/security#validating-requests
export function expectedSignature(authToken, url, params) {
  const data = Object.keys(params)
    .sort()
    .reduce((acc, k) => acc + k + params[k], url);
  return crypto.createHmac("sha1", authToken).update(Buffer.from(data, "utf8")).digest("base64");
}

export function validSignature(authToken, url, params, signature) {
  if (!authToken || !signature) return false;
  const expected = Buffer.from(expectedSignature(authToken, url, params));
  const given = Buffer.from(String(signature));
  return expected.length === given.length && crypto.timingSafeEqual(expected, given);
}

function esc(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

// The operator's opening line, from content/<pack>/cast.json. Every greeting
// must say the line is AI (a unit test checks this).
export function welcomeLine({ operatorId, returning }) {
  const c = CAST[operatorId];
  const w = c.welcome || {};
  const line = (returning && w.returning) || w.first || `${c.name} speaking. Everyone on this line is an AI. Who can I put you through to?`;
  return line.replaceAll("{name}", c.name);
}

const HINTS = [...CHARACTER_IDS.map((id) => CAST[id].name), ...CONTENT.secrets.speechHints].join(",");

// recordingCallbackUrl is set only for the owner's production numbers: the
// call is recorded on two channels (caller / characters) and Twilio reports
// the finished recording to that address.
export function connectTwiml({ wsUrl, actionUrl, operatorId, welcome, callToken, recordingCallbackUrl = null }) {
  const record = recordingCallbackUrl
    ? `
  <Start>
    <Recording name="production" channels="dual" track="both" trim="do-not-trim" recordingStatusCallback="${esc(recordingCallbackUrl)}" recordingStatusCallbackEvent="completed absent"/>
  </Start>`
    : "";
  return `<?xml version="1.0" encoding="UTF-8"?>
<Response>${record}
  <Connect action="${esc(actionUrl)}">
    <ConversationRelay url="${esc(wsUrl)}" welcomeGreeting="${esc(welcome)}" welcomeGreetingInterruptible="any" ttsProvider="ElevenLabs" voice="${esc(CAST[operatorId].voice)}" language="en-US" interruptible="any" dtmfDetection="true" applicationReconnect="true" hints="${esc(HINTS)}">
      <Parameter name="callToken" value="${esc(callToken)}"/>
      <Parameter name="operator" value="${esc(operatorId)}"/>
    </ConversationRelay>
  </Connect>
</Response>`;
}

// The robocall gate: callers press a key before the AI line opens. Automated
// dialers that don't press anything hear this for a few seconds at the plain
// phone rate and are hung up, without ever reaching the AI (Conversation
// Relay and Claude). Twilio's answering-machine detection only works on calls
// it places, not on calls it receives, so a keypress is the check here.
export function gateTwiml({ actionUrl, timeoutSeconds = 8 }) {
  return `<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Gather input="dtmf" numDigits="1" timeout="${Number(timeoutSeconds) || 8}" action="${esc(actionUrl)}" method="POST">
    <Say voice="Polly.Matthew">Olympus Switchboard. To be connected, press any key on your phone now.</Say>
  </Gather>
  <Say voice="Polly.Matthew">No key pressed. Goodbye!</Say>
  <Hangup/>
</Response>`;
}

// When the line can't take the call (caps), say why in Hermes's words and hang up.
export function closedTwiml(reason) {
  const lines = {
    busy: "Olympus Switchboard. All our lines are busy with other mortals right now. Please call back in a few minutes!",
    line_closed: "Olympus Switchboard. The gods have gone to dinner and the switchboard is closed for today. Call back tomorrow!",
    spend_stop: "Olympus Switchboard. The switchboard is closed for now. Please call back another day!",
    caller_limit: "Olympus Switchboard. You've used up today's time on the line, you legend. Call back tomorrow, there'll be new gossip!",
    error: "Olympus Switchboard. The line to Olympus is down for a moment. Please call back soon!",
  };
  return `<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Say voice="Polly.Matthew">${esc(lines[reason] || lines.error)}</Say>
  <Hangup/>
</Response>`;
}

export const hangupTwiml = `<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Hangup/>
</Response>`;
