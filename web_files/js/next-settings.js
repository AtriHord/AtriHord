/* The Settings destination of the media page (admin only).

   The config.json sections come with a schema from the server (/api/settings)
   and are rendered from it; every value is validated again on the server when
   saved, so the inputs' own min/max is only a convenience. Appearance is kept
   in this browser (localStorage, the theme) or on the account (/api/prefs).

   Addresses: media.html#settings/vision-worker. next-shell.js owns the hash and the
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
  { id: 'downloads', title: 'Download behaviour', group: 'Downloads and music', about: 'Pauses, duplicates, sign-in' },
  { id: 'video-trim', title: 'Intro & outro cutting', group: 'Downloads and music', about: 'Find, approve, undo' },
  { id: 'gpu', title: 'GPU', group: 'AI and GPU', about: 'On or off, and which GPU does what' },
  { id: 'vision-worker', title: 'Vision worker', group: 'AI and GPU', about: 'Address, state' },
  { id: 'image-processing', title: 'Image processing', group: 'AI and GPU', about: 'Indexer passes, measuring' },
  { id: 'character-blacklist', title: 'Character blacklist', group: 'AI and GPU', about: 'Characters kept out' },
  { id: 'update', title: 'Update', group: 'Server', about: 'The version of AtriHord' },
  { id: 'modules', title: 'Modules', group: 'Server', about: 'Optional features' },
  { id: 'environment', title: 'Configuration', group: 'Server', about: 'Addresses and folders set outside' },
];

// The sections of optional modules. A module's script, which the server puts before this one, leaves them in
// window.AtriSettingsSections: {id, title, group, about, after, render(view, kit)}. A section goes behind the one its
// "after" names; when that one is not there - its module is not installed - to the end of its group.
(function addModuleSections(waiting) {
  while (waiting.length) {
    const has = (id) => SECTIONS.findIndex((s) => s.id === id);
    const isWaiting = (id) => waiting.some((s) => s.id === id);
    let next = waiting.findIndex((s) => has(s.after) >= 0);
    if (next < 0) next = waiting.findIndex((s) => !isWaiting(s.after));
    const [section] = waiting.splice(Math.max(0, next), 1);
    if (has(section.id) >= 0) continue;
    let at = has(section.after);
    if (at < 0) at = SECTIONS.map((s) => s.group).lastIndexOf(section.group);
    SECTIONS.splice(at < 0 ? SECTIONS.length : at + 1, 0, section);
  }
}([...(window.AtriSettingsSections || [])]));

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
  // Lists inside lists are taken apart all the way down: a list that reached String() showed as "[object HTMLElement]".
  for (const child of children.flat(Infinity)) {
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
  el.replaceChildren(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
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
      row('File names on tiles', names, 'Folders always show theirs.'),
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
      'A read-only token can only fetch (GET).'),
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
    // No sites in the answer: this server has no downloads module, so there is no queue and no cookie file to show.
    if (!st.pipelines) { cookieBox.remove(); box.remove(); return; }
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

// How to get a worker: the facts are those of vision/install.sh and README "Vision worker (GPU)". The worker
// never calls this server (the server calls it), so the installer asks for the worker's address, not this one's.
function workerInstallBody(repo) {
  const commands = `git clone https://github.com/${repo}.git atrihord && cd atrihord\nbash vision/install.sh`;
  return [
    h('p', { class: 'settings-help' }, 'On the machine with the NVIDIA card: Ubuntu or Debian with NVIDIA’s driver installed. '
      + 'WSL2 works, without Smooth motion and 2D to 3D.'),
    h('pre', { class: 'settings-cmd' }, commands),
    h('button', { type: 'button', class: 'settings-mini', onclick: async () => {
      try { await navigator.clipboard.writeText(commands); toast('Commands copied'); }
      catch (e) { toast('Copy failed - select it by hand', 'error'); }
    } }, 'Copy'),
    h('ol', { class: 'settings-steps' },
      h('li', {}, 'The installer asks which features you want and where this server runs. '
        + 'If that is another machine, give the worker’s own address, one this server can reach.'),
      h('li', {}, 'It shows its plan before it changes anything.'),
      h('li', {}, 'At the end it shows an address and a token. Enter both on this page and save. ',
        h('code', {}, 'bash vision/install.sh --show-token'), ' shows them again.')),
    h('p', { class: 'settings-help' }, h('a', { href: `https://github.com/${repo}#vision-worker-gpu`, target: '_blank', rel: 'noopener' },
      'Everything else: README, Vision worker')),
  ];
}

async function renderVisionWorker(view) {
  const box = h('div', {}, h('p', { class: 'settings-help' }, 'Loading…'));
  const form = schemaForm('vision_worker');
  let install = null, connected = null;
  // On top and open while no worker answers, folded away below once one does. Placed again only when that changes,
  // so that the five-second refresh does not take away a selection or close what was opened.
  function placeInstall(ok, repo) {
    if (ok === connected) return;
    connected = ok;
    if (install) install.remove();
    const title = 'Install the worker';
    install = ok
      ? h('details', { class: 'settings-card' }, h('summary', {}, title), ...workerInstallBody(repo))
      : card(title, ...workerInstallBody(repo));
    if (ok) box.after(install); else form.before(install);
  }
  view.append(form, box, card('On the worker itself',
    h('p', { class: 'settings-help' },
      'Processing hours, memory limits, model folders and the tagger are set in ', h('code', {}, 'vision_config.json'),
      ' on the machine with the GPU, next to the worker. They cannot be changed from here. Which GPU does what is under ',
      sectionLink('gpu', 'GPU'), '.')));
  async function load() {
    try {
      const d = await api('GET', '/api/media/worker-status');
      const now = Date.now() / 1000;
      placeInstall((d.worker || {}).state === 'ok', d.repo || 'AtriHord/AtriHord');
      fill(box, indexerCard(d.indexer || {}, now), workerCard(d.worker || {}, d.tagging),
        d.stereo ? stereoCard(d.stereo) : null);      // the 3D module's part
    } catch (err) {
      fill(box, h('p', { class: 'settings-error' }, err.message));
      if (connected === null) placeInstall(false, 'AtriHord/AtriHord');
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
      'A blacklisted character is hidden from the character pages. Files showing only blacklisted characters go to the trash with a ban; a picture that also shows a character not on the list is kept. '
      + 'Removing a character from the list restores nothing: restore its batch from the trash.'),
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

// Optional modules (module_manager.py, MODULE_SYSTEM_PLAN.md): browser-only feature folders such as the music
// visualizer. Installed ones live in web_files/js/modules/; the online repo's list is signed, and the server checks
// the signature and every file before it installs anything. A list that is not signed is said so above the table,
// and every install from it asks first (renderModules); the server refuses one that comes without that yes.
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
          : 'Off for the whole system: each task below waits or is unavailable. Nothing falls back to the processor.')),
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

// Updates of AtriHord itself (core_update.py). The server fetches the new version while it runs and puts it in place
// when it restarts, so this page asks for the state until the server is back.
async function renderUpdate(view) {
  const box = card('AtriHord', h('p', { class: 'settings-help' }, 'Loading…'));
  view.append(box);
  const URL = '/api/core/update';
  let ran = null;                 // the version that ran when this page was opened
  let busy = false;               // a request of a button is on its way
  const help = (...text) => h('p', { class: 'settings-help' }, ...text);
  const send = async (method, url, body) => {
    busy = true;
    box.querySelectorAll('button, input').forEach((b) => { b.disabled = true; });
    try { return await api(method, url, body); } finally { busy = false; }
  };
  const again = async () => {
    try { draw(await api('GET', `${URL}?online=0`)); } catch (e) { box.querySelectorAll('button, input').forEach((b) => { b.disabled = false; }); }
  };
  let gone = false;               // the server did not answer: it restarts
  const notDone = async (err, method = 'POST') => {
    // No answer at all: the restart that was asked for came before it. The poll below looks when the server is back.
    if (!err.status && method === 'POST') { gone = true; draw(shown, true); return; }
    toast(`Not done: ${err.message}`, 'error');
    await again();
  };
  // The words of core_update.UNSIGNED_WARNING come with the answer. They are asked about every time.
  const start = async (s, version, when) => {
    const now = when === 'now' ? 'Running downloads are cut off and start over.' : '';
    let why = s.waiting ? null : s.unsigned;
    for (;;) {
      const ask = [why ? s.warning : '', [`Update to ${version}${when === 'now' ? ' now' : ''}?`, now].filter(Boolean).join(' ')];
      if ((why || now) && !window.confirm(ask.filter(Boolean).join('\n\n'))) return;
      try {
        draw(await send('POST', URL, { version, when, unsigned_ok: !!why }));
      } catch (err) {
        // The list lost its signature after this page read it: ask now, then send it again.
        if (!why && err.status === 409 && err.data && err.data.unsigned) { why = err.data.unsigned; continue; }
        await notDone(err);
      }
      return;
    }
  };
  const act = (method, url, body, question) => async () => {
    if (question && !window.confirm(question)) return;
    try { draw(await send(method, url, body)); } catch (err) { await notDone(err, method); }
  };
  const button = (text, onclick, cls = 'btn') => h('button', { type: 'button', class: cls, onclick }, text);
  const commandLine = (missing, command) => h('div', { class: 'settings-warning' },
    `This computer lacks ${missing.join(', ')}. `, command ? 'Type this on the host, in a terminal:' : 'Install it on the host first.',
    command ? h('div', {}, h('code', { style: 'user-select: all; overflow-wrap: anywhere; color: var(--ink)' }, command)) : null);

  // Not while something is fetched or waits: that came from the channel chosen now.
  const CHANNELS = [
    ['release', 'Release', 'Finished versions only.'],
    ['latest', 'Latest', 'Every change as soon as it is pushed. May be unfinished.'],
  ];
  const choose = (id) => async () => {
    await act('PUT', URL, { channel: id })();
    const now = box.querySelector('input:checked');          // drawn again: the keyboard stays where it was
    if (now) now.focus();
  };
  const channels = (s, off) => h('div', { class: 'settings-field' },
    h('p', { class: 'settings-label', id: 'updateChannel' }, 'Channel'),
    h('div', { class: 'settings-control', role: 'radiogroup', 'aria-labelledby': 'updateChannel' }, CHANNELS.map(([id, name, about]) =>
      h('label', { class: 'settings-radio' },
        h('input', { type: 'radio', name: 'updateChannel', value: id, checked: s.channel === id, disabled: off, onchange: choose(id) }),
        h('span', {}, name, h('span', { class: 'settings-help' }, about))))));

  const draw = (s, away) => {
    if (ran === null) ran = s.running;
    // Another version answers: its page files are other ones too.
    if (s.running !== ran) { window.location.reload(); return; }
    const p = s.progress;
    const w = s.waiting;
    const c = s.change;
    const restart = s.restart || {};
    const restarting = restart.state === 'draining' || restart.state === 'exiting';
    const fetching = p.state === 'fetching';
    const buttons = [];
    if (away) {
      // nothing to press until the server answers
    } else if (fetching) {
      buttons.push(button('Cancel', act('DELETE', URL)));
    } else if (w) {
      if (w.missing.length) buttons.push(button('Check again', again));
      else if (!restarting) buttons.push(button('Restart when idle', act('POST', URL, { version: w.version, when: 'safe' })));
      if (!w.missing.length && restart.state !== 'exiting') {
        buttons.push(button('Restart now', act('POST', URL, { version: w.version, when: 'now' }, 'Restart now? Running downloads are cut off and start over.')));
      }
      if (restart.state !== 'exiting') buttons.push(button('Discard', act('DELETE', URL)));
    } else {
      if (s.update && !c.problem) {
        buttons.push(button('Update when idle', () => start(s, s.latest, 'safe')), button('Update now', () => start(s, s.latest, 'now')));
      }
      buttons.push(button('Check for updates', act('GET', `${URL}?refresh=1`)));
    }
    const waitsOn = (restart.waiting_on || []).flatMap((x) => x.items || [x.what]);
    fill(box, h('h3', {}, 'AtriHord'),
      h('p', {}, 'This server runs ', h('strong', {}, s.running || 'an unknown version'), s.commit ? ` (commit ${s.commit}).` : '.'),
      s.last && !s.last.ok ? h('p', { class: 'settings-error' },
        `${s.last.action === 'back' ? 'Going back' : 'The update'} to ${s.last.version} failed ${fmtAgo(s.last.at)}: ${s.last.error}.`) : null,
      s.last && s.last.ok ? help(`${s.last.action === 'back' ? 'Went back' : 'Updated'} from ${s.last.from} ${fmtAgo(s.last.at)}.`,
        s.last.unsigned ? ' Its file list was not signed.' : '') : null,
      away ? help(h('strong', {}, 'The server is restarting.'), s.supervised || s.starts_itself ? '' : ' If nothing starts it again, start it by hand.')
        : fetching ? help(h('strong', {}, `${p.step}${p.total ? ` (${p.done} of ${p.total})` : ''}…`))
        : w ? [
          h('p', {}, h('strong', {}, `${w.version} ${w.missing.length ? 'is fetched, but cannot start yet.' : 'starts with the next restart.'}`)),
          w.missing.length ? commandLine(w.missing, w.command) : null,
          restarting && !w.missing.length ? help(waitsOn.length ? `The restart waits for: ${waitsOn.slice(0, 5).join(', ')}` : 'Restarting…',
            restart.seconds_left ? ` (at most ${fmtDuration(restart.seconds_left)}).` : '') : null,
        ] : [
          p.state === 'failed' ? h('p', { class: 'settings-error' }, `Not updated: ${p.error}.`) : null,
          s.error ? h('p', { class: 'settings-error' }, `${s.error}.`)
            : s.update ? h('p', {}, h('strong', {}, `${s.latest} is available.`), ` It changes ${c.files} file${c.files === 1 ? '' : 's'}`,
              c.packages.length ? ` and adds Python packages: ${c.packages.join(', ')}.` : c.requirements ? ' and Python packages.' : '.')
            : s.no_release ? help('No release has been published yet.')
            : s.ahead ? help(`This server is ahead of the last release, ${s.latest}. The next update is the first release after ${s.running}.`)
            : s.latest ? help('No newer version.') : null,
          s.unpublished ? help(`${s.unpublished} is being prepared: its file list is not published yet.`) : null,
          s.update && c.problem ? h('p', { class: 'settings-warning' }, `Not possible here: ${c.problem}.`) : null,
          s.update && c.local.length ? h('p', { class: 'settings-warning' },
            `Changed on this server, and replaced by the update: ${c.local.slice(0, 5).join(', ')}${c.local.length > 5 ? ` and ${c.local.length - 5} more` : ''}.`) : null,
          s.update && c.missing.length ? commandLine(c.missing, c.command) : null,
          s.update && s.unsigned ? h('div', { class: 'settings-alert', role: 'alert' }, s.warning) : null,
        ],
      !away && !s.supervised && (w || s.update || s.previous) ? (s.starts_itself
        ? help('This server was not started by systemd. For an update it starts itself again; any other restart stops it.')
        : h('p', { class: 'settings-warning' },
          'This server was not started by systemd: it stops for the restart, and somebody has to start it again.')) : null,
      buttons.some((b) => b.textContent.endsWith('when idle')) ? help('"When idle" waits up to 20 minutes for running downloads and conversions.') : null,
      h('div', { class: 'settings-row-actions' }, buttons),
      away ? null : channels(s, fetching || !!w),
      s.previous && !w && !fetching && !away ? h('div', { class: 'settings-field' },
        h('p', { class: 'settings-label' }, 'Previous version'),
        h('div', { class: 'settings-control' }, button(`Go back to ${s.previous}`, act('POST', '/api/core/back', { when: 'safe' },
          `Go back to ${s.previous}? The server restarts once it is idle.`)))) : null);
    shown = s;
  };
  let shown = null;
  draw(await api('GET', URL));
  const looks = (s) => JSON.stringify([s.running, s.progress, s.waiting, s.restart.state, s.restart.waiting_on, s.restart.seconds_left]);
  const poll = () => setTimeout(async () => {
    if (!box.isConnected) return;               // another section was opened
    const s = shown;
    // Also while something waits and no restart is asked for yet: that follows a moment after the fetch.
    const moving = gone || s.progress.state === 'fetching' || (s.waiting && !s.waiting.missing.length);
    if (moving && !busy) {
      try {
        const now = await api('GET', `${URL}?online=0`);
        if (!busy && (gone || looks(now) !== looks(shown))) draw(now);      // the same again would take the focus off a button
        gone = false;
      } catch (err) {
        if (!err.status) { gone = true; draw(s, true); }
      }
    }
    poll();
  }, 1500);
  poll();
}

// What it needs from the GPU worker (worker_features.py): named before it is installed, afterwards what is there.
function moduleWorker(w, there) {
  if (!w) return [];
  const named = (list) => list.map((f) => f.name).join(', ');
  const has = (state) => w.needs.filter((f) => f.state === state);
  const extra = w.extra.filter((f) => f.state !== 'there');
  const say = (cls, text) => h('div', { class: cls }, text);
  return [
    ...(there ? has('missing').map((f) => say('settings-error', `Missing on the GPU worker: ${f.name}${f.missing.length ? ` (${f.missing.join(', ')})` : ''}`)) : []),
    there && has('there').length ? say('settings-help', `On the GPU worker: ${named(has('there'))}`) : null,
    has('unknown').length ? say('settings-help', `Needs from the GPU worker: ${named(has('unknown'))}`) : null,
    extra.length ? say('settings-help', `Can also use on the GPU worker: ${extra.map((f) => f.name + (f.noncommercial ? ' (non-commercial use only)' : '')).join(', ')}`) : null,
  ];
}

// What a module needs on the host: before it is installed what it will ask for, afterwards what is still missing.
function moduleNeeds(m, n, there) {
  const said = there && m.server_state && m.server_state.error;       // the sentence above names it already
  const lines = [
    n.error ? h('div', { class: 'settings-error' }, `Setup failed: ${n.error}`) : null,
    n.error && n.log ? h('pre', { class: 'settings-help', style: 'white-space: pre-wrap; max-height: 12rem; overflow: auto' }, n.log) : null,
    n.missing && n.missing.length && !said ? h('div', { class: 'settings-help' }, `Missing on this computer: ${n.missing.join(', ')}`) : null,
    n.root && !said ? h('div', { class: 'settings-help' }, `A script of the module has to run as root: ${n.root}`) : null,
    n.commands && n.commands.length ? h('div', { class: 'settings-help' }, 'Type this on the host, in a terminal:',
      n.commands.map((c) => h('div', {}, h('code', { style: 'user-select: all; overflow-wrap: anywhere; color: var(--ink)' }, c)))) : null,
    n.optional && n.optional.length ? h('div', { class: 'settings-help' }, `Optional, not found on this computer: ${n.optional.join('; ')}`) : null,
    ...moduleWorker(m.worker, there),
    !there && n.pip && n.pip.length ? h('div', { class: 'settings-help' }, `Adds Python packages to the server: ${n.pip.join(', ')}`) : null,
  ].filter(Boolean);
  return lines.length ? lines : null;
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
  const reload = (button, url) => async () => {
    button.disabled = true;
    try { draw(await api('GET', url)); } catch (err) { toast(`Not done: ${err.message}`, 'error'); button.disabled = false; }
  };
  // The online list is not signed by the maintainer's key (ov.unsigned): nothing installs from it before the admin
  // has read the warning and said yes. The server answers 409 to an install without "unsigned": true.
  // The words are module_manager.UNSIGNED_WARNING.
  const UNSIGNED = ['The upstream Github repository\'s module list is currently not properly signed.',
    'The identity of the uploader is not verified. Proceed at your own risk.'];
  const install = async (button, ov, m, from, ver, said) => {
    let why = from === 'online' ? ov.unsigned : null;
    button.disabled = true;
    for (;;) {
      if (why && !window.confirm(`${UNSIGNED.join(' ')}\n\nInstall "${m.name}" ${ver}?`)) break;
      try {
        const out = await api('POST', `/api/modules/${m.id}/install`, why ? { source: from, unsigned: true } : { source: from });
        toast(said(out) + (why ? ' (not verified)' : ''), why ? 'error' : undefined);
        draw(out.overview);
        return;
      } catch (err) {
        // The list lost its signature after this page read it: ask now, then send it again.
        if (!why && err.status === 409 && err.data && err.data.unsigned) { why = err.data.unsigned; continue; }
        toast(`Not done: ${err.message}`, 'error');
        break;
      }
    }
    button.disabled = false;
  };
  const draw = (ov) => {
    const rows = (ov.modules || []).map((m) => {
      const buttons = [];
      // The same version from this server's own folder goes before one from a list that is not signed.
      const from = m.available && !(ov.unsigned && m.local === m.available) ? 'online' : (m.local ? 'local' : null);
      const ver = from === 'local' ? m.local : (m.available || m.local);
      const mark = from === 'online' && ov.unsigned ? ', not signed' : '';
      // A module with server code is not in place after an install: it waits for the next start of the server.
      const p = m.pending;
      const waitsIn = p && p.action === 'install';
      const said = (o) => (o.pending ? `${m.name} ${o.installed}: starts with the next restart of the server`
        : `${m.name} ${o.installed} installed`);
      if (!m.installed && !waitsIn && from) {
        const b = h('button', { type: 'button', class: 'btn', text: `Install ${ver}${mark}` });
        b.addEventListener('click', () => install(b, ov, m, from, ver, said));
        buttons.push(b);
      }
      if ((m.installed || waitsIn) && (m.update || m.broken) && from) {
        const b = h('button', { type: 'button', class: 'btn', text: m.broken ? `Repair (${ver}${mark})` : `Update to ${ver}${mark}` });
        b.addEventListener('click', () => install(b, ov, m, from, ver, said));
        buttons.push(b);
      }
      // Also for a server part without its browser half, and for an install that only waits (Remove drops it).
      if (m.installed || m.broken || waitsIn || (m.server_installed && !(p && p.action === 'remove'))) {
        const b = h('button', { type: 'button', class: 'btn btn-danger', text: 'Remove' });
        b.addEventListener('click', () => {
          if (!window.confirm(`Remove the module "${m.name}"? Its feature disappears for everyone; it can be installed again.`
            + (m.leaves ? `\n${m.leaves}` : '')
            + (m.stays ? `\n${m.stays}` : '')
            + (m.server_installed ? '\nIts server part keeps running until the next restart.' : ''))) return;
          act(b, 'DELETE', `/api/modules/${m.id}`, null, () => `${m.name} removed`);
        });
        buttons.push(b);
      }
      // What the module needs on this computer (module_setup.py). The server never runs anything as root: it only names
      // the commands for a person to type on the host.
      const n = m.needs || {};
      const there = m.installed || m.server_installed || waitsIn;
      const held = waitsIn && (n.error || n.blocked);
      if (waitsIn && n.error) {
        const b = h('button', { type: 'button', class: 'btn', text: 'Try again' });
        b.addEventListener('click', () => act(b, 'POST', `/api/modules/${m.id}/setup`, {}, () => `${m.name}: tried again with the next restart`));
        buttons.unshift(b);
      }
      if (there && n.blocked) {
        const b = h('button', { type: 'button', class: 'btn', text: 'Check again' });
        b.addEventListener('click', reload(b, '/api/modules'));
        buttons.unshift(b);
      }
      const upd = m.update ? ' (update available)' : '';
      const state = m.broken ? 'broken'
        : held ? `${p.version} ${n.error ? 'waits: its setup failed' : 'needs setup on the host'}${m.installed ? `; ${m.installed} stays until then` : ''}${upd}`
        : waitsIn ? `${m.installed ? `installed ${m.installed}, ` : ''}${p.version} waits for the next restart${upd}`
        : p && p.action === 'remove' ? 'removed; its server part stops with the next restart'
        : m.installed ? `installed ${m.installed}${upd}`
        : m.server_installed ? `server part ${m.server_installed} without its browser files` : 'not installed';
      // A module with a server part (SERVER_MODULES_PLAN.md): said before it is installed - also when it is an
      // update that brings the first server code - and what the server is doing with it now.
      const ss = m.server_state;
      const serverNote = ss && ss.error && ss.restart === 'load' ? 'What it needed is there now: it starts with the next restart'
        : ss && ss.error ? `Server part not running: ${ss.error}`
        : ss && ss.note && !(n.error || n.blocked) ? `Server part: ${ss.note}`
        : m.adds_server ? `Version ${ver} adds code that runs on the server; it starts with the restart after updating`
        : ss && ss.running ? `Server part running (${ss.version})`
        : m.server ? (held || (m.installed && !p) ? 'Runs code on the server'
          : 'Runs code on the server: it starts with the restart after installing') : null;
      return h('tr', { class: m.installed ? null : 'is-muted' },
        h('td', { style: 'white-space: normal; min-width: 14rem' }, h('strong', {}, m.name),
          h('div', { class: m.broken ? 'settings-error' : 'settings-help' }, m.broken || m.description),
          serverNote ? h('div', { class: ss && ss.error && ss.restart !== 'load' ? 'settings-error' : 'settings-help' }, serverNote) : null,
          moduleNeeds(m, n, there)),
        h('td', { style: 'white-space: normal' }, state),
        h('td', {}, m.size ? fmtBytes(m.size) : '-'),
        h('td', {}, h('div', { class: 'settings-row-actions' }, buttons)));
    });
    const refresh = h('button', { type: 'button', class: 'btn', text: 'Check the online repo again' });
    refresh.addEventListener('click', reload(refresh, '/api/modules?refresh=1'));
    fill(box, h('h3', {}, 'Modules'),
      h('p', { class: 'settings-help' },
        'Optional features, added for everyone on this server. One marked as server code starts with the next restart. ',
        ov.no_release ? '' : ['Online modules come from ', h('code', {}, ov.branch ? `${ov.repo} (${ov.branch})` : ov.repo),
          ', and every file is checked against its module list.']),
      ov.no_release ? h('p', { class: 'settings-help' }, h('strong', {}, 'No release has been published yet. '),
        'Until then modules are installed from this server\'s own folder. The channel Latest, under Update, has online ones.') : null,
      ov.unsigned ? h('div', { class: 'settings-alert', role: 'alert' }, h('strong', {}, UNSIGNED[0]), UNSIGNED[1]) : null,
      ov.error ? h('p', { class: 'settings-error' }, ov.error) : null,
      ov.online_error ? h('p', { class: 'settings-error' }, `Online repo: ${ov.online_error}`) : null,
      (ov.restart_needed || []).length ? h('p', { class: 'settings-help' },
        h('strong', {}, `Waiting for a restart of the server: ${ov.restart_needed.join(', ')}. `),
        'Server code is put in place and loaded when the server starts.') : null,
      ov.worker ? h('div', { class: 'settings-help' }, h('strong', {}, ov.worker.text),
        ov.worker.command ? h('div', {}, h('code', { style: 'user-select: all; overflow-wrap: anywhere; color: var(--ink)' }, ov.worker.command)) : null,
        ov.worker.note) : null,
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
  general: renderGeneral,
  appearance: renderAppearance,
  users: renderUsers,
  shares: renderShares,
  downloads: renderDownloads,
  'image-processing': renderImageProcessing,
  'video-trim': renderVideoTrim,
  'character-blacklist': renderCharacterBlacklist,
  gpu: renderGpu,
  'vision-worker': renderVisionWorker,
  update: renderUpdate,
  modules: renderModules,
  environment: renderEnvironment,
};

// What a module's section draws with: the helpers of this file.
const KIT = {
  h, api, card, fill, stat, toast, schemaForm, fieldControl, sectionLink, statusLine, capitalise, fmtNumber, fmtBytes, fmtAgo, fmtDuration,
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
    await (section.render ? section.render(view, KIT) : RENDERERS[section.id](view));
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
