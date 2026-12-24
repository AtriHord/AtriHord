/* Audio and subtitle tracks for the players - the part the 2D player (js/tracks.js) and the VR player
 * (the VR module's stereo-screen.js) share. A classic script that sets globalThis.MediaTracks, so the 2D pages load it
 * with <script> and the VR modules with import "../tracks-core.js". Server side: media_tracks.py and the
 * /api/media/tracks* routes in server.py.
 *
 *   const s = MediaTracks.attach(video, { root, path, position: () => t, alwaysStream });  // alwaysStream: video is a copy
 *   await s.ready;                    // s.tracks, s.audioN, s.subId, s.subsOn
 *   s.setAudio(n); s.setSub(id); s.setSubsOn(on);
 *   MediaTracks.drawSubtitles(ctx, w, h, s.activeCues(t), s.subKind)  // into any canvas
 *   s.dispose();
 *
 * Audio: browsers cannot switch the audio track of an MKV/MP4 and cannot decode DTS/AC-3, so a track other
 * than the file's first browser-playable one plays from /api/media/tracks/audio - AAC streamed from the position
 * asked for - in an <audio> element that follows the video's clock. The video element stays the clock (seeking,
 * Smooth motion, the VR texture are untouched); its own sound is muted underneath, while video.muted keeps
 * reporting what the viewer chose, so the player's mute button and volume slider work as before.
 *
 * Subtitles: text tracks arrive as WebVTT, PGS (Blu-ray pictures) as the raw stream decoded here. Both are drawn
 * into a canvas by drawSubtitles: over the video in 2D, onto a plane in front of the screen in VR. */
