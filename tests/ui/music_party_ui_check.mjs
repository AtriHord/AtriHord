#!/usr/bin/env node
// "Listen together" on the real music page, two signed-in people in one headless Chrome:
// "ann" (localhost, hosts) and "bob" (127.0.0.1, a guest who joins by the invite link).
//
//   node tests/ui/music_party_ui_check.mjs [--python PATH-with-Flask] [--chrome PATH] [--port N]
//
// Starts tests/ui/music_party_preview_server.py itself (real WATCH TOGETHER section of server.py, real
// web_files/, generated audio), so it needs Flask and ffmpeg, and Node 22+ for the WebSocket. Touches no
// live server.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, existsSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const arg = (name, fallback) => {
  const at = process.argv.indexOf("--" + name);
  return at > 0 ? process.argv[at + 1] : fallback;
};
const HERE = dirname(fileURLToPath(import.meta.url));
const PORT = Number(arg("port", 8796));
const SHOTS = arg("shots", "");        // a folder: pictures of the page along the way
const PYTHON = arg("python", process.env.PYTHON || (process.platform === "win32" ? "python" : "python3"));
const CHROME = arg("chrome", process.env.CHROME || ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"].find((p) => existsSync(p)));
const HOST = `http://localhost:${PORT}`;
const MEMBER = `http://127.0.0.1:${PORT}`;

let passed = 0, failed = 0;
function check(label, cond, detail = "") {
  if (cond) { passed += 1; console.log("PASS", label); }
  else { failed += 1; console.log("FAIL", label, "-", JSON.stringify(detail).slice(0, 400)); }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function until(label, fn, ms = 8000) {
  const end = Date.now() + ms;
  let last;
  for (;;) {
    try { last = await fn(); } catch (e) { last = false; }
    if (last) return last;
    if (Date.now() > end) return false;
    await sleep(150);
  }
}

// ------------------------------------------------------------------ Chrome over its debugging protocol
const procs = [];
const temp = mkdtempSync(join(tmpdir(), "music_party_check_"));
function cleanup() {
  for (const p of procs) { try { p.kill(); } catch (e) { /* gone */ } }
  setTimeout(() => { try { rmSync(temp, { recursive: true, force: true }); } catch (e) { /* locked */ } }, 500);
}

async function startServer() {
  const server = spawn(PYTHON, ["-B", join(HERE, "music_party_preview_server.py"), String(PORT), join(temp, "state")],
    { stdio: ["ignore", "pipe", "pipe"] });
  procs.push(server);
  let log = "";
  server.stderr.on("data", (d) => { log += d; });
  server.stdout.on("data", (d) => { log += d; });
  const up = await until("server", async () => (await fetch(HOST + "/music.html")).ok, 90000);
  if (!up) throw new Error("preview server did not start:\n" + log);
  return () => log;
}

async function startChrome() {
  const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
    "--autoplay-policy=no-user-gesture-required", "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", "--mute-audio",
    "--remote-debugging-port=0", "--user-data-dir=" + join(temp, "chrome"), "about:blank"],
  { stdio: ["ignore", "ignore", "pipe"] });
  procs.push(chrome);
  const url = await new Promise((resolve, reject) => {
    let text = "";
    chrome.stderr.on("data", (d) => {
      text += d;
      const m = text.match(/DevTools listening on (ws:\S+)/);
      if (m) resolve(m[1]);
    });
    setTimeout(() => reject(new Error("Chrome did not start")), 30000);
  });
  const ws = new WebSocket(url);
  await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
  let id = 0;
  const waiting = new Map();
  const events = [];
  ws.onmessage = (e) => {
    const msg = JSON.parse(e.data);
    if (msg.id) {
      const w = waiting.get(msg.id);
      waiting.delete(msg.id);
      if (msg.error) w.reject(new Error(msg.error.message)); else w.resolve(msg.result);
    } else events.push(msg);
  };
  const send = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
    id += 1;
    waiting.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params, sessionId }));
  });
  return { send, events };
}

