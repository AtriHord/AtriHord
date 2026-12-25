// Browser check of watch together in VR (desktop preview): a VR client and flat clients in one room, for Watch VR
// (modules/vr/watch-app.js, against watch_party_preview_server.py) and main VR (modules/vr/app.js, against
// party_media_preview_server.py); both servers run the real party and VR modules (modules/party, modules/vr).
//   node tests/ui/vr_party_ui_check.mjs [--only watch|main] [--chrome PATH] [--python CMD] [--port N] [--shots DIR]
// Needs node 22+, Chrome, ffmpeg, and Python with Flask. Nothing here touches a live server.
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const arg = (name, dflt) => { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : dflt; };
const PORT = Number(arg("--port", 8940));
const SHOTS = arg("--shots", "");
const ONLY = arg("--only", "");
const CHROME = arg("--chrome", ["C:/Program Files/Google/Chrome/Application/chrome.exe",
  "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"].find((p) => fs.existsSync(p)));
const PYTHON = arg("--python", process.platform === "win32" ? "py" : "python3");

let fails = 0;
const check = (label, ok, detail) => {
  if (!ok) fails += 1;
  console.log(`${ok ? "PASS" : "FAIL"} ${label}${ok || detail === undefined ? "" : `  (${JSON.stringify(detail)})`}`);
  return ok;
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "vr_party_check_"));
const children = [];
process.on("exit", () => { for (const c of children) c.kill(); });

async function server(script, port, state) {
  const s = spawn(PYTHON, [path.join(HERE, script), String(port), state], { stdio: ["ignore", "pipe", "pipe"] });
  children.push(s);
  let log = "";
  s.stdout.on("data", (d) => { log += d; });
  s.stderr.on("data", (d) => { log += d; });
  for (let i = 0; ; i++) {
    try { if ((await fetch(`http://localhost:${port}/media.html`)).status) break; } catch (e) { /* not up yet */ }
    if (i > 300 || s.exitCode !== null) { console.log(log); throw new Error(`${script} did not start`); }
    await sleep(200);
  }
  return { log: () => log };
}

const profile = path.join(tmp, "chrome");
const chrome = spawn(CHROME, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`,
  "--autoplay-policy=no-user-gesture-required", "--mute-audio", "--no-first-run", "--window-size=1280,800",
  "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
  "--disable-background-timer-throttling", "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows",
  "about:blank"], { stdio: "ignore" });
children.push(chrome);
const portFile = path.join(profile, "DevToolsActivePort");
for (let i = 0; !fs.existsSync(portFile); i++) { if (i > 100) throw new Error("Chrome did not start"); await sleep(200); }
await sleep(300);
const [debugPort, wsPath] = fs.readFileSync(portFile, "utf8").trim().split("\n");
const ws = new WebSocket(`ws://127.0.0.1:${debugPort}${wsPath}`);
await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
let nextId = 0;
const waiting = new Map(), errors = [];
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.method === "Runtime.exceptionThrown") errors.push(msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text);
  const w = waiting.get(msg.id);
  if (!w) return;
  waiting.delete(msg.id);
  if (msg.error) w.reject(new Error(msg.error.message)); else w.resolve(msg.result);
};
const cdp = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
  const id = ++nextId;
  waiting.set(id, { resolve, reject });
  ws.send(JSON.stringify({ id, method, params, sessionId }));
});

