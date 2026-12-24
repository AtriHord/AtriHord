/* The watch site's own VR viewer: startWatchVr(start, opts), launched from watch.html (watch-entry.js).
 *
 * It shows only the watch library (/api/watch/library), laid out like the 2D watch page (watch-logic.js builds the
 * pages): a hero with the key art and the title's logo, rows of floating tiles (Continue watching, Recently added,
 * Latest episodes, Shows, Movies), the Shows and Movies grids, a show's page (seasons, episodes, movies, extras, the
 * cast on demand) and a movie's page. The tiles stand on a curved wall around the viewer; the wall scrolls, never the
 * viewer. Playing puts the file on the shared stereo screen (stereo-screen.js: the 2D original, or the converted
 * side-by-side version when there is one, with the audio and subtitle tracks) under a film player's dock: Back, -10 s,
 * Play/Pause, +30 s, Next episode, Audio · Subtitles, On the move, Passthrough, Recenter, plus the seek bar and Skip
 * intro / Skip outro from the watch site's detection. The dock hides while the video plays; "On the move" (remembered)
 * makes only a button press bring it back, so moving hands (sport, a train, a plane) leave the picture alone.
 * Passthrough: started as an immersive-ar session where the browser offers one (watch-entry.js checks), the scene's
 * background is opaque (the cameras hidden) or transparent (the room shows around the screen).
 *
 * Reuses the AtriHord VR core: host.js (session, controllers, frame loop), stereo-screen.js, ui.js panels and the
 * dock/track helpers of logic.js. Nothing of the AtriHord VR app (app.js) runs here.
 *
 * Input: trigger = select (on a tile, hero or dock button); thumbstick Y = scroll the wall, X = scroll the row under
 * the ray; A = recenter; B (left hand: d-pad down) = Back. In the player the screen's own mapping applies (trigger
 * anywhere off the dock = play/pause, stick flick = seek 10 s, stick Y = distance) and B = back to the page.
 *
 * Watch together (party-vr.js): when this tab is in a room, the viewer joins it as a member of its own. The player's
 * controls become room commands, picking something plays it for the room, queues it or opens it privately (the room
 * panel's "Picking" button), and the dock gets a "Room" button for the panel. */
import * as THREE from "./vendor/three.module.min.js";
import { createXrHost, createPreviewHost, optionalFeaturesFor, sessionErrorText } from "./host.js";
import { createStereoScreen, MEDIA_TIMEOUT_MS } from "./stereo-screen.js";
import { createPanel, createPanelHit, drawDock, drawSettings, drawScenes, fitText, roundRect, FONT } from "./ui.js";
import { has3d, itemDisplay, dockLayout, hitButton, dockPose, DOCK, tracksRows, applyTracksChoice, tracksOffered } from "./logic.js";
import { settingsLayout, normalizeScene, sceneKey, sameScene, chooseScene, pageAfter, pickerModel, pickerLayout } from "./settings.js";
import * as W from "./watch-logic.js?v=20261202sc";

// Watch together: party-vr.js is imported only when this tab is in a room (runWatchVr). It takes the room client
// from the watch together module (js/modules/party/), which a server without that module does not have - and
// without the module there is no room to be in.
/* The room this tab is in for `unit` (the module's party-ui.js keeps it), or the one handed in. */
function roomToken(unit, given, storage) {
  if (given !== undefined) return given || null;
  try { return (storage || sessionStorage).getItem("party:current:" + unit) || null; } catch (e) { return null; }
}

/* While true, a flat client in this tab leaves its player alone (party.js). */
function holdFlat(on) { globalThis.ATRI_PARTY_VR = !!on; }

export { sessionErrorText };

const R = 2.6;                         // the wall's radius, metres
const ARC_DEG = 110;                   // the part of the wall rows use
const ARC_M = (ARC_DEG * Math.PI / 180) * R;
const PX = 800;                        // tile canvas pixels per metre
const SHAPES = {                       // picture w x h (metres) and the caption under it
  poster: { w: 0.34, h: 0.51, cap: 0.11 },
  wide: { w: 0.62, h: 0.35, cap: 0.11 },
  cast: { w: 0.22, h: 0.3, cap: 0.1 },
};
const GAP = 0.06, ROW_HEAD = 0.13, ROW_GAP = 0.14;
const HERO = { w: 2.5, h: 1.0, px: 900 };
const VIEW_TOP = 1.5, VIEW_BOTTOM = -1.15;   // tiles outside these heights (head frame) are hidden: below, the floor would cut them
const SCROLL_V = 1.6, ROW_V = 2.2;            // stick scroll speeds, m/s
const SEEK = { w: 1.4, h: 0.11, px: 1600 };
const SKIP = { w: 0.42, h: 0.11, px: 1600 };
const TRK = { w: 1.7, h: 0.7, px: 1000 };
const SCN = { w: 1.3, h: 0.9, px: 1000, z: 1.4 };   // the Scenes picker (the AtriHord viewer's panel and catalogue)
const SCENE_KEY = "watch.vr.scene";
const SEATED_EYE = 1.25;                     // a place without a stage stands this far below the eye when the floor is unknown
const STATE_KEY = "watch.vr.state";
const EXPIRED = "Your session expired: take off the headset, reload the watch page and sign in.";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/* ---------------------------------------------------------------- pictures */

// Same-origin pictures for the tile canvases, kept while used (a small LRU).
function createImages(cap = 240) {
  const map = new Map();   // url -> { img, ok, waiters: [] }
  return {
    get(url, onLoad) {
      if (!url) return null;
      let e = map.get(url);
      if (e) { map.delete(url); map.set(url, e); if (e.ok) return e.img; if (onLoad) e.waiters.push(onLoad); return null; }
      const img = new Image();
      e = { img, ok: false, waiters: onLoad ? [onLoad] : [] };
      map.set(url, e);
      img.decoding = "async";
      img.onload = () => { e.ok = true; const w = e.waiters.splice(0); w.forEach((f) => { try { f(img); } catch (x) { /* a gone tile */ } }); };
      img.onerror = () => { e.waiters.length = 0; };
      img.src = url;
      while (map.size > cap) map.delete(map.keys().next().value);
      return null;
    },
    clear() { map.clear(); },
  };
}

function cover(ctx, img, x, y, w, h, alignX = 0.5) {
  const iw = img.naturalWidth || img.width, ih = img.naturalHeight || img.height;
  if (!iw || !ih) return;
  const s = Math.max(w / iw, h / ih), sw = w / s, sh = h / s;
  ctx.drawImage(img, (iw - sw) * alignX, (ih - sh) / 2, sw, sh, x, y, w, h);
}
// top = true: top-left aligned (a page's title logo, with the facts under it); else bottom-left (a logo on a tile).
function contain(ctx, img, x, y, w, h, top = false) {
  const iw = img.naturalWidth || img.width, ih = img.naturalHeight || img.height;
  if (!iw || !ih) return { w: 0, h: 0 };
  const s = Math.min(w / iw, h / ih);
  ctx.drawImage(img, x, top ? y : y + (h - ih * s), iw * s, ih * s);
  return { w: iw * s, h: ih * s };
}
function wrapLines(ctx, text, maxW, maxLines) {
  const words = String(text || "").split(/\s+/).filter(Boolean), out = [];
  let line = "";
  for (const w of words) {
    const t = line ? `${line} ${w}` : w;
    if (ctx.measureText(t).width <= maxW) { line = t; continue; }
    if (line) out.push(line);
    line = w;
    if (out.length === maxLines) break;
  }
  if (line && out.length < maxLines) out.push(line);
  if (out.length === maxLines && words.join(" ").length > out.join(" ").length) out[maxLines - 1] = fitText(ctx, `${out[maxLines - 1]} …`, maxW);
  return out;
}

/* ---------------------------------------------------------------- drawing */

