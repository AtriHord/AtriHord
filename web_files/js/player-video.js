// Plays a video in the preview players - the library, the music page's song
// videos, the watch site, share pages - and what belongs to every video there:
// the settings menu behind the gear, "Stats for nerds", and how fast this
// window's screen really is.
//
// It plays the file itself. Smooth motion (frame interpolation, the module interp)
// is loaded after this file and takes over from playPreviewVideo when the
// viewer has it on; without it everything here works on its own. What the two
// share about one video is video._smooth: the item (f), whether a smoothed
// stream is playing (active) and how (mode).
//
// The settings are stored per device (localStorage), not per account: whether
// a screen runs at 144 Hz and how much a connection carries are properties of
// where someone is watching, not of who they are.
//
// Needs player.js (startPlayback, setPreviewEnhancement, playbackPosition,
// infoRequestUrl).

// localStorage throws in some private modes; the defaults are fine there.
function storedSetting(key) {
  try { return localStorage.getItem(key); } catch (e) { return null; }
}
function storeSetting(key, value) {
  try { localStorage.setItem(key, value); } catch (e) { /* not remembered, still applied */ }
}

function formatFps(fps) {
  return String(Math.round(fps * 100) / 100);
}

// The screen's refresh rate: the spacing of this window's animation frames,
// measured over a rolling window while a video plays, NOT once per page. It is
// the rate the window really renders at, on whichever monitor it sits - a
// window on a 240 Hz screen beside a 120 Hz main screen, or a monitor whose
// rate was just changed, is followed within seconds (user, 2026-09-20: a video
// delivered at 240 fps was shown at 120). Phones with adaptive refresh run the
// browser at 60 Hz while a page is idle and only speed up for motion (a 144 Hz
// phone measured 60, user 2026-09-18) - hence measuring WHILE PLAYING, and the
// viewer can still set the rate per device. A set rate is never overridden,
// only shown beside the measured one.
const DISPLAY_HZ_KEY = 'playerDisplayHz';            // 'auto' or a number
const DISPLAY_HZ_CHOICES = [60, 90, 100, 120, 144, 165, 240];
const HZ_GAPS = 150;                                 // frame gaps kept (about 1 s at 144 Hz)

function displayHzSetting() {
  const v = Number(storedSetting(DISPLAY_HZ_KEY));
  return DISPLAY_HZ_CHOICES.includes(v) ? v : 'auto';
}

const hzGaps = [];
let hzTicking = false;
let hzLast = null;
let hzUntil = 0;

// Measuring costs one callback per frame, so it runs while a video plays -
// which is also when an adaptive screen runs at its full rate - and for a
// moment whenever someone asks (opening the menu, planning a stream). Any
// playing video Smooth motion looks after counts - the library preview's and
// the music page's song video, which the rate was never measured for.
function hzWanted() {
  if (performance.now() < hzUntil) return true;
  if (document.visibilityState !== 'visible') return false;
  for (const v of document.querySelectorAll('video')) {
    if (!v.paused && (v._smooth || v.closest('#mediaPreviewBody'))) return true;
  }
  return false;
}

function hzTick(now) {
  if (hzLast !== null) {
    const gap = now - hzLast;
    if (gap > 0.4 && gap < 250) {                    // a tab coming back skips a long gap
      hzGaps.push(gap);
      if (hzGaps.length > HZ_GAPS) hzGaps.shift();
    }
  }
  hzLast = now;
  if (!hzWanted()) { hzTicking = false; hzLast = null; return; }
  requestAnimationFrame(hzTick);
}

function measureFor(seconds) {
  hzUntil = Math.max(hzUntil, performance.now() + seconds * 1000);
  if (hzTicking) return;
  hzTicking = true;
  hzLast = null;
  requestAnimationFrame(hzTick);
}

// Playback starting, or the tab coming back while something plays, is when
// measuring should run again: the ticker stops itself whenever nothing plays.
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') measureFor(0); });
document.addEventListener('play', () => measureFor(0), true);

// Rates screens run at. The output rate IS the measured rate, so it snaps to
// the nearest of these only when that is within 5% (59.94 -> 60, 101.3 -> 100)
// and is otherwise taken as it is: a 100 Hz TV read as 90 or 120 would judder.
const KNOWN_HZ = [48, 50, 60, 72, 75, 85, 90, 100, 110, 120, 144, 155, 160, 165, 170, 175, 180,
  200, 240, 280, 300, 360];
