// Audio and subtitle tracks in the 2D preview player: a CC button that turns subtitles on and off, a tracks
// menu (audio track, subtitle track) beside it, and the subtitles drawn over the picture. The work is in
// js/tracks-core.js (MediaTracks); this is the player's side of it.
//
// media.js calls attachPreviewTracks(video, f) once the player (wrapWithCustomControls) is in the page. The
// buttons stay hidden for a file with one audio track and no subtitles. Keyboard: C toggles subtitles.
//
// Needs player.js (playbackPosition) and tracks-core.js.

(function () {
  const STYLE = `
.tracks-subs-canvas { position: absolute; pointer-events: none; z-index: 2; left: 0; top: 0; }
.custom-controls .tracks-cc-btn { font: 700 12px/1 system-ui, sans-serif; letter-spacing: .02em; padding: 3px 5px;
  border: 1.5px solid currentColor; border-radius: 4px; opacity: .6; min-width: 0; }
.custom-controls .tracks-cc-btn[aria-pressed="true"] { opacity: 1; background: rgba(255,255,255,.18); }
.custom-controls .tracks-cc-btn.busy { animation: tracks-pulse 1.2s ease-in-out infinite; }
@keyframes tracks-pulse { 50% { opacity: .3; } }
.tracks-menu .tracks-item { display: flex; width: 100%; text-align: left; gap: 8px; align-items: baseline;
  background: none; border: 0; color: inherit; padding: 5px 8px; border-radius: 6px; cursor: pointer; font: inherit; }
.tracks-menu .tracks-item:hover:not([disabled]) { background: rgba(255,255,255,.1); }
.tracks-menu .tracks-item[disabled] { opacity: .45; cursor: default; }
.tracks-menu .tracks-item .tick { width: 1em; flex: none; }
.tracks-menu .tracks-item .why { opacity: .7; font-size: .85em; }
`;
  let styled = false;
  function addStyle() {
    if (styled) return;
    styled = true;
    const st = document.createElement('style');
    st.textContent = STYLE;
    document.head.appendChild(st);
  }

  function button(cls, text, title) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'custom-controls-btn ' + cls;
    b.textContent = text;
    b.title = title;
    b.setAttribute('aria-label', title);
    return b;
  }

  function subStateNote(s) {
    if (!s.subId) return '';
    if (s.subState === 'extracting') return 'Reading the subtitles out of the file - once per file, a big file takes a minute.';
    if (s.subState === 'loading') return 'Loading subtitles…';
    if (s.subState && s.subState.startsWith('error')) return 'Subtitles failed: ' + s.subState.slice(7);
    return '';
  }

  function renderMenu(menu, s) {
    menu.innerHTML = '';
    const heading = (text) => {
      const h = document.createElement('div');
      h.className = 'player-settings-label';
      h.textContent = text;
      menu.appendChild(h);
    };
    const item = (label, on, onPick, why) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'tracks-item';
      b.setAttribute('role', 'menuitemradio');
      b.setAttribute('aria-checked', String(!!on));
      const tick = document.createElement('span');
      tick.className = 'tick';
      tick.textContent = on ? '✓' : '';
      const l = document.createElement('span');
      l.textContent = label;
      b.append(tick, l);
      if (why) {
        const w = document.createElement('span');
        w.className = 'why';
        w.textContent = why;
        b.appendChild(w);
        b.disabled = true;
      } else b.addEventListener('click', onPick);
      menu.appendChild(b);
    };
    const t = s.tracks || { audio: [], subtitles: [] };
    if (t.audio.length) {
      heading('Audio');
      for (const a of t.audio) item(a.label, a.n === s.audioN, () => s.setAudio(a.n));
      if (s.audioState === 'error') {
        const n = document.createElement('div');
        n.className = 'player-settings-note';
        n.textContent = 'This audio track could not be streamed.';
        menu.appendChild(n);
      }
    }
    heading('Subtitles');
    item('Off', !s.subId, () => s.setSub(null));
    for (const sub of t.subtitles) {
      item(sub.label, sub.id === s.subId, () => s.setSub(sub.id),
        sub.kind === 'unsupported' ? `${sub.codec} pictures are not supported yet` : '');
    }
    const note = subStateNote(s);
    if (note) {
      const n = document.createElement('div');
      n.className = 'player-settings-note';
      n.textContent = note;
      menu.appendChild(n);
    }
  }

  window.attachPreviewTracks = function attachPreviewTracks(video, f) {
    if (!window.MediaTracks || !f || !f.path || f.type !== 'video') return null;
    const wrap = video.closest('.media-player-wrap');
    const bar = wrap && wrap.querySelector('.custom-controls');
    if (!bar) return null;
    addStyle();
    const position = () => (typeof playbackPosition === 'function' ? playbackPosition(video) : video.currentTime);

    const canvas = document.createElement('canvas');
    canvas.className = 'tracks-subs-canvas';
    wrap.insertBefore(canvas, bar);
    const ctx = canvas.getContext('2d');

    const cc = button('tracks-cc-btn', 'CC', 'Subtitles (C)');
    const menuBtn = button('tracks-menu-btn', '🎧', 'Audio and subtitles');
    cc.hidden = true;
    menuBtn.hidden = true;
    const volume = bar.querySelector('.custom-controls-volume');
    const before = volume && volume.previousElementSibling ? volume.previousElementSibling : null;
    bar.insertBefore(cc, before);
    bar.insertBefore(menuBtn, before);

    let menu = null;
    const refresh = (s) => {
      const t = s.tracks || { audio: [], subtitles: [] };
      const usableSubs = t.subtitles.filter((x) => x.kind !== 'unsupported');
      cc.hidden = !usableSubs.length;
      menuBtn.hidden = t.audio.length < 2 && !t.subtitles.length;
      cc.setAttribute('aria-pressed', String(!!s.subId));
      cc.classList.toggle('busy', !!s.subId && (s.subState === 'extracting' || s.subState === 'loading'));
      cc.title = s.subId ? 'Subtitles on (C)' : 'Subtitles off (C)';
      const note = subStateNote(s);
      if (note) cc.title += ' - ' + note;
      // The outside audio is a media element too: inside the player, so the preview's teardown stops it.
      const a = s.follower && s.follower.st.audio;
      if (a && !a.isConnected) { a.hidden = true; wrap.appendChild(a); }
      if (menu && menu.isConnected) renderMenu(menu, s);
      lastKey = null;                                  // redraw: the cues may have changed
    };
    const s = MediaTracks.attach(video, { root: f.root || '', path: f.path, position, onChange: refresh });

    cc.addEventListener('click', (ev) => { ev.stopPropagation(); s.setSubsOn(!s.subId); });
    menuBtn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      if (menu && menu.isConnected) { menu.remove(); menu = null; return; }
      wrap.querySelectorAll('.player-settings-menu').forEach((m) => m.remove());
      menu = document.createElement('div');
      menu.className = 'player-settings-menu tracks-menu';
      menu.setAttribute('role', 'menu');
      menu.addEventListener('click', (e) => e.stopPropagation());
      menu.addEventListener('dblclick', (e) => e.stopPropagation());
      wrap.appendChild(menu);
      renderMenu(menu, s);
      const close = (e) => {
        if (!menu || !menu.isConnected) { document.removeEventListener('pointerdown', close, true); return; }
        if (menu.contains(e.target) || menuBtn.contains(e.target)) return;
        menu.remove();
        menu = null;
        document.removeEventListener('pointerdown', close, true);
      };
      document.addEventListener('pointerdown', close, true);
    });

    const onKey = (e) => {
      if (!wrap.isConnected) return;
      if (e.key !== 'c' && e.key !== 'C') return;
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const el = e.target;
      if (el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))) return;
      if (cc.hidden) return;
      e.preventDefault();
      s.setSubsOn(!s.subId);
    };
    document.addEventListener('keydown', onKey);

    // Drawn every animation frame the picture or the cues change: the canvas covers the video's box.
    let lastKey = null;
    const frame = () => {
      if (!video.isConnected) {
        document.removeEventListener('keydown', onKey);
        s.dispose();
        return;
      }
      requestAnimationFrame(frame);
      const cues = s.activeCues(position());
      const vr = video.getBoundingClientRect(), wr = wrap.getBoundingClientRect();
      // object-fit: contain inside the element's box - the picture itself
      let w = vr.width, h = vr.height, x = vr.left - wr.left, y = vr.top - wr.top;
      if (video.videoWidth && video.videoHeight && !video._turn) {
        const k = Math.min(w / video.videoWidth, h / video.videoHeight);
        const pw = video.videoWidth * k, ph = video.videoHeight * k;
        x += (w - pw) / 2; y += (h - ph) / 2; w = pw; h = ph;
      }
      const dpr = window.devicePixelRatio || 1;
      const key = MediaTracks.cuesKey(cues) + `@${Math.round(w)}x${Math.round(h)}+${Math.round(x)},${Math.round(y)}`;
      if (key === lastKey) return;
      lastKey = key;
      canvas.style.left = `${x}px`;
      canvas.style.top = `${y}px`;
      canvas.style.width = `${w}px`;
      canvas.style.height = `${h}px`;
      const cw = Math.max(1, Math.round(w * dpr)), ch = Math.max(1, Math.round(h * dpr));
      if (canvas.width !== cw || canvas.height !== ch) { canvas.width = cw; canvas.height = ch; }
      MediaTracks.drawSubtitles(ctx, cw, ch, cues);
    };
    requestAnimationFrame(frame);
    video._tracks = s;
    return s;
  };

  // The watch site's slot (modules/watch/watch.js): asked for control-bar extras before the bar exists. The buttons are
  // added once the bar is in the page - in a microtask, after the synchronous player build.
  window.WatchTracks = {
    controls(video, item) {
      if (item && item.path) {
        queueMicrotask(() => window.attachPreviewTracks(video, { root: item.root || '', path: item.path, type: 'video' }));
      }
      return [];
    },
  };
})();
