/* The Settings destination of the media page (admin only).

   The config.json sections come with a schema from the server (/api/settings)
   and are rendered from it; every value is validated again on the server when
   saved, so the inputs' own min/max is only a convenience. Appearance is kept
   in this browser (localStorage, the theme) or on the account (/api/prefs).

   Addresses: media.html#settings/live-upscaling. next-shell.js owns the hash and the
   history; it calls NextSettings.open(section). On a phone #settings is the list of
   sections and a section has a way back to it; on a wide screen both are side by side.
   Classic script, everything inside one function: media.js has globals of the same names. */
(function () {
'use strict';

const SECTIONS = [
  { id: 'general', title: 'General', group: 'Library', about: 'Lists, trash, phone backup' },
  { id: 'appearance', title: 'Appearance', group: 'Library', about: 'Theme, tiles, dashboard' },
  { id: 'users', title: 'Users', group: 'Library', about: 'Accounts, API tokens, guests' },
  { id: 'shares', title: 'Shares', group: 'Library', about: 'New share links' },
  { id: 'watch', title: 'Watch', group: 'Library', about: 'Folders, artwork, languages' },
  { id: 'downloads', title: 'Download behaviour', group: 'Downloads and music', about: 'Pauses, duplicates, sign-in' },
  { id: 'song-covers', title: 'Song covers', group: 'Downloads and music', about: 'Repair of wrong covers' },
  { id: 'video-trim', title: 'Intro & outro cutting', group: 'Downloads and music', about: 'Find, approve, undo' },
  { id: 'gpu', title: 'GPU', group: 'AI and GPU', about: 'On or off, and which GPU does what' },
  { id: 'vision-worker', title: 'Vision worker', group: 'AI and GPU', about: 'Address, state' },
  { id: 'image-processing', title: 'Image processing', group: 'AI and GPU', about: 'Indexer passes, review rules' },
  { id: 'live-upscaling', title: 'Live upscaling', group: 'AI and GPU', about: 'Models, sizes, cache' },
  { id: 'smooth-motion', title: 'Smooth motion', group: 'AI and GPU', about: 'Frame rates, bandwidth' },
  { id: 'stereo3d', title: '2D to 3D', group: 'AI and GPU', about: 'Quality, queue, cache' },
  { id: 'character-blacklist', title: 'Character blacklist', group: 'AI and GPU', about: 'Characters kept out' },
  { id: 'modules', title: 'Modules', group: 'Server', about: 'Optional features' },
  { id: 'environment', title: 'Server start', group: 'Server', about: 'Addresses and folders set outside' },
];

let settingsData = null;       // {schema, values, server_time}
let routeSeq = 0;
let fieldSeq = 0;

// ---------------------------------------------------------------- helpers --

function h(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key === 'text') node.textContent = value;
    else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2), value);
    else if (value === true) node.setAttribute(key, '');
    else node.setAttribute(key, String(value));
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return node;
}

