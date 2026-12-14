// The switchboard "connecting" sound, made in code (no audio files to license):
// a short click and a two-note chirp, 8 kHz mono WAV.

export function transferWav() {
  const rate = 8000;
  const parts = [
    { f: 0, ms: 40 },
    { f: 1200, ms: 25, click: true },
    { f: 0, ms: 60 },
    { f: 880, ms: 110 },
    { f: 1320, ms: 140 },
    { f: 0, ms: 80 },
  ];
  const samples = [];
  for (const p of parts) {
    const n = Math.round((rate * p.ms) / 1000);
    for (let i = 0; i < n; i++) {
      if (!p.f) {
        samples.push(0);
        continue;
      }
      const env = Math.min(1, i / 40, (n - i) / 40); // soft edges, no pops
      const v = Math.sin((2 * Math.PI * p.f * i) / rate) * env * (p.click ? 0.5 : 0.3);
      samples.push(Math.round(v * 32767));
    }
  }
  const data = Buffer.alloc(samples.length * 2);
  samples.forEach((s, i) => data.writeInt16LE(s, i * 2));
  const h = Buffer.alloc(44);
  h.write("RIFF", 0);
  h.writeUInt32LE(36 + data.length, 4);
  h.write("WAVE", 8);
  h.write("fmt ", 12);
  h.writeUInt32LE(16, 16);
  h.writeUInt16LE(1, 20); // PCM
  h.writeUInt16LE(1, 22); // mono
  h.writeUInt32LE(rate, 24);
  h.writeUInt32LE(rate * 2, 28);
  h.writeUInt16LE(2, 32);
  h.writeUInt16LE(16, 34);
  h.write("data", 36);
  h.writeUInt32LE(data.length, 40);
  return Buffer.concat([h, data]);
}
