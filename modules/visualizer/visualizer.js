// The full-screen visualizer view of the music page (module "visualizer", see module.js).
//   AtriVisualizer.open(host)   host = { ctx: AudioContext, input: AudioNode (the stereo bus tap),
//                                        nowPlaying(): { title, artist, cover, genre } | null, onClose?() }
//   AtriVisualizer.songChanged()   the page calls it when another song starts (caption, colour scheme)
//   AtriVisualizer.close()
// Optional on the host: repeat(mode?) reads or sets the player's repeat mode ('off' | 'all' | 'one'); the scene
// explorer uses it to keep one song playing.
// Butterchurn renders; the conductor (conductor.js) plays the scenes one after another and changes them on phrases,
// drops or the "Next scene" trigger. The picture listens through a delay of its own, for speakers that play late.
(function () {
  'use strict';
  const KEY = 'atriVisualizer';
  const DEFAULTS = { collection: 'genre', changes: 'auto', phrases: 1, scheme: 'auto', delay: 0, quality: 1, fps: '0', cap: '0', shelved: false, v: 3 };
  let cfg = Object.assign({}, DEFAULTS);
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || '{}');
    // v2 (1.1.0): "By genre" is new and the default; settings saved before it held the old default "mixed"
    if (!(saved.v >= 2) && saved.collection === 'mixed') saved.collection = 'genre';
    // v3 (1.10.1): with over a hundred own scenes the default is a change after every phrase, not every second one;
    // a saved 2 was the old default, so it moves along once (the slider can set it back)
    if (!(saved.v >= 3) && saved.phrases === 2) saved.phrases = 1;
    Object.assign(cfg, saved, { v: 3 });
  } catch (e) { /* private window */ }
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(cfg)); } catch (e) { /* private window */ } };

  let host = null, root = null, canvas = null, vis = null, delay = null, feat = null, conductor = null;
  let raf = 0, open = false, lastT = 0, idleTimer = 0, coverScheme = 'spectrum', songKey = '';
  const presets = {};          // name -> preset object (our scenes are rebuilt when the scheme changes)
  let own = [], curated = [], shelved = [];   // shelved: our scenes no playlist has (scenes.js); only the explorer shows them
  let fam = null, famStyle = '';  // the song's genre family (genres.js) and its style
  const perf = { acc: 0, n: 0, low: 0 };

  const CSS = `
.avis{position:fixed;inset:0;z-index:2147483000;background:#05060c;color:#e9ecf5;font:14px/1.4 system-ui,sans-serif;cursor:default}
.avis canvas{position:absolute;inset:0;width:100%;height:100%;display:block}
.avis.idle{cursor:none}
.avis-bar{position:absolute;top:16px;right:16px;display:flex;gap:8px;transition:opacity .4s}
.avis-bar button{width:44px;height:44px;border-radius:50%;border:0;background:rgba(10,12,24,.55);color:#e9ecf5;display:grid;place-items:center;cursor:pointer;backdrop-filter:blur(8px)}
.avis-bar button:hover,.avis-bar button[aria-pressed=true]{background:rgba(57,135,229,.55)}
.avis-bar svg{width:22px;height:22px}
.avis-cap{position:absolute;left:24px;bottom:24px;display:flex;gap:14px;align-items:center;max-width:min(56vw,640px);transition:opacity .6s}
.avis-cap img{width:56px;height:56px;border-radius:8px;object-fit:cover;box-shadow:0 4px 18px rgba(0,0,0,.5)}
.avis-cap b{display:block;font-size:17px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;text-shadow:0 1px 8px rgba(0,0,0,.7)}
.avis-cap span{display:block;opacity:.75;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;text-shadow:0 1px 8px rgba(0,0,0,.7)}
.avis-cap i{display:block;margin-top:3px;font-style:normal;font-size:12px;letter-spacing:.04em;opacity:.6;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;text-shadow:0 1px 8px rgba(0,0,0,.7)}
.avis-cap i:empty{display:none}
.avis-scene{position:absolute;top:24px;left:24px;opacity:0;font-size:13px;letter-spacing:.04em;text-shadow:0 1px 8px rgba(0,0,0,.8);transition:opacity .6s}
.avis-scene.show{opacity:.8}
.avis-fps{position:absolute;top:12px;left:16px;font:600 12px/1 ui-monospace,Consolas,monospace;padding:4px 7px;border-radius:6px;background:rgba(10,12,24,.55);color:#e9ecf5;pointer-events:none}
.avis.fps-on .avis-scene{top:44px}
.avis-now{position:absolute;right:24px;bottom:24px;max-width:min(38vw,420px);text-align:right;font-size:12px;line-height:1.35;opacity:.7;text-shadow:0 1px 8px rgba(0,0,0,.8);transition:opacity .6s;user-select:text}
.avis-now small{display:block;opacity:.7}
.avis.idle .avis-now{opacity:.45}
.avis-panel{position:absolute;top:72px;right:16px;width:280px;padding:12px 14px;border-radius:12px;background:rgba(10,12,24,.82);backdrop-filter:blur(12px);border:1px solid rgba(255,255,255,.08)}
.avis-panel label{display:grid;grid-template-columns:96px 1fr;gap:8px;align-items:center;margin:8px 0}
.avis-panel select,.avis-panel input{width:100%;box-sizing:border-box;background:#1b1e2c;color:#e9ecf5;border:1px solid #333a52;border-radius:6px;padding:4px 6px;font:inherit}
.avis-panel input[type=range]{padding:0}
.avis-panel small{display:block;opacity:.6;margin-top:6px;white-space:pre-line}
.avis.idle .avis-bar,.avis.idle .avis-panel{opacity:0;pointer-events:none}
.avis.idle .avis-cap{opacity:.55}
.avis-panel button{width:100%;margin-top:6px;padding:8px;border-radius:8px;border:1px solid #333a52;background:#1b1e2c;color:#e9ecf5;font:inherit;cursor:pointer}
.avis-panel button:hover{background:rgba(57,135,229,.55)}
.avis-x{position:absolute;left:0;top:0;bottom:0;width:min(340px,86vw);display:flex;flex-direction:column;background:rgba(10,12,24,.86);backdrop-filter:blur(12px);border-right:1px solid rgba(255,255,255,.08)}
.avis-x[hidden],.avis-xbar[hidden]{display:none}
.avis-x header{padding:12px 12px 8px;display:grid;gap:8px}
.avis-x header div{display:flex;gap:8px;align-items:center}
.avis-x header b{flex:1;font-size:15px}
.avis-x header button{padding:6px 12px;border-radius:8px;border:0;background:rgba(57,135,229,.55);color:#e9ecf5;font:inherit;cursor:pointer}
.avis-x header small{opacity:.65;font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.avis-x input[type=search]{flex:1;min-width:0;box-sizing:border-box;background:#1b1e2c;color:#e9ecf5;border:1px solid #333a52;border-radius:6px;padding:6px 8px;font:inherit}
.avis-x label{display:flex;gap:6px;align-items:center;font-size:13px;white-space:nowrap}
.avis-x ul{list-style:none;margin:0;padding:0 0 12px;overflow-y:auto;flex:1;overscroll-behavior:contain}
.avis-x li.h{position:sticky;top:0;z-index:1;padding:6px 12px;font-size:11px;letter-spacing:.08em;text-transform:uppercase;background:#0c0e1a;color:#aab1c8}
.avis-x li button{display:block;width:100%;text-align:left;padding:9px 12px;border:0;background:none;color:inherit;font:inherit;cursor:pointer}
.avis-x li button:hover{background:rgba(255,255,255,.06)}
.avis-x li button[aria-current=true]{background:rgba(57,135,229,.4)}
.avis-x li small{display:block;opacity:.6;font-size:12px}
.avis-x li em{font-style:normal;font-size:11px;padding:1px 7px;border-radius:8px;background:rgba(229,160,57,.3);margin-left:8px}
.avis-xbar{position:absolute;left:50%;bottom:16px;transform:translateX(-50%);display:flex;gap:6px;align-items:center;max-width:calc(100vw - 24px);box-sizing:border-box;padding:6px;border-radius:28px;background:rgba(10,12,24,.6);backdrop-filter:blur(8px);transition:opacity .4s}
.avis-xbar button{flex:none;width:44px;height:44px;border-radius:50%;border:0;background:rgba(255,255,255,.08);color:#e9ecf5;display:grid;place-items:center;cursor:pointer}
.avis-xbar button:hover,.avis-xbar button[aria-pressed=true]{background:rgba(57,135,229,.55)}
.avis-xbar svg{width:22px;height:22px}
.avis-xbar div{min-width:120px;max-width:300px;padding:0 6px;text-align:center;overflow:hidden;user-select:text}
.avis-xbar b,.avis-xbar small{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.avis-xbar small{opacity:.7;font-size:12px}
.avis.idle .avis-xbar{opacity:.5}
.avis.explore .avis-cap,.avis.explore .avis-now,.avis.explore .avis-scene{display:none}
@media (min-width:701px){.avis.x-open .avis-xbar{left:calc(50% + 170px)}}
@media (max-width:700px){
.avis-x{top:auto;right:0;width:auto;height:52%;border-right:0;border-top:1px solid rgba(255,255,255,.08);border-radius:14px 14px 0 0}
.avis.x-open .avis-xbar{bottom:calc(52% + 8px)}
}
`;
  const ICON = {
    next: 'M6 18l8.5-6L6 6v12zm10-12v12h2V6h-2z',
    gear: 'M19.4 13a7.8 7.8 0 0 0 0-2l2.1-1.6a.5.5 0 0 0 .1-.6l-2-3.5a.5.5 0 0 0-.6-.2l-2.5 1a7.3 7.3 0 0 0-1.7-1l-.4-2.6a.5.5 0 0 0-.5-.4h-4a.5.5 0 0 0-.5.4l-.4 2.6a7.3 7.3 0 0 0-1.7 1l-2.5-1a.5.5 0 0 0-.6.2l-2 3.5a.5.5 0 0 0 .1.6L4.6 11a7.8 7.8 0 0 0 0 2l-2.1 1.6a.5.5 0 0 0-.1.6l2 3.5c.1.2.4.3.6.2l2.5-1c.5.4 1.1.8 1.7 1l.4 2.6c0 .3.2.4.5.4h4c.3 0 .5-.1.5-.4l.4-2.6c.6-.2 1.2-.6 1.7-1l2.5 1c.2.1.5 0 .6-.2l2-3.5a.5.5 0 0 0-.1-.6L19.4 13zM12 15.5a3.5 3.5 0 1 1 0-7 3.5 3.5 0 0 1 0 7z',
    full: 'M7 14H5v5h5v-2H7v-3zm-2-4h2V7h3V5H5v5zm12 7h-3v2h5v-5h-2v3zM14 5v2h3v3h2V5h-5z',
    close: 'M19 6.4L17.6 5 12 10.6 6.4 5 5 6.4 10.6 12 5 17.6 6.4 19 12 13.4 17.6 19 19 17.6 13.4 12z',
    prev: 'M18 6l-8.5 6 8.5 6V6zM6 6v12h2V6H6z',
    list: 'M4 6h16v2H4V6zm0 5h16v2H4v-2zm0 5h16v2H4v-2z',
  };
  const svg = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true" fill="currentColor"><path d="${d}"/></svg>`;
  const $ = (sel) => root.querySelector(sel);
  const opt = (v, t, cur) => `<option value="${v}"${v === String(cur) ? ' selected' : ''}>${t}</option>`;

  function build() {
    const st = document.createElement('style');
    st.textContent = CSS;
    document.head.append(st);
    root = document.createElement('div');
    root.className = 'avis';
    root.hidden = true;
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-label', 'Visualizer');
    const schemes = Object.keys(VisDesign.schemes);
    root.innerHTML = `
<canvas></canvas>
<div class="avis-scene"></div>
<div class="avis-fps" hidden></div>
<div class="avis-now" title="The scene on screen"></div>
<div class="avis-cap"><img alt="" hidden><div><b></b><span></span><i class="avis-genre"></i></div></div>
<div class="avis-bar">
  <button type="button" data-a="next" title="Next scene (A)" aria-label="Next scene">${svg(ICON.next)}</button>
  <button type="button" data-a="settings" title="Settings" aria-label="Settings" aria-pressed="false">${svg(ICON.gear)}</button>
  <button type="button" data-a="full" title="Fullscreen (F)" aria-label="Fullscreen">${svg(ICON.full)}</button>
  <button type="button" data-a="close" title="Close (Esc)" aria-label="Close">${svg(ICON.close)}</button>
</div>
<div class="avis-panel" hidden>
  <label>Scenes <select data-k="collection">${opt('genre', 'By genre', cfg.collection)}${opt('mixed', 'AtriHord + curated', cfg.collection)}${opt('atrihord', 'AtriHord only', cfg.collection)}${opt('curated', 'Curated only', cfg.collection)}</select></label>
  <label>Changes <select data-k="changes">${opt('auto', 'On phrases and drops', cfg.changes)}${opt('drops', 'On drops only', cfg.changes)}${opt('manual', 'Only by hand (A)', cfg.changes)}</select></label>
  <label>Phrases <input type="range" data-k="phrases" min="1" max="8" step="1" value="${cfg.phrases}"></label>
  <label>Colours <select data-k="scheme">${opt('auto', 'From the cover', cfg.scheme)}${schemes.map((s) => opt(s, s[0].toUpperCase() + s.slice(1), cfg.scheme)).join('')}</select></label>
  <label>Delay <input type="range" data-k="delay" min="0" max="3000" step="10" value="${cfg.delay}"></label>
  <label>Quality <select data-k="quality">${opt('1', 'Full', cfg.quality)}${opt('0.75', 'Balanced', cfg.quality)}${opt('0.5', 'Light', cfg.quality)}</select></label>
  <label>FPS limit <select data-k="cap">${opt('0', 'Max (display rate)', cfg.cap)}${['144', '120', '90', '60', '30'].map((v) => opt(v, v + ' fps', cfg.cap)).join('')}</select></label>
  <label>FPS display <select data-k="fps">${opt('0', 'Off', cfg.fps)}${opt('1', 'On (top left)', cfg.fps)}</select></label>
  <button type="button" data-a="explore" title="One song on repeat, every scene to pick from">Explore all scenes</button>
  <small class="avis-info"></small>
</div>
<div class="avis-x" hidden>
  <header>
    <div><b>All scenes</b><button type="button" data-a="xdone" title="Back to the playlist (Esc)">Done</button></div>
    <small class="avis-xsong"></small>
    <div><input type="search" data-x="q" placeholder="Name or genre" aria-label="Filter the scenes"><label><input type="checkbox" data-x="shelved"${cfg.shelved ? ' checked' : ''}> Shelved</label></div>
  </header>
  <ul></ul>
</div>
<div class="avis-xbar" hidden>
  <button type="button" data-a="xprev" title="Scene before (Left)" aria-label="Scene before">${svg(ICON.prev)}</button>
  <div><b></b><small></small></div>
  <button type="button" data-a="xnext" title="Next scene (Right)" aria-label="Next scene">${svg(ICON.next)}</button>
  <button type="button" data-a="xlist" title="The list" aria-label="The list" aria-pressed="true">${svg(ICON.list)}</button>
</div>`;
    canvas = $('canvas');
    document.body.append(root);
    showFps();
    root.addEventListener('click', (e) => {
      const row = e.target.closest('.avis-x li button');
      if (row) { xShow(row.dataset.n); return; }
      const b = e.target.closest('button[data-a]');
      if (!b) return;
      const a = b.dataset.a;
      if (a === 'next') nextScene();
      else if (a === 'settings') togglePanel();
      else if (a === 'full') toggleFullscreen();
      else if (a === 'close') close();
      else if (a === 'explore') explore(true);
      else if (a === 'xdone') explore(false);
      else if (a === 'xprev') xStep(-1);
      else if (a === 'xnext') xStep(1);
      else if (a === 'xlist') xDrawer($('.avis-x').hidden);
    });
    $('.avis-x').addEventListener('input', (e) => {
      const k = e.target.dataset.x;
      if (k === 'q') X.q = e.target.value;
      else if (k === 'shelved') { cfg.shelved = e.target.checked; save(); }
      else return;
      xRender();
      $('.avis-x ul').scrollTop = 0;
    });
    root.querySelector('.avis-panel').addEventListener('input', (e) => {
      const k = e.target.dataset.k;
      if (!k) return;
      cfg[k] = e.target.type === 'range' || k === 'quality' ? +e.target.value : e.target.value;
      save();
      apply(k);
    });
    for (const ev of ['pointermove', 'pointerdown', 'wheel']) root.addEventListener(ev, wake, { passive: true });
    new ResizeObserver(size).observe(canvas);
  }

  function info() {
    const el = root.querySelector('.avis-info');
    if (!el) return;
    const g = !famStyle ? 'Genre: not known yet' + (cfg.collection === 'genre' ? ' → all scenes' : '')
      : 'Genre: ' + famStyle + (fam ? ' → ' + VisGenres.FAMILIES[fam].label + ' scenes' : ' → no group, all scenes') + (cfg.collection === 'genre' ? '' : ' (when Scenes is "By genre")');
    el.textContent = g + '\nDelay ' + cfg.delay + ' ms · ' + (cfg.scheme === 'auto' ? 'colours from the cover: ' + coverScheme : 'colours: ' + cfg.scheme);
  }
  // the genre under the song's title and artist: the style, and the scene group when it says something else
  function caption() {
    const lab = fam ? VisGenres.FAMILIES[fam].label : '';
    $('.avis-genre').textContent = famStyle + (lab && cfg.collection === 'genre' && lab.toLowerCase() !== famStyle.toLowerCase() ? ' · ' + lab : '');
  }
  function apply(k) {
    if (k === 'delay' && delay) delay.delayTime.setTargetAtTime(cfg.delay / 1000, delay.context.currentTime, 0.05);
    if (k === 'quality') size();
    if (k === 'fps') showFps();
    if (k === 'cap') { due = 0; perf.acc = 0; perf.n = 0; }
    if (k === 'changes' && conductor) conductor.setMode(cfg.changes);
    if (k === 'phrases' && conductor) conductor.setPhrases(phrases());
    if (k === 'collection') caption();
    if (k === 'collection' && conductor) { conductor.setPhrases(phrases()); conductor.setScenes(sceneList()); conductor.start(conductor.pick()); }
    if (k === 'scheme') useScheme(cfg.scheme === 'auto' ? coverScheme : cfg.scheme);
    info();
  }
  function togglePanel(on) {
    const p = root.querySelector('.avis-panel');
    p.hidden = on == null ? !p.hidden : !on;
    root.querySelector('[data-a=settings]').setAttribute('aria-pressed', String(!p.hidden));
    info();
  }
  function wake() {
    root.classList.remove('idle');
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => { if (root.querySelector('.avis-panel').hidden && $('.avis-x').hidden) root.classList.add('idle'); }, 2500);
  }
  function toggleFullscreen() {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else root.requestFullscreen().catch(() => {});
  }

  // ---- presets and scenes ---------------------------------------------------------------------------------------
  // the MilkDrop presets, in the current colour scheme (preset-tweaks.js)
  function buildCurated() {
    for (const n of curated) presets[n] = VisTweaks.recolour(window.VisCurated[n], VisDesign);
  }
  function buildOwn() {
    own = []; shelved = [];
    for (const s of (VisPresets.all || VisPresets.set)(VisDesign)) { presets[s.name] = s.preset; (s.shelved ? shelved : own).push(s.name); }
  }
  // "By genre": the scenes and presets that fit the song's style - no further from it in the genre space than the
  // nearest one plus FIT - and of those at most NEAR_OWN of ours and NEAR_PRESETS presets, the nearest. The number
  // follows the genre: a thin one is not filled up with scenes of far-away groups (NEAR_MIN of ours at least).
  const NEAR_OWN = 20, NEAR_PRESETS = 8, NEAR_MIN = 6, FIT = 0.3;   // 0.3: the home group's first and second choices (0, 0.2), not its third (0.4)
  const sceneList = () => VisGenres.spread(listOf());
  function listOf() {
    if (cfg.collection === 'atrihord') return own.slice();
    const cur = curated.slice();
    for (let i = cur.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [cur[i], cur[j]] = [cur[j], cur[i]]; }
    if (cfg.collection === 'curated') return cur;
    // mixed: the presets in random order with our scenes spread evenly between them, starting with one of ours;
    // by genre: the same, of the scenes nearest to the song's style in the genre space (genres.js)
    const lim = cfg.collection === 'genre' ? VisGenres.nearest(famStyle, own.concat(cur)) + FIT : 0;
    const mine = cfg.collection === 'genre' ? VisGenres.near(famStyle, own, NEAR_OWN, lim, NEAR_MIN) : own;
    if (cfg.collection === 'genre') cur.splice(0, cur.length, ...VisGenres.near(famStyle, cur, NEAR_PRESETS, lim, 0));
    const out = cur.slice();
    const step = (cur.length + mine.length) / Math.max(1, mine.length);
    mine.forEach((n, j) => out.splice(Math.round(j * step), 0, n));
    return out;
  }
  // calm music changes scene after twice as many phrases
  const phrases = () => cfg.phrases * (cfg.collection === 'genre' && fam && VisGenres.FAMILIES[fam].slow ? 2 : 1);
  // the song's family changed: play that family's scenes, from a random one of them
  // returns true when it already changed the scene
  function useFamily(style) {
    const f = VisGenres.family(style), was = VisGenres.at(famStyle);
    famStyle = style ? String(style).split('---').pop() : '';
    // the same group and the same place in the genre space: the same scenes
    if (f === fam && String(was) === String(VisGenres.at(famStyle))) return false;
    fam = f;
    if (!conductor || cfg.collection !== 'genre') return false;
    conductor.setPhrases(phrases());
    conductor.setScenes(sceneList());
    if (conductor.active) { conductor.jump('genre'); return true; }
    return false;
  }
  let current = '', sceneTimer = 0;
  function load(name, blend) {
    if (!vis || !presets[name]) return;
    current = name;
    try { vis.loadPreset(presets[name], blend); } catch (e) { console.warn('visualizer preset', name, e); }
    label(name);
  }
  function label(name) {
    // bottom right, always: the full name of the scene on screen and its place in the current list
    const st = conductor && conductor.state();
    const now = $('.avis-now');
    now.textContent = name;
    if (st && st.scene === name) {
      const sm = document.createElement('small');
      sm.textContent = (st.i + 1) + ' / ' + st.n + (cfg.collection === 'genre' && fam ? ' · ' + VisGenres.FAMILIES[fam].label + ' scenes' : ' · all scenes');
      now.append(sm);
    }
    const el = $('.avis-scene');
    el.textContent = name.replace(/^AtriHord - /, '') + (cfg.collection === 'genre' && fam ? ' · ' + VisGenres.FAMILIES[fam].label : '');
    el.classList.add('show');
    clearTimeout(sceneTimer);
    sceneTimer = setTimeout(() => el.classList.remove('show'), 2500);
  }
  function nextScene() { if (X.on) xStep(1); else if (conductor) conductor.next('trigger'); }

  // ---- the scene explorer: one song on repeat, every scene to pick from ------------------------------------------
  // The conductor rests; the list holds our scenes, the shelved ones (when ticked) and the MilkDrop presets, each
  // with the genre groups it is placed in. Left by "Done", Esc or closing the view: the playlist goes on.
  const X = { on: false, list: [], q: '', repeatWas: null };
  const short = (n) => n.replace(/^AtriHord - /, '');
  // when a scene last changed ('YYYY-MM-DD HH:MM'; '' for the MilkDrop presets, which carry no date), and that as
  // "21 Dec" for the row
  const xDate = (n) => (VisPresets.modified ? VisPresets.modified(n) : '');
  const xDay = (n) => { const d = xDate(n); return d ? +d.slice(8, 10) + ' ' + 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ')[+d.slice(5, 7) - 1] : ''; };
  // newest change first; scenes of one moment, and the presets, by name
  const xByDate = (names) => names.slice().sort((a, b) => (xDate(b) > xDate(a) ? 1 : xDate(b) < xDate(a) ? -1 : 0) || short(a).localeCompare(short(b)));
  function xSections() {
    const q = X.q.trim().toLowerCase();
    const secs = [['AtriHord scenes', own]];
    if (cfg.shelved) secs.push(['Shelved', shelved]);
    secs.push(['MilkDrop presets', curated]);
    return secs.map(([t, names]) => [t, xByDate(names).filter((n) => !q || (n + ' ' + VisGenres.groups(n).join(' ')).toLowerCase().includes(q))]).filter((sec) => sec[1].length);
  }
  function xRender() {
    const secs = xSections(), ul = $('.avis-x ul');
    X.list = [].concat(...secs.map((sec) => sec[1]));
    ul.textContent = '';
    for (const [title, names] of secs) {
      const h = document.createElement('li');
      h.className = 'h';
      h.textContent = title + ' · ' + names.length;
      ul.append(h);
      for (const n of names) {
        const li = document.createElement('li'), b = document.createElement('button'), sm = document.createElement('small');
        b.type = 'button';
        b.dataset.n = n;
        b.textContent = short(n);
        if (shelved.includes(n)) { const em = document.createElement('em'); em.textContent = 'shelved'; b.append(em); }
        sm.textContent = [xDay(n), VisGenres.groups(n).join(' · ') || (shelved.includes(n) ? 'in no playlist' : 'every genre')].filter(Boolean).join(' · ');
        if (xDate(n)) b.title = 'Last changed ' + xDate(n);
        b.append(sm);
        li.append(b);
        ul.append(li);
      }
    }
    xMark();
  }
  // the row of the scene on screen, and the bar: name, place in the list, groups
  function xMark(scroll) {
    for (const b of root.querySelectorAll('.avis-x li button')) {
      const cur = b.dataset.n === current;
      b.setAttribute('aria-current', String(cur));
      if (cur && scroll) b.scrollIntoView({ block: 'nearest' });
    }
    const i = X.list.indexOf(current);
    $('.avis-xbar b').textContent = short(current);
    $('.avis-xbar small').textContent = (i >= 0 ? (i + 1) + ' / ' + X.list.length + ' · ' : '') + (shelved.includes(current) ? 'shelved' : VisGenres.groups(current).join(', ') || 'every genre');
  }
  function xShow(name, scroll) { load(name, 0.8); xMark(scroll); }
  function xStep(d) {
    const n = X.list.length, i = X.list.indexOf(current);
    if (n) xShow(X.list[((i < 0 ? (d > 0 ? 0 : -1) : i + d) + n) % n], true);
  }
  function xDrawer(on) {
    $('.avis-x').hidden = !on;
    root.classList.toggle('x-open', on);
    root.querySelector('[data-a=xlist]').setAttribute('aria-pressed', String(on));
    if (on) xMark(true);
  }
  function xSong() {
    const np = host && host.nowPlaying && host.nowPlaying();
    const song = np ? [np.title, np.artist].filter(Boolean).join(' · ') : 'nothing is playing';
    $('.avis-xsong').textContent = host && host.repeat ? 'On repeat: ' + song : 'Playing: ' + song + ' (set the player to repeat it)';
  }
  function explore(on) {
    on = !!on;
    if (!open || !conductor || on === X.on) return;
    X.on = on;
    root.classList.toggle('explore', on);
    $('.avis-xbar').hidden = !on;
    if (on) {
      togglePanel(false);
      conductor.stop();
      X.repeatWas = host.repeat ? host.repeat() : null;
      if (host.repeat) host.repeat('one');
      xSong();
      xRender();
      xDrawer(true);
    } else {
      xDrawer(false);
      if (host.repeat && X.repeatWas) host.repeat(X.repeatWas);
      conductor.setScenes(sceneList());
      conductor.start(conductor.pick());
    }
  }
  function useScheme(name) {
    if (VisDesign.scheme === name) return;
    VisDesign.use(name);
    buildOwn();
    buildCurated();
    if (presets[current]) load(current, 1.5);
    if (X.on) xMark();
  }

  // ---- the song: caption and (in "auto") the colour scheme from the cover ---------------------------------------
  function songChanged() {
    if (!root || !host) return;
    const np = host.nowPlaying && host.nowPlaying();
    const img = $('.avis-cap img');
    $('.avis-cap b').textContent = np ? np.title || '' : '';
    $('.avis-cap span').textContent = np ? np.artist || '' : '';
    if (X.on) xSong();
    const key = np ? (np.cover || '') + '|' + np.title : '';
    if (key === songKey) return;
    const another = songKey !== '';      // '' = the view just opened: the conductor starts the first scene itself
    songKey = key;
    // every new song gets a new scene (owner, 2026-11-14), unless changes are set to "only by hand"
    const changed = useFamily(np && np.genre);
    if (another && !changed && conductor && conductor.active && cfg.changes !== 'manual') conductor.next('song');
    caption();
    info();
    if (!np || !np.cover) { img.hidden = true; img.removeAttribute('src'); coverScheme = 'spectrum'; if (cfg.scheme === 'auto') useScheme('spectrum'); info(); return; }
    img.hidden = false;
    img.src = np.cover;
    const probe = new Image();
    probe.onload = () => {
      try { coverScheme = VisDesign.schemeForCover(MusicVisualizer.paletteFromImage(probe, 5)); } catch (e) { coverScheme = 'spectrum'; }
      if (cfg.scheme === 'auto') useScheme(coverScheme);
      info();
    };
    probe.src = np.cover;
  }

  // ---- render loop ----------------------------------------------------------------------------------------------
  function size() {
    if (!canvas) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 3) * cfg.quality * (perf.low > 0 ? 0.75 : 1);
    const w = Math.max(1, Math.round(canvas.clientWidth * dpr)), h = Math.max(1, Math.round(canvas.clientHeight * dpr));
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; if (vis) vis.setRendererSize(w, h); }
  }
  // frames per second, top left, when switched on in the settings (counted over half a second)
  const fps = { n: 0, t0: 0 };
  function showFps() {
    const on = cfg.fps === '1';
    root.classList.toggle('fps-on', on);
    $('.avis-fps').hidden = !on;
    fps.n = 0; fps.t0 = 0;
  }
  function countFps(t) {
    if (cfg.fps !== '1') return;
    if (!fps.t0) { fps.t0 = t; fps.n = 0; return; }
    fps.n++;
    if (t - fps.t0 >= 500) {
      $('.avis-fps').textContent = Math.round(fps.n * 1000 / (t - fps.t0)) + ' fps' + (canvas ? ' · ' + canvas.width + '×' + canvas.height : '');
      fps.t0 = t; fps.n = 0;
    }
  }
  // FPS limit (settings; kept in this browser like the other settings, so every device has its own): frames the
  // display offers before the next one is due are left out. `due` is when the next frame may be drawn.
  let due = 0;
  function frame(t) {
    raf = requestAnimationFrame(frame);
    const cap = +cfg.cap || 0;
    if (cap) {
      if (t < due - 1) return;                       // 1 ms of slack: the display's ticks are not exact
      const iv = 1000 / cap;
      due = t - due > iv ? t + iv : due + iv;        // on time: keep the grid; late (or first frame): start anew
    }
    const dt = lastT ? Math.min(0.1, (t - lastT) / 1000) : 0.016;
    lastT = t;
    if (feat && conductor) {
      const f = feat(t / 1000, dt);
      window.__visLoud = f.loud;     // for scenes that follow the loud and quiet parts of a track (Airlock)
      conductor.update(t / 1000, f);
    }
    try { vis.render(); } catch (e) { console.warn('visualizer render', e); }
    countFps(t);
    // a slow machine: after 3 s under 40 fps (or under 70 % of a lower FPS limit), render at three quarters of the size once
    perf.acc += dt; perf.n++;
    if (perf.acc >= 3) { if (perf.n / perf.acc < Math.min(40, (cap || 999) * 0.7) && !perf.low) { perf.low = 1; size(); } perf.acc = 0; perf.n = 0; }
  }

  // ---- open / close ---------------------------------------------------------------------------------------------
  function openView(h) {
    host = h;
    if (!root) build();
    const ctx = host.ctx;
    if (!vis || vis.__ctx !== ctx) {
      const BC = (window.butterchurn && window.butterchurn.default) || window.butterchurn;
      curated = Object.keys(window.VisCurated || {});
      buildCurated();
      root.hidden = false;      // the canvas needs its size before the renderer is made
      size();
      vis = BC.createVisualizer(ctx, canvas, { width: canvas.width, height: canvas.height, pixelRatio: 1, textureRatio: 1 });
      vis.__ctx = ctx;
      delay = ctx.createDelay(5);
      delay.delayTime.value = cfg.delay / 1000;
      vis.connectAudio(delay);
      const an = ctx.createAnalyser();
      delay.connect(an);
      feat = MusicVisualizer.audioFeatures(an);
      VisDesign.use(cfg.scheme === 'auto' ? 'spectrum' : cfg.scheme);
      buildOwn();
      buildCurated();
      conductor = VisConductor.create({ scenes: sceneList(), mode: cfg.changes, phrases: phrases(), load });
    }
    try { host.input.connect(delay); } catch (e) { /* already */ }
    root.hidden = false;
    open = true;
    lastT = 0;
    songKey = '';
    songChanged();
    if (!conductor.active) conductor.start(conductor.pick());
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(frame);
    document.addEventListener('keydown', onKey, true);
    wake();
    root.requestFullscreen().catch(() => { /* not allowed now: the window view is fine, F asks again */ });
  }
  function close() {
    if (!open) return;
    explore(false);            // the player gets its repeat mode back
    open = false;
    cancelAnimationFrame(raf);
    raf = 0;
    try { host.input.disconnect(delay); } catch (e) { /* not connected */ }
    document.removeEventListener('keydown', onKey, true);
    if (document.fullscreenElement === root) document.exitFullscreen().catch(() => {});
    root.hidden = true;
    togglePanel(false);
    if (host && host.onClose) host.onClose();
  }
  function onKey(e) {
    if (!open) return;
    const t = e.target;
    if (t && (t.tagName === 'SELECT' || (t.tagName === 'INPUT' && t.type !== 'range'))) return;
    const k = e.key.toLowerCase();
    if (e.key === 'Escape') {
      e.stopPropagation();
      if (!root.querySelector('.avis-panel').hidden) togglePanel(false);
      else if (X.on) explore(false);
      else close();
    } else if ((k === 'a' || k === 'n') && !e.ctrlKey && !e.metaKey && !e.altKey) { e.stopPropagation(); e.preventDefault(); nextScene(); wake(); }
    else if (X.on && (e.key === 'ArrowLeft' || e.key === 'ArrowUp' || e.key === 'ArrowRight' || e.key === 'ArrowDown')) { e.stopPropagation(); e.preventDefault(); xStep(e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 1); }
    else if (k === 'f' && !e.ctrlKey && !e.metaKey && !e.altKey) { e.stopPropagation(); e.preventDefault(); toggleFullscreen(); }
    // everything else (Space, J/K/L, media keys) goes on to the page: playback keeps working
  }
  document.addEventListener('visibilitychange', () => {
    if (!open) return;
    if (document.hidden) { cancelAnimationFrame(raf); raf = 0; } else if (!raf) { lastT = 0; raf = requestAnimationFrame(frame); }
  });

  window.AtriVisualizer = {
    open: openView, close, songChanged, explore,
    get exploring() { return X.on; },
    get isOpen() { return open; },
    get scene() { return current; },
  };
})();
