/* Watch together in VR: a member of its own (client "vr", its own event stream - nothing is mirrored from the
 * flat page), the room panel in the scene, and what the controllers do while in a room. Used by watch-app.js
 * (unit "watch") and app.js (unit "gallery"). The room client is party.js of the watch together module
 * (js/modules/party/), shared with the flat pages. Both apps import this file only when the tab is in a room, so a
 * server without that module never asks for it.
 *
 *   const token = roomToken("gallery", opts.party);              // the room this tab is in, or null
 *   const room = createPartyVr({ unit, token, parent, show, element, clear, localItem, changed, message });
 *   show(entry, {url, audio, visible}) -> Promise<bool>   put this entry on the app's screen (visible: the viewer
 *                                          has its root/path; else only `url`). For a song, url is a cover card
 *                                          picture drawn here and the sound is this module's own element.
 *   element()      the <video> of the room entry on the app's screen (null for a picture)
 *   clear()        the room has nothing on
 *   localItem()    {root, path, title} of what the viewer looks at on their own, or null
 *   changed()      redraw what depends on the room (dock label)
 *
 * "following": the app's screen shows what the room has on. Browsing away (Back, a private pick) stops that
 * until "Back to the room"; a private player is then never touched by the sync. */
import "../party/party.js?v=2";        // globalThis.AtriParty
import "../party/party-ui.js?v=2";     // globalThis.AtriPartyUI (memberBadge, clockText: the flat panel's words)
import { createPanel, createPanelHit, fitText, roundRect, FONT } from "./ui.js";
import { hitButton } from "./logic.js";

// 56 degrees to the right at 1.58 m: clear of the largest screen (about 44 degrees either side), a head turn away.
export const PANEL = { w: 0.8, h: 1.12, px: 900, x: 1.31, y: -0.04, z: -0.88 };
const QUEUE_ROWS = 3, MEMBER_ROWS = 5;
const MODE_LABEL = { room: "play for everyone", queue: "add to the queue", private: "only for me" };
const END_TEXT = {
  gone: "The room has ended.", kicked: "The host removed you from this room.",
  removed: "You were disconnected from the room.", full: "The room is full.",
};
const NO_CONTROL = "In this room only the host decides what plays.";

/* The room this tab is in for `unit` (js/party-ui.js keeps it), or the one handed in. */
export function roomToken(unit, given, storage) {
  if (given !== undefined) return given || null;
  try { return (storage || sessionStorage).getItem("party:current:" + unit) || null; } catch (e) { return null; }
}

/* While true, a flat client in this tab leaves its player alone (js/party.js). */
export function holdFlat(on) { globalThis.ATRI_PARTY_VR = !!on; }

/* What the pick of a tile may do, in the order the button cycles through them. */
export function pickModes(can) {
  const m = [];
  if (can("play_now")) m.push("room");
  if (can("queue")) m.push("queue");
  m.push("private");
  return m;
}

