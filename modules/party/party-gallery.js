/* Watch together in the AtriHord main view (media.html): the party.js adapter that shows the room's item
 * in the preview, and what browsing means while in a room. The panel, invite link and toasts are
 * js/party-ui.js; the server is the authority (party.js). Loaded after media.js, whose openMediaPreview /
 * closeMediaPreview / showContextMenu call the hooks of globalThis.PartyGallery.
 *
 *   - Browsing stays local. Opening an item (tile, arrows, swipe) with "play now" allowed shows it to
 *     the room, unless "Browse privately" is on; otherwise it opens only here, with a way back.
 *   - "following": this client's viewer shows what the room has on. Closing the viewer or opening
 *     something privately stops that until "Back to the room".
 *   - A picture has no clock: it changes only when the room's item does.
 */
(function () {
  "use strict";
  if (!window.AtriParty || !window.AtriPartyUI) return;      // media.js then behaves as without rooms

  const PLAYABLE = { image: true, video: true, audio: true };

  let following = true;
  let privately = false;          // may "play now", but is looking around without showing it
  let roomMedia = null;           // the <video>/<audio> of the room view
  let lastList = [];              // the list the last opened item came from: arrows go on in it
  let showSeq = 0;
  let closingForRoom = false;
  let toldAt = 0;

  const modal = document.getElementById('mediaPreviewModal');
  const viewerOpen = () => modal.style.display === 'flex';
  const roomView = () => viewerOpen() && !!currentPreviewParty;
  const rootOf = (f) => f.root || currentMediaRoot || '';
  const itemOf = (f) => ({ root: rootOf(f), path: f.path });
  const isEntry = (entry, f) => !!entry && entry.path === f.path && (!rootOf(f) || rootOf(f) === entry.root);

  // ------------------------------------------------------------------------------------ the adapter
  const adapter = {
    async load(entry, o) {
      if (!following) { paint(); return; }
      await show(entry, o.url);
    },
    element: () => (currentPreviewParty && roomMedia ? roomMedia : null),
    clear() {
      roomMedia = null;
      if (!roomView()) return;
      closingForRoom = true;
      try { closeMediaPreview(); } finally { closingForRoom = false; }
    },
    // player.js says what the viewer did with its controls (`playerintent`; next-shell.js for the space
    // bar): the element's own events cannot tell that from what the sync did.
    onLocalAction(report) {
      const onIntent = (e) => {
        const el = e.target;
        const d = e.detail || {};
        if (el !== roomMedia) return;
        if (d.type !== 'scrub' && !ui.can('control') && Date.now() - toldAt > 5000) {
          toldAt = Date.now();
          showMediaToast('In this room only the host decides what plays.');
        }
        report({ type: d.type, pos: d.pos === undefined ? el.currentTime : d.pos, user: true });
      };
      // Capture: the event does not bubble.
      window.addEventListener('playerintent', onIntent, true);
      return () => window.removeEventListener('playerintent', onIntent, true);
    },
  };

  /* The room's item in the preview. With its path this is the ordinary library item; without (a folder
   * this viewer cannot see) only the room's file URL is there to show. Runs while joining too, before
   * ui.active is set: the party's token says whether we are still in the same room. */
  async function show(entry, url) {
    const seq = ++showSeq;
    const token = ui.party.token;
    let file = null;
    let list = null;
    if (entry.path) {
      const same = (x) => x.path === entry.path && (!rootOf(x) || rootOf(x) === entry.root);
      file = lastList.find(same) || null;
      if (file) {
        list = lastList;
      } else {
        const found = await resolveFileEntry(entry.path, entry.root).catch(() => null);
        if (found) { file = found.file; list = found.list; }
      }
    }
    if (seq !== showSeq || ui.party.token !== token || !following) return;
    // A folder listing's entries carry no root, and the room's may not be the folder on screen.
    for (const x of list || []) if (!x.root) x.root = entry.root;
    let view;
    if (file) {
      view = Object.assign({}, file, { root: file.root || entry.root, party: entry.entry_id });
    } else {
      view = { name: entry.title, path: 'party:' + entry.entry_id, root: 'party', type: entry.kind, url,
        party: entry.entry_id, partyHidden: true, rotate: entry.rotate || 0,
        cover: url.replace('/file?', '/cover?') + '&s=600' };
      list = [view];
    }
    if (currentPreviewParty !== entry.entry_id) roomMedia = null;
    openMediaPreview(view, list, { push: !viewerOpen() });
    paint();
  }

  /* Show what the room has on again; party.js loads it and catches up with its clock. */
  function follow() {
    following = true;
    ui.party.reload();
    paint();
  }

  // ------------------------------------------------------------------------------------ hooks for media.js
  const hooks = {
    get ui() { return ui; },
    /* The user opens `f`. True: the room shows it (to everybody), media.js has nothing to do. */
    takeOpen(f, list) {
      if (!ui.active) return false;
      lastList = list || [];
      if (PLAYABLE[f.type]) {
        if (isEntry(ui.room && ui.room.now, f)) { follow(); return true; }
        if (ui.can('play_now') && !privately) {
          following = true;
          ui.playNow(itemOf(f));
          return true;
        }
      }
      following = false;
      return false;
    },
    /* The preview is about to show `f`. */
    onShown(f) {
      if (!f.party) {
        roomMedia = null;
        if (ui.active) following = false;
      }
      setTimeout(paint, 0);
    },
    element(el) { roomMedia = el; },
    onClose() {
      roomMedia = null;
      if (ui.active && !closingForRoom) following = false;
      paint();
    },
    menuItems(menu, item) {
      if (!ui.active || !PLAYABLE[item.type]) return;
      for (const action of ui.actions(itemOf(item))) {
        addContextMenuItem(menu, action.id === 'play_now' ? 'Show in room now' : 'Add to room queue', () => {
          hideContextMenu();
          if (action.id === 'play_now') following = true;
          action.run();
        });
      }
    },
    ready() { return ui.resume(); },
  };

  // ------------------------------------------------------------------------------------ the panel
  const ui = AtriPartyUI.create({
    unit: 'gallery',
    client: 'flat',
    adapter,
    labels: { start: 'Watch together' },
    toast: (text) => showMediaToast(text),
    // Under "Now playing" in the panel: the way back after closing the viewer or looking elsewhere.
    nowAction: () => (ui.active && ui.room && ui.room.now && !roomView()
      ? { label: 'Show it here', run: () => { ui.close(); follow(); } } : null),
    startWhat() {
      const f = viewerOpen() && !currentPreviewParty ? activePreviewList[currentPreviewIndex] : null;
      if (!f || !PLAYABLE[f.type]) return null;
      const media = document.querySelector('#mediaPreviewBody video, #mediaPreviewBody audio');
      return { item: itemOf(f), pos: media ? playbackPosition(media) : 0, playing: !!media && !media.paused };
    },
    onEnter() { paint(); },
    onExit() {
      showSeq += 1;
      following = true;
      privately = false;
      roomMedia = null;
      if (roomView()) {
        // A hidden item's URL was the room's; anything else stays on screen as the viewer's own.
        if (modal.classList.contains('party-hidden')) {
          closeMediaPreview();
        } else {
          currentPreviewParty = '';
          modal.classList.remove('party-view');
        }
      }
      paint();
    },
  });

  // ------------------------------------------------------------------------------------ own controls
  function button(label, onClick, pressed) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'party-bar-btn';
    b.textContent = label;
    if (pressed !== undefined) b.setAttribute('aria-pressed', String(pressed));
    b.addEventListener('click', (e) => { e.stopPropagation(); onClick(); });
    return b;
  }

  const bar = document.createElement('div');
  bar.className = 'party-bar';
  bar.hidden = true;
  modal.querySelector('.media-preview-content').appendChild(bar);

  let painted = '';
  function paint() {
    const room = ui.active ? ui.room : null;
    const now = room && room.now;
    const f = viewerOpen() ? activePreviewList[currentPreviewIndex] : null;
    bar.hidden = !(room && viewerOpen());
    if (bar.hidden) { painted = ''; return; }
    const inRoom = !!currentPreviewParty;
    const state = [inRoom, privately, !!now, room.queue.length > 0, ui.can('control'), ui.can('play_now'),
      ui.can('queue'), f && f.path].join('|');
    if (state === painted) return;          // a rebuild would take the focus off a button
    painted = state;
    const label = document.createElement('span');
    label.className = 'party-bar-label';
    label.textContent = inRoom ? 'Everyone in the room sees this' : 'Only you see this';
    const parts = [label];
    if (inRoom) {
      if (ui.can('control') && room.queue.length) parts.push(button('Next in queue', () => ui.party.next().catch(() => {})));
    } else if (f && PLAYABLE[f.type]) {
      if (ui.can('play_now')) {
        parts.push(button('Show in room now', () => { following = true; ui.playNow(itemOf(f)); }));
      }
      if (ui.can('queue')) parts.push(button('Add to room queue', () => ui.enqueue([itemOf(f)])));
    }
    if (!inRoom && now) parts.push(button('Back to the room', () => follow()));
    if (ui.can('play_now')) {
      parts.push(button('Browse privately', () => { privately = !privately; paint(); }, privately));
    }
    bar.replaceChildren(...parts);
  }

  ui.on('change', paint);
  ui.party.on('state', paint);

  const top = document.querySelector('.nx-top-actions');
  if (top) top.prepend(ui.button({ className: 'nx-party-top', label: '' }));
  const actions = modal.querySelector('.modal-header-actions');
  if (actions) actions.prepend(ui.button({ className: 'info-btn viewer-btn nx-party-viewer', label: '' }));

  globalThis.PartyGallery = hooks;
})();
