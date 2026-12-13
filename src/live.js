// A live transcript page for filming the demo video: open it on a screen while
// you call the line from a showcase number, and each line appears as it's
// spoken. Nothing is stored; refresh and it's empty.

export function livePage() {
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Olympus Switchboard: live</title>
<style>
  :root { --bg:#0e1020; --panel:#171a33; --text:#f4f1e8; --muted:#a9a6c2; --gold:#e7c35a; --caller:#7fd3c4; }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--text); font: 22px/1.45 Georgia, "Times New Roman", serif; }
  header { padding:24px 28px; border-bottom:1px solid #2a2e55; display:flex; justify-content:space-between; align-items:baseline; }
  h1 { margin:0; font-size:28px; letter-spacing:.04em; color:var(--gold); }
  #now { color:var(--muted); font-size:18px; }
  main { padding:20px 28px 80px; max-width:900px; }
  .line { background:var(--panel); border-radius:14px; padding:14px 18px; margin:12px 0; animation: in .25s ease-out; }
  .who { font-size:15px; text-transform:uppercase; letter-spacing:.12em; color:var(--gold); margin-bottom:4px; }
  .caller .who { color:var(--caller); }
  .system { background:none; color:var(--muted); font-style:italic; padding:4px 18px; }
  .system .who { display:none; }
  @keyframes in { from { opacity:0; transform:translateY(6px);} to { opacity:1; transform:none; } }
</style>
</head>
<body>
<header><h1>OLYMPUS SWITCHBOARD</h1><span id="now">waiting for a call</span></header>
<main id="log"></main>
<script>
  const log = document.getElementById("log");
  const now = document.getElementById("now");
  const es = new EventSource("/live/events" + location.search);
  es.onmessage = (e) => {
    const ev = JSON.parse(e.data);
    const div = document.createElement("div");
    const kind = ev.speaker === "Caller" ? "caller" : ev.speaker === "Switchboard" ? "system" : "char";
    div.className = "line " + kind;
    const who = document.createElement("div");
    who.className = "who";
    who.textContent = ev.speaker;
    const text = document.createElement("div");
    text.textContent = ev.text;
    div.append(who, text);
    log.append(div);
    if (kind === "char") now.textContent = "on the line: " + ev.speaker;
    window.scrollTo(0, document.body.scrollHeight);
  };
</script>
</body>
</html>`;
}
