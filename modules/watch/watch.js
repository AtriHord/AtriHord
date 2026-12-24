/* The watch site (watch.html): movies and series.

   Owner, 2026-11-29: between the AtriHord main page and Jellyfin - AtriHord's
   look and controls, Jellyfin's poster- and backdrop-driven library layout.

   Data: /api/watch/library (watch_library.py's catalogue for this viewer:
   items, shows, movies, progress, continue). Hash router:
     #/                home: continue watching, next up, recently added, rows
     #/shows  #/movies the whole library as a poster grid
     #/show/<id>[/<season>]   a show: seasons, episodes, extras, its movies
     #/movie/<id>      a movie
     #/play/<item id>  playback in the media library's 2D player (player.js)
     #/room            the same player on what the watch-together room has on
     #/search?q=       titles
   Artwork comes from what lies next to the media (art.poster/backdrop/...);
   without it a frame of the video stands in (/api/media/thumbnail).

   Slots left for other parts of the watch site:
     - artwork, ratings, cast, plot, genres (metadata worker): the fields are
       in every show and movie already and are drawn when filled.
     - subtitle / audio track menus (tracks worker): window.WatchTracks, if it
       exists, is asked for control-bar buttons: WatchTracks.controls(video,
       item) -> [elements], passed to wrapWithCustomControls as its extras. */
'use strict';

