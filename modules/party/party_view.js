/* The page an invite link opens for someone who is not signed in (party.html, /party/<token>): the room
 * seen and heard in sync, nothing to control. The sync itself is js/party.js; this is the player it drives
 * (video, song, picture), what is on and queued, and who is there. Only /api/party/<token>/* and
 * /api/public/assets/ are open to this page.
 *
 * Mute, volume, fullscreen, the choice of audio and subtitle track and, for a song, the visualizer (if that
 * module is installed) are the visitor's own; play, pause
 * and position are the room's - there are no player controls, and party.js puts back what a media key does. */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const TOKEN = decodeURIComponent((location.pathname.match(/\/party\/([^/?#]+)/) || [, ""])[1] || "");
  const BASE = "/api/party/" + encodeURIComponent(TOKEN);
  const entryUrl = (tail, entryId, extra) =>
    BASE + tail + "?" + new URLSearchParams(Object.assign({ entry: entryId }, extra || {}));

  const stage = $("pvStage"), picture = $("pvPicture"), subsCanvas = $("pvSubs"), note = $("pvNote");
  // The visualizer (further down). Its state is here because makeVideo() below already asks for it.
  const VIS = { manifest: null, ctx: null, bus: null, routed: new WeakSet(), off: false, cover: null,
    module: window.AtriModuleLoader
      ? window.AtriModuleLoader.use("visualizer", { base: "/api/public/assets/js/modules/", signedOut: true })
      : null };
  let video = makeVideo();
  let shown = null;                 // the entry on the stage
  let tracks = null;                // MediaTracks session of the video on the stage
  let cueKey = null;
  let party = null;
  let blocked = false;              // the browser wants a tap before it plays; party.js says so only once

  function showTap() {
    $("pvTap").hidden = !(blocked && shown && shown.kind !== "image");
  }

  const clockText = (s) => {
    s = Math.max(0, Math.floor(s || 0));
    const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, rest = String(s % 60).padStart(2, "0");
    return h ? `${h}:${String(m).padStart(2, "0")}:${rest}` : `${m}:${rest}`;
  };

  function say(text) {
    note.textContent = text || "";
  }

  // One element for as long as possible: a browser that wants a tap before sound counts it per element.
  function makeVideo() {
    const v = document.createElement("video");
    v.playsInline = true;
    v.preload = "auto";
    v.hidden = true;
    v.disablePictureInPicture = false;
    v.addEventListener("error", () => { if (v === video && v.getAttribute("src")) say("This file cannot be played in this browser."); });
    v.addEventListener("waiting", () => { if (v === video) say("Buffering…"); });
    v.addEventListener("playing", () => { if (v === video) { say(""); blocked = false; showTap(); } });
    stage.prepend(v);
    routeSound(v);                  // only once the visualizer was opened; until then an element plays by itself
    return v;
  }

  function dropMedia() {
    if (tracks) { tracks.dispose(); tracks = null; }
    $("pvAudioWrap").hidden = $("pvSubWrap").hidden = true;
    subsCanvas.getContext("2d").clearRect(0, 0, subsCanvas.width, subsCanvas.height);
    cueKey = null;
    video.pause();
    video.removeAttribute("src");
    video.removeAttribute("poster");
    video.load();
    // tracks-core takes over an element's mute for another audio track, once and for good: a fresh one then.
    if (video._tracksMute) {
      const old = video, muted = old.muted, volume = old.volume;
      video = makeVideo();
      video.muted = muted;
      video.volume = volume;
      old.remove();
    }
    video.hidden = true;
    picture.hidden = true;
    picture.onload = null;
    picture.removeAttribute("src");
    VIS.cover = null;
    stage.className = "pv-stage";
    say("");
  }

  function show(entry, url) {
    dropMedia();
    shown = entry;
    const turn = ((entry.rotate || 0) % 360 + 360) % 360;
    if (turn) stage.classList.add("turn" + turn);
    showTap();
    showVis();
    if (entry.kind !== "audio" && visOpen()) window.AtriVisualizer.close();     // a video or a picture is to be seen
    if (entry.kind === "image") {
      picture.onerror = null;
      picture.src = url;
      picture.alt = entry.title;
      picture.hidden = false;
      return;
    }
    video.hidden = false;
    if (entry.kind === "audio") {
      stage.className = "pv-stage audio";
      // the visualizer hears of the song once it is known whether it has a cover
      picture.onload = () => { VIS.cover = true; visSongChanged(); };
      picture.onerror = () => { picture.hidden = true; stage.classList.add("nocover"); VIS.cover = false; visSongChanged(); };
      picture.src = entryUrl("/cover", entry.entry_id, { s: 600 });
      picture.alt = "";
      picture.hidden = false;
    } else {
      picture.onerror = null;
    }
    video.src = url;
    if (entry.kind === "video") attachTracks(entry);
  }

  const adapter = {
    load(entry, o) { show(entry, o.url); },
    element: () => (shown && shown.kind !== "image" ? video : null),
    clear() { dropMedia(); shown = null; showTap(); visGone(); say("Nothing is playing."); },
  };

  // ------------------------------------------------------------------ the visualizer
  // The optional visualizer module, as on the music share page (music_share.js): asked for once, and the button
  // is there only while a song is on. The module wants the sound as Web Audio, so the first open sends the
  // player's element through an AudioContext (element -> bus -> speakers) and the visualizer listens on the bus:
  // behind the element's own mute and volume, so it shows what is heard. Nothing is routed for a visitor who
  // never opens it, and nothing before the context runs: routed sound is silent while it does not. iOS stops
  // Web Audio when the screen locks (music_share.js), so it gets no button.
  const IOS = /iP(hone|od|ad)/.test(navigator.userAgent)
    || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const visOpen = () => !!(window.AtriVisualizer && window.AtriVisualizer.isOpen);

  function showVis() {
    $("pvVis").hidden = !(VIS.manifest && !VIS.off && shown && shown.kind === "audio");
  }

  function visGone() {
    showVis();
    if (visOpen()) window.AtriVisualizer.close();
  }

  function visSongChanged() {
    if (visOpen()) setTimeout(() => { if (visOpen()) window.AtriVisualizer.songChanged(); }, 0);
  }

  function sayBriefly(text) {
    say(text);
    setTimeout(() => { if (note.textContent === text) say(""); }, 4000);
  }

  // false: this browser does not hand the element's sound to Web Audio; the element then plays as it did
  function routeSound(el) {
    if (!VIS.ctx || VIS.routed.has(el)) return true;
    try {
      VIS.ctx.createMediaElementSource(el).connect(VIS.bus);
      VIS.routed.add(el);
      return true;
    } catch (e) {
      return false;
    }
  }

  async function visContext() {
    try {
      if (!VIS.ctx) {
        VIS.ctx = new (window.AudioContext || window.webkitAudioContext)();
        VIS.bus = VIS.ctx.createGain();
        VIS.bus.connect(VIS.ctx.destination);
        VIS.ctx.addEventListener("statechange", () => {
          if (VIS.ctx.state !== "running" && !video.paused) VIS.ctx.resume().catch(() => {});
        });
      }
      if (VIS.ctx.state !== "running") {
        await Promise.race([VIS.ctx.resume(), new Promise((r) => setTimeout(r, 1000))]);
      }
    } catch (e) { /* told below */ }
    return !!VIS.ctx && VIS.ctx.state === "running";
  }

  async function openVisualizer() {
    if (!VIS.manifest || !shown || shown.kind !== "audio") return;
    if (blocked) {                  // this click is the tap the browser wanted
      blocked = false;
      showTap();
      party.resync();
    }
    if (!(await visContext()) || !routeSound(video)) {
      VIS.off = true;
      showVis();
      sayBriefly("The visualizer needs Web Audio, which this browser does not run here.");
      return;
    }
    const loading = "Loading the visualizer…";
    say(loading);
    try {
      await VIS.module.load();
    } catch (e) {
      sayBriefly("The visualizer could not be loaded.");
      return;
    }
    if (note.textContent === loading) say("");
    if (!shown || shown.kind !== "audio") return;       // the room moved on meanwhile
    window[VIS.manifest.entry].open({
      ctx: VIS.ctx,
      input: VIS.bus,
      nowPlaying: () => (shown && shown.kind === "audio"
        ? { title: shown.title, artist: "", genre: null,
            cover: VIS.cover ? entryUrl("/cover", shown.entry_id, { s: 300 }) : "" }
        : null),
    });
  }

  if (VIS.module && !IOS && (window.AudioContext || window.webkitAudioContext)) {
    VIS.module.probe().then((m) => { VIS.manifest = m; showVis(); });
  }
  $("pvVis").addEventListener("click", openVisualizer);

  // ------------------------------------------------------------------ audio and subtitle tracks
  function options(select, list, value) {
    select.replaceChildren(...list.map(([v, label, off]) => {
      const o = new Option(label, v);
      o.disabled = !!off;
      return o;
    }));
    select.value = value;
  }

  function renderTracks(s) {
    if (s !== tracks) return;
    const t = s.tracks || { audio: [], subtitles: [] };
    $("pvAudioWrap").hidden = t.audio.length < 2;
    options($("pvAudio"), t.audio.map((a) => [String(a.n), a.label]), String(s.audioN));
    $("pvSubWrap").hidden = !t.subtitles.length;
    options($("pvSub"), [["", "Off"]].concat(t.subtitles.map((x) => [x.id, x.label, x.kind === "unsupported"])),
      s.subId || "");
    cueKey = null;
  }

  function attachTracks(entry) {
    if (!window.MediaTracks) return;
    const q = { entry: entry.entry_id };
    let session = null;
    session = window.MediaTracks.attach(video, {
      query: q, localOnly: true,
      routes: { tracks: BASE + "/tracks", sub: BASE + "/tracks/sub", audio: BASE + "/tracks/audio" },
      onChange: (s) => { if (session) renderTracks(s); },
    });
    tracks = session;
    session.ready.then(renderTracks);
  }

  $("pvAudio").addEventListener("change", (e) => { if (tracks) tracks.setAudio(Number(e.target.value)); });
  $("pvSub").addEventListener("change", (e) => { if (tracks) tracks.setSub(e.target.value || null); });

  function drawSubtitles() {
    requestAnimationFrame(drawSubtitles);
    if (!tracks || !window.MediaTracks) return;
    const cues = tracks.activeCues(video.currentTime);
    // object-fit: contain inside the stage - the picture itself
    let w = stage.clientWidth, h = stage.clientHeight, x = 0, y = 0;
    if (video.videoWidth && video.videoHeight && !(shown && shown.rotate)) {
      const k = Math.min(w / video.videoWidth, h / video.videoHeight);
      x = (w - video.videoWidth * k) / 2;
      y = (h - video.videoHeight * k) / 2;
      w = video.videoWidth * k;
      h = video.videoHeight * k;
    }
    const dpr = window.devicePixelRatio || 1;
    const key = window.MediaTracks.cuesKey(cues) + `@${Math.round(w)}x${Math.round(h)}`;
    if (key === cueKey) return;
    cueKey = key;
    Object.assign(subsCanvas.style, { left: `${x}px`, top: `${y}px`, width: `${w}px`, height: `${h}px` });
    subsCanvas.width = Math.max(1, Math.round(w * dpr));
    subsCanvas.height = Math.max(1, Math.round(h * dpr));
    window.MediaTracks.drawSubtitles(subsCanvas.getContext("2d"), subsCanvas.width, subsCanvas.height, cues);
  }

  // ------------------------------------------------------------------ the room
  let queueShown = "";
  function renderQueue(room) {
    const key = room.queue.map((e) => e.entry_id).join(",");
    $("pvQueueEmpty").hidden = !!room.queue.length;
    if (key === queueShown) return;
    queueShown = key;
    $("pvQueue").replaceChildren(...room.queue.map((entry) => {
      const li = document.createElement("li");
      const img = document.createElement("img");
      img.alt = "";
      img.loading = "lazy";
      img.src = entryUrl("/cover", entry.entry_id, { s: 96 });
      img.addEventListener("error", () => {
        const ph = document.createElement("div");
        ph.className = "pv-noimg";
        img.replaceWith(ph);
      }, { once: true });
      const name = document.createElement("span");
      name.textContent = entry.title;
      li.append(img, name);
      return li;
    }));
  }

  function badge(member) {
    if (!member.connected) return ["away", ""];
    if (member.state === "buffering") return ["buffering", "warn"];
    const off = member.offset_s;
    if (off !== null && Math.abs(off) >= 1) return [`${Math.round(Math.abs(off))} s ${off < 0 ? "behind" : "ahead"}`, "warn"];
    return [member.state, ""];
  }

  function renderPeople(room) {
    $("pvPeople").replaceChildren(...Object.entries(room.members).map(([id, member]) => {
      const li = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = member.name + (member.host ? " (host)" : "") + (id === party.me ? " - you" : "");
      const [text, tone] = badge(member);
      const tag = document.createElement("span");
      tag.className = "ah-badge " + tone;
      tag.textContent = text;
      li.append(name, tag);
      return li;
    }));
    const away = room.expires_at !== null && room.expires_at !== undefined;
    $("pvHost").hidden = !away;
    if (away) {
      const minutes = Math.max(1, Math.round((room.expires_at - Date.now() / 1000) / 60));
      $("pvHost").textContent = `The host is away. Without them the link expires in about ${minutes} min.`;
    }
  }

  function renderState(room) {
    const now = room.now;
    $("pvTitle").textContent = now ? now.title : "Nothing playing";
    document.title = now ? `${now.title} - Watch together` : "Watch together";
    renderQueue(room);
    tick();
  }

  function tick() {
    const room = party && party.room;
    if (!room) return;
    const now = room.now;
    if (!now || now.kind === "image") {
      $("pvTime").textContent = "";
      $("pvProgress").style.width = "0";
      return;
    }
    const pos = party.position();
    const total = now.duration ? " / " + clockText(now.duration) : "";
    $("pvTime").textContent = clockText(pos) + total + (!room.clock.playing ? " - paused" : party.waiting() ? " - waiting for everyone" : "");
    $("pvProgress").style.width = now.duration ? `${Math.min(100, (pos / now.duration) * 100)}%` : "0";
    if (!room.clock.playing) say("");
  }

  const ENDINGS = {
    gone: ["This link has expired", "The room is gone. Ask for a new invite link."],
    kicked: ["You were removed", "The host removed you from this room."],
    removed: ["You are no longer in the room", "Reload the page to join again."],
    full: ["The room is full", "Try again in a while."],
    error: ["The room could not be opened", "Check your connection and reload the page."],
  };

  function end(reason) {
    const [title, text] = ENDINGS[reason] || ENDINGS.error;
    dropMedia();
    shown = null;
    visGone();
    $("pvMain").hidden = true;
    $("pvStatus").hidden = true;
    $("pvSignin").hidden = true;
    $("pvEndTitle").textContent = title;
    $("pvEndText").textContent = text;
    $("pvEnd").hidden = false;
  }

  // ------------------------------------------------------------------ the visitor's own controls
  $("pvTap").addEventListener("click", () => {
    blocked = false;
    showTap();
    party.resync();                 // plays from within the tap
  });
  $("pvMute").addEventListener("click", () => {
    video.muted = !video.muted;
    $("pvMute").textContent = video.muted ? "Unmute" : "Mute";
    $("pvMute").setAttribute("aria-pressed", String(video.muted));
  });
  $("pvVolume").addEventListener("input", (e) => { video.volume = Number(e.target.value) / 100; });
  $("pvFullscreen").addEventListener("click", () => {
    if (document.fullscreenElement) document.exitFullscreen();
    else if (stage.requestFullscreen) stage.requestFullscreen().catch(() => {});
    else if (video.webkitEnterFullscreen) video.webkitEnterFullscreen();   // iPhone
  });
  window.addEventListener("resize", () => { cueKey = null; });

  // ------------------------------------------------------------------ joining
  party = window.AtriParty.create({ adapter });
  window.party = party;
  party.on("state", renderState);
  party.on("members", renderPeople);
  party.on("ended", end);
  party.on("blocked", () => { blocked = true; showTap(); });
  party.on("error", (e) => say(e.message || "Something went wrong."));
  party.on("connection", (mode) => {
    const text = { stream: "Live", polling: "Live (slow connection)", offline: "Reconnecting…" }[mode];
    $("pvStatus").textContent = text;
    $("pvStatus").className = "ah-badge " + (mode === "stream" ? "ok" : "warn");
  });
  setInterval(tick, 500);
  requestAnimationFrame(drawSubtitles);
  party.join(TOKEN).catch((e) => end(["gone", "kicked", "full"].includes(e.code) ? e.code : "error"));
})();