async function openPage(browser, url) {
  const { targetId } = await browser.send("Target.createTarget", { url: "about:blank", newWindow: true });
  const { sessionId } = await browser.send("Target.attachToTarget", { targetId, flatten: true });
  const send = (method, params) => browser.send(method, params, sessionId);
  await send("Runtime.enable");
  await send("Page.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 1400, height: 900, deviceScaleFactor: 1, mobile: false });
  const page = {
    sessionId,
    async shot(name, mobile) {
      if (!SHOTS) return;
      if (mobile) await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 780, deviceScaleFactor: 1, mobile: true });
      await sleep(500);
      const { data } = await send("Page.captureScreenshot", { format: "png" });
      writeFileSync(join(SHOTS, name + ".png"), Buffer.from(data, "base64"));
      if (mobile) await send("Emulation.setDeviceMetricsOverride", { width: 1400, height: 900, deviceScaleFactor: 1, mobile: false });
    },
    async run(expression) {
      const r = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true, userGesture: true });
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
      return r.result.value;
    },
    async go(to) {
      await send("Page.navigate", { url: to });
      await sleep(400);
      return until("library", () => page.run("!!document.querySelector('#muMain h1, #muMain .mu-hero')"), 15000);
    },
    async key(key, code) {
      const text = key.length === 1 ? key : undefined;
      await send("Input.dispatchKeyEvent", { type: "keyDown", key, code, text });
      await send("Input.dispatchKeyEvent", { type: "keyUp", key, code });
    },
    state: () => page.run(`(() => {
      const a = document.getElementById('muAudio');
      return { title: document.getElementById('muNowTitle').textContent, t: a.currentTime, paused: a.paused,
        ready: a.readyState, src: a.getAttribute('src') || '', room: document.body.classList.contains('mu-party'),
        view: document.body.classList.contains('mu-party-view'), player: !document.getElementById('muPlayer').hidden };
    })()`),
    toast: () => page.run("document.getElementById('muToast').hidden ? '' : document.getElementById('muToast').textContent"),
    // the "..." menu of a song in the track list: its entries' texts, or run one
    menu: (title, pick) => page.run(`(() => {
      document.body.click();
      const row = [...document.querySelectorAll('.mu-track')].find((r) => r.querySelector('.mu-track-title').textContent === ${JSON.stringify(title)});
      row.querySelector('.mu-track-more').click();
      const items = [...document.querySelectorAll('#muMenu button')];
      const pick = ${JSON.stringify(pick || "")};
      if (pick) { const b = items.find((x) => x.textContent === pick); if (!b) return false; b.click(); return true; }
      const texts = items.map((x) => x.textContent);
      document.body.click();
      return texts;
    })()`),
    dblclick: (title) => page.run(`[...document.querySelectorAll('.mu-track')].find((r) =>
      r.querySelector('.mu-track-title').textContent === ${JSON.stringify(title)}).dispatchEvent(new MouseEvent('dblclick', { bubbles: true }))`),
    queueTitles: () => page.run(`(() => { document.getElementById('muQueue').hidden && document.getElementById('muQueueBtn').click();
      return [...document.querySelectorAll('#muQueueList li')].map((li) => li.querySelector('.mu-track-title')?.textContent || '# ' + li.textContent); })()`),
    seekBar: (permille) => page.run(`(() => { const s = document.getElementById('muSeek'); s.value = ${permille};
      s.dispatchEvent(new Event('input', { bubbles: true })); s.dispatchEvent(new Event('change', { bubbles: true })); })()`),
    click: (selector) => page.run(`(() => { const n = document.querySelector(${JSON.stringify(selector)}); if (!n) return false; n.click(); return true; })()`),
  };
  if (url) await page.go(url);
  return page;
}