(() => {
  const main = document.getElementById('waMain');
  const state = {
    lib: null,           // the /api/watch/library answer
    loading: null,
    playing: null,       // {item, video, timer}
  };

  // ------------------------------------------------------------ helpers --
  function h(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else if (key === 'style' && typeof value === 'object') Object.assign(node.style, value);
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
  const enc = encodeURIComponent;
  // The media library's address: empty (this host) unless the server says that the site has a host of its own.
  const MAIN = (window.AtriSites || {}).main || '';
  const fileUrl = (root, path) => `/api/media/file?root=${enc(root)}&path=${enc(path)}`;
  const thumbUrl = (it) => `/api/media/thumbnail?root=${enc(it.root)}&path=${enc(it.path)}`;
  const artUrl = (root, p) => (p ? fileUrl(root, p) : null);
  // One art slot of a show / movie / episode: what lies next to the media wins,
  // else the cached TMDb image (art.<slot>_url, from the metadata part).
  // The cached TMDb images are masters (up to 4K); the server sends a display size when asked (?w=).
  const DPR = Math.min(2, window.devicePixelRatio || 1);
  const ART_WIDTH = {
    poster: Math.round(400 * DPR),
    backdrop: Math.min(3840, Math.round(window.innerWidth * (window.devicePixelRatio || 1))),
    thumb: Math.round(640 * DPR),
  };
  const artOf = (o, slot) => {
    if (!o.art) return null;
    if (o.art[slot]) return artUrl(o.root, o.art[slot]);
    const u = o.art[slot + '_url'];
    return u ? (ART_WIDTH[slot] ? `${u}?w=${ART_WIDTH[slot]}` : u) : null;
  };

  async function api(method, url, body) {
    const res = await fetch(url, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (res.status === 401) { location.reload(); throw new Error('Signed out'); }
    if (!res.ok && res.status !== 202) throw new Error((data && data.error) || `HTTP ${res.status}`);
    return { status: res.status, data };
  }

  function toast(text, kind = 'ok') {
    const box = document.getElementById('waToast');
    box.textContent = text;
    box.className = `wa-toast is-${kind}`;
    box.hidden = false;
    clearTimeout(toast.t);
    toast.t = setTimeout(() => { box.hidden = true; }, 3500);
  }

  function fmtRuntime(sec) {
    if (!sec) return '';
    const m = Math.round(sec / 60);
    return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`;
  }
  const epCode = (it) => (it.season === 0 ? `Special ${it.episode}` : `S${it.season}:E${it.episode}${it.episode_end ? `–${it.episode_end}` : ''}`);
  const items = () => state.lib.items;
  const shows = () => state.lib.shows;

  function episodeTitle(it) {
    return it.title || `Episode ${it.episode}`;
  }
  function itemTitle(it) {
    if (it.kind === 'episode') return episodeTitle(it);
    return it.title || it.path.split('/').pop();
  }
  function progressOf(id) { return (state.lib.progress || {})[id] || null; }
  function fraction(id) {
    const p = progressOf(id);
    if (!p) return 0;
    if (p.done) return 1;
    return p.dur ? Math.min(1, p.pos / p.dur) : 0;
  }
  // The poster of a show: its own, else the first episode's own art, else none.
  function showPoster(s) {
    return artOf(s, 'poster');
  }
  function showBackdrop(s) {
    const own = artOf(s, 'backdrop');
    if (own) return own;
    const first = firstEpisode(s);
    return first ? thumbUrl(items()[first]) : null;
  }
  function moviePoster(m) {
    return artOf(m, 'poster');
  }
  function movieBackdrop(m) {
    return artOf(m, 'backdrop') || thumbUrl(m);
  }
  function firstEpisode(s) {
    const season = s.seasons.find((x) => x.season > 0) || s.seasons[0];
    return season ? season.items[0] : null;
  }
  // The episode to start a show with: the one in progress, else the one after
  // the last finished, else the first.
  function nextUpOf(s) {
    const order = s.seasons.filter((x) => x.season > 0).flatMap((x) => x.items);
    let latest = null;
    let at = -1;
    order.forEach((id, i) => {
      const p = progressOf(id);
      if (p && (!latest || (p.at || 0) > (latest.at || 0))) { latest = p; at = i; }
    });
    if (!latest) return order[0] || (s.seasons[0] && s.seasons[0].items[0]) || null;
    if (!latest.done) return order[at];
    return order[at + 1] || order[0];
  }

  // -------------------------------------------------------- the library --
  async function loadLibrary(force) {
    if (state.lib && !force) return state.lib;
    if (state.loading) return state.loading;
    state.loading = (async () => {
      for (let attempt = 0; ; attempt++) {
        const { status, data } = await api('GET', '/api/watch/library');
        if (status === 200) { state.lib = data; break; }
        const box = document.getElementById('waLoading');
        if (box) box.textContent = data && data.error ? `The library could not be read: ${data.error}` : 'Reading the folders for the first time…';
        await new Promise((r) => setTimeout(r, Math.min(4000, 800 + attempt * 400)));
      }
      document.getElementById('waSettingsLink').hidden = !state.lib.can_edit;
      state.loading = null;
      return state.lib;
    })();
    return state.loading;
  }

  // Waits for the catalogue to be rebuilt after a correction (the server
  // builds it in the background), then draws the page again.
  async function reloadAfterChange() {
    const before = state.lib ? state.lib.built : 0;
    for (let i = 0; i < 40; i++) {
      await new Promise((r) => setTimeout(r, 500));
      const { status, data } = await api('GET', '/api/watch/library');
      if (status === 200 && data.built !== before && !data.building) { state.lib = data; break; }
    }
    route();
  }

  // --------------------------------------------------------------- cards --
  // A poster card (2:3) for a show or movie. No poster: a title card over a
  // frame of the video, so the row still reads as a row of posters.
  function posterCard(kind, obj) {
    const href = kind === 'show' ? `#/show/${obj.id}` : `#/movie/${obj.id}`;
    const poster = kind === 'show' ? showPoster(obj) : moviePoster(obj);
    const frame = kind === 'show' ? showBackdrop(obj) : movieBackdrop(obj);
    const sub = kind === 'show'
      ? [obj.year, `${obj.episode_count} episode${obj.episode_count === 1 ? '' : 's'}`].filter(Boolean).join(' · ')
      : [obj.year, obj.collection].filter(Boolean).join(' · ');
    const art = h('div', { class: `wa-poster${poster ? '' : ' is-generated'}` },
      poster ? h('img', { src: poster, alt: '', loading: 'lazy' })
        : [frame ? h('img', { src: frame, alt: '', loading: 'lazy', class: 'wa-poster-frame' }) : null,
          h('span', { class: 'wa-poster-name', text: obj.title })],
      obj.rating ? h('span', { class: 'wa-rating', title: 'Rating' }, `★ ${Number(obj.rating).toFixed(1)}`) : null);
    if (kind === 'movie') {
      const f = fraction(obj.id);
      if (f > 0) art.append(h('span', { class: 'wa-progress' }, h('span', { style: { width: `${f * 100}%` } })));
      art.append(roomButton(obj));
    }
    return h('a', { class: 'wa-card', href, title: obj.title }, art,
      h('span', { class: 'wa-card-title', text: obj.title }),
      sub ? h('span', { class: 'wa-card-sub', text: sub }) : null);
  }

  // A landscape card (16:9) for an episode or a movie to continue.
  function wideCard(it, opts = {}) {
    const s = it.show_id ? shows()[it.show_id] : null;
    const f = fraction(it.id);
    const title = s ? s.title : itemTitle(it);
    const sub = s ? `${epCode(it)} · ${episodeTitle(it)}` : [it.year, it.collection].filter(Boolean).join(' · ');
    const img = artOf(it, 'thumb') || artOf(it, 'backdrop') || thumbUrl(it);
    return h('a', { class: 'wa-wide', href: `#/play/${it.id}`, title: `Play ${title}` },
      h('div', { class: 'wa-wide-art' },
        h('img', { src: img, alt: '', loading: 'lazy' }),
        (s && artOf(s, 'logo')) ? h('img', { class: 'wa-wide-logo', src: artOf(s, 'logo'), alt: '' }) : null,
        h('span', { class: 'wa-play-badge', 'aria-hidden': 'true' }),
        opts.next ? h('span', { class: 'wa-badge', text: 'Next up' }) : null,
        roomButton(it),
        f > 0 && f < 1 ? h('span', { class: 'wa-progress' }, h('span', { style: { width: `${f * 100}%` } })) : null),
      h('span', { class: 'wa-card-title', text: title }),
      h('span', { class: 'wa-card-sub', text: sub }));
  }

  function row(title, cards, link) {
    if (!cards.length) return null;
    const track = h('div', { class: 'wa-row-track' }, cards);
    const scroll = (dir) => track.scrollBy({ left: dir * track.clientWidth * 0.85, behavior: 'smooth' });
    return h('section', { class: 'wa-row' },
      h('div', { class: 'wa-row-head' },
        h('h2', { text: title }),
        link ? h('a', { class: 'wa-row-more', href: link, text: 'See all' }) : null,
        h('span', { class: 'wa-grow' }),
        h('button', { type: 'button', class: 'wa-icon-btn', 'aria-label': 'Scroll left', onclick: () => scroll(-1) }, icon('M15 5l-7 7 7 7')),
        h('button', { type: 'button', class: 'wa-icon-btn', 'aria-label': 'Scroll right', onclick: () => scroll(1) }, icon('M9 5l7 7-7 7'))),
      track);
  }
  function svgPath(d) {
    const p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    p.setAttribute('d', d);
    return p;
  }
  // h() makes HTML elements; an <svg> needs its own namespace to draw.
  function icon(d) {
    const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    s.setAttribute('viewBox', '0 0 24 24');
    s.setAttribute('aria-hidden', 'true');
    s.append(svgPath(d));
    return s;
  }

  // ---------------------------------------------------------------- pages --
  function emptyLibrary() {
    return h('div', { class: 'wa-empty' },
      h('h1', { text: 'No movies or series yet' }),
      state.lib.can_edit
        ? h('p', {}, 'Choose the folders that hold them in ', h('a', { href: `${MAIN}/media.html#settings/watch`, text: 'Settings › Watch' }), '.')
        : h('p', { text: 'An administrator has not chosen any folders for this library yet.' }));
  }

  // ---- hero (home carousel slide and show/movie header share one layout) ----
  // Key art almost uncropped on the right, faded into the page on the left and
  // bottom; logo, facts and the Play button on the left; plot and cast below.
  const langName = (code) => {
    try { return new Intl.DisplayNames(['en'], { type: 'language' }).of(code); } catch (e) { return code; }
  };
  function languageLine(obj) {
    const l = obj.languages || {};
    if (!l.original) return null;
    const spoken = (l.spoken || []).filter((c) => c !== l.original).map(langName);
    return h('p', { class: 'wa-langs' },
      h('span', { class: 'wa-langs-k', text: 'Original audio' }), ` ${langName(l.original)}`,
      spoken.length ? [h('span', { class: 'wa-langs-k', text: '  Also' }), ` ${spoken.join(', ')}`] : null);
  }

  function heroFacts(obj, kind) {
    const play = kind === 'show' ? nextUpOf(obj) : obj.id;
    const p = play ? progressOf(play) : null;
    const resume = p && !p.done && p.pos > 15;
    const pitem = play ? items()[play] : null;
    return { play, resume, pitem };
  }

  function heroBackdrop(obj, kind, cls) {
    const real = artOf(obj, 'backdrop');
    const back = real || (kind === 'show' ? showBackdrop(obj) : movieBackdrop(obj));
    return { back, real: !!real, img: back ? h('img', { class: cls, src: back, alt: '' }) : null };
  }

  function heroSlide(obj, kind) {
    const { play, resume, pitem } = heroFacts(obj, kind);
    const bd = heroBackdrop(obj, kind, 'wa-hero-img');
    return h('section', { class: `wa-hero${bd.real ? '' : ' is-frame'}` },
      bd.img,
      h('div', { class: 'wa-hero-shade' }),
      h('div', { class: 'wa-hero-body' },
        h('div', { class: 'wa-hero-kicker', text: kind === 'show' ? 'Series' : 'Movie' }),
        titleOrLogo(obj, 'wa-hero-title'),
        h('div', { class: 'wa-meta' }, metaBits(obj, kind)),
        h('div', { class: 'wa-actions' },
          play ? h('a', { class: 'wa-btn wa-btn-primary', href: `#/play/${play}` }, icon('M8 5v14l11-7z'),
            resume ? 'Resume' : 'Play',
            kind === 'show' && pitem ? h('span', { class: 'wa-btn-sub', text: epCode(pitem) }) : null) : null,
          h('a', { class: 'wa-btn', href: kind === 'show' ? `#/show/${obj.id}` : `#/movie/${obj.id}`, text: 'More' })),
        obj.plot ? h('p', { class: 'wa-hero-plot', text: obj.plot }) : null));
  }

  // Several featured titles, one at a time: arrows, dots, advancing by itself.
  function heroCarousel(entries) {
    const slides = entries.map((e) => heroSlide(e.obj, e.kind));
    if (slides.length < 2) return slides[0];
    let cur = 0;
    const dots = slides.map((_, i) => h('button', { type: 'button', class: 'wa-hero-dot', 'aria-label': `Title ${i + 1}`, onclick: () => go(i, true) }));
    const box = h('div', { class: 'wa-hero-carousel' }, slides,
      h('button', { type: 'button', class: 'wa-hero-arrow is-prev', 'aria-label': 'Previous', onclick: () => go(cur - 1, true) }, icon('M15 5l-7 7 7 7')),
      h('button', { type: 'button', class: 'wa-hero-arrow is-next', 'aria-label': 'Next', onclick: () => go(cur + 1, true) }, icon('M9 5l7 7-7 7')),
      h('div', { class: 'wa-hero-dots' }, dots));
    let timer = null;
    function go(i, manual) {
      cur = (i + slides.length) % slides.length;
      slides.forEach((s, k) => s.classList.toggle('is-on', k === cur));
      dots.forEach((d, k) => d.classList.toggle('is-on', k === cur));
      if (manual) arm();
    }
    function arm() {
      clearInterval(timer);
      timer = setInterval(() => {
        if (!box.isConnected) { clearInterval(timer); return; }
        if (!document.hidden && !box.matches(':hover')) go(cur + 1);
      }, 9000);
    }
    go(0);
    arm();
    return box;
  }

  // The clear logo (TMDb, transparent PNG) in place of the title text when there
  // is one; the title stays in the page for screen readers.
  function titleOrLogo(obj, cls) {
    const logo = artOf(obj, 'logo');
    if (!logo) return h('h1', { class: cls, text: obj.title });
    return h('h1', { class: `${cls} wa-has-logo`, 'aria-label': obj.title },
      h('img', { class: 'wa-title-logo', src: logo, alt: obj.title }));
  }

  function metaBits(obj, kind) {
    const bits = [];
    if (obj.year) bits.push(h('span', { text: obj.year }));
    if (kind === 'show') {
      const n = obj.seasons.filter((x) => x.season > 0).length;
      bits.push(h('span', { text: `${n} season${n === 1 ? '' : 's'}` }));
      bits.push(h('span', { text: `${obj.episode_count} episodes` }));
    } else if (obj.collection) bits.push(h('span', { text: obj.collection }));
    const rt = obj.ratings;
    if (rt && (rt.imdb || rt.tmdb)) {
      if (rt.imdb) bits.push(h('span', { class: 'wa-meta-rating', title: rt.imdb_votes ? `${rt.imdb_votes.toLocaleString('en-GB')} votes` : null, text: `IMDb ${Number(rt.imdb).toFixed(1)}` }));
      if (rt.tmdb) bits.push(h('span', { class: 'wa-meta-rating', text: `TMDb ${Number(rt.tmdb).toFixed(1)}` }));
    } else if (obj.rating) bits.push(h('span', { class: 'wa-meta-rating', text: `★ ${Number(obj.rating).toFixed(1)}` }));
    if (obj.genres && obj.genres.length) bits.push(h('span', { text: obj.genres.slice(0, 3).join(', ') }));
    return bits;
  }

  // Titles for the home hero: where the viewer is (continue watching), then the newest;
  // those with real key art first.
  function featured(newest, cont) {
    const out = [], seen = new Set();
    const add = (kind, obj) => { if (obj && !seen.has(obj.id)) { seen.add(obj.id); out.push({ kind, obj }); } };
    for (const c of cont) {
      const s = c.it.show_id ? shows()[c.it.show_id] : null;
      add(s ? 'show' : 'movie', s || c.it);
    }
    for (const n of newest) add(n.kind, n.obj);
    const withArt = out.filter((e) => artOf(e.obj, 'backdrop'));
    return (withArt.length >= 2 ? withArt : out).slice(0, 6);
  }

  // The bottom edge of the window never cuts a row's pictures to a sliver: the hero's
  // height is nudged (to the nearer side) so that every row of Home either shows at
  // least 60% of its pictures or starts below the edge. Measured, because the rows
  // differ (wide cards, posters) and the hero can be taller than its CSS height.
  function fitHomeHero() {
    const hero = main.querySelector(':scope > .wa-hero-carousel, :scope > .wa-hero');
    const rowsBox = main.querySelector(':scope > .wa-rows');
    if (!hero || !rowsBox) return;
    const slides = hero.matches('.wa-hero') ? [hero] : [...hero.querySelectorAll('.wa-hero')];
    const set = (px) => slides.forEach((s) => { s.style.minHeight = px == null ? '' : `${Math.round(px)}px`; });
    set(null);
    const view = main.clientHeight;
    if (view < 200) return;
    const natural = hero.offsetHeight;
    const base = hero.getBoundingClientRect().bottom;
    const fold = view - natural;                         // the window's edge, counted from the hero's end
    let zone = null;
    for (const r of rowsBox.querySelectorAll('.wa-row')) {
      const art = r.querySelector('.wa-wide-art, .wa-poster');
      if (!art) continue;
      const a = art.getBoundingClientRect();
      const from = r.getBoundingClientRect().top - base, to = a.top - base + a.height * 0.6;
      if (fold > from + 1 && fold < to) { zone = { from, to }; break; }
    }
    if (!zone) return;
    const grow = view - zone.from, shrink = view - zone.to;      // hide the row / show 60% of it
    const floor = Math.max(300, view * 0.4);
    if (shrink >= floor && natural - shrink < grow - natural) {
      set(shrink);
      if (hero.offsetHeight <= shrink + 1) return;               // else its content holds it taller
    }
    set(grow);
  }
  new ResizeObserver(() => fitHomeHero()).observe(main);
  main.addEventListener('load', (e) => { if (e.target.matches && e.target.matches('.wa-title-logo')) fitHomeHero(); }, true);

  function renderHome() {
    requestAnimationFrame(fitHomeHero);
    const lib = state.lib;
    const showList = Object.values(lib.shows);
    const movieList = lib.movies.map((id) => lib.items[id]).filter((m) => !m.show_id);
    if (!showList.length && !movieList.length) return [emptyLibrary()];
    // The hero: what was added last (a show by its newest episode).
    const newest = [...showList.map((s) => ({ kind: 'show', obj: s, at: s.added })),
      ...movieList.map((m) => ({ kind: 'movie', obj: m, at: m.added }))].sort((a, b) => b.at - a.at);
    const cont = (lib.continue || []).map((c) => ({ it: lib.items[c.id], next: c.next })).filter((c) => c.it);
    const recentEps = Object.values(lib.items).filter((it) => it.kind === 'episode')
      .sort((a, b) => b.added - a.added).slice(0, 16);
    const collections = {};
    for (const m of movieList) if (m.collection) (collections[m.collection] = collections[m.collection] || []).push(m);
    return [
      heroCarousel(featured(newest, cont)),
      h('div', { class: 'wa-rows' },
        row('Continue watching', cont.map((c) => wideCard(c.it, { next: c.next }))),
        row('Recently added', newest.slice(0, 20).map((n) => posterCard(n.kind, n.obj))),
        row('Latest episodes', recentEps.map((it) => wideCard(it))),
        row('Shows', showList.sort((a, b) => a.title.localeCompare(b.title)).map((s) => posterCard('show', s)), '#/shows'),
        row('Movies', movieList.sort((a, b) => a.title.localeCompare(b.title)).map((m) => posterCard('movie', m)), '#/movies'),
        Object.keys(collections).sort().map((c) => (collections[c].length > 1
          ? row(c, collections[c].map((m) => posterCard('movie', m))) : null))),
    ];
  }

  function renderGrid(kind, query) {
    const lib = state.lib;
    const q = (query || '').trim().toLowerCase();
    let cards = [];
    if (kind !== 'movies') {
      cards.push(...Object.values(lib.shows).filter((s) => !q || s.title.toLowerCase().includes(q))
        .sort((a, b) => a.title.localeCompare(b.title)).map((s) => ({ t: s.title, c: posterCard('show', s) })));
    }
    if (kind !== 'shows') {
      cards.push(...lib.movies.map((id) => lib.items[id])
        .filter((m) => (kind === 'search' || !m.show_id) && (!q || (m.title || '').toLowerCase().includes(q)))
        .map((m) => ({ t: m.title || '', c: posterCard('movie', m) })));
    }
    if (kind === 'search' && q) {
      // Episodes by their title too.
      const eps = Object.values(lib.items).filter((it) => it.kind === 'episode' && it.title && it.title.toLowerCase().includes(q));
      cards = cards.sort((a, b) => a.t.localeCompare(b.t));
      return [h('div', { class: 'wa-page' },
        h('h1', { class: 'wa-page-title', text: `Results for “${query}”` }),
        cards.length ? h('div', { class: 'wa-grid' }, cards.map((x) => x.c)) : h('p', { class: 'wa-help', text: 'No show or movie has that in its title.' }),
        eps.length ? h('h2', { class: 'wa-section-title', text: 'Episodes' }) : null,
        eps.length ? h('div', { class: 'wa-grid wa-grid-wide' }, eps.map((it) => wideCard(it))) : null)];
    }
    if (kind === 'movies') cards.sort((a, b) => a.t.localeCompare(b.t));
    const title = { shows: 'Shows', movies: 'Movies' }[kind];
    return [h('div', { class: 'wa-page' },
      h('h1', { class: 'wa-page-title' }, title, h('span', { class: 'wa-count', text: cards.length })),
      cards.length ? h('div', { class: 'wa-grid' }, cards.map((x) => x.c)) : emptyLibrary())];
  }

  function detailHeader(obj, kind) {
    const bd = heroBackdrop(obj, kind, 'wa-detail-backdrop');
    const poster = kind === 'show' ? showPoster(obj) : moviePoster(obj);
    const { play, resume, pitem } = heroFacts(obj, kind);
    const fix = state.lib.can_edit ? h('button', {
      type: 'button', class: 'wa-btn wa-btn-ghost', title: 'Correct what was detected',
      onclick: () => (kind === 'show' ? openFixShow(obj) : openFixItem(obj)),
    }, icon('M4 20h4L19 9l-4-4L4 16zM14 6l4 4'), 'Fix') : null;
    return h('section', { class: `wa-detail-head${bd.real ? '' : ' is-frame'}` },
      bd.img,
      h('div', { class: 'wa-detail-shade' }),
      h('div', { class: 'wa-detail-body' },
        h('div', { class: `wa-poster wa-detail-poster${poster ? '' : ' is-generated'}` },
          poster ? h('img', { src: poster, alt: '' })
            : [bd.back ? h('img', { src: bd.back, alt: '', class: 'wa-poster-frame' }) : null, h('span', { class: 'wa-poster-name', text: obj.title })]),
        h('div', { class: 'wa-detail-info' },
          obj.show_id && shows()[obj.show_id] ? h('a', { class: 'wa-hero-kicker', href: `#/show/${obj.show_id}`, text: shows()[obj.show_id].title }) : null,
          titleOrLogo(obj, 'wa-detail-title'),
          h('div', { class: 'wa-meta' }, metaBits(obj, kind)),
          h('div', { class: 'wa-actions' },
            play ? h('a', { class: 'wa-btn wa-btn-primary', href: `#/play/${play}` }, icon('M8 5v14l11-7z'),
              resume ? 'Resume' : 'Play',
              kind === 'show' && pitem ? h('span', { class: 'wa-btn-sub', text: epCode(pitem) }) : null) : null,
            play && items()[play] ? roomButton(items()[play], 'wa-btn') : null,
            fix),
          obj.plot ? h('p', { class: 'wa-plot', text: obj.plot }) : null,
          languageLine(obj))),
      h('div', { class: 'wa-detail-foot' }, castStrip(obj)));
  }

  // Cast & crew: closed by default with a one-line teaser; click to open the row with
  // photos and character names, click again to close. Remembered in this browser.
  function castStrip(obj) {
    if (!obj.cast || !obj.cast.length) return null;
    const KEY = 'watchCastOpen';
    let open = false;
    try { open = localStorage.getItem(KEY) === '1'; } catch (e) { /* private mode: not remembered */ }
    const track = h('div', { class: 'wa-cast-track', id: 'waCastTrack', hidden: open ? null : true },
      obj.cast.slice(0, 30).map((c) => h('div', { class: 'wa-cast-card' },
        h('div', { class: 'wa-cast-photo' }, c.photo ? h('img', { src: c.photo, alt: '', loading: 'lazy' }) : h('span', { text: (c.name || '?').slice(0, 1) })),
        h('span', { class: 'wa-card-title', text: c.name }),
        c.role ? h('span', { class: 'wa-card-sub', text: c.voice ? `${c.role} (voice)` : c.role }) : null)));
    const toggle = h('button', { type: 'button', class: 'wa-cast-toggle', 'aria-expanded': String(open), 'aria-controls': 'waCastTrack' },
      h('span', { class: 'wa-cast-chev', 'aria-hidden': 'true', text: '▸' }),
      h('span', { class: 'wa-cast-label', text: 'Cast & crew' }),
      h('span', { class: 'wa-cast-teaser', text: obj.cast.slice(0, 3).map((c) => c.name).join(', ') }));
    toggle.addEventListener('click', () => {
      open = !open;
      track.hidden = !open;
      toggle.setAttribute('aria-expanded', String(open));
      try { localStorage.setItem(KEY, open ? '1' : '0'); } catch (e) { /* ignore */ }
    });
    return h('div', { class: 'wa-cast' }, toggle, track);
  }

  function episodeRow(it) {
    const f = fraction(it.id);
    const p = progressOf(it.id);
    const img = artOf(it, 'thumb') || thumbUrl(it);
    return h('div', { class: 'wa-ep' },
      h('a', { class: 'wa-ep-art', href: `#/play/${it.id}`, 'aria-label': `Play ${episodeTitle(it)}` },
        h('img', { src: img, alt: '', loading: 'lazy' }),
        h('span', { class: 'wa-play-badge', 'aria-hidden': 'true' }),
        f > 0 && f < 1 ? h('span', { class: 'wa-progress' }, h('span', { style: { width: `${f * 100}%` } })) : null,
        p && p.done ? h('span', { class: 'wa-watched', title: 'Watched' }, icon('M5 12.5l4.5 4.5L19 7.5')) : null),
      h('div', { class: 'wa-ep-body' },
        h('div', { class: 'wa-ep-head' },
          h('span', { class: 'wa-ep-num', text: it.episode_guessed ? `${it.episode}?` : it.episode, title: it.episode_guessed ? 'Number guessed from the file order' : null }),
          h('a', { class: 'wa-ep-title', href: `#/play/${it.id}`, text: episodeTitle(it) }),
          h('span', { class: 'wa-grow' }),
          p && p.dur ? h('span', { class: 'wa-card-sub', text: fmtRuntime(p.dur) }) : null,
          roomButton(it, 'wa-icon-btn'),
          state.lib.can_edit ? h('button', { type: 'button', class: 'wa-icon-btn', title: 'Fix this episode', 'aria-label': 'Fix this episode', onclick: () => openFixItem(it) }, icon('M4 20h4L19 9l-4-4L4 16zM14 6l4 4')) : null),
        it.plot ? h('p', { class: 'wa-ep-plot', text: it.plot }) : h('p', { class: 'wa-ep-file', text: it.path.split('/').pop() })));
  }

  function renderShow(id, seasonWanted) {
    const s = shows()[id];
    if (!s) return [notFound()];
    const seasons = s.seasons;
    const playing = nextUpOf(s);
    const defaultSeason = playing ? items()[playing].season : (seasons.find((x) => x.season > 0) || seasons[0] || {}).season;
    const cur = seasons.find((x) => String(x.season) === String(seasonWanted)) || seasons.find((x) => x.season === defaultSeason) || seasons[0];
    const extras = s.extras.map((i) => items()[i]).filter(Boolean);
    const movies = s.movies.map((i) => items()[i]).filter(Boolean);
    return [
      detailHeader(s, 'show'),
      h('div', { class: 'wa-page wa-page-detail' },
        h('div', { class: 'wa-season-tabs', role: 'tablist' }, seasons.map((x) => h('a', {
          class: 'wa-chip', role: 'tab', href: `#/show/${s.id}/${x.season}`, 'aria-selected': String(x === cur),
        }, x.title, h('span', { class: 'wa-chip-count', text: x.items.length })))),
        cur ? h('div', { class: 'wa-eps' }, cur.items.map((i) => episodeRow(items()[i]))) : null,
        movies.length ? row('Movies', movies.map((m) => posterCard('movie', m))) : null,
        extras.length ? row('Extras', extras.map((it) => extraCard(it))) : null),
    ];
  }

  function extraCard(it) {
    return h('a', { class: 'wa-wide wa-extra', href: `#/play/${it.id}`, title: it.path },
      h('div', { class: 'wa-wide-art' }, h('img', { src: thumbUrl(it), alt: '', loading: 'lazy' }),
        h('span', { class: 'wa-play-badge', 'aria-hidden': 'true' }),
        h('span', { class: 'wa-badge', text: it.extra_type || 'extra' }),
        roomButton(it)),
      h('span', { class: 'wa-card-title', text: it.title }),
      h('span', { class: 'wa-card-sub', text: it.season != null ? `Season ${it.season}` : '' }));
  }

  function renderMovie(id) {
    const m = items()[id];
    if (!m || m.kind !== 'movie') return [notFound()];
    const extras = Object.values(items()).filter((it) => it.kind === 'extra' && it.movie_id === m.id);
    const siblings = m.collection
      ? state.lib.movies.map((i) => items()[i]).filter((x) => x.collection === m.collection && x.id !== m.id) : [];
    return [
      detailHeader(m, 'movie'),
      h('div', { class: 'wa-page wa-page-detail' },
        h('p', { class: 'wa-ep-file', text: m.path }),
        extras.length ? row('Extras', extras.map((it) => extraCard(it))) : null,
        siblings.length ? row(`More in ${m.collection}`, siblings.map((x) => posterCard('movie', x))) : null),
    ];
  }

  function notFound() {
    return h('div', { class: 'wa-empty' }, h('h1', { text: 'Not in the library' }),
      h('p', {}, 'It may have been moved or corrected since. ', h('a', { href: '#/', text: 'Back to Home' })));
  }

  // ------------------------------------------------------------ playback --
  function closePlayer() {
    const pl = state.playing;
    if (pl) {
      saveProgress(true);
      clearInterval(pl.timer);
      if (typeof teardownMediaIn === 'function') teardownMediaIn(document.getElementById('waPlayerStage'));
      state.playing = null;
      if (pl.room) mediaKeys(null);
    }
    document.getElementById('waPlayerStage').replaceChildren();
    document.getElementById('waPlayer').hidden = true;
    document.body.classList.remove('wa-playing');
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  }

  function saveProgress(final) {
    const pl = state.playing;
    if (!pl || !pl.video || !pl.item) return;     // a room item outside this library has no progress
    const v = pl.video;
    if (!v.duration || !isFinite(v.duration) || v.currentTime < 1) return;
    const body = { id: pl.item.id, pos: v.currentTime, dur: v.duration };
    if (v.ended) body.done = true;
    const rec = { pos: body.pos, dur: body.dur, at: Date.now() / 1000, done: v.ended || v.currentTime >= 0.92 * v.duration };
    state.lib.progress = Object.assign({}, state.lib.progress, { [pl.item.id]: rec });
    if (final && navigator.sendBeacon) {
      navigator.sendBeacon('/api/watch/progress', new Blob([JSON.stringify(body)], { type: 'application/json' }));
    } else {
      api('POST', '/api/watch/progress', body).catch(() => {});
    }
  }

  // Where the player's info comes from (player.js leaves infoRequestUrl to the
  // page; media.js sets it on the media page). Smooth motion reads the frame
  // rate from it - without it, every video here said "the frame rate of this
  // video is unknown" and played the original.
  infoRequestUrl = (f) => `/api/media/info?path=${enc(f.path)}&root=${enc(f.root || '')}`;

  function nextOf(it) {
    const s = it.show_id ? shows()[it.show_id] : null;
    if (!s || it.kind !== 'episode') return null;
    const order = s.seasons.filter((x) => x.season > 0).flatMap((x) => x.items);
    const k = order.indexOf(it.id);
    return k >= 0 && k + 1 < order.length ? order[k + 1] : null;
  }

  function play(id) {
    const it = items()[id];
    if (!it) { main.replaceChildren(notFound()); return; }
    if (state.playing && !state.playing.room && state.playing.item.id === id) return;
    closePlayer();
    setPlayerTitle(it);
    const nextId = nextOf(it);

    const video = document.createElement('video');
    video.className = 'wa-video';
    video.preload = 'auto';
    video.playsInline = true;
    const p = progressOf(id);
    const startAt = p && !p.done && p.pos > 15 ? p.pos - 3 : 0;
    video.addEventListener('ended', () => {
      saveProgress();
      if (nextId) setTimeout(() => { if (state.playing && state.playing.video === video) location.replace(`#/play/${nextId}`); }, 1500);
    });
    video.addEventListener('pause', () => saveProgress());
    // The media library's own player, as media.js builds it: the file or a
    // Smooth motion stream (js/player-video.js, modules/interp) with its settings menu (⚙: Smooth
    // motion, bandwidth, display rate, speed, stats), then the audio and
    // subtitle menus (js/tracks.js). Played once (no loop), from where the
    // viewer left off.
    const f = { root: it.root, path: it.path, url: fileUrl(it.root, it.path), type: 'video', name: it.path.split('/').pop() };
    const smooth = typeof playPreviewVideo === 'function';
    if (smooth) {
      playPreviewVideo(video, f, { at: startAt, loop: false });
    } else {
      video.src = startAt ? `${f.url}#t=${startAt.toFixed(2)}` : f.url;
    }
    video.loop = false;
    const extras = smooth && typeof playerSettingsExtras === 'function' ? playerSettingsExtras(video) : [];
    // Right click: Stats for nerds, as on the media page.
    if (typeof toggleVideoStats === 'function') {
      video.addEventListener('contextmenu', (e) => { e.preventDefault(); toggleVideoStats(video); });
    }
    const wrap = wrapWithCustomControls(video, { extras });
    wrap.classList.add('wa-player-wrap');
    wrap.appendChild(skipButton(it, video, nextId));
    showStage(wrap);
    if (!smooth) startPlayback(video);
    attachTracks(video, f, it);
    state.playing = { item: it, video, timer: progressTimer(video) };
  }

  function setPlayerTitle(it, fallback) {
    const s = it && it.show_id ? shows()[it.show_id] : null;
    document.getElementById('waPlayerTitle').textContent = it ? (s ? s.title : itemTitle(it)) : fallback || '';
    document.getElementById('waPlayerSub').textContent = !it ? '' : s
      ? (it.kind === 'episode' ? `${epCode(it)} · ${episodeTitle(it)}` : itemTitle(it))
      : [it.year, it.collection].filter(Boolean).join(' · ');
  }
  function showStage(node) {
    document.getElementById('waPlayerStage').replaceChildren(node);
    document.getElementById('waPlayer').hidden = false;
    document.body.classList.add('wa-playing');
  }
  function attachTracks(video, f, it) {
    try {
      if (typeof attachPreviewTracks === 'function') attachPreviewTracks(video, f);
      else if (it && window.WatchTracks && typeof window.WatchTracks.controls === 'function') window.WatchTracks.controls(video, it);
    } catch (e) { console.warn('watch: track menus failed', e); }
  }
  const progressTimer = (video) => setInterval(() => { if (!video.paused) saveProgress(); }, 10000);

  // Skip intro / Skip outro: bottom right above the control bar, shown only
  // while a detected (or corrected) intro or outro plays. Times come from
  // /api/watch/skip (watch_skip.py: the season's repeating songs); a season
  // still being analysed is asked again later.
  function skipButton(it, video, nextId, inRoom) {
    const btn = h('button', { type: 'button', class: 'wa-skip', hidden: true });
    let spans = null;
    let mode = '';
    let tries = 0;
    const inside = (s, t) => Array.isArray(s) && t >= s[0] && t < s[1] - 0.5;
    const update = () => {
      const t = playbackPosition(video);
      const m = spans && inside(spans.intro, t) ? 'intro' : spans && inside(spans.outro, t) ? 'outro' : '';
      if (m === mode) return;
      mode = m;
      btn.hidden = !m;
      btn.textContent = m === 'intro' ? 'Skip intro' : 'Skip outro';
      btn.title = m === 'intro' ? 'Jump to where the intro ends'
        : (nextId && !inRoom ? 'Go to the next episode' : 'Jump to where the outro ends');
    };
    const load = async () => {
      try {
        const { data } = await api('GET', `/api/watch/skip?id=${enc(it.id)}`);
        if (!video.isConnected) return;
        spans = data;
        update();
        if (data.state === 'pending' && tries++ < 20) setTimeout(load, 30000);
      } catch (e) { /* no skip button then */ }
    };
    video.addEventListener('timeupdate', update);
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const dur = playbackDuration(video);
      if (inRoom) skipInRoom(mode, spans, dur);          // for everyone: a room command
      else if (mode === 'intro') seekPlayback(video, spans.intro[1]);
      else if (mode === 'outro' && nextId) {
        if (isFinite(dur)) {
          api('POST', '/api/watch/progress', { id: it.id, pos: dur, dur, done: true }).catch(() => {});
          state.lib.progress = Object.assign({}, state.lib.progress, { [it.id]: { pos: dur, dur, at: Date.now() / 1000, done: true } });
        }
        location.replace(`#/play/${nextId}`);
      } else if (mode === 'outro') {
        seekPlayback(video, isFinite(dur) ? Math.min(spans.outro[1], dur - 0.25) : spans.outro[1]);
      }
      btn.hidden = true;
      mode = '';
    });
    load();
    return btn;
  }

  function leavePlayer() {
    // Back to where playback was opened from, or the item's own page.
    if (history.length > 1 && state.cameFrom) history.back();
    else {
      const it = state.playing && state.playing.item;
      if (inRoomView()) { location.hash = '#/'; return; }
      location.hash = it ? (it.show_id ? `#/show/${it.show_id}/${it.season ?? ''}` : (it.kind === 'movie' ? `#/movie/${it.id}` : '#/')) : '#/';
    }
  }
  document.getElementById('waPlayerBack').addEventListener('click', leavePlayer);
  // Escape leaves the player - unless a menu of the player is open (settings,
  // audio and subtitles): then it only closes that. Capture phase, so the menu
  // is still in the page when this looks for it.
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || document.fullscreenElement || document.getElementById('waFix').open) return;
    if (party && party.isOpen) { party.close(); e.stopPropagation(); return; }
    if (!state.playing && !inRoomView()) return;
    const menu = document.querySelector('#waPlayer .player-settings-menu, #waPlayer .tracks-menu');
    if (menu && !menu.hidden && menu.offsetParent !== null) return;
    leavePlayer();
  }, true);
  window.addEventListener('pagehide', () => saveProgress(true));

  // ------------------------------------------------- manual corrections --
  const fixDlg = document.getElementById('waFix');
  let fixTarget = null;

  function field(label, control, help) {
    return h('label', { class: 'wa-field' }, h('span', { class: 'wa-field-label', text: label }), control,
      help ? h('span', { class: 'wa-help', text: help }) : null);
  }
  function select(name, options, value) {
    return h('select', { name }, options.map(([v, t]) => h('option', { value: v, selected: v === value ? true : null, text: t })));
  }
  function folderOf(path) { return path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : ''; }

  function openFix(title, root, path, fieldsEl) {
    fixTarget = { root, path };
    document.getElementById('waFixTitle').textContent = title;
    document.getElementById('waFixPath').textContent = `${(state.lib.root_names || {})[root] || root}: ${path || '(the whole library)'}`;
    document.getElementById('waFixFields').replaceChildren(fieldsEl);
    document.getElementById('waFixError').hidden = true;
    fixDlg.showModal();
  }

  function showOptions(exceptId, none = '— as detected —') {
    return [['', none], ...Object.values(shows()).filter((s) => s.id !== exceptId)
      .sort((a, b) => a.title.localeCompare(b.title)).map((s) => [s.id, s.title])];
  }

  function openFixShow(s) {
    const folder = s.folder;   // loose files grouped by name: the folder they lie in
    openFix(`Fix “${s.title}”`, s.root, folder, h('div', { class: 'wa-fields' },
      field('This folder is', select('kind', [['auto', 'Detected automatically'], ['series', 'A series'], ['movie', 'Movies (every video in it)'], ['ignore', 'Ignored']], 'auto'),
        '“A series” also splits a subfolder off as a show of its own.'),
      field('Title', h('input', { name: 'title', type: 'text', value: s.title, placeholder: s.title })),
      field('Merge into', select('show', showOptions(s.id, '— no, keep it a show of its own —'), ''), 'Its episodes join that show; the season numbers stay as detected unless set below.'),
      field('Season of everything in it', h('input', { name: 'season', type: 'number', min: 0, max: 999, placeholder: 'as detected' }))));
    fixTarget.original = { title: s.title };
    document.getElementById('waFixFields').append(metaFix(s.id, 'tv', s));
  }

  function openFixItem(it) {
    const kindNow = it.kind === 'extra' ? 'auto' : it.kind;
    const fields = h('div', { class: 'wa-fields' },
      field('This file is', select('kind', [['auto', `Detected automatically (${it.kind})`], ['movie', 'A movie'], ['series', 'An episode'], ['ignore', 'Ignored']], 'auto')),
      field('Title', h('input', { name: 'title', type: 'text', value: it.title || '', placeholder: itemTitle(it) })),
      field('Belongs to show', select('show', showOptions(null), it.show_id && shows()[it.show_id] && it.kind === 'episode' ? '' : ''),
        it.show_id && shows()[it.show_id] ? `Now: ${shows()[it.show_id].title}` : 'Now: no show'),
      h('div', { class: 'wa-field-pair' },
        field('Season', h('input', { name: 'season', type: 'number', min: 0, max: 999, value: it.season ?? '', placeholder: '—' })),
        field('Episode', h('input', { name: 'episode', type: 'number', min: 0, max: 9999, value: it.episode ?? '', placeholder: '—' }))),
      h('p', { class: 'wa-help' }, 'Whole folder instead: ',
        h('button', { type: 'button', class: 'wa-link-btn', text: folderOf(it.path).split('/').pop() || 'library root',
          onclick: () => { fixDlg.close(); openFixFolder(it.root, folderOf(it.path)); } })));
    openFix(`Fix “${itemTitle(it)}”`, it.root, it.path, fields);
    fixTarget.original = { title: it.title || '', season: it.season, episode: it.episode, kind: kindNow };
    document.getElementById('waFixFields').append(skipFix(it));
    if (it.kind === 'movie') document.getElementById('waFixFields').append(metaFix(it.id, 'movie', it));
  }

  // Intro and outro times of a file (the skip button): what was detected, and
  // an admin's correction, kept through rescans. Acts at once, like the TMDb match.
  const clock = (s) => {
    if (s == null) return '';
    const t = Math.round(s * 10) / 10;
    return `${Math.floor(t / 60)}:${(t - Math.floor(t / 60) * 60).toFixed(1).padStart(4, '0')}`;
  };
  function parseClock(v) {
    v = String(v || '').trim();
    if (!v) return null;
    const m = v.match(/^(?:(\d+):)?(\d+(?:[.,]\d+)?)$/);
    if (!m) throw new Error(`“${v}” is not a time (m:ss or seconds)`);
    return (m[1] ? Number(m[1]) * 60 : 0) + Number(m[2].replace(',', '.'));
  }
  function skipFix(it) {
    const box = h('div', { class: 'wa-metafix' });
    const status = h('p', { class: 'wa-help', text: 'Loading the detected times…' });
    const err = h('p', { class: 'wa-error', hidden: true });
    const inputs = {};
    const row = (k, label) => {
      const a = h('input', { type: 'text', inputmode: 'decimal', placeholder: 'start', 'aria-label': `${label} start` });
      const b = h('input', { type: 'text', inputmode: 'decimal', placeholder: 'end', 'aria-label': `${label} end` });
      for (const x of [a, b]) x.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); save(); } });
      inputs[k] = [a, b];
      return h('div', { class: 'wa-skipfix-row' }, h('span', { class: 'wa-skipfix-label', text: label }), a, h('span', { text: 'to' }), b);
    };
    const reset = h('button', { type: 'button', class: 'wa-btn wa-btn-ghost', text: 'Back to detected', style: 'display: none',
      onclick: () => send({ intro: 'auto', outro: 'auto' }, 'Using the detected times again') });
    const fill = (d) => {
      for (const k of ['intro', 'outro']) {
        const v = d[k];
        inputs[k][0].value = v ? clock(v[0]) : '';
        inputs[k][1].value = v ? clock(v[1]) : '';
      }
      const how = { audio: 'found in the audio the season repeats', chapters: 'from the chapter names', manual: 'set by hand' };
      status.textContent = d.source ? `Now ${how[d.source] || d.source}. Empty = none.`
        : d.state === 'pending' ? 'Still being detected for this season. Empty = none.' : 'Nothing detected. Empty = none.';
      reset.style.display = d.source === 'manual' ? '' : 'none';
    };
    async function send(body, okText) {
      err.hidden = true;
      try {
        const { data } = await api('POST', '/api/watch/skip', { id: it.id, ...body });
        fill(data);
        toast(okText);
      } catch (e) { err.textContent = e.message; err.hidden = false; }
    }
    function save() {
      try {
        const body = {};
        for (const k of ['intro', 'outro']) {
          const [a, b] = inputs[k].map((x) => parseClock(x.value));
          if ((a == null) !== (b == null)) throw new Error(`The ${k} needs a start and an end, or neither`);
          body[k] = a == null ? null : [a, b];
        }
        send(body, 'Intro and outro saved');
      } catch (e) { err.textContent = e.message; err.hidden = false; }
    }
    box.append(
      h('span', { class: 'wa-field-label', text: 'Intro and outro (skip button)' }), status,
      row('intro', 'Intro'), row('outro', 'Outro'),
      h('div', { class: 'wa-metafix-row' }, h('button', { type: 'button', class: 'wa-btn', text: 'Save times', onclick: save }), reset),
      err);
    api('GET', `/api/watch/skip?id=${enc(it.id)}`).then(({ data }) => fill(data))
      .catch((e) => { status.textContent = `Could not load the times: ${e.message}`; });
    return box;
  }

  // Artwork and metadata match (TMDb): shows the match, lets an admin search TMDb
  // and pick, or type a TMDb / IMDb id. Acts at once; the match is kept through rescans.
  function metaFix(owner, type, obj) {
    const meta = state.lib.meta || {};
    if (!meta.configured) {
      return h('p', { class: 'wa-help' }, 'Artwork and metadata: add the TMDb key in ',
        h('a', { href: `${MAIN}/media.html#settings/watch`, text: 'Settings › Watch' }), '.');
    }
    const t = obj.tmdb;
    const how = { manual: 'chosen by hand', auto: 'matched automatically', nfo: 'from the .nfo file' };
    const box = h('div', { class: 'wa-metafix' });
    const results = h('div', { class: 'wa-match-results' });
    const err = h('p', { class: 'wa-error', hidden: true });
    async function send(body, okText) {
      err.hidden = true;
      try {
        const out = await api('POST', '/api/watch/meta/match', { id: owner, ...body });
        if (out.data && out.data.ok === false) throw new Error(out.data.error || 'Nothing found on TMDb');
        fixDlg.close();
        toast(okText);
        await reloadAfterChange();
      } catch (e) { err.textContent = e.message; err.hidden = false; }
    }
    async function run(q) {
      results.replaceChildren(h('p', { class: 'wa-help', text: 'Searching…' }));
      try {
        const { data } = await api('GET', `/api/watch/meta/search?type=${type}&q=${enc(q)}${obj.year ? `&year=${enc(obj.year)}` : ''}`);
        const list = data.results || [];
        results.replaceChildren(...(list.length ? list.map((r) => h('button', {
          type: 'button', class: 'wa-match-row', onclick: () => send({ tmdb_id: r.id, type: r.type }, 'Match saved. Fetching artwork…'),
        }, r.poster ? h('img', { src: r.poster, alt: '', loading: 'lazy' }) : h('span', { class: 'wa-match-noimg' }),
          h('span', { class: 'wa-match-text' }, h('strong', { text: `${r.title}${r.year ? ` (${r.year})` : ''}` }),
            r.original_title && r.original_title !== r.title ? h('em', { text: r.original_title }) : null,
            h('span', { text: r.overview || '' })))) : [h('p', { class: 'wa-help', text: 'No results. Try another spelling, or enter an id.' })]));
      } catch (e) { results.replaceChildren(h('p', { class: 'wa-error', text: e.message })); }
    }
    const q = h('input', { type: 'text', value: obj.title || '', placeholder: 'Search TMDb' });
    const idIn = h('input', { type: 'text', placeholder: 'tt1234567, 603 or themoviedb.org address' });
    const useId = () => { if (idIn.value.trim()) send({ input: idIn.value.trim() }, 'Match saved. Fetching artwork…'); };
    const panel = h('div', { class: 'wa-metafix-panel', hidden: true },
      h('div', { class: 'wa-metafix-row' }, q,
        h('button', { type: 'button', class: 'wa-btn', text: 'Search', onclick: () => run(q.value.trim()) })),
      results,
      h('div', { class: 'wa-metafix-row' }, idIn, h('button', { type: 'button', class: 'wa-btn', text: 'Use id', onclick: useId })),
      err);
    q.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); run(q.value.trim()); } });
    idIn.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); useId(); } });
    box.append(
      h('span', { class: 'wa-field-label', text: 'Artwork and metadata (TMDb)' }),
      h('p', { class: 'wa-help' }, t ? `${t.title || ''}${t.year ? ` (${t.year})` : ''} — ${how[t.matched] || 'matched'}` : 'Not matched yet.'),
      h('div', { class: 'wa-metafix-row' },
        h('button', { type: 'button', class: 'wa-btn', text: t ? 'Change match…' : 'Find on TMDb…', onclick: () => { panel.hidden = !panel.hidden; if (!panel.hidden && !results.childNodes.length) run(q.value.trim()); } }),
        t && t.matched === 'manual' ? h('button', { type: 'button', class: 'wa-btn wa-btn-ghost', text: 'Back to automatic', onclick: () => send({ clear: true }, 'Matching automatically again…') }) : null),
      panel);
    return box;
  }

  function openFixFolder(root, folder) {
    openFix(`Fix folder “${folder.split('/').pop() || folder}”`, root, folder, h('div', { class: 'wa-fields' },
      field('This folder is', select('kind', [['auto', 'Detected automatically'], ['series', 'A series'], ['movie', 'Movies (every video in it)'], ['ignore', 'Ignored']], 'auto')),
      field('Title', h('input', { name: 'title', type: 'text', placeholder: 'as detected' })),
      field('Belongs to show', select('show', showOptions(null), '')),
      field('Season of everything in it', h('input', { name: 'season', type: 'number', min: 0, max: 999, placeholder: 'as detected' }))));
    fixTarget.original = {};
  }

  async function sendFix(fields) {
    const err = document.getElementById('waFixError');
    try {
      await api('POST', '/api/watch/override', { root: fixTarget.root, path: fixTarget.path, fields });
      fixDlg.close();
      toast('Saved. Rebuilding the library…');
      await reloadAfterChange();
      // A show merged away: follow it to where its episodes went.
      const m = location.hash.match(/^#\/show\/([^/]+)/);
      if (m && !shows()[m[1]] && fields.show && shows()[fields.show]) location.replace(`#/show/${fields.show}`);
    } catch (e) {
      err.textContent = e.message;
      err.hidden = false;
    }
  }

  document.getElementById('waFixForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const form = e.target;
    const val = (n) => (form.elements[n] ? form.elements[n].value.trim() : '');
    const o = fixTarget.original || {};
    const fields = {};
    if (val('kind') !== 'auto') fields.kind = val('kind');
    if (val('title') && val('title') !== (o.title || '')) fields.title = val('title');
    if (val('show')) fields.show = val('show');
    if (val('season') !== '' && Number(val('season')) !== o.season) fields.season = Number(val('season'));
    if (form.elements.episode && val('episode') !== '' && Number(val('episode')) !== o.episode) fields.episode = Number(val('episode'));
    if (!Object.keys(fields).length) { fixDlg.close(); return; }
    sendFix(fields);
  });
  document.getElementById('waFixCancel').addEventListener('click', () => fixDlg.close());
  document.getElementById('waFixClear').addEventListener('click', () => {
    sendFix({ kind: null, show: null, title: null, season: null, episode: null });
  });

  // ------------------------------------------------------ watch together --
  // The room panel is shared (js/party-ui.js); this is the watch page's part:
  // the player for what the room has on (#/room, the plain file through the
  // room's own address - no Smooth motion stream, whose seeks restart the
  // encoder), and "Play now in room" / "Add to room queue" on the cards.
  const FOLLOWING = 12;                // episodes a room started from an episode has queued
  let userAction = null;               // party.js's listener for what the viewer does
  let shownEntry = null;               // the entry id the room player is showing

  function inRoomView() { return location.hash.startsWith('#/room'); }

  const roomTitle = (it) => (it.kind === 'episode' && shows()[it.show_id]
    ? `${shows()[it.show_id].title} · ${epCode(it)} ${episodeTitle(it)}` : itemTitle(it));
  const roomRef = (it) => ({ root: it.root, path: it.path, title: roomTitle(it) });
  function libItem(entry) {
    if (!entry || !state.lib || entry.path === undefined) return null;
    return Object.values(items()).find((it) => it.root === entry.root && it.path === entry.path) || null;
  }

  const roomAdapter = {
    async load(entry, o) {
      await loadLibrary();
      if (!inRoomView()) return;       // browsing meanwhile: the player is made when they come back
      buildRoomPlayer(entry, o.url);
    },
    element: () => (state.playing && state.playing.room ? state.playing.video : null),
    clear() { if (inRoomView()) emptyRoom(); },
    onLocalAction(fn) { userAction = fn; return () => { userAction = null; }; },
  };

  function buildRoomPlayer(entry, url) {
    closePlayer();
    const it = libItem(entry);
    setPlayerTitle(it, entry.title);
    const video = document.createElement('video');
    video.className = 'wa-video';
    video.preload = 'auto';
    video.playsInline = true;
    video.src = url;
    video.addEventListener('playerintent', (e) => { if (userAction) userAction(e.detail); });
    video.addEventListener('pause', () => saveProgress());
    video.addEventListener('ended', () => saveProgress());   // the server moves the room on
    const f = { root: entry.root, path: entry.path, url, type: 'video', name: entry.title };
    if (typeof toggleVideoStats === 'function') {
      video.addEventListener('contextmenu', (e) => { e.preventDefault(); toggleVideoStats(video); });
    }
    const wrap = wrapWithCustomControls(video);
    wrap.classList.add('wa-player-wrap');
    if (it) wrap.appendChild(skipButton(it, video, null, true));
    showStage(wrap);
    // Audio and subtitle tracks are read from the library: only for a viewer who can see the folder.
    if (entry.path !== undefined) attachTracks(video, f, it);
    state.playing = { room: true, item: it, video, timer: progressTimer(video) };
    shownEntry = entry.entry_id;
    mediaKeys(video);
  }

  // The keyboard's and headset's media buttons act on the element without the
  // control bar knowing: they are the viewer's actions too.
  function mediaKeys(video) {
    if (!navigator.mediaSession) return;
    const set = (name, fn) => { try { navigator.mediaSession.setActionHandler(name, fn); } catch (e) { /* not known here */ } };
    const tell = (type, pos) => { if (userAction) userAction({ type, pos, user: true }); };
    set('play', video ? () => { video.play().catch(() => {}); tell('play'); } : null);
    set('pause', video ? () => { video.pause(); tell('pause'); } : null);
    set('seekto', video ? (d) => { video.currentTime = d.seekTime; tell('seek', d.seekTime); } : null);
  }

  function emptyRoom() {
    closePlayer();
    shownEntry = null;
    setPlayerTitle(null, 'Watching together');
    showStage(h('div', { class: 'wa-room-empty' },
      h('p', { text: 'Nothing is on in the room yet.' }),
      h('a', { class: 'wa-btn wa-btn-primary', href: '#/', text: 'Choose something' })));
  }

  // #/room: the player for what is on now (party.js loads it).
  function showRoom() {
    const room = party.room;
    if (!room.now) { emptyRoom(); return; }
    if (state.playing && state.playing.room && shownEntry === room.now.entry_id) return;
    closePlayer();
    setPlayerTitle(libItem(room.now), room.now.title);
    showStage(h('div', { class: 'wa-room-empty' }, h('p', { text: 'Joining…' })));
    party.party.reload();
  }

  function skipInRoom(mode, spans, dur) {
    const p = party.party;
    if (!party.can('control')) return;
    const sent = mode === 'outro' && party.room.queue.length ? p.next()
      : p.seek(mode === 'intro' ? spans.intro[1] : Math.min(spans.outro[1], isFinite(dur) ? dur - 0.25 : spans.outro[1]));
    sent.catch((e) => toast(e.message, 'error'));
  }

  async function playInRoom(it, resume) {
    const p = progressOf(it.id);
    const at = resume && p && !p.done && p.pos > 15 ? p.pos - 3 : 0;
    if (await party.playNow(roomRef(it), at)) location.hash = '#/room';
  }

  // "Play" on something while in a room.
  function askRoom(id) {
    const it = items()[id];
    if (!it) return;
    if (party.can('play_now')) { playInRoom(it, true); return; }
    const dlg = h('dialog', { class: 'wa-dialog wa-room-ask' },
      h('h2', { text: 'You are watching together' }),
      h('p', { class: 'wa-help', text: roomTitle(it) }),
      h('div', { class: 'wa-dialog-actions' },
        h('button', { type: 'button', class: 'wa-btn wa-btn-ghost', text: 'Cancel', onclick: () => dlg.close() }),
        h('span', { class: 'wa-grow' }),
        h('button', {
          type: 'button', class: 'wa-btn', text: 'Leave the room and play',
          onclick: async () => { dlg.close(); await party.leave(); location.hash = `#/play/${id}`; },
        }),
        party.can('queue') ? h('button', {
          type: 'button', class: 'wa-btn wa-btn-primary', text: 'Add to room queue',
          onclick: () => { dlg.close(); party.enqueue(roomRef(it)); },
        }) : null));
    dlg.addEventListener('close', () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
  }

  // The menu button on a card, shown while a room lets this viewer use it.
  function roomButton(it, cls) {
    return h('button', {
      type: 'button', class: `wa-room-act ${cls || 'wa-room-over'}`, 'data-room-item': it.id,
      title: 'Watch together', 'aria-label': `Watch together: ${itemTitle(it)}`,
    }, icon('M12 5v14M5 12h14'));
  }

  let menu = null;
  function closeMenu() { if (menu) { menu.remove(); menu = null; } }
  function openMenu(anchor, it) {
    closeMenu();
    const choices = [];
    if (party.can('play_now')) choices.push(['Play now in room', () => playInRoom(it)]);
    if (party.can('queue')) choices.push(['Add to room queue', () => party.enqueue(roomRef(it))]);
    if (!choices.length) return;
    menu = h('div', { class: 'wa-room-menu', role: 'menu' }, choices.map(([text, fn]) => h('button', {
      type: 'button', role: 'menuitem', text, onclick: () => { closeMenu(); fn(); },
    })));
    document.body.append(menu);
    const r = anchor.getBoundingClientRect();
    menu.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - menu.offsetWidth - 8))}px`;
    menu.style.top = `${r.bottom + menu.offsetHeight + 8 > window.innerHeight ? r.top - menu.offsetHeight - 4 : r.bottom + 4}px`;
    menu.firstChild.focus();
  }
  document.addEventListener('click', (e) => {
    const btn = e.target.closest && e.target.closest('[data-room-item]');
    if (btn) {
      e.preventDefault();                // the card around it is a link
      e.stopPropagation();
      const it = items()[btn.dataset.roomItem];
      if (it) openMenu(btn, it);
    } else if (menu && !menu.contains(e.target)) closeMenu();
  }, true);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && menu) { closeMenu(); e.stopPropagation(); } }, true);
  window.addEventListener('hashchange', closeMenu);
  main.addEventListener('scroll', closeMenu, true);

  // What the viewer may do, as classes the stylesheet shows the room controls by.
  function roomClasses() {
    const body = document.body.classList;
    body.toggle('wa-in-room', !!(party && party.active));
    body.toggle('wa-room-add', !!(party && (party.can('queue') || party.can('play_now'))));
    body.toggle('wa-room-control', !!(party && party.can('control')));
  }

  const party = window.AtriPartyUI ? window.AtriPartyUI.create({
    unit: 'watch',
    adapter: roomAdapter,
    // Starting from the player takes what is on, where it is, and the episodes after it.
    startWhat() {
      const pl = state.playing;
      if (!pl || pl.room || !pl.item) return null;
      const queue = [];
      for (let id = nextOf(pl.item); id && queue.length < FOLLOWING; id = nextOf(items()[id])) queue.push(roomRef(items()[id]));
      return { item: roomRef(pl.item), queue, pos: playbackPosition(pl.video) || 0, playing: !pl.video.paused };
    },
    renderEntry(entry) {
      const it = libItem(entry);
      if (!it) return null;
      return { title: roomTitle(it), image: artOf(it, 'thumb') || artOf(it, 'backdrop') || thumbUrl(it) };
    },
    nowAction: () => (inRoomView() || !party.room || !party.room.now ? null
      : { label: 'Show the player', run: () => { party.close(); location.hash = '#/room'; } }),
    onEnter() {
      roomClasses();
      if (!party.room.now) return;
      if (location.hash.startsWith('#/play/')) location.replace('#/room');
      else location.hash = '#/room';
    },
    onExit() {
      roomClasses();
      closeMenu();
      if (!inRoomView()) return;
      const it = state.playing && state.playing.item;
      closePlayer();
      location.replace(it ? (it.show_id ? `#/show/${it.show_id}/${it.season ?? ''}` : (it.kind === 'movie' ? `#/movie/${it.id}` : '#/')) : '#/');
    },
  }) : null;

  if (party) {
    party.on('change', roomClasses);
    document.getElementById('waTopParty').append(party.button({ className: 'wa-top-link wa-party-top' }));
    document.getElementById('waPlayerParty').append(party.button({ className: 'wa-btn wa-party-player' }));
    window.addEventListener('hashchange', () => { if (party.isOpen && party.active) party.open(); });
  }

  // -------------------------------------------------------------- router --
  const search = document.getElementById('waSearch');
  document.getElementById('waSearchForm').addEventListener('submit', (e) => {
    e.preventDefault();
    location.hash = `#/search?q=${enc(search.value.trim())}`;
  });
  let searchTimer = null;
  search.addEventListener('input', () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      const q = search.value.trim();
      if (q) location.replace(`#/search?q=${enc(q)}`);
      else if (location.hash.startsWith('#/search')) location.replace('#/');
    }, 200);
  });

  let lastPage = '';
  async function route() {
    const hash = location.hash.replace(/^#/, '') || '/';
    const [pathPart, queryPart] = hash.split('?');
    const parts = pathPart.split('/').filter(Boolean);
    await loadLibrary();
    if (parts[0] === 'room') {
      if (!party || !party.active) { location.replace('#/'); return; }
      state.cameFrom = lastPage !== '';
      showRoom();
      if (lastPage) return;
      parts.splice(0, 1);
    } else if (parts[0] === 'play' && party && party.active) {
      // In a room, "play" asks the room; the page stays where it was.
      history.replaceState(history.state, '', `#${lastPage || '/'}`);
      closePlayer();
      askRoom(parts[1]);
      if (lastPage) return;
      parts.splice(0, 2);
    } else if (parts[0] === 'play') {
      state.cameFrom = lastPage !== '';
      play(parts[1]);
      if (lastPage) return;     // the page behind the player stays as it was
      parts.splice(0, 2);       // opened straight from a link: draw Home behind it
    } else {
      closePlayer();
    }
    let view;
    let nav = 'home';
    if (!parts.length) view = renderHome();
    else if (parts[0] === 'shows' || parts[0] === 'movies') { view = renderGrid(parts[0]); nav = parts[0]; } else if (parts[0] === 'search') {
      const q = new URLSearchParams(queryPart || '').get('q') || '';
      if (document.activeElement !== search) search.value = q;
      view = renderGrid('search', q);
      nav = '';
    } else if (parts[0] === 'show') { view = renderShow(parts[1], parts[2]); nav = 'shows'; } else if (parts[0] === 'movie') { view = renderMovie(parts[1]); nav = 'movies'; } else view = [notFound()];
    document.querySelectorAll('.wa-tabs a').forEach((a) => a.setAttribute('aria-current', String(a.dataset.nav === nav)));
    const samePage = lastPage === pathPart;
    main.replaceChildren(...view.flat().filter(Boolean));
    if (!samePage) main.scrollTop = 0;
    lastPage = pathPart;
    const titled = parts[0] === 'show' ? (shows()[parts[1]] || {}).title : parts[0] === 'movie' ? (items()[parts[1]] || {}).title : null;
    document.title = titled ? `${titled} · Watch` : 'Watch';
  }
  window.addEventListener('hashchange', route);
  // A room first (an invite link, or the one this tab was in): the page then opens on it.
  Promise.resolve(party && party.resume()).catch((e) => console.warn('watch: room', e)).then(() => route()).catch((e) => {
    main.replaceChildren(h('div', { class: 'wa-empty' }, h('h1', { text: 'The library could not be loaded' }), h('p', { text: e.message })));
  });
})();