async function openPage(url) {
  const { browserContextId } = await cdp("Target.createBrowserContext");
  const { targetId } = await cdp("Target.createTarget", { url: "about:blank", browserContextId, newWindow: true });
  const { sessionId } = await cdp("Target.attachToTarget", { targetId, flatten: true });
  await cdp("Runtime.enable", {}, sessionId);
  await cdp("Page.enable", {}, sessionId);
  await cdp("Emulation.setDeviceMetricsOverride", { width: 1280, height: 800, deviceScaleFactor: 1, mobile: false }, sessionId);
  await cdp("Page.navigate", { url }, sessionId);
  const page = {
    async eval(expression) {
      const r = await cdp("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true, userGesture: true }, sessionId);
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
      return r.result.value;
    },
    async until(expression, ms = 8000) {
      const end = Date.now() + ms;
      for (;;) {
        let value = null;
        try { value = await page.eval(expression); } catch (e) { /* mid navigation */ }
        if (value) return value;
        if (Date.now() > end) return null;
        await sleep(150);
      }
    },
    click: (selector) => page.until(`(() => { const n = document.querySelector(${JSON.stringify(selector)}); if (!n) return false; n.click(); return true; })()`, 5000),
    clickText: (selector, text) => page.until(`(() => { const n = [...document.querySelectorAll(${JSON.stringify(selector)})].find((e) => e.textContent.trim() === ${JSON.stringify(text)}); if (!n) return false; n.click(); return true; })()`, 5000),
    // A pull of the preview's trigger with the ray at (x, y): down and up in separate frames.
    async trigger(x, y) {
      const send = (type, buttons) => cdp("Input.dispatchMouseEvent", { type, x, y, button: type === "mouseMoved" ? "none" : "left", buttons, clickCount: 1 }, sessionId);
      // each step has to be seen by a frame of the viewer (software rendering can be slow)
      const frames = () => page.eval(`new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))`);
      await send("mouseMoved", 0); await frames(); await sleep(200);
      await send("mousePressed", 1); await frames(); await sleep(50); await frames();
      await send("mouseReleased", 0); await frames(); await sleep(150);
    },
    async shot(name) {
      if (!SHOTS) return;
      const { data } = await cdp("Page.captureScreenshot", {}, sessionId);
      fs.mkdirSync(SHOTS, { recursive: true });
      fs.writeFileSync(path.join(SHOTS, `${name}.png`), Buffer.from(data, "base64"));
    },
  };
  return page;
}

// -------------------------------------------------------------------------------------------- Watch VR
async function watchVr() {
  console.log("--- Watch VR");
  const HOST = `http://localhost:${PORT}`, MEMBER = `http://127.0.0.1:${PORT}`;
  await server("watch_party_preview_server.py", PORT, path.join(tmp, "watch"));
  const FLAT = `(() => { const v = document.querySelector('#waPlayerStage video'); return v ? { t: v.currentTime, paused: v.paused, ready: v.readyState, src: v.getAttribute('src') || '' } : null; })()`;
  const flatPlaying = `(() => { const v = document.querySelector('#waPlayerStage video'); return !!v && !v.paused && v.readyState >= 3; })()`;
  const flatPaused = `(() => { const v = document.querySelector('#waPlayerStage video'); return !!v && v.paused && v.readyState >= 1; })()`;
  const VR = "window.__watchVr";
  const snap = `${VR}.snapshot()`;
  const vrPlaying = `(() => { const s = ${VR} && ${snap}; return !!s && s.room && s.paused === false && s.party.paused === false; })()`;

  const host = await openPage(`${HOST}/watch.html?vrpreview=1`);
  const ids = await host.until(`fetch('/api/watch/library').then((r) => r.json()).then((l) => Object.fromEntries(Object.values(l.items).map((i) => [i.path.split('/').pop().replace('.webm', ''), i.id])))`);
  const ep1 = ids["Test Show S01E01 Beginnings"], film = ids["Short Film (2020)"], long = ids["Long Film (2021)"];
  await host.until(`!document.getElementById('waLoading') && !!document.querySelector('.wa-card')`);
  await host.eval(`location.hash = '#/play/${ep1}'`);
  await host.until(flatPlaying);
  await host.click(".wa-party-player");
  await host.clickText(".party-sec-idle button", "Start a room");
  const link = await host.until(`document.querySelector('.party-linkrow input')?.value`);
  const token = (link || "").split("/").pop();
  check("flat host started a room", !!token);

  const member = await openPage(`${MEMBER}/watch.html?party=${token}&vrpreview=1`);
  check("flat member joined and plays", await member.until(flatPlaying, 12000), await member.eval(FLAT));

  // the host enters VR from the same tab
  await host.click("#waVrBtn");
  check("VR joined the room and plays what is on", await host.until(vrPlaying, 20000), await host.eval(`${VR} && ${snap}`));
  await sleep(2500);
  const apart = async () => {
    const [a, b] = await Promise.all([host.eval(snap), member.eval(FLAT)]);
    return a && b && a.time !== null ? Math.abs(a.time - b.t) : 99;
  };
  check("VR and flat member in sync", (await apart()) < 1, await apart());
  check("the flat player of the VR tab is held paused", await host.eval(`(() => { const v = document.querySelector('#waPlayerStage video'); return !v || v.paused; })()`));
  check("the VR video does not loop (the server moves on)", await host.eval(`${VR}.screen.video.loop === false`));
  check("the room lists the VR member", await host.until(`${snap}.party.members.some((m) => m.name === 'ann' && m.tags.includes('VR'))`, 8000), await host.eval(`${snap}.party.members`));
  check("dock has the Room button", await host.eval(`${snap}.dock.includes('room')`), await host.eval(`${snap}.dock`));
  await host.shot("watch-vr-playing");

  // controls become commands
  await host.eval(`${VR}.press('toggle')`);
  check("VR pause reaches the flat member", await member.until(flatPaused, 5000), await member.eval(FLAT));
  await sleep(700);
  check("paused at the same place", (await apart()) < 0.5, await apart());
  await host.trigger(120, 130);
  check("trigger in VR plays for everyone", await member.until(flatPlaying, 6000), await member.eval(FLAT));
  const before = (await member.eval(FLAT)).t;
  await host.eval(`${VR}.press('fwd')`);
  check("VR +30 s reaches the flat member", await member.until(`document.querySelector('#waPlayerStage video').currentTime > ${before} + 20`, 6000), await member.eval(FLAT));
  await sleep(2500);
  check("in sync after the seek", (await apart()) < 1, await apart());

  // badges in VR
  await member.eval(`Object.defineProperty(document.querySelector('#waPlayerStage video'), 'readyState', { configurable: true, get: () => 2 }); true`);
  check("VR shows the member buffering", await host.until(`${snap}.party.members.some((m) => m.name === 'bob' && m.badge === 'buffering')`, 10000), await host.eval(`${snap}.party.members`));
  check("VR dock label says someone lags", await host.until(`${snap}.party.label.includes('1 behind')`, 4000), await host.eval(`${snap}.party.label`));
  await host.shot("watch-vr-buffering");
  await member.eval(`delete document.querySelector('#waPlayerStage video').readyState; true`);
  check("badge goes back to in sync", await host.until(`${snap}.party.members.some((m) => m.name === 'bob' && m.badge === 'in sync')`, 10000));

  // next from the queue
  const entry = await host.eval(`${snap}.party.now.entry`);
  await host.eval(`${VR}.press('next')`);
  check("VR next moves the room on", await host.until(`${snap}.party.now && ${snap}.party.now.entry !== '${entry}' && ${snap}.party.shown === ${snap}.party.now.entry`, 12000), await host.eval(snap));
  check("and the flat member follows", await member.until(`(() => { const t = document.getElementById('waPlayerSub').textContent + document.getElementById('waPlayerTitle').textContent; return t.includes('E02') || t.includes('Middles'); })()`, 8000));

  // browsing on: Back leaves the room's item alone, "Back to the room" returns
  await host.eval(`${VR}.press('back')`);
  check("Back: browsing, not following", await host.until(`${snap}.view !== 'play' && ${snap}.party.following === false`, 5000), await host.eval(snap));
  check("the room plays on", await member.until(flatPlaying, 4000));
  check("panel offers the way back", await host.until(`${snap}.party.buttons.includes('follow')`, 4000), await host.eval(`${snap}.party.buttons`));
  await host.shot("watch-vr-browsing");
  await host.eval(`${VR}.press('party:follow')`);
  check("Back to the room plays it again", await host.until(vrPlaying, 12000), await host.eval(snap));

  // picking from the pages: play for everyone, or add to the queue
  await host.eval(`${VR}.press('back')`);
  await host.eval(`${VR}.go({ view: 'play', id: '${long}' })`);
  check("a pick in VR plays for the room", await host.until(`${snap}.party.now.title.includes('Long Film') && ${vrPlaying}`, 12000), await host.eval(snap));
  check("flat member got it", await member.until(`document.getElementById('waPlayerTitle').textContent.includes('Long Film') || document.getElementById('waPlayerSub').textContent.includes('Long Film')`, 8000));
  await host.eval(`${VR}.press('back')`);
  await host.eval(`${VR}.press('party:mode')`);
  check("picking switched to the queue", await host.eval(`${snap}.party.mode === 'queue'`), await host.eval(`${snap}.party.mode`));
  const queued = await host.eval(`${snap}.party.queue.length`);
  await host.eval(`${VR}.go({ view: 'play', id: '${film}' })`);
  check("a pick in VR is added to the queue", await host.until(`${snap}.party.queue.length === ${queued} + 1`, 6000), await host.eval(`${snap}.party.queue`));
  check("without changing what is on", await host.eval(`${snap}.party.now.title.includes('Long Film')`));

  // leaving VR: the VR seat goes, the flat player of the tab catches up again
  await host.eval(`${VR}.press('party:follow')`);
  await host.until(vrPlaying, 12000);
  await host.eval(`${VR}.end()`);
  check("after VR the flat player plays the room again", await host.until(flatPlaying, 15000), await host.eval(FLAT));
  check("the VR member is gone", await member.until(`fetch('/api/party/${token}').then((r) => r.json()).then((d) => Object.values(d.room.members).every((m) => m.client !== 'vr'))`, 8000));

  // a member without control in VR
  await member.click("#waVrBtn");
  check("member's VR joins and plays", await member.until(vrPlaying, 20000), await member.eval(`${VR} && ${snap}`));
  await member.eval(`${VR}.press('toggle')`);
  await sleep(1500);
  check("member without control cannot pause", await host.eval(`!document.querySelector('#waPlayerStage video').paused`));
  check("and is told why", await member.eval(`${snap}.message.includes('host')`), await member.eval(`${snap}.message`));
  check("member's panel has no transport", await member.eval(`!${snap}.party.buttons.some((b) => b === 'toggle' || b === 'next' || b.startsWith('jump:') || b.startsWith('drop:'))`), await member.eval(`${snap}.party.buttons`));
  check("a member picks privately", await member.eval(`${snap}.party.mode === 'private'`), await member.eval(`${snap}.party.mode`));
  await member.eval(`${VR}.end()`);
}

// -------------------------------------------------------------------------------------------- main VR
async function mainVr() {
  console.log("--- main VR");
  const port = PORT + 1;
  const HOST = `http://localhost:${port}`, MEMBER = `http://127.0.0.1:${port}`;
  await server("party_media_preview_server.py", port, path.join(tmp, "media"));
  const MEDIA = "#mediaPreviewBody video, #mediaPreviewBody audio";
  const FLAT = `(() => { const v = document.querySelector('${MEDIA}'); return v ? { t: v.currentTime, paused: v.paused, ready: v.readyState, src: v.getAttribute('src') || '', tag: v.tagName } : null; })()`;
  const flatPlaying = `(() => { const v = document.querySelector('${MEDIA}'); return !!v && !v.paused && v.readyState >= 3; })()`;
  const flatPaused = `(() => { const v = document.querySelector('${MEDIA}'); return !!v && v.paused && v.readyState >= 1; })()`;
  const SOURCE = `{ kind: 'folder', root: 'downloads', path: '', query: '', filters: '', sort: { key: '', dir: '' }, offset: 0 }`;
  const startVr = `import('/js/modules/vr/app.js').then((m) => m.startVr({ view: 'wall', source: ${SOURCE} }, { preview: true, autoConvert: false })).then((h) => { window.__vr = h; return true; })`;
  const snap = `window.__vr.snapshot()`;
  const vrVideo = `(() => { const s = window.__vr && window.__vr.screen; const v = s && s.video; return v ? { t: v.currentTime, paused: v.paused, ready: v.readyState } : null; })()`;
  const vrPlaying = `(() => { const v = ${vrVideo}; return !!v && !v.paused && v.ready >= 3 && window.__vr.viewerRoom && window.__vr.party.snapshot().paused === false; })()`;
  const tile = (name) => `(() => { const i = window.__vr.wall.items.findIndex((x) => x.name === '${name}'); if (i < 0) return false; window.__vr.select(i); return true; })()`;

  const host = await openPage(`${HOST}/media.html`);
  await host.until(`!!window.PartyGallery`);
  await sleep(1000);
  await host.eval(`PartyGallery.ui.start({ item: { root: 'downloads', path: 'clip.webm' }, playing: true })`);
  const token = await host.until(`PartyGallery.ui.party.token`);
  check("flat host started a gallery room", !!token);
  check("flat host plays", await host.until(flatPlaying, 12000), await host.eval(FLAT));
  const member = await openPage(`${MEMBER}/media.html?party=${token}`);
  check("flat member joined and plays", await member.until(flatPlaying, 15000), await member.eval(FLAT));

  // video
  // the commands this tab sends, for a failing run
  await host.eval(`(() => { const f = window.fetch; window.__sent = []; window.fetch = async (u, o) => { const r = await f(u, o);
    if (String(u).includes('/command')) window.__sent.push(JSON.parse(o.body).cmd + ' ' + r.status); return r; }; })()`);
  await host.eval(startVr);
  check("main VR joined and shows the room's video", await host.until(vrPlaying, 20000), await host.eval(`window.__vr && ${snap}`));
  await sleep(2500);
  const apart = async () => {
    const [a, b] = await Promise.all([host.eval(vrVideo), member.eval(FLAT)]);
    return a && b ? Math.abs(a.t - b.t) : 99;
  };
  check("VR video and flat member in sync", (await apart()) < 1, await apart());
  check("the flat player of the VR tab is held paused", await host.eval(`(() => { const v = document.querySelector('${MEDIA}'); return !v || v.paused; })()`));
  check("the VR video does not loop", await host.eval(`window.__vr.screen.video.loop === false`));
  check("dock has the Room button", await host.eval(`${snap}.buttons.includes('room')`), await host.eval(`${snap}.buttons`));
  await host.shot("main-vr-video");
  await host.trigger(120, 130);
  check("trigger in VR pauses for everyone", await member.until(flatPaused, 6000), await member.eval(FLAT));
  await sleep(700);
  check("paused at the same place", (await apart()) < 0.5, await apart());
  await host.trigger(120, 130);
  check("and plays again", await member.until(flatPlaying, 6000), await host.eval(`[window.__sent, ${snap}.message]`));

  await member.eval(`Object.defineProperty(document.querySelector('${MEDIA}'), 'readyState', { configurable: true, get: () => 2 }); true`);
  check("VR shows the member buffering", await host.until(`window.__vr.party.snapshot().members.some((m) => m.name === 'bob' && m.badge === 'buffering')`, 10000), await host.eval(`window.__vr.party.snapshot().members`));
  // the panel is off to the right: turn the preview's head to it for the picture
  await host.eval(`window.__vr.host.camera.rotation.set(0, -0.98, 0, 'YXZ'); true`);
  await sleep(1500);
  await host.shot("main-vr-buffering");
  await member.eval(`delete document.querySelector('${MEDIA}').readyState; true`);
  // a real ray and trigger on the panel's Pause button (and only that: not also the screen's own play/pause)
  await host.trigger(639, 316);
  check("the panel's Pause button works by ray and trigger", await member.until(flatPaused, 6000), await member.eval(FLAT));
  await sleep(800);
  check("it stays paused (the pull did not toggle the screen too)", await member.eval(flatPaused));
  await host.trigger(639, 316);
  check("and its Play button resumes", await member.until(flatPlaying, 6000), await member.eval(FLAT));
  await host.eval(`window.__vr.host.camera.rotation.set(-0.3, 0, 0, 'YXZ'); true`);

  // picture: picked from the wall, shown to the room
  await host.eval(`window.__vr.back()`);
  check("Back: the wall, not following", await host.until(`${snap}.view === 'wall' && window.__vr.party.snapshot().following === false`, 5000), await host.eval(snap));
  check("the wall lists the folder", await host.until(`window.__vr.wall.items.some((x) => x.name === 'picture.png')`, 8000), await host.eval(`window.__vr.wall.items.map((x) => x.name)`));
  check("tile picked", await host.eval(tile("picture.png")));
  check("VR shows the picture as the room's", await host.until(`window.__vr.viewerRoom && ${snap}.screen && ${snap}.screen.kind === 'picture' && !!window.__vr.party.snapshot().shown`, 12000), await host.eval(snap));
  check("flat member shows the picture", await member.until(`(() => { const i = document.querySelector('#mediaPreviewBody img'); return !!i && i.src.includes('picture.png'); })()`, 8000));
  await host.shot("main-vr-picture");

  // queue from the wall, then next
  await host.eval(`window.__vr.back()`);
  await host.eval(`window.__vr.party.press('mode')`);
  check("picking switched to the queue", await host.eval(`window.__vr.party.snapshot().mode === 'queue'`));
  await host.until(`window.__vr.wall.items.some((x) => x.name === 'second.png')`);
  await host.eval(tile("second.png"));
  check("a tile is added to the queue", await host.until(`window.__vr.party.snapshot().queue.length === 1`, 6000), await host.eval(`window.__vr.party.snapshot().queue`));
  await host.eval(`window.__vr.party.press('follow')`);
  await host.until(`window.__vr.viewerRoom && !!window.__vr.party.snapshot().shown`, 12000);
  await host.eval(`window.__vr.next()`);
  check("VR next shows the queued picture", await host.until(`window.__vr.party.snapshot().now.title.startsWith('second') && !!window.__vr.party.snapshot().shown`, 12000), await host.eval(snap));
  check("flat member too", await member.until(`(() => { const i = document.querySelector('#mediaPreviewBody img'); return !!i && i.src.includes('second.png'); })()`, 8000));

  // audio
  await host.eval(`window.__vr.party.party.playNow({ root: 'downloads', path: 'tone.ogg' })`);
  const vrAudio = `(() => { const a = window.__vr.party.audio; return a ? { t: a.currentTime, paused: a.paused, ready: a.readyState } : null; })()`;
  check("VR plays the song with a cover card", await host.until(`(() => { const a = ${vrAudio}; return !!a && !a.paused && a.ready >= 3 && ${snap}.screen.kind === 'picture'; })()`, 15000), await host.eval(`[${vrAudio}, ${snap}.screen]`));
  check("flat member plays the song", await member.until(`(() => { const v = document.querySelector('${MEDIA}'); return !!v && v.tagName === 'AUDIO' && !v.paused && v.readyState >= 3; })()`, 10000), await member.eval(FLAT));
  await sleep(2500);
  const aApart = async () => {
    const [a, b] = await Promise.all([host.eval(vrAudio), member.eval(FLAT)]);
    return a && b ? Math.abs(a.t - b.t) : 99;
  };
  check("song in sync", (await aApart()) < 1, await aApart());
  await host.shot("main-vr-audio");
  await host.trigger(120, 130);
  check("trigger pauses the song for everyone", await member.until(flatPaused, 6000), await member.eval(FLAT));
  await host.trigger(120, 130);
  check("and plays it again", await member.until(flatPlaying, 6000), await member.eval(FLAT));

  // an item from a folder the guest cannot see, then the guest in VR without any permission
  await host.eval(`window.__vr.party.party.playNow({ root: 'private', path: 'secret.webm' })`);
  check("song element is dropped", await host.until(`!window.__vr.party.audio && ${vrPlaying}`, 15000), await host.eval(snap));
  await host.eval(`window.__vr.end()`);
  check("after VR the flat host plays the room again", await host.until(flatPlaying, 15000), await host.eval(FLAT));
  await member.until(flatPlaying, 12000);
  await member.eval(startVr);
  check("guest VR plays the hidden item through the room URL", await member.until(vrPlaying, 20000), await member.eval(`window.__vr && ${snap}`));
  check("from the room's own file address", await member.eval(`window.__vr.screen.requestedUrl.includes('/api/party/')`), await member.eval(`window.__vr.screen.requestedUrl`));
  check("no favourite button on it", await member.eval(`!${snap}.buttons.includes('favorite')`), await member.eval(`${snap}.buttons`));
  await member.trigger(120, 130);
  await sleep(1200);
  check("guest cannot pause", await host.eval(`!document.querySelector('${MEDIA}').paused`));
  check("guest is told why", await member.eval(`${snap}.message.includes('host')`), await member.eval(`${snap}.message`));
  check("guest VR still plays", await member.eval(vrPlaying));
  await member.eval(`window.__vr.back()`);
  await member.until(`window.__vr.wall.items.some((x) => x.name === 'picture.png')`);
  check("guest picks privately", await member.eval(`window.__vr.party.snapshot().mode === 'private'`));
  await member.eval(tile("picture.png"));
  check("the picture opens only for the guest", await member.until(`${snap}.view === 'item' && !window.__vr.viewerRoom`, 8000), await member.eval(snap));
  await sleep(1000);
  check("the room did not change", await member.eval(`window.__vr.party.snapshot().now.title.startsWith('secret')`));

  // the room ends while VR runs
  await host.eval(`PartyGallery.ui.party.end()`);
  check("guest VR hears the room ended", await member.until(`window.__vr.party.snapshot().active === false && !${snap}.buttons.includes('room')`, 10000), await member.eval(snap));
  await member.eval(`window.__vr.end()`);
}

try {
  if (ONLY !== "main") await watchVr();
  if (ONLY !== "watch") await mainVr();
} catch (e) {
  fails += 1;
  console.log(`FAIL the check stopped: ${e.stack || e}`);
}
check("no uncaught page errors", errors.length === 0, errors.slice(0, 5));
console.log(fails ? `${fails} FAILED` : "ALL PASS");
process.exit(fails ? 1 : 0);
