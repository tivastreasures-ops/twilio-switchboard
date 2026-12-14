// Cleans the AI's words before they're spoken: drops stage directions in
// asterisks, markdown symbols, emoji and (unless allowed) bracketed tags.
// Works on a stream of small pieces, so a tag split across pieces is still
// removed.

const EMOJI = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{FE0F}\u{200D}]/gu;

export class SpeechFilter {
  constructor({ allowTags = false } = {}) {
    this.allowTags = allowTags;
    this.inBracket = false;
    this.inStars = false;
    this.started = false;
  }

  push(piece) {
    let out = "";
    for (const ch of piece) {
      if (ch === "*") {
        this.inStars = !this.inStars;
        continue;
      }
      if (this.inStars) continue;
      if (!this.allowTags) {
        if (ch === "[") {
          this.inBracket = true;
          continue;
        }
        if (this.inBracket) {
          if (ch === "]") this.inBracket = false;
          continue;
        }
      }
      if (ch === "#" || ch === "_" || ch === "`") continue;
      out += ch;
    }
    out = out.replace(EMOJI, "");
    // Don't start a reply with whitespace.
    if (!this.started) {
      out = out.replace(/^\s+/, "");
      if (out) this.started = true;
    }
    return out;
  }

  flush() {
    return "";
  }
}

// Rough time the voice needs to say a line: about 14 characters a second,
// plus a short pause.
export function estimateSpeechMs(text) {
  return Math.round((String(text).length / 14) * 1000) + 600;
}