/* The panel's content as data: texts, buttons and member badges in canvas pixels. Pure (tests). */
export function panelModel(s, w, h) {
  const texts = [], buttons = [], badges = [], pad = 32, inner = w - 2 * pad;
  const text = (t, x, y, style, maxW) => texts.push({ t, x, y, style, maxW: maxW || inner });
  const row = (list, y, bh, gap = 14) => {
    if (!list.length) return;
    const bw = (inner - gap * (list.length - 1)) / list.length;
    list.forEach((b, i) => buttons.push(Object.assign({ x: pad + i * (bw + gap), y, w: bw, h: bh }, b)));
  };
  text(s.title, pad, 44, "title", inner - 110);
  buttons.push({ id: "hide", label: "✕", x: w - pad - 84, y: 16, w: 84, h: 60 });
  text(s.sub, pad, 98, "dim");
  text(s.now || "Nothing is on yet.", pad, 150, "now");
  if (s.time) text(s.time, pad, 194, "dim");
  const transport = [];
  if (s.control && s.timed) {
    transport.push({ id: "back10", label: "−10 s" }, { id: "toggle", label: s.playing ? "Pause" : "Play" }, { id: "fwd30", label: "+30 s" });
  }
  if (s.control && s.queue.length) transport.push({ id: "next", label: "Next" });
  row(transport, 224, 74);
  if (!transport.length) text(s.control ? "" : "You are watching along; the host has the controls.", pad, 262, "dim");
  row([{ id: "mode", label: "Picking: " + MODE_LABEL[s.mode] }], 312, 74);
  const act = [];
  if (s.blocked) act.push({ id: "join", label: "Join playback", on: true });
  else {
    if (!s.following && s.now) act.push({ id: "follow", label: "Back to the room", on: true });
    if (s.local && s.canPlayNow) act.push({ id: "show", label: "Show in room" });
    if (s.local && s.canQueue) act.push({ id: "add", label: "Add to queue" });
  }
  row(act, 400, 74);
  let y = 514;
  text("Queue" + (s.queue.length ? " (" + s.queue.length + ")" : ""), pad, y, "head");
  y += 24;
  s.queue.slice(0, QUEUE_ROWS).forEach((e) => {
    const side = (s.canPlayNow ? 82 : 0) + (s.canQueue ? 82 : 0);
    text(e.title, pad, y + 31, "row", inner - side - 10);
    let x = w - pad - side + 8;
    if (s.canPlayNow) { buttons.push({ id: "jump:" + e.entry_id, label: "▶", x, y, w: 74, h: 60 }); x += 82; }
    if (s.canQueue) buttons.push({ id: "drop:" + e.entry_id, label: "✕", x, y, w: 74, h: 60 });
    y += 66;
  });
  if (!s.queue.length) { text("Empty.", pad, y + 28, "dim"); y += 56; }
  else if (s.queue.length > QUEUE_ROWS) { text("+ " + (s.queue.length - QUEUE_ROWS) + " more", pad, y + 24, "dim"); y += 48; }
  y += 40;
  text("Here (" + s.members.length + ")", pad, y, "head");
  y += 46;
  const shown = s.members.slice(0, s.members.length > MEMBER_ROWS ? MEMBER_ROWS - 1 : MEMBER_ROWS);
  for (const m of shown) {
    text(m.name + (m.tags.length ? "  · " + m.tags.join(" · ") : ""), pad, y, "row", inner - 240);
    badges.push({ text: m.badge.text, kind: m.badge.kind, x: w - pad - 220, y: y - 24, w: 220, h: 46 });
    y += 54;
  }
  if (s.members.length > shown.length) text("+ " + (s.members.length - shown.length) + " more", pad, y, "dim");
  row([{ id: "leave", label: "Leave the room" }], h - 96, 70);
  return { texts, buttons, badges };
}

function drawPanel(ctx, w, h, model, hover) {
  ctx.fillStyle = "rgba(18,20,28,0.95)";
  roundRect(ctx, 0, 0, w, h, 36); ctx.fill();
  ctx.strokeStyle = "rgba(120,130,160,0.55)"; ctx.lineWidth = 3;
  roundRect(ctx, 2, 2, w - 4, h - 4, 34); ctx.stroke();
  const styles = {
    title: ["600 46px", "#e8eaf2"], now: ["600 40px", "#f2f4fa"], head: ["600 34px", "#e8eaf2"],
    row: ["400 31px", "#c5cbe0"], dim: ["400 29px", "#9aa3bd"],
  };
  ctx.textBaseline = "middle"; ctx.textAlign = "left";
  for (const t of model.texts) {
    const [font, color] = styles[t.style];
    ctx.font = `${font} ${FONT}`; ctx.fillStyle = color;
    ctx.fillText(fitText(ctx, t.t, t.maxW), t.x, t.y);
  }
  ctx.textAlign = "center";
  const kinds = { ok: ["#1f4d33", "#9ee6b8"], warn: ["#5a4312", "#ffd27a"], idle: ["#343a4e", "#aab3cc"] };
  for (const b of model.badges) {
    const [bg, fg] = kinds[b.kind] || kinds.idle;
    ctx.fillStyle = bg; roundRect(ctx, b.x, b.y, b.w, b.h, 22); ctx.fill();
    ctx.font = `600 27px ${FONT}`; ctx.fillStyle = fg;
    ctx.fillText(fitText(ctx, b.text, b.w - 16), b.x + b.w / 2, b.y + b.h / 2 + 1);
  }
  for (const b of model.buttons) {
    ctx.fillStyle = hover === b.id ? "rgba(120,165,255,0.98)" : (b.on ? "rgba(70,120,230,0.95)" : "rgba(52,58,78,0.95)");
    roundRect(ctx, b.x, b.y, b.w, b.h, 18); ctx.fill();
    ctx.font = `600 32px ${FONT}`; ctx.fillStyle = "#ffffff";
    ctx.fillText(fitText(ctx, b.label, b.w - 16), b.x + b.w / 2, b.y + b.h / 2 + 2);
  }
}

