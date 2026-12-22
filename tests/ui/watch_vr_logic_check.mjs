// Checks of web_files/js/vr/watch-logic.js (the watch VR viewer's pure part). Run: node tests/ui/watch_vr_logic_check.mjs
import * as W from "../../web_files/js/vr/watch-logic.js";

let fails = 0;
const check = (label, ok, detail = "") => { if (!ok) fails += 1; console.log(`${ok ? "PASS" : "FAIL"} ${label}${ok ? "" : `  (${detail})`}`); };
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);

const ep = (id, season, episode, added, extra = {}) => ({ id, kind: "episode", root: "r", path: `S/${id}.mkv`, show_id: "s1", season, episode, added, ...extra });
const lib = {
  items: {
    e1: ep("e1", 1, 1, 10), e2: ep("e2", 1, 2, 11), e3: ep("e3", 2, 1, 12), sp: ep("sp", 0, 1, 9),
    m1: { id: "m1", kind: "movie", root: "r", path: "M/a.mkv", title: "Alpha", year: 2001, added: 5, collection: "C", art: { poster_url: "/p/a.jpg" } },
    m2: { id: "m2", kind: "movie", root: "r", path: "M/b.mkv", title: "Beta", added: 20, collection: "C" },
    x1: { id: "x1", kind: "extra", root: "r", path: "M/x.mkv", title: "Trailer", movie_id: "m1" },
  },
  shows: { s1: { id: "s1", title: "Show", root: "r", year: 2020, added: 12, episode_count: 3, plot: "A plot.",
    seasons: [{ season: 0, title: "Specials", items: ["sp"] }, { season: 1, title: "Season 1", items: ["e1", "e2"] }, { season: 2, title: "Season 2", items: ["e3"] }],
    movies: [], extras: [], cast: [{ name: "A", role: "B", voice: true }], ratings: { imdb: 8.14 }, genres: ["X", "Y"] } },
  movies: ["m1", "m2"],
  progress: { e1: { pos: 1400, dur: 1420, done: true, at: 5 }, e2: { pos: 300, dur: 1400, at: 6 } },
  continue: [{ id: "e2", next: false }],
};

check("nextUpOf: the episode in progress", W.nextUpOf(lib, lib.shows.s1) === "e2");
check("nextUpOf: after the last finished", W.nextUpOf({ ...lib, progress: { e2: { pos: 1, dur: 2, done: true, at: 9 } } }, lib.shows.s1) === "e3");
check("nextUpOf: nothing seen -> the first (no specials)", W.nextUpOf({ ...lib, progress: {} }, lib.shows.s1) === "e1");
check("nextOf: across seasons, specials skipped", W.nextOf(lib, lib.items.e2) === "e3" && W.nextOf(lib, lib.items.e3) === null && W.nextOf(lib, lib.items.m1) === null);
check("startAt: 3 s before, nothing for done or short", W.startAt(lib, "e2") === 297 && W.startAt(lib, "e1") === 0 && W.startAt(lib, "e3") === 0);
check("epCode", W.epCode(lib.items.e2) === "S1:E2" && W.epCode(lib.items.sp) === "Special 1");

const home = W.homePage(lib);
check("home rows like the 2D page", eq(home.rows.map((r) => r.title), ["Continue watching", "Recently added", "Latest episodes", "Shows", "Movies"]), home.rows.map((r) => r.title));
check("home: continue card plays e2 with its progress", home.rows[0].cards[0].kind === "play" && home.rows[0].cards[0].id === "e2" && Math.abs(home.rows[0].cards[0].frac - 300 / 1400) < 1e-9);
check("home: recently added newest first, shows and movies mixed", eq(home.rows[1].cards.map((c) => c.id), ["m2", "s1", "m1"]));
check("home: hero starts with what is being watched", home.hero[0].id === "s1" && home.hero[0].play === "e2" && home.hero[0].resume === true && home.hero[0].playSub === "S1:E2");
check("hero meta line", home.hero[0].meta === "2020  ·  2 seasons  ·  3 episodes  ·  IMDb 8.1  ·  X, Y", home.hero[0].meta);
check("poster art url, else a frame as fallback", home.rows[4].cards[0].img === "/p/a.jpg?w=500" && home.rows[4].cards[1].img === null && /thumbnail/.test(home.rows[4].cards[1].fallback));
check("empty library", W.homePage({ items: {}, shows: {}, movies: [] }).empty === true);

