// Naming a face from the info panel (player.js renderAiSections): the name under a face opens a
// small editor below the circles. It saves a new name, or - when a person of that name exists -
// makes the face part of that person after showing both faces side by side. Admins only, and only
// on the library page: the share page does not load this file.
const FaceNamer = (() => {
  let open = null;          // { el, ai, face, input } - one editor at a time
  let people = null;        // promise of the named people, read when an editor first opens
  const LIST_MAX = 6;

  const canEdit = () => typeof viewerIsAdmin !== 'undefined' && !!viewerIsAdmin;
  const fold = (s) => s.trim().toLocaleLowerCase().normalize('NFD').replace(/\p{M}/gu, '');
  const files = (n) => `${n.toLocaleString('en-GB')} ${n === 1 ? 'file' : 'files'}`;

  function make(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    if (tag === 'button') n.type = 'button';
    return n;
  }

  function faceArt(faceId) {
    const art = make('span', 'media-info-circle-art');
    const img = make('img');
    img.alt = '';
    img.src = `/api/media/face/${faceId}/thumb?v=2`;
    img.addEventListener('error', () => { art.textContent = '\u{1F464}'; }, { once: true });
    art.appendChild(img);
    return art;
  }

  function loadPeople() {
    if (!people) {
      people = fetch('/api/media/people/names')
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
        .then((d) => d.items);
      people.catch(() => { people = null; });      // the next editor tries again
    }
    return people;
  }

  async function post(id, body) {
    try {
      const res = await fetch(`/api/media/people/${id}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      return res.ok;
    } catch (e) { return false; }
  }

  const show = (st) => st.el.scrollIntoView({ block: 'nearest' });

  const hasFocus = () => !!open && open.el.contains(document.activeElement);

  function close() {
    if (!open) return;
    const { el, face } = open;
    const back = hasFocus();
    open = null;
    el.remove();
    if (back) document.querySelector(`[data-face-name="${face.id}"]`)?.focus();
  }

  // The new state goes into the info data itself: the panel is redrawn from it, and every face of
  // this person in the file changes with it.
  function done(st, change) {
    for (const f of st.ai.faces) if (f.cluster_id === st.face.cluster_id && f !== st.face) Object.assign(f, change);
    Object.assign(st.face, change);
    people = null;
    if (typeof peopleChangedElsewhere === 'function') peopleChangedElsewhere();
    if (open === st) close();
    if (lastInfoData && lastInfoData.ai === st.ai) renderInfoPanel(lastInfoData);
    document.querySelector(`[data-face-name="${st.face.id}"]`)?.focus();
  }

  async function submit(st, action, failed) {
    if (st.busy) return;
    st.busy = true;
    st.el.querySelectorAll('button, input').forEach((n) => { n.disabled = true; });
    const change = await action();
    st.busy = false;
    if (change) { done(st, change); return; }
    st.el.querySelectorAll('button, input').forEach((n) => { n.disabled = false; });
    st.say(failed);
  }

  const saveName = (st, name) => submit(st,
    async () => (await post(st.face.cluster_id, { name })) && { name: name || null },
    'Could not save that name.');

  const merge = (st, person) => submit(st,
    async () => (await post(st.face.cluster_id, { merge_into: person.id })) && { cluster_id: person.id, name: person.name },
    'Could not merge those.');

  // Both faces side by side before a merge: it cannot be taken back.
  function askMerge(st, person, typed) {
    const box = make('div', 'face-name-ask');
    const pair = make('div', 'face-name-pair');
    pair.append(faceArt(st.face.id), make('span', 'face-name-arrow', '\u2192'), faceArt(person.face_id));
    const text = make('div', 'face-name-text', `Is this the same person as ${person.name} (${files(person.count)})? `
      + `All files of this face move to ${person.name}. This cannot be undone.`);
    const buttons = make('div', 'face-name-buttons');
    const yes = make('button', 'btn btn-primary', 'Same person');
    yes.addEventListener('click', () => merge(st, person));
    buttons.append(yes);
    // Only when the name was typed out: picked from the list, it was meant.
    if (typed && typed !== st.face.name) {
      const other = make('button', 'btn btn-quiet', 'Someone else');
      other.title = `Two people, both called ${typed}`;
      other.addEventListener('click', () => saveName(st, typed));
      buttons.append(other);
    }
    const back = make('button', 'btn btn-quiet', 'Back');
    back.addEventListener('click', () => { st.el.replaceChildren(...st.form); st.input.focus(); });
    buttons.append(back);
    st.status = make('div', 'face-name-status');
    st.status.setAttribute('role', 'status');
    box.append(pair, text, buttons, st.status);
    st.el.replaceChildren(box);
    back.focus({ preventScroll: true });     // not the merge: a second Enter must not do it
    show(st);
  }

  function edit(face, ai, after) {
    close();
    const st = { face, ai, busy: false, known: null };
    st.say = (text) => { st.status.textContent = text; };
    st.el = make('div', 'face-name-editor');
    st.el.addEventListener('click', (e) => e.stopPropagation());   // the preview closes on a click outside
    const row = make('form', 'face-name-row');
    st.input = make('input');
    st.input.type = 'text';
    st.input.maxLength = 120;
    st.input.autocomplete = 'off';
    st.input.placeholder = 'Who is this?';
    st.input.setAttribute('aria-label', 'Name of this person');
    st.input.value = face.name || '';
    const save = make('button', 'btn btn-primary', 'Save');
    save.type = 'submit';
    const cancel = make('button', 'btn btn-quiet', 'Cancel');
    cancel.addEventListener('click', close);
    row.append(st.input, save, cancel);
    const list = make('div', 'face-name-list');
    const status = make('div', 'face-name-status');
    status.setAttribute('role', 'status');
    st.status = status;
    st.form = [row, list, status];
    st.el.append(...st.form);

    const suggest = () => {
      const q = fold(st.input.value);
      const hits = !st.known || !q || st.input.value === face.name ? [] : st.known
        .map((p) => [fold(p.name).indexOf(q), p]).filter(([at]) => at >= 0)
        .sort((a, b) => (a[0] > 0) - (b[0] > 0) || b[1].count - a[1].count).slice(0, LIST_MAX);
      list.replaceChildren(...hits.map(([, p]) => {
        const b = make('button', 'face-name-hit');
        b.append(faceArt(p.face_id), make('span', 'face-name-hit-name', p.name), make('span', 'face-name-hit-count', files(p.count)));
        b.addEventListener('click', () => askMerge(st, p, null));
        return b;
      }));
      if (hits.length) show(st);
    };
    st.input.addEventListener('input', suggest);
    row.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (st.busy) return;
      const name = st.input.value.trim();
      if (name === (face.name || '')) { close(); return; }
      if (name) {
        // Saving waits for the list: without it a second person of the same name would appear unasked.
        st.busy = true;
        st.say('Checking the names\u2026');
        try { st.known = others(await loadPeople()); } catch (err) { st.known = null; }
        st.busy = false;
        if (open !== st) return;
        st.say('');
        if (!st.known) { st.say('Could not read the list of names.'); return; }
        const same = st.known.filter((p) => fold(p.name) === fold(name)).sort((a, b) => b.count - a.count)[0];
        if (same) { askMerge(st, same, name); return; }
      }
      saveName(st, name);
    });
    const others = (items) => items.filter((p) => p.id !== face.cluster_id);
    loadPeople().then((items) => { st.known = others(items); suggest(); }, () => {});

    open = st;
    after.insertAdjacentElement('afterend', st.el);
    st.input.focus({ preventScroll: true });
    st.input.select();
    show(st);
  }

  // The name under a face, as a button that opens the editor.
  function nameButton(face, ai, box) {
    const b = make('button', `face-name-btn${face.name ? '' : ' is-unnamed'}`, face.name || 'Add name');
    b.dataset.faceName = face.id;
    b.title = face.name ? `${face.name} - click to rename or merge` : 'Say who this is';
    b.addEventListener('click', (e) => { e.stopPropagation(); edit(face, ai, box); });
    return b;
  }

  // The panel is redrawn while it is open (an upscale finishing, say): the editor with what was
  // typed goes back in, as long as the same file is shown.
  function keep(ai, box) {
    if (!open) return;
    if (open.ai !== ai) { open = null; return; }
    box.insertAdjacentElement('afterend', open.el);
  }

  return { canEdit, nameButton, keep, hasFocus, close };
})();
