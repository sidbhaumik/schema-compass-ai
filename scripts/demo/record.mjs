// Records the Schema Compass walkthrough video: drives the app in headless Chrome, captures each step,
// narrates it with the macOS `say` voice and joins everything with ffmpeg.
//
//   node scripts/demo/record.mjs [--out demo-out] [--frames-only] [--voice Samantha] [--rate 178]
//
// The notifications scene saves a placeholder Slack webhook but never sends to it: nothing that would
// post a message (assigning, commenting, signing off, the test button) happens after it is saved.
//
// Needs macOS (for `say`), Google Chrome, ffmpeg and the project's Python environment. Node 22 or newer
// (built-in WebSocket and fetch). Nothing is downloaded. The app runs on a temporary, empty project folder.
import { spawn, execFile, execFileSync } from "node:child_process";
import { promisify } from "node:util";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { SCENES, TITLE, VIEW } from "./scenes.mjs";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const arg = (name, fallback) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : fallback; };
const OUT = resolve(arg("out", join(ROOT, "demo-out")));
const FRAMES_ONLY = process.argv.includes("--frames-only");
const ONLY = arg("only", "");  // comma-separated scene ids, for quick checks
const VOICE = arg("voice", "Samantha");
const RATE = arg("rate", "178");
const APP_PORT = Number(arg("port", "8765"));
const CDP_PORT = APP_PORT + 1;
const CHROME = arg("chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome");
const PYTHON = arg("python", existsSync(join(ROOT, ".venv/bin/python")) ? join(ROOT, ".venv/bin/python") : "python3");
const BASE = `http://127.0.0.1:${APP_PORT}`;
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function waitFor(url, tries = 80) {
  for (let i = 0; i < tries; i++) {
    try { const r = await fetch(url); if (r.ok) return r; } catch { /* not up yet */ }
    await sleep(250);
  }
  throw new Error(`Timed out waiting for ${url}`);
}

class Cdp {
  static async open(port) {
    const targets = await (await waitFor(`http://127.0.0.1:${port}/json/list`)).json();
    const page = targets.find(t => t.type === "page");
    const cdp = new Cdp(new WebSocket(page.webSocketDebuggerUrl));
    await new Promise((ok, fail) => { cdp.ws.onopen = ok; cdp.ws.onerror = fail; });
    return cdp;
  }
  constructor(ws) {
    this.ws = ws; this.id = 0; this.pending = new Map(); this.waiters = [];
    ws.onmessage = ({ data }) => {
      const msg = JSON.parse(data);
      if (msg.id && this.pending.has(msg.id)) {
        const { ok, fail } = this.pending.get(msg.id); this.pending.delete(msg.id);
        msg.error ? fail(new Error(`${msg.error.message} ${msg.error.data || ""}`)) : ok(msg.result);
      } else if (msg.method) {
        this.waiters = this.waiters.filter(w => (w.method === msg.method ? (w.ok(msg.params), false) : true));
      }
    };
  }
  send(method, params = {}) {
    const id = ++this.id;
    this.ws.send(JSON.stringify({ id, method, params }));
    return new Promise((ok, fail) => this.pending.set(id, { ok, fail }));
  }
  once(method) { return new Promise(ok => this.waiters.push({ method, ok })); }
}

/** What scenes use to drive the page and capture shots. */
class Stage {
  constructor(cdp, frames) { this.cdp = cdp; this.frames = frames; this.shots = []; this.scene = null; }

