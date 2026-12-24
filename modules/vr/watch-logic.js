/* The watch site's VR viewer, pure part: no DOM, no three.js, no WebXR. Unit-tested in tests/ui/watch_vr_check.html.
 *
 * It turns the /api/watch/library answer (watch_library.py's catalogue for this viewer) into what the VR pages show,
 * the same way js/watch.js builds the 2D page:
 *   homePage(lib)          the hero titles and the rows (Continue watching, Recently added, Latest episodes, Shows, Movies)
 *   gridPage(lib, kind)    every show or every movie as poster rows
 *   showPage(lib, id, s)   a show: its facts, the seasons, the chosen season's episodes, its movies and extras
 *   moviePage(lib, id)     a movie: its facts, extras, the others of its collection
 * plus the player's pieces: the next episode, the dock's buttons, the skip-intro/outro state, the clock text and the
 * dock mode ("On the move": the controls come back only on a button press, not when a controller moves).
 * Only the watch library is read: the viewer never sees galleries, music or other AtriHord sources. */

const enc = encodeURIComponent;
export const fileUrl = (root, path) => `/api/media/file?root=${enc(root || "")}&path=${enc(path || "")}`;
export const thumbUrl = (it) => `/api/media/thumbnail?root=${enc(it.root || "")}&path=${enc(it.path || "")}`;
// The cached TMDb images are masters (up to 4K): ask for a display size (as watch.js does).
const ART_WIDTH = { poster: 500, backdrop: 1920, thumb: 640, logo: 800, season_poster: 500 };
export function artOf(o, slot) {
  if (!o || !o.art) return null;
  if (o.art[slot]) return fileUrl(o.root, o.art[slot]);
  const u = o.art[`${slot}_url`];
  return u ? (ART_WIDTH[slot] ? `${u}?w=${ART_WIDTH[slot]}` : u) : null;
}

export const epCode = (it) => (it.season === 0 ? `Special ${it.episode}` : `S${it.season}:E${it.episode}${it.episode_end ? `–${it.episode_end}` : ""}`);
export const episodeTitle = (it) => it.title || `Episode ${it.episode}`;
export function itemTitle(it) {
  if (!it) return "";
  if (it.kind === "episode") return episodeTitle(it);
  return it.title || String(it.path || "").split("/").pop();
}
export function progressOf(lib, id) { return ((lib && lib.progress) || {})[id] || null; }
export function fraction(lib, id) {
  const p = progressOf(lib, id);
  if (!p) return 0;
  if (p.done) return 1;
  return p.dur ? Math.min(1, p.pos / p.dur) : 0;
}

const items = (lib) => (lib && lib.items) || {};
const shows = (lib) => (lib && lib.shows) || {};
const order = (s) => s.seasons.filter((x) => x.season > 0).flatMap((x) => x.items);

export function firstEpisode(s) {
  const season = s.seasons.find((x) => x.season > 0) || s.seasons[0];
  return season ? season.items[0] : null;
}
// The episode to start a show with: the one in progress, else the one after the last finished, else the first.
export function nextUpOf(lib, s) {
  const o = order(s);
  let latest = null, at = -1;
  o.forEach((id, i) => {
    const p = progressOf(lib, id);
    if (p && (!latest || (p.at || 0) > (latest.at || 0))) { latest = p; at = i; }
  });
  if (!latest) return o[0] || (s.seasons[0] && s.seasons[0].items[0]) || null;
  if (!latest.done) return o[at];
  return o[at + 1] || o[0];
}
// The episode after this one in the show's order (specials not included), or null.
export function nextOf(lib, it) {
  const s = it && it.show_id ? shows(lib)[it.show_id] : null;
  if (!s || it.kind !== "episode") return null;
  const o = order(s);
  const k = o.indexOf(it.id);
  return k >= 0 && k + 1 < o.length ? o[k + 1] : null;
}
// Where playing starts: a little before where the viewer left off (as the 2D player).
export function startAt(lib, id) {
  const p = progressOf(lib, id);
  return p && !p.done && p.pos > 15 ? p.pos - 3 : 0;
}

