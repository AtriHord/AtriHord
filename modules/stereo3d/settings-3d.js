"use strict";

/* The "2D to 3D" section of the settings page. It hands itself to web_files/js/next-settings.js, which loads after
 * this script, draws the list of sections and calls render(view, kit) with its own helpers when this one is opened. */
(function () {
// The settings form, then the queue with progress and the 3D cache. The queue refreshes itself while the section stays open.
const LANE_NAMES = { manual: 'Requested', favorite: 'Favourite', redo: 'Redo after cut' };

function stereo3dStatusText(it) {
  if (it.state === 'failed') return `Failed${it.error ? `: ${it.error}` : ''}`;
  if (it.state === 'queued') {
    const wait = Math.round(Number(it.not_before || 0) - Date.now() / 1000);
    return wait > 0 ? `Queued, trying again in ${wait} s${it.error ? ` (${it.error})` : ''}` : 'Queued';
  }
  return Stereo3d.progressText(it);
}

async function renderStereo3d(view, kit) {
  const { h, api, card, fill, stat, toast, schemaForm, sectionLink, fmtNumber, capitalise } = kit;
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

(window.AtriSettingsSections = window.AtriSettingsSections || []).push({
  id: 'stereo3d', title: '2D to 3D', group: 'AI and GPU', about: 'Quality, queue, cache', after: 'smooth-motion',
  render: renderStereo3d,
});
})();
