// Browser check of watch together on the watch page: two headless Chrome contexts (a host and a signed-in
// member) against tests/ui/watch_party_preview_server.py, which runs the real party module (modules/party).
//   node tests/ui/watch_party_ui_check.mjs [--chrome PATH] [--python CMD] [--port N] [--shots DIR]
// Needs node 22+ (built-in WebSocket), Chrome, Python, ffmpeg. Nothing here touches a live server.
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const arg = (name, dflt) => { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : dflt; };
const PORT = Number(arg("--port", 8896));
const SHOTS = arg("--shots", "");
const CHROME = arg("--chrome", ["C:/Program Files/Google/Chrome/Application/chrome.exe",
  "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"].find((p) => fs.existsSync(p)));
const PYTHON = arg("--python", process.platform === "win32" ? "py" : "python3");
const HOST = `http://localhost:${PORT}`, MEMBER = `http://127.0.0.1:${PORT}`;

let fails = 0;
const check = (label, ok, detail) => {
  if (!ok) fails += 1;
  console.log(`${ok ? "PASS" : "FAIL"} ${label}${ok || detail === undefined ? "" : `  (${JSON.stringify(detail)})`}`);
  return ok;
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "watch_party_check_"));
const children = [];
const stop = () => { for (const c of children) c.kill(); };
process.on("exit", stop);

// ------------------------------------------------------------------ server and browser
const server = spawn(PYTHON, [path.join(HERE, "watch_party_preview_server.py"), String(PORT), path.join(tmp, "state")],
  { stdio: ["ignore", "pipe", "pipe"] });
children.push(server);
let serverLog = "";
server.stdout.on("data", (d) => { serverLog += d; });
server.stderr.on("data", (d) => { serverLog += d; });
for (let i = 0; ; i++) {
  try { if ((await fetch(HOST + "/watch.html")).ok) break; } catch (e) { /* not up yet */ }
  if (i > 300 || server.exitCode !== null) { console.log(serverLog); throw new Error("the preview server did not start"); }
  await sleep(200);
}

