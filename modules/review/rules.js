/* The rule designer on the media page (modules/review; the server part is server/designer.py): which downloaded files go
   and which stay, as rules a person can put together, with what each would do to the library beside it.

   A classic script in the "after" slot of media.html, after review.js. It uses media.js by name (registerPageView,
   setBrowseView, closeBrowseView, openMediaPreview, thumbnailUrlFor).

   Nothing here trashes a file. Everything is a dry run until "Save"; and that a rule trashes by itself is a step of its
   own (askTrash), which the server accepts only after its files were looked at.

   What is what:
     saved      the rules as the server has them
     rules      the same list as it is being edited; `Save` sends it
     current    the id of the open rule
     preview    the last dry run of the open rule (POST /api/media/rules/preview)
   A condition's place is a list, ["when", 0, 2] or ["unless", 1, 0], the same as the server's. */
(() => {
  'use strict';
  const API = '/api/media/rules';
  const PAGE = 40;

  document.getElementById('peopleCard').insertAdjacentHTML('beforebegin', `<div id="rulesCard" class="card media-browser-card rd" hidden>
      <div class="media-browser-header">
        <h3 style="margin:0">Rules</h3>
        <span id="rdStatus" class="media-sort-status"></span>
        <button type="button" id="rdDiscard" class="btn btn-quiet" hidden>Discard changes</button>
        <button type="button" id="rdSave" class="btn" disabled>Save</button>
        <button type="button" id="rdClose" class="btn btn-quiet">Back to files</button>
      </div>
      <div class="rd-note">
        Which downloaded files go and which stay. <b>Nothing on this page deletes a file</b>: you see what a rule would do
        before you save it, and saving only changes what the next Rescan of the review queue suggests.
      </div>
      <div id="rdNotice" class="rd-notice" role="status" hidden></div>
      <div class="rd-box"><div class="rd-cols">
        <nav id="rdList" class="rd-list" aria-label="Rules, in the order they are asked"></nav>
        <section id="rdEditor" class="rd-editor" aria-label="The open rule"></section>
        <section id="rdPreview" class="rd-preview" aria-label="What it does to the library"></section>
      </div></div>
      <div id="rdDialog" class="rd-dialog" hidden></div>
    </div>
`);
  document.getElementById('reviewBtn').insertAdjacentHTML('afterend', `
        <button type="button" class="nx-row" id="rulesBtn" data-nav="rules" title="Which files go and which stay: the rules behind the review queue"><svg class="nx-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/></svg><span class="nx-label">Rules</span></button>`);

  const $ = (id) => document.getElementById(id);
  const count = (n) => Number(n || 0).toLocaleString('en-GB');
  const files = (n) => `${count(n)} ${n === 1 ? 'file' : 'files'}`;
  const copy = (x) => JSON.parse(JSON.stringify(x));
  /** As text, whatever the order of the keys: a change that was taken back is no change. */
  const canon = (x) => JSON.stringify(x, (key, v) => (v && typeof v === 'object' && !Array.isArray(v)
    ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : 1))) : v));

  /** An element: h('div', {class, text, onclick, ...}, child, ...). */
  function h(tag, props = {}, ...children) {
    const el = document.createElement(tag);
    for (const [name, value] of Object.entries(props)) {
      if (value === undefined || value === null || value === false) continue;
      if (name === 'text') el.textContent = value;
      else if (name.startsWith('on')) el.addEventListener(name.slice(2), value);
      else if (name in el && typeof value !== 'string') el[name] = value;
      else el.setAttribute(name, value === true ? '' : value);
    }
    el.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
    return el;
  }
  const button = (text, onclick, props = {}) => h('button', { type: 'button', class: 'btn btn-quiet', text, onclick, ...props });

  // ------------------------------------------------------------------ what a condition can be
  const GROUPS = { where: 'Where it is from', picture: 'What is in the picture', file: 'The file itself', record: 'What people did with it' };
  const OPTION_NAMES = {
    account_kind: { cosplayer: 'photos', anime: 'drawings', mixed: 'both', none: 'nothing in particular' },
    excused: { sketch: 'sketches', meme: 'memes', screenshot: 'screenshots', promo: 'promotional art' },
    rating: { general: 'general', sensitive: 'sensitive', nudity: 'nudity', sex: 'sex' },
    media: { image: 'picture', video: 'video' },
  };
  const LOOKED_UP = ['tag', 'person', 'account', 'source', 'library'];      // there are names to choose from
  const START = {
    tag: { tags: {}, min: 0.6 }, faces: { max: 0 }, text_length: { min: 200 }, width: { max: 800 }, height: { max: 800 },
    short_side: { max: 600 }, shape: { min: 2 }, duration: { max: 5 }, size_mb: { min: 200 }, age_days: { min: 365 },
    copies: { min: 1 }, media: { in: ['video'] }, account_kind: { in: ['anime'] }, rating: { in: ['general'] }, excused: { in: ['sketch'] },
  };
  const HINTS = {
    account: '@name, or twitter/@name', folder: 'folder, or folder/below', name: 'part of a file name', text: 'a word in the picture',
    tag: 'a tag, e.g. no humans', person: 'a name', source: 'e.g. twitter', library: 'a library',
  };

  let facts = {}, saved = null, rules = [], current = null, preview = null, conditionError = null;
  let revision = 0, serverState = {}, library = {};
  let tab = 'goes', edgeOf = null, cards = new Map();
  let asking = 0, askTimer = null, pollTimer = null, listSeq = 0;

  const isGroup = (item) => Array.isArray(item.of);
  const rule = () => rules.find((r) => r.id === current) || null;
  const type = (one) => facts[one.fact].type;
  const optionName = (fact, name) => (OPTION_NAMES[fact] || {})[name] || name || '(none)';
  const spoken = (tag) => tag.replace(/_/g, ' ');
  const keyOf = (where) => where.join('.');
  const listOf = (where) => where[0] === 'when'
    ? (where.length === 3 ? rule().when.of[where[1]].of : rule().when.of) : rule().unless[where[1]].of;
  const conditionAt = (where) => listOf(where)[where[where.length - 1]];

  function* conditionsOf(r) {
    for (const [i, item] of r.when.of.entries()) {
      if (isGroup(item)) for (const [j, one] of item.of.entries()) yield [['when', i, j], one];
      else yield [['when', i], item];
    }
    for (const [g, group] of r.unless.entries()) for (const [j, one] of group.of.entries()) yield [['unless', g, j], one];
  }

  /** What is still missing before a condition can be asked, or ''. */
  function missing(one) {
    if (type(one) === 'tag') return Object.keys(one.tags).length ? '' : 'Name at least one tag.';
    if (type(one) === 'number') return one.min === undefined && one.max === undefined ? 'Give a number.' : '';
    if (type(one) === 'flag') return '';
    return one.in.length ? '' : 'Pick or type at least one.';
  }
  function complete(r) {
    const all = [...conditionsOf(r)];
    return all.length > 0 && all.every(([, one]) => !missing(one)) && r.when.of.every((i) => !isGroup(i) || i.of.length)
      && r.unless.every((g) => g.of.length) && !!r.name.trim();
  }

  const number = (value, fact) => {
    const spec = facts[fact];
    const text = spec.whole ? count(Math.round(value)) : Number(value).toLocaleString('en-GB', { maximumFractionDigits: 2 });
    return spec.unit ? `${text} ${spec.unit}` : text;
  };
  /** A condition in words: "tag no humans ≥ 0.60". */
  function inWords(one) {
    const spec = facts[one.fact];
    let text;
    if (spec.type === 'tag') {
      const names = Object.keys(one.tags).map(spoken);
      const shown = names.slice(0, 3).join(', ') + (names.length > 3 ? ` +${names.length - 3}` : '');
      text = `${one.count > 1 ? `${one.count} of ` : ''}${names.length ? shown : 'a tag'} ≥ ${one.min.toFixed(2)}`;
    } else if (spec.type === 'number') {
      const parts = [];
      if (one.min !== undefined) parts.push(`at least ${number(one.min, one.fact)}`);
      if (one.max !== undefined) parts.push(`at most ${number(one.max, one.fact)}`);
      text = `${spec.label}: ${parts.join(', ')}`;
    } else if (spec.type === 'flag') text = spec.label;
    else text = `${spec.label}: ${one.in.map((n) => optionName(one.fact, n)).join(' or ') || '…'}`;
    return one.not ? `not (${text})` : text;
  }

  /** What a file has, as the server says it ("Length 3.2 s"), without the name that stands beside it already. */
  function has(one, said) {
    const spec = facts[one.fact];
    const value = said.startsWith(spec.label) ? said.slice(spec.label.length).replace(/^:? /, '') : said;
    return spec.type === 'tag' ? spoken(value) : optionName(one.fact, value);
  }

  // ------------------------------------------------------------------ talking to the server
  async function ask(path, { method = 'GET', body } = {}) {
    const res = await fetch(API + path, body === undefined ? { method }
      : { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    let data = {};
    try { data = await res.json(); } catch (e) { /* an error page */ }
    return { status: res.status, data };
  }

  const forServer = (list) => list.map((r) => {
    const out = { id: r.id, enabled: r.enabled, outcome: r.outcome, builtin: r.builtin, when: r.when, unless: r.unless };
    if (!r.builtin) out.name = r.name;
    return out;
  });
  const dirty = () => saved !== null && canon(forServer(rules)) !== canon(forServer(saved));

  function take(data, keep = null) {
    serverState = data;
    revision = data.revision;
    saved = data.rules;
    rules = copy(data.rules);
    if (!rules.some((r) => r.id === (keep || current))) current = rules.length ? rules[0].id : null;
    else current = keep || current;
  }

  async function load() {
    const { status, data } = await ask('');
    if (status !== 200) { notice(`The rules could not be loaded (${data.error || status}).`, 'bad'); return; }
    facts = data.facts;
    library = data.library;
    take(data);
    if (data.problem) notice(data.problem, 'bad');
    drawAll();
    askPreview(0);
  }

  function open() {
    if (saved !== null && dirty()) { drawAll(); askPreview(0); return Promise.resolve(); }   // unsaved work is still there
    return load();
  }

  async function save() {
    $('rdSave').disabled = true;
    const { status, data } = await ask('', { method: 'PUT', body: { rules: forServer(rules), revision } });
    if (status === 409) {
      notice('The rules were changed in another window. Your changes are still here, but they cannot be saved over the others.', 'bad',
        button('Load the others', () => { notice(''); load(); }));
    } else if (status !== 200) {
      const bad = rules[(data.where || [])[0]];
      if (bad) current = bad.id;
      conditionError = bad ? { where: data.where.slice(1), text: data.error } : null;
      notice(`Not saved: ${data.error || status}${bad ? ` (${bad.name})` : ''}.`, 'bad');
    } else {
      take(data);
      conditionError = null;
      if (data.disarmed.length) {
        notice(`Saved. ${data.disarmed.map((n) => `“${n}”`).join(' and ')} no longer trashes by itself: it could catch more than what you `
          + 'looked at when you allowed it. Look at its files again to turn that back on.', 'warn');
      } else notice('Saved. Press Rescan in the review queue to go through the library with these rules.', 'good');
    }
    drawAll();
    askPreview(0);
  }

  function notice(text, kind = '', action = null) {
    const el = $('rdNotice');
    el.hidden = !text;
    el.className = `rd-notice ${kind ? `is-${kind}` : ''}`;
    el.replaceChildren(h('span', { text }), ...(action ? [action] : []));
  }

  // ------------------------------------------------------------------ the dry run
  /** What the dry run and the "why" are asked with: the whole list as edited, without other rules that are not finished. */
  const asEdited = () => ({ id: current, rules: forServer(rules.filter((r) => r.id === current || complete(r))) });

  function changed({ structure = true } = {}) {
    conditionError = null;
    drawStatus();
    if (structure) { drawList(); drawEditor(); }
    askPreview();
  }

  function askPreview(wait = 180) {
    clearTimeout(askTimer);
    const r = rule();
    if (!r) return;
    if (!complete(r)) { asking += 1; preview = null; drawPreview(); return; }
    $('rdPreview').classList.add('is-old');
    askTimer = setTimeout(runPreview, wait);
  }

  async function runPreview() {
    const mine = ++asking;
    const { status, data } = await ask('/preview', { method: 'POST', body: asEdited() });
    if (mine !== asking) return;                            // something was changed meanwhile: that answer comes too
    $('rdPreview').classList.remove('is-old');
    if (status === 202) {
      library = data;
      preview = null;
      drawPreview();
      clearTimeout(pollTimer);
      pollTimer = setTimeout(() => { if (mine === asking) runPreview(); }, 1000);
      return;
    }
    if (status !== 200) {
      preview = null;
      const list = asEdited().rules;
      const bad = list[(data.where || [])[0]];
      conditionError = bad && bad.id === current ? { where: data.where.slice(1), text: data.error } : null;
      drawPreview(data.error ? `${data.error}${bad && bad.id !== current ? ` (in another rule: ${(rules.find((r) => r.id === bad.id) || {}).name})` : ''}` : 'The server did not answer.');
      if (conditionError) drawEditor();
      return;
    }
    preview = data;
    library = { ...library, ready: true, reading: false, read_at: data.read_at, files: data.files };
    for (const c of data.conditions) { const card = cards.get(keyOf(c.where)); if (card) card.fill(c); }
    drawPreview();
  }

  // ------------------------------------------------------------------ the list
  const OUTCOMES = {
    keep: { badge: 'Keeps', long: 'Keep always' },
    suggest: { badge: 'Suggests', long: 'Suggest for review' },
    trash: { badge: 'Trashes', long: 'Trash automatically' },
  };

  function drawAll() { drawStatus(); drawList(); drawEditor(); drawPreview(); }

  function drawStatus() {
    const on = rules.filter((r) => r.enabled);
    const trash = on.filter((r) => r.outcome === 'trash').length;
    $('rdStatus').textContent = `${on.length} on · ${trash} trash${trash === 1 ? 'es' : ''} automatically${dirty() ? ' · not saved' : ''}`;
    $('rdSave').disabled = !dirty() || !rules.every(complete);
    $('rdSave').title = dirty() && !rules.every(complete) ? 'A rule is not finished yet' : '';
    $('rdDiscard').hidden = !dirty();
    const step = $('rdEditor').querySelector('.rd-arm');              // a slider changes the rule without drawing the editor
    if (step && rule() && rule().outcome !== 'keep') step.replaceWith(trashStep(rule()));
  }

  function drawList() {
    const row = (r) => h('button', {
      type: 'button', class: `rd-item${r.id === current ? ' is-open' : ''}${r.enabled ? '' : ' is-off'}`, 'data-rule': r.id,
      'aria-current': r.id === current ? 'true' : null, onclick: () => openRule(r.id),
    }, h('span', { class: 'rd-item-name', text: r.name || '(no name)' }),
    h('span', { class: `rd-badge is-${r.enabled ? r.outcome : 'off'}`, text: r.enabled ? OUTCOMES[r.outcome].badge : 'Off' }),
    r.waiting ? h('span', { class: 'rd-item-note', text: `${count(r.waiting)} waiting for review` }) : null);
    const keep = rules.filter((r) => r.outcome === 'keep'), rest = rules.filter((r) => r.outcome !== 'keep');
    $('rdList').replaceChildren(
      button('+ New rule', addRule, { id: 'rdNew', class: 'btn' }),
      ...(keep.length ? [h('div', { class: 'rd-list-head', text: 'Asked first: what always stays' }), ...keep.map(row)] : []),
      h('div', { class: 'rd-list-head', text: `${keep.length ? 'Then, from' : 'From'} the top: the first that fits decides` }), ...rest.map(row));
  }

  function openRule(id) {
    if (id === current) return;
    current = id;
    tab = 'goes'; edgeOf = null; preview = null; conditionError = null;
    drawAll();
    askPreview(0);
  }

  function addRule() {
    const id = `r-${[...crypto.getRandomValues(new Uint8Array(4))].map((b) => b.toString(16).padStart(2, '0')).join('')}`;
    let name = 'New rule';
    for (let n = 2; rules.some((r) => r.name === name); n += 1) name = `New rule ${n}`;
    rules.unshift({ id, name, reason: name, builtin: false, enabled: true, outcome: 'suggest', when: { match: 'all', of: [] }, unless: [] });
    openRule(id);
    $('rdEditor').querySelector('.rd-name').select();
  }

  function move(r, by) {
    // Among those it is asked with: a rule that keeps has no place among the others.
    const peers = rules.filter((x) => (x.outcome === 'keep') === (r.outcome === 'keep'));
    const other = peers[peers.indexOf(r) + by];
    if (!other) return;
    rules.splice(rules.indexOf(r), 1);
    rules.splice(rules.indexOf(other) + (by > 0 ? 1 : 0), 0, r);
    changed();
  }

  // ------------------------------------------------------------------ the editor
  function drawEditor(focus = null) {
    const r = rule(), el = $('rdEditor');
    cards = new Map();
    if (!r) { el.replaceChildren(); return; }
    const twin = rules.find((x) => x !== r && x.reason === r.reason);
    const goes = r.outcome === 'keep' ? 'always stays' : 'goes';
    const parts = [];
    parts.push(h('div', { class: 'rd-head' },
      r.builtin ? h('h4', { class: 'rd-title', text: r.name })
        : h('input', { type: 'text', class: 'rd-name', value: r.name, maxlength: '80', 'aria-label': 'Name of the rule',
          oninput: (e) => { r.name = r.reason = e.target.value; drawStatus(); drawList(); askPreview(600); } }),
      h('label', { class: 'rd-switch' }, h('input', { type: 'checkbox', checked: r.enabled, 'data-act': 'enabled',
        onchange: (e) => { r.enabled = e.target.checked; changed(); } }), ' On'),
      button('↑', () => move(r, -1), { title: 'Ask it earlier', 'data-act': 'up' }),
      button('↓', () => move(r, 1), { title: 'Ask it later', 'data-act': 'down' })));
    parts.push(h('div', { class: 'rd-sub' },
      r.builtin ? (r.original && canon([r.when, r.unless]) !== canon([r.original.when, r.original.unless])
        ? h('span', {}, 'Comes with the module, changed by you. ', button('Put it back', () => {
          Object.assign(r, copy(r.original)); changed();
        }, { 'data-act': 'original' })) : h('span', { text: 'Comes with the module.' })) : null,
      r.right || r.wrong ? h('span', { text: `You agreed with ${count(r.right)} of its ${count(r.right + r.wrong)} suggestions so far.` }) : null,
      button('Copy', () => copyRule(r), { title: 'A new rule with the same conditions', 'data-act': 'copy' }),
      r.builtin ? null : button('Remove', () => {
        const at = rules.indexOf(r);
        rules.splice(at, 1);
        openRule((rules[at] || rules[rules.length - 1]).id);
      }, { 'data-act': 'remove' })));

    parts.push(h('div', { class: 'rd-outcomes', role: 'radiogroup', 'aria-label': 'What happens to the files' },
      ['suggest', 'keep'].concat(r.outcome === 'trash' ? ['trash'] : []).map((o) => h('label', { class: `rd-outcome is-${o}` },
        h('input', { type: 'radio', name: 'rdOutcome', value: o, checked: r.outcome === o, onchange: () => {
          for (const x of rules) if (x === r || x.reason === r.reason) x.outcome = o;
          changed();
        } }), h('span', { text: OUTCOMES[o].long })))));
    if (twin) parts.push(h('div', { class: 'rd-sub', text: `The rule “${twin.name}” says the same to the review queue, so both have the same outcome.` }));

    parts.push(h('div', { class: 'rd-sentence' }, `A file ${goes} when `, matchPicker(r.when), ' of these hold:'));
    parts.push(listDraw(r.when.of, ['when'], true));
    r.unless.forEach((group, g) => parts.push(h('div', { class: 'rd-unless' },
      h('div', { class: 'rd-sentence' }, h('b', { text: 'Except' }), ' when ', matchPicker(group), ' of these hold:',
        button('Remove exception', () => { r.unless.splice(g, 1); changed(); }, { class: 'rd-x', 'data-act': 'unless-remove' })),
      listDraw(group.of, ['unless', g], false))));
    parts.push(button('+ Exception', () => { r.unless.push({ match: 'all', of: [] }); changed(); }, { 'data-act': 'unless-add' }));
    parts.push(trashStep(r));
    el.replaceChildren(...parts.filter(Boolean));
    if (preview) for (const c of preview.conditions) { const card = cards.get(keyOf(c.where)); if (card) card.fill(c); }
    if (focus) { const f = el.querySelector(`[data-focus="${CSS.escape(focus)}"]`); if (f) f.focus(); }
  }

  function copyRule(r) {
    const from = { when: copy(r.when), unless: copy(r.unless) };
    addRule();
    const mine = rule();
    Object.assign(mine, from);
    mine.name = mine.reason = `${r.name} (copy)`.slice(0, 80);
    changed();
  }

  const matchPicker = (group) => h('select', { class: 'rd-match', 'aria-label': 'All or any of the conditions',
    onchange: (e) => { group.match = e.target.value; changed(); } },
  ['all', 'any'].map((m) => h('option', { value: m, text: m, selected: group.match === m })));

  function listDraw(list, where, nested) {
    const box = h('div', { class: 'rd-conditions' });
    list.forEach((item, i) => {
      const at = [...where, i];
      if (isGroup(item)) {
        box.append(h('div', { class: 'rd-group' },
          h('div', { class: 'rd-sentence' }, matchPicker(item), ' of:',
            button('Remove', () => { list.splice(i, 1); changed(); }, { class: 'rd-x' })),
          listDraw(item.of, at, false)));
      } else {
        const card = conditionCard(item, at, list);
        cards.set(keyOf(at), card);
        box.append(card.el);
      }
    });
    const options = Object.entries(GROUPS).map(([id, label]) => h('optgroup', { label },
      Object.entries(facts).filter(([, spec]) => spec.group === id).map(([fact, spec]) => h('option', { value: fact, text: spec.label }))));
    box.append(h('select', { class: 'rd-add', 'aria-label': 'Add a condition', 'data-add': keyOf(where), onchange: (e) => {
      if (e.target.value === 'group') list.push({ match: 'any', of: [] });
      else {
        const fact = e.target.value;
        list.push({ fact, ...copy(START[fact] || (facts[fact].type === 'flag' ? {} : { in: [] })) });
      }
      conditionError = null;
      drawStatus();
      drawList();
      drawEditor(`${keyOf([...where, list.length - 1])}:input`);
      askPreview();
    } }, h('option', { value: '', text: '+ Condition…' }), options,
    nested ? h('optgroup', { label: 'Several together' }, h('option', { value: 'group', text: 'A group: any of / all of' })) : null));
    return box;
  }

  /** One condition. -> {el, fill(what the dry run says about it)} */
  function conditionCard(one, where, list) {
    const spec = facts[one.fact], key = keyOf(where);
    const note = h('div', { class: 'rd-note' });
    const el = h('div', { class: 'rd-condition', 'data-where': key });
    const head = h('div', { class: 'rd-condition-head' }, h('b', { text: spec.label }),
      h('select', { class: 'rd-not', 'aria-label': 'Is it so, or not', onchange: (e) => {
        if (e.target.value) one.not = true; else delete one.not;
        changed();
      } }, h('option', { value: '', text: spec.type === 'tag' ? 'has' : 'is', selected: !one.not }),
      h('option', { value: 'not', text: spec.type === 'tag' ? 'does not have' : 'is not', selected: !!one.not })),
      h('button', { type: 'button', class: 'rd-x', text: '✕', 'aria-label': 'Remove this condition', title: 'Remove this condition',
        onclick: () => { list.splice(where[where.length - 1], 1); changed(); } }));
    el.append(head);
    let chart = null;
    if (spec.type === 'tag') {
      el.append(chips(one, where, Object.keys(one.tags), (name) => { delete one.tags[name]; if (one.count > Object.keys(one.tags).length) delete one.count; },
        (name) => { one.tags[name.replace(/ /g, '_')] = 1; }));
      const n = Object.keys(one.tags).length;
      if (n > 1) {
        el.append(h('label', { class: 'rd-small' }, 'at least ', h('select', { class: 'rd-count', onchange: (e) => {
          if (Number(e.target.value) > 1) one.count = Number(e.target.value); else delete one.count;
          changed();
        } }, Array.from({ length: Math.min(n, 6) }, (_, i) => h('option', { value: String(i + 1), text: String(i + 1), selected: (one.count || 1) === i + 1 }))), ' of them'));
      }
      chart = distribution(one, ['min']);
    } else if (spec.type === 'number') {
      const mode = one.min !== undefined ? (one.max !== undefined ? 'between' : 'min') : 'max';
      el.append(h('label', { class: 'rd-small' }, h('select', { class: 'rd-ends', 'aria-label': 'Which end', onchange: (e) => {
        const value = one.min !== undefined ? one.min : one.max;
        delete one.min; delete one.max;
        if (e.target.value !== 'max') one.min = value;
        if (e.target.value !== 'min') one.max = e.target.value === 'between' ? Math.max(value * 2, value + 1) : value;
        changed();
      } }, [['min', 'at least'], ['max', 'at most'], ['between', 'between']].map(([v, text]) => h('option', { value: v, text, selected: mode === v })))));
      chart = distribution(one, mode === 'between' ? ['min', 'max'] : [mode]);
    } else if (spec.type === 'choice' && spec.options) {
      el.append(h('div', { class: 'rd-options' }, spec.options.map((name) => h('label', {}, h('input', { type: 'checkbox', checked: one.in.includes(name),
        value: name, onchange: (e) => {
          one.in = spec.options.filter((o) => (o === name ? e.target.checked : one.in.includes(o)));
          changed();
        } }), ` ${optionName(one.fact, name)}`))));
    } else if (spec.type !== 'flag') {
      el.append(chips(one, where, one.in, (name) => { one.in = one.in.filter((n) => n !== name); }, (name) => { if (!one.in.includes(name)) one.in.push(name); }));
    }
    if (chart) el.append(chart.el);
    el.append(note);
    const wrong = conditionError && keyOf(conditionError.where) === key ? conditionError.text : missing(one);
    if (wrong) { note.textContent = wrong; note.classList.add('is-wrong'); }
    return { el, fill(told) {
      if (missing(one)) return;
      note.classList.remove('is-wrong');
      const spared = where[0] === 'unless' ? 'which are spared too' : 'which this rule therefore leaves alone';
      note.textContent = `${one.not ? 'So' : 'True'} for ${files(told.met)}${told.unknown ? ` · not known for ${count(told.unknown)}, ${spared}` : ''}`;
      if (chart) chart.fill(told);
    } };
  }

  /** Names as chips with a field to add one; where there are names to choose from, they come up while typing. */
  function chips(one, where, names, remove, add) {
    const key = `${keyOf(where)}:input`;
    const list = h('div', { class: 'rd-suggest', role: 'listbox', hidden: true });
    const put = (name) => { if (!name.trim()) return; add(name.trim()); conditionError = null; drawStatus(); drawList(); drawEditor(key); askPreview(); };
    let timer = null, seq = 0;
    const look = async () => {
      const mine = ++seq;
      const { status, data } = await ask(`/vocabulary?fact=${one.fact}&q=${encodeURIComponent(input.value)}`);
      if (mine !== seq || document.activeElement !== input) return;
      const items = status === 200 ? data.items.slice(0, 12) : [];
      list.replaceChildren(...items.map((i) => h('button', { type: 'button', role: 'option', class: 'rd-suggestion', 'data-name': i.name,
        onmousedown: (e) => { e.preventDefault(); put(i.name); } },
      h('span', { text: one.fact === 'tag' ? spoken(i.name) : i.name }), h('small', { text: `${i.more ? `${i.more} · ` : ''}${count(i.n)}` }))));
      list.hidden = !items.length;
    };
    const input = h('input', { type: 'text', class: 'rd-chip-input', placeholder: HINTS[one.fact] || '', 'data-focus': key, autocomplete: 'off',
      'aria-label': `Add: ${facts[one.fact].label}`,
      oninput: () => { if (LOOKED_UP.includes(one.fact)) { clearTimeout(timer); timer = setTimeout(look, 120); } },
      onfocus: () => { if (LOOKED_UP.includes(one.fact)) look(); },
      onblur: () => { seq += 1; list.hidden = true; },
      onkeydown: (e) => {
        const all = [...list.children], lit = all.findIndex((b) => b.classList.contains('is-lit'));
        if (e.key === 'Enter') { e.preventDefault(); put(lit >= 0 ? all[lit].dataset.name : input.value); }
        else if (e.key === 'Escape' && !list.hidden) { e.stopPropagation(); list.hidden = true; }
        else if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && all.length) {
          e.preventDefault();
          if (lit >= 0) all[lit].classList.remove('is-lit');
          const next = all[lit < 0 && e.key === 'ArrowUp' ? all.length - 1 : (lit + (e.key === 'ArrowDown' ? 1 : -1) + all.length) % all.length];
          next.classList.add('is-lit');
          next.scrollIntoView({ block: 'nearest' });
        }
      } });
    return h('div', { class: 'rd-chips' }, names.map((name) => h('span', { class: 'rd-chip' },
      one.fact === 'tag' ? spoken(name) : name,
      one.tags && one.tags[name] !== 1 ? h('small', { text: ` ×${one.tags[name]}`, title: 'Its score counts for this much' }) : null,
      h('button', { type: 'button', text: '✕', 'aria-label': `Remove ${name}`, onclick: () => { remove(name); changed(); } }))),
    h('span', { class: 'rd-chip-add' }, input, list));
  }

  // ------------------------------------------------------------------ the threshold: a slider under where the files are
  /* The bars are the files whose fate this one condition decides: everything else about them already fits. Those on the
     side that goes are red, or green in a rule that keeps; the others are grey. Moving the slider recolours them at once;
     the numbers come from the server a moment later. */
  function distribution(one, ends) {
    const fact = one.fact, whole = facts[fact].whole;
    let told = null, all = null;                          // null: whichever has something to show
    const bars = h('div', { class: 'rd-bars' });
    const tip = h('div', { class: 'rd-tip', hidden: true });
    const axis = h('div', { class: 'rd-axis' });
    const legend = h('div', { class: 'rd-legend' });
    const lines = ends.map(() => h('i', { class: 'rd-line' }));
    const edges = () => (told ? told.edges : fact === 'tag' ? [0, 1] : [0, Math.max(1, ...ends.map((e) => one[e] * 2))]);
    // Where a value sits between the edges of the bars (0 to 1), and back. The bars are what is even, not the values.
    const place = (value) => {
      const e = edges(), n = e.length - 1;
      if (value <= e[0]) return 0;
      if (value >= e[n]) return 1;
      const i = e.findIndex((edge, k) => k < n && value < e[k + 1]);
      return (i + (value - e[i]) / (e[i + 1] - e[i])) / n;
    };
    const valueAt = (at) => {
      const e = edges(), n = e.length - 1, i = Math.min(n - 1, Math.floor(at * n));
      const v = e[i] + (at * n - i) * (e[i + 1] - e[i]);
      return whole ? Math.round(v) : fact === 'tag' ? Math.max(0.01, Math.round(v * 100) / 100) : Number(v.toPrecision(3));
    };
    const show = (v) => (fact === 'tag' ? v.toFixed(2) : number(v, fact));
    const meets = (v) => (one.min === undefined || v >= one.min) && (one.max === undefined || v <= one.max);
    const sliders = ends.map((end) => h('input', { type: 'range', min: '0', max: '1000', class: 'rd-slider', 'data-end': end,
      'aria-label': `${facts[fact].label}: ${end === 'min' ? 'at least' : 'at most'}`,
      oninput: (e) => { set(end, valueAt(e.target.value / 1000)); } }));
    const fields = ends.map((end) => h('input', { type: 'number', class: 'rd-number', 'data-end': end, step: fact === 'tag' ? '0.01' : 'any',
      'aria-label': `${facts[fact].label}: ${end === 'min' ? 'at least' : 'at most'}, as a number`,
      onchange: (e) => {
        const v = Number(e.target.value);
        if (e.target.value !== '' && Number.isFinite(v)) set(end, fact === 'tag' ? Math.min(1, Math.max(0.01, v)) : v); else sync();
      } }));
    function set(end, value) {
      if (end === 'min' && one.max !== undefined) value = Math.min(value, one.max);
      if (end === 'max' && one.min !== undefined) value = Math.max(value, one.min);
      one[end] = value;
      sync();
      changed({ structure: false });
    }
    function sync() {
      ends.forEach((end, i) => {
        const at = place(one[end]);
        sliders[i].value = String(Math.round(at * 1000));
        sliders[i].setAttribute('aria-valuetext', show(one[end]));
        fields[i].value = String(one[end]);
        lines[i].style.left = `${at * 100}%`;
      });
      if (!told) return;
      const e = told.edges;
      [...bars.children].forEach((bar, i) => bar.classList.toggle('is-hit', meets((e[i] + e[i + 1]) / 2) === told.meeting_goes));
    }
    function draw() {
      if (all === null && !told.decided.some((n) => n)) all = told.all.some((n) => n) || null;
      const shown = all ? told.all : told.decided, top = Math.max(1, ...shown), e = told.edges;
      const verb = rule().outcome === 'keep' ? ['kept by it', 'not kept by it'] : ['go', 'stay'];
      bars.replaceChildren(...shown.map((n, i) => h('span', { class: 'rd-bar', onmouseenter: () => {
        tip.hidden = false;
        tip.textContent = `${show(e[i])} to ${show(e[i + 1])}: ${files(n)}${all ? '' : `, ${bars.children[i].classList.contains('is-hit') ? verb[0] : verb[1]}`}`;
        tip.style.left = `${Math.min(75, (i / shown.length) * 100)}%`;
      }, onmouseleave: () => { tip.hidden = true; } }, h('i', { style: `height:${n ? Math.max(3, (n / top) * 100) : 0}%` }))));
      axis.replaceChildren(h('span', { text: show(e[0]) }), h('span', { text: show(e[Math.floor(e.length / 2)]) }), h('span', { text: show(e[e.length - 1]) }));
      const sum = shown.reduce((a, b) => a + b, 0);
      legend.replaceChildren(
        h('span', { class: 'rd-key is-hit', text: verb[0] }), h('span', { class: 'rd-key', text: verb[1] }),
        h('span', { text: all ? `all ${files(sum)} the rule is about` : `${files(sum)} that only this condition decides${told.nothing ? ` (and ${count(told.nothing)} without the tag)` : ''}` }),
        button(all ? 'Only those it decides' : 'All files', () => { all = !all; draw(); sync(); }, { class: 'rd-link', 'data-act': 'all' }));
    }
    sync();
    return {
      el: h('div', { class: 'rd-dist' }, h('div', { class: 'rd-plot' }, bars, ...lines, tip), sliders, axis,
        h('div', { class: 'rd-dist-foot' }, h('span', { class: 'rd-fields' }, fields.map((f, i) => [ends[i] === 'min' ? '≥ ' : '≤ ', f, ' ']).flat(), facts[fact].unit || ''), legend)),
      fill(answer) { told = answer; draw(); sync(); },
    };
  }

  // ------------------------------------------------------------------ what it does
  function drawPreview(problem = '') {
    const el = $('rdPreview'), r = rule();
    if (!r) { el.replaceChildren(); return; }
    if (problem) { el.replaceChildren(h('div', { class: 'rd-empty is-wrong', text: problem })); return; }
    if (!complete(r)) {
      el.classList.remove('is-old');
      el.replaceChildren(h('div', { class: 'rd-empty', text: [...conditionsOf(r)].length ? 'Finish the conditions to see what the rule would do.' : 'Add a condition to see which files the rule would find.' }));
      return;
    }
    if (!preview) {
      const stage = { accounts: 'measuring what each account posts', files: 'listing the files', tags: 'counting the tags', rules: 'asking the rules' }[library.stage];
      el.replaceChildren(h('div', { class: 'rd-empty' }, library.error ? `The library could not be read: ${library.error} `
        : library.reading ? `Reading the library: ${stage || 'starting'}… This takes a while once; after that every change shows at once.` : 'Working it out…',
      library.error ? button('Try again', async () => { library = {}; await ask('/library', { method: 'POST' }); askPreview(0); }) : null));
      return;
    }
    const p = preview, keeps = p.outcome === 'keep', share = p.reach ? p.goes / p.reach : 0;
    const about = [];
    for (const t of p.taken) about.push(`${files(t.n)} ${t.keeps ? 'kept by' : 'already found by'} “${t.name}”`);
    if (!keeps && p.decided) about.push(`${files(p.decided)} you already decided on`);
    if (!keeps && p.favourites) about.push(`${count(p.favourites)} somebody’s favourite, never trashed automatically`);
    if (!keeps && p.shared) about.push(`${count(p.shared)} in a share link, never trashed automatically`);
    const a = p.answers;
    const edges = p.conditions.filter((c) => c.edge);
    const parts = [
      h('div', { class: 'rd-numbers' },
        h('div', { class: `rd-figure ${keeps ? 'is-keep' : 'is-goes'}` }, h('b', { id: 'rdGoes', text: count(p.goes) }), h('span', { text: keeps ? 'always stay' : p.goes === 1 ? 'goes' : 'go' })),
        h('div', { class: 'rd-figure' }, h('b', { id: 'rdStays', text: count(p.stays) }), h('span', { text: keeps ? 'left to the other rules' : 'stay' }))),
      h('div', { class: `rd-share ${keeps ? 'is-keep' : ''}`, role: 'img', 'aria-label': `${(share * 100).toFixed(1)}% of the files the rule is about` },
        h('i', { style: `width:${share * 100}%` })),
      h('div', { class: 'rd-note', text: `of ${files(p.reach)} the rule is about${p.reach < p.files ? `, in a library of ${count(p.files)}` : ''}${p.unknown ? `. ${count(p.unknown)} of those that stay do so because something about them is not known` : ''}.` }),
    ];
    if (about.length) parts.push(h('ul', { class: 'rd-about' }, about.map((text) => h('li', { text }))));
    if (a.bad + a.good) {
      parts.push(h('div', { class: 'rd-note', id: 'rdAnswers', text: `Against your ${count(a.bad + a.good)} answers so far: it finds ${count(a.bad_found)} of ${count(a.bad)} that do not fit and ${count(a.good_taken)} of ${count(a.good)} that do.` }));
    }
    const tabs = [['goes', keeps ? 'Stays, by this rule' : 'Goes', p.goes], ['stays', keeps ? 'Not touched' : 'Stays', p.stays]];
    if (edges.length) tabs.push(['edge', 'Borderline', null]);
    if (tab === 'edge' && !edges.length) tab = 'goes';
    parts.push(h('div', { class: 'rd-tabs', role: 'tablist' }, tabs.map(([id, text, n]) => h('button', { type: 'button', role: 'tab', class: 'rd-tab', 'data-tab': id,
      'aria-selected': String(tab === id), text: n === null ? text : `${text} ${count(n)}`, onclick: () => { tab = id; drawPreview(); } }))));
    if (tab === 'edge') {
      if (!edges.some((c) => keyOf(c.where) === edgeOf)) edgeOf = keyOf(edges[0].where);
      parts.push(h('div', { class: 'rd-note' }, 'The files nearest to the threshold of ',
        h('select', { class: 'rd-edge', 'aria-label': 'Which condition', onchange: (e) => { edgeOf = e.target.value; drawPreview(); } },
          edges.map((c) => h('option', { value: keyOf(c.where), text: inWords(conditionAt(c.where)), selected: keyOf(c.where) === edgeOf }))),
        ', from both sides. When they are on the right side, the threshold is right.'));
    }
    const grid = h('div', { class: 'rd-grid', id: 'rdGrid' }), more = h('div', { class: 'rd-more' });
    parts.push(grid, more, h('form', { class: 'rd-find', onsubmit: (e) => { e.preventDefault(); findFile(e.target.elements.path.value); } },
      h('input', { type: 'text', name: 'path', placeholder: 'Why this file? folder/name.jpg', 'aria-label': 'Path of a file to ask about' }), h('button', { type: 'submit', class: 'btn btn-quiet', text: 'Why?' })));
    parts.push(h('div', { class: 'rd-note' }, `Library as of ${new Date(p.read_at * 1000).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}. `,
      button('Read it again', async () => { await ask('/library', { method: 'POST' }); library = { reading: true }; preview = null; drawPreview(); waitForLibrary(); }, { class: 'rd-link', 'data-act': 'reread' })));
    el.replaceChildren(...parts);
    fillGrid(grid, more, tab === 'edge' ? `edge:${edgeOf}` : tab, p.run);
  }

  async function waitForLibrary() {
    const mine = ++asking;
    for (;;) {
      await new Promise((r) => setTimeout(r, 1000));
      if (mine !== asking) return;
      const { data } = await ask('/library');
      if (mine !== asking) return;
      library = data;
      if (!data.reading) { runPreview(); return; }
      drawPreview();
    }
  }

  const BECOMES = {
    favourite: 'a favourite: never automatically', shared: 'shared: never automatically', decided: 'you already decided',
    taken: (b) => `found by “${b.by}”`, kept: (b) => `kept by “${b.by}”`,
  };

  /** Files of one list of the dry run into the grid, a page at a time. -> the first page's answer. */
  async function fillGrid(grid, more, list, run, onTile = showWhy) {
    const mine = grid.id === 'rdGrid' ? ++listSeq : null, shown = [];
    let offset = 0;
    const page = async () => {
      more.replaceChildren();
      const { status, data } = await ask(`/preview/${run}/files?list=${encodeURIComponent(list)}&offset=${offset}&limit=${PAGE}`);
      if (mine !== null && mine !== listSeq) return null;
      if (status === 410 || status === 202) { askPreview(0); return null; }
      if (status !== 200) { more.replaceChildren(h('span', { class: 'is-wrong', text: data.error || 'The files could not be loaded.' })); return null; }
      offset = data.offset + data.limit;
      shown.push(...data.items);
      grid.append(...data.items.map((item) => tile(item, onTile, shown)));
      if (!shown.length) more.replaceChildren(h('span', { class: 'rd-note', text: 'No files.' }));
      else if (data.has_more) more.replaceChildren(button(`Show more (${count(shown.length)} of ${count(data.total)})`, page, { 'data-act': 'more' }));
      return data;
    };
    return page();
  }

  function tile(item, onTile, shown) {
    const what = BECOMES[item.becomes.what], keeps = rule().outcome === 'keep';
    const img = h('img', { alt: '', loading: 'lazy', src: thumbnailUrlFor(item) });
    img.addEventListener('error', () => img.replaceWith(h('span', { class: 'rd-noshot', text: '🖼' })), { once: true });
    return h('button', { type: 'button', class: `rd-tile ${item.goes ? (keeps ? 'is-keep' : 'is-goes') : ''}`, 'data-id': String(item.media_id), title: item.path,
      onclick: () => onTile(item, shown) }, h('span', { class: 'rd-shot' }, img, h('span', { class: 'rd-mark', text: item.goes ? (keeps ? 'kept' : 'goes') : 'stays' })),
    h('span', { class: 'rd-cap', text: item.shown || item.name }),
    what ? h('span', { class: 'rd-cap is-other', text: typeof what === 'function' ? what(item.becomes) : what }) : null);
  }

  // ------------------------------------------------------------------ why
  async function findFile(path) {
    if (!path.trim()) return;
    const { status, data } = await ask('/explain', { method: 'POST', body: { path, ...asEdited() } });
    if (status !== 200) { dialog('Why?', h('p', { text: status === 404 ? `There is no file “${path}” in the library.` : data.error || 'No answer.' })); return; }
    why(data, { root: data.root, path: data.path, name: data.path.split('/').pop() }, []);
  }

  async function showWhy(item, shown) {
    const { status, data } = await ask('/explain', { method: 'POST', body: { media_id: item.media_id, ...asEdited() } });
    if (status !== 200) { dialog('Why?', h('p', { text: data.error || 'No answer.' })); return; }
    why(data, item, shown);
  }

  function why(data, item, shown) {
    const mine = data.this, keeps = rule().outcome === 'keep';
    const decided = new Set(mine.decided.map(keyOf));
    const rows = mine.conditions.map((c) => {
      const key = keyOf(c.where);
      return h('li', { class: `rd-why-row${decided.has(key) ? ' is-decisive' : ''}`, 'data-where': key, 'data-met': String(c.met) },
        h('b', { class: 'rd-why-met', text: c.met === null ? '?' : c.met ? '✓' : '✕', title: c.met === null ? 'Not known' : c.met ? 'Holds' : 'Does not hold' }),
        h('span', {}, `${c.where[0] === 'unless' ? 'Exception: ' : ''}${inWords(conditionAt(c.where))}`, h('small', { text: ` here: ${has(conditionAt(c.where), c.shown)}` })),
        decided.has(key) ? h('em', { text: 'decides it' }) : null);
    });
    const verdict = mine.applies ? (keeps ? 'This rule keeps it' : 'This rule says it goes')
      : mine.unknown ? 'This rule leaves it alone: something it asks is not known of this file' : 'This rule does not find it';
    const win = data.winner;
    const overall = !win ? 'No rule finds it, so it stays.'
      : `Of all the rules, “${win.name}” decides: ${{ keep: 'it always stays', suggest: 'it is suggested for review', trash: 'it is trashed automatically' }[win.outcome]}.`;
    const extra = [];
    if (data.decided) extra.push('You already decided on this file, so no rule asks about it again.');
    if (data.favourite) extra.push('It is somebody’s favourite: never trashed automatically.');
    if (data.shared) extra.push('A share link shows it: never trashed automatically.');
    if (!data.tagged) extra.push('The tagger has not looked at it yet.');
    dialog(verdict, h('div', { class: 'rd-why' },
      h('img', { class: 'rd-why-shot', alt: '', src: thumbnailUrlFor(item) }),
      h('div', {}, h('div', { class: 'rd-note', text: `${data.path}${data.account.name ? ` · the account posts ${optionName('account_kind', data.account.kind)}` : ''}` }),
        h('ul', { class: 'rd-why-list' }, rows),
        decided.size ? null : h('p', { class: 'rd-note', text: 'No single condition decides it: more than one would have to be different.' }),
        h('p', { id: 'rdOverall', text: overall }), extra.map((text) => h('p', { class: 'rd-note', text })))),
    shown.length ? button('Open it', () => { closeDialog(); openMediaPreview(item, shown); }, { 'data-act': 'open' }) : null);
  }

  // ------------------------------------------------------------------ trash automatically: a step of its own
  function trashStep(r) {
    if (r.outcome === 'keep') return null;
    const box = h('div', { class: `rd-arm${r.outcome === 'trash' ? ' is-on' : ''}` });
    if (r.outcome === 'trash') {
      const by = r.armed ? ` Allowed by ${r.armed.by} on ${new Date(r.armed.at * 1000).toLocaleDateString('en-GB')}, when it was ${files(r.armed.count)}.` : '';
      box.append(h('b', { text: 'Trashes automatically' }), h('span', { text: ` after each Rescan, without asking. Files can be restored from the trash.${by} To stop it, choose “Suggest for review” and save.` }));
      return box;
    }
    const not = dirty() ? 'Save first: only a saved rule can act alone.' : !r.enabled ? 'The rule is switched off.' : '';
    box.append(h('span', { text: 'Files wait in the review queue until you decide.' }),
      button('Trash automatically…', () => askTrash(r), { id: 'rdArm', disabled: !!not }), not ? h('span', { class: 'rd-note', text: not }) : '');
    return box;
  }

  async function askTrash(r) {
    const title = `Let “${r.name}” trash files by itself?`;
    dialog(title, h('p', { text: 'Counting…' }));
    const { status, data: p } = await ask('/preview', { method: 'POST', body: asEdited() });
    if (status !== 200) { dialog('Not yet', h('p', { text: status === 202 ? 'The library is still being read. Try again in a moment.' : p.error || 'No answer.' })); return; }
    const n = p.would_trash;
    const grid = h('div', { class: 'rd-grid', id: 'rdTrashGrid' }), more = h('div', { class: 'rd-more' });
    const seen = h('input', { type: 'checkbox', id: 'rdSeen', disabled: true });
    const error = h('p', { class: 'is-wrong', role: 'alert' });
    const go = button('Trash automatically from now on', async () => {
      go.disabled = true;
      const { status: s, data } = await ask(`/${r.id}/arm`, { method: 'POST', body: { run: p.run, count: n, revision } });
      if (s !== 200) { error.textContent = `Not switched on: ${data.error || s}.`; seen.checked = false; return; }
      take(data);
      closeDialog();
      notice(`“${r.name}” now trashes by itself, starting with the next Rescan in the review queue. Nothing has been trashed yet.`, 'warn');
      drawAll();
      askPreview(0);
    }, { class: 'btn rd-danger', id: 'rdArmGo', disabled: true });
    seen.addEventListener('change', () => { go.disabled = !seen.checked; });
    dialog(title, h('div', {},
      h('p', {}, 'Today it would move ', h('b', { id: 'rdTrashCount', text: files(n) }), ' to the trash, and from then on whatever it finds after each Rescan, without asking you. '
        + 'The files are banned from being downloaded again, and can be restored from the trash.'),
      h('p', { class: 'rd-note', text: `Left alone whatever the rule says: favourites (${count(p.favourites)}), files in a share link (${count(p.shared)}), files you decided on (${count(p.decided)}).` }),
      grid, more, h('label', { class: 'rd-seen' }, seen, ' I have looked at these files, and they can go'), error), go);
    const first = await fillGrid(grid, more, 'trash', p.run, (item, shown) => openMediaPreview(item, shown));
    if (first) seen.disabled = false;
  }

  // ------------------------------------------------------------------ the dialog
  let returnTo = null;
  function dialog(title, body, action = null) {
    const el = $('rdDialog');
    if (el.hidden) returnTo = document.activeElement;
    el.hidden = false;
    el.replaceChildren(h('div', { class: 'rd-dialog-box', role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
      h('div', { class: 'rd-dialog-head' }, h('h4', { text: title }), h('button', { type: 'button', class: 'rd-x', text: '✕', 'aria-label': 'Close', onclick: closeDialog })),
      body, h('div', { class: 'rd-dialog-foot' }, button('Close', closeDialog, { 'data-act': 'close' }), action)));
    el.querySelector('.rd-x').focus();
  }
  function closeDialog() {
    $('rdDialog').hidden = true;
    $('rdDialog').replaceChildren();
    if (returnTo && returnTo.isConnected) returnTo.focus();
    returnTo = null;
  }

  registerPageView('rules', { card: 'rulesCard', admin: true, open,
    closed: () => { asking += 1; clearTimeout(askTimer); clearTimeout(pollTimer); if (!$('rdDialog').hidden) closeDialog(); },
    init: () => {
      $('rulesBtn').addEventListener('click', () => setBrowseView('rules'));
      $('rdClose').addEventListener('click', closeBrowseView);
      $('rdSave').addEventListener('click', save);
      $('rdDiscard').addEventListener('click', () => {
        if (!confirm('Discard the changes you have not saved?')) return;
        take(serverState);
        conditionError = null;
        notice('');
        drawAll();
        askPreview(0);
      });
      $('rdDialog').addEventListener('click', (e) => { if (e.target === $('rdDialog')) closeDialog(); });
      document.addEventListener('keydown', (e) => {
        // The viewer lies over the dialog: its own Escape comes first.
        if (e.key !== 'Escape' || $('rdDialog').hidden || document.getElementById('mediaPreviewModal').style.display === 'flex') return;
        e.stopPropagation();
        closeDialog();
      }, true);
      window.addEventListener('beforeunload', (e) => { if (saved !== null && dirty()) e.preventDefault(); });
    } });
})();