/* ---------------------------------------------------------------- cards */
// A card is what a tile shows: { kind, id, title, sub, img, fallback, logo, frac, badge, shape: "poster" | "wide" | "cast" }.
// fallback: a frame of the video when the art is missing (the tile then also prints the title on itself).

export function posterCard(lib, kind, obj) {
  const poster = artOf(obj, "poster");
  let frame;
  if (kind === "show") {
    const first = firstEpisode(obj);
    frame = artOf(obj, "backdrop") || (first && items(lib)[first] ? thumbUrl(items(lib)[first]) : null);
  } else frame = artOf(obj, "backdrop") || thumbUrl(obj);
  const sub = kind === "show"
    ? [obj.year, `${obj.episode_count} episode${obj.episode_count === 1 ? "" : "s"}`].filter(Boolean).join(" · ")
    : [obj.year, obj.collection].filter(Boolean).join(" · ");
  return { shape: "poster", kind, id: obj.id, title: obj.title || "", sub, img: poster, fallback: poster ? null : frame,
    frac: kind === "movie" ? fraction(lib, obj.id) : 0, badge: obj.rating ? `★ ${Number(obj.rating).toFixed(1)}` : "" };
}

export function wideCard(lib, it, { next = false } = {}) {
  const s = it.show_id ? shows(lib)[it.show_id] : null;
  const f = fraction(lib, it.id);
  return { shape: "wide", kind: "play", id: it.id, title: s ? s.title : itemTitle(it),
    sub: s ? `${epCode(it)} · ${episodeTitle(it)}` : [it.year, it.collection].filter(Boolean).join(" · "),
    img: artOf(it, "thumb") || artOf(it, "backdrop") || thumbUrl(it), fallback: null, logo: s ? artOf(s, "logo") : null,
    frac: f > 0 && f < 1 ? f : 0, done: f >= 1, badge: next ? "Next up" : "" };
}

export function episodeCard(lib, it) {
  const f = fraction(lib, it.id);
  const p = progressOf(lib, it.id);
  return { shape: "wide", kind: "play", id: it.id, title: `${it.episode_guessed ? `${it.episode}?` : it.episode}. ${episodeTitle(it)}`,
    sub: p && p.dur ? `${Math.round(p.dur / 60)} min` : "", img: artOf(it, "thumb") || thumbUrl(it), fallback: null,
    frac: f > 0 && f < 1 ? f : 0, done: !!(p && p.done), badge: "" };
}

export function extraCard(it) {
  return { shape: "wide", kind: "play", id: it.id, title: it.title || String(it.path || "").split("/").pop(),
    sub: it.season != null ? `Season ${it.season}` : "", img: thumbUrl(it), fallback: null, frac: 0, badge: it.extra_type || "extra" };
}

export function castCards(obj, max = 30) {
  return ((obj && obj.cast) || []).slice(0, max).map((c, i) => ({ shape: "cast", kind: "none", id: `cast${i}`, title: c.name || "",
    sub: c.role ? (c.voice ? `${c.role} (voice)` : c.role) : "", img: c.photo || null, fallback: null, frac: 0, badge: "" }));
}

/* ---------------------------------------------------------------- pages */

const byTitle = (a, b) => String(a.title || "").localeCompare(String(b.title || ""));
const moviesOf = (lib) => ((lib && lib.movies) || []).map((id) => items(lib)[id]).filter((m) => m && !m.show_id);