const snapHz = (hz) => {
  const near = KNOWN_HZ.reduce((best, c) => (Math.abs(c - hz) < Math.abs(best - hz) ? c : best), 60);
  return Math.abs(near - hz) <= hz * 0.05 ? near : Math.round(hz);
};

// The fastest typical spacing (the 20th percentile, so a few quick frames
// count but a single odd one does not), snapped as above. null until enough
// frames have been seen to tell.
function measuredHz(least = 40) {
  if (hzGaps.length < least) return null;
  const gaps = [...hzGaps].sort((a, b) => a - b);
  return snapHz(1000 / gaps[Math.floor(gaps.length * 0.2)]);
}

const forgetHz = () => { hzGaps.length = 0; };

// What is measured now, or a fresh measurement if nothing is (the first video
// of a page). A hidden tab gets no animation frames: 60 after the timeout.
function measureDisplayHz(least = 40) {
  const have = measuredHz(least);
  if (have) return Promise.resolve(have);
  measureFor(2);
  return new Promise((resolve) => {
    const started = performance.now();
    const wait = () => {
      const hz = measuredHz(least);
      if (hz) { resolve(hz); return; }
      if (performance.now() - started > 2500) { resolve(measuredHz(8) || 60); return; }
      setTimeout(wait, 100);
    };
    wait();
  });
}

function stopSegments(st) {
  if (st.run) {
    st.run.stopped = true;
    st.run.abort.abort();
    st.run = null;
  }
}

function playOriginal(video, at) {
  const st = video._smooth;
  stopSegments(st);
  // Already playing the file (Smooth motion was asked for but declined): keep
  // it running rather than reloading it from the same spot.
  if (!st.active && (video.getAttribute('src') || '').split('#')[0] === st.f.url) return;
  st.active = false;
  st.mode = 'original';
  video._timeline = null;
  video.loop = video._smooth.loop !== false;
  // A media fragment, not currentTime at loadedmetadata: that early, Chrome
  // cannot seek a WebM yet and snaps a seek to 60 s back to 0 (measured).
  video.src = at > 0 ? `${st.f.url}#t=${at.toFixed(2)}` : st.f.url;
  startPlayback(video);
}

// media.js calls this instead of setting src: plays `f` in `video`, smoothed
// when Smooth motion (modules/interp) is there and the viewer has it on. opts (the watch site, modules/watch):
// at = start there (resume), loop: false = play once, so 'ended' fires.
function playPreviewVideo(video, f, opts = {}) {
  const at = Math.max(0, Number(opts.at) || 0);
  video._smooth = { f, info: null, hz: 0, out: 0, active: false, reason: '', generation: 0, loop: opts.loop };
  video.addEventListener('ended', () => {
    // Only the live stream ends; segments loop natively (video.loop).
    if (video._smooth.loop !== false && video._smooth.active && video._smooth.mode === 'stream') startSmoothStream(video, 0);
  });
  video.addEventListener('error', () => {
    const st = video._smooth;
    // Not in the page: the error is the teardown's (clearPreviewBody), not a failure.
    if (!st.active || !video.isConnected) return;
    // The stream failed (worker busy with another viewer, worker down, ...):
    // carry on with the original from the same place rather than a dead player.
    const at = playbackPosition(video);
    st.reason = 'the stream failed to start - the GPU may be busy with another stream';
    setPreviewEnhancement('interpolation', { note: `Smooth motion: off - ${st.reason}` });
    playOriginal(video, at);
  });
  if (typeof applySmoothMotion === 'function' && smoothMotionWanted()) {
    applySmoothMotion(video, at);
  } else {
    playOriginal(video, at);
  }
  // Stats for nerds stay open from one video to the next. The player wrap is
  // added by the caller right after this returns.
  if (videoStatsWanted) setTimeout(() => showVideoStats(video), 0);
}

// ------------------------------------------------------------ stats for nerds --
// A live panel in the player's top left, like YouTube's "Stats for nerds":
// frames shown and dropped, what is playing (the file, Smooth motion segments
// or the live stream), buffer, network. Toggled from the video's right-click
// menu (media.js); once open it stays open for the next video until closed.