  async eval(expression) {
    const r = await this.cdp.send("Runtime.evaluate", { expression: `(async () => { ${expression} })()`, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(`In page: ${r.exceptionDetails.exception?.description || r.exceptionDetails.text}\n${expression.slice(0, 300)}`);
    return r.result.value;
  }
  async go(path) {
    const loaded = this.cdp.once("Page.loadEventFired");
    await this.cdp.send("Page.navigate", { url: path.startsWith("http") || path.startsWith("data:") ? path : BASE + path });
    await loaded; await sleep(900);
  }
  async html(markup) { await this.go("data:text/html;charset=utf-8," + encodeURIComponent(markup)); }
  click(selector) { return this.eval(`const el = __demo.find(${JSON.stringify(selector)}); el.scrollIntoView({block: "center"}); el.click(); await __demo.sleep(700);`); }
  type(selector, text) { return this.eval(`const el = __demo.find(${JSON.stringify(selector)}); el.focus(); el.value = ${JSON.stringify(text)}; el.dispatchEvent(new Event("input", {bubbles: true})); el.dispatchEvent(new Event("change", {bubbles: true})); await __demo.sleep(400);`); }
  // "start" leaves room for the app's sticky header.
  scroll(selector, block = "start") { return this.eval(`__demo.find(${JSON.stringify(selector)}).scrollIntoView({block: ${JSON.stringify(block)}}); ${block === "start" ? "scrollBy(0, -76);" : ""} await __demo.sleep(500);`); }
  wait(ms) { return sleep(ms); }
  api(path, body, method = body ? "POST" : "GET") {
    return fetch(BASE + path, { method, headers: { "X-Schema-Compass": "1", "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined })
      .then(async r => { if (!r.ok) throw new Error(`${method} ${path}: ${r.status} ${await r.text()}`); return r.headers.get("content-type")?.includes("json") ? r.json() : r.text(); });
  }
  /** A file the app serves, such as a zip download, as a Buffer. */
  bytes(path) {
    return fetch(BASE + path, { headers: { "X-Schema-Compass": "1" } })
      .then(async r => { if (!r.ok) throw new Error(`GET ${path}: ${r.status} ${await r.text()}`); return Buffer.from(await r.arrayBuffer()); });
  }
  upload(path, fields, file) {
    const form = new FormData();
    for (const [k, v] of Object.entries(fields)) form.append(k, v);
    form.append("file", new Blob([file.text]), file.name);
    return fetch(BASE + path, { method: "POST", headers: { "X-Schema-Compass": "1" }, body: form })
      .then(async r => { if (!r.ok) throw new Error(`POST ${path}: ${r.status} ${await r.text()}`); return r.json(); });
  }
  /** Capture the screen with a caption and optional highlights. weight sets its share of the scene's time. */
  async shot(caption, { highlight = [], point = null, weight = 1 } = {}) {
    await this.eval(`__demo.show(${JSON.stringify({ caption, highlight, point, chapter: this.scene.title, step: this.scene.step, total: this.scene.total })}); await __demo.sleep(350);`);
    const { data } = await this.cdp.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
    const file = join(this.frames, `${String(this.scene.index).padStart(2, "0")}-${String(this.shots.filter(s => s.scene === this.scene.id).length).padStart(2, "0")}.png`);
    writeFileSync(file, Buffer.from(data, "base64"));
    this.shots.push({ scene: this.scene.id, file, weight, caption });
    process.stdout.write(".");
  }
}

// Installed in every page: a top-layer overlay for captions, highlights and a pointer.
const OVERLAY = String.raw`
window.__demo = {
  sleep: ms => new Promise(r => setTimeout(r, ms)),
  find(selector) {
    const [css, text] = selector.split(" :: ");
    const all = [...document.querySelectorAll(css)].filter(el => el.offsetParent !== null || el.tagName === "DIALOG");
    const el = text ? all.find(e => e.textContent.trim().toLowerCase().includes(text.toLowerCase())) : all[0];
    if (!el) throw new Error("Not found: " + selector);
    return el;
  },
  show({ caption, highlight, point, chapter, step, total }) {
    let o = document.getElementById("__demo");
    if (!o) {
      o = document.createElement("div"); o.id = "__demo"; o.setAttribute("popover", "manual");
      const style = document.createElement("style");
      style.textContent = "#__demo{position:fixed;inset:0;width:100vw;height:100vh;max-width:none;max-height:none;margin:0;padding:0;border:0;background:transparent;overflow:visible;pointer-events:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif}" +
        "#__demo .cap{position:absolute;left:50%;bottom:26px;transform:translateX(-50%);max-width:min(1040px,88vw);background:rgba(20,28,24,.9);color:#fff;padding:12px 22px;border-radius:14px;font-size:20px;line-height:1.35;text-align:center;box-shadow:0 10px 30px rgba(0,0,0,.25)}" +
        "#__demo .chip{position:absolute;left:18px;bottom:30px;background:rgba(20,28,24,.86);color:#fff;padding:6px 12px;border-radius:999px;font-size:13px;letter-spacing:.02em}" +
        "#__demo .box{position:absolute;border:3px solid #f2a33a;border-radius:10px;box-shadow:0 0 0 4000px rgba(0,0,0,.0),0 0 0 6px rgba(242,163,58,.25)}" +
        "#__demo .dot{position:absolute;width:26px;height:26px;margin:-13px 0 0 -13px;border-radius:50%;background:rgba(242,163,58,.35);border:3px solid #f2a33a}";
      document.head.appendChild(style); document.body.appendChild(o);
    }
    if (o.matches(":popover-open")) o.hidePopover();
    o.innerHTML = "";
    for (const sel of highlight || []) {
      let el; try { el = __demo.find(sel); } catch { continue; }
      const r = el.getBoundingClientRect(), b = document.createElement("div"); b.className = "box";
      Object.assign(b.style, { left: r.left - 6 + "px", top: r.top - 6 + "px", width: r.width + 12 + "px", height: r.height + 12 + "px" });
      o.appendChild(b);
    }
    if (point) { try { const r = __demo.find(point).getBoundingClientRect(), d = document.createElement("div"); d.className = "dot";
      Object.assign(d.style, { left: r.left + Math.min(r.width / 2, 60) + "px", top: r.top + r.height / 2 + "px" }); o.appendChild(d); } catch {} }
    if (chapter && step) { const c = document.createElement("div"); c.className = "chip"; c.textContent = step + " / " + total + "  ·  " + chapter; o.appendChild(c); }
    if (caption) { const c = document.createElement("div"); c.className = "cap"; c.textContent = caption; o.appendChild(c); }
    o.showPopover();
  },
};`;

const run = promisify(execFile);
function audioSeconds(file) {
  return Number(execFileSync("ffprobe", ["-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", file]).toString().trim());
}
const ff = args => run("ffmpeg", ["-hide_banner", "-loglevel", "error", "-y", ...args]);
const stamp = s => { const ms = Math.round(s * 1000); const h = Math.floor(ms / 3.6e6), m = Math.floor(ms / 6e4) % 60, sec = Math.floor(ms / 1000) % 60;
  return { srt: `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")},${String(ms % 1000).padStart(3, "0")}`, short: `${m}:${String(sec).padStart(2, "0")}` }; };

/** Narration split into subtitle-sized cues (at most about 84 characters), at sentence and clause breaks. */
function cues(text, limit = 84) {
  const out = [];
  for (const sentence of text.match(/[^.!?]+[.!?]+|[^.!?]+$/g).map(x => x.trim())) {
    let line = "";
    for (const part of sentence.split(/(?<=[,:;])\s+/)) {
      for (const word of part.split(" ")) {
        if (line && (line + " " + word).length > limit) { out.push(line); line = word; } else line = line ? line + " " + word : word;
      }
      if (line.length > limit * 0.55) { out.push(line); line = ""; }
    }
    if (line && out.length && line.length < 28 && out.at(-1).length + line.length < limit + 24) out[out.length - 1] += " " + line;
    else if (line) out.push(line);
  }
  return out;
}

async function assemble(stage, scenes) {
  const work = join(OUT, "work"); mkdirSync(work, { recursive: true });
  const srt = [], chapters = [];
  let t = 0;
  // Narrate and encode a few scenes at a time; each is independent.
  const clip = scene => join(work, `${scene.id}.mp4`), timing = new Map(), queue = [...scenes];
  const encode = async scene => {
    const audio = join(work, `${scene.id}.aiff`);
    await run("say", ["-v", VOICE, "-r", RATE, "-o", audio, scene.narration]);
    const speech = audioSeconds(audio), length = speech + (scene.pause ?? 0.9);
    const shots = stage.shots.filter(s => s.scene === scene.id);
    const total = shots.reduce((n, s) => n + s.weight, 0);
    const list = shots.map(s => `file '${s.file}'\nduration ${(length * s.weight / total).toFixed(3)}`).join("\n") + `\nfile '${shots.at(-1).file}'\n`;
    writeFileSync(join(work, `${scene.id}.txt`), list);
    await ff(["-f", "concat", "-safe", "0", "-i", join(work, `${scene.id}.txt`), "-i", audio,
        "-vf", `fps=30,scale=${VIEW.width * VIEW.scale}:${VIEW.height * VIEW.scale}:flags=lanczos,format=yuv420p,fade=t=in:st=0:d=0.25,fade=t=out:st=${(length - 0.25).toFixed(3)}:d=0.25`,
        "-af", `apad,atrim=0:${length.toFixed(3)},afade=t=in:d=0.05`, "-t", length.toFixed(3),
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", clip(scene)]);
    timing.set(scene.id, { speech, length });
  };
  await Promise.all(Array.from({ length: 3 }, async () => { while (queue.length) await encode(queue.shift()); }));
  for (const scene of scenes) {
    const { speech, length } = timing.get(scene.id);
    const pieces = cues(scene.narration), chars = pieces.reduce((n, c) => n + c.length, 0);
    let at = t + 0.1;
    for (const piece of pieces) {
      const end = at + speech * piece.length / chars;
      srt.push(`${srt.length + 1}\n${stamp(at).srt} --> ${stamp(end).srt}\n${piece}\n`);
      at = end;
    }
    chapters.push(`${stamp(t).short} ${scene.title}`);
    t += length;
  }
  writeFileSync(join(work, "clips.txt"), scenes.map(s => `file '${clip(s)}'`).join("\n") + "\n");
  const video = join(OUT, "schema-compass-demo.mp4");
  await ff(["-f", "concat", "-safe", "0", "-i", join(work, "clips.txt"), "-c", "copy", "-movflags", "+faststart", video]);
  writeFileSync(join(OUT, "schema-compass-demo.srt"), srt.join("\n"));
  writeFileSync(join(OUT, "chapters.txt"), chapters.join("\n") + "\n");
  rmSync(work, { recursive: true, force: true });
  writeFileSync(join(OUT, "narration.md"), `# ${TITLE}\n\n` + scenes.map(s => `## ${s.title}\n\n${s.narration}\n`).join("\n"));
  return { video, seconds: t };
}

async function main() {
  mkdirSync(OUT, { recursive: true });
  const frames = join(OUT, "frames"); rmSync(frames, { recursive: true, force: true }); mkdirSync(frames, { recursive: true });
  const home = mkdtempSync(join(tmpdir(), "sc-demo-home-"));
  const profile = mkdtempSync(join(tmpdir(), "sc-demo-chrome-"));
  const server = spawn(PYTHON, [join(ROOT, "scripts/demo/serve.py"), "--port", String(APP_PORT), "--home", home],
                       { cwd: ROOT, stdio: ["ignore", "ignore", "inherit"] });
  const chrome = spawn(CHROME, ["--headless=new", `--remote-debugging-port=${CDP_PORT}`, `--user-data-dir=${profile}`, "--hide-scrollbars",
                                "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--mute-audio", "about:blank"], { stdio: "ignore" });
  try {
    await waitFor(`${BASE}/healthz`, 480);  // up to 2 minutes: a cold start can be slow
    const cdp = await Cdp.open(CDP_PORT);
    await cdp.send("Page.enable");
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: VIEW.width, height: VIEW.height, deviceScaleFactor: VIEW.scale, mobile: false });
    await cdp.send("Page.addScriptToEvaluateOnNewDocument", { source: OVERLAY });
    const stage = new Stage(cdp, frames);
    const scenes = SCENES.filter(s => !ONLY || ONLY.split(",").includes(s.id));
    let step = 0;
    for (const [index, scene] of SCENES.entries()) {
      const counted = !scene.card;
      if (counted) step++;
      if (!scenes.includes(scene)) { if (scene.setup) await scene.setup(stage); continue; }
      stage.scene = { ...scene, index, step: counted ? step : 0, total: SCENES.filter(s => !s.card).length };
      process.stdout.write(`\n${scene.id} `);
      if (scene.setup) await scene.setup(stage);
      await scene.run(stage);
    }
    console.log(`\nCaptured ${stage.shots.length} shots in ${frames}`);
    if (!FRAMES_ONLY) {
      const { video, seconds } = await assemble(stage, scenes);
      console.log(`Video: ${video} (${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, "0")})`);
    }
    cdp.ws.close();
  } finally {
    chrome.kill(); server.kill();
    await sleep(300);
    rmSync(home, { recursive: true, force: true }); rmSync(profile, { recursive: true, force: true });
  }
}

main().catch(err => { console.error("\n" + (err.stack || err)); process.exit(1); });