// The facts line of a show or movie (year, seasons/episodes or collection, ratings, genres).
export function metaLine(obj, kind) {
  const bits = [];
  if (obj.year) bits.push(String(obj.year));
  if (kind === "show") {
    const n = obj.seasons.filter((x) => x.season > 0).length;
    bits.push(`${n} season${n === 1 ? "" : "s"}`);
    bits.push(`${obj.episode_count} episodes`);
  } else if (obj.collection) bits.push(obj.collection);
  const rt = obj.ratings;
  if (rt && (rt.imdb || rt.tmdb)) {
    if (rt.imdb) bits.push(`IMDb ${Number(rt.imdb).toFixed(1)}`);
    if (rt.tmdb) bits.push(`TMDb ${Number(rt.tmdb).toFixed(1)}`);
  } else if (obj.rating) bits.push(`★ ${Number(obj.rating).toFixed(1)}`);
  if (obj.genres && obj.genres.length) bits.push(obj.genres.slice(0, 3).join(", "));
  return bits.join("  ·  ");
}

// What the hero (or a detail page's head) shows of a title, and what its Play button plays.
export function heroOf(lib, kind, obj) {
  const play = kind === "show" ? nextUpOf(lib, obj) : obj.id;
  const p = play ? progressOf(lib, play) : null;
  const pitem = play ? items(lib)[play] : null;
  let backdrop = artOf(obj, "backdrop");
  if (!backdrop) {
    if (kind === "show") { const f = firstEpisode(obj); backdrop = f && items(lib)[f] ? thumbUrl(items(lib)[f]) : null; } else backdrop = thumbUrl(obj);
  }
  return { kind, id: obj.id, title: obj.title || itemTitle(obj), logo: artOf(obj, "logo"), backdrop, meta: metaLine(obj, kind),
    plot: obj.plot || "", play, resume: !!(p && !p.done && p.pos > 15), playSub: kind === "show" && pitem ? epCode(pitem) : "",
    hasCast: !!(obj.cast && obj.cast.length) };
}

export function homePage(lib) {
  const showList = Object.values(shows(lib));
  const movieList = moviesOf(lib);
  if (!showList.length && !movieList.length) return { hero: [], rows: [], empty: true };
  const newest = [...showList.map((s) => ({ kind: "show", obj: s, at: s.added || 0 })),
    ...movieList.map((m) => ({ kind: "movie", obj: m, at: m.added || 0 }))].sort((a, b) => b.at - a.at);
  const cont = ((lib && lib.continue) || []).map((c) => ({ it: items(lib)[c.id], next: c.next })).filter((c) => c.it);
  const recentEps = Object.values(items(lib)).filter((it) => it.kind === "episode").sort((a, b) => (b.added || 0) - (a.added || 0)).slice(0, 16);
  // The hero: where the viewer is, then the newest; those with real key art first (watch.js featured()).
  const out = [], seen = new Set();
  const add = (kind, obj) => { if (obj && !seen.has(obj.id)) { seen.add(obj.id); out.push({ kind, obj }); } };
  for (const c of cont) { const s = c.it.show_id ? shows(lib)[c.it.show_id] : null; add(s ? "show" : "movie", s || c.it); }
  for (const n of newest) add(n.kind, n.obj);
  const withArt = out.filter((e) => artOf(e.obj, "backdrop"));
  const hero = (withArt.length >= 2 ? withArt : out).slice(0, 6).map((e) => heroOf(lib, e.kind, e.obj));
  const rows = [
    { title: "Continue watching", cards: cont.map((c) => wideCard(lib, c.it, { next: c.next })) },
    { title: "Recently added", cards: newest.slice(0, 20).map((n) => posterCard(lib, n.kind, n.obj)) },
    { title: "Latest episodes", cards: recentEps.map((it) => wideCard(lib, it)) },
    { title: "Shows", cards: showList.slice().sort(byTitle).map((s) => posterCard(lib, "show", s)), more: "shows" },
    { title: "Movies", cards: movieList.slice().sort(byTitle).map((m) => posterCard(lib, "movie", m)), more: "movies" },
  ].filter((r) => r.cards.length);
  return { hero, rows, empty: false };
}

