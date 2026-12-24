"use strict";

/* The "Music" and "Song covers" sections of the settings page. They hand themselves to web_files/js/next-settings.js,
 * which loads after this script and calls render(view, kit) with its own helpers when a section is opened. */
(function () {
function renderMusic(view, kit) {
  view.append(kit.schemaForm('music'));
}

// The cover job: the settings, then what it has done and what is left. It
// runs for weeks, so this page is where anyone finds out whether it is still
// going and what it changed last.
async function renderSongCovers(view, kit) {
  const { h, api, card, fill, stat, toast, schemaForm, fmtNumber, fmtAgo } = kit;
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

(window.AtriSettingsSections = window.AtriSettingsSections || []).push({
  id: 'music', title: 'Music', group: 'Downloads and music', about: 'Addresses, duplicate songs', after: 'downloads',
  render: renderMusic,
}, {
  id: 'song-covers', title: 'Song covers', group: 'Downloads and music', about: 'Repair of wrong covers', after: 'music',
  render: renderSongCovers,
});
})();