async function api(method, url, body) {
  const res = await fetch(url, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try { data = await res.json(); } catch (e) { data = null; }
  if (!res.ok) {
    const err = new Error((data && data.error) || `HTTP ${res.status}`);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

function toast(message, kind = 'ok') {
  const box = document.getElementById('settingsToast');
  box.textContent = message;
  box.className = `settings-toast is-${kind}`;
  box.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { box.hidden = true; }, 3500);
}

const fmtNumber = (n) => Number(n || 0).toLocaleString('en-GB');

function fmtBytes(n) {
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = Number(n || 0);
  let i = 0;
  while (value >= 1024 && i < units.length - 1) { value /= 1024; i++; }
  return `${value.toFixed(value >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
}

function fmtAgo(ts) {
  if (!ts) return 'never';
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 90) return 'just now';
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 129600) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
}

function stat(label, value) {
  return h('div', { class: 'settings-stat' },
    h('div', { class: 'settings-stat-value' }, value),
    h('div', { class: 'settings-stat-label' }, label));
}

// Refills a box. replaceChildren() writes a null argument out as the text
// "null" (h() skips it), and the cards leave optional parts as null.
function fill(el, ...children) {
  el.replaceChildren(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
}

function card(title, ...children) {
  return h('section', { class: 'settings-card' }, title ? h('h3', {}, title) : null, ...children);
}

const capitalise = (text) => String(text).charAt(0).toUpperCase() + String(text).slice(1);

function localGet(key, fallback) {
  try { const v = localStorage.getItem(key); return v === null ? fallback : v; } catch (e) { return fallback; }
}

function localSet(key, value) {
  try { localStorage.setItem(key, value); } catch (e) { /* private mode: not remembered */ }
}

// ---------------------------------------------------------- schema forms --

function numberControl(field, value, onChange, id) {
  const input = h('input', {
    id, type: 'number', class: 'settings-input', min: field.min, max: field.max,
    step: field.type === 'int' ? 1 : (field.step || 'any'),
  });
  input.value = value ?? '';
  input.addEventListener('input', () => onChange(input.value === '' ? null : Number(input.value)));
  return h('span', { class: 'settings-number' }, input,
    field.unit ? h('span', { class: 'settings-unit' }, field.unit) : null);
}

function fieldControl(field, value, onChange) {
  const id = `field${++fieldSeq}`;
  switch (field.type) {
    case 'int':
    case 'float':
      return { id, node: numberControl(field, value, onChange, id) };
    case 'bool': {
      const input = h('input', { id, type: 'checkbox', class: 'settings-switch' });
      input.checked = !!value;
      input.addEventListener('change', () => onChange(input.checked));
      return { id, node: input };
    }
    case 'select': {
      const select = h('select', { id, class: 'settings-input' },
        field.options.map((o) => h('option', { value: String(o), text: String((field.labels && field.labels[o]) || o) })));
      select.value = String(value);
      select.addEventListener('change', () => onChange(field.options.find((o) => String(o) === select.value)));
      return { id, node: select };
    }
    case 'time': {
      const input = h('input', { id, type: 'time', class: 'settings-input' });
      input.value = value ?? '';
      input.addEventListener('input', () => onChange(input.value));
      return { id, node: input };
    }
    case 'text': {
      const input = h('input', { id, type: 'text', class: 'settings-input settings-wide' });
      input.value = value ?? '';
      input.addEventListener('input', () => onChange(input.value));
      return { id, node: input };
    }
    case 'url': {
      const input = h('input', { id, type: 'url', class: 'settings-input settings-wide', spellcheck: 'false', autocomplete: 'off' });
      input.value = value ?? '';
      input.addEventListener('input', () => onChange(input.value.trim()));
      return { id, node: input };
    }
    case 'secret': {
      // The server only says whether one is stored. Typing replaces it, Remove deletes it.
      const input = h('input', { id, type: 'password', class: 'settings-input settings-wide', spellcheck: 'false',
        autocomplete: 'new-password', placeholder: value && value.set ? 'Stored - type to replace it' : 'None stored' });
      const note = h('span', { class: 'settings-help' });
      input.addEventListener('input', () => { note.textContent = ''; onChange(input.value.trim() === '' ? value : input.value.trim()); });
      const remove = value && value.set ? h('button', { type: 'button', class: 'settings-mini is-danger', text: 'Remove',
        onclick: () => { input.value = ''; note.textContent = 'Removed when you save.'; onChange(''); } }) : null;
      return { id, node: h('span', { class: 'settings-secret' }, input, remove, note) };
    }
    case 'ints': {
      const input = h('input', { id, type: 'text', class: 'settings-input settings-wide', inputmode: 'numeric' });
      input.value = (value || []).join(', ');
      input.addEventListener('input', () => onChange(input.value.split(/[\s,]+/).filter(Boolean).map(Number)));
      return { id, node: h('span', { class: 'settings-number' }, input,
        field.unit ? h('span', { class: 'settings-unit' }, field.unit) : null) };
    }
    case 'tags': {
      const area = h('textarea', { id, class: 'settings-input settings-wide', rows: 2, spellcheck: 'false' });
      area.value = (value || []).join(', ');
      area.addEventListener('input', () => onChange(area.value.split(/[\s,]+/).filter(Boolean)));
      return { id, node: area };
    }
    case 'lines': {
      // One entry per line: a name with a space in it stays one entry.
      const area = h('textarea', { id, class: 'settings-input settings-wide', rows: 4, spellcheck: 'false' });
      area.value = (value || []).join('\n');
      area.addEventListener('input', () => onChange(area.value.split(/\r?\n/).map((t) => t.trim()).filter(Boolean)));
      return { id, node: area };
    }
    case 'multi': {
      const chosen = new Set(value || []);
      const box = h('div', { id, class: 'settings-checks', role: 'group' });
      for (const option of field.options) {
        const cb = h('input', { type: 'checkbox' });
        cb.checked = chosen.has(option);
        cb.addEventListener('change', () => {
          if (cb.checked) chosen.add(option); else chosen.delete(option);
          onChange(field.options.filter((o) => chosen.has(o)));
        });
        box.append(h('label', { class: 'settings-check' }, cb, option));
      }
      return { id, node: box };
    }
    case 'passes': {
      // Enabled passes first, in their order; the rest after them, unticked.
      const order = [...(value || [])];
      for (const option of field.options) if (!order.includes(option)) order.push(option);
      const enabled = new Set(value || []);
      const list = h('ol', { id, class: 'settings-passes' });
      const emit = () => onChange(order.filter((p) => enabled.has(p)));
      const draw = () => {
        list.replaceChildren(...order.map((pass, i) => {
          const cb = h('input', { type: 'checkbox' });
          cb.checked = enabled.has(pass);
          cb.addEventListener('change', () => {
            if (cb.checked) enabled.add(pass); else enabled.delete(pass);
            emit();
          });
          const up = h('button', { type: 'button', class: 'settings-mini', title: 'Earlier', disabled: i === 0, text: '↑' });
          const down = h('button', { type: 'button', class: 'settings-mini', title: 'Later', disabled: i === order.length - 1, text: '↓' });
          up.addEventListener('click', () => { [order[i - 1], order[i]] = [order[i], order[i - 1]]; draw(); emit(); });
          down.addEventListener('click', () => { [order[i + 1], order[i]] = [order[i], order[i + 1]]; draw(); emit(); });
          return h('li', { class: 'settings-pass' }, h('label', { class: 'settings-check' }, cb, pass), up, down);
        }));
      };
      draw();
      return { id, node: list };
    }
    case 'map_int': {
      const current = { ...(value || {}) };
      const grid = h('div', { id, class: 'settings-map' });
      for (const key of field.keys) {
        const input = h('input', { type: 'number', class: 'settings-input', min: field.min, max: field.max, step: 1 });
        input.value = current[key] ?? 0;
        input.addEventListener('input', () => {
          current[key] = input.value === '' ? null : Number(input.value);
          onChange({ ...current });
        });
        grid.append(h('label', { class: 'settings-map-item' }, h('span', {}, key),
          h('span', { class: 'settings-number' }, input, field.unit ? h('span', { class: 'settings-unit' }, field.unit) : null)));
      }
      return { id, node: grid };
    }
    default:
      return { id, node: h('code', {}, JSON.stringify(value)) };
  }
}

function notYet() {
  return h('p', { class: 'settings-help' }, 'The running server does not know these settings yet. They come with its next update.');
}

function schemaForm(schemaId) {
  const section = (settingsData.schema || []).find((s) => s.id === schemaId);
  if (!section) return card('', notYet());        // the page is newer than the running server
  const draft = {};
  const errorBoxes = new Map();
  const saveBtn = h('button', { type: 'submit', class: 'btn settings-save', disabled: true, text: 'Save' });
  const undoBtn = h('button', { type: 'button', class: 'btn btn-quiet', disabled: true, text: 'Undo changes' });
  const status = h('span', { class: 'settings-status' });
  const form = h('form', { class: 'settings-form', novalidate: true });
  const refresh = () => {
    const n = Object.keys(draft).length;
    saveBtn.disabled = !n;
    undoBtn.disabled = !n;
    status.textContent = n ? `${n} unsaved change${n === 1 ? '' : 's'}` : '';
  };

  for (const field of section.fields) {
    const error = h('div', { class: 'settings-error', hidden: true });
    const saved = settingsData.values[field.key];
    const { id, node } = fieldControl(field, saved, (value) => {
      if (JSON.stringify(value) === JSON.stringify(saved)) delete draft[field.key];
      else draft[field.key] = value;
      error.hidden = true;
      refresh();
    });
    errorBoxes.set(field.key, error);
    form.append(h('div', { class: 'settings-field' + (field.danger ? ' is-danger' : ''), 'data-key': field.key },
      h('label', { class: 'settings-label', for: id }, field.label),
      h('div', { class: 'settings-control' }, node,
        field.help ? h('p', { class: 'settings-help' }, field.help) : null, error)));
  }

  form.append(h('div', { class: 'settings-actions' }, saveBtn, undoBtn, status));
  undoBtn.addEventListener('click', () => route());
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!Object.keys(draft).length) return;
    saveBtn.disabled = true;
    status.textContent = 'Saving…';
    try {
      const out = await api('PUT', '/api/settings', { values: draft });
      settingsData.values = out.values;
      toast('Saved');
      route();
    } catch (err) {
      const errors = (err.data && err.data.errors) || {};
      for (const [key, message] of Object.entries(errors)) {
        const box = errorBoxes.get(key);
        if (box) { box.textContent = capitalise(message); box.hidden = false; }
      }
      status.textContent = Object.keys(errors).length
        ? 'Nothing saved - see the marked fields' : `Nothing saved: ${err.message}`;
      saveBtn.disabled = false;
    }
  });
  return form;
}

// ------------------------------------------------------------- sections --

function renderGeneral(view) {
  view.append(schemaForm('general'));
}

function renderSmoothMotion(view) {
  view.append(schemaForm('interpolation'));
}

async function renderAppearance(view) {
  // Theme: the shared control (atrihord-user.js), so every AtriHord page on this
  // site follows the same choice.
  const themeGroup = h('div', { class: 'settings-segmented', role: 'group', 'aria-label': 'Theme' });
  const readTheme = () => (window.ahTheme ? window.ahTheme.get() : localGet('ah.theme', 'dark'));
  const paintTheme = () => themeGroup.querySelectorAll('button').forEach((b) =>
    b.setAttribute('aria-pressed', String(b.dataset.mode === readTheme())));
  for (const [mode, label] of [['auto', 'Follow the system'], ['dark', 'Dark'], ['light', 'Light']]) {
    themeGroup.append(h('button', {
      type: 'button', class: 'settings-seg', 'data-mode': mode, text: label,
      onclick: () => {
        if (window.ahTheme) {
          window.ahTheme.set(mode);
        } else {
          localSet('ah.theme', mode);
          document.documentElement.setAttribute('data-theme', mode);
        }
        paintTheme();
      },
    }));
  }
  document.addEventListener('ah:theme', paintTheme);
  paintTheme();

  // Gallery: per browser. gallery.js reads both when the page loads; the galleries of this page follow at once.
  const names = h('input', { type: 'checkbox', class: 'settings-switch', id: 'appNames' });
  names.checked = localGet('mediaShowTileNames', '0') === '1';
  names.addEventListener('change', () => {
    localSet('mediaShowTileNames', names.checked ? '1' : '0');
    if (typeof applyTileNames === 'function') { showTileNames = names.checked; applyTileNames(); }
    toast(names.checked ? 'File names shown on tiles' : 'File names hidden on tiles');
  });
  const size = h('select', { class: 'settings-input', id: 'appTileSize' },
    [['140', 'Small'], ['190', 'Medium'], ['260', 'Large'], ['340', 'Extra large']]
      .map(([v, label]) => h('option', { value: v, text: label })));
  size.value = localGet('mediaGalleryRowHeight', '190');
  size.addEventListener('change', () => {
    localSet('mediaGalleryRowHeight', size.value);
    document.documentElement.style.setProperty('--gallery-row-h', `${size.value}px`);
    document.documentElement.style.setProperty('--gallery-row-h-small', `${Math.round(size.value * 0.62)}px`);
    toast('Tile size saved');
  });

  // Dashboard layout: per account.
  const advanced = h('input', { type: 'checkbox', class: 'settings-switch', id: 'appAdvanced' });
  try {
    const prefs = await api('GET', '/api/prefs');
    advanced.checked = !!prefs.advanced_mode;
  } catch (e) { advanced.disabled = true; }
  advanced.addEventListener('change', async () => {
    try {
      await api('POST', '/api/prefs', { advanced_mode: advanced.checked });
      toast('Saved to your account');
    } catch (err) {
      advanced.checked = !advanced.checked;
      toast(`Not saved: ${err.message}`, 'error');
    }
  });

  const row = (label, control, help) => h('div', { class: 'settings-field' },
    h('label', { class: 'settings-label', for: control.id || null }, label),
    h('div', { class: 'settings-control' }, control, help ? h('p', { class: 'settings-help' }, help) : null));

  view.append(
    card('This browser',
      row('Theme', themeGroup, 'For every AtriHord page on this site, in this browser.'),
      row('File names on tiles', names, 'Folders always show theirs. The Names button in the library toggles the same setting.'),
      row('Tile size', size, 'The row height of the library and share galleries.')),
    card('Your account',
      row('Advanced dashboard', advanced, 'Statistics, pipelines and indexing on the dashboard, for you on every device.')));
}

// `slot`: where the card goes - next to the form that made the token. At the top of the page it
// landed off-screen while the form sat further down, and the one-time secret looked never shown.
function showTokenOnce(view, username, token, title = `New API token for ${username}`, note = 'Send it as the X-API-Key header.', slot = null) {
  const copy = h('button', { type: 'button', class: 'settings-mini', text: 'Copy' });
  copy.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(token); toast('Token copied'); } catch (e) { toast('Copy failed - select it by hand', 'error'); }
  });
  view.querySelectorAll('.settings-token-card').forEach(el => el.remove());
  const tokenCard = card(title,
    h('p', { class: 'settings-warning' }, note),
    h('div', { class: 'settings-token' }, h('code', {}, token), copy));
  tokenCard.classList.add('settings-token-card');
  if (slot) slot.replaceChildren(tokenCard);
  else view.prepend(tokenCard);
  tokenCard.scrollIntoView({ block: 'center', behavior: 'smooth' });
}

const SCOPE_NAMES = { full: 'Full', read: 'Read only' };

function tokenCount(user) {
  const n = (user.tokens || []).length;
  return n ? `${n} token${n === 1 ? '' : 's'}` : 'None';
}

// API tokens of every account, one row per token: a user may hold several (the phone app, the share
// shortcut, a game's radio, scripts), each with its own label so one can be revoked without the others.
// The secret is shown once, when it is created; the server never hands it out again.
function tokensCard(view, data, countCells) {
  const tbody = h('tbody');
  const empty = h('p', { class: 'settings-help' }, 'No API tokens yet.');
  const table = h('div', { class: 'settings-table-wrap' },
    h('table', { class: 'settings-table' },
      h('thead', {}, h('tr', {}, ['User', 'Label', 'Scope', 'Created', 'Last used', ''].map((t) => h('th', {}, t)))),
      tbody));
  const refresh = () => {
    fill(tbody, data.users.flatMap((user) => (user.tokens || []).map((tok) => {
      const revoke = h('button', { type: 'button', class: 'settings-mini is-danger', text: 'Revoke' });
      revoke.addEventListener('click', async () => {
        if (!confirm(`Revoke the API token "${tok.label}" of ${user.username}? Whatever uses it stops working.`)) return;
        try {
          await api('DELETE', `/api/settings/users/${encodeURIComponent(user.username)}/tokens/${encodeURIComponent(tok.id)}`);
          user.tokens = user.tokens.filter((t) => t !== tok);
          refresh();
          toast(`Token "${tok.label}" revoked`);
        } catch (err) { toast(`Not revoked: ${err.message}`, 'error'); }
      });
      return h('tr', {},
        h('td', {}, user.username),
        h('td', {}, tok.label),
        h('td', {}, SCOPE_NAMES[tok.scope] || tok.scope),
        h('td', {}, tok.created ? fmtAgo(tok.created) : 'before labels'),
        h('td', {}, fmtAgo(tok.last_used)),
        h('td', { class: 'settings-row-actions' }, revoke));
    })));
    const any = data.users.some((u) => (u.tokens || []).length);
    table.hidden = !any;
    empty.hidden = any;
    for (const user of data.users) if (countCells[user.username]) countCells[user.username].textContent = tokenCount(user);
  };

  const who = h('select', { class: 'settings-input', 'aria-label': 'Account' },
    data.users.map((u) => h('option', { value: u.username, selected: u.username === data.me }, u.username)));
  const label = h('input', { type: 'text', class: 'settings-input', maxlength: 40, placeholder: 'Label, e.g. phone',
    'aria-label': 'Label' });
  const scope = h('select', { class: 'settings-input', 'aria-label': 'Scope' },
    h('option', { value: 'full' }, 'Full access'), h('option', { value: 'read' }, 'Read only (GET)'));
  const create = h('button', { type: 'submit', class: 'settings-mini', style: 'white-space: nowrap', text: 'Create token' });
  const form = h('form', { class: 'settings-actions' }, who, label, scope, create);
  const newToken = h('div');                     // the one-time secret appears here, by the form
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const name = label.value.trim();
    if (!name) { label.focus(); toast('Give the token a label', 'error'); return; }
    const user = data.users.find((u) => u.username === who.value);
    create.disabled = true;
    try {
      const out = await api('POST', `/api/settings/users/${encodeURIComponent(user.username)}/tokens`,
        { label: name, scope: scope.value });
      const { token, ...info } = out;
      user.tokens = [...(user.tokens || []), info];
      refresh();
      label.value = '';
      showTokenOnce(view, out.username, token, `New API token "${info.label}" for ${out.username}`,
        'Shown only now - copy it into the app. Send it as the X-API-Key header.', newToken);
    } catch (err) { toast(`Not created: ${err.message}`, 'error'); }
    create.disabled = false;
  });

  refresh();
  return card('API tokens',
    h('p', { class: 'settings-help' },
      'For apps that cannot sign in through the browser: the phone app, the share shortcut, scripts. ',
      'Give each its own token, so one can be revoked without breaking the others. ',
      'A read-only token can only fetch (GET), not change anything.'),
    empty, table, newToken, form);
}

async function renderUsers(view) {
  const data = await api('GET', '/api/settings/users');
  const tbody = h('tbody');
  const countCells = {};
  for (const user of data.users) {
    countCells[user.username] = h('td', {}, tokenCount(user));
    tbody.append(h('tr', {},
      h('td', {}, user.username, user.username === data.me ? h('span', { class: 'settings-badge' }, 'you') : null),
      h('td', {}, h('span', { class: `settings-badge role-${user.role}` }, user.role)),
      h('td', {}, fmtAgo(user.last_seen)),
      countCells[user.username]));
  }

  const roots = h('div', { class: 'settings-checks' });
  for (const root of data.roots) {
    const cb = h('input', { type: 'checkbox' });
    cb.checked = root.guest_visible;
    cb.addEventListener('change', async () => {
      try {
        await api('PATCH', `/api/roots/${encodeURIComponent(root.id)}`, { guest_visible: cb.checked });
        toast(`${root.name}: ${cb.checked ? 'visible to guests' : 'hidden from guests'}`);
      } catch (err) {
        cb.checked = !cb.checked;
        toast(`Not saved: ${err.message}`, 'error');
      }
    });
    roots.append(h('label', { class: 'settings-check' }, cb, root.name));
  }

  view.append(
    card('Accounts',
      h('p', { class: 'settings-help' },
        'Accounts and passwords belong to Authelia, the single sign-on - nobody is created here. ',
        'AtriHord gives each person a role from their Authelia groups:'),
      h('ul', { class: 'settings-list' },
        h('li', {}, h('strong', {}, 'Admin: '), data.groups.admin.join(', ')),
        h('li', {}, h('strong', {}, 'Guest: '), data.groups.guest.join(', '),
          ' - the media library only, and only the libraries ticked below')),
      h('div', { class: 'settings-table-wrap' },
        h('table', { class: 'settings-table' },
          h('thead', {}, h('tr', {}, ['User', 'Role', 'Last seen', 'API tokens'].map((t) => h('th', {}, t)))),
          tbody))),
    tokensCard(view, data, countCells),
    card('Libraries guests can see', roots));
}

const SHARE_ICONS = {
  character: '\u{1F3AD}', person: '\u{1F464}', account: '\u{1F4E1}', folder: '\u{1F4C1}',
  pool: '\u{1F5C2}\u{FE0F}', image: '\u{1F5BC}\u{FE0F}', video: '\u{1F3AC}', music: '\u{1F3B5}', file: '\u{1F4C4}',
};
const SHARE_KIND_NAMES = {
  character: 'Character', person: 'Person', account: 'Account', folder: 'Folder', pool: 'Pool',
  image: 'Image', video: 'Video', music: 'Music', file: 'File',
};
const EXPIRY_CHOICES = [['never', 'Never'], ['1', 'In 1 day'], ['7', 'In 7 days'], ['30', 'In 30 days'],
  ['90', 'In 90 days'], ['365', 'In a year'], ['date', 'On a date…'], ['now', 'Expire now']];

function expiryFromChoice(choice) {
  const now = Date.now() / 1000;
  if (choice === 'never') return null;
  if (choice === 'now') return now;
  const days = Number(choice);
  return days > 0 ? now + days * 86400 : undefined;
}

function expiryText(share) {
  if (!share.expires_at) return 'Never expires';
  const left = share.expires_at - Date.now() / 1000;
  const date = new Date(share.expires_at * 1000)
    .toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
  if (left <= 0) return `Expired ${date}`;
  if (left < 86400) return `Expires in ${Math.max(1, Math.round(left / 3600))} h`;
  return `Expires ${date} (${Math.round(left / 86400)} days)`;
}

async function renderShares(view) {
  // The links themselves (list, rename, expiry, cover, pool items, revoke) are managed on the Shares page;
  // only the defaults for new links are a setting.
  view.append(card('New links', schemaForm('shares')),
    h('p', { class: 'settings-help' }, 'Existing share links are managed on the ',
      h('a', { href: '/media.html#shares', text: 'Shares page', onclick: (e) => { e.preventDefault(); document.getElementById('navShares').click(); } }), '.'));
}

// The cookie file is only ever put on the server by hand. This says whether
// yt-dlp will count it as signed in - its own rule, see youtube_cookie_status.
function youtubeCookieCard(yt) {
  const state = !yt.present ? 'No cookie file' : (yt.signed_in ? 'Signed in' : 'Signed out');
  const parts = [h('h3', {}, 'YouTube sign-in'),
    h('div', { class: 'settings-stats' },
      stat('yt-dlp sees', h('span', { class: yt.signed_in ? 'settings-ok' : 'settings-warning' }, state)),
      stat('Cookies in the file', yt.present ? fmtNumber(yt.cookies) : '-'),
      stat('File last written', yt.present ? fmtAgo(yt.modified_at) : '-'))];
  if (yt.present) {
    parts.push(h('p', { class: 'settings-help' },
      'yt-dlp writes the file back after every run, so a recent time does not mean a fresh export.'));
  }
  if (!yt.signed_in) {
    parts.push(
      h('p', {}, yt.present
        ? 'YouTube has ended this session (LOGIN_INFO is gone), so downloads run signed out and age-restricted and members-only videos are skipped.'
        : 'Without a cookie file, downloads run signed out and age-restricted and members-only videos are skipped.'),
      h('ol', { class: 'settings-list' },
        h('li', {}, 'Open a private browser window and sign in to YouTube.'),
        h('li', {}, 'In that same tab, open youtube.com/robots.txt.'),
        h('li', {}, 'Export the cookies as cookies.txt with a cookie-export extension.'),
        h('li', {}, 'Close the private window without signing out, and do not use that session again - YouTube replaces cookies that stay in use.'),
        h('li', {}, 'Copy the file to ', h('code', {}, yt.path || 'cookies_youtube.txt'), ' on the server.')),
      h('p', { class: 'settings-help' },
        "Age-restricted videos also need the account itself to pass YouTube's age check. An account used for downloading can be banned, so a second account is safer. Skipped videos are not marked as downloaded: running the same link again fetches only them."));
  }
  return parts;
}

async function renderDownloads(view) {
  view.append(schemaForm('downloads'));
  const cookieBox = card('YouTube sign-in', h('p', { class: 'settings-help' }, 'Loading…'));
  const box = card('Recent activity', h('p', { class: 'settings-help' }, 'Loading…'));
  view.append(cookieBox, box);
  try {
    const st = await api('GET', '/api/settings/stats');
    cookieBox.replaceChildren(...youtubeCookieCard(st.youtube_cookies || {}));
    const statuses = Object.entries(st.task_statuses || {})
      .map(([status, n]) => `${fmtNumber(n)} ${status.toLowerCase()}`).join(', ') || 'none';
    const rows = Object.entries(st.pipelines || {})
      .sort((a, b) => (b[1].weekly_usage || 0) - (a[1].weekly_usage || 0));
    fill(box, h('h3', {}, 'Recent activity'),
      h('div', { class: 'settings-stats' },
        stat('Downloaded in the last hour', fmtBytes(st.volume_1h_bytes)),
        stat('Downloaded in the last 24 h', fmtBytes(st.volume_24h_bytes)),
        stat('Tasks on the dashboard', statuses)),
      h('div', { class: 'settings-table-wrap' },
        h('table', { class: 'settings-table' },
          h('thead', {}, h('tr', {}, ['Pipeline', 'Queued', 'Speed now', 'Since restart', 'Runs this week'].map((t) => h('th', {}, t)))),
          h('tbody', {}, rows.map(([cat, p]) => h('tr', {},
            h('td', {}, cat), h('td', {}, fmtNumber(p.queued)), h('td', {}, `${p.rate_mbps} MiB/s`),
            h('td', {}, `${fmtNumber(p.session_total_mb)} MB`), h('td', {}, fmtNumber(p.weekly_usage))))))));
  } catch (err) {
    cookieBox.remove();
    box.append(h('p', { class: 'settings-error' }, err.message));
  }
}

async function renderImageProcessing(view) {
  view.append(schemaForm('image_processing'));
  const box = card('Measuring files');
  view.append(box);
  const draw = (dimensions, serverTime) => {
    const d = dimensions || {};
    let state = 'Not run since the server started.';
    if (d.running) state = `Running - started ${fmtAgo(d.started)} (${d.trigger}).`;
    else if (d.finished) state = `Last run finished ${fmtAgo(d.finished)} (${d.trigger}) - ${d.exit === 0 ? 'completed' : `exit code ${d.exit}`}.`;
    const run = h('button', { type: 'button', class: 'btn', text: 'Measure now', disabled: !!d.running });
    run.addEventListener('click', async () => {
      run.disabled = true;
      try {
        const out = await api('POST', '/api/settings/dimensions/run');
        toast(out.started ? 'Measuring started' : 'Already running');
        draw(out.state, serverTime);
      } catch (err) {
        toast(`Not started: ${err.message}`, 'error');
        run.disabled = false;
      }
    });
    fill(box, h('h3', {}, 'Measuring files'),
      h('p', { class: 'settings-help' },
        'Dimensions, frame rates and video lengths of new downloads, for the filters and the gallery; ',
        `entries of deleted files are removed. Server time now: ${serverTime || '?'}.`),
      h('p', {}, state),
      d.last_line ? h('pre', { class: 'settings-log' }, d.last_line) : null,
      run);
  };
  try {
    const st = await api('GET', '/api/settings/stats');
    draw(st.dimensions, st.server_time);
  } catch (err) {
    box.append(h('p', { class: 'settings-error' }, err.message));
  }
}

async function renderLiveUpscaling(view) {
  view.append(schemaForm('live_upscale'));
  const box = card('Cache', h('p', { class: 'settings-help' }, 'Loading…'));
  view.append(box);
  try {
    const st = await api('GET', '/api/media/upscale/stats');
    // Model names as the library shows them; the keys when the names cannot be had.
    const labels = await api('GET', '/api/media/upscale/config').then((c) => (c && c.model_labels) || {}, () => ({}));
    const models = Object.entries(st.models || {}).map(([m, n]) => `${fmtNumber(n)} ${labels[m] || m}`).join(', ') || 'none yet';
    const clear = h('button', { type: 'button', class: 'btn btn-danger', text: 'Clear cache', disabled: !st.entries });
    clear.addEventListener('click', async () => {
      if (!confirm(`Delete all ${fmtNumber(st.entries)} upscaled images? They are made again when looked at.`)) return;
      try {
        const out = await api('POST', '/api/media/upscale/clear');
        toast(`Removed ${fmtNumber(out.removed)} files`);
        route();
      } catch (err) { toast(`Not cleared: ${err.message}`, 'error'); }
    });
    const onThinPool = /^\/data2\//.test(st.cache_dir || '');
    fill(box, h('h3', {}, 'Cache'),
      h('div', { class: 'settings-stats' },
        stat('Upscaled images', fmtNumber(st.entries)),
        stat('Disk used', fmtBytes(st.bytes)),
        stat('By model', models),
        stat('Average GPU time', st.avg_seconds ? `${st.avg_seconds} s` : '-'),
        stat("Vision worker's limit", st.worker_max_output_mp ? `${st.worker_max_output_mp} MP` : 'unknown')),
      h('p', { class: 'settings-help' }, 'Folder: ', h('code', {}, st.cache_dir || '?')),
      onThinPool ? h('p', { class: 'settings-warning' },
        'This is the fallback on /data2, a thin-provisioned pool. Create the folder on the media disk with ',
        h('code', {}, 'sudo install -d -o <service user> -m 755 <folder shown above>'),
        ' on the media VM and the cache moves there within ten minutes.') : null,
      (st.jobs || []).length ? h('p', {}, 'In progress: ',
        st.jobs.map((j) => `${j.path.split('/').pop()} (${j.status})`).join(', ')) : null,
      clear);
  } catch (err) {
    box.append(h('p', { class: 'settings-error' }, err.message));
  }
}

// ------------------------------------------------------ worker status --
// What the indexer, the vision worker and the 3D conversion are doing, and why
// the indexer waits. Everything comes from this server (/api/media/worker-status,
// admin only), which reads its own files and asks the worker itself: the
// worker's address and token never reach the browser. Any of the three may be
// absent on a host (no indexer, no worker, no 3D add-on) and the page says so.
function fmtDuration(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  if (s < 90) return `${s} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${(s / 3600).toFixed(1)} h`;
}

const WORKER_STATE_TEXT = {
  not_configured: 'Not configured',
  unreachable: 'Not reachable',
  refused: 'Refused the access token',
  unavailable: 'Not offered by this worker',
};

function workerStateText(w) {
  const text = WORKER_STATE_TEXT[w.state] || w.state || '?';
  return w.error && w.state !== 'not_configured' ? `${text} (${w.error})` : text;
}

function statusLine(label, value) {
  return h('p', { class: 'settings-help' }, h('strong', {}, `${label}: `), value);
}

function indexerCard(ix, now) {
  const stateText = !ix.seen ? 'No indexer has reported to this server'
    : { stopped: 'Not running', waiting: 'Waiting', indexing: 'Indexing', idle: 'Idle' }[ix.state] || ix.state;
  const retryIn = ix.retry_at ? Math.max(0, ix.retry_at - now) : null;
  return card('Indexer',
    h('div', { class: 'settings-stats' },
      stat('State', stateText),
      stat('Pass', ix.task || '-'),
      stat('Left in this sweep', ix.seen ? fmtNumber(ix.left) : '-'),
      stat('Failed in this sweep', ix.seen ? fmtNumber(ix.failed) : '-')),
    ix.state === 'waiting'
      ? statusLine('Why it waits', ix.why || 'the worker gave no reason (outside its processing hours, or busy)')
      : null,
    ix.state === 'waiting' && retryIn !== null
      ? statusLine('Looks again in', fmtDuration(retryIn)) : null,
    ix.beat_age_s !== null && ix.beat_age_s !== undefined
      ? h('p', { class: 'settings-help' }, `Last heard from ${fmtDuration(ix.beat_age_s)} ago.`) : null);
}

function workerCard(w, tagging) {
  if (w.state !== 'ok') {
    return card('Vision worker', h('p', { class: 'settings-help' }, workerStateText(w)));
  }
  const tg = w.tagger || {};
  return card('Vision worker',
    h('div', { class: 'settings-stats' },
      stat('Paused', w.paused ? 'yes' : 'no'),
      stat('Models loaded', (w.loaded || []).join(', ') || 'none'),
      stat('Idle for', w.idle_for_s != null ? fmtDuration(w.idle_for_s) : '-'),
      stat('Seconds per image', w.seconds_per_image != null ? String(w.seconds_per_image) : '-'),
      stat('Upscales served', fmtNumber(w.upscales)),
      stat('Upscales waiting', fmtNumber(w.upscale_waiting)),
      stat('VRAM in use', w.vram_allocated_mb != null ? `${fmtNumber(w.vram_allocated_mb)} MB` : '-')),
    w.windows ? statusLine('Processing hours', w.windows) : null,
    statusLine('Tagger', tg.id ? `${tg.id}${tg.source ? ` (${tg.source})` : ''}` : 'not reported'),
    w.last_error ? h('p', { class: 'settings-error' }, `Last error: ${w.last_error}`) : null,
    tagging && tagging.total !== null && tagging.total !== undefined
      ? statusLine('Tag progress',
        `${fmtNumber(tagging.done)} of ${fmtNumber(tagging.total)} files carry ` +
        (tagging.model ? `the tagger ${tagging.model}` : 'any tag stamp (the worker did not name its tagger)'))
      : null);
}

function stereoCard(st) {
  const w = st.worker || {};
  const q = st.queue || {};
  const queueCounts = Object.entries(q.counts || {}).map(([k, n]) => `${fmtNumber(n)} ${k}`).join(', ');
  const parts = [];
  if (!st.enabled && w.state !== 'ok') {
    return card('3D conversion', h('p', { class: 'settings-help' },
      w.state === 'not_configured' || w.state === 'unavailable' ? 'Not in use on this server.' : workerStateText(w)));
  }
  parts.push(statusLine('Switched on here', st.enabled ? 'yes' : 'no'));
  if (w.state === 'ok') {
    const run = w.running;
    parts.push(h('div', { class: 'settings-stats' },
      stat('Running', run ? `${run.label || run.kind || 'job'}` : 'nothing'),
      stat('Files in the job', run && run.files ? fmtNumber(run.files) : '-'),
      stat('Running for', run && run.running_s != null ? fmtDuration(run.running_s) : '-'),
      stat('Waiting on the worker', fmtNumber(w.waiting)),
      stat('Disk free there', w.disk_free_gb != null ? `${w.disk_free_gb} GB` : '-')));
    const counts = Object.entries(w.counts || {}).map(([k, n]) => `${fmtNumber(n)} ${k}`).join(', ');
    parts.push(statusLine('Jobs on the worker', counts || 'none'));
    parts.push(statusLine('New work may start',
      w.gate && w.gate.open === false ? `no - ${w.gate.reason || 'the worker did not say why'}` : 'yes'));
  } else {
    parts.push(statusLine('Worker', workerStateText(w)));
  }
  parts.push(statusLine('Waiting in this server’s queue',
    q.state === 'ok' ? (queueCounts || 'nothing')
      : (q.state === 'none' ? 'no queue yet' : `unreadable (${q.error || '?'})`)));
  return card('3D conversion', ...parts);
}

async function renderVisionWorker(view) {
  const box = h('div', {}, h('p', { class: 'settings-help' }, 'Loading…'));
  view.append(schemaForm('vision_worker'), box, card('On the worker itself',
    h('p', { class: 'settings-help' },
      'Processing hours, memory limits, model folders and the tagger are set in ', h('code', {}, 'vision_config.json'),
      ' on the machine with the GPU, next to the worker. They cannot be changed from here. Which GPU does what is under ',
      sectionLink('gpu', 'GPU'), '.')));
  async function load() {
    try {
      const d = await api('GET', '/api/media/worker-status');
      const now = Date.now() / 1000;
      fill(box, indexerCard(d.indexer || {}, now), workerCard(d.worker || {}, d.tagging),
        stereoCard(d.stereo || {}));
    } catch (err) {
      fill(box, h('p', { class: 'settings-error' }, err.message));
    }
  }
  await load();
  const poll = () => setTimeout(async () => {
    if (!box.isConnected) return;              // another section was opened
    await load();
    poll();
  }, 5000);
  poll();
}

// The cover job: the settings, then what it has done and what is left. It
// runs for weeks, so this page is where anyone finds out whether it is still
// going and what it changed last.
async function renderSongCovers(view) {
  view.append(schemaForm('song_covers'));
  const box = card('Progress', h('p', { class: 'settings-help' }, 'Loading\u2026'));
  view.append(box);
  const draw = (st) => {
    const states = st.states || {};
    const queued = states.queued || 0;
    const reasons = Object.entries(st.queued_by_reason || {})
      .map(([r, n]) => `${fmtNumber(n)} ${{ asked: 'asked for', missing: 'without a cover', black: 'black',
        channel: 'from an intro channel', all: 'everything else' }[r] || r}`).join(', ');
    const scan = h('button', { type: 'button', class: 'btn', text: 'Look for songs to fix' });
    scan.addEventListener('click', async () => {
      scan.disabled = true;
      try {
        const out = await api('POST', '/api/music/covers/scan', {});
        toast(out.running ? 'Reading the songs\u2026 (it keeps going in the background)'
          : `${fmtNumber(out.seen)} songs read, ${fmtNumber(out.queued)} queued`);
        const again = await api('GET', '/api/music/covers');
        draw(again);
      } catch (err) {
        toast(`Not started: ${err.message}`, 'error');
        scan.disabled = false;
      }
    });
    fill(box, h('h3', {}, 'Progress'),
      h('div', { class: 'settings-stats' },
        stat('Waiting', fmtNumber(queued)),
        stat('Remade', fmtNumber(st.changed || 0)),
        stat('Left as they were', fmtNumber(states.kept || 0)),
        stat('Could not be fetched', fmtNumber(states.failed || 0)),
        stat('Nothing to do', fmtNumber(states.skipped || 0)),
        stat('At this rate, done in', queued ? `${st.hours_left} h of running` : '-')),
      h('p', { class: 'settings-help' },
        st.enabled ? 'Running: ' : 'Switched off. ',
        queued ? `${reasons}.` : 'nothing waiting.',
        st.current ? ` Now: ${st.current}.` : '',
        st.scanned_at ? ` Songs last read ${fmtAgo(st.scanned_at)}.` : ' The songs have not been read yet.'),
      (st.recent || []).length ? h('table', { class: 'settings-table' },
        h('thead', {}, h('tr', {}, h('th', {}, 'Song'), h('th', {}, 'What happened'), h('th', {}, 'When'))),
        h('tbody', {}, (st.recent || []).map((r) => h('tr', {},
          h('td', {}, r.path), h('td', {}, `${r.state}: ${r.note || ''}`), h('td', {}, fmtAgo(r.last)))))) : null,
      scan);
  };
  try {
    draw(await api('GET', '/api/music/covers'));
  } catch (err) {
    fill(box, h('h3', {}, 'Progress'), h('p', { class: 'settings-error' }, err.message));
  }
}

// Intro & outro cutting (video_trim.py): the settings form, then the review list.
// Nothing is cut until an entry is approved here. The list refreshes itself while
// the section stays open, because the work runs in the background.
const TRIM_KIND = { intro: 'Intro', outro: 'Outro' };
const TRIM_STATES = { pending: 'waiting for approval', approved: 'approved', rejected: 'rejected' };

async function renderVideoTrim(view) {
  view.append(schemaForm('video_trim'));
  const box = card('Detected intros and outros', h('p', { class: 'settings-help' }, 'Loading…'));
  view.append(box);
  let timer = null;
  const expandedVideos = new Set();
  const videoPreviews = new Map();

  const act = async (sig, action, body, message) => {
    try {
      await api('POST', `/api/media/trim/${sig.id}/${action}`, body || {});
      toast(message);
      await load();
    } catch (err) {
      toast(`Not done: ${err.message}`, 'error');
    }
  };

  const entry = (sig) => {
    const counts = sig.counts || {};
    const videoList = h('ul', { class: 'settings-help',
      style: 'max-height:320px;overflow:auto;padding-left:20px;overflow-wrap:anywhere' });
    const videos = h('details', {},
      h('summary', { style: 'cursor:pointer' }, `Videos (${sig.videos}) — open a preview`), videoList);
    let loadingVideos = false;
    videos.addEventListener('toggle', async () => {
      if (!videos.open) { expandedVideos.delete(sig.id); return; }
      expandedVideos.add(sig.id);
      if (loadingVideos) return;
      loadingVideos = true;
      try {
        let preview = videoPreviews.get(sig.id);
        if (!preview || preview.count !== sig.videos) {
          fill(videoList, h('li', {}, 'Loading videos…'));
          const data = await api('GET', `/api/media/trim/${encodeURIComponent(sig.id)}/preview`);
          preview = { count: sig.videos, members: data.members || [] };
          videoPreviews.set(sig.id, preview);
        }
        fill(videoList, ...preview.members.map((member) => h('li', {},
          h('a', {
            href: '/media.html?' + new URLSearchParams({ file: member.path, fileRoot: sig.root }),
            target: '_blank', rel: 'noopener noreferrer', title: member.path,
          }, member.path.split('/').pop() || member.path))));
      } catch (err) {
        fill(videoList, h('li', {}, `Could not load videos: ${err.message}. Close and reopen to retry.`));
      } finally {
        loadingVideos = false;
      }
    });
    videos.open = expandedVideos.has(sig.id);
    const frames = h('div', { style: 'display:flex;gap:6px;flex-wrap:wrap;margin:6px 0' },
      Array.from({ length: sig.preview_frames || 0 }, (_, i) => h('img', {
        src: `/api/media/trim/${sig.id}/frame/${i}`, alt: `${TRIM_KIND[sig.kind]} frame ${i + 1}`,
        loading: 'lazy', style: 'height:72px;border-radius:4px', onerror: (e) => e.target.remove(),
      })));
    const auto = h('input', { type: 'checkbox', class: 'settings-switch' });
    auto.checked = !!sig.auto_delete;
    auto.addEventListener('change', () => act(sig, 'auto-delete', { value: auto.checked },
      auto.checked ? 'Originals are deleted right after each cut' : 'Originals are kept'));
    const buttons = [];
    if (sig.status !== 'approved') {
      buttons.push(h('button', { type: 'button', class: 'btn', text: 'Approve cut',
        onclick: () => act(sig, 'approve', null, 'Approved - cutting in the background') }));
    }
    if (sig.status === 'pending') {
      buttons.push(h('button', { type: 'button', class: 'btn btn-quiet', text: 'Reject',
        onclick: () => act(sig, 'reject', null, 'Rejected') }));
    }
    if (sig.originals_kept) {
      buttons.push(h('button', { type: 'button', class: 'btn btn-quiet', text: 'Undo',
        title: 'Write the kept originals back',
        onclick: () => confirm(`Restore ${sig.originals_kept} original video(s)?`)
          && act(sig, 'undo', null, 'Restoring in the background') }));
      buttons.push(h('button', { type: 'button', class: 'btn btn-quiet', text: 'Delete originals',
        title: 'Delete the kept originals; the cut can then not be undone',
        onclick: () => confirm(`Delete ${sig.originals_kept} kept original(s), ${fmtBytes(sig.originals_bytes)}? `
          + 'The cut can then not be undone.') && act(sig, 'delete-originals', null, 'Deleting in the background') }));
    }
    const done = counts.cut || 0;
    const parts = [`${sig.videos} video${sig.videos === 1 ? '' : 's'}`, `${sig.length_s} s`,
      TRIM_STATES[sig.status] || sig.status];
    if (done) parts.push(`${done} cut`);
    if (counts.skipped) parts.push(`${counts.skipped} skipped`);
    if (counts.error) parts.push(`${counts.error} failed`);
    if (sig.originals_kept) parts.push(`originals kept: ${sig.originals_kept} (${fmtBytes(sig.originals_bytes)})`);
    return h('div', { class: 'settings-field', 'data-id': sig.id },
      h('div', { class: 'settings-label' }, `${TRIM_KIND[sig.kind] || sig.kind} · ${sig.root}/${sig.folder || ''}`),
      h('div', { class: 'settings-control' },
        h('p', { class: 'settings-help' }, parts.join(' · ')),
        frames,
        videos,
        (sig.errors || []).length ? h('p', { class: 'settings-help' },
          sig.errors.map((e) => h('div', {}, `${e.path}: ${e.state} - ${e.note}`))) : null,
        h('label', { class: 'settings-check' }, auto, 'Delete originals automatically'),
        h('p', { class: 'settings-actions' }, buttons)));
  };

  // After a cut, the 3D and Smooth motion work that existed for the old version is made again.
  const redoLine = (redo) => {
    if (!redo) return null;
    const d = redo.stereo3d || {};
    const i = redo.interp || {};
    const parts = [];
    const three = [d.queued ? `${d.queued} waiting` : '', d.running ? `${d.running} converting` : '',
      d.failed ? `${d.failed} failed` : ''].filter(Boolean);
    if (three.length || d.requeued_total) parts.push(`3D redo: ${three.join(', ') || 'none waiting'}`
      + (d.requeued_total ? ` (${d.requeued_total} re-queued since start)` : ''));
    const smooth = [i.queued ? `${i.queued} waiting` : '', i.running ? `${i.running} running` : '',
      i.failed ? `${i.failed} failed` : ''].filter(Boolean);
    if (smooth.length || i.finished) parts.push(`Smooth motion redo: ${smooth.join(', ') || 'none waiting'}`
      + (i.finished ? ` (${i.finished} done since start)` : ''));
    const bad = (i.jobs || []).filter((j) => j.state === 'failed' || (j.error && j.state === 'queued'));
    return parts.length ? h('p', { class: 'settings-help' }, `After a cut: ${parts.join(' · ')}.`,
      bad.slice(0, 3).map((j) => h('div', { title: j.error || '' }, `${j.path}: ${j.state}${j.error ? ` - ${j.error}` : ''}`))) : null;
  };

  const draw = (data) => {
    const st = data.status;
    const run = h('button', { type: 'button', class: 'btn', text: 'Look for intros and outros now',
      onclick: async () => {
        try { await api('POST', '/api/media/trim/run', {}); toast('Looking in the background'); }
        catch (err) { toast(`Not started: ${err.message}`, 'error'); }
      } });
    const groups = ['pending', 'approved', 'rejected'].map((status) => {
      const list = data.signatures.filter((x) => x.status === status);
      return list.length ? h('div', {}, h('h4', {}, `${capitalise(TRIM_STATES[status])} (${list.length})`),
        list.map(entry)) : null;
    });
    fill(box, h('h3', {}, 'Detected intros and outros'),
      h('p', { class: 'settings-help' },
        st.enabled ? 'On. ' : 'Switched off. ',
        st.current ? `Now: ${st.current}. ` : '',
        st.queued ? `${st.queued} job${st.queued === 1 ? '' : 's'} waiting. ` : '',
        st.last_pass ? `Last daily pass ${fmtAgo(st.last_pass)}.` : 'No daily pass yet.'),
      redoLine(data.redo),
      data.signatures.length ? groups : h('p', { class: 'settings-help' }, 'Nothing found yet.'), run);
  };

  async function load() {
    try {
      draw(await api('GET', '/api/media/trim'));
    } catch (err) {
      fill(box, h('h3', {}, 'Detected intros and outros'), h('p', { class: 'settings-error' }, err.message));
    }
  }
  await load();
  timer = setInterval(() => {
    if (!box.isConnected) { clearInterval(timer); return; }
    // Not while a button's confirm dialog or a checkbox is being used.
    if (!document.hidden) load();
  }, 15000);
}

// Character blacklist (server.py, "Character blacklist"): one list for everybody, because
// trashing removes the files for everybody. Adding goes through a preview and an explicit
// confirmation that states the number of files; the files go to the trash (restorable) and
// new ones are trashed as the tagger finds them. Removing an entry restores nothing - the
// trash does that, and files restored from it are exempted below.
async function renderCharacterBlacklist(view) {
  const limits = card('Limits', schemaForm('character_blacklist'));
  const addBox = card('Add a character');
  const listBox = card('Blacklisted characters', h('p', { class: 'settings-help' }, 'Loading…'));
  const exemptBox = card('Exemptions');
  view.append(
    h('p', { class: 'settings-help' },
      'A blacklisted character is hidden from the character pages. Files showing only blacklisted characters are moved to the trash with a ban, so the downloaders do not fetch them again; a picture that also shows a character not on the list is kept. '
      + 'The tagger\'s new results are checked every 10 minutes. Removing a character from the list restores nothing; '
      + 'restore its batch from the trash instead.'),
    addBox, listBox, exemptBox, limits);

  // ---- add: type-ahead, preview, confirm
  const input = h('input', { type: 'text', class: 'settings-input settings-wide', list: 'charblSuggest',
    placeholder: 'Type a character name…', autocomplete: 'off' });
  const suggest = h('datalist', { id: 'charblSuggest' });
  const variants = h('input', { type: 'checkbox', class: 'settings-switch' });
  variants.checked = true;
  const minP = h('input', { type: 'number', class: 'settings-input', min: 0, max: 1, step: 0.05,
    placeholder: 'default', 'aria-label': 'Minimum confidence for this character' });
  const found = new Map();                       // label text -> pool tag
  let typing = 0;
  input.addEventListener('input', async () => {
    const q = input.value.trim();
    const mine = ++typing;
    if (q.length < 2 || found.has(q)) return;
    try {
      const out = await api('GET', `/api/media/characters?limit=8&q=${encodeURIComponent(q)}`);
      if (mine !== typing) return;
      found.clear();
      const options = out.items.map((it) => {
        const text = `${it.label}${it.series ? ' · ' + it.series : ''}`;
        found.set(text, it.tag);
        return h('option', { value: text }, `${fmtNumber(it.count)} files`);
      });
      fill(suggest, options);
    } catch (err) { /* the type-ahead is a convenience */ }
  });

  const dialog = h('dialog', { class: 'settings-card', style: 'max-width:34rem' });
  document.body.append(dialog);
  const closeDialog = () => { if (dialog.open) dialog.close(); };

  const preview = async () => {
    const text = input.value.trim();
    const tag = found.get(text) || text.replace(/ /g, '_');
    if (!tag) { toast('Pick a character first', 'error'); return; }
    const body = { tag, include_variants: variants.checked };
    if (minP.value !== '') body.min_p = Number(minP.value);
    let pv;
    try { pv = await api('POST', '/api/media/characters/blacklist/preview', body); }
    catch (err) { toast(`No preview: ${err.message}`, 'error'); return; }
    const confirmBtn = h('button', { type: 'button', class: 'btn', text:
      pv.count ? `Trash ${fmtNumber(pv.count)} file${pv.count === 1 ? '' : 's'} and blacklist` : 'Blacklist (nothing to trash now)' });
    confirmBtn.disabled = pv.already_listed;
    confirmBtn.addEventListener('click', async () => {
      confirmBtn.disabled = true;
      try {
        await api('POST', '/api/media/characters/blacklist',
          { ...body, confirm: true, expected_count: pv.count });
        toast('Blacklisted - trashing in the background');
        closeDialog();
        input.value = '';
        await load();
      } catch (err) {
        const grew = err.data && err.data.code === 'count_grew';
        toast(grew ? `${err.data.count} files match now, ${pv.count} were previewed. Preview again.`
          : `Not added: ${err.message}`, 'error');
        closeDialog();
      }
    });
    fill(dialog,
      h('h3', {}, `Blacklist ${pv.tag}?`),
      h('p', {}, pv.count
        ? `${fmtNumber(pv.count)} file${pv.count === 1 ? '' : 's'} will be moved to the trash with a ban, for everybody. `
          + 'They stay restorable from the trash for 30 days.'
        : 'No file matches right now. New ones will be trashed as the tagger finds them.'),
      h('p', {}, pv.kept_shared
        ? `${fmtNumber(pv.kept_shared)} picture${pv.kept_shared === 1 ? ' that also shows' : 's that also show'} a character not on the list ${pv.kept_shared === 1 ? 'is' : 'are'} kept.`
        : 'Pictures that also show a character not on the list are kept.'),
      pv.already_listed ? h('p', { class: 'settings-error' }, 'This character is already on the list.') : null,
      h('p', { class: 'settings-help' },
        `Covers ${pv.variants.length} tag${pv.variants.length === 1 ? '' : 's'} at confidence ${pv.min_p} or more: `,
        pv.variants.join(', ')),
      pv.samples.length ? h('p', { class: 'settings-help' }, 'For example: ',
        pv.samples.map((s) => s.path).join(' · ')) : null,
      h('p', { class: 'settings-actions' }, confirmBtn,
        h('button', { type: 'button', class: 'btn btn-quiet', text: 'Cancel', onclick: closeDialog })));
    dialog.showModal();
  };

  fill(addBox,
    h('h3', {}, 'Add a character'),
    h('div', { class: 'settings-field' },
      h('label', { class: 'settings-label' }, 'Character'),
      h('div', { class: 'settings-control' }, input, suggest)),
    h('label', { class: 'settings-check' }, variants, 'Include costumes and other variants of the character'),
    h('div', { class: 'settings-field' },
      h('label', { class: 'settings-label' }, 'Minimum confidence'),
      h('div', { class: 'settings-control' }, minP,
        h('p', { class: 'settings-help' }, 'Empty = the server default. A higher value leaves doubtful files alone.'))),
    h('p', { class: 'settings-actions' },
      h('button', { type: 'button', class: 'btn', text: 'Preview…', onclick: preview })));

  // ---- the list and the exemptions
  const draw = (data) => {
    const st = data.status || {};
    const last = st.last;
    const sweep = st.running ? 'A sweep is running. ' : st.pending ? 'A sweep is waiting. ' : '';
    const lastText = last
      ? `Last sweep ${fmtAgo(last.at)}: ${fmtNumber(last.trashed)} trashed`
        + (last.deferred ? `, ${fmtNumber(last.deferred)} left for the next sweep` : '')
        + (last.failed ? `, ${fmtNumber(last.failed)} failed` : '')
        + (last.missing ? `, ${fmtNumber(last.missing)} in the index but gone from disk` : '')
        + (last.error ? ` (error: ${last.error})` : '') + '.'
      : 'No sweep since the server started.';
    const rows = data.entries.map((e) => h('div', { class: 'settings-field', 'data-tag': e.tag },
      h('div', { class: 'settings-label' }, e.tag),
      h('div', { class: 'settings-control' },
        h('p', { class: 'settings-help' },
          `${fmtNumber(e.matches)} file${e.matches === 1 ? '' : 's'} still match`,
          e.kept_shared ? ` · ${fmtNumber(e.kept_shared)} shared with other characters kept` : '',
          e.include_variants ? ` · with variants (${e.variants.length} tags)` : ' · this tag only',
          e.min_p !== null && e.min_p !== undefined ? ` · min confidence ${e.min_p}` : '',
          ` · added by ${e.added_by || '?'} ${fmtAgo(e.added_at)}`),
        h('p', { class: 'settings-actions' },
          h('button', { type: 'button', class: 'btn btn-quiet', text: 'Remove',
            title: 'Stops trashing new files. Restores nothing.',
            onclick: async () => {
              if (!confirm(`Remove ${e.tag} from the blacklist? Files already trashed stay in the trash.`)) return;
              try { await api('DELETE', `/api/media/characters/blacklist?tag=${encodeURIComponent(e.tag)}`); toast('Removed'); await load(); }
              catch (err) { toast(`Not removed: ${err.message}`, 'error'); }
            } })))));
    fill(listBox, h('h3', {}, 'Blacklisted characters'),
      h('p', { class: 'settings-help' }, sweep + lastText,
        ` Minimum confidence ${data.min_p}, at most ${fmtNumber(data.max_per_sweep)} files per sweep.`),
      rows.length ? rows : h('p', { class: 'settings-help' }, 'The list is empty.'));

    const ex = data.exemptions.map((x) => h('div', { class: 'settings-field' },
      h('div', { class: 'settings-label' }, `${x.root}`),
      h('div', { class: 'settings-control' },
        h('p', { class: 'settings-help' }, x.path, ` · restored ${fmtAgo(x.at)}`),
        h('p', { class: 'settings-actions' },
          h('button', { type: 'button', class: 'btn btn-quiet', text: 'Clear',
            title: 'The next sweep may trash this file again',
            onclick: async () => {
              try {
                await api('DELETE', `/api/media/characters/blacklist/exemptions?root=${encodeURIComponent(x.root)}&path=${encodeURIComponent(x.path)}`);
                await load();
              } catch (err) { toast(`Not cleared: ${err.message}`, 'error'); }
            } })))));
    fill(exemptBox, h('h3', {}, `Exemptions (${data.exemptions.length})`),
      h('p', { class: 'settings-help' },
        'Files restored from a blacklist batch. The sweep never trashes them again until the exemption is cleared.'),
      ex.length ? ex : h('p', { class: 'settings-help' }, 'None.'),
      ex.length > 1 ? h('p', { class: 'settings-actions' }, h('button', { type: 'button', class: 'btn btn-quiet',
        text: 'Clear all',
        onclick: async () => {
          if (!confirm('Clear every exemption? The next sweep may trash those files again.')) return;
          try { await api('DELETE', '/api/media/characters/blacklist/exemptions?all=1'); await load(); }
          catch (err) { toast(`Not cleared: ${err.message}`, 'error'); }
        } })) : null);
  };

  async function load() {
    try {
      draw(await api('GET', '/api/media/characters/blacklist'));
    } catch (err) {
      fill(listBox, h('h3', {}, 'Blacklisted characters'), h('p', { class: 'settings-error' }, err.message));
    }
  }
  await load();
  const poll = () => setTimeout(async () => {
    if (!listBox.isConnected) { dialog.remove(); return; }    // another section was opened
    if (!document.hidden && !dialog.open) await load();
    poll();
  }, 10000);
  poll();
}

// 2D -> 3D (stereo3d.py): the settings form, then the queue with progress and
// the 3D cache. The queue refreshes itself while the section stays open.
const LANE_NAMES = { manual: 'Requested', favorite: 'Favourite', redo: 'Redo after cut' };

function stereo3dStatusText(it) {
  if (it.state === 'failed') return `Failed${it.error ? `: ${it.error}` : ''}`;
  if (it.state === 'queued') {
    const wait = Math.round(Number(it.not_before || 0) - Date.now() / 1000);
    return wait > 0 ? `Queued, trying again in ${wait} s${it.error ? ` (${it.error})` : ''}` : 'Queued';
  }
  return Stereo3d.progressText(it);
}

async function renderStereo3d(view) {
  view.append(schemaForm('stereo3d'));
  const box = card('Conversion queue', h('p', { class: 'settings-help' }, 'Loading…'));
  const cacheBox = card('3D cache');
  view.append(box, cacheBox);

  // One place for "ask, do it, say so, redraw".
  const act = async (button, method, url, body, done) => {
    button.disabled = true;
    try {
      const out = await api(method, url, body);
      toast(done(out));
      await load();
    } catch (err) {
      toast(`Not done: ${err.message}`, 'error');
      button.disabled = false;
    }
  };

  const draw = (ov) => {
    const items = ov.items || [];
    const failed = items.filter((i) => i.state === 'failed');
    const w = ov.worker || {};
    const ws = w.status || {};
    const cache = ov.cache || {};
    const counts = Object.entries(ws.counts || {}).filter(([, n]) => n).map(([k, n]) => `${k} ${n}`).join(', ');

    const rows = items.map((it) => {
      const name = String(it.path || '').split('/').pop() || it.key;
      const buttons = [];
      if (it.state === 'failed') {
        const retry = h('button', { type: 'button', class: 'btn', text: 'Retry' });
        retry.addEventListener('click', () => act(retry, 'POST', '/api/media/3d/retry', { key: it.key },
          (o) => (o.retried ? 'Back in the queue' : 'Nothing to retry')));
        buttons.push(retry);
      }
      const running = !['queued', 'failed'].includes(it.state);
      const remove = h('button', { type: 'button', class: 'btn btn-danger', text: 'Remove' });
      remove.addEventListener('click', () => {
        const what = running ? `Stop the running conversion of ${name} and remove it?` : `Remove ${name} from the queue?`;
        if (!window.confirm(what)) return;
        act(remove, 'DELETE', `/api/media/3d/queue?key=${encodeURIComponent(it.key)}`, null,
          (o) => (o.removed ? 'Removed' : 'It was gone already'));
      });
      buttons.push(remove);
      return h('tr', { class: it.state === 'failed' ? 'is-muted' : null },
        h('td', { class: 'is-wrap', title: it.path || '' }, name),
        h('td', {}, it.kind === 'picture' ? 'Picture' : 'Video'),
        h('td', {}, LANE_NAMES[it.lane] || capitalise(it.lane || '')),
        h('td', { class: 'is-wrap' }, stereo3dStatusText(it)),
        h('td', {}, fmtNumber(it.attempts)),
        h('td', {}, h('div', { class: 'settings-row-actions' }, buttons)));
    });

    const retryAll = h('button', { type: 'button', class: 'btn', text: `Retry ${failed.length} failed` });
    retryAll.addEventListener('click', () => act(retryAll, 'POST', '/api/media/3d/retry', { all: true },
      (o) => `${fmtNumber(o.retried)} back in the queue`));
    const clear = h('button', { type: 'button', class: 'btn btn-danger', text: 'Clear queue' });
    clear.addEventListener('click', () => {
      if (!window.confirm(`Remove all ${items.length} item(s) from the queue? A running conversion is stopped.`)) return;
      act(clear, 'DELETE', '/api/media/3d/queue?all=1', null, (o) => `${fmtNumber(o.removed)} removed`);
    });

    fill(box, h('h3', {}, 'Conversion queue'),
      ov.enabled && ov.gpu_off ? h('p', { class: 'settings-warning' }, `Waiting: ${ov.gpu_off}. The queue is kept. `,
        sectionLink('gpu', 'GPU settings')) : null,
      ov.enabled ? null : h('p', { class: 'settings-help' }, 'Switched off: nothing is started, the queue is kept.'),
      cache.problem ? h('p', { class: 'settings-error' }, cache.problem) : null,
      w.error ? h('p', { class: 'settings-error' },
        `Vision worker: ${w.error}${w.retry_in_s ? ` (next try in ${w.retry_in_s} s)` : ''}`) : null,
      h('div', { class: 'settings-stats' },
        stat('In the queue', fmtNumber(items.length)),
        stat('Failed', fmtNumber(failed.length)),
        stat('Worker', ws.available ? 'ready' : (w.error ? 'not reachable' : (ws.missing ? 'not ready' : '-'))),
        stat('Worker disk free', ws.disk_free_gb != null ? `${fmtNumber(Math.round(ws.disk_free_gb))} GB` : '-')),
      ws.available === false && ws.missing ? h('p', { class: 'settings-error' },
        `The worker cannot convert yet: ${Array.isArray(ws.missing) ? ws.missing.join(', ') : ws.missing}`) : null,
      counts ? h('p', { class: 'settings-help' }, `On the worker: ${counts}${ws.paused ? ' (paused)' : ''}.`) : null,
      rows.length ? h('div', { class: 'settings-table-wrap' },
        h('table', { class: 'settings-table' },
          h('thead', {}, h('tr', {}, ['File', 'Kind', 'Started by', 'Status', 'Attempts', ''].map((t) => h('th', {}, t)))),
          h('tbody', {}, rows)))
        : h('p', { class: 'settings-help' }, 'Nothing is waiting. Admins start a conversion with Convert to 3D '
          + 'in the media library.'),
      h('div', { class: 'settings-row-actions' }, failed.length ? retryAll : null, items.length ? clear : null),
      ov.last_step ? h('p', { class: 'settings-help' }, `Last step: ${ov.last_step}`) : null);

    const wipe = h('button', { type: 'button', class: 'btn btn-danger', text: 'Clear cache', disabled: !cache.entries });
    wipe.addEventListener('click', () => {
      if (!window.confirm(`Delete all ${cache.entries} converted file(s) (${cache.gb} GB)? `
        + 'They have to be converted again before they can be watched.')) return;
      act(wipe, 'DELETE', '/api/settings/3d/cache', null, (o) => `${fmtNumber(o.removed)} conversion(s) deleted`);
    });
    fill(cacheBox, h('h3', {}, '3D cache'),
      h('div', { class: 'settings-stats' },
        stat('Conversions kept', fmtNumber(cache.entries)),
        stat('Size', `${cache.gb != null ? cache.gb : 0} GB`),
        stat('Limit', cache.max_gb ? `${fmtNumber(cache.max_gb)} GB` : '-')),
      h('p', { class: 'settings-help' }, `Folder: ${cache.dir || 'not set'}. Over the limit, the least recently watched `
        + 'conversions go first; favourites of admins last.'),
      wipe);
  };

  async function load() {
    try {
      draw(await api('GET', '/api/settings/3d'));
    } catch (err) {
      fill(box, h('h3', {}, 'Conversion queue'), h('p', { class: 'settings-error' }, err.message));
    }
  }
  await load();
  const poll = () => setTimeout(async () => {
    if (!box.isConnected) return;              // another section was opened
    await load();
    poll();
  }, 5000);
  poll();
}

// Optional modules (module_manager.py, MODULE_SYSTEM_PLAN.md): browser-only feature folders such as the music
// visualizer. Installed ones live in web_files/js/modules/; the online repo's list is signed, and the server checks
// the signature and every file before it installs anything.
// ------------------------------------------------------------------ watch --
// TMDb key and token for the watch site's artwork, cast and ratings. They are
// kept on the server (mode 600, outside the repo) and never sent back: the
// fields show the stored value masked, and only a field you type in is changed.
async function drawWatchMetadata(box) {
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
      try { await api('PUT', '/api/watch/meta/settings', { [field]: '' }); toast('Removed.'); drawWatchMetadata(box); } catch (err) { toast(err.message, 'error'); }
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
      drawWatchMetadata(box);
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
    h('label', { class: 'settings-check' }, upBox, ' Upscale posters, backdrops and episode pictures that are under 4K (3840 px)'),
    upLine);
  drawStatus(s);
  if ((s.job && s.job.running) || (s.upscale && s.upscale.running)) setTimeout(poll, 3000);
}

// The watch site (watch.html): which folders of which libraries hold movies
// and series, and how each is read ("auto" detects shows and movies; "series"
// takes every first-level folder as a show; "movies" takes every video as a
// movie). Corrections to what was detected are made on the watch site itself.
async function renderWatch(view) {
  const box = card('Folders', h('p', { class: 'settings-help' }, 'Loading…'));
  // Subtitle and audio language, subtitles on or off: the track menus' own
  // preferences (/api/tracks/prefs, from the tracks part of the watch site).
  const prefsBox = card('Playback languages', h('p', { class: 'settings-help' }, 'Loading…'));
  view.append(box, prefsBox);
  const metaBox = card('Artwork and metadata', h('p', { class: 'settings-help' }, 'Loading…'));
  view.insertBefore(metaBox, prefsBox);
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
      'The folders the ', h('a', { href: '/watch.html', text: 'watch site' }), ' shows movies and series from. ',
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

// -------------------------------------------------------------------- gpu --
// The switch, the GPUs the vision worker sees, and which one does which job (gpu_control.py). Every change
// is stored at once - there is no Save, a switch that needs one more click is not a switch.
const GPU_EFFECT = { waits: 'Waits', unavailable: 'Not available', partly: 'Works with less' };
const GPU_STATE = { ready: 'Ready', off: 'Off', missing: 'No GPU', unreachable: 'Worker not reachable',
  no_worker: 'No worker', unknown: 'Not reported' };

function gpuMachine(m, enabled) {
  const title = m.host ? `${m.label} (${m.host})` : m.label;
  const text = { ok: 'Reachable', unreachable: 'Not reachable', not_configured: 'Not set up', refused: 'Refused the access token',
    unavailable: 'Reachable, but too old', unasked: 'Not asked yet' }[m.state] || m.state;
  const sync = { pending: m.state === 'ok' ? 'The setting is being handed over.'
    : enabled ? 'Its tasks stand still until it answers again. What you change now is handed over then.'
      : 'This server sends it nothing any more. A 3D conversion that is still running there stops as soon as it answers again.',
  unsupported: 'This worker is from before the GPU setting. The switch and "Not on the GPU" work, because nothing is sent to it; '
    + 'its GPUs can be seen and chosen once it is updated.',
  none: 'All GPU work runs on a vision worker. Set its address first.' }[m.sync];
  return h('div', { class: 'gpu-machine', 'data-state': m.state },
    h('div', { class: 'gpu-machine-head' }, h('strong', {}, title),
      h('span', { class: `settings-badge ${m.state === 'ok' ? 'is-ok' : 'is-danger'}` }, text)),
    m.error && m.state !== 'ok' && m.state !== 'unavailable' ? h('p', { class: 'settings-error' }, m.error) : null,
    sync ? h('p', { class: 'settings-help' }, sync, ' ', m.sync === 'none' || m.state === 'unreachable' || m.state === 'refused'
      ? sectionLink('vision-worker', 'Vision worker') : null) : null,
    m.state === 'ok' && !m.gpus.length
      ? h('p', { class: 'settings-error' }, `No GPU found${m.gpu_error ? `: ${m.gpu_error}` : ''}`) : null,
    m.gpus.map((g) => {
      const used = g.memory_total_mb ? Math.min(100, (100 * (g.memory_used_mb || 0)) / g.memory_total_mb) : 0;
      return h('div', { class: 'gpu-card', 'data-gpu': g.uuid },
        h('div', { class: 'gpu-card-name' }, h('span', { class: 'settings-badge' }, `GPU ${g.index}`), ' ', g.name),
        h('div', { class: 'gpu-bar', role: 'img', 'aria-label': `${Math.round(used)} % of the memory in use` },
          h('div', { style: `width:${used.toFixed(1)}%` })),
        h('p', { class: 'settings-help' }, [
          `${fmtNumber(g.memory_used_mb)} of ${fmtNumber(g.memory_total_mb)} MB in use`,
          g.utilization != null ? `${g.utilization} % busy` : null,
          g.driver ? `driver ${g.driver}` : null].filter(Boolean).join(' · ')));
    }));
}

async function renderGpu(view) {
  const switchBox = card('');
  const seenBox = card('GPUs seen', h('p', { class: 'settings-help' }, 'Asking the worker…'));
  const taskBox = card('Which GPU does what');
  view.append(switchBox, seenBox, taskBox);
  let busy = false;

  const change = async (body, done) => {
    busy = true;
    view.querySelectorAll('.gpu-control').forEach((el) => { el.disabled = true; });
    try {
      const out = await api('PUT', '/api/settings/gpu', body);
      toast(done);
      busy = false;
      draw(out);
    } catch (err) {
      const errors = Object.values((err.data && err.data.errors) || {});
      toast(`Not changed: ${errors.join(', ') || err.message}`, 'error');
      busy = false;
      await load();
    }
  };

  function draw(d) {
    const input = h('input', { type: 'checkbox', class: 'settings-switch gpu-control', id: 'gpuEnabled', checked: d.enabled });
    input.addEventListener('change', () => {
      const off = !input.checked;
      if (off && !confirm('Switch off GPU use for everything?\n\nA conversion that is running stops and goes on later; '
        + 'Smooth motion that is playing ends.')) { input.checked = true; return; }
      change({ enabled: input.checked }, off ? 'GPU use is off' : 'GPU use is on');
    });
    fill(switchBox, h('div', { class: 'gpu-switch' },
      h('div', {}, h('label', { for: 'gpuEnabled', class: 'gpu-switch-label' }, 'Use the GPU'),
        h('p', { class: 'settings-help' }, d.enabled
          ? 'On. Each task below uses the GPU chosen for it.'
          : 'Off for the whole system. Nothing is moved to the processor, where it would be some twenty times slower: '
            + 'each task below waits or is not available until you switch this on again.')),
      input));

    fill(seenBox, h('div', { class: 'gpu-head' }, h('h3', {}, 'GPUs seen'),
      h('button', { type: 'button', class: 'btn btn-quiet', text: 'Look again', onclick: async (e) => {
        e.target.disabled = true; await load(true); e.target.disabled = false;
      } })), d.machines.map((m) => gpuMachine(m, d.enabled)));

    const gpus = d.machines.flatMap((m) => m.gpus.map((g) => ({ ...g, machine: m.host || m.label })));
    const nameOf = (uuid) => { const g = gpus.find((x) => x.uuid === uuid); return g ? `GPU ${g.index}: ${g.name}` : null; };
    fill(taskBox, h('h3', {}, 'Which GPU does what'),
      h('p', { class: 'settings-help' }, 'Automatic is the first GPU of the machine. A chosen GPU that is missing is never '
        + 'replaced by another one. Video encoding is not a task of its own: Smooth motion and 2D to 3D encode on the GPU they run on.'),
      d.tasks.map((t) => {
        const id = `gpuTask-${t.id}`;
        const options = [['auto', gpus.length ? `Automatic (${nameOf(gpus[0].uuid)})` : 'Automatic'],
          ...gpus.map((g) => [g.uuid, nameOf(g.uuid), t.first_only && g.ordinal !== 0]), ['off', 'Not on the GPU']];
        if (!options.some(([v]) => v === t.choice)) options.push([t.choice, `${t.choice_name || t.choice} (not there)`]);
        const select = h('select', { id, class: 'settings-input gpu-control', 'aria-describedby': `${id}-help` },
          options.map(([v, label, barred]) => h('option', { value: v, disabled: barred }, barred ? `${label} - first GPU only` : label)));
        select.value = t.choice;
        select.addEventListener('change', () => change({ tasks: { [t.id]: select.value } }, `${t.label}: saved`));
        const running = t.state === 'ready' || t.state === 'unknown';
        return h('div', { class: 'settings-field gpu-task', 'data-task': t.id, 'data-state': t.state },
          h('label', { class: 'settings-label', for: id }, t.label,
            h('span', { class: `settings-badge ${running ? (t.state === 'ready' ? 'is-ok' : '') : 'is-danger'}` }, GPU_STATE[t.state] || t.state)),
          h('div', { class: 'settings-control', id: `${id}-help` }, select,
            h('p', { class: 'settings-help' }, t.what),
            t.state === 'missing' ? h('p', { class: 'settings-error' }, capitalise(t.reason)) : null,
            t.first_only && gpus.length > 1 ? h('p', { class: 'settings-help' }, 'Can only use the first GPU of a machine.') : null,
            h('p', { class: `settings-help gpu-effect${running ? '' : ' is-now'}` },
              h('strong', {}, `${running ? 'Without a GPU' : 'Now'}: ${GPU_EFFECT[t.effect].toLowerCase()}. `), t.when_off)));
      }));
  }

  async function load(refresh) {
    try {
      const d = await api('GET', `/api/settings/gpu${refresh ? '?refresh=1' : ''}`);
      if (!busy) draw(d);
    } catch (err) {
      if (err.status === 404) { fill(view, card('', notYet())); return; }
      fill(seenBox, h('h3', {}, 'GPUs seen'), h('p', { class: 'settings-error' }, err.message));
    }
  }
  await load(true);
  const poll = () => setTimeout(async () => {
    if (!switchBox.isConnected) return;       // another section was opened
    // Not under an open list: redrawing would close it.
    if (!document.hidden && !busy && !(document.activeElement && document.activeElement.classList.contains('gpu-control'))) await load(true);
    poll();
  }, 10000);
  poll();
}

// What is read once when the server starts: shown, not editable (a wrong bind address would lock everyone out).
async function renderEnvironment(view) {
  let d;
  try { d = await api('GET', '/api/settings/environment'); } catch (err) {
    if (err.status !== 404) throw err;
    view.append(card('', notYet()));
    return;
  }
  view.append(card('Read when the server starts',
    h('p', { class: 'settings-help' }, 'Set in the environment file of the server (', h('code', {}, 'atrihord.env'),
      ') or, for the folder of the AI index, in ', h('code', {}, 'config.json'), '. They take a restart, and are only shown here.'),
    h('dl', { class: 'settings-env' }, d.items.map((it) => [
      h('dt', {}, it.label, h('code', {}, it.name)),
      h('dd', {}, it.value ? h('span', { class: 'settings-env-value' }, it.value) : h('span', { class: 'settings-help' }, `Not set: ${it.unset}`))]))));
}

async function renderModules(view) {
  const box = card('Modules', h('p', { class: 'settings-help' }, 'Loading…'));
  view.append(box);
  const act = async (button, method, url, body, done) => {
    button.disabled = true;
    try {
      const out = await api(method, url, body);
      toast(done(out));
      draw(out.overview);
    } catch (err) {
      toast(`Not done: ${err.message}`, 'error');
      button.disabled = false;
    }
  };
  const draw = (ov) => {
    const rows = (ov.modules || []).map((m) => {
      const buttons = [];
      const from = m.available ? 'online' : (m.local ? 'local' : null);
      const ver = m.available || m.local;
      // A module with server code is not in place after an install: it waits for the next start of the server.
      const p = m.pending;
      const waitsIn = p && p.action === 'install';
      const said = (o) => (o.pending ? `${m.name} ${o.installed}: starts with the next restart of the server`
        : `${m.name} ${o.installed} installed`);
      if (!m.installed && !waitsIn && from) {
        const b = h('button', { type: 'button', class: 'btn', text: `Install ${ver}` });
        b.addEventListener('click', () => act(b, 'POST', `/api/modules/${m.id}/install`, { source: from }, said));
        buttons.push(b);
      }
      if ((m.installed || waitsIn) && (m.update || m.broken) && from) {
        const b = h('button', { type: 'button', class: 'btn', text: m.broken ? `Repair (${ver})` : `Update to ${ver}` });
        b.addEventListener('click', () => act(b, 'POST', `/api/modules/${m.id}/install`, { source: from }, said));
        buttons.push(b);
      }
      // Also for a server part without its browser half, and for an install that only waits (Remove drops it).
      if (m.installed || m.broken || waitsIn || (m.server_installed && !(p && p.action === 'remove'))) {
        const b = h('button', { type: 'button', class: 'btn btn-danger', text: 'Remove' });
        b.addEventListener('click', () => {
          if (!window.confirm(`Remove the module "${m.name}"? Its feature disappears for everyone; it can be installed again.`
            + (m.server_installed ? '\nIts server part keeps running until the next restart.' : ''))) return;
          act(b, 'DELETE', `/api/modules/${m.id}`, null, () => `${m.name} removed`);
        });
        buttons.push(b);
      }
      const upd = m.update ? ' (update available)' : '';
      const state = m.broken ? 'broken'
        : waitsIn ? `${m.installed ? `installed ${m.installed}, ` : ''}${p.version} waits for the next restart${upd}`
        : p && p.action === 'remove' ? 'removed; its server part stops with the next restart'
        : m.installed ? `installed ${m.installed}${upd}`
        : m.server_installed ? `server part ${m.server_installed} without its browser files` : 'not installed';
      // A module with a server part (SERVER_MODULES_PLAN.md): said before it is installed - also when it is an
      // update that brings the first server code - and what the server is doing with it now.
      const ss = m.server_state;
      const serverNote = ss && ss.error ? `Server part not running: ${ss.error}`
        : ss && ss.note ? `Server part: ${ss.note}`
        : m.adds_server ? `Version ${ver} adds code that runs on the server; it starts with the restart after updating`
        : ss && ss.running ? `Server part running (${ss.version})`
        : m.server ? (m.installed && !p ? 'Runs code on the server'
          : 'Runs code on the server: it starts with the restart after installing') : null;
      return h('tr', { class: m.installed ? null : 'is-muted' },
        h('td', { style: 'white-space: normal; min-width: 14rem' }, h('strong', {}, m.name),
          h('div', { class: m.broken ? 'settings-error' : 'settings-help' }, m.broken || m.description),
          serverNote ? h('div', { class: ss && ss.error ? 'settings-error' : 'settings-help' }, serverNote) : null),
        h('td', { style: 'white-space: normal' }, state),
        h('td', {}, m.size ? fmtBytes(m.size) : '-'),
        h('td', {}, h('div', { class: 'settings-row-actions' }, buttons)));
    });
    const refresh = h('button', { type: 'button', class: 'btn', text: 'Check the online repo again' });
    refresh.addEventListener('click', async () => {
      refresh.disabled = true;
      try { draw(await api('GET', '/api/modules?refresh=1')); } catch (err) { toast(`Not done: ${err.message}`, 'error'); refresh.disabled = false; }
    });
    fill(box, h('h3', {}, 'Modules'),
      h('p', { class: 'settings-help' },
        'Optional features. Most run in the browser only; one marked as server code also runs on this server, ',
        'from the restart after it is installed. Installing one adds it for everyone on this server; ',
        'online modules come from ', h('code', {}, `${ov.repo} (${ov.branch})`),
        ' and are only installed when their signature and every file check out.'),
      ov.error ? h('p', { class: 'settings-error' }, ov.error) : null,
      ov.online_error ? h('p', { class: 'settings-error' }, `Online repo: ${ov.online_error}`) : null,
      (ov.restart_needed || []).length ? h('p', { class: 'settings-help' },
        h('strong', {}, `Waiting for a restart of the server: ${ov.restart_needed.join(', ')}. `),
        'Server code is put in place and loaded when the server starts.') : null,
      rows.length ? h('div', { class: 'settings-table-wrap' },
        h('table', { class: 'settings-table' },
          h('thead', {}, h('tr', {}, h('th', {}, 'Module'), h('th', {}, 'State'), h('th', {}, 'Size'), h('th', {}, ''))),
          h('tbody', {}, rows)))
        : h('p', { class: 'settings-help' }, 'No modules installed or available.'),
      h('div', { class: 'settings-row-actions' }, refresh));
  };
  draw(await api('GET', '/api/modules'));
}

const RENDERERS = {
  watch: renderWatch,
  general: renderGeneral,
  appearance: renderAppearance,
  users: renderUsers,
  shares: renderShares,
  downloads: renderDownloads,
  'image-processing': renderImageProcessing,
  'live-upscaling': renderLiveUpscaling,
  'smooth-motion': renderSmoothMotion,
  'song-covers': renderSongCovers,
  'video-trim': renderVideoTrim,
  'character-blacklist': renderCharacterBlacklist,
  stereo3d: renderStereo3d,
  gpu: renderGpu,
  'vision-worker': renderVisionWorker,
  modules: renderModules,
  environment: renderEnvironment,
};

// ---------------------------------------------------------------- router --

const root = document.getElementById('nxSettings');
const wide = window.matchMedia('(min-width: 961px)');
let current = null;            // the section on screen; null = the list (a phone's first page)

const known = (id) => (SECTIONS.some((s) => s.id === id) ? id : null);

// A link to another section: stays on the page, but can be opened in a new tab.
function sectionLink(id, text) {
  return h('a', { href: `/media.html#settings/${id}`, text, onclick: (e) => {
    if (e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    window.openSettings(id);
  } });
}