let videoStatsWanted = false;
// How far ahead Smooth motion buffers; the buffer graph is drawn against it.
const SEG_AHEAD_S = 8;           // keep this much buffered ahead of the playhead
const STATS_HISTORY = 60;              // samples in the graphs (at 2 per second: 30 s)

function formatBytes(n) {
  if (n >= 1e9) return `${(n / 1e9).toFixed(2)} GB`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)} MB`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(0)} kB`;
  return `${n} B`;
}

function formatMbps(bitsPerSecond) {
  return bitsPerSecond >= 1e6 ? `${(bitsPerSecond / 1e6).toFixed(1)} Mbit/s`
    : `${(bitsPerSecond / 1e3).toFixed(0)} kbit/s`;
}

function videoStatsOpen(video) {
  return !!(video && video._stats);
}

function toggleVideoStats(video) {
  videoStatsWanted = !videoStatsOpen(video);
  if (videoStatsWanted) showVideoStats(video);
  else hideVideoStats(video);
}

function hideVideoStats(video) {
  const s = video && video._stats;
  if (!s) return;
  s.closed = true;
  clearInterval(s.timer);
  s.panel.remove();
  video._stats = null;
}

// Seconds of video buffered ahead of the playhead.
function bufferedAhead(video) {
  const b = video.buffered;
  const t = video.currentTime;
  for (let i = 0; i < b.length; i++) {
    if (b.start(i) <= t + 0.05 && b.end(i) > t) return b.end(i) - t;
  }
  return 0;
}