// Every show or movie, as rows of `perRow` posters (the 2D page's grid).
export function gridPage(lib, kind, perRow = 8) {
  const list = kind === "shows" ? Object.values(shows(lib)).sort(byTitle).map((s) => posterCard(lib, "show", s))
    : moviesOf(lib).sort(byTitle).map((m) => posterCard(lib, "movie", m));
  const rows = [];
  for (let i = 0; i < list.length; i += perRow) rows.push({ title: i === 0 ? (kind === "shows" ? "Shows" : "Movies") : "", cards: list.slice(i, i + perRow), wrap: true });
  return { rows, count: list.length };
}

export function showPage(lib, id, seasonWanted) {
  const s = shows(lib)[id];
  if (!s) return null;
  const playing = nextUpOf(lib, s);
  const def = playing && items(lib)[playing] ? items(lib)[playing].season : (s.seasons.find((x) => x.season > 0) || s.seasons[0] || {}).season;
  const cur = s.seasons.find((x) => String(x.season) === String(seasonWanted)) || s.seasons.find((x) => x.season === def) || s.seasons[0] || null;
  const eps = cur ? cur.items.map((i) => items(lib)[i]).filter(Boolean).map((it) => episodeCard(lib, it)) : [];
  const rows = [];
  for (let i = 0; i < eps.length; i += 4) rows.push({ title: i === 0 ? (cur.title || `Season ${cur.season}`) : "", cards: eps.slice(i, i + 4), wrap: true });
  const movies = (s.movies || []).map((i) => items(lib)[i]).filter(Boolean);
  const extras = (s.extras || []).map((i) => items(lib)[i]).filter(Boolean);
  if (movies.length) rows.push({ title: "Movies", cards: movies.map((m) => posterCard(lib, "movie", m)) });
  if (extras.length) rows.push({ title: "Extras", cards: extras.map(extraCard) });
  return { head: heroOf(lib, "show", s), obj: s,
    seasons: s.seasons.map((x) => ({ id: String(x.season), label: `${x.title || `Season ${x.season}`} (${x.items.length})`, on: x === cur })),
    season: cur ? String(cur.season) : "", rows };
}

export function moviePage(lib, id) {
  const m = items(lib)[id];
  if (!m || m.kind !== "movie") return null;
  const extras = Object.values(items(lib)).filter((it) => it.kind === "extra" && it.movie_id === m.id);
  const siblings = m.collection ? moviesOf(lib).filter((x) => x.collection === m.collection && x.id !== m.id) : [];
  const rows = [];
  if (extras.length) rows.push({ title: "Extras", cards: extras.map(extraCard) });
  if (siblings.length) rows.push({ title: `More in ${m.collection}`, cards: siblings.map((x) => posterCard(lib, "movie", x)) });
  return { head: heroOf(lib, "movie", m), obj: m, seasons: [], season: "", rows };
}

// The page a card opens: a show or movie page, else (episodes, extras, continue) playback.
export function cardTarget(card) {
  if (!card) return null;
  if (card.kind === "show") return { view: "show", id: card.id };
  if (card.kind === "movie") return { view: "movie", id: card.id };
  if (card.kind === "play") return { view: "play", id: card.id };
  return null;
}

/* ---------------------------------------------------------------- the player */

// The title lines over the dock: the show and the episode, or the movie and its year.
export function playerTitle(lib, it) {
  const s = it && it.show_id ? shows(lib)[it.show_id] : null;
  if (s) return { title: s.title, sub: it.kind === "episode" ? `${epCode(it)} · ${episodeTitle(it)}` : itemTitle(it) };
  return { title: itemTitle(it), sub: [it && it.year, it && it.collection].filter(Boolean).join(" · ") };
}

