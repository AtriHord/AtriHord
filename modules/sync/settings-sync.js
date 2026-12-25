"use strict";

/* The "Pixiv sync" section of the settings page. It hands itself to web_files/js/next-settings.js, which loads after
 * this script and calls render(view, kit) with its own helpers when the section is opened. */
(function () {
const STATES = { off: 'Off', starting: 'Starting', working: 'Working', waiting: 'Waiting', error: 'Stopped by an error' };
const JOBS = [['follow', 'New works and whole galleries'], ['tags', "Artists' tags"]];

// The form is one, so that one Save takes it all; these stand above the field they name.
const HEADINGS = { artists_per_day: 'How often it looks for new works', backfill_speed: 'How much it downloads',
  follow_quiet_from: 'When it downloads', tag_requests_per_day: "Artists' tags" };

const LONG = 'overflow-wrap: anywhere';       // a path in a message has no place to break
const clock = (at) => new Date(at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

async function renderSync(view, kit) {
  const { h, api, card, fill, stat, schemaForm, fmtNumber, fmtAgo } = kit;
  const form = schemaForm('pixiv_sync');
  for (const [name, title] of Object.entries(HEADINGS)) {
    const field = form.querySelector(`[data-key="pixiv_sync.${name}"]`);
    if (field) field.before(h('h3', { style: 'margin: 24px 0 4px; font-size: 1rem' }, title));
  }
  view.append(form);
  const boxes = JOBS.map(([id, title]) => [id, title, card(title, h('p', { class: 'settings-help' }, 'Loading…'))]);
  view.append(...boxes.map(([, , box]) => box));

  const lines = (texts) => texts.flatMap((line, i) => (i ? [h('br'), line] : [line]));
  const drawJob = (title, box, job) => {
    const off = job.state === 'off';
    const counts = job.counts;
    fill(box, h('h3', {}, title),
      h('div', { class: 'settings-stats' },
        stat('State', STATES[job.state] || job.state),
        stat('Last request to pixiv', job.last_request ? fmtAgo(job.last_request) : 'none since the start'),
        job.requests_today != null ? stat('Requests today', `${fmtNumber(job.requests_today)} of ${fmtNumber(job.requests_limit)}`) : null,
        counts ? stat('Works read', fmtNumber(counts.fetched)) : null,
        counts ? stat('Works to go', fmtNumber(counts.pending)) : null),
      off && job.on ? h('p', { class: 'settings-help' }, 'Switched on; it starts in a moment.') : null,
      !off && job.text ? h('p', { class: job.state === 'error' ? 'settings-error' : 'settings-help', style: LONG },
        job.text.charAt(0).toUpperCase() + job.text.slice(1) + (job.until ? ` (looks again at ${clock(job.until)})` : '')) : null,
      job.error && job.state !== 'error' ? h('p', { class: 'settings-help', style: LONG },
        `Last error, ${fmtAgo(job.error.at)}: ${job.error.text}`) : null,
      !off && job.pace ? h('p', { class: 'settings-help', style: LONG }, lines(job.pace)) : null,
      !off && job.lines ? h('p', { class: 'settings-help', style: LONG }, lines(job.lines)) : null,
      job.events && job.events.length ? h('div', { class: 'settings-table-wrap' },
        h('table', { class: 'settings-table' },
          h('thead', {}, h('tr', {}, h('th', {}, 'When'), h('th', {}, 'What happened'))),
          h('tbody', {}, job.events.map((e) => h('tr', {},
            h('td', {}, fmtAgo(e.at)), h('td', { class: 'is-wrap' }, e.text)))))) : null);
  };

  async function load() {
    try {
      const status = await api('GET', '/api/settings/pixiv-sync');
      for (const [id, title, box] of boxes) drawJob(title, box, status.jobs[id]);
    } catch (err) {
      for (const [, title, box] of boxes) fill(box, h('h3', {}, title), h('p', { class: 'settings-error' }, err.message));
    }
  }
  await load();
  const poll = () => setTimeout(async () => {
    if (!view.isConnected) return;             // another section was opened
    await load();
    poll();
  }, 5000);
  poll();
}

(window.AtriSettingsSections = window.AtriSettingsSections || []).push({
  id: 'pixiv-sync', title: 'Pixiv sync', group: 'Downloads and music', about: 'New works, galleries, tags', after: 'downloads',
  render: renderSync,
});
})();