/* A song's picture on the screen: its cover (when the room has one) over the title, as a data URL. */
function coverCard(title, coverUrl) {
  const canvas = document.createElement("canvas");
  canvas.width = 900; canvas.height = 900;
  const ctx = canvas.getContext("2d");
  const paint = (img) => {
    ctx.fillStyle = "#14161f"; ctx.fillRect(0, 0, 900, 900);
    if (img) ctx.drawImage(img, 150, 60, 600, 600);
    else {
      ctx.fillStyle = "#3a4570"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.font = `400 360px ${FONT}`; ctx.fillText("♪", 450, 370);
    }
    ctx.fillStyle = "#f2f4fa"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.font = `600 52px ${FONT}`; ctx.fillText(fitText(ctx, title, 840), 450, 760);
    return canvas.toDataURL("image/png");
  };
  return new Promise((resolve) => {
    if (!coverUrl) { resolve(paint(null)); return; }
    const img = new Image();
    const done = (ok) => { clearTimeout(timer); img.onload = img.onerror = null; resolve(paint(ok ? img : null)); };
    const timer = setTimeout(() => done(false), 4000);
    img.onload = () => done(true);
    img.onerror = () => done(false);
    img.src = coverUrl;
  });
}

export function createPartyVr(opt) {
  const words = opt.unit === "music" ? "Listen together" : "Watch together";
  const party = globalThis.AtriParty.create({ adapter: adapterOf(), client: "vr", storage: null, fetch: opt.fetch });
  const panel = createPanel({ widthM: PANEL.w, heightM: PANEL.h, pxPerM: PANEL.px, opacity: 1 });
  panel.mesh.position.set(PANEL.x, PANEL.y, PANEL.z);
  panel.mesh.rotation.y = -Math.atan2(PANEL.x, -PANEL.z);
  panel.mesh.visible = false;
  panel.mesh.renderOrder = 5;
  opt.parent.add(panel.mesh);

  const hitter = createPanelHit();
  const uv = { u: 0, v: 0 };
  let active = false, following = true, open = true, disposed = false, blocked = false;
  let mode = null;                       // what picking a tile does; null = the best the viewer may
  let report = null;                     // party.js's listener for what the viewer does
  let audio = null;                      // a song's element
  let shown = null;                      // the entry id the app's screen shows
  let hover = null, layout = [], drawnAt = 0, showSeq = 0, label = "", hidden = false;
  const triggers = new Map();

  const message = (t) => { if (t && opt.message) opt.message(t); };
  const can = (what) => active && party.can(what);
  const nowEntry = () => (active && party.room ? party.room.now : null);
  const timed = () => !!nowEntry() && nowEntry().kind !== "image";
  /* The player of what the room has on, while it is on show. */
  function player() {
    const e = nowEntry();
    if (!e || !following || shown !== e.entry_id) return null;
    return audio || (opt.element ? opt.element() : null);
  }

  function dropAudio() {
    if (!audio) return;
    const a = audio;
    audio = null;
    a.pause(); a.removeAttribute("src"); a.load();
  }

  function adapterOf() {
    return {
      load: (entry, o) => loadEntry(entry, o),
      element: () => player(),
      clear() { showSeq += 1; shown = null; dropAudio(); if (following && opt.clear) opt.clear(); },
      onLocalAction(fn) { report = fn; return () => { report = null; }; },
    };
  }

  async function loadEntry(entry, o) {
    const my = ++showSeq;
    shown = null;
    dropAudio();
    if (!following || disposed) return;
    let url = o.url;
    let song = null;
    if (entry.kind === "audio") {
      song = new Audio();
      song.preload = "auto";
      song.src = o.url;
      url = await coverCard(entry.title, o.url.replace("/file?", "/cover?") + "&s=600");
      if (my !== showSeq || !following) return;
    }
    const ok = await opt.show(entry, { url, audio: !!song, visible: entry.path !== undefined });
    if (my !== showSeq || !following || disposed) return;
    if (!ok) { message("This could not be shown here."); return; }
    audio = song;
    shown = entry.entry_id;
    // party.js syncs right after: a player needs its metadata first.
    const el = player();
    if (el && el.readyState < 1) {
      await new Promise((resolve) => {
        el.addEventListener("loadedmetadata", resolve, { once: true });
        el.addEventListener("error", resolve, { once: true });
        setTimeout(resolve, 8000);
      });
    }
  }

  // ------------------------------------------------------------------------------------ the panel
  function state() {
    const room = party.room;
    const UI = globalThis.AtriPartyUI;
    const e = room.now;
    const local = !following && opt.localItem ? opt.localItem() : null;
    const modes = pickModes(can);
    return {
      title: words,
      sub: "Hosted by " + room.host + (party.connection === "offline" ? " · reconnecting…" : ""),
      now: e ? e.title : "",
      timed: timed(),
      playing: room.clock.playing,
      time: e && timed() ? UI.clockText(party.position()) + (e.duration ? " / " + UI.clockText(e.duration) : "") + (room.clock.playing ? "" : " · paused") : "",
      control: can("control"), canPlayNow: can("play_now"), canQueue: can("queue"),
      mode: modes.includes(mode) ? mode : modes[0],
      following, blocked, local: !!local,
      queue: room.queue,
      members: Object.entries(room.members).map(([id, m]) => ({
        name: m.name, host: m.host, badge: UI.memberBadge(m, room),
        tags: [id === party.me ? "you" : "", m.host ? "host" : "", m.client === "vr" ? "VR" : "", m.user ? "" : "view only"].filter(Boolean),
      })).sort((a, b) => (b.host - a.host) || a.name.localeCompare(b.name)),
    };
  }

  function draw() {
    if (disposed) return;
    panel.mesh.visible = active && open && !hidden && !!party.room;
    if (!panel.mesh.visible) { layout = []; return; }
    const model = panelModel(state(), panel.w, panel.h);
    layout = model.buttons;
    panel.redraw((ctx, w, h) => drawPanel(ctx, w, h, model, hover));
  }

  /* "Room · 3" and, with the panel closed, how many are behind or buffering. */
  function dockLabel() {
    if (!active || !party.room) return null;
    const UI = globalThis.AtriPartyUI;
    const members = Object.values(party.room.members);
    const late = members.filter((m) => UI.memberBadge(m, party.room).kind === "warn").length;
    return "Room " + members.length + (late ? " · " + late + " behind" : "");
  }
  function changed() {
    draw();
    const now = dockLabel();
    if (now !== label) { label = now; if (opt.changed) opt.changed(); }
  }

  // ------------------------------------------------------------------------------------ commands
  const run = (promise, done) => Promise.resolve(promise).then((ok) => {
    if (ok === false) message("The room changed in the meantime. Try again.");
    else if (done) message(done);
    return ok !== false;
  }, (e) => { message(e && e.message ? e.message : "That did not work."); return false; });

  function follow() {
    if (!active) return;
    following = true;
    shown = null;
    party.reload();
    changed();
  }
  /* The viewer browsed away from the room's item: the sync lets their screen be. */
  function leaveView() {
    if (!active || !following) return;
    showSeq += 1;
    following = false;
    shown = null;
    dropAudio();
    changed();
  }

  /* A control of the room item. True: the room has taken care of it, the app does nothing itself.
   *   {type: "toggle"} {type: "play"} {type: "pause"} {type: "seek", pos} {type: "seekBy", seconds} {type: "next"} {type: "prev"} */
  function transport(a) {
    if (!active || !following) return false;
    const room = party.room, e = room && room.now;
    if (!e && a.type !== "next") return true;
    if (!can("control")) { message(NO_CONTROL); return true; }
    if (a.type === "next") {
      if (room.queue.length) run(party.next()); else message("Nothing is queued in the room.");
      return true;
    }
    if (e.kind === "image") { if (a.type === "prev") message("The room keeps no history."); return true; }
    const el = player();
    const at = el && el.readyState >= 1 ? el.currentTime : party.position();
    const end = e.duration || (el && Number.isFinite(el.duration) ? el.duration : 0);
    const within = (t) => Math.max(0, end ? Math.min(end - 0.25, t) : t);
    let action = null;
    if (a.type === "toggle") action = { type: room.clock.playing ? "pause" : "play" };
    else if (a.type === "play" || a.type === "pause") action = { type: a.type };
    else if (a.type === "seek") action = { type: "seek", pos: within(a.pos) };
    else if (a.type === "seekBy") action = { type: "seek", pos: within(at + a.seconds) };
    else if (a.type === "prev") action = { type: "seek", pos: 0 };       // rooms keep no history: back to the start
    if (!action || !report) return true;
    if (action.pos === undefined) action.pos = end && at >= end - 0.3 ? 0 : at;
    report(Object.assign(action, { user: true }));
    return true;
  }

  /* The viewer picked something on a wall. True: it went to the room (or its queue); false: open it here. */
  function pick(item, o = {}) {
    if (!active) return false;
    const e = nowEntry();
    if (e && e.path === item.path && (!item.root || e.root === item.root)) { follow(); return true; }
    const modes = pickModes(can);
    let how = modes.includes(mode) ? mode : modes[0];
    if (o.step && how === "queue") how = "private";          // Prev / Next walk the wall, they do not queue
    const ref = { root: item.root, path: item.path, title: item.title };
    if (how === "queue") { run(party.enqueue(ref), "Added to the room queue"); return true; }
    if (how === "room") {
      following = true;
      run(party.playNow(ref, o.pos), "Playing in the room");
      changed();
      return true;
    }
    leaveView();
    return false;
  }

  function press(id) {
    if (!active) return;
    if (id === "hide") { open = false; draw(); return; }
    if (id === "toggle") { const was = following; following = true; transport({ type: "toggle" }); following = was; return; }
    if (id === "back10" || id === "fwd30") { const was = following; following = true; transport({ type: "seekBy", seconds: id === "back10" ? -10 : 30 }); following = was; return; }
    if (id === "next") { run(party.next()); return; }
    if (id === "mode") {
      const modes = pickModes(can);
      const at = modes.indexOf(modes.includes(mode) ? mode : modes[0]);
      mode = modes[(at + 1) % modes.length];
      draw(); return;
    }
    if (id === "join") { blocked = false; party.resync(); draw(); return; }
    if (id === "follow") { follow(); return; }
    if (id === "show" || id === "add") {
      const item = opt.localItem && opt.localItem();
      if (!item) return;
      if (id === "add") run(party.enqueue(item), "Added to the room queue");
      else { following = true; shown = null; run(party.playNow(item), "Playing in the room"); changed(); }
      return;
    }
    if (id.startsWith("jump:")) { following = true; run(party.playNow(id.slice(5))); return; }
    if (id.startsWith("drop:")) { run(party.remove(id.slice(5))); return; }
    if (id === "leave") { party.leave(); }
  }

  // ------------------------------------------------------------------------------------ room events
  // The first state comes before join() resolves, and the player loads right after it: be in the room by then.
  party.on("state", (room) => {
    if (!disposed && room.unit === opt.unit) active = true;
    if (active) changed();
  });
  party.on("members", () => { if (active) changed(); });
  party.on("connection", () => { if (active) draw(); });
  party.on("blocked", () => { blocked = true; open = true; message("Pull the trigger on “Join playback” in the room panel."); changed(); });
  party.on("error", (e) => { if (e && !e.status) message(e.message || "The room could not play this."); });
  party.on("ended", (reason) => {
    const was = active;
    active = false;
    showSeq += 1;
    shown = null;
    dropAudio();
    panel.mesh.visible = false;
    layout = [];
    if (!was || disposed) return;
    message(END_TEXT[reason] || "You left the room.");
    label = null;
    if (opt.changed) opt.changed();
  });

  const joined = party.join(opt.token).then(() => {
    if (disposed) { party.leave(); return false; }
    if (!party.room || party.room.unit !== opt.unit) { party.leave(); return false; }
    active = true;
    changed();
    return true;
  }, (e) => {
    message(END_TEXT[e && e.code] || "The room could not be joined.");
    return false;
  });

  return {
    joined,
    party,
    get active() { return active; },
    get following() { return active && following; },
    get open() { return active && open; },
    get audio() { return audio; },
    /* Is the app's screen showing the room's entry? */
    get showing() { return active && following && !!shown; },
    mesh: panel.mesh,
    dockLabel,
    toggle() { if (!active) return; open = !open; draw(); },
    /* The app's furniture is out of the way for now (the player's dock hid): the panel goes with it. */
    setHidden(on) { if (!!on !== hidden) { hidden = !!on; draw(); } },
    follow, leaveView, transport, pick, press,
    /* A ray against the panel: {t, id} (id "" = the panel itself) or null. */
    aim(hand) {
      if (!panel.mesh.visible || !hand.hasRay) return null;
      panel.mesh.updateWorldMatrix(true, false);
      const t = hitter(panel.mesh, PANEL.w, PANEL.h, hand.origin, hand.dir, uv);
      if (!(t > 0)) return null;
      return { t, id: hitButton(layout, uv.u * panel.w, uv.v * panel.h) || "" };
    },
    hover(id) { if (id !== hover) { hover = id; draw(); } },
    /* Once per frame. `onUi`: a ray is on a panel or a tile. A song has no video to take the trigger, so a pull
     * anywhere else is play / pause here. */
    frame(hands, onUi) {
      if (!active) return;
      const now = performance.now();
      if (now - drawnAt > 1000) { drawnAt = now; changed(); }
      for (const h of hands) {
        const down = !!h.buttons[0], was = triggers.get(h.id);
        if (audio && down && was === false && !onUi) transport({ type: "toggle" });
        triggers.set(h.id, down);
      }
    },
    snapshot() {
      const room = party.room;
      const el = player();
      return {
        active, following, open, shown, blocked, label: dockLabel(), mode: active ? state().mode : null,
        now: room && room.now ? { title: room.now.title, kind: room.now.kind, entry: room.now.entry_id } : null,
        playing: room ? room.clock.playing : null, queue: room ? room.queue.map((e) => e.title) : [],
        position: room ? party.position() : null,
        time: el ? el.currentTime : null, paused: el ? el.paused : null,
        members: active ? state().members.map((m) => ({ name: m.name, tags: m.tags, badge: m.badge.text })) : [],
        buttons: layout.map((b) => b.id),
      };
    },
    /* Leaving VR: the VR seat goes, the flat page keeps its own. */
    dispose() {
      if (disposed) return;
      disposed = true;
      active = false;
      showSeq += 1;
      dropAudio();
      party.leave();
      panel.dispose();
    },
  };
}