export const SEEK_BACK_S = 10, SEEK_FWD_S = 30;
// The dock's buttons for the film player. tracks: the Audio/Subtitles panel is offered; next: an episode follows;
// onTheMove: the mode toggle's state; passthrough: null when the headset cannot show its cameras, else on/off.
export function playerButtons({ paused = false, next = false, tracks = false, onTheMove = false, passthrough = null } = {}) {
  const b = [
    { id: "back", label: "Back" },
    { id: "rew", label: `−${SEEK_BACK_S} s` },
    { id: "toggle", label: paused ? "Play" : "Pause" },
    { id: "fwd", label: `+${SEEK_FWD_S} s` },
  ];
  if (next) b.push({ id: "next", label: "Next episode" });
  if (tracks) b.push({ id: "tracks", label: "Audio · Subtitles" });
  b.push({ id: "move", label: onTheMove ? "On the move ✓" : "On the move" });
  b.push({ id: "scenes", label: "Scenes" });
  if (passthrough !== null) b.push({ id: "pass", label: passthrough ? "Passthrough ✓" : "Passthrough" });
  b.push({ id: "recenter", label: "Recenter" });
  return b;
}
// The browse pages' dock.
export function browseButtons({ canBack = false, passthrough = null } = {}) {
  const b = [];
  if (canBack) b.push({ id: "back", label: "Back" });
  b.push({ id: "home", label: "Home" }, { id: "shows", label: "Shows" }, { id: "movies", label: "Movies" }, { id: "scenes", label: "Scenes" });
  if (passthrough !== null) b.push({ id: "pass", label: passthrough ? "Passthrough ✓" : "Passthrough" });
  b.push({ id: "recenter", label: "Recenter" }, { id: "exit", label: "Exit VR" });
  return b;
}

// Skip intro / Skip outro while a detected span plays (/api/watch/skip, as watch.js skipButton()).
export function skipMode(spans, t) {
  const inside = (s) => Array.isArray(s) && t >= s[0] && t < s[1] - 0.5;
  if (!spans) return "";
  if (inside(spans.intro)) return "intro";
  if (inside(spans.outro)) return "outro";
  return "";
}

export function clockText(s) {
  if (!Number.isFinite(s) || s < 0) return "--:--";
  const t = Math.floor(s), h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), sec = t % 60;
  const p = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${p(m)}:${p(sec)}` : `${m}:${p(sec)}`;
}

/* ---------------------------------------------------------------- dock visibility ("On the move") */

export const DOCK_KEY = "watch.vr.dock";
export const DOCK_HIDE_S = 4;            // a playing video's dock hides after this long without input
export const MOVE_WAKE_M = 0.06;         // a controller moved this far (metres) since the last frame window wakes the dock
export function loadOnTheMove(storage) {
  try { return storage.getItem(DOCK_KEY) === "move"; } catch (e) { return false; }
}
export function saveOnTheMove(storage, on) {
  try { storage.setItem(DOCK_KEY, on ? "move" : "still"); return true; } catch (e) { return false; }
}

/* createDockTimer({ hideS }) -> { wake(), tick(dt, { playing, pressed, moved, onTheMove, pinned }) -> visible, visible }
 * The dock shows while paused or pinned (a panel open, the ray on it); while playing it hides after hideS. A button
 * press always wakes it; a controller moving wakes it only when "On the move" is off (sport, a train: the hands move
 * all the time and the dock would never stay away). */
export function createDockTimer({ hideS = DOCK_HIDE_S } = {}) {
  let left = hideS;
  const t = {
    visible: true,
    wake() { left = hideS; t.visible = true; },
    tick(dt, { playing = false, pressed = false, moved = false, onTheMove = false, pinned = false } = {}) {
      if (pressed || (moved && !onTheMove)) left = hideS;
      else if (playing && !pinned) left = Math.max(0, left - (dt > 0 ? dt : 0));
      if (!playing || pinned) left = hideS;
      t.visible = left > 0;
      return t.visible;
    },
  };
  return t;
}
