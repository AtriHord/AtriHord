"use strict";

/* The "Live upscaling" section of the settings page. It hands itself to web_files/js/next-settings.js, which loads
 * after this script and calls render(view, kit) with its own helpers when the section is opened. */
(function () {
async function renderLiveUpscaling(view, kit) {
  const { h, api, card, fill, stat, toast, schemaForm, fmtNumber, fmtBytes } = kit;
  view.append(schemaForm('live_upscale'));
  const box = card('Cache', h('p', { class: 'settings-help' }, 'Loading…'));
  view.append(box);
  await drawCache();

  async function drawCache() {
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
          drawCache();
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
}

(window.AtriSettingsSections = window.AtriSettingsSections || []).push({
  id: 'live-upscaling', title: 'Live upscaling', group: 'AI and GPU', about: 'Models, sizes, cache', after: 'image-processing',
  render: renderLiveUpscaling,
});
})();