async function route() {
  const seq = ++routeSeq;
  const section = SECTIONS.find((s) => s.id === current);
  document.querySelectorAll('#settingsNav a').forEach((a) => {
    if (a.dataset.section === current) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
  });
  root.classList.toggle('is-list', !section);
  const main = document.getElementById('settingsMain');
  if (!section) { main.replaceChildren(); return; }
  const view = h('div', { class: 'settings-view' });
  main.replaceChildren(
    h('button', { type: 'button', class: 'settings-back', onclick: () => window.openSettings(null) }, '‹ All settings'),
    h('h3', { class: 'settings-title', tabindex: '-1' }, section.title), view);
  try {
    if (!settingsData) settingsData = await api('GET', '/api/settings');
    if (seq !== routeSeq) return;         // another section was picked meanwhile
    await RENDERERS[section.id](view);
  } catch (err) {
    if (seq !== routeSeq) return;
    view.append(h('section', { class: 'settings-card' },
      h('p', { class: 'settings-error' },
        err.status === 403 ? 'Settings are for admins.' : `Could not load: ${err.message}`)));
  }
}

function buildNav() {
  const nav = document.getElementById('settingsNav');
  let group = null;
  for (const section of SECTIONS) {
    if (section.group !== group) {
      group = section.group;
      nav.append(h('div', { class: 'settings-nav-group' }, group));
    }
    const link = sectionLink(section.id, '');
    link.dataset.section = section.id;
    link.append(h('span', {}, section.title), h('small', {}, section.about));
    nav.append(link);
  }
}

// Which section an address means: on a wide screen the list alone would leave half the page empty.
function resolve(id) { return known(id) || (wide.matches ? SECTIONS[0].id : null); }

window.NextSettings = {
  resolve,
  isOpen: () => !root.hidden,
  // The values are read again on every visit: another admin, or another tab, may have changed them.
  open(id) { settingsData = null; current = resolve(id); root.hidden = false; return route(); },
  // Leaving the destination ends the section's timers (they stop when their box is off the page).
  close() { if (root.hidden) return; routeSeq++; root.hidden = true; document.getElementById('settingsMain').replaceChildren(); },
};
wide.addEventListener('change', () => { if (!root.hidden && !current && wide.matches) { current = SECTIONS[0].id; route(); } });
buildNav();
})();
