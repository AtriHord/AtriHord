"use strict";

/* The "Watch" section of the settings page. It hands itself to web_files/js/next-settings.js, which loads after this
 * script and calls render(view, kit) with its own helpers when the section is opened. */
(function () {
// TMDb key and token for the watch site's artwork, cast and ratings. They are
// kept on the server (mode 600, outside the repo) and never sent back: the
// fields show the stored value masked, and only a field you type in is changed.
async function drawWatchMetadata(box, kit) {
  const { h, api, toast, fmtNumber, fmtAgo } = kit;
  const s = await api('GET', '/api/watch/meta/settings');
  const key = h('input', { type: 'password', class: 'settings-input', autocomplete: 'off', spellcheck: 'false', placeholder: s.api_key || 'API key (v3)' });
  const token = h('input', { type: 'password', class: 'settings-input', autocomplete: 'off', spellcheck: 'false', placeholder: s.access_token || 'Read-only access token (v4)' });
  const lang = h('input', { type: 'text', class: 'settings-input', value: s.language, placeholder: 'en-US', size: 8 });
  const status = h('p', { class: 'settings-help' });
  const upBox = h('input', { type: 'checkbox', checked: s.upscale && s.upscale.enabled ? true : null });
  const upLine = h('p', { class: 'settings-help wa-upscale-line' });
  upBox.addEventListener('change', async () => {
    try { await api('PUT', '/api/watch/meta/settings', { upscale: upBox.checked }); toast(upBox.checked ? 'Upscaling artwork to 4K in the background.' : 'Artwork upscaling is off.'); setTimeout(poll, 800); } catch (err) { toast(err.message, 'error'); }
  });
  const save = h('button', { type: 'button', class: 'btn settings-save', text: 'Save and check' });
  const fetchNow = h('button', { type: 'button', class: 'btn btn-quiet', text: 'Fetch missing now' });
  const again = h('button', { type: 'button', class: 'btn btn-quiet', text: 'Fetch everything again' });
  const row = (label, control) => h('div', { class: 'settings-field' }, h('label', { class: 'settings-label' }, label), h('div', { class: 'settings-control' }, control));
  function drawStatus(st) {
    const sum = st.summary || {};
    const job = st.job || {};
    const parts = [];
    if (st.configured) {
      parts.push(`${fmtNumber(sum.matched)} of ${fmtNumber(sum.total)} shows and movies matched`);
      if (sum.unmatched) parts.push(`${fmtNumber(sum.unmatched)} not found (use Fix on the watch site to pick them by hand)`);
      if (job.running) parts.push(job.progress ? `working: ${job.progress.done}/${job.progress.total} ${job.progress.title}` : 'working');
      else if (job.done) parts.push(`last run ${fmtAgo(job.done)}`);
      if (job.error) parts.push(`last error: ${job.error}`);
      if (st.imdb_updated) parts.push(`IMDb ratings from ${fmtAgo(st.imdb_updated)}`);
    } else parts.push('Not set up: without a key, the watch site shows only what lies next to the media.');
    status.textContent = parts.join(' · ');
    const up = st.upscale || {};
    const bits = [`${fmtNumber(up.done)} of ${fmtNumber((up.done || 0) + (up.pending || 0))} images are 4K or bigger`];
    if (up.running && up.current) bits.push('upscaling now');
    if (up.gpu_off) bits.push(`waiting: ${up.gpu_off}`);
    else if (up.waiting) bits.push('waiting for other upscales to finish');
    if (up.failed) bits.push(`${fmtNumber(up.failed)} failed (tried again after an hour)`);
    if (up.error) bits.push(`last error: ${up.error}`);
    upLine.textContent = bits.join(' · ');
  }
  // Replace a value by typing a new one; Remove deletes it from the server.
  const clearBtn = (field) => h('button', {
    type: 'button', class: 'btn btn-quiet', text: 'Remove',
    onclick: async () => {
      if (!confirm('Remove the stored TMDb value from the server?')) return;
      try { await api('PUT', '/api/watch/meta/settings', { [field]: '' }); toast('Removed.'); drawWatchMetadata(box, kit); } catch (err) { toast(err.message, 'error'); }
    },
  });
  async function poll() {
    try {
      const st = await api('GET', '/api/watch/meta/settings');
      drawStatus(st);
      if (st.job && (st.job.running || (st.upscale && st.upscale.running)) && box.isConnected) setTimeout(poll, 4000);
    } catch (e) { /* the page was left */ }
  }
  save.addEventListener('click', async () => {
    const body = {};
    if (key.value.trim()) body.api_key = key.value.trim();
    if (token.value.trim()) body.access_token = token.value.trim();
    if (lang.value.trim() !== s.language) body.language = lang.value.trim();
    if (!Object.keys(body).length) { toast('Nothing changed.'); return; }
    save.disabled = true;
    try {
      const out = await api('PUT', '/api/watch/meta/settings', body);
      key.value = ''; token.value = '';
      if (out.valid === false) toast(`TMDb refused the key: ${out.message || 'not valid'}`, 'error');
      else toast(out.configured ? 'Saved. Fetching artwork in the background.' : 'Saved.');
      drawWatchMetadata(box, kit);
    } catch (err) { toast(`Not saved: ${err.message}`, 'error'); }
    save.disabled = false;
  });
  const start = (force) => async () => {
    try { await api('POST', '/api/watch/meta/refresh', { force }); toast('Fetching in the background.'); setTimeout(poll, 800); } catch (err) { toast(err.message, 'error'); }
  };
  fetchNow.addEventListener('click', start(false));
  again.addEventListener('click', start(true));
  box.replaceChildren(
    h('h3', {}, 'Artwork and metadata'),
    h('p', { class: 'settings-help' },
      'Posters, backdrops, logos, episode pictures, plots, cast (with the voice cast) and ratings come from TMDb ',
      '(themoviedb.org, your own free key) and the IMDb ratings dataset, and are saved on this server so the watch site works offline. ',
      'Enter the API key, the read-only access token, or both; they stay on the server and are not shown again.'),
    row('TMDb API key', h('span', {}, key, ' ', s.api_key ? clearBtn('api_key') : null)),
    row('TMDb access token', h('span', {}, token, ' ', s.access_token ? clearBtn('access_token') : null)),
    row('Language of texts', lang),
    h('div', { class: 'settings-actions' }, save, fetchNow, again),
    status,
    // Upscaling is an optional module; without it there is nothing to switch (s.upscale is null).
    ...(s.upscale ? [h('label', { class: 'settings-check' }, upBox, ' Upscale posters, backdrops and episode pictures that are under 4K (3840 px)'),
      upLine] : []));
  drawStatus(s);
  if ((s.job && s.job.running) || (s.upscale && s.upscale.running)) setTimeout(poll, 3000);
}

// The watch site (watch.html): which folders of which libraries hold movies
// and series, and how each is read ("auto" detects shows and movies; "series"
// takes every first-level folder as a show; "movies" takes every video as a
// movie). Corrections to what was detected are made on the watch site itself.
async function renderWatch(view, kit) {
  const { h, api, card, toast, schemaForm, fieldControl, fmtNumber, fmtAgo } = kit;
  const box = card('Folders', h('p', { class: 'settings-help' }, 'Loading…'));
  // Subtitle and audio language, subtitles on or off: the track menus' own
  // preferences (/api/tracks/prefs, from the tracks part of the watch site).
  const prefsBox = card('Playback languages', h('p', { class: 'settings-help' }, 'Loading…'));
  view.append(box, prefsBox);
  const metaBox = card('Artwork and metadata', h('p', { class: 'settings-help' }, 'Loading…'));
  view.insertBefore(metaBox, prefsBox);
  view.insertBefore(card('Addresses', schemaForm('watch')), prefsBox);
  drawWatchMetadata(metaBox);
  const data = await api('GET', '/api/watch/config');
  let folders = data.folders.map((f) => ({ root: f.root, path: f.path, hint: f.hint, files: f.files }));
  const rootName = (id) => (data.roots.find((r) => r.id === id) || {}).name || id;
  const HINT_TEXT = { auto: 'Detect', series: 'Series', movies: 'Movies' };

  const picker = h('div', { class: 'watch-picker' });
  async function browse(root, path) {
    picker.replaceChildren(h('p', { class: 'settings-help' }, 'Loading…'));
    let res;
    try {
      res = await api('GET', `/api/watch/browse?root=${encodeURIComponent(root)}&path=${encodeURIComponent(path)}`);
    } catch (err) {
      picker.replaceChildren(h('p', { class: 'settings-error' }, err.message));
      return;
    }
    const crumbs = [h('button', { type: 'button', class: 'watch-crumb', onclick: () => browse(root, '') }, rootName(root))];
    let acc = '';
    for (const part of path ? path.split('/') : []) {
      acc = acc ? `${acc}/${part}` : part;
      const here = acc;
      crumbs.push(' / ', h('button', { type: 'button', class: 'watch-crumb', onclick: () => browse(root, here) }, part));
    }
    const chosen = folders.some((f) => f.root === root && f.path === path);
    picker.replaceChildren(
      h('div', { class: 'watch-crumbs' }, crumbs),
      h('div', { class: 'settings-actions' },
        h('button', {
          type: 'button', class: 'btn', disabled: chosen,
          text: chosen ? 'Chosen' : `Add “${path.split('/').pop() || rootName(root)}”`,
          onclick: () => { folders.push({ root, path, hint: 'auto', files: null }); drawList(); browse(root, path); },
        })),
      res.folders.length
        ? h('ul', { class: 'watch-dir-list' }, res.folders.map((name) => h('li', {},
          h('button', { type: 'button', class: 'watch-dir', onclick: () => browse(root, path ? `${path}/${name}` : name) }, `📁 ${name}`))))
        : h('p', { class: 'settings-help' }, 'No subfolders.'));
  }

  const list = h('div');
  const save = h('button', { type: 'button', class: 'btn settings-save', text: 'Save folders', disabled: true });
  const rescan = h('button', { type: 'button', class: 'btn btn-quiet', text: 'Rescan now' });
  function drawList() {
    save.disabled = false;
    list.replaceChildren(folders.length
      ? h('div', { class: 'settings-table-wrap' }, h('table', { class: 'settings-table' },
        h('thead', {}, h('tr', {}, ['Library', 'Folder', 'Holds', 'Files', ''].map((t) => h('th', {}, t)))),
        h('tbody', {}, folders.map((f, i) => h('tr', {},
          h('td', {}, rootName(f.root)),
          h('td', {}, f.path || '(all of it)'),
          h('td', {}, h('select', {
            'aria-label': 'What the folder holds',
            onchange: (e) => { f.hint = e.target.value; save.disabled = false; },
          }, data.hints.map((v) => h('option', { value: v, selected: v === f.hint ? true : null }, HINT_TEXT[v] || v)))),
          h('td', {}, f.files == null ? '–' : fmtNumber(f.files)),
          h('td', {}, h('button', {
            type: 'button', class: 'btn btn-quiet', text: 'Remove',
            onclick: () => { folders.splice(i, 1); drawList(); },
          })))))))
      : h('p', { class: 'settings-help' }, 'No folders chosen yet: pick one below.'));
  }
  save.addEventListener('click', async () => {
    save.disabled = true;
    try {
      const out = await api('PUT', '/api/watch/config', { folders: folders.map(({ root, path, hint }) => ({ root, path, hint })) });
      folders = out.folders.map((f) => ({ ...f, files: null }));
      drawList();
      save.disabled = true;
      toast('Saved. The watch library is being read again.');
    } catch (err) {
      toast(`Not saved: ${err.message}`, 'error');
      save.disabled = false;
    }
  });
  rescan.addEventListener('click', async () => {
    try { await api('POST', '/api/watch/rescan'); toast('Rescanning.'); } catch (err) { toast(err.message, 'error'); }
  });
  const rootSel = h('select', { 'aria-label': 'Library', onchange: (e) => browse(e.target.value, '') },
    data.roots.map((r) => h('option', { value: r.id }, r.name)));
  box.replaceChildren(
    h('h3', {}, 'Folders'),
    h('p', { class: 'settings-help' },
      'The folders the ', h('a', { href: (window.AtriSites || {}).watch || '/watch', text: 'watch site' }), ' shows movies and series from. ',
      '“Detect” finds shows (Show/Season N/…, S01E02, 1x02, “Episode 2”, “Show - 02”), their extras and movies by itself; ',
      '“Series” takes every first-level folder as a show; “Movies” takes every video as a movie. ',
      'Wrong guesses are fixed on the watch site (Fix, on a show or episode) and kept through every rescan.'),
    list,
    h('div', { class: 'settings-actions' }, save, rescan,
      data.built ? h('span', { class: 'settings-help' }, `Last read ${fmtAgo(data.built)}`) : null),
    h('h3', {}, 'Add a folder'),
    h('div', { class: 'watch-picker-root' }, rootSel),
    picker);
  drawList();
  save.disabled = true;
  const firstRoot = (folders[0] && folders[0].root) || (data.roots[0] && data.roots[0].id);
  if (firstRoot) { rootSel.value = firstRoot; browse(firstRoot, ''); }

  // Every correction made on the watch site, to look over or take back.
  const fixBox = card('Corrections', h('p', { class: 'settings-help' }, 'Loading…'));
  view.insertBefore(fixBox, prefsBox);
  const FIX_TEXT = { kind: 'is', show: 'belongs to show', title: 'title', season: 'season', episode: 'episode' };
  async function drawFixes() {
    const { overrides } = await api('GET', '/api/watch/overrides');
    const keys = Object.keys(overrides).sort();
    fixBox.replaceChildren(h('h3', {}, 'Corrections'), keys.length
      ? h('div', { class: 'settings-table-wrap' }, h('table', { class: 'settings-table' },
        h('thead', {}, h('tr', {}, ['Folder or file', 'Set to', 'By', ''].map((t) => h('th', {}, t)))),
        h('tbody', {}, keys.map((key) => {
          const o = overrides[key];
          const cut = key.indexOf(':');
          const root = key.slice(0, cut);
          const path = key.slice(cut + 1);
          return h('tr', {},
            h('td', {}, `${rootName(root)}: ${path || '(all of it)'}`),
            h('td', {}, Object.keys(FIX_TEXT).filter((k) => k in o).map((k) => `${FIX_TEXT[k]} ${o[k]}`).join(' · ')),
            h('td', {}, o._by ? `${o._by}${o._at ? `, ${fmtAgo(o._at)}` : ''}` : '–'),
            h('td', {}, h('button', {
              type: 'button', class: 'btn btn-quiet', text: 'Remove',
              onclick: async () => {
                try {
                  await api('POST', '/api/watch/override', { root, path, fields: { kind: null, show: null, title: null, season: null, episode: null } });
                  toast('Removed. The watch library is being read again.');
                  drawFixes();
                } catch (err) { toast(err.message, 'error'); }
              },
            })));
        }))))
      : h('p', { class: 'settings-help' }, 'None yet. Use Fix on a show, movie or episode of the watch site.'));
  }
  drawFixes().catch((err) => fixBox.replaceChildren(h('p', { class: 'settings-error' }, err.message)));

  try {
    const prefs = await api('GET', '/api/tracks/prefs');
    prefsBox.replaceChildren(h('h3', {}, 'Playback languages'), ...(prefs.schema || []).map((field) => {
      const ctl = fieldControl(field, (prefs.values || {})[field.key], async (value) => {
        try { await api('POST', '/api/tracks/prefs', { [field.key]: value }); toast('Saved.'); } catch (err) { toast(err.message, 'error'); }
      });
      return h('div', { class: 'settings-field' }, h('label', { for: ctl.id }, field.label || field.key), ctl.node);
    }));
  } catch (err) {
    prefsBox.replaceChildren(h('h3', {}, 'Playback languages'),
      h('p', { class: 'settings-help' }, 'Subtitle and audio language preferences arrive with the track menus of the players.'));
  }
}

(window.AtriSettingsSections = window.AtriSettingsSections || []).push({
  id: 'watch', title: 'Watch', group: 'Library', about: 'Folders, artwork, addresses', after: 'shares',
  render: renderWatch,
});
})();