function drawTile(ctx, w, h, card, imgs, redraw) {
  const sh = SHAPES[card.shape] || SHAPES.poster;
  const ph = Math.round(sh.h * PX), r = 18;
  ctx.save();
  roundRect(ctx, 0, 0, w, ph, r);
  ctx.clip();
  ctx.fillStyle = "#24231f";
  ctx.fillRect(0, 0, w, ph);
  const img = card.img ? imgs.get(card.img, redraw) : null;
  const fb = !img && card.fallback ? imgs.get(card.fallback, redraw) : null;
  if (img) cover(ctx, img, 0, 0, w, ph);
  else if (fb) { cover(ctx, fb, 0, 0, w, ph); ctx.fillStyle = "rgba(10,10,9,0.55)"; ctx.fillRect(0, 0, w, ph); }
  if (!img && card.shape !== "cast") {
    ctx.fillStyle = "#ecebe6"; ctx.font = `600 34px ${FONT}`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    wrapLines(ctx, card.title, w - 40, 3).forEach((l, i, a) => ctx.fillText(l, w / 2, ph / 2 + (i - (a.length - 1) / 2) * 42));
  } else if (!img && card.shape === "cast") {
    ctx.fillStyle = "#8d8b83"; ctx.font = `600 90px ${FONT}`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText((card.title || "?").slice(0, 1), w / 2, ph / 2);
  }
  if (card.logo && img) {
    const lg = imgs.get(card.logo, redraw);
    if (lg) contain(ctx, lg, 22, ph - 22 - ph * 0.3, w * 0.5, ph * 0.3);
  }
  if (card.frac > 0) {
    ctx.fillStyle = "rgba(0,0,0,0.6)"; ctx.fillRect(0, ph - 10, w, 10);
    ctx.fillStyle = "#e5a00d"; ctx.fillRect(0, ph - 10, w * card.frac, 10);
  }
  ctx.restore();
  ctx.textBaseline = "middle";
  if (card.badge) {
    ctx.font = `600 24px ${FONT}`;
    const bw = ctx.measureText(card.badge).width + 24;
    ctx.fillStyle = card.badge.startsWith("★") ? "rgba(0,0,0,0.7)" : "#e5a00d";
    roundRect(ctx, 12, 12, bw, 38, 10); ctx.fill();
    ctx.fillStyle = card.badge.startsWith("★") ? "#f3d27a" : "#1b1405"; ctx.textAlign = "left";
    ctx.fillText(card.badge, 24, 32);
  }
  if (card.done) {
    ctx.fillStyle = "rgba(0,0,0,0.65)"; ctx.beginPath(); ctx.arc(w - 34, 34, 22, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = "#e5a00d"; ctx.lineWidth = 5; ctx.beginPath(); ctx.moveTo(w - 45, 34); ctx.lineTo(w - 37, 43); ctx.lineTo(w - 23, 26); ctx.stroke();
  }
  ctx.textAlign = "left";
  ctx.fillStyle = "#ecebe6"; ctx.font = `600 30px ${FONT}`;
  ctx.fillText(fitText(ctx, card.title, w - 8), 4, ph + 30);
  if (card.sub) { ctx.fillStyle = "#a3a199"; ctx.font = `400 25px ${FONT}`; ctx.fillText(fitText(ctx, card.sub, w - 8), 4, ph + 64); }
}

// The hero / a page head: key art on the right, fading into the panel; logo or title, facts, buttons, plot on the left.
// Returns the button rectangles (canvas pixels) for hit tests.
function heroButtons(hero, { detail = false, castOpen = false, canBack = false } = {}) {
  const b = [];
  if (hero.play) b.push({ id: "play", label: hero.resume ? "Resume" : "Play", sub: hero.playSub, primary: true });
  if (!detail) b.push({ id: "more", label: "More" });
  if (detail && hero.hasCast) b.push({ id: "cast", label: castOpen ? "Hide cast" : "Cast" });
  if (detail && canBack) b.push({ id: "back", label: "Back" });
  return b;
}
function drawHero(ctx, w, h, hero, imgs, redraw, { buttons = [], hover = null, kicker = "", chips = [], dots = 0, cur = 0 } = {}) {
  ctx.save();
  roundRect(ctx, 0, 0, w, h, 34);
  ctx.clip();
  ctx.fillStyle = "#131312";
  ctx.fillRect(0, 0, w, h);
  const art = hero.backdrop ? imgs.get(hero.backdrop, redraw) : null;
  const ax = w * 0.3;
  if (art) {
    cover(ctx, art, ax, 0, w - ax, h, 0.65);
    const g = ctx.createLinearGradient(ax, 0, ax + w * 0.3, 0);
    g.addColorStop(0, "rgba(19,19,18,1)"); g.addColorStop(1, "rgba(19,19,18,0)");
    ctx.fillStyle = g; ctx.fillRect(ax, 0, w * 0.3 + 2, h);
    const g2 = ctx.createLinearGradient(0, h * 0.7, 0, h);
    g2.addColorStop(0, "rgba(19,19,18,0)"); g2.addColorStop(1, "rgba(19,19,18,0.9)");
    ctx.fillStyle = g2; ctx.fillRect(ax, h * 0.7, w - ax, h * 0.3);
  }
  const x = 70, colW = w * 0.46;
  let y = 70;
  ctx.textBaseline = "middle"; ctx.textAlign = "left";
  if (kicker) { ctx.fillStyle = "#e5a00d"; ctx.font = `600 30px ${FONT}`; ctx.fillText(kicker.toUpperCase(), x, y); y += 46; }
  const logo = hero.logo ? imgs.get(hero.logo, redraw) : null;
  if (logo) { const d = contain(ctx, logo, x, y, colW * 0.85, h * 0.24, true); y += d.h + 34; } else {
    ctx.fillStyle = "#f4f3ee"; ctx.font = `700 76px ${FONT}`;
    const lines = wrapLines(ctx, hero.title, colW, 2);
    lines.forEach((l) => { ctx.fillText(l, x, y + 38); y += 86; });
    y += 4;
  }
  if (hero.meta) { ctx.fillStyle = "#c9c7bf"; ctx.font = `400 30px ${FONT}`; ctx.fillText(fitText(ctx, hero.meta, colW), x, y + 4); y += 56; }
  // buttons
  const rects = [];
  let bx = x;
  for (const b of buttons) {
    ctx.font = `600 34px ${FONT}`;
    const tw = ctx.measureText(b.label).width;
    ctx.font = `400 26px ${FONT}`;
    const sw = b.sub ? ctx.measureText(b.sub).width + 16 : 0;
    const bw = Math.max(150, tw + sw + (b.primary ? 110 : 60)), bh = 76;
    const on = hover === b.id;
    ctx.fillStyle = b.primary ? (on ? "#ffc23d" : "#e5a00d") : (on ? "rgba(255,255,255,0.32)" : "rgba(255,255,255,0.16)");
    roundRect(ctx, bx, y, bw, bh, 14); ctx.fill();
    let tx = bx + 30;
    if (b.primary) {
      ctx.fillStyle = "#1b1405"; ctx.beginPath(); ctx.moveTo(bx + 30, y + 22); ctx.lineTo(bx + 30, y + 54); ctx.lineTo(bx + 56, y + 38); ctx.closePath(); ctx.fill();
      tx = bx + 74;
    }
    ctx.fillStyle = b.primary ? "#1b1405" : "#f4f3ee"; ctx.font = `600 34px ${FONT}`; ctx.fillText(b.label, tx, y + bh / 2 + 2);
    if (b.sub) { ctx.font = `400 26px ${FONT}`; ctx.fillText(b.sub, tx + tw + 16, y + bh / 2 + 3); }
    rects.push({ id: b.id, x: bx, y, w: bw, h: bh });
    bx += bw + 22;
  }
  y += 76 + 34;
  // season chips (a show's page)
  if (chips.length) {
    let cx = x, cy = y;
    ctx.font = `600 28px ${FONT}`;
    for (const c of chips) {
      const cw = ctx.measureText(c.label).width + 44, ch = 58;
      if (cx + cw > w * 0.62) { cx = x; cy += ch + 14; }
      const on = hover === `season:${c.id}`;
      ctx.fillStyle = c.on ? "#f4f3ee" : (on ? "rgba(255,255,255,0.3)" : "rgba(255,255,255,0.13)");
      roundRect(ctx, cx, cy, cw, ch, 29); ctx.fill();
      ctx.fillStyle = c.on ? "#131312" : "#f4f3ee"; ctx.fillText(c.label, cx + 22, cy + ch / 2 + 1);
      rects.push({ id: `season:${c.id}`, x: cx, y: cy, w: cw, h: ch });
      cx += cw + 14;
    }
    y = cy + 58 + 30;
  }
  if (hero.plot && y < h - 60) {
    ctx.fillStyle = "#d6d4cc"; ctx.font = `400 28px ${FONT}`;
    const n = Math.max(1, Math.min(5, Math.floor((h - 40 - y) / 40)));
    wrapLines(ctx, hero.plot, colW, n).forEach((l) => { ctx.fillText(l, x, y + 14); y += 40; });
  }
  if (dots > 1) {
    for (let i = 0; i < dots; i += 1) {
      ctx.fillStyle = i === cur ? "#f4f3ee" : "rgba(255,255,255,0.35)";
      roundRect(ctx, w - 70 - (dots - i) * 44, h - 46, i === cur ? 34 : 14, 14, 7); ctx.fill();
    }
    for (const [id, x0] of [["prev", w - 150 - dots * 44], ["next", w - 56]]) {
      const on = hover === id;
      ctx.fillStyle = on ? "rgba(255,255,255,0.35)" : "rgba(0,0,0,0.45)";
      ctx.beginPath(); ctx.arc(x0, h - 39, 30, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = "#f4f3ee"; ctx.lineWidth = 5; ctx.beginPath();
      const d = id === "prev" ? 1 : -1;
      ctx.moveTo(x0 + 6 * d, h - 52); ctx.lineTo(x0 - 6 * d, h - 39); ctx.lineTo(x0 + 6 * d, h - 26); ctx.stroke();
      rects.push({ id, x: x0 - 32, y: h - 71, w: 64, h: 64 });
    }
  }
  ctx.restore();
  return rects;
}

function drawHeading(ctx, w, h, text) {
  ctx.textBaseline = "middle"; ctx.textAlign = "left";
  ctx.fillStyle = "#f4f3ee"; ctx.font = `600 ${Math.round(h * 0.62)}px ${FONT}`;
  ctx.fillText(fitText(ctx, text, w - 10), 4, h / 2);
}

function drawSeek(ctx, w, h, { t, dur, hover }) {
  ctx.fillStyle = "rgba(18,20,28,0.88)"; roundRect(ctx, 0, 0, w, h, h / 2); ctx.fill();
  const x0 = 200, x1 = w - 200, y = h / 2;
  ctx.fillStyle = "rgba(255,255,255,0.22)"; roundRect(ctx, x0, y - 8, x1 - x0, 16, 8); ctx.fill();
  const f = dur > 0 ? Math.min(1, Math.max(0, t / dur)) : 0;
  ctx.fillStyle = "#e5a00d"; roundRect(ctx, x0, y - 8, Math.max(16, (x1 - x0) * f), 16, 8); ctx.fill();
  if (hover !== null && hover !== undefined) {
    ctx.fillStyle = "#ffffff"; ctx.beginPath(); ctx.arc(x0 + (x1 - x0) * hover, y, 20, 0, Math.PI * 2); ctx.fill();
  }
  ctx.fillStyle = "#e8eaf2"; ctx.font = `600 52px ${FONT}`; ctx.textBaseline = "middle";
  ctx.textAlign = "center";
  ctx.fillText(W.clockText(t), 100, y + 2);
  ctx.fillText(W.clockText(dur), w - 100, y + 2);
  return { x0, x1 };
}

function drawPill(ctx, w, h, text, hover) {
  ctx.fillStyle = hover ? "rgba(255,255,255,0.98)" : "rgba(240,240,236,0.9)";
  roundRect(ctx, 0, 0, w, h, h / 2); ctx.fill();
  ctx.fillStyle = "#131312"; ctx.font = `600 ${Math.round(h * 0.42)}px ${FONT}`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
  ctx.fillText(text, w / 2, h / 2 + 2);
}

// The Audio and subtitles panel: settingsLayout's rows and Close, with buttons wide enough for "German signs".
function tracksLayout(rows, width, height) {
  const lay = settingsLayout(rows, width, height);
  const pad = 40, labelW = Math.round(width * 0.24), gap = 18;
  for (const row of rows) {
    const bs = lay.filter((b) => b.id.startsWith(`${row.id}:`));
    const bw = Math.min(380, (width - 2 * pad - labelW - gap * (bs.length - 1)) / Math.max(1, bs.length));
    bs.forEach((b, k) => { b.x = pad + labelW + k * (bw + gap); b.w = bw; });
  }
  return lay;
}

/* ---------------------------------------------------------------- the app */

/* startWatchVr(start, opts)
 *   start          { view: "home" | "shows" | "movies" | "show" | "movie" | "play", id?, season? } (else the last place)
 *   opts.preview   a desktop canvas instead of a headset session
 *   opts.ar        start an immersive-ar session (the browser offers one): Passthrough becomes available
 *   opts.onStatus(text), opts.fetch (tests), opts.storage (sessionStorage), opts.prefs (localStorage)
 * Call it from the click handler. Resolves once the session runs, with { ended, end(), go(target), snapshot() }. */
export async function startWatchVr(start, opts = {}) {
  holdFlat(true);                     // the page's own player stays quiet while VR runs (js/party.js)
  try {
    const handle = await runWatchVr(start, opts);
    handle.ended.then(() => holdFlat(false));
    return handle;
  } catch (e) {
    holdFlat(false);
    throw e;
  }
}

async function runWatchVr(start, opts) {
  const preview = !!opts.preview;
  const status = typeof opts.onStatus === "function" ? opts.onStatus : () => {};
  const fetchImpl = opts.fetch || ((...a) => fetch(...a));
  let store = opts.storage, prefs = opts.prefs;
  try { if (!store) store = sessionStorage; if (!prefs) prefs = localStorage; } catch (e) { /* not kept then */ }

  const features = optionalFeaturesFor(typeof location !== "undefined" ? location.search : "");
  let host;
  if (preview) host = createPreviewHost({});
  else if (opts.ar) {
    // An AR session that will not start (a runtime that lists it but fails it) falls back to VR: no passthrough then.
    try { host = await createXrHost({ sessionMode: "immersive-ar", optionalFeatures: features }); } catch (e) {
      console.warn("watch VR: immersive-ar failed, starting VR", e && e.message);
      host = await createXrHost({ sessionMode: "immersive-vr", optionalFeatures: features });
    }
  } else host = await createXrHost({ sessionMode: "immersive-vr", optionalFeatures: features });
  const { renderer, scene, camera } = host;
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  const BG = new THREE.Color(0x0d0d0c);
  scene.background = BG;
  // Passthrough exists when the session blends with the cameras (alpha-blend); "opaque" or a VR session: none.
  const blend = host.session && host.session.environmentBlendMode;
  const canPass = !preview && !!blend && blend !== "opaque";
  let pass = false;
  function setPass(on) {
    pass = !!on && canPass;
    applyLook();
  }
  // What surrounds the viewer: the cameras (Passthrough), a chosen scene, or the plain dark room. In an immersive-ar
  // session three.js clears to transparent whatever scene.background says, so "opaque" there is the shroud: a sphere
  // drawn before everything else, without depth, in the background colour.
  function applyLook() {
    const bg = env && env.background != null ? env.background : 0x0d0d0c;
    BG.setHex(bg);
    scene.background = pass ? null : BG;
    renderer.setClearColor(0x000000, pass ? 0 : 1);
    shroud.material.color.setHex(bg);
    shroud.visible = canPass && !pass;
    room.visible = !pass && !env;
    if (env) env.group.visible = !pass;
  }

  const getJson = async (url) => {
    const res = await fetchImpl(url, { credentials: "same-origin" });
    if (res.status === 401 || res.status === 403) { const e = new Error("expired"); e.expired = true; throw e; }
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return { status: res.status, data: await res.json() };
  };
  const postJson = (url, body) => fetchImpl(url, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
    .then((r) => (r.ok ? r.json() : null)).catch(() => null);

  let ended = false;
  host.ended.then(() => { ended = true; });
  const imgs = createImages();
  const panelHit = createPanelHit();
  const hitOut = { u: 0, v: 0 };

  // ---- the room: a dark floor disc and a faint ring, so the wall has somewhere to stand
  const room = new THREE.Group();
  {
    const floor = new THREE.Mesh(new THREE.CircleGeometry(6, 64), new THREE.MeshBasicMaterial({ color: 0x151513 }));
    floor.rotation.x = -Math.PI / 2; floor.position.y = -1.3;
    const ring = new THREE.Mesh(new THREE.RingGeometry(R + 0.3, R + 0.34, 96), new THREE.MeshBasicMaterial({ color: 0x2a2924 }));
    ring.rotation.x = -Math.PI / 2; ring.position.y = -1.29;
    room.add(floor, ring);
    scene.add(room);
    host.addDisposer(() => room.traverse((o) => { if (o.geometry) o.geometry.dispose(); if (o.material) o.material.dispose(); }));
  }
  const shroud = new THREE.Mesh(new THREE.SphereGeometry(30, 32, 16),
    new THREE.MeshBasicMaterial({ color: 0x0d0d0c, side: THREE.BackSide, depthTest: false, depthWrite: false }));
  shroud.renderOrder = -1000;
  shroud.frustumCulled = false;
  shroud.visible = false;
  scene.add(shroud);
  host.addDisposer(() => { shroud.geometry.dispose(); shroud.material.dispose(); });

  // ---- the scenes of the AtriHord viewer (settings.js catalogue, environments.js builds them, loaded on demand).
  // The choice is kept for this site in localStorage. The screen keeps floating where it is; a place with a stage is
  // set so its stage centre is at eye height (its big screen straight ahead), the others stand on the floor.
  let sceneChoice = normalizeScene(null);
  try { sceneChoice = normalizeScene(JSON.parse((prefs && prefs.getItem(SCENE_KEY)) || "null")); } catch (e) { /* plain */ }
  let env = null, envModule = null, envWanted = "", envGone = false;
  const envPose = { x: 0, y: 1.6, z: 0, yaw: 0 };
  function placeEnv() {
    if (!env) return;
    const c = env.stage && env.stage.centre;
    const fy = typeof host.floorY === "function" ? host.floorY() : null;
    const y = c && Number.isFinite(c.y) ? envPose.y - c.y
      : (typeof fy === "number" && Number.isFinite(fy) ? fy : envPose.y - SEATED_EYE);
    // the X-held tilt pitches the place about the recenter point too, like the page
    env.group.rotation.order = "YXZ";
    env.group.rotation.set(tilt, envPose.yaw, 0);
    env.group.position.set(0, y - envPose.y, 0).applyEuler(env.group.rotation);
    env.group.position.x += envPose.x; env.group.position.y += envPose.y; env.group.position.z += envPose.z;
  }
  const dropEnv = () => { if (env) { scene.remove(env.group); env.dispose(); env = null; } };
  function setEnv(sc) {
    const key = sceneKey(sc);
    envWanted = key;
    if (env && env.key === key) return;
    if (sc.env === "plain") { dropEnv(); applyLook(); return; }
    if (!envModule) envModule = import("./environments.js").catch((e) => { console.error("VR background:", e && e.message ? e.message : e); return null; });
    envModule.then((m) => {
      if (!m) { if (envWanted === key) { dropEnv(); applyLook(); } return; }
      setTimeout(() => {
        if (envGone || envWanted !== key || (env && env.key === key)) return;
        let next = null;
        try { next = m.createEnvironment(sc.env, { place: sc.place, variant: sc.variant }); } catch (e) { console.error("VR background:", e && e.message ? e.message : e); }
        dropEnv();
        env = next;
        if (env) { env.key = key; placeEnv(); scene.add(env.group); }
        applyLook();
      }, 0);
    });
  }
  host.addDisposer(() => { envGone = true; dropEnv(); });

  // ---- the frame everything stands in (recentered on the head)
  const frame = new THREE.Group();
  frame.rotation.order = "YXZ";              // the X-held tilt pitches about the yawed frame's horizontal axis
  scene.add(frame);
  const wall = new THREE.Group();            // the page: hero + rows, scrolled by wall.position.y
  frame.add(wall);
  // ---- tilt (X held, as in the AtriHord viewer): the page, the dock and the screen pitch up and down with the head,
  // about the recenter point, so lying back the picture stays in front of the face. Recenter levels it again.
  const TILT_MAX = 1.4;                      // rad, about 80 degrees either way
  let tilt = 0, tiltGrab = null;             // tiltGrab: { head0, tilt0 } while X is held
  const headPitch = () => {
    const f = host.head().fwd, l = Math.hypot(f.x, f.y, f.z) || 1;
    return Math.asin(Math.max(-1, Math.min(1, f.y / l)));
  };
  function poseScreen() {
    if (!screen || !screen.setPose) return;
    const yaw = Number.isFinite(screen.yaw) ? screen.yaw : frame.rotation.y;
    screen.setPose({ x: frame.position.x, y: frame.position.y, z: frame.position.z, yaw, pitch: tilt });
  }
  function updateTilt(held) {
    if (!held) { tiltGrab = null; return; }
    if (!tiltGrab) { tiltGrab = { head0: headPitch(), tilt0: tilt }; return; }
    const t = Math.max(-TILT_MAX, Math.min(TILT_MAX, tiltGrab.tilt0 + headPitch() - tiltGrab.head0));
    if (t === tilt) return;
    tilt = t;
    frame.rotation.set(tilt, frame.rotation.y, 0);
    placeEnv();
    poseScreen();
  }
  function recenter() {
    const hd = host.head();
    const fx = hd.fwd.x, fz = hd.fwd.z, len = Math.hypot(fx, fz);
    const yaw = len < 1e-3 ? frame.rotation.y : Math.atan2(-fx / len, -fz / len);
    frame.position.set(hd.pos.x, hd.pos.y, hd.pos.z);
    tilt = 0; tiltGrab = null;
    frame.rotation.set(0, yaw, 0);
    room.position.set(hd.pos.x, hd.pos.y, hd.pos.z);
    shroud.position.set(hd.pos.x, hd.pos.y, hd.pos.z);
    envPose.x = hd.pos.x; envPose.y = hd.pos.y; envPose.z = hd.pos.z; envPose.yaw = yaw;
    placeEnv();
    if (screen) screen.recenter(hd.pos, hd.fwd);
  }

  // ---- the dock (browse and player share the panel)
  const dock = createPanel({ widthM: DOCK.width, heightM: DOCK.height, pxPerM: DOCK.px });
  const dp = dockPose();
  dock.mesh.position.set(dp.x, dp.y, dp.z);
  dock.mesh.rotation.x = dp.tiltX;
  frame.add(dock.mesh);
  host.addDisposer(() => dock.dispose());
  let dockLay = [], dockHover = null, message = "";

  // ---- the player's extra panels
  const seek = createPanel({ widthM: SEEK.w, heightM: SEEK.h, pxPerM: SEEK.px });
  const a2 = (DOCK.dropDeg - 9) * Math.PI / 180;
  seek.mesh.position.set(0, -DOCK.radius * Math.sin(a2), -DOCK.radius * Math.cos(a2));
  seek.mesh.rotation.x = -a2;
  frame.add(seek.mesh);
  const skip = createPanel({ widthM: SKIP.w, heightM: SKIP.h, pxPerM: SKIP.px });
  const a3 = (DOCK.dropDeg - 16) * Math.PI / 180;
  skip.mesh.position.set(0.48, -DOCK.radius * Math.sin(a3), -DOCK.radius * Math.cos(a3));
  skip.mesh.rotation.x = -a3;
  frame.add(skip.mesh);
  const trk = createPanel({ widthM: TRK.w, heightM: TRK.h, pxPerM: TRK.px });
  trk.mesh.position.set(0, -0.15, -1.15);
  trk.mesh.rotation.x = -0.15;
  frame.add(trk.mesh);
  host.addDisposer(() => { seek.dispose(); skip.dispose(); trk.dispose(); });
  seek.mesh.visible = skip.mesh.visible = trk.mesh.visible = false;

  // ---- the Scenes picker (dock: Scenes): page "env" = one card per background, "place" = its places with the
  // variants as chips. A choice applies at once and is remembered. In the player it comes in front of the screen.
  const scn = createPanel({ widthM: SCN.w, heightM: SCN.h, pxPerM: SCN.px, opacity: 1 });
  scn.mesh.visible = false;
  frame.add(scn.mesh);
  host.addDisposer(() => scn.dispose());
  let scenesOpen = false, scenesPage = "env", scenesHover = null, scenesLay = [], scenesScale = 1;
  const sceneImages = new Map();
  const sceneImage = (name) => {
    let e = sceneImages.get(name);
    if (!e) {
      e = { img: new Image(), ok: false };
      e.img.onload = () => { e.ok = true; if (scenesOpen) drawScenesNow(scenesHover); };
      e.img.src = new URL(`./${name}`, import.meta.url).href;
      sceneImages.set(name, e);
    }
    return e.ok ? e.img : null;
  };
  function drawScenesNow(hover) {
    scenesHover = hover;
    const model = pickerModel(sceneChoice, scenesPage);
    const lay = pickerLayout(model, scn.w, scn.h);
    scenesLay = lay.buttons;
    scn.redraw((c, w, h) => drawScenes(c, w, h, { lay, title: model.title, hover, image: sceneImage }));
  }
  function openScenes() {
    const d = playing && screen ? Math.max(0.55, Math.min(SCN.z, (screen.dist || SCN.z) - 0.25)) : SCN.z;
    scenesScale = d / SCN.z;
    scn.mesh.scale.setScalar(scenesScale);
    scn.mesh.position.set(0, 0.05 * scenesScale, -d);
    scenesOpen = true; scenesPage = "env";
    scn.mesh.visible = true;
    drawScenesNow(null);
  }
  function closeScenes() { scenesOpen = false; scn.mesh.visible = false; }
  function doScene(id) {
    if (id === "close") { closeScenes(); return; }
    const next = chooseScene(sceneChoice, id);
    scenesPage = pageAfter(scenesPage, id, next);
    if (!sameScene(next, sceneChoice)) {
      sceneChoice = next;
      try { if (prefs) prefs.setItem(SCENE_KEY, JSON.stringify(sceneChoice)); } catch (e) { /* not kept */ }
      setEnv(sceneChoice);
    }
    drawScenesNow(scenesHover);
  }

  // ---- rays
  const rays = [0, 1].map(() => {
    const g = new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(), new THREE.Vector3(0, 0, -1)]);
    const line = new THREE.Line(g, new THREE.LineBasicMaterial({ color: 0xe5a00d, transparent: true, opacity: 0.8 }));
    const dot = new THREE.Mesh(new THREE.SphereGeometry(0.008, 10, 8), new THREE.MeshBasicMaterial({ color: 0xffffff }));
    line.visible = dot.visible = false;
    scene.add(line, dot);
    host.addDisposer(() => { g.dispose(); line.material.dispose(); dot.geometry.dispose(); dot.material.dispose(); scene.remove(line, dot); });
    return { line, dot };
  });

  // ================================================================ the library and the pages
  let lib = null, libError = "";
  async function loadLibrary() {
    for (let i = 0; i < 30 && !ended; i += 1) {
      try {
        const { status: st, data } = await getJson("/api/watch/library");
        if (st === 200 && data && data.items) { lib = data; libError = ""; return lib; }
        libError = "Reading the folders for the first time…";
      } catch (e) {
        libError = e && e.expired ? EXPIRED : "The library could not be read.";
        if (e && e.expired) return null;
      }
      drawDockNow();
      await sleep(Math.min(4000, 800 + i * 400));
    }
    return lib;
  }

  // The page on the wall: { hero panel, rows of tiles }. Rebuilt on every navigation; tiles are disposed with it.
  const page = { target: null, hero: null, heroRects: [], heroIdx: 0, heroTimer: 0, rows: [], height: 0, scroll: 0, castOpen: false, data: null };
  const history = [];
  const tiles = [];          // every tile mesh on the page: { panel, card, row, x, w, h, y }

  function clearPage() {
    for (const t of tiles) t.panel.dispose();
    tiles.length = 0;
    for (const r of page.rows) if (r.head) r.head.dispose();
    page.rows = [];
    if (page.hero) { page.hero.dispose(); page.hero = null; }
    page.heroRects = [];
  }

  function makeTile(card, row) {
    const sh = SHAPES[card.shape] || SHAPES.poster;
    const panel = createPanel({ widthM: sh.w, heightM: sh.h + sh.cap, pxPerM: PX });
    const t = { panel, card, row, w: sh.w, h: sh.h + sh.cap, x: 0, y: 0, hover: 0, lift: 0, drawn: false };
    t.draw = () => { if (!panel.mesh.parent && !t.drawn) return; panel.redraw((ctx, w, h) => drawTile(ctx, w, h, card, imgs, t.draw)); };
    return t;
  }

  function heroData() {
    if (!page.data) return null;
    if (page.data.hero) return page.data.hero[page.heroIdx] || null;
    return page.data.head || null;
  }
  function drawHeroNow(hover) {
    const hd = heroData();
    if (!page.hero || !hd) return;
    const detail = !page.data.hero;
    const buttons = heroButtons(hd, { detail, castOpen: page.castOpen, canBack: history.length > 0 });
    page.hero.redraw((ctx, w, h) => {
      page.heroRects = drawHero(ctx, w, h, hd, imgs, () => drawHeroNow(page.heroHover), {
        buttons, hover, kicker: hd.kind === "show" ? "Series" : "Movie", chips: detail ? page.data.seasons : [],
        dots: detail ? 0 : page.data.hero.length, cur: page.heroIdx,
      });
    });
    page.heroHover = hover;
  }

  function layoutPage() {
    // Top to bottom in wall coordinates (y down from 0): the hero, then each row's heading and tiles.
    let y = 0;
    if (page.hero) {
      page.hero.mesh.position.set(0, -HERO.h / 2, -R + 0.25);
      y = HERO.h + 0.16;
    }
    for (const r of page.rows) {
      if (r.head) { r.head.mesh.position.set(0, 0, 0); r.headY = y; y += ROW_HEAD; }
      const th = Math.max(...r.tiles.map((t) => t.h), 0);
      r.y = y + th / 2;
      // x along the arc, from its left end; wrap rows are centred
      let x = 0;
      for (const t of r.tiles) { t.x = x + t.w / 2; x += t.w + GAP; }
      r.len = Math.max(0, x - GAP);
      r.max = Math.max(0, r.len - ARC_M);
      r.left = r.wrap || r.len <= ARC_M ? -r.len / 2 : -ARC_M / 2;
      y += th + ROW_GAP;
    }
    page.height = y;
  }

  // Puts every tile at its place on the cylinder for the current scroll; hides what is out of view.
  function placeTiles() {
    const sy = page.scroll;
    wall.position.y = 0;
    const topY = 0.75;                       // the wall's top edge, head frame, at scroll 0
    if (page.hero) {
      const cy = topY - HERO.h / 2 + sy;
      page.hero.mesh.position.set(0, cy, -R + 0.25);
      page.hero.mesh.visible = cy - HERO.h / 2 < VIEW_TOP && cy + HERO.h / 2 > VIEW_BOTTOM;
    }
    for (const r of page.rows) {
      const ry = topY - r.y + sy;
      if (r.head) {
        const hy = topY - r.headY - ROW_HEAD / 2 + sy;
        const ang = (r.left + r.head.wM / 2) / R;
        r.head.mesh.position.set(Math.sin(ang) * (R - 0.02), hy, -Math.cos(ang) * (R - 0.02));
        r.head.mesh.rotation.set(0, -ang, 0);
        r.head.mesh.visible = hy < VIEW_TOP && hy > VIEW_BOTTOM;
      }
      for (const t of r.tiles) {
        const xm = r.left + t.x - (r.offset || 0);
        const inArc = Math.abs(xm) <= ARC_M / 2 + t.w * 0.25;
        const vis = inArc && ry - t.h / 2 < VIEW_TOP && ry + t.h / 2 > VIEW_BOTTOM;
        if (vis && !t.drawn) { t.drawn = true; t.draw(); }
        t.panel.mesh.visible = vis;
        if (!vis) continue;
        const ang = xm / R, rr = R - t.lift;
        t.panel.mesh.position.set(Math.sin(ang) * rr, ry + t.lift * 0.3, -Math.cos(ang) * rr);
        t.panel.mesh.rotation.set(0, -ang, 0);
        const s = 1 + t.lift * 0.9;
        t.panel.mesh.scale.set(s, s, 1);
      }
    }
  }

  function buildPage(target) {
    clearPage();
    page.target = target;
    page.scroll = target.scroll || 0;
    page.heroIdx = 0; page.heroTimer = 0;
    message = "";
    let data = null;
    if (!lib) data = { rows: [] };
    else if (target.view === "show") data = W.showPage(lib, target.id, target.season);
    else if (target.view === "movie") data = W.moviePage(lib, target.id);
    else if (target.view === "shows" || target.view === "movies") data = W.gridPage(lib, target.view, Math.max(4, Math.floor(ARC_M / (SHAPES.poster.w + GAP))));
    else data = W.homePage(lib);
    if (!data) { data = { rows: [] }; message = "Not in the library any more."; }
    if (data.empty) message = "The library is empty: choose its folders in the watch site's settings.";
    page.data = data;
    const rows = data.rows.slice();
    if (data.head && page.castOpen && data.obj && data.obj.cast && data.obj.cast.length) rows.unshift({ title: "Cast", cards: W.castCards(data.obj) });
    if ((data.hero && data.hero.length) || data.head) {
      page.hero = createPanel({ widthM: HERO.w, heightM: HERO.h, pxPerM: HERO.px });
      wall.add(page.hero.mesh);
      drawHeroNow(null);
    }
    for (const rd of rows) {
      const r = { title: rd.title, wrap: !!rd.wrap, tiles: [], offset: 0, head: null };
      if (rd.title) {
        const wM = 1.6;
        r.head = createPanel({ widthM: wM, heightM: ROW_HEAD, pxPerM: 900 });
        r.head.wM = wM;
        r.head.redraw((ctx, w, h) => drawHeading(ctx, w, h, rd.title));
        wall.add(r.head.mesh);
      }
      for (const c of rd.cards) {
        const t = makeTile(c, r);
        r.tiles.push(t);
        tiles.push(t);
        wall.add(t.panel.mesh);
      }
      page.rows.push(r);
    }
    layoutPage();
    page.scroll = Math.min(page.scroll, maxScroll());
    placeTiles();
    saveState();
    drawDockNow();
  }
  const maxScroll = () => Math.max(0, page.height - 1.6);

  function go(target, { push = true } = {}) {
    if (!target) return;
    if (target.view === "play") { choose(target.id); return; }
    if (push && page.target) history.push({ ...page.target, scroll: page.scroll });
    if (target.view !== (page.target && page.target.view) || target.id !== (page.target && page.target.id)) page.castOpen = false;
    buildPage(target);
  }
  function back() {
    if (playing) { leavePlayer(); return; }
    const prev = history.pop();
    if (prev) buildPage(prev);
  }

  function saveState() {
    if (!store || !page.target) return;
    try { store.setItem(STATE_KEY, JSON.stringify({ target: { view: page.target.view, id: page.target.id, season: page.target.season }, at: Date.now() })); } catch (e) { /* not kept */ }
  }

  // ================================================================ the player
  let screen = null, playing = null, swapSeq = 0, starting = false;
  let party = null, partyHover = null;
  let onTheMove = W.loadOnTheMove(prefs);
  const dockTimer = W.createDockTimer();
  let tracksOpen = false, trkLay = [], trkHover = null, seekHover = null, seekRect = { x0: 0, x1: 1 }, skipHover = false;
  let saveTimer = 0, endTimer = -1;

  async function fetchStatus(it) {
    if (!has3d()) return { state: "none" };
    try {
      const { data } = await getJson(`/api/media/3d/status?${new URLSearchParams({ root: it.root || "", path: it.path })}`);
      return data && typeof data === "object" ? data : { state: "none" };
    } catch (e) { return { state: "none" }; }
  }

  function saveProgress(final = false) {
    if (!playing || playing.own || !screen || !screen.video) return;
    const v = screen.video, dur = v.duration;
    if (!(v.currentTime > 0) || !isFinite(dur)) return;
    const body = { id: playing.item.id, pos: v.currentTime, dur };
    lib.progress = Object.assign({}, lib.progress, { [body.id]: { pos: body.pos, dur, at: Date.now() / 1000, done: dur - body.pos < 60 } });
    if (final && navigator.sendBeacon) navigator.sendBeacon("/api/watch/progress", new Blob([JSON.stringify(body)], { type: "application/json" }));
    else postJson("/api/watch/progress", body);
  }

  // Something was picked: in a room it plays there, joins its queue, or (picked privately) plays only here.
  function choose(id) {
    const it = lib && lib.items[id];
    if (it && party && party.pick(roomRef(it), { pos: W.startAt(lib, id) })) return;
    play(id);
  }
  function roomRef(it) {
    const pt = W.playerTitle(lib, it);
    return { root: it.root, path: it.path, title: it.kind === "episode" && pt.sub ? `${pt.title} · ${pt.sub}` : pt.title };
  }
  const inRoomPlayer = () => !!(playing && playing.room && party && party.following);

  // roomItem { entry, url, visible }: what a watch-together room has on (no resume point of its own, no end
  // countdown: the server moves the room on). visible false: a folder this viewer cannot see, only the room's URL.
  async function play(id, roomItem) {
    const own = roomItem && !(lib && lib.items[id]);
    const it = own ? { id: `room:${roomItem.entry.entry_id}`, root: "", path: "", title: roomItem.entry.title, kind: "movie" } : lib && lib.items[id];
    if (!it) { message = "Not in the library any more."; drawDockNow(); return false; }
    const my = ++swapSeq;
    if (!playing && !starting && page.target) history.push({ ...page.target, scroll: page.scroll });
    starting = true;
    if (screen && playing) saveProgress();
    message = "Loading…";
    drawDockNow();
    const st = own ? null : await fetchStatus(it);
    if (ended || my !== swapSeq) return false;
    const d = own ? { mode: "mono", kind: "video", url: roomItem.url, eyeW: 0, eyeH: 0, key: it.id, name: it.title, turn: roomItem.entry.rotate || 0 }
      : itemDisplay({ root: it.root, path: it.path, kind: "video", name: W.itemTitle(it), status: st });
    const fresh = createStereoScreen({ renderer, item: d, onStatus: status, dist: screen ? screen.dist : undefined });
    const timeout = sleep(opts.mediaTimeoutMs || MEDIA_TIMEOUT_MS).then(() => "timeout");
    const got = await Promise.race([fresh.ready.then(() => "ready"), timeout, host.ended.then(() => "ended")]);
    if (got === "ended" || ended || my !== swapSeq) { fresh.dispose(); return false; }
    starting = false;
    if (got === "timeout" || fresh.failed) {
      message = got === "timeout" ? "The video did not load within 20 s." : fresh.failed;
      fresh.dispose();
      if (!playing) history.pop();       // still on the page it was started from
      drawDockNow(); return false;
    }
    const old = screen;
    try {
      screen = fresh;
      if (old) fresh.setPose({ x: old.group.position.x, y: old.group.position.y, z: old.group.position.z, yaw: old.yaw });
      else fresh.recenter(frame.position, new THREE.Vector3(0, 0, -1).applyAxisAngle(new THREE.Vector3(0, 1, 0), frame.rotation.y));
      if (tilt) poseScreen();
      fresh.onTracks = () => { if (screen === fresh) { drawDockNow(); if (tracksOpen) drawTracksNow(); } };
      scene.add(fresh.group);
    } finally { if (old && old !== screen) old.dispose(); }
    if (fresh.video) fresh.video.loop = false;      // the screen loops gallery clips; an episode ends (and the next follows)
    fresh.transport = (a) => !!party && party.transport(a);
    const at = roomItem ? 0 : W.startAt(lib, id);
    if (fresh.video && at > 0) { try { fresh.video.currentTime = at; } catch (e) { /* not seekable yet */ } }
    fresh.mount();
    playing = { item: it, next: roomItem ? null : W.nextOf(lib, it), spans: null, skipTries: 0, room: !!roomItem, own: !!own };
    message = "";
    endTimer = -1;
    wall.visible = false;
    room.visible = !pass;
    if (!own) loadSkip(playing);
    dockTimer.wake();
    if (fresh.video) {
      fresh.video.addEventListener("pause", () => { if (screen === fresh) saveProgress(); });
      fresh.video.addEventListener("ended", () => { if (screen === fresh) { saveProgress(); if (playing && playing.next) endTimer = 10; dockTimer.wake(); drawDockNow(); } });
    }
    drawDockNow();
    return true;
  }

  async function loadSkip(p) {
    try {
      const { data } = await getJson(`/api/watch/skip?id=${encodeURIComponent(p.item.id)}`);
      if (playing !== p) return;
      p.spans = data;
      if (data && data.state === "pending" && p.skipTries++ < 20) setTimeout(() => { if (playing === p) loadSkip(p); }, 30000);
    } catch (e) { /* no skip button then */ }
  }

  // keepFollowing: the room took the item away itself (nothing on), the viewer did not browse off.
  function leavePlayer(keepFollowing) {
    saveProgress(true);
    if (playing && playing.room && !keepFollowing && party) party.leaveView();
    swapSeq += 1;
    starting = false;
    if (screen) { screen.dispose(); screen = null; }
    playing = null; tracksOpen = false; endTimer = -1;
    seek.mesh.visible = skip.mesh.visible = trk.mesh.visible = false;
    wall.visible = true;
    const prev = history.pop() || { view: "home" };
    buildPage(prev);              // progress changed: the page shows it
  }

  function playNext() {
    if (inRoomPlayer()) { party.transport({ type: "next" }); return; }
    if (!playing || !playing.next) return;
    const v = screen && screen.video;
    if (v && isFinite(v.duration)) {
      postJson("/api/watch/progress", { id: playing.item.id, pos: v.duration, dur: v.duration, done: true });
      lib.progress = Object.assign({}, lib.progress, { [playing.item.id]: { pos: v.duration, dur: v.duration, at: Date.now() / 1000, done: true } });
    }
    choose(playing.next);         // the page to return to stays the one the first episode was started from
  }

  function seekTo(t) {
    const v = screen && screen.video;
    if (!v || (party && party.transport({ type: "seek", pos: t }))) return;
    v.currentTime = t;
  }
  function seekBy(sec) {
    const v = screen && screen.video;
    if (!v) return;
    seekTo(Math.max(0, Math.min((v.duration || 0) - 0.5, v.currentTime + sec)));
  }
  function doSkip() {
    if (!playing || !playing.spans || !screen || !screen.video) return;
    const m = W.skipMode(playing.spans, screen.video.currentTime);
    if (m === "intro") seekTo(playing.spans.intro[1]);
    else if (m === "outro") { if (playing.next || (inRoomPlayer() && party.party.room.queue.length)) playNext(); else seekTo(playing.spans.outro[1]); }
  }

  // ---- drawing the dock and the player's panels
  function drawDockNow() {
    let title, sub, buttons;
    if (playing) {
      const pt = W.playerTitle(lib, playing.item);
      title = pt.title; sub = endTimer >= 0 ? `Next episode in ${Math.ceil(endTimer)} s` : pt.sub;
      const queued = inRoomPlayer() && party.party.room.queue.length > 0;
      if (inRoomPlayer()) sub = `Watching together${sub ? ` · ${sub}` : ""}`;
      buttons = W.playerButtons({ paused: !!(screen && screen.video && screen.video.paused), next: !!playing.next || queued,
        tracks: tracksOffered(screen && screen.tracks), onTheMove, passthrough: canPass ? pass : null });
      if (queued) buttons = buttons.map((b) => (b.id === "next" ? { id: "next", label: "Next in queue" } : b));
    } else {
      const t = page.target || { view: "home" };
      title = t.view === "show" || t.view === "movie" ? (page.data && page.data.head ? page.data.head.title : "Watch")
        : t.view === "shows" ? "Shows" : t.view === "movies" ? "Movies" : "Watch";
      sub = libError || (t.view === "shows" || t.view === "movies" ? `${page.data && page.data.count || 0} titles`
        : t.view === "show" ? "Series" : t.view === "movie" ? "Movie" : "Home");
      buttons = W.browseButtons({ canBack: history.length > 0, passthrough: canPass ? pass : null });
    }
    const roomLabel = party && party.dockLabel();
    if (roomLabel) buttons = buttons.concat({ id: "room", label: roomLabel });
    dockLay = dockLayout(buttons, dock.w, dock.h, { maxButtonWidth: 300, gap: 14 });
    dock.redraw((ctx, w, h) => drawDock(ctx, w, h, { layout: dockLay, title, subtitle: sub, hover: dockHover, message }));
  }
  function drawTracksNow() {
    const rows = tracksRows(screen && screen.tracks);
    trkLay = tracksLayout(rows, trk.w, trk.h);
    trk.redraw((ctx, w, h) => drawSettings(ctx, w, h, { layout: trkLay, rows, hover: trkHover, title: "Audio and subtitles" }));
  }
  let seekDrawn = -1;
  function drawSeekNow(force) {
    const v = screen && screen.video;
    if (!v) return;
    const key = Math.floor(v.currentTime) * 1000 + (seekHover === null ? -1 : Math.round(seekHover * 200));
    if (!force && key === seekDrawn) return;
    seekDrawn = key;
    seek.redraw((ctx, w, h) => { seekRect = drawSeek(ctx, w, h, { t: v.currentTime, dur: v.duration || 0, hover: seekHover }); });
  }
  let skipShown = "";
  function drawSkipNow(mode) {
    skipShown = mode;
    skip.redraw((ctx, w, h) => drawPill(ctx, w, h, mode === "intro" ? "Skip intro" : (playing && playing.next ? "Next episode" : "Skip outro"), skipHover));
  }

  // ---- what the dock's buttons do
  function dockAction(id) {
    switch (id) {
      case "back": back(); break;
      case "home": history.length = 0; go({ view: "home" }, { push: false }); break;
      case "shows": go({ view: "shows" }); break;
      case "movies": go({ view: "movies" }); break;
      case "recenter": recenter(); break;
      case "exit": host.end(); break;
      case "pass": setPass(!pass); drawDockNow(); break;
      case "scenes": if (scenesOpen) closeScenes(); else openScenes(); break;
      case "rew": seekBy(-W.SEEK_BACK_S); break;
      case "fwd": seekBy(W.SEEK_FWD_S); break;
      case "toggle":
        if (screen && screen.video && !(party && party.transport({ type: "toggle" }))) { if (screen.video.paused) screen.play(); else screen.video.pause(); }
        drawDockNow(); break;
      case "room": if (party) party.toggle(); break;
      case "next": playNext(); break;
      case "tracks": tracksOpen = !tracksOpen; trk.mesh.visible = tracksOpen; if (tracksOpen) drawTracksNow(); break;
      case "move": onTheMove = !onTheMove; W.saveOnTheMove(prefs, onTheMove); drawDockNow(); break;
      default: break;
    }
  }
  function heroAction(id) {
    const hd = heroData();
    if (!hd) return;
    if (id === "play" && hd.play) choose(hd.play);
    else if (id === "more") go({ view: hd.kind, id: hd.id });
    else if (id === "cast") { page.castOpen = !page.castOpen; const keep = page.scroll; buildPage({ ...page.target, scroll: keep }); }
    else if (id === "back") back();
    else if (id === "prev" || id === "next") { const n = page.data.hero.length; page.heroIdx = (page.heroIdx + (id === "next" ? 1 : -1) + n) % n; page.heroTimer = 0; drawHeroNow(id); }
    else if (id.startsWith("season:")) go({ view: "show", id: page.target.id, season: id.slice(7) }, { push: false });
  }

  // ================================================================ the frame loop
  const prevButtons = new Map();     // hand id -> buttons pressed last frame
  const anchors = new Map();         // hand id -> { pos, t } for "a controller moved"
  let hoverTile = null;
  const tmpV = new THREE.Vector3();

  function hits(hand) {
    // Nearest of: dock, player panels, hero, tiles. -> { kind, id?, tile?, u, v, t }
    let best = null;
    const test = (mesh, w, h, kind, extra) => {
      if (!mesh.visible || !mesh.parent) return;
      mesh.updateWorldMatrix(true, false);
      const t = panelHit(mesh, w, h, hand.origin, hand.dir, hitOut);
      if (t > 0 && (!best || t < best.t)) best = { kind, u: hitOut.u, v: hitOut.v, t, ...extra };
    };
    if (dock.mesh.visible) test(dock.mesh, DOCK.width, DOCK.height, "dock");
    if (scenesOpen) test(scn.mesh, SCN.w * scenesScale, SCN.h * scenesScale, "scenes");
    const ph = party && party.aim(hand);
    if (ph && (!best || ph.t < best.t)) best = { kind: "party", id: ph.id, t: ph.t };
    if (playing) {
      test(seek.mesh, SEEK.w, SEEK.h, "seek");
      test(skip.mesh, SKIP.w, SKIP.h, "skip");
      test(trk.mesh, TRK.w, TRK.h, "tracks");
      return best;
    }
    if (page.hero) test(page.hero.mesh, HERO.w, HERO.h, "hero");
    for (const t of tiles) test(t.panel.mesh, t.w, t.h, "tile", { tile: t });
    return best;
  }

  // The picker button under a hit (redrawing the hover), or null.
  function scenesHit(hit) {
    const id = scenesOpen && hit && hit.kind === "scenes" ? hitButton(scenesLay, hit.u * scn.w, hit.v * scn.h) : null;
    if (scenesOpen && id !== scenesHover) drawScenesNow(id);
    return id;
  }

  // The room panel's button under a hit (and its hover), or "".
  function partyAim(hit) {
    const id = hit && hit.kind === "party" ? hit.id : null;
    partyHover = id;
    if (party) party.hover(id);
    return id || "";
  }

  host.run((dt) => {
    if (ended) return;
    const hands = host.hands();
    const now = performance.now() / 1000;
    if (env && env.update && env.group.visible) env.update(now);
    updateTilt(hands.some((h) => h.tilt));
    let pressed = false, moved = false, triggerUp = null, backPress = false, recenterPress = false;
    let stickX = 0, stickY = 0, stickHand = null;
    for (const h of hands) {
      const prev = prevButtons.get(h.id) || [];
      const b = h.buttons;
      for (let i = 0; i < b.length; i += 1) if (b[i] && !prev[i]) pressed = true;
      if (prev[0] && !b[0]) triggerUp = h;
      if (!h.left && b[5] && !prev[5]) backPress = true;
      if (h.left && b[4] && !prev[4]) backPress = true;          // Frame d-pad down / left X
      if (!h.left && b[4] && !prev[4]) recenterPress = true;
      prevButtons.set(h.id, b.slice());
      const ax = h.axes.length >= 4 ? [h.axes[2], h.axes[3]] : [h.axes[0] || 0, h.axes[1] || 0];
      if (Math.abs(ax[0]) > 0.5 || Math.abs(ax[1]) > 0.5) pressed = true;
      if (Math.abs(ax[1]) > Math.abs(stickY)) { stickY = ax[1]; stickHand = h; }
      if (Math.abs(ax[0]) > Math.abs(stickX)) { stickX = ax[0]; if (!stickHand) stickHand = h; }
      if (h.hasRay) {
        const a = anchors.get(h.id);
        if (!a) anchors.set(h.id, { pos: h.origin.clone(), t: now });
        else if (a.pos.distanceTo(h.origin) > W.MOVE_WAKE_M) { moved = true; a.pos.copy(h.origin); a.t = now; }
        else if (now - a.t > 0.5) { a.pos.copy(h.origin); a.t = now; }
      }
    }

    // ---- the player
    if (playing && screen) {
      const v = screen.video;
      const wasVisible = dockTimer.visible;
      const pinned = tracksOpen || scenesOpen || dockHover !== null || seekHover !== null || partyHover !== null;
      const vis = dockTimer.tick(dt, { playing: !!(v && !v.paused), pressed, moved, onTheMove, pinned });
      dock.mesh.visible = seek.mesh.visible = vis;
      if (party) party.setHidden(!vis);
      trk.mesh.visible = tracksOpen && vis;
      // the hit under each ray (the first hand with a hit wins the hover)
      let hit = null, hitHand = null;
      if (vis) for (const h of hands) { if (!h.hasRay) continue; const x = hits(h); if (x && (!hit || x.t < hit.t)) { hit = x; hitHand = h; } }
      const m = playing.spans && v ? W.skipMode(playing.spans, v.currentTime) : "";
      skip.mesh.visible = !!m;
      if (m && !vis) { const x = hits({ origin: hands[0] ? hands[0].origin : tmpV, dir: hands[0] ? hands[0].dir : tmpV }); if (x && x.kind === "skip") { hit = x; hitHand = hands[0]; } }
      const dh = hit && hit.kind === "dock" ? hitButton(dockLay, hit.u * dock.w, hit.v * dock.h) : null;
      if (dh !== dockHover) { dockHover = dh; drawDockNow(); }
      const sh = hit && hit.kind === "seek" ? Math.min(1, Math.max(0, (hit.u * seek.w - seekRect.x0) / Math.max(1, seekRect.x1 - seekRect.x0))) : null;
      if (sh !== seekHover) seekHover = sh;
      const kh = !!(hit && hit.kind === "skip");
      if (m !== skipShown || kh !== skipHover) { skipHover = kh; if (m) drawSkipNow(m); else skipShown = ""; }
      const th = hit && hit.kind === "tracks" ? hitButton(trkLay, hit.u * trk.w, hit.v * trk.h) : null;
      if (th !== trkHover && tracksOpen) { trkHover = th; drawTracksNow(); }
      const ch = scenesHit(hit);
      const pb = partyAim(hit);
      if (vis) drawSeekNow(!wasVisible);
      const onUi = !!hit;
      // A press that only woke the dock does nothing else; on a panel the trigger is a click, not play/pause.
      const pass2 = screen.update({ dt, hands, suppressToggle: onUi || !wasVisible });
      if (pass2.some((a) => a.type === "toggle") || (v && v.paused !== playing.lastPaused)) { playing.lastPaused = v && v.paused; drawDockNow(); }
      for (const a of pass2) {
        if (a.type === "recenter") recenter();
        else if (a.type === "exit") backPress = true;
        else if (a.type === "next") playNext();
      }
      if (triggerUp && wasVisible && hit && hitHand === triggerUp) {
        if (hit.kind === "dock" && dh) dockAction(dh);
        else if (hit.kind === "party" && pb) party.press(pb);
        else if (hit.kind === "scenes" && ch) doScene(ch);
        else if (hit.kind === "seek" && sh !== null && v && isFinite(v.duration)) seekTo(sh * v.duration);
        else if (hit.kind === "tracks" && th) {
          if (th === "close") { tracksOpen = false; trk.mesh.visible = false; } else { applyTracksChoice(screen.tracks, th); drawTracksNow(); }
        }
      }
      if (triggerUp && hit && hit.kind === "skip") doSkip();
      if (backPress && playing) { if (scenesOpen) closeScenes(); else if (tracksOpen) { tracksOpen = false; trk.mesh.visible = false; } else leavePlayer(); }
      if (playing) {
        saveTimer += dt;
        if (saveTimer > 10 && v && !v.paused) { saveTimer = 0; saveProgress(); }
        if (endTimer >= 0) {
          const before = Math.ceil(endTimer);
          endTimer -= dt;
          if (endTimer <= 0) { endTimer = -1; playNext(); } else if (Math.ceil(endTimer) !== before) drawDockNow();
        }
      }
      if (party) party.frame(hands, onUi);
      drawRays(hands, vis, hit, hitHand);
      return;
    }

    // ---- browsing
    dock.mesh.visible = true;
    if (party) party.setHidden(false);
    let hit = null, hitHand = null;
    for (const h of hands) { if (!h.hasRay) continue; const x = hits(h); if (x && (!hit || x.t < hit.t)) { hit = x; hitHand = h; } }
    const dh = hit && hit.kind === "dock" ? hitButton(dockLay, hit.u * dock.w, hit.v * dock.h) : null;
    if (dh !== dockHover) { dockHover = dh; drawDockNow(); }
    const ch = scenesHit(hit);
    const pb = partyAim(hit);
    const hh = hit && hit.kind === "hero" ? hitButton(page.heroRects, hit.u * page.hero.w, hit.v * page.hero.h) : null;
    if (hh !== (page.heroHover || null)) drawHeroNow(hh);
    const tile = hit && hit.kind === "tile" ? hit.tile : null;
    if (tile !== hoverTile) hoverTile = tile;
    for (const t of tiles) {
      const want = t === hoverTile ? 0.06 : 0;
      if (t.lift !== want) t.lift = Math.abs(want - t.lift) < 0.002 ? want : t.lift + (want - t.lift) * Math.min(1, dt * 14);
    }
    // the hero carousel
    if (page.data && page.data.hero && page.data.hero.length > 1 && !hh) {
      page.heroTimer += dt;
      if (page.heroTimer > 9) { page.heroTimer = 0; page.heroIdx = (page.heroIdx + 1) % page.data.hero.length; drawHeroNow(null); }
    }
    // scrolling: stick Y moves the wall (up = towards the top), stick X the row under the ray
    const dz = (x) => (Math.abs(x) < 0.25 ? 0 : (x - Math.sign(x) * 0.25) / 0.75);
    if (stickY) page.scroll = Math.min(maxScroll(), Math.max(0, page.scroll + dz(stickY) * SCROLL_V * dt));
    const rowUnder = hoverTile ? hoverTile.row : null;
    if (stickX && rowUnder && rowUnder.max > 0) rowUnder.offset = Math.min(rowUnder.max, Math.max(0, (rowUnder.offset || 0) + dz(stickX) * ROW_V * dt));
    placeTiles();
    if (triggerUp && hit && hitHand === triggerUp) {
      if (hit.kind === "dock" && dh) dockAction(dh);
      else if (hit.kind === "party" && pb) party.press(pb);
      else if (hit.kind === "scenes" && ch) doScene(ch);
      else if (hit.kind === "hero" && hh) heroAction(hh);
      else if (hit.kind === "tile") go(W.cardTarget(hit.tile.card));
    }
    if (recenterPress) recenter();
    if (backPress) { if (scenesOpen) closeScenes(); else back(); }
    if (party) party.frame(hands, !!hit);
    drawRays(hands, true, hit, hitHand);
  });

  function drawRays(hands, show, hit, hitHand) {
    for (let i = 0; i < rays.length; i += 1) {
      const h = hands[i], r = rays[i];
      if (!h || !h.hasRay || !show || preview) { r.line.visible = r.dot.visible = false; continue; }
      const len = hit && hitHand === h ? hit.t : 3;
      const p = r.line.geometry.attributes.position;
      p.setXYZ(0, h.origin.x, h.origin.y, h.origin.z);
      p.setXYZ(1, h.origin.x + h.dir.x * len, h.origin.y + h.dir.y * len, h.origin.z + h.dir.z * len);
      p.needsUpdate = true;
      r.line.geometry.computeBoundingSphere();
      r.line.visible = true;
      r.dot.visible = !!(hit && hitHand === h);
      if (r.dot.visible) r.dot.position.set(h.origin.x + h.dir.x * len, h.origin.y + h.dir.y * len, h.origin.z + h.dir.z * len);
    }
  }

  host.addDisposer(() => {
    if (party) party.dispose();
    if (playing) saveProgress(true);
    if (screen) { screen.dispose(); screen = null; }
    clearPage();
    imgs.clear();
  });

  // ---- start: recenter once the head pose is known, read the library, open the start page
  setPass(false);
  setEnv(sceneChoice);
  recenter();
  setTimeout(() => { if (!ended) recenter(); }, 400);
  drawDockNow();
  let first = start && start.view ? start : null;
  if (!first && store) { try { const s = JSON.parse(store.getItem(STATE_KEY) || "null"); if (s && s.target) first = s.target; } catch (e) { /* none */ } }
  if (!first) first = { view: "home" };
  const token = roomToken("watch", opts.party);
  const libReady = loadLibrary().then(() => {
    if (ended) return;
    if (!lib) { drawDockNow(); return; }
    if (first.view === "play") {
      const it = lib.items[first.id];
      const s = it && it.show_id ? { view: "show", id: it.show_id, season: it.season } : { view: it && it.kind === "movie" ? "movie" : "home", id: first.id };
      buildPage(s);
      if (!token) play(first.id);          // in a room, the room decides what plays
    } else buildPage(first);
  });
  // The session is running by now, so waiting for the import costs no user gesture.
  const partyVr = token ? await import("./party-vr.js?v=2").catch((e) => { console.error("VR room:", e && e.message ? e.message : e); return null; }) : null;
  if (partyVr && !ended) {
    let flashTimer = 0;
    party = partyVr.createPartyVr({
      unit: "watch", token, parent: frame, fetch: opts.fetch,
      async show(entry, o) {
        await libReady;
        if (ended) return false;
        const it = o.visible && lib && Object.values(lib.items).find((x) => x.root === entry.root && x.path === entry.path);
        return play(it ? it.id : null, { entry, url: o.url });
      },
      element: () => (playing && playing.room && screen ? screen.video : null),
      clear() { if (playing && playing.room) leavePlayer(true); },
      localItem: () => (playing && !playing.room ? roomRef(playing.item) : null),
      changed: () => { if (!ended) drawDockNow(); },
      message(text) {
        message = text;
        dockTimer.wake();
        drawDockNow();
        clearTimeout(flashTimer);
        flashTimer = setTimeout(() => { if (!ended && message === text) { message = ""; drawDockNow(); } }, 3500);
      },
    });
  }

  return {
    ended: host.ended,
    end: () => host.end(),
    go,
    back,
    get mode() { return host.mode; },
    get passthroughAvailable() { return canPass; },
    snapshot() {
      return {
        view: playing ? "play" : page.target && page.target.view, id: playing ? playing.item.id : page.target && page.target.id,
        rows: page.rows.map((r) => ({ title: r.title, n: r.tiles.length, offset: r.offset || 0 })), scroll: page.scroll,
        hero: heroData() && heroData().title, dock: dockLay.map((b) => b.id), dockVisible: dock.mesh.visible,
        skip: skip.mesh.visible ? skipShown : "", onTheMove, pass, tracksOpen, message, tilt,
        scenes: { open: scenesOpen, page: scenesPage, buttons: scenesOpen ? scenesLay.map((b) => b.id) : [], built: env ? env.key : "plain", choice: sceneKey(sceneChoice) },
        shroud: shroud.visible, roomVisible: room.visible, screens: scene.children.filter((c) => screen && c === screen.group).length,
        time: screen && screen.video ? screen.video.currentTime : null, paused: screen && screen.video ? screen.video.paused : null,
        room: !!(playing && playing.room), party: party ? party.snapshot() : null,
      };
    },
    // tests: act as if a dock or hero button was pressed / a tile was chosen
    get party() { return party; },
    press(id) { if (id.startsWith("party:")) party.press(id.slice(6)); else if (id.startsWith("hero:")) heroAction(id.slice(5)); else if (id.startsWith("scene:")) doScene(id.slice(6)); else dockAction(id); },
    openTile(rowIndex, i) { const r = page.rows[rowIndex]; const t = r && r.tiles[i]; if (t) go(W.cardTarget(t.card)); },
    get screen() { return screen; },
    get dockTimer() { return dockTimer; },
  };
}
