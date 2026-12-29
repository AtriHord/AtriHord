"use strict";

/* The "Secondary servers" section of the settings page. It hands itself to web_files/js/next-settings.js, which loads after
 * this script, draws the list of sections and calls render(view, kit) with its own helpers when this one is opened. */
(function () {
async function renderReplica(view, kit) {
  const { h, api, card, fill, stat, toast, schemaForm, fmtNumber, fmtBytes, fmtAgo } = kit;
  const URL_BASE = '/api/settings/replica';
  const button = (text, onclick, cls = 'btn') => {
    const b = h('button', { type: 'button', class: cls, text });
    b.addEventListener('click', async () => {
      b.disabled = true;
      try { await onclick(); } catch (err) { toast(`Not done: ${err.message}`, 'error'); }
      b.disabled = false;
    });
    return b;
  };
  let data = await api('GET', URL_BASE);

  // ---- this server as the one that copies
  const stateBox = card('This server as a secondary');
  const formBox = h('div');
  const folderBox = card('Folders to copy');
  const chosen = h('div');
  const browser = h('div');

  function drawState() {
    const s = data.status;
    const p = data.progress;
    if (!data.primary) { drawConnect(); return; }
    let now = 'Up to date with the last comparison.';
    if (s.state === 'off') now = 'Switched off.';
    else if (p && p.files) now = `Copying ${fmtNumber(p.done + 1)} of ${fmtNumber(p.files)}: ${fmtBytes(p.got)} of ${fmtBytes(p.bytes)}`;
    else if (s.state === 'comparing') now = 'Comparing…';
    else if (!s.last_ok) now = 'Not compared yet since the server started.';
    fill(stateBox, h('h3', {}, 'This server as a secondary'),
      h('div', { class: 'settings-stats' },
        stat('Primary', data.primary.name || data.primary.address),
        stat('Files', fmtNumber(s.files)),
        stat('Size', fmtBytes(s.bytes)),
        stat('Last compared', s.last_ok ? fmtAgo(s.last_ok) : '-')),
      s.error ? h('p', { class: 'settings-warning' }, `${s.error[0].toUpperCase()}${s.error.slice(1)}. The copies stay as they are.`)
        : h('p', { class: 'settings-help' }, now),
      s.no_room ? h('p', { class: 'settings-warning' }, `No space for ${fmtNumber(s.no_room)} file(s).`) : null,
      s.problems.length ? h('details', {}, h('summary', {}, `${s.problems.length} problem(s)`),
        h('ul', {}, s.problems.map((t) => h('li', {}, t)))) : null,
      data.account ? null : h('p', { class: 'settings-warning' }, 'This server has no admin account yet: favorites are not marked.'),
      h('div', { class: 'settings-row-actions' },
        button('Compare now', async () => { await api('POST', `${URL_BASE}/compare`); await load(); }),
        button('Disconnect', async () => {
          if (!window.confirm('Disconnect from the primary? The copies stay on this server.')) return;
          await api('DELETE', `${URL_BASE}/primary`);
          data = await api('GET', URL_BASE);
          drawAll();
        }, 'btn btn-danger')));
  }

  function drawConnect() {
    if (stateBox.querySelector('form')) return;         // the poll must not take away what is being typed
    const address = h('input', { type: 'text', class: 'settings-input', placeholder: 'http://atrihord.local:8000', 'aria-label': 'Address of the primary' });
    const key = h('input', { type: 'password', class: 'settings-input', placeholder: 'Key from the primary', 'aria-label': 'Key from the primary', autocomplete: 'off' });
    const go = h('button', { type: 'submit', class: 'btn', text: 'Connect' });
    const form = h('form', { class: 'settings-actions' }, address, key, go);
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      go.disabled = true;
      try {
        const out = await api('PUT', `${URL_BASE}/primary`, { address: address.value, key: key.value });
        toast(`Connected to ${out.name}`);
        data = await api('GET', URL_BASE);
        drawAll();
      } catch (err) { toast(err.message, 'error'); go.disabled = false; }
    });
    fill(stateBox, h('h3', {}, 'This server as a secondary'),
      h('p', { class: 'settings-help' }, 'Connect to a primary to keep copies of parts of its library here. Its admin makes the key, in this same section. What is deleted there is deleted here too.'), form);
  }

  function drawFolders() {
    fill(chosen, data.folders.length ? data.folders.map((f) => h('div', { class: 'settings-actions' }, h('span', {}, f.name),
      button('Remove', () => choose(f, false), 'settings-mini is-danger')))
      : h('p', { class: 'settings-help' }, 'None yet.'));
  }

  async function choose(f, on) {
    data.folders = (await api('PUT', `${URL_BASE}/folders`, { root: f.root, path: f.path, name: f.name, on })).folders;
    drawFolders();
  }

  // trail: the folders from the list of libraries down to the one that is open
  async function browse(trail) {
    const here = trail[trail.length - 1];
    const query = here ? `?root=${encodeURIComponent(here.root)}&path=${encodeURIComponent(here.path)}` : '';
    let list;
    try { list = (await api('GET', `${URL_BASE}/browse${query}`)).folders; } catch (err) {
      fill(browser, h('p', { class: 'settings-error' }, err.message), button('Try again', () => browse(trail)));
      return;
    }
    const full = (f) => [...trail.map((t) => t.name), f.name].join(' / ');
    fill(browser,
      h('div', { class: 'settings-actions' },
        here ? button('Back', () => browse(trail.slice(0, -1)), 'settings-mini') : null,
        h('strong', {}, here ? trail.map((t) => t.name).join(' / ') : 'Libraries of the primary')),
      list.length ? h('div', { class: 'settings-table-wrap', style: 'max-height: 24rem; overflow: auto' },
        h('table', { class: 'settings-table' }, h('tbody', {}, list.map((f) => h('tr', {},
          h('td', { class: 'is-wrap' }, button(f.name, () => browse([...trail, f]), 'settings-mini')),
          h('td', { class: 'settings-row-actions' },
            button('Copy this folder', () => choose({ ...f, name: full(f) }, true), 'settings-mini')))))))
        : h('p', { class: 'settings-help' }, 'No folders inside.'));
  }

  function drawAll() {
    drawState();
    const on = !!data.primary;
    folderBox.hidden = !on;
    formBox.replaceChildren(...(on ? [schemaForm('replica')] : []));
    if (!on) return;
    fill(folderBox, h('h3', {}, 'Folders to copy'),
      data.only_favorites ? h('p', { class: 'settings-warning' }, 'Not used now: "Sync only favorites" is on.') : null, chosen, browser);
    drawFolders();
    fill(browser, button('Choose folders', () => browse([])));
  }

  // ---- this server as the one that is copied from
  const deviceBox = card('Secondaries of this server');
  const deviceRows = h('div');
  const newKey = h('div');
  const label = h('input', { type: 'text', class: 'settings-input', maxlength: 40, placeholder: 'Name, e.g. laptop', 'aria-label': 'Name of the secondary' });
  const add = h('button', { type: 'submit', class: 'btn', text: 'Add secondary' });
  const addForm = h('form', { class: 'settings-actions' }, label, add);
  addForm.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    add.disabled = true;
    try {
      const out = await api('POST', `${URL_BASE}/devices`, { label: label.value });
      fill(newKey, h('p', { class: 'settings-warning' }, `Key for ${label.value}, shown only now:`),
        h('div', { class: 'settings-token' }, h('code', {}, out.key),
          button('Copy', async () => { await navigator.clipboard.writeText(out.key); toast('Key copied'); }, 'settings-mini')));
      label.value = '';
      await load();
    } catch (err) { toast(err.message, 'error'); }
    add.disabled = false;
  });
  function drawDevices() {
    fill(deviceRows, data.devices.length ? h('div', { class: 'settings-table-wrap' }, h('table', { class: 'settings-table' },
      h('thead', {}, h('tr', {}, ['Secondary', 'Account', 'Last seen', 'Copies', ''].map((t) => h('th', {}, t)))),
      h('tbody', {}, data.devices.map((d) => h('tr', {},
        h('td', {}, d.label), h('td', {}, d.user), h('td', {}, d.seen ? fmtAgo(d.seen) : 'Never'),
        h('td', {}, d.status ? `${fmtNumber(d.status.files || 0)} (${fmtBytes(d.status.bytes || 0)})` : '-'),
        h('td', { class: 'settings-row-actions' }, button('Remove', async () => {
          if (!window.confirm(`Remove ${d.label}? Its key stops working; the copies on it stay there.`)) return;
          await api('DELETE', `${URL_BASE}/devices/${encodeURIComponent(d.id)}`);
          await load();
        }, 'settings-mini is-danger'))))))) : h('p', { class: 'settings-help' }, 'None yet. A secondary can copy everything your account sees, your favorites included.'));
  }
  fill(deviceBox, h('h3', {}, 'Secondaries of this server'), deviceRows, newKey, addForm);

  async function load() {
    data = await api('GET', URL_BASE);
    drawState();
    drawDevices();
  }

  view.append(stateBox, formBox, folderBox, deviceBox);
  drawAll();
  drawDevices();
  const poll = () => setTimeout(async () => {
    if (!stateBox.isConnected) return;              // another section was opened
    try { if (!document.hidden) await load(); } catch (e) { /* the next one tries again */ }
    poll();
  }, 3000);
  poll();
}

(window.AtriSettingsSections = window.AtriSettingsSections || []).push({
  id: 'replica', title: 'Secondary servers', group: 'Server', about: 'Servers that keep copies of parts of another', after: 'modules',
  render: renderReplica,
});
})();