// ------------------------------------------------------------------ the check
async function main() {
  const serverLog = await startServer();
  const browser = await startChrome();
  const ann = await openPage(browser, HOST + "/music.html#/library/songs");
  const bob = await openPage(browser, MEMBER + "/music.html#/library/songs");

  const near = async (tolerance = 0.7) => {
    const [a, b] = await Promise.all([ann.state(), bob.state()]);
    return a.title === b.title && a.paused === b.paused && b.ready >= 1 && Math.abs(a.t - b.t) < tolerance;
  };
  const both = async () => ({ ann: await ann.state(), bob: await bob.state() });

  // each has a queue of their own before the room
  await bob.dblclick("Charlie");
  await until("bob plays", async () => !(await bob.state()).paused);
  await sleep(1500);
  await bob.click("#muPlay");
  await sleep(300);
  const bobBefore = await bob.state();
  const bobQueueBefore = await bob.queueTitles();
  await bob.click("#muQueueBtn");
  check("a member's own queue plays before the room", bobBefore.title === "Charlie" && bobBefore.paused && bobQueueBefore.length > 2, bobBefore);

  await ann.dblclick("Alpha");
  await until("ann plays", async () => (await ann.state()).t > 1);
  check("the player has a Listen together button", await ann.click("#muPlayer .mu-party-btn"));
  const started = await until("start", () => ann.run(`(() => { const b = [...document.querySelectorAll('.party-panel button')]
    .find((x) => x.textContent.startsWith('Start a')); if (!b) return false; b.click(); return true; })()`));
  const link = await until("link", () => ann.run("document.querySelector('.party-linkrow input')?.value || ''"));
  check("the host starts a room and gets an invite link", started && /\/party\/[\w-]+$/.test(link), link);
  const hostRoom = await ann.state();
  const hostQueue = await ann.queueTitles();
  check("the room holds the host's song and what was queued after it",
    hostRoom.room && hostRoom.title === "Alpha" && hostQueue.includes("Bravo") && hostQueue.includes("# Up next in the room"), hostQueue);
  await ann.click(".party-panel .party-icon-btn[aria-label='Close the panel']");

  await bob.go(link.replace(HOST, MEMBER));
  const joined = await until("joined", async () => (await bob.state()).room && (await bob.state()).title === "Alpha", 15000);
  check("the invite link joins the member on the music page", joined, await bob.state());
  await bob.run("location.hash = '#/library/songs'");
  await until("rows", () => bob.run("document.querySelectorAll('.mu-track').length > 3"));
  check("member in sync with the host", await until("sync", near, 10000), await both());
  check("the member's transport is marked as not theirs", (await bob.state()).view);
  check("the member's own queue button controls are put away",
    await bob.run("getComputedStyle(document.getElementById('muShuffle')).display === 'none'"));
  await bob.shot("member-panel");
  await ann.run("document.querySelector('#muPlayer .mu-party-btn').click()");
  await ann.shot("host-panel");
  await ann.run("document.querySelector('#muPlayer .mu-party-btn').click()");
  await bob.click(".party-panel .party-icon-btn[aria-label='Close the panel']");
  await bob.click("#muQueueBtn");
  await bob.shot("member-queue");
  await bob.shot("member-mobile", true);
  await bob.click("#muQueueBtn");

  check("the song's ... menu in the player bar offers Listen together too (phones have no player buttons)",
    await bob.run(`(() => { document.getElementById('muNowMore').click();
      const t = [...document.querySelectorAll('#muMenu button')].map((b) => b.textContent); document.body.click(); return t; })()`)
      .then((t) => t.includes("Listen together")));

  // without permissions
  await bob.key(" ", "Space");
  await sleep(900);
  let s = await bob.state();
  check("without control: Space does not pause", !s.paused && (await ann.state()).paused === false, s);
  check("... and says why", /control playback/.test(await bob.toast()), await bob.toast());
  const before = (await bob.state()).t;
  await bob.seekBar(800);
  await sleep(700);
  check("without control: the seek bar does not move the room", (await ann.state()).t < before + 5 && (await bob.state()).t < before + 5, await both());
  await bob.click("#muNext");
  await sleep(600);
  check("without control: Next does nothing", (await ann.state()).title === "Alpha");
  await bob.dblclick("Charlie");
  await sleep(600);
  check("without play-now: a song row does not change what plays", (await ann.state()).title === "Alpha");
  let items = await bob.menu("Charlie");
  check("without permissions: the song menu offers no room or queue actions",
    !items.some((t) => /room|queue|^Play next/i.test(t)), items);
  // the host drives, the member follows
  await ann.click("#muPlay");
  check("host pauses: the member pauses", await until("p", async () => (await bob.state()).paused && (await near()), 6000), await both());
  await ann.seekBar(500);
  check("host seeks: the member follows", await until("seek", async () => (await bob.state()).t > 40 && (await near()), 6000), await both());
  await ann.click("#muPlay");
  check("host plays: the member plays", await until("pl", async () => !(await bob.state()).paused && (await near()), 6000), await both());

  // control allowed
  const perm = async (key) => {
    await ann.run("document.querySelector('.party-panel').hidden && document.querySelector('#muPlayer .mu-party-btn').click()");
    const boxed = await until("perm box", () => ann.click(`.party-panel input[data-perm="${key}"]`), 2500);
    check(`the panel has the host's "${key}" switch`, boxed);
    // without it (a panel fault) the permission is set through the room API, so the page's side is still checked
    if (!boxed) {
      await ann.run(`(async () => {
        const t = sessionStorage.getItem('party:current:music'), key = sessionStorage.getItem('party:' + t);
        const room = (await (await fetch('/api/party/' + t)).json()).room;
        await fetch('/api/party/' + t + '/command', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ key, cmd: 'set_perms', args: { ${key}: true }, expected_version: room.version }) });
      })()`);
    }
    await sleep(500);
  };
  await perm("control");
  check("control allowed: the member's transport is theirs", await until("v", async () => !(await bob.state()).view), await bob.state());
  await bob.key(" ", "Space");
  check("member pauses: the host pauses", await until("mp", async () => (await ann.state()).paused && (await near()), 6000), await both());
  await bob.seekBar(100);
  check("member seeks: the host follows", await until("ms", async () => (await ann.state()).t < 15 && (await near()), 6000), await both());
  await bob.click("#muPlay");
  check("member plays: the host plays", await until("mpl", async () => !(await ann.state()).paused && (await near()), 6000), await both());

  // queue allowed
  await perm("queue");
  items = await until("menu", async () => { const t = await bob.menu("Charlie"); return t.includes("Add to room queue") && t; });
  check("queue allowed: the menu offers Add to room queue, not Play now", items && !items.includes("Play now in room"), items);
  const lengthBefore = (await ann.queueTitles()).length;
  await bob.menu("Charlie", "Add to room queue");
  check("member adds to the room queue: the host sees it",
    await until("q", async () => (await ann.queueTitles()).length === lengthBefore + 1), await ann.queueTitles());
  await bob.menu("Neighbour 03", "Play next in room");
  check("Play next in room puts it at the front",
    await until("qn", async () => { const q = await ann.queueTitles(); return q[q.indexOf("# Up next in the room") + 1] === "Neighbour 03"; }),
    await ann.queueTitles());
  await bob.click("#muNext");
  check("member's Next plays the head of the queue for both",
    await until("nx", async () => (await ann.state()).title === "Neighbour 03" && (await near()), 8000), await both());

  // play now allowed
  await perm("play_now");
  await until("pn", async () => (await bob.menu("Charlie")).includes("Play now in room"));
  await bob.menu("Charlie", "Play now in room");
  check("play-now allowed: Play now in room changes both",
    await until("pnow", async () => (await ann.state()).title === "Charlie" && (await near()), 8000), await both());
  await bob.dblclick("Bravo");
  check("... and so does a double click on a song",
    await until("dbl", async () => (await ann.state()).title === "Bravo" && (await near()), 8000), await both());
  check("Radio stays the host's", await bob.menu("Charlie").then((t) => !t.includes("Start radio")));

  // the end of a song: the server goes on, no client skips by itself
  const queueNow = await ann.queueTitles();
  const head = queueNow[queueNow.indexOf("# Up next in the room") + 1];
  await ann.menu("Short One", "Play now in room");
  await until("short", async () => (await bob.state()).title === "Short One");
  check("at the end of a song the room goes on by one for both",
    await until("adv", async () => (await ann.state()).title === head && (await near()), 20000), { head, ...(await both()) });
  await sleep(1500);
  check("... and stays there (no second skip)", (await ann.state()).title === head && (await bob.state()).title === head, await both());

  // a song from a folder the member cannot see
  await ann.menu("Secret Song", "Play now in room");
  check("a song the member has no folder for plays for them too, by its title",
    await until("sec", async () => { const b = await bob.state(); return b.title === "Secret Song" && !b.paused && /\/api\/party\//.test(b.src) && (await near()); }, 10000),
    await both());

  check("... and its picture is asked of the room", await bob.run(
    String.raw`/\/api\/party\/[^/]+\/cover\?entry=\w+&s=96$/.test(document.getElementById('muNowCover').getAttribute('src') || '')`),
    await bob.run("document.getElementById('muNowCover').getAttribute('src')"));

  // the host's radio
  await ann.menu("Neighbour 00", "Start radio");
  check("the host starts a radio: it plays and fills the room queue",
    await until("radio", async () => (await bob.state()).title === "Neighbour 00" && (await ann.queueTitles()).length > 10, 12000),
    await ann.queueTitles());
  const plays = await (await fetch(HOST + "/__played")).json();
  check("what each heard is in their own listening history",
    plays.some((p) => p.user === "ann" && p.radio) && plays.some((p) => p.user === "bob"), plays.slice(-4));

  // leaving
  await bob.run("document.querySelector('.party-panel').hidden && document.querySelector('#muPlayer .mu-party-btn').click()");
  await until("leave", () => bob.click(".party-panel .party-leave"));
  await sleep(1200);
  s = await bob.state();
  check("leaving brings the member's own queue back, paused where it was",
    !s.room && s.title === "Charlie" && s.paused && Math.abs(s.t - bobBefore.t) < 2, { before: bobBefore, now: s });
  await bob.click(".party-panel .party-icon-btn[aria-label='Close the panel']");
  check("... with the same songs", JSON.stringify(await bob.queueTitles()) === JSON.stringify(bobQueueBefore), await bob.queueTitles());
  check("... and its own controls", await bob.run("getComputedStyle(document.getElementById('muShuffle')).display !== 'none'"));
  check("the host stays in the room", (await ann.state()).room);

  // a reload of the host keeps the room
  await ann.go(HOST + "/music.html#/library/songs");
  check("a reload rejoins the room", await until("re", async () => (await ann.state()).room && (await ann.state()).title !== "", 15000), await ann.state());
  await ann.run("document.querySelector('.party-panel').hidden && document.querySelector('#muPlayer .mu-party-btn').click()");
  await until("end", () => ann.click(".party-panel .party-end"));
  await sleep(300);
  await ann.click(".party-panel .party-end");
  await sleep(1200);
  s = await ann.state();
  check("ending the room brings the host's own queue back", !s.room && s.title === "Alpha" && s.paused, s);

  const errors = browser.events.filter((e) => e.method === "Runtime.exceptionThrown")
    .map((e) => e.params.exceptionDetails.exception?.description || e.params.exceptionDetails.text);
  check("no uncaught errors on either page", !errors.length, errors);
  if (failed && process.env.SERVER_LOG) console.log(serverLog());
}

main().catch((e) => { failed += 1; console.log("FAIL", e.stack || e); }).finally(() => {
  console.log(`${passed} passed, ${failed} failed`);
  cleanup();
  setTimeout(() => process.exit(failed ? 1 : 0), 800);
});
