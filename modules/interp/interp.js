// Smooth motion (frame interpolation) in the preview player, and its part of
// the player's settings menu: on or off, the screen's rate, the bandwidth cap.
//
// With Smooth motion on, a video is not played from its file: the vision worker
// generates in-between frames with Lossless Scaling frame generation, encodes
// them on the GPU and keeps them as 2-second segments on disk (this module's
// server/__init__.py). The player plays those segments through
// Media Source Extensions, so anything already made - the loop, a seek back,
// the next visit - plays at once. Where that cannot work (no MSE, codec not
// supported) the older live stream from /api/media/interp/stream is the
// fallback. The output rate is this screen's own rate: a 25 fps video on a
// 120 Hz screen plays at 120 fps (4.8x), so every frame is on screen equally
// long - a whole multiple (4x = 100 fps there) showed every fifth frame twice,
// a judder, and a variable-refresh screen does not come down to meet it:
// browsers composite at the screen's full rate (user, 2026-09-25).
// A screen no faster than the video gets the original file.
//
// Both settings are stored per device (localStorage), not per account: whether
// a screen runs at 144 Hz and how much a connection carries are properties of
// where someone is watching, not of who they are.
//
// Segments carry the file's own timeline, so seeking and looping are native.
// The live stream starts at the position asked for and has no length of its
// own, so there the video carries el._timeline for the control bar (player.js
// playbackPosition) and a seek asks for a new stream from there.
//
// Needs player.js (startPlayback, setPreviewEnhancement, playbackPosition,
// infoRequestUrl) and js/player-video.js, which calls applySmoothMotion and
// renderSmoothSettings when they are there.

const interpRoutes = { config: '/api/media/interp/config', stream: '/api/media/interp/stream',
  seg: '/api/media/interp/seg', complete: '/api/media/interp/complete',
  download: '/api/media/interp/download' };
const SMOOTH_MOTION_KEY = 'playerSmoothMotion';     // '1' = on
const BANDWIDTH_KEY = 'playerBandwidthMbps';        // a number; 0 = Max (no cap)

let interpConfig = null;
let interpConfigAt = 0;

function loadInterpConfig() {
  if (interpConfig && Date.now() - interpConfigAt < 30000) return Promise.resolve(interpConfig);
  return fetch(interpRoutes.config)
    .then((r) => (r.ok ? r.json() : interpConfig))
    .then((c) => { interpConfig = c; interpConfigAt = Date.now(); return c; })
    .catch(() => interpConfig);
}

function smoothMotionWanted() {
  return storedSetting(SMOOTH_MOTION_KEY) === '1';
}

// The stored cap if the server still offers it, else the server's default.
function bandwidthCap(cfg) {
  const offered = (cfg && cfg.bitrates_mbps) || [0];
  const stored = storedSetting(BANDWIDTH_KEY);
  if (stored !== null && offered.includes(Number(stored))) return Number(stored);
  return cfg && offered.includes(cfg.default_mbps) ? cfg.default_mbps : offered[0];
}

function bandwidthLabel(mbps) {
  return mbps ? `${mbps} Mbit/s` : 'Max (no cap)';
}

// {hz: what to plan with, measured: whether that is the measured rate,
//  now: what this window renders at right now, null until it is known}.
async function displayHz() {
  const set = displayHzSetting();
  if (set !== 'auto') return { hz: set, measured: false, now: measuredHz() };
  const hz = measuredHz() || await measureDisplayHz();
  return { hz, measured: true, now: measuredHz() || hz };
}

// What Smooth motion would do for this video on this screen: {out} (frames a
// second) or {reason}. The output is the screen's rate, or an even fraction of
// it when the server's ceiling (or 16x the video) is lower - a 360 Hz screen
// gets 180 fps, each frame shown twice - so every frame stays equally long.
const SMOOTH_MIN_RATIO = 1.1;     // server/__init__.py INTERP_MIN_RATIO: less barely moves
const SMOOTH_MAX_RATIO = 16;      // server/__init__.py INTERP_MAX_RATIO

const formatRatio = (r) => `${Math.round(r * 100) / 100}×`;