const sp = W.showPage(lib, "s1");
check("show page opens the season of next up", sp.season === "1" && eq(sp.seasons.map((s) => s.on), [false, true, false]));
check("show page: episodes in rows of 4 with done marks", sp.rows[0].cards.length === 2 && sp.rows[0].cards[0].done === true && sp.rows[0].cards[1].frac > 0);
check("show page: a season asked for", W.showPage(lib, "s1", "2").rows[0].cards[0].id === "e3");
check("show page: unknown -> null", W.showPage(lib, "nope") === null);
check("cast cards (voice)", W.castCards(lib.shows.s1)[0].sub === "B (voice)");
const mp = W.moviePage(lib, "m1");
check("movie page: extras and the collection", eq(mp.rows.map((r) => r.title), ["Extras", "More in C"]) && mp.head.play === "m1");
check("grid page in rows", W.gridPage(lib, "movies", 1).rows.length === 2 && W.gridPage(lib, "shows").count === 1);
check("cardTarget", eq(W.cardTarget({ kind: "show", id: "s1" }), { view: "show", id: "s1" }) && W.cardTarget({ kind: "play", id: "e1" }).view === "play" && W.cardTarget({ kind: "none" }) === null);

check("player buttons: film set", eq(W.playerButtons({ next: true, tracks: true }).map((b) => b.id), ["back", "rew", "toggle", "fwd", "next", "tracks", "move", "scenes", "recenter"]));
check("player buttons: passthrough only when available", !W.playerButtons({}).some((b) => b.id === "pass") && W.playerButtons({ passthrough: true }).find((b) => b.id === "pass").label === "Passthrough ✓");
check("browse buttons", eq(W.browseButtons({ canBack: true }).map((b) => b.id), ["back", "home", "shows", "movies", "scenes", "recenter", "exit"]));
check("skipMode", W.skipMode({ intro: [46, 136], outro: [1300, 1400] }, 50) === "intro" && W.skipMode({ intro: [46, 136] }, 135.8) === "" && W.skipMode({ outro: [1300, 1400] }, 1350) === "outro" && W.skipMode(null, 5) === "");
check("clockText", W.clockText(75) === "1:15" && W.clockText(3725) === "1:02:05" && W.clockText(NaN) === "--:--");

// "On the move" and the dock timer
const mem = { v: {}, getItem(k) { return this.v[k] ?? null; }, setItem(k, x) { this.v[k] = String(x); } };
check("On the move: off by default, remembered", W.loadOnTheMove(mem) === false && W.saveOnTheMove(mem, true) && W.loadOnTheMove(mem) === true && mem.v[W.DOCK_KEY] === "move");
const t = W.createDockTimer({ hideS: 4 });
let vis = true;
for (let i = 0; i < 50; i += 1) vis = t.tick(0.1, { playing: true });
check("dock hides while playing", vis === false);
check("a controller moving wakes it when not on the move", t.tick(0.1, { playing: true, moved: true }) === true);
for (let i = 0; i < 50; i += 1) t.tick(0.1, { playing: true });
check("... but not on the move", t.tick(0.1, { playing: true, moved: true, onTheMove: true }) === false);
check("a button press always wakes it", t.tick(0.1, { playing: true, pressed: true, onTheMove: true }) === true);
check("paused or pinned: stays", (() => { for (let i = 0; i < 60; i += 1) t.tick(0.1, { playing: false }); return t.visible; })() && (() => { for (let i = 0; i < 60; i += 1) t.tick(0.1, { playing: true, pinned: true }); return t.visible; })());

console.log(fails ? `${fails} FAILED` : "all passed");
process.exit(fails ? 1 : 0);
