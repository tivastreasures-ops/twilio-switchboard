// A tiny JSON-file store. Enough for one small server; swap for a database
// if the line ever runs on more than one machine.

import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";

export class JsonStore {
  constructor(file, initial = {}) {
    this.file = file;
    this.data = initial;
    this.timer = null;
    try {
      this.data = JSON.parse(fs.readFileSync(file, "utf8"));
    } catch (err) {
      if (err.code !== "ENOENT") console.error(`store: could not read ${file}, starting empty:`, err.message);
    }
  }

  // Debounced, atomic save (write to a temp file, then rename).
  save() {
    if (this.timer) return;
    this.timer = setTimeout(() => {
      this.timer = null;
      this.flush();
    }, 250);
  }

  flush() {
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    fs.mkdirSync(path.dirname(this.file), { recursive: true });
    const tmp = `${this.file}.${crypto.randomBytes(4).toString("hex")}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(this.data));
    fs.renameSync(tmp, this.file);
  }
}