async function planSmoothMotion(video) {
  const st = video._smooth;
  const cfg = await loadInterpConfig();
  if (!cfg) return { reason: 'the server did not answer' };
  if (!cfg.available) return { reason: cfg.reason || 'not available' };
  if (!st.info) {
    try {
      const r = await fetch(infoRequestUrl(st.f));
      st.info = r.ok ? await r.json() : {};
    } catch (e) {
      st.info = {};
    }
  }
  const fps = Number(st.info.fps) || 0;
  if (!fps) return { reason: 'the frame rate of this video is unknown' };
  const screen = await displayHz();
  st.hz = screen.hz;
  const k = Math.max(1, Math.ceil(st.hz / (cfg.max_output_fps || 240) - 1e-9),
    Math.ceil(st.hz / (fps * SMOOTH_MAX_RATIO) - 1e-9));
  const out = Math.round((st.hz / k) * 1000) / 1000;
  if (out < fps * SMOOTH_MIN_RATIO) {
    return { reason: `this screen ${screen.measured ? 'measured' : 'is set to'} ${st.hz} Hz, `
      + `${out > fps ? 'barely' : 'not'} faster than the video's ${formatFps(fps)} fps`
      + (screen.measured ? ' - if it can do more, set Screen refresh in the ⚙ menu' : '') };
  }
  return { out };
}

// The screen can change under a running stream: the window moved to another
// monitor, or that monitor's rate changed. While the rate is measured (Auto),
// a new rate that holds for two checks re-plans the stream from the same
// place; a rate the viewer set by hand is left alone.
const HZ_WATCH_MS = 2000;
let hzWatch = null;

function watchScreenRate(video) {
  clearInterval(hzWatch);
  let settled = 0;
  hzWatch = setInterval(async () => {
    const st = video._smooth;
    if (!video.isConnected || !st || !st.active) { clearInterval(hzWatch); hzWatch = null; return; }
    if (displayHzSetting() !== 'auto' || video.paused) { settled = 0; return; }
    const now = measuredHz(60);
    if (!now || now === st.hz) { settled = 0; return; }
    if ((settled += 1) < 2) return;
    settled = 0;
    forgetHz();                                      // the old screen's frames are no evidence
    const was = st.out;
    const plan = await planSmoothMotion(video);      // also updates st.hz
    if (!video.isConnected || !st.active) return;
    if (plan.out && plan.out !== was) applySmoothMotion(video, playbackPosition(video));
    else if (!plan.out) {
      st.reason = plan.reason;
      setPreviewEnhancement('interpolation', { note: `Smooth motion: off - ${plan.reason}` });
      playOriginal(video, playbackPosition(video));
    }
  }, HZ_WATCH_MS);
}

// ------------------------------------------------------------ segment playback --
// The server keeps interpolated video as 2-second segments on disk
// (/api/media/interp/seg), so what was made once plays at once: looping, seeking
// back, the next visit. The segments carry the file's own timeline, so the
// element's currentTime is the file's time and seeking and looping are native.
const SEG_KEEP_BEHIND_S = 10;    // on a full buffer, drop what lies further behind

function segUrl(st, mbps, name, extra = '') {
  const q = new URLSearchParams({ root: st.f.root || '', path: st.f.path, o: String(st.out),
    mbps: String(mbps), name });
  return `${interpRoutes.seg}?${q}${extra}`;
}