(function (root) {
  "use strict";
  const ROUTES = { tracks: "/api/media/tracks", sub: "/api/media/tracks/sub", audio: "/api/media/tracks/audio",
    prefs: "/api/media/tracks/prefs" };
  const PREFS_KEY = "mediaTrackPrefs";
  const DEFAULT_PREFS = { audio_lang: null, sub_lang: null, subs_on: false };

  // ------------------------------------------------------------------------------------------ WebVTT
  function vttTime(s) {
    const m = /^(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})$/.exec(s.trim());
    if (!m) return null;
    return (Number(m[1] || 0) * 3600) + Number(m[2]) * 60 + Number(m[3]) + Number(m[4]) / Math.pow(10, m[4].length);
  }

  function parseVtt(text) {
    const cues = [];
    const blocks = String(text || "").replace(/\r/g, "").split(/\n\s*\n/);
    for (const block of blocks) {
      const lines = block.split("\n");
      const i = lines.findIndex((l) => l.includes("-->"));
      if (i < 0) continue;
      const [a, rest] = lines[i].split("-->");
      const parts = rest.trim().split(/\s+/);
      const start = vttTime(a), end = vttTime(parts[0] || "");
      if (start === null || end === null || !(end > start)) continue;
      const cue = { start, end, text: lines.slice(i + 1).join("\n").trim() };
      for (const p of parts.slice(1)) {
        const [k, v] = p.split(":");
        if (!v) continue;
        if (k === "line") {
          const [num, la] = v.split(",");
          if (num.endsWith("%")) cue.line = Number(num.slice(0, -1));
          if (la) cue.lineAlign = la;
        } else if (k === "position") {
          const num = v.split(",")[0];
          if (num.endsWith("%")) cue.position = Number(num.slice(0, -1));
        } else if (k === "align") cue.align = v;
      }
      if (cue.text) cues.push(cue);
    }
    cues.sort((x, y) => x.start - y.start || x.end - y.end);
    return cues;
  }

  // Cues on screen at t. Sorted by start; a binary search finds the last that started, and cues are rarely
  // longer than LONGEST_CUE_S, so only that window is looked at.
  const LONGEST_CUE_S = 30;
  function activeCues(cues, t) {
    if (!cues || !cues.length || !(t >= 0)) return [];
    let lo = 0, hi = cues.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (cues[mid].start <= t) lo = mid + 1; else hi = mid; }
    const out = [];
    for (let i = lo - 1; i >= 0; i--) {
      const c = cues[i];
      if (c.start < t - LONGEST_CUE_S && !c.long) break;
      if (t < c.end) out.push(c);
    }
    return out.reverse();
  }

  // ------------------------------------------------------------------------------------------ PGS
  // Segments: "PG", PTS (90 kHz), DTS, type, size. A display set is PCS (composition: which objects where),
  // WDS (windows), PDS (palette), ODS (run-length bitmaps, maybe split over several segments), END. A PCS with
  // no objects clears the screen; every composition lasts until the next one.
  function parsePgs(bytes) {
    const b = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
    const cues = [];
    let palettes = new Map(), objects = new Map();
    let pcs = null, open = null;
    const u16 = (i) => (b[i] << 8) | b[i + 1];
    let i = 0;
    while (i + 13 <= b.length) {
      if (b[i] !== 0x50 || b[i + 1] !== 0x47) { i += 1; continue; }        // resync on "PG"
      const pts = ((b[i + 2] << 24) >>> 0) + (b[i + 3] << 16) + (b[i + 4] << 8) + b[i + 5];
      const type = b[i + 10];
      const size = u16(i + 11);
      const p = i + 13;
      if (p + size > b.length) break;
      const t = pts / 90000;
      if (type === 0x16) {                                                // PCS
        const state = b[p + 7];
        if (state & 0x80) { palettes = new Map(); objects = new Map(); } // epoch start
        const n = b[p + 10];
        const comp = { t, w: u16(p), h: u16(p + 2), paletteId: b[p + 9], objs: [] };
        let q = p + 11;
        for (let k = 0; k < n && q + 8 <= p + size; k++) {
          const id = u16(q), cropped = b[q + 3] & 0x80;
          comp.objs.push({ id, x: u16(q + 4), y: u16(q + 6) });
          q += cropped ? 16 : 8;
        }
        if (open) { open.end = t; open = null; }
        pcs = comp;
      } else if (type === 0x14) {                                         // PDS
        const id = b[p];
        // a copy per palette version, so earlier cues keep theirs
        const pal = palettes.has(id) ? palettes.get(id).slice() : new Uint8Array(256 * 5);
        for (let q = p + 2; q + 5 <= p + size; q += 5) pal.set(b.subarray(q, q + 5), b[q] * 5);
        palettes.set(id, pal);
      } else if (type === 0x15) {                                         // ODS
        const id = u16(p);
        const seq = b[p + 3];
        if (seq & 0x80) {
          const w = u16(p + 7), h = u16(p + 9);
          objects.set(id, { w, h, parts: [b.subarray(p + 11, p + size)] });
        } else {
          const o = objects.get(id);
          if (o) o.parts.push(b.subarray(p + 4, p + size));
        }
      } else if (type === 0x80 && pcs) {                                  // END: the display set is complete
        if (pcs.objs.length) {
          const pal = palettes.get(pcs.paletteId);
          const objs = [];
          for (const ref of pcs.objs) {
            const o = objects.get(ref.id);
            if (!o || !pal) continue;
            if (!o.rle) {
              const len = o.parts.reduce((s, x) => s + x.length, 0);
              o.rle = new Uint8Array(len);
              let at = 0;
              for (const x of o.parts) { o.rle.set(x, at); at += x.length; }
            }
            objs.push({ x: ref.x, y: ref.y, w: o.w, h: o.h, rle: o.rle, palette: pal, bt709: pcs.h > 576 });
          }
          if (objs.length) {
            open = { start: pcs.t, end: pcs.t + 10, screenW: pcs.w, screenH: pcs.h, objects: objs, long: true };
            cues.push(open);
          }
        }
        pcs = null;
      }
      i = p + size;
    }
    return cues;
  }

  function paletteRgba(pal, bt709) {
    const out = new Uint8ClampedArray(256 * 4);
    for (let k = 0; k < 256; k++) {
      const y = pal[k * 5 + 1], cr = pal[k * 5 + 2] - 128, cb = pal[k * 5 + 3] - 128, a = pal[k * 5 + 4];
      const yy = 1.164 * (y - 16);
      const r = bt709 ? yy + 1.793 * cr : yy + 1.596 * cr;
      const g = bt709 ? yy - 0.533 * cr - 0.213 * cb : yy - 0.813 * cr - 0.391 * cb;
      const bl = bt709 ? yy + 2.112 * cb : yy + 2.018 * cb;
      out[k * 4] = r; out[k * 4 + 1] = g; out[k * 4 + 2] = bl; out[k * 4 + 3] = a;
    }
    return out;
  }

  // One object's run-length bitmap -> { width, height, data: RGBA }.
  function decodePgsObject(o) {
    const { w, h, rle } = o;
    const rgba = paletteRgba(o.palette, o.bt709);
    const data = new Uint8ClampedArray(w * h * 4);
    let x = 0, y = 0, i = 0;
    const put = (n, c) => {
      const end = Math.min(n, w - x);
      if (y >= h) return;
      if (rgba[c * 4 + 3]) {
        let at = (y * w + x) * 4;
        for (let k = 0; k < end; k++, at += 4) {
          data[at] = rgba[c * 4]; data[at + 1] = rgba[c * 4 + 1]; data[at + 2] = rgba[c * 4 + 2]; data[at + 3] = rgba[c * 4 + 3];
        }
      }
      x += end;
    };
    while (i < rle.length && y < h) {
      const v = rle[i++];
      if (v) { put(1, v); continue; }
      const f = rle[i++];
      if (f === 0) { x = 0; y += 1; continue; }                // end of line
      const flag = f >> 6;
      let n = f & 0x3f;
      if (flag & 1) n = (n << 8) | rle[i++];
      const c = flag & 2 ? rle[i++] : 0;
      put(n, c);
    }
    return { width: w, height: h, data };
  }

  // ------------------------------------------------------------------------------------------ drawing
  const SUB_STYLE = { size: 0.055, margin: 0.06, maxWidth: 0.9 };

  function textRuns(line) {
    const runs = [];
    let italic = false, bold = false, at = 0;
    const re = /<(\/?)([ib])>/g;
    let m;
    const push = (s) => { if (s) runs.push({ s: decodeEntities(s), italic, bold }); };
    while ((m = re.exec(line))) {
      push(line.slice(at, m.index));
      if (m[2] === "i") italic = !m[1];
      else bold = !m[1];
      at = re.lastIndex;
    }
    push(line.slice(at));
    return runs;
  }

  function decodeEntities(s) {
    return s.replace(/<[^>]*>/g, "").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&nbsp;/g, " ").replace(/&amp;/g, "&");
  }

  function fontFor(run, px) {
    return `${run.italic ? "italic " : ""}${run.bold ? "700" : "600"} ${px}px system-ui, "Segoe UI", Roboto, Arial, sans-serif`;
  }

  // Splits a cue's lines into the lines drawn: each a list of runs, wrapped to maxW.
  function layoutText(ctx, text, px, maxW) {
    const out = [];
    for (const line of text.split("\n")) {
      let cur = [], curW = 0;
      for (const run of textRuns(line)) {
        ctx.font = fontFor(run, px);
        for (const word of run.s.split(/(\s+)/)) {
          if (!word) continue;
          const ww = ctx.measureText(word).width;
          if (curW + ww > maxW && curW > 0 && word.trim()) {
            out.push(cur); cur = []; curW = 0;
          }
          if (!cur.length && !word.trim()) continue;
          const last = cur[cur.length - 1];
          if (last && last.italic === run.italic && last.bold === run.bold) { last.s += word; last.w += ww; }
          else cur.push({ s: word, italic: run.italic, bold: run.bold, w: ww });
          curW += ww;
        }
      }
      if (cur.length) out.push(cur);
    }
    return out;
  }

  function drawLines(ctx, lines, px, x, yTop, align) {
    const lh = px * 1.22;
    ctx.textBaseline = "alphabetic";
    ctx.lineJoin = "round";
    ctx.miterLimit = 2;
    lines.forEach((runs, k) => {
      const width = runs.reduce((s, r) => s + r.w, 0);
      let cx = align === "start" ? x : align === "end" ? x - width : x - width / 2;
      const by = yTop + lh * k + px * 0.95;
      for (const r of runs) {
        ctx.font = fontFor(r, px);
        ctx.lineWidth = Math.max(2, px * 0.17);
        ctx.strokeStyle = "rgba(0,0,0,0.92)";
        ctx.strokeText(r.s, cx, by);
        ctx.fillStyle = "#fff";
        ctx.fillText(r.s, cx, by);
        cx += r.w;
      }
    });
    return lines.length * lh;
  }

  // Draws the cues on screen into ctx over a w x h area (the video's picture): text cues stacked from the
  // bottom or placed where their settings say, PGS pictures where the stream put them. `scale` sizes text.
  function drawSubtitles(ctx, w, h, cues, opts = {}) {
    ctx.clearRect(0, 0, w, h);
    if (!cues || !cues.length) return;
    const scale = opts.scale || 1;
    const px = Math.max(10, Math.round(h * SUB_STYLE.size * scale));
    const maxW = w * SUB_STYLE.maxWidth;
    let bottom = h * (1 - SUB_STYLE.margin);
    // bottom cues: the latest drawn lowest, the earlier ones above it
    const bottoms = cues.filter((c) => !c.objects && c.line === undefined);
    for (let k = bottoms.length - 1; k >= 0; k--) {
      const c = bottoms[k];
      const lines = layoutText(ctx, c.text, px, maxW);
      const lh = px * 1.22 * lines.length;
      const x = c.position !== undefined ? (c.position / 100) * w : w / 2;
      drawLines(ctx, lines, px, x, bottom - lh, c.align || "center");
      bottom -= lh + px * 0.2;
    }
    for (const c of cues) {
      if (c.objects) {
        for (const o of c.objects) {
          const img = pgsCanvas(o);
          if (!img) continue;
          const sx = w / (c.screenW || w), sy = h / (c.screenH || h);
          ctx.drawImage(img, o.x * sx, o.y * sy, o.w * sx, o.h * sy);
        }
        continue;
      }
      if (c.line === undefined) continue;
      const lines = layoutText(ctx, c.text, px, maxW);
      const lh = px * 1.22 * lines.length;
      let y = (c.line / 100) * h;
      if (c.lineAlign === "center") y -= lh / 2;
      else if (c.lineAlign === "end") y -= lh;
      y = Math.max(0, Math.min(h - lh, y));
      const x = c.position !== undefined ? (c.position / 100) * w : w / 2;
      drawLines(ctx, lines, px, x, y, c.align || "center");
    }
  }

  function pgsCanvas(o) {
    if (o._canvas !== undefined) return o._canvas;
    if (typeof document === "undefined" && typeof OffscreenCanvas === "undefined") return (o._canvas = null);
    const img = decodePgsObject(o);
    const cv = typeof document !== "undefined" ? document.createElement("canvas") : new OffscreenCanvas(img.width, img.height);
    cv.width = img.width; cv.height = img.height;
    cv.getContext("2d").putImageData(new ImageData(img.data, img.width, img.height), 0, 0);
    o._canvas = cv;
    return cv;
  }

  // A key for "what is on screen", so a canvas is redrawn only when it changes.
  function cuesKey(cues) {
    return cues.map((c) => c.start + ":" + c.end).join("|");
  }

  // ------------------------------------------------------------------------------------------ preferences
  function localPrefs() {
    try { return Object.assign({}, DEFAULT_PREFS, JSON.parse(localStorage.getItem(PREFS_KEY) || "{}")); }
    catch (e) { return Object.assign({}, DEFAULT_PREFS); }
  }
  let prefsPromise = null;
  function loadPrefs() {
    if (!prefsPromise) {
      prefsPromise = fetch(ROUTES.prefs, { credentials: "same-origin" })
        .then((r) => (r.ok ? r.json() : null))
        .then((p) => (p ? Object.assign({}, DEFAULT_PREFS, p) : localPrefs()))
        .catch(() => localPrefs());
    }
    return prefsPromise;
  }
  function savePrefs(updates) {
    const merged = Object.assign(localPrefs(), updates);
    try { localStorage.setItem(PREFS_KEY, JSON.stringify(merged)); } catch (e) { /* not kept in this browser */ }
    prefsPromise = Promise.resolve(merged);
    return fetch(ROUTES.prefs, { method: "PUT", credentials: "same-origin", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(updates) }).then((r) => (r.ok ? r.json() : merged)).catch(() => merged)
      .then((p) => { prefsPromise = Promise.resolve(Object.assign({}, DEFAULT_PREFS, p)); return p; });
  }

  // ------------------------------------------------------------------------------------------ picking
  // The audio track to play: the preferred language's (its default-flagged one first, a commentary last), else
  // the file's default, else the first.
  function pickAudio(audio, prefs) {
    if (!audio || !audio.length) return null;
    const rank = (a) => (a.default ? 0 : 1) + (/comment/i.test(a.title || "") ? 2 : 0);
    const byLang = prefs && prefs.audio_lang ? audio.filter((a) => a.lang === prefs.audio_lang) : [];
    const pool = byLang.length ? byLang : audio;
    return pool.slice().sort((x, y) => rank(x) - rank(y) || x.n - y.n)[0].n;
  }

  // The subtitle track: with subtitles on, the preferred language's full track (else its forced one), else the
  // file's default, else the first usable. With them off, only a forced track in the audio's language - the
  // lines meant to be read whatever (signs, a foreign-language scene).
  function pickSub(subs, prefs, audioLang) {
    const usable = (subs || []).filter((s) => s.kind !== "unsupported");
    if (!usable.length) return null;
    if (!prefs || !prefs.subs_on) {
      const f = usable.find((s) => s.forced && audioLang && s.lang === audioLang);
      return f ? f.id : null;
    }
    // The full dialogue track before a signs/songs one (role from the server: titles, flags, event counts).
    const full = (list) => list.find((s) => s.role === "full") || list.find((s) => !s.forced && s.role !== "signs") || list[0];
    if (prefs.sub_lang) {
      const l = usable.filter((s) => s.lang === prefs.sub_lang);
      if (l.length) return full(l).id;
    }
    const d = usable.filter((s) => s.default && !s.forced);
    return (d.length ? full(d) : full(usable)).id;
  }

  // Would the browser play this track from the file itself? Only the file's first audio track, and only in a
  // codec it decodes.
  function nativeAudio(tracks, n) {
    const a = tracks && tracks.audio ? tracks.audio : [];
    return !a.length || (n === 0 && a[0].native);
  }

  // ------------------------------------------------------------------------------------------ the audio follower
  const mutedDesc = Object.getOwnPropertyDescriptor(root.HTMLMediaElement ? root.HTMLMediaElement.prototype : {}, "muted");

  // Makes video.muted the viewer's choice while the element's own sound is silenced underneath. Installed once
  // per element; st.external says whether the outside audio is what is heard.
  function proxyMute(video, st) {
    if (video._tracksMute || !mutedDesc) return;
    st.userMuted = mutedDesc.get.call(video);
    video._tracksMute = st;
    Object.defineProperty(video, "muted", {
      configurable: true,
      get() { return st.userMuted; },
      set(v) {
        st.userMuted = !!v;
        if (st.external) {
          if (st.audio) st.audio.muted = st.userMuted;
          video.dispatchEvent(new Event("volumechange"));
        } else mutedDesc.set.call(video, st.userMuted);
      },
    });
  }

  const LEAD_MIN = 0.5, LEAD_MAX = 4;
  class AudioFollower {
    constructor(video, opts) {
      this.video = video;
      this.urlFor = opts.urlFor;
      this.position = opts.position || (() => video.currentTime);
      this.onState = opts.onState || (() => {});
      this.st = { external: false, userMuted: false, audio: null };
      this.n = null;
      this.lead = 0.8;
      this.gen = 0;
      this.offset = 0;
      this.ready = false;
      this.timer = null;
      this.listeners = [];
      const on = (el, ev, fn) => { el.addEventListener(ev, fn); this.listeners.push([el, ev, fn]); };
      on(video, "pause", () => this.audioPause());
      on(video, "waiting", () => this.audioPause());
      on(video, "seeking", () => this.audioPause());
      on(video, "seeked", () => this.restart());
      on(video, "playing", () => this.resume());
      on(video, "loadstart", () => this.audioPause());
      on(video, "volumechange", () => { if (this.st.audio) this.st.audio.volume = video.volume; });
    }

    get external() { return this.st.external; }

    // n = an audio ordinal to play from the server, or null for the video's own sound.
    setTrack(n) {
      this.n = n;
      const v = this.video;
      if (n === null) {
        if (this.st.external) {
          this.stopAudio();
          this.st.external = false;
          if (mutedDesc) mutedDesc.set.call(v, this.st.userMuted);
        }
        this.onState("native");
        return;
      }
      proxyMute(v, this.st);
      if (!this.st.audio) {
        const a = new Audio();
        a.preload = "auto";
        a.addEventListener("error", () => { if (a.getAttribute("src")) this.onState("error"); });
        a.addEventListener("ended", () => { this.ready = false; });
        this.st.audio = a;
      }
      this.st.external = true;
      if (mutedDesc) mutedDesc.set.call(v, true);
      this.st.audio.muted = this.st.userMuted;
      this.st.audio.volume = v.volume;
      this.restart();
    }

    audioPause() {
      if (this.st.audio && this.st.external) this.st.audio.pause();
    }

    resume() {
      if (!this.st.external) return;
      const a = this.st.audio;
      if (this.ready && a && a.getAttribute("src")) {
        const d = this.drift();
        if (Math.abs(d) < 0.3) { a.play().catch(() => {}); this.tick(); return; }
      }
      this.restart();
    }

    drift() {
      const a = this.st.audio;
      return (this.position() - this.offset) - a.currentTime;     // > 0: the audio is behind
    }

    // A new stream that starts `lead` seconds ahead of the video and is held until the video gets there.
    restart() {
      if (!this.st.external || this.n === null) return;
      const v = this.video, a = this.st.audio;
      const gen = ++this.gen;
      this.ready = false;
      clearTimeout(this.waitTimer);
      a.pause();
      const now = this.position();
      if (!isFinite(now)) return;
      const t0 = Math.max(0, now + (v.paused ? 0 : this.lead));
      this.offset = t0;
      const asked = performance.now();
      a.src = this.urlFor(this.n, t0);
      this.onState("loading");
      const onReady = () => {
        if (gen !== this.gen) return;
        a.removeEventListener("canplay", onReady);
        this.lead = Math.min(LEAD_MAX, Math.max(LEAD_MIN, (performance.now() - asked) / 1000 * 1.5 + 0.15));
        this.ready = true;
        this.onState("playing");
        if (v.paused) return;
        const wait = (t0 - this.position()) / (v.playbackRate || 1);
        if (wait < -0.25) { this.restart(); return; }               // took longer than the lead: again, with more
        this.waitTimer = setTimeout(() => {
          if (gen !== this.gen || v.paused) return;
          a.playbackRate = v.playbackRate || 1;
          a.play().catch(() => {});
          this.tick();
        }, Math.max(0, wait * 1000));
      };
      a.addEventListener("canplay", onReady);
      a.load();
    }

    // Every 250 ms while playing: nudge the audio's rate to close a small drift, start again on a large one.
    tick() {
      clearInterval(this.timer);
      this.timer = setInterval(() => {
        const v = this.video, a = this.st.audio;
        if (!this.st.external || !a || v.paused || a.paused || !this.ready) return;
        const d = this.drift();
        const rate = v.playbackRate || 1;
        if (Math.abs(d) > 0.6) { this.restart(); return; }
        a.playbackRate = Math.abs(d) > 0.025 ? rate * (1 + Math.max(-0.06, Math.min(0.06, d * 0.6))) : rate;
      }, 250);
    }

    stopAudio() {
      this.gen += 1;
      clearInterval(this.timer);
      clearTimeout(this.waitTimer);
      const a = this.st.audio;
      if (a) { a.pause(); a.removeAttribute("src"); try { a.load(); } catch (e) { /* gone */ } }
      this.ready = false;
    }

    dispose() {
      this.stopAudio();
      for (const [el, ev, fn] of this.listeners) el.removeEventListener(ev, fn);
      this.listeners = [];
    }
  }

  // ------------------------------------------------------------------------------------------ a session
  const qs = (o) => new URLSearchParams(o).toString();

  function attach(video, opts) {
    // A player that does not know where the file lives names it its own way (the watch-together visitor:
    // routes under the room's invite link, query {entry}). localOnly: no account to keep the choices in.
    const routes = opts.routes || ROUTES;
    const file = opts.query || { root: opts.root || "", path: opts.path };
    const remembered = (updates) => { if (!opts.localOnly) savePrefs(updates); };
    const onChange = opts.onChange || (() => {});
    const position = opts.position || (() => video.currentTime);
    const s = {
      tracks: null, audioN: null, subId: null, subsOn: false, subKind: null, cues: [], subState: "", audioState: "",
      prefs: null, disposed: false,
      activeCues: (t) => (s.subId ? activeCues(s.cues, t) : []),
    };
    const follower = new AudioFollower(video, {
      position,
      urlFor: (n, t) => `${routes.audio}?${qs({ ...file, n: String(n), t: t.toFixed(3) })}`,
      onState: (st) => { s.audioState = st; onChange(s); },
    });
    s.follower = follower;

    let subGen = 0;
    const loadSub = async (id) => {
      const gen = ++subGen;
      s.cues = [];
      s.subKind = null;
      if (!id) { s.subState = ""; onChange(s); return; }
      const sub = s.tracks.subtitles.find((x) => x.id === id);
      s.subKind = sub ? sub.kind : null;
      s.subState = "loading";
      onChange(s);
      for (let attempt = 0; attempt < 2400 && gen === subGen && !s.disposed; attempt++) {
        let r;
        try {
          r = await fetch(`${routes.sub}?${qs({ ...file, id })}`, { credentials: "same-origin" });
        } catch (e) { s.subState = "error"; onChange(s); return; }
        if (gen !== subGen) return;
        if (r.status === 202) {
          s.subState = "extracting";
          onChange(s);
          await new Promise((res) => setTimeout(res, 1500));
          continue;
        }
        if (!r.ok) {
          let why = `HTTP ${r.status}`;
          try { why = (await r.json()).error || why; } catch (e) { /* not JSON */ }
          s.subState = "error: " + why;
          onChange(s);
          return;
        }
        if (sub && sub.kind === "picture") s.cues = parsePgs(new Uint8Array(await r.arrayBuffer()));
        else s.cues = parseVtt(await r.text());
        if (gen !== subGen) return;
        s.subState = "ready";
        onChange(s);
        return;
      }
    };

    s.setAudio = (n, remember = true) => {
      s.audioN = n;
      // alwaysStream: the video is not the file the tracks are of (a 3D copy), so its own sound is not the track.
      follower.setTrack(!opts.alwaysStream && nativeAudio(s.tracks, n) ? null : n);
      if (remember) {
        const a = s.tracks.audio.find((x) => x.n === n);
        if (a && a.lang !== "und") remembered({ audio_lang: a.lang });
      }
      onChange(s);
    };
    s.setSub = (id, remember = true) => {
      s.subId = id;
      s.subsOn = !!id;
      loadSub(id);
      if (remember) {
        const sub = id && s.tracks.subtitles.find((x) => x.id === id);
        const up = { subs_on: !!id };
        if (sub && sub.lang !== "und") up.sub_lang = sub.lang;
        remembered(up);
      }
      onChange(s);
    };
    // The on/off toggle: on picks the preferred track again (or the last one shown).
    s.setSubsOn = (on) => {
      if (!on) { s.lastSub = s.subId || s.lastSub; s.setSub(null); return; }
      const prefs = Object.assign({}, s.prefs || DEFAULT_PREFS, { subs_on: true });
      const id = s.lastSub || pickSub(s.tracks.subtitles, prefs, null);
      if (id) s.setSub(id);
    };
    s.dispose = () => { s.disposed = true; subGen += 1; follower.dispose(); follower.setTrack(null); };

    s.ready = (async () => {
      const [tracks, prefs] = await Promise.all([
        fetch(`${routes.tracks}?${qs(file)}`, { credentials: "same-origin" })
          .then((r) => (r.ok ? r.json() : null)).catch(() => null),
        opts.localOnly ? localPrefs() : loadPrefs(),
      ]);
      if (s.disposed || !tracks) { s.tracks = tracks || { audio: [], subtitles: [] }; onChange(s); return s; }
      s.tracks = tracks;
      s.prefs = prefs;
      const n = pickAudio(tracks.audio, prefs);
      if (n !== null) s.setAudio(n, false);
      const a = tracks.audio.find((x) => x.n === n);
      const id = pickSub(tracks.subtitles, prefs, a ? a.lang : null);
      if (id) s.setSub(id, false);
      else onChange(s);
      return s;
    })();
    return s;
  }

  const api = { ROUTES, parseVtt, activeCues, parsePgs, decodePgsObject, drawSubtitles, cuesKey, pickAudio, pickSub,
    nativeAudio, loadPrefs, savePrefs, AudioFollower, attach, DEFAULT_PREFS };
  root.MediaTracks = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : window);