function drawSparkline(canvas, values, max, color) {
  const ctx = canvas.getContext('2d');
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  if (values.length < 2 || !(max > 0)) return;
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  values.forEach((v, i) => {
    const x = (i / (STATS_HISTORY - 1)) * w;
    const y = h - 1 - Math.min(1, v / max) * (h - 2);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.stroke();
}

function showVideoStats(video) {
  if (!video || video._stats || !video.isConnected) return;
  const wrap = video.closest('.media-player-wrap');
  if (!wrap) return;
  const panel = document.createElement('div');
  panel.className = 'video-stats';
  // Its own clicks must not reach the player (play/pause, fullscreen).
  for (const ev of ['click', 'dblclick', 'contextmenu']) panel.addEventListener(ev, (e) => e.stopPropagation());
  const head = document.createElement('div');
  head.className = 'video-stats-head';
  head.textContent = 'Stats for nerds';
  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'video-stats-close';
  close.textContent = '×';
  close.title = 'Close';
  close.addEventListener('click', () => { videoStatsWanted = false; hideVideoStats(video); });
  head.appendChild(close);
  const list = document.createElement('dl');
  panel.append(head, list);
  const graph = (label) => {
    const row = document.createElement('div');
    row.className = 'video-stats-graph';
    const text = document.createElement('span');
    text.textContent = label;
    const canvas = document.createElement('canvas');
    canvas.width = 140;
    canvas.height = 22;
    row.append(text, canvas);
    panel.appendChild(row);
    return canvas;
  };
  const netCanvas = graph('Network');
  const bufCanvas = graph('Buffer');
  wrap.appendChild(panel);

  const s = { panel, closed: false, netHistory: [], bufHistory: [], samples: [], presented: 0 };
  video._stats = s;
  // Frames that actually reached the screen, as the compositor counts them.
  if (typeof video.requestVideoFrameCallback === 'function') {
    const onFrame = (now, meta) => {
      if (s.closed) return;
      s.presented = meta.presentedFrames;
      s.frameSize = `${meta.width} × ${meta.height}`;
      video.requestVideoFrameCallback(onFrame);
    };
    video.requestVideoFrameCallback(onFrame);
  }
  const st = video._smooth || {};
  if (!st.info && st.f) {
    fetch(infoRequestUrl(st.f)).then((r) => (r.ok ? r.json() : null)).then((info) => {
      if (info && !st.info) st.info = info;
    }).catch(() => {});
  }

  // The screen this window renders on, as it is right now - it can change
  // while the panel is open (another monitor, another refresh rate).
  const screenNow = () => {
    const set = displayHzSetting();
    const live = measuredHz();
    if (set === 'auto') return live ? ` on a ${live} Hz screen (measured)` : '';
    return ` on a ${set} Hz screen (set)` + (live && live !== set ? `, measuring ${live} Hz now` : '');
  };

  const update = () => {
    if (!video.isConnected) { hideVideoStats(video); return; }
    const now = performance.now();
    const q = video.getVideoPlaybackQuality ? video.getVideoPlaybackQuality() : {};
    const total = q.totalVideoFrames || 0;
    const dropped = q.droppedVideoFrames || 0;
    s.samples.push({ t: now, total, dropped, presented: s.presented });
    while (s.samples.length > 1 && now - s.samples[0].t > 5000) s.samples.shift();
    const first = s.samples[0];
    const span = (now - first.t) / 1000;
    const shownFps = span > 0.9 ? (s.presented - first.presented) / span : null;
    const droppedRecent = dropped - first.dropped;
    const decodedRecent = total - first.total;

    const info = st.info || {};
    const mode = st.mode === 'segments' && st.active ? 'segments'
      : st.mode === 'stream' && st.active ? 'stream' : 'original';
    const meta = st.meta || {};
    const outFps = mode === 'original' ? Number(info.fps) || null : st.madeFps || st.out || null;
    const ahead = bufferedAhead(video);

    // Network: what the segment loader fetched in the last 3 s. The file and
    // the live stream are fetched by the browser itself, which does not say.
    let netRate = null;
    let last = null;
    if (mode === 'segments' && st.net) {
      const recent = st.net.filter((n) => now - n.t < 3000);
      netRate = (recent.reduce((a, n) => a + n.bytes, 0) * 8) / 3;
      last = st.net[st.net.length - 1] || null;
    }
    s.netHistory.push(netRate || 0);
    s.bufHistory.push(ahead);
    if (s.netHistory.length > STATS_HISTORY) s.netHistory.shift();
    if (s.bufHistory.length > STATS_HISTORY) s.bufHistory.shift();
    const conn = navigator.connection;

    const rows = [
      ['Playing', mode === 'segments' ? 'Smooth motion - segments from the server cache'
        : mode === 'stream' ? 'Smooth motion - live stream' : 'original file'],
      ['Frame rate', outFps ? `${formatFps(outFps)} fps${mode !== 'original' && Number(info.fps)
        ? ` (${formatFps(Number(info.fps))} × ${Math.round((outFps / Number(info.fps)) * 100) / 100})` : ''}` : null],
      ['Shown', shownFps === null ? '…' : `${shownFps.toFixed(1)} fps${screenNow()}`],
      // Which screen this window is on: its position tells it apart from the
      // others in chrome://gpu's display list, where each display's own
      // refresh rate is listed (two screens of the same size are otherwise
      // impossible to tell apart from in here).
      ['Window', `at ${Math.round(window.screenX)}, ${Math.round(window.screenY)} on a `
        + `${window.screen.width} × ${window.screen.height} screen`
        + (window.devicePixelRatio !== 1 ? ` at ${window.devicePixelRatio}×` : '')],
      ['Frames', `${total.toLocaleString()} decoded / ${dropped.toLocaleString()} dropped`
        + (total ? ` (${((dropped / total) * 100).toFixed(2)}%)` : '')],
      ['Last 5 s', `${decodedRecent} decoded, ${droppedRecent} dropped`],
      ['Resolution', `${video.videoWidth} × ${video.videoHeight}`
        + (currentPreviewEl === video && displayedMediaSize() ? ` → ${displayedMediaSize()} on screen` : '')],
      ['Codecs', mode === 'segments' && meta.video_codec
        ? `${meta.video_codec}${meta.audio_codec ? ` + ${meta.audio_codec}` : ''}`
        : [info.video_codec, info.audio_codec].filter(Boolean).join(' + ') || null],
      ['Buffer', `${ahead.toFixed(1)} s ahead`],
      ['Network', netRate === null ? 'fetched by the browser (not measurable here)'
        : `${formatMbps(netRate)} now, ${formatBytes(st.net.reduce((a, n) => a + n.bytes, 0))} `
          + `in ${st.net.length} segment${st.net.length === 1 ? '' : 's'}`],
      ['Last segment', last ? `#${last.index}, ${formatBytes(last.bytes)}, ${Math.round(last.ms)} ms`
        + (last.ms < 200 ? ' (from disk)' : ' (made while waiting)') : null],
      ['Bandwidth cap', mode !== 'original' ? bandwidthLabel(bandwidthCap(interpConfig)) : null],
      ['File bitrate', info.bit_rate ? formatMbps(info.bit_rate) : null],
      ['Connection', conn && conn.downlink ? `~${conn.downlink} Mbit/s (${conn.effectiveType || '?'}), browser estimate` : null],
      ['Position', `${formatPlaybackTime(playbackPosition(video))} / ${formatPlaybackTime(playbackDuration(video))}`],
    ].filter(([, v]) => v !== null && v !== undefined && v !== '');
    list.replaceChildren(...rows.flatMap(([k, v]) => {
      const dt = document.createElement('dt');
      dt.textContent = k;
      const dd = document.createElement('dd');
      dd.textContent = v;
      return [dt, dd];
    }));
    drawSparkline(netCanvas, s.netHistory, Math.max(...s.netHistory, 1e6), '#6ee7b7');
    drawSparkline(bufCanvas, s.bufHistory, Math.max(...s.bufHistory, SEG_AHEAD_S), '#93c5fd');
  };
  update();
  s.timer = setInterval(update, 500);
}

// ------------------------------------------------------------ settings menu --

function segmentedChoice(options, current, onPick) {
  const group = document.createElement('div');
  group.className = 'player-settings-choice';
  for (const [label, value] of options) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = label;
    b.setAttribute('aria-pressed', String(value === current));
    if (value === current) b.classList.add('selected');
    b.addEventListener('click', () => onPick(value));
    group.appendChild(b);
  }
  return group;
}

// The gear menu. What it holds comes from others: the turn of a video filmed sideways (js/rotate.js, on the media
// page) and Smooth motion with the screen's rate and the bandwidth cap (modules/interp).
async function renderPlayerSettings(menu, video) {
  // Asked for before the menu is emptied: a redraw does not flicker.
  const smoothConfig = typeof renderSmoothSettings === 'function' ? await loadInterpConfig() : null;
  menu.innerHTML = '';

  const heading = (text) => {
    const h = document.createElement('div');
    h.className = 'player-settings-label';
    h.textContent = text;
    menu.appendChild(h);
  };
  const note = (text) => {
    const p = document.createElement('div');
    p.className = 'player-settings-note';
    p.textContent = text;
    menu.appendChild(p);
  };
  const rerender = () => renderPlayerSettings(menu, video);

  // How far a video filmed sideways is turned (js/rotate.js). First, because
  // the turn chip in the preview header opens this menu to change it.
  if (typeof renderTurnSettings === 'function') renderTurnSettings(menu, video, heading, note, rerender);

  if (typeof renderSmoothSettings === 'function') {
    renderSmoothSettings(menu, video, smoothConfig, heading, note, rerender);
  }
}

// Whether that menu would hold anything here.
function playerSettingsAvailable() {
  return typeof renderSmoothSettings === 'function' || typeof renderTurnSettings === 'function';
}

// The gear for the control bar (wrapWithCustomControls extras): none where its menu would be empty.
function playerSettingsExtras(video) {
  return playerSettingsAvailable() ? [playerSettingsButton(video)] : [];
}

// The gear in the control bar (wrapWithCustomControls extras).
function playerSettingsButton(video) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'custom-controls-btn player-settings-btn';
  btn.title = 'Video settings';
  btn.setAttribute('aria-label', 'Video settings');
  btn.textContent = '⚙';
  btn.addEventListener('click', (ev) => {
    ev.stopPropagation();
    const wrap = btn.closest('.media-player-wrap');
    const open = wrap.querySelector('.player-settings-menu');
    if (open) { open.remove(); return; }
    const menu = document.createElement('div');
    menu.className = 'player-settings-menu';
    menu.addEventListener('click', (e) => e.stopPropagation());
    menu.addEventListener('dblclick', (e) => e.stopPropagation());
    wrap.appendChild(menu);
    renderPlayerSettings(menu, video);
    const close = (e) => {
      if (!menu.isConnected) { document.removeEventListener('pointerdown', close, true); return; }
      if (menu.contains(e.target) || btn.contains(e.target)) return;
      menu.remove();
      document.removeEventListener('pointerdown', close, true);
    };
    document.addEventListener('pointerdown', close, true);
  });
  return btn;
}