// A file of the segment cache. 503 means "still being made": ask again.
async function fetchSegmentFile(url, signal, asJson = false) {
  for (let attempt = 0; attempt < 8; attempt++) {
    const r = await fetch(url, { signal });
    if (r.ok) return asJson ? r.json() : r.arrayBuffer();
    if (r.status !== 503) {
      const err = new Error(`HTTP ${r.status}`);
      err.status = r.status;
      throw err;
    }
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  throw new Error('the server is still making this part - try again in a moment');
}

// appendBuffer / remove as promises.
function bufferOp(sb, op) {
  return new Promise((resolve, reject) => {
    const done = () => { cleanup(); resolve(); };
    const fail = () => { cleanup(); reject(new Error('the browser rejected the video data')); };
    const cleanup = () => {
      sb.removeEventListener('updateend', done);
      sb.removeEventListener('error', fail);
    };
    sb.addEventListener('updateend', done);
    sb.addEventListener('error', fail);
    try { op(); } catch (e) { cleanup(); reject(e); }
  });
}

// Whether segment [start, start + dur) is in the buffer - judged by its first
// half (dur is that segment's real length).
function segmentBuffered(sb, start, dur) {
  const b = sb.buffered;
  for (let i = 0; i < b.length; i++) {
    if (b.start(i) <= start + 0.05 && b.end(i) >= start + dur * 0.5) return true;
  }
  return false;
}

async function startSmoothSegments(video, at, run) {
  const st = video._smooth;
  const cfg = interpConfig || {};
  const mbps = bandwidthCap(cfg);
  const fps = Number(st.info.fps);
  // Where the viewer starts, so the server makes that segment first.
  const guess = Math.floor((at * fps) / Math.max(1, Math.round(2 * fps)));
  const meta = await fetchSegmentFile(segUrl(st, mbps, 'meta.json', `&from=${guess}`), run.abort.signal, true);
  const mime = `video/mp4; codecs="${meta.video_codec}${meta.audio_codec ? `, ${meta.audio_codec}` : ''}"`;
  // Every wait here can outlast the video: the viewer moves on while the worker
  // is still making the first segment. A player no longer in the page must not
  // get a source (its metadata then sized the NEXT item - media.js previewBuild),
  // start playing unseen, or put its rows in the next item's details panel.
  const gone = () => run.stopped || !video.isConnected;
  if (gone()) return;
  if (!window.MediaSource || !MediaSource.isTypeSupported(mime)) {
    throw new Error(`this browser cannot play ${mime}`);
  }
  const segDur = (meta.segment_frames * meta.fps[1]) / meta.fps[0];
  // For the stats panel: what is playing, and every segment fetched.
  st.meta = meta;
  st.segDur = segDur;
  // What the server made: the asked-for rate, unless its ceiling cut it down
  // (segments made before exact rates only say mult).
  st.madeFps = meta.out_fps ? meta.out_fps[0] / meta.out_fps[1] : fps * (Number(meta.mult) || st.out / fps);
  st.net = [];
  let total = meta.segments;
  const ms = new MediaSource();
  const objectUrl = URL.createObjectURL(ms);
  st.active = true;
  st.mode = 'segments';
  video._timeline = null;        // the segments carry the file's own timeline
  video.loop = st.loop !== false;   // native: the start is buffered before the end is reached
  video.src = objectUrl;
  await new Promise((resolve) => ms.addEventListener('sourceopen', resolve, { once: true }));
  if (gone()) { URL.revokeObjectURL(objectUrl); return; }
  ms.duration = meta.duration;
  const sb = ms.addSourceBuffer(mime);
  const init = await fetchSegmentFile(segUrl(st, mbps, 'init.mp4'), run.abort.signal);
  await bufferOp(sb, () => sb.appendBuffer(init));
  if (gone()) { URL.revokeObjectURL(objectUrl); return; }
  if (at > 0) video.currentTime = at;
  startPlayback(video);
  const shown = {
    title: 'Smooth motion',
    rows: [
      ['Frame rate', `${formatFps(fps)} → ${formatFps(st.madeFps)} fps (${formatRatio(st.madeFps / fps)}, `
        + `screen ${st.hz} Hz)`],
      ['Bandwidth cap', bandwidthLabel(mbps)],
      ['Engine', cfg.engine || 'Lossless Scaling frame generation'],
      ['Kept', 'on the server in segments - loops, seeks back and later visits play from there'],
    ],
  };
  setPreviewEnhancement('interpolation', shown);
  offerSmoothDownload(video, shown);

  // A seek makes whatever is being fetched pointless: abort it, fetch for the
  // new position next.
  const onSeeking = () => {
    run.abort.abort();
    run.abort = new AbortController();
  };
  video.addEventListener('seeking', onSeeking);
  const alive = () => !run.stopped && video.isConnected && video.src === objectUrl
    && ms.readyState !== 'closed';
  // Real segment lengths: the last one ends with the file and can be a fraction
  // of the others (0.33 s in a test), which a "half a segment" rule never saw.
  const segLen = (i) => Math.max(0.05, Math.min(segDur, meta.duration - i * segDur));
  // The last segment is judged by having been appended, not by its length:
  // meta.duration is the longer track's, and sb.buffered only reaches as far as
  // BOTH tracks do. A video whose audio runs on past its last frame (12.05 s of
  // picture, 12.17 s of sound) never buffered "half" of its 0.17 s last segment,
  // so the end was never declared, playback stopped before the loop and that
  // segment was fetched again and again.
  const appended = new Set();
  const lastBuffered = () => (appended.has(total - 1) && segmentBuffered(sb, (total - 1) * segDur, 0.001))
    || segmentBuffered(sb, (total - 1) * segDur, segLen(total - 1));
  const isBuffered = (i) => (i === total - 1 ? lastBuffered() : segmentBuffered(sb, i * segDur, segLen(i)));
  const markEnd = () => {
    // The end must be declared for the element to reach it and loop; appending
    // again (the start, for the loop) reopens the source, so this repeats.
    if (lastBuffered() && ms.readyState === 'open' && !sb.updating) {
      try { ms.endOfStream(); } catch (e) { /* not in a state to end - next time */ }
    }
  };
  try {
    while (alive()) {
      const t = video.currentTime;
      const cur = Math.min(total - 1, Math.max(0, Math.floor(t / segDur)));
      const want = [];
      for (let i = cur; i < total && i * segDur < t + SEG_AHEAD_S; i++) want.push(i);
      if ((total - cur) * segDur < SEG_AHEAD_S) {
        for (let i = 0; i < 2 && i < cur; i++) want.push(i);      // the loop's start
      }
      const next = want.find((i) => !isBuffered(i));
      if (next === undefined) {
        markEnd();
        await new Promise((resolve) => setTimeout(resolve, 250));
        continue;
      }
      let data;
      try {
        const t0 = performance.now();
        data = await fetchSegmentFile(segUrl(st, mbps, `seg_${String(next).padStart(5, '0')}.m4s`),
          run.abort.signal);
        const now = performance.now();
        st.net.push({ t: now, bytes: data.byteLength, ms: now - t0, index: next });
        if (st.net.length > 200) st.net.shift();
      } catch (e) {
        if (e.name === 'AbortError') continue;                    // a seek; go again
        if (e.status === 404 && next === total - 1 && next > 0) { // the estimate ran one over
          total = next;
          continue;
        }
        throw e;
      }
      if (!alive()) break;
      try {
        await bufferOp(sb, () => sb.appendBuffer(data));
      } catch (e) {
        if (e.name !== 'QuotaExceededError') throw e;
        // The browser's buffer is full: drop what is well behind (but not the
        // loop's start) and what is far ahead, then try once more.
        const now = video.currentTime;
        const behind = now - SEG_KEEP_BEHIND_S;
        if (behind > 2 * segDur) await bufferOp(sb, () => sb.remove(2 * segDur, behind));
        await bufferOp(sb, () => sb.remove(now + SEG_AHEAD_S * 2, Infinity));
        appended.clear();                          // the removals may have taken any of them
        await bufferOp(sb, () => sb.appendBuffer(data));
      }
      appended.add(next);
      markEnd();
    }
  } finally {
    video.removeEventListener('seeking', onSeeking);
    URL.revokeObjectURL(objectUrl);
  }
}

// ------------------------------------------------------------ download --
// "Download smooth motion" (the details panel here, the context menu in
// media.js) where it costs no generating: the whole video is already on the
// server at the rate and bandwidth cap this device plays - or would play, with
// Smooth motion off. -> {url, name, fps}, or null.
async function cachedSmoothDownload(f, playing) {
  if (interpRoutes.cacheOnly) return null;           // public share pages
  const out = playing && playing.active ? playing.out
    : (await planSmoothMotion({ _smooth: { f, info: null } })).out;
  if (!out) return null;
  const q = new URLSearchParams({ root: f.root || '', path: f.path, o: String(out),
    mbps: String(bandwidthCap(interpConfig)) });
  try {
    const r = await fetch(`${interpRoutes.complete}?${q}`);
    const data = r.ok ? await r.json() : null;
    return data && data.complete
      ? { url: `${interpRoutes.download}?${q}`, name: data.name, fps: data.fps } : null;
  } catch (e) {
    return null;
  }
}

// Adds the button to the Smooth motion section once the server has everything,
// which for a first viewing is some way into it: asked again while it plays.
const COMPLETE_POLL_MS = 10000;

async function offerSmoothDownload(video, entry) {
  const st = video._smooth;
  const offer = (st.offer = (st.offer || 0) + 1);    // a restart asks for itself
  if (typeof downloadFile !== 'function') return;    // only the library page has downloads
  const current = () => st.offer === offer && st.active && video.isConnected;
  while (current()) {
    if (document.visibilityState === 'visible') {
      const found = await cachedSmoothDownload(st.f, st);
      if (!current()) return;
      if (found) {
        setPreviewEnhancement('interpolation', { ...entry, actions: [{ label: 'Download smooth motion',
          title: found.name, onClick: () => downloadFile(found.url, found.name) }] });
        return;
      }
    }
    await new Promise((resolve) => setTimeout(resolve, COMPLETE_POLL_MS));
  }
}

// ---- the library page's context menu (js/media.js calls these; its helpers draw the rows) ----

// "video.mp4" playing Smooth motion at 119.88 fps -> "video.smooth-119.88fps.mp4":
// the name /api/media/interp/download gives the attachment too.
function smoothMotionFileName(name, fps) {
  const dot = name.lastIndexOf('.');
  return `${dot > 0 ? name.slice(0, dot) : name}.smooth-${formatFps(fps)}fps.mp4`;
}

// Same o (output fps) and mbps (bandwidth cap) the preview is playing with
// (segUrl), so the download reuses whatever is already cached
// on the vision worker instead of making a different variant.
function smoothMotionDownloadUrl(item, st) {
  const q = new URLSearchParams({ root: item.root || '', path: item.path,
    o: String(st.out), mbps: String(bandwidthCap(interpConfig)) });
  return `/api/media/interp/download?${q}`;
}

function addSmoothMotionMenuItem(menu, item, fps, url, name) {
  return addContextMenuItem(menu, `Download smooth motion (${formatFps(fps)} fps)`,
    () => downloadFile(url, name));
}

// Smooth motion not playing: the same entry, but only once the server says the
// whole video already exists that way (cachedSmoothDownload). The
// menu is open by then; `shown` tells this opening from a later one.
async function addCachedSmoothMenuItem(menu, after, item) {
  const shown = menu.firstChild;
  const found = await cachedSmoothDownload(item);
  if (!found || menu.firstChild !== shown || !after.isConnected || !contextMenuIsOpen()) return;
  after.textContent = 'Download original';
  after.after(addSmoothMotionMenuItem(menu, item, found.fps, found.url, found.name));
  const rect = menu.getBoundingClientRect();           // one row taller: stay on screen
  if (rect.bottom > window.innerHeight - 8) {
    menu.style.top = Math.max(4, window.innerHeight - rect.height - 8) + 'px';
  }
}

// Segments where the browser can play them, else the live stream. A run that
// was stopped on purpose (switched off, another cap, the next file) falls back
// to nothing.
function startSmooth(video, at) {
  const st = video._smooth;
  stopSegments(st);
  const run = { stopped: false, abort: new AbortController() };
  st.run = run;
  startSmoothSegments(video, at, run).catch((err) => {
    if (run.stopped || !video.isConnected) return;    // the viewer moved on: nothing to fall back to
    const pos = st.mode === 'segments' ? video.currentTime : at;
    stopSegments(st);
    if (interpRoutes.cacheOnly) {
      st.reason = 'this rendition is not cached';
      playOriginal(video, pos);
      return;
    }
    console.warn('Smooth motion segments failed, using the live stream:', err);
    startSmoothStream(video, pos);
  });
}

function startSmoothStream(video, at) {
  if (!video.isConnected) return;                    // see startSmoothSegments' gone()
  const st = video._smooth;
  stopSegments(st);
  st.mode = 'stream';
  st.madeFps = st.out;
  const cfg = interpConfig || {};
  const mbps = bandwidthCap(cfg);
  const duration = Number(st.info && st.info.duration) || NaN;
  if (isFinite(duration)) at = Math.max(0, Math.min(at, duration - 0.5));
  st.active = true;
  st.failedAt = null;
  // The server loops the stream itself (loop=1): starting a new one at the end
  // cost over a second of black while the encoder came up again. video.loop
  // stays off - the stream has no end to loop at; 'ended' is only a fallback.
  video.loop = false;
  // A player that plays once (the watch site: playPreviewVideo opts.loop false)
  // asks for a stream that ends with the file.
  const loops = st.loop !== false;
  video._timeline = { offset: at, duration, loop: loops, seek: (t) => startSmoothStream(video, t) };
  const q = new URLSearchParams({ root: st.f.root || '', path: st.f.path, t: at.toFixed(2),
    o: String(st.out), mbps: String(mbps), loop: loops ? '1' : '0' });
  video.src = `${interpRoutes.stream}?${q}`;
  startPlayback(video);
  const fps = Number(st.info.fps);
  setPreviewEnhancement('interpolation', {
    title: 'Smooth motion',
    rows: [
      ['Frame rate', `${formatFps(fps)} → ${formatFps(st.out)} fps (${formatRatio(st.out / fps)}, screen ${st.hz} Hz)`],
      ['Bandwidth cap', bandwidthLabel(mbps)],
      ['Engine', cfg.engine || 'Lossless Scaling frame generation'],
    ],
  });
}

// Decide and start. `generation` drops a decision that finished after the
// viewer already changed the setting again.
async function applySmoothMotion(video, at) {
  const st = video._smooth;
  const generation = ++st.generation;
  setPreviewEnhancement('interpolation', { note: 'Smooth motion: starting…' });
  const plan = await planSmoothMotion(video);
  if (generation !== st.generation || !video.isConnected) return;
  if (!plan.out) {
    st.reason = plan.reason;
    setPreviewEnhancement('interpolation', { note: `Smooth motion: off - ${plan.reason}` });
    playOriginal(video, at);
    return;
  }
  st.out = plan.out;
  st.reason = '';
  startSmooth(video, at);
  watchScreenRate(video);
}

// ------------------------------------------------------------ settings menu --
// This feature's part of the gear menu (player-video.js renderPlayerSettings).
function renderSmoothSettings(menu, video, config, heading, note, rerender) {
  const cfg = config || { bitrates_mbps: [0], default_mbps: 0, available: false,
    reason: 'the server did not answer' };
  const st = video._smooth;

  heading('Smooth motion');
  menu.appendChild(segmentedChoice([['Off', false], ['On', true]], smoothMotionWanted(), (on) => {
    storeSetting(SMOOTH_MOTION_KEY, on ? '1' : '0');
    const at = playbackPosition(video);
    if (on) {
      applySmoothMotion(video, at).then(rerender);
    } else {
      st.generation++;
      setPreviewEnhancement('interpolation', null);
      if (st.active) playOriginal(video, at);
    }
    rerender();
  }));
  if (!cfg.available) {
    note(`Not available: ${cfg.reason}`);
  } else if (st.active) {
    const fps = Number(st.info.fps);
    const made = st.madeFps || st.out;
    note(`${formatFps(fps)} → ${formatFps(made)} fps (${formatRatio(made / fps)}) on this ${st.hz} Hz screen`);
  } else if (smoothMotionWanted() && st.reason) {
    note(`Playing the original: ${st.reason}`);
  } else {
    note(interpRoutes.cacheOnly ? 'Plays cached Smooth motion when available; otherwise plays the original.'
      : 'Generates in-between frames on the server so motion is as smooth as this screen allows.');
  }

  heading('Screen refresh');
  const hzNow = displayHzSetting();
  menu.appendChild(segmentedChoice([['Auto', 'auto'], ...DISPLAY_HZ_CHOICES.map((h) => [String(h), h])], hzNow,
    (h) => {
      storeSetting(DISPLAY_HZ_KEY, String(h));
      // A new rate means a new output rate (or none): decide again from here.
      if (smoothMotionWanted()) applySmoothMotion(video, playbackPosition(video)).then(rerender);
      rerender();
    }));
  // What this window renders at right now - the screen it is on, not the main
  // one - so a rate set by hand can be seen to disagree with it.
  measureDisplayHz().then((hz) => {
    const n = menu.querySelector('.player-settings-hz-note');
    if (!n) return;
    if (hzNow === 'auto') {
      n.textContent = `This window renders at ${hz} Hz now, and Smooth motion follows it - `
        + 'the screen it is on, not the main one. A phone that idles at 60 Hz can measure low '
        + 'while nothing moves; then pick the real rate.';
    } else if (hz !== hzNow) {
      n.textContent = `Set to ${hzNow} Hz, but this window renders at ${hz} Hz now, so only ${hz} `
        + 'frames a second can reach the screen. If the screen really is faster, it is the browser '
        + 'painting this window at another rate: it reads the refresh rate when it starts, so restart '
        + 'it after changing one, keep the window on this screen, and make this screen the main one.';
    } else {
      n.textContent = `Set to ${hzNow} Hz, which is what this window renders at now.`;
    }
  });
  note('Measuring…');
  menu.lastChild.classList.add('player-settings-hz-note');

  heading('Bandwidth cap (Mbit/s)');
  const offered = cfg.bitrates_mbps || [0];
  menu.appendChild(segmentedChoice(offered.map((m) => [m ? String(m) : 'Max', m]), bandwidthCap(cfg), (m) => {
    storeSetting(BANDWIDTH_KEY, String(m));
    if (st.active) startSmooth(video, playbackPosition(video));   // new cap from here on
    rerender();
  }));
  note('Limits Smooth motion streams. Without Smooth motion the file is sent as it is stored.');
}