const profile = path.join(tmp, "chrome");
const chrome = spawn(CHROME, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`,
  "--autoplay-policy=no-user-gesture-required", "--mute-audio", "--no-first-run", "--window-size=1280,800",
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

async function openPage(url, size = { width: 1280, height: 800 }) {
  const { browserContextId } = await cdp("Target.createBrowserContext");
  const { targetId } = await cdp("Target.createTarget", { url: "about:blank", browserContextId, newWindow: true });
  const { sessionId } = await cdp("Target.attachToTarget", { targetId, flatten: true });
  await cdp("Runtime.enable", {}, sessionId);
  await cdp("Page.enable", {}, sessionId);
  await cdp("Emulation.setDeviceMetricsOverride", { ...size, deviceScaleFactor: 1, mobile: false }, sessionId);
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
    mouse: (type, x, y) => cdp("Input.dispatchMouseEvent", { type, x, y, button: "left", buttons: type === "mouseReleased" ? 0 : 1, clickCount: 1 }, sessionId),
    reload: () => cdp("Page.reload", {}, sessionId),
    async shot(name) {
      if (!SHOTS) return;
      const { data } = await cdp("Page.captureScreenshot", {}, sessionId);
      fs.mkdirSync(SHOTS, { recursive: true });
      fs.writeFileSync(path.join(SHOTS, `${name}.png`), Buffer.from(data, "base64"));
    },
  };
  return page;
}

// What a page shows right now.
const VIDEO = `(() => { const v = document.querySelector('#waPlayerStage video'); return v ? {
  t: v.currentTime, paused: v.paused, ready: v.readyState, src: v.getAttribute('src') || '',
  title: document.getElementById('waPlayerSub').textContent || document.getElementById('waPlayerTitle').textContent } : null; })()`;
const playing = `(() => { const v = document.querySelector('#waPlayerStage video'); return !!v && !v.paused && v.readyState >= 3 && v.getAttribute('src').includes('/api/party/'); })()`;
const paused = `(() => { const v = document.querySelector('#waPlayerStage video'); return !!v && v.paused && v.readyState >= 1; })()`;
const QUEUE = `[...document.querySelectorAll('.party-queue .party-entry-title')].map((n) => n.textContent)`;
const MEMBERS = `[...document.querySelectorAll('.party-members li')].map((li) => li.querySelector('.party-name').textContent + ' | ' + li.querySelector('.party-badge').textContent)`;
const barPlay = `(() => { document.querySelector('#waPlayerStage .custom-controls-btn').click(); return true; })()`;
const barSeek = (fraction) => `(() => { const s = document.querySelector('#waPlayerStage .custom-controls-seek');
  s.value = String(${fraction} * 1000); s.dispatchEvent(new Event('input', { bubbles: true })); s.dispatchEvent(new Event('change', { bubbles: true })); return true; })()`;
async function apart(a, b) {
  const [x, y] = await Promise.all([a.eval(VIDEO), b.eval(VIDEO)]);
  return x && y ? Math.abs(x.t - y.t) : 99;
}
const openPanel = (page) => page.eval(`(() => { if (document.querySelector('.party-panel').hidden) document.querySelector('.wa-party-top').click(); return true; })()`);
const closePanel = (page) => page.eval(`(() => { const p = document.querySelector('.party-panel'); if (!p.hidden) p.querySelector('[aria-label="Close the panel"]').click(); return true; })()`);

// ------------------------------------------------------------------ the check
const host = await openPage(HOST + "/watch.html");
const ids = await host.until(`fetch('/api/watch/library').then((r) => r.json()).then((l) => Object.fromEntries(Object.values(l.items).map((i) => [i.path.split('/').pop().replace('.webm', ''), i.id])))`);
const ep1 = ids["Test Show S01E01 Beginnings"], film = ids["Short Film (2020)"], long = ids["Long Film (2021)"];
check("fixture library has the show and the films", ep1 && film && long, ids);
await host.until(`!document.getElementById('waLoading') && !!document.querySelector('.wa-card')`);
check("no room: the card buttons are hidden", await host.eval(`[...document.querySelectorAll('.wa-room-act')].every((n) => getComputedStyle(n).display === 'none')`));

// host: a local player, then "Watch together"
await host.eval(`location.hash = '#/play/${ep1}'`);
check("local player plays", await host.until(`(() => { const v = document.querySelector('#waPlayerStage video'); return !!v && !v.paused && v.currentTime > 0.3; })()`));
await host.click(".wa-party-player");
check("the player's button opens the panel", await host.until(`!document.querySelector('.party-panel').hidden`));
check("the panel offers a room", await host.clickText(".party-sec-idle button", "Start a room"));
check("host: now on the room player", await host.until(`location.hash === '#/room' && ${playing}`), await host.eval(VIDEO));
const link = await host.until(`document.querySelector('.party-linkrow input')?.value`);
check("invite link shown", /\/party\/[\w-]{20,}$/.test(link || ""), link);
const token = (link || "").split("/").pop();
check("the following episodes are queued", await host.until(`${QUEUE}.length === 2`), await host.eval(QUEUE));
await host.click(".party-qr-toggle");
check("QR code of the link", await host.until(`document.querySelector('.party-qr path')?.getAttribute('d').length > 500`));
await host.shot("host-panel");
await host.click(".party-qr-toggle");

// member joins through the link
const member = await openPage(`${MEMBER}/watch.html?party=${token}`);
check("member: joined and playing", await member.until(`location.hash === '#/room' && ${playing}`, 12000), await member.eval(VIDEO));
check("the token is gone from the address", await member.eval(`!location.search.includes('party=')`));
await sleep(2500);
check("host and member in sync", (await apart(host, member)) < 1, await apart(host, member));
check("host sees two members, both in sync", await host.until(`(() => { const m = ${MEMBERS}; return m.length === 2 && m.every((t) => t.endsWith('in sync')); })()`, 10000), await host.eval(MEMBERS));

// without permission: the member's pause does not stick
await member.eval(barPlay);
await sleep(1600);
check("member without control: playback resumes", !(await member.eval(VIDEO)).paused);
check("member without control: the host was not paused", !(await host.eval(VIDEO)).paused);
await openPanel(member);
check("member is told they watch along", await member.until(`document.querySelector('.party-sec-perms')?.textContent.includes('watching along')`));
check("member has no transport, host tools or queue controls", await member.eval(`!document.querySelector('.party-toggle, .party-kick, .party-grip, .party-remove, .party-end, .party-check')`));
await closePanel(member);

// host pauses, plays, seeks
await host.eval(barPlay);
check("host pause reaches the member", await member.until(paused, 4000));
await sleep(700);
check("paused at the same place", (await apart(host, member)) < 0.5, await apart(host, member));
await host.eval(barPlay);
check("host play reaches the member", await member.until(playing, 5000));
await host.eval(barSeek(0.5));
check("host seek reaches the member", await member.until(`Math.abs(document.querySelector('#waPlayerStage video').currentTime - 46) < 4`, 6000), await member.eval(VIDEO));
await sleep(2500);
check("in sync after the seek", (await apart(host, member)) < 1, await apart(host, member));

// starting together: the host waits for a member that is still loading
await host.eval(barPlay);
await member.until(paused, 4000);
await sleep(600);
const loading = `Object.defineProperty(document.querySelector('#waPlayerStage video'), 'readyState', { configurable: true, get: () => 2 }); true`;
await member.eval(loading);
await host.eval(barPlay);
await sleep(2000);
check("play: the host waits while the member loads", (await host.eval(VIDEO)).paused, await host.eval(VIDEO));
check("... and is told so", await host.until(`document.querySelector('.party-time').textContent.includes('waiting for everyone')`, 3000),
  await host.eval(`document.querySelector('.party-time')?.textContent`));
await member.eval(`delete document.querySelector('#waPlayerStage video').readyState; true`);
const t0 = Date.now();
check("the member has loaded: both start", await host.until(playing, 3000) && await member.until(playing, 3000));
check("... soon", Date.now() - t0 < 2500, Date.now() - t0);
await sleep(800);
check("started in step", (await apart(host, member)) < 0.2, await apart(host, member));
await host.eval(barPlay);
await member.until(paused, 4000);
await sleep(600);
await member.eval(loading);
const t1 = Date.now();
await host.eval(barPlay);
await sleep(1000);                       // the bar starts the video at once, the room then holds it
check("a member that never loads holds the room only for the time limit",
  await host.until(playing, 12000) && Date.now() - t1 > 6000 && Date.now() - t1 < 11000, Date.now() - t1);
await member.eval(`delete document.querySelector('#waPlayerStage video').readyState; true`);
await member.until(playing, 5000);
await sleep(2500);

// buffering is shown, and does not pause the room
await member.eval(`Object.defineProperty(document.querySelector('#waPlayerStage video'), 'readyState', { configurable: true, get: () => 2 }); true`);
check("host sees the member buffering", await host.until(`${MEMBERS}.some((t) => t.startsWith('bob') && t.endsWith('buffering'))`, 10000), await host.eval(MEMBERS));
check("buffering does not pause the room", !(await host.eval(VIDEO)).paused);
await closePanel(host);
check("closed panel: the chip says someone lags", await host.until(`document.querySelector('.party-chip').textContent.includes('1 behind')`, 4000));
check("no stray null or [object] text in the panel or chip", await host.eval(`!/null|object HTML|undefined/.test(document.querySelector('.party-root').textContent)`));
await openPanel(host);
await host.shot("host-buffering");
await member.eval(`delete document.querySelector('#waPlayerStage video').readyState; true`);
check("back in sync", await host.until(`${MEMBERS}.some((t) => t.startsWith('bob') && t.endsWith('in sync'))`, 10000), await host.eval(MEMBERS));
await closePanel(host);
check("the chip reads just the count when nobody lags", await host.until(`document.querySelector('.party-chip').textContent === '2'`, 6000), await host.eval(`document.querySelector('.party-chip').textContent`));
await openPanel(host);
check("the host has the three permission toggles", await host.until(`document.querySelectorAll('.party-check input[data-perm]').length === 3`));

// VR in the member's tab: the flat player stays paused and is not driven, then catches up
await member.eval(`globalThis.ATRI_PARTY_VR = true`);
check("VR in this tab: the flat player pauses", await member.until(paused, 3000));
await sleep(1500);
check("... stays paused while the room plays on", (await member.eval(VIDEO)).paused && !(await host.eval(VIDEO)).paused);
await member.eval(`globalThis.ATRI_PARTY_VR = false`);
check("VR over: the flat player plays again", await member.until(playing, 5000));
await sleep(2500);
check("... and is back in sync", (await apart(host, member)) < 1, await apart(host, member));

// permissions: control
await host.click('[data-perm="control"]');
await openPanel(member);
check("member now has the transport", await member.until(`!!document.querySelector('.party-toggle')`, 5000));
await closePanel(member);
await member.eval(barPlay);
check("member with control pauses for everyone", await host.until(paused, 5000));
await member.eval(barPlay);
check("... and plays", await host.until(playing, 5000));
await member.eval(barSeek(0.1));
check("... and seeks", await host.until(`Math.abs(document.querySelector('#waPlayerStage video').currentTime - 10) < 4`, 6000), await host.eval(VIDEO));
await host.eval(barSeek(0.25));
check("skip intro shows", await member.until(`(() => { const b = document.querySelector('.wa-skip'); return !!b && !b.hidden && getComputedStyle(b).display !== 'none'; })()`, 8000));
await member.click(".wa-skip");
check("skip intro skips for everyone", await host.until(`document.querySelector('#waPlayerStage video').currentTime >= 34`, 6000), await host.eval(VIDEO));

// queue permission: browse while in the room, add from a card
await member.click("#waPlayerBack");
check("member browses while staying in the room", await member.until(`location.hash !== '#/room' && !document.querySelector('#waPlayerStage video') && document.body.classList.contains('wa-in-room')`));
check("no queue right: no card buttons", await member.eval(`[...document.querySelectorAll('.wa-room-act')].every((n) => getComputedStyle(n).display === 'none')`));
check("host sees the browsing member as paused", await host.until(`${MEMBERS}.some((t) => t.startsWith('bob') && t.endsWith('paused'))`, 10000), await host.eval(MEMBERS));
await member.eval(`location.hash = '#/movie/${long}'`);
check("without a right, Play asks instead", await member.eval(`(() => { const a = document.querySelector('.wa-actions a[href^="#/play/"]'); a.click(); return true; })()`)
  && await member.until(`!!document.querySelector('.wa-room-ask[open]') && !document.querySelector('.wa-room-ask .wa-btn-primary')`));
await member.clickText(".wa-room-ask button", "Cancel");
check("... and nothing played", await member.eval(`location.hash === '#/movie/${long}' && !document.querySelector('#waPlayerStage video')`), await member.eval(`location.hash`));
await host.click('[data-perm="queue"]');
check("queue right: card buttons appear", await member.until(`(() => { const b = document.querySelector('.wa-detail-head .wa-room-act'); return !!b && getComputedStyle(b).display !== 'none'; })()`, 5000));
await member.click(".wa-detail-head .wa-room-act");
check("the menu offers only the queue", await member.until(`[...document.querySelectorAll('.wa-room-menu button')].map((b) => b.textContent).join() === 'Add to room queue'`));
await member.clickText(".wa-room-menu button", "Add to room queue");
check("added item reaches the host's queue", await host.until(`${QUEUE}.length === 3 && ${QUEUE}[2].includes('Long Film')`, 6000), await host.eval(QUEUE));

// reorder by drag and by key, remove
await sleep(500);
const rects = await host.eval(`[...document.querySelectorAll('.party-queue li')].map((li) => { li.scrollIntoView({ block: 'nearest' }); return 0; }) && [...document.querySelectorAll('.party-queue li')].map((li) => { const g = li.querySelector('.party-grip').getBoundingClientRect(), r = li.getBoundingClientRect(); return { x: g.x + g.width / 2, y: g.y + g.height / 2, top: r.top }; })`);
await host.mouse("mousePressed", rects[2].x, rects[2].y);
await host.mouse("mouseMoved", rects[2].x, rects[1].y);
await host.mouse("mouseMoved", rects[0].x, rects[0].top + 2);
await host.mouse("mouseReleased", rects[0].x, rects[0].top + 2);
check("dragging moves the item to the front", await host.until(`${QUEUE}[0].includes('Long Film') && ${QUEUE}.length === 3`, 5000), await host.eval(QUEUE));
await openPanel(member);
check("the member sees the new order", await member.until(`${QUEUE}[0]?.includes('Long Film')`, 5000), await member.eval(QUEUE));
await member.shot("member-panel-queue");
await closePanel(member);
await host.eval(`(() => { const g = document.querySelector('.party-queue .party-grip'); g.focus(); g.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true })); return true; })()`);
check("arrow key moves it down", await host.until(`${QUEUE}[1].includes('Long Film')`, 5000), await host.eval(QUEUE));
await host.eval(`(() => { document.querySelectorAll('.party-queue .party-remove')[1].click(); return true; })()`);
check("remove takes it out", await host.until(`${QUEUE}.length === 2 && !${QUEUE}.some((t) => t.includes('Long Film'))`, 5000), await host.eval(QUEUE));

// play now
await host.click('[data-perm="play_now"]');
await member.eval(`location.hash = '#/movie/${film}'`);
check("play-now right: menu offers both", await member.click(".wa-detail-head .wa-room-act")
  && await member.until(`document.querySelectorAll('.wa-room-menu button').length === 2`, 5000));
await member.clickText(".wa-room-menu button", "Play now in room");
check("member's play-now switches the member", await member.until(`location.hash === '#/room' && ${playing} && document.getElementById('waPlayerTitle').textContent.includes('Short Film')`), await member.eval(VIDEO));
check("... and the host", await host.until(`document.getElementById('waPlayerTitle').textContent.includes('Short Film') && ${playing}`), await host.eval(VIDEO));

// end of an item: the server moves the queue on, both follow
check("at the end the room advances to the queue", await host.until(`document.getElementById('waPlayerSub').textContent.includes('Middles') && ${playing}`, 16000), await host.eval(VIDEO));
check("... for the member too", await member.until(`document.getElementById('waPlayerSub').textContent.includes('Middles') && ${playing}`, 8000), await member.eval(VIDEO));
await sleep(2500);
check("in sync on the next item", (await apart(host, member)) < 1, await apart(host, member));

// a reload keeps the seat
await member.reload();
await sleep(800);
check("after a reload the member is back", await member.until(`location.hash === '#/room' && ${playing}`, 12000), await member.eval(VIDEO));
check("... in the same seat", await host.until(`${MEMBERS}.length === 2`, 5000), await host.eval(MEMBERS));

// phone width: the panel and the top button fit
const phone = await openPage(`${MEMBER}/watch.html?party=${token}`, { width: 390, height: 780 });
await phone.until(`document.body.classList.contains('wa-in-room') && !document.querySelector('.party-panel').hidden`, 10000);
check("narrow screen: the panel fits", await phone.until(`(() => { const r = document.querySelector('.party-panel').getBoundingClientRect(); return r.left >= 0 && r.right <= 390.5 && r.bottom <= 780.5 && r.height > 300; })()`));
await phone.shot("phone-panel");
await phone.click(".party-leave");

// kick and end
await openPanel(host);
await host.eval(`(() => { const li = [...document.querySelectorAll('.party-members li')].find((n) => n.textContent.startsWith('bob')); li.querySelector('.party-kick').click(); return true; })()`);
check("kick: the member is out and told", await member.until(`!document.body.classList.contains('wa-in-room') && location.hash !== '#/room' && document.querySelector('.party-toast').textContent.includes('removed you')`, 8000));
check("... and has no player left running", await member.eval(`!document.querySelector('#waPlayerStage video')`));
await host.click(".party-end");
await host.click(".party-end");
check("ending the room closes the host's room player", await host.until(`!document.body.classList.contains('wa-in-room') && location.hash !== '#/room'`, 6000));

check("no script errors", errors.length === 0, errors.slice(0, 5));
if (fails) console.log(serverLog.split("\n").filter((l) => !/" (200|206) -/.test(l)).slice(-60).join("\n"));
console.log(fails ? `${fails} FAILED` : "ALL PASS");
ws.close();
stop();
process.exit(fails ? 1 : 0);
