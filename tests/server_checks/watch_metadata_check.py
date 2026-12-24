#!/usr/bin/env python3
"""watch_metadata: matching, anime numbering, image choice and cache, the
overlay onto the catalogue, manual matches, rate limits and IMDb ratings -
against a fake TMDb (no network, no credentials).

Run: python tests/server_checks/watch_metadata_check.py [staged server.py]
"""
import gzip
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import module_part  # noqa: E402

wm = module_part.submodule(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "..", "server.py"), "watch", "watch_metadata")

FAILED = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {detail}"))
    if not cond:
        FAILED.append(name)


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
JPG = b"\xff\xd8\xff" + b"0" * 64


class FakeTmdb:
    """Violet Evergarden (tv 70593: S1 has 13 episodes, S2 has 2), a movie, and noise."""

    def __init__(self):
        self.calls = []
        self.throttle_once = False

    def __call__(self, url, params=None, headers=None):
        params = params or {}
        self.calls.append((url, dict(params), dict(headers or {})))
        if url.startswith(wm.TMDB_IMG):
            return (200, {}, PNG if url.endswith(".png") else JPG)
        if self.throttle_once:
            self.throttle_once = False
            return 429, {"Retry-After": "1"}, b""
        path = url[len(wm.TMDB_API):]
        j = lambda o: (200, {}, json.dumps(o).encode())
        if path == "/search/tv":
            q = params["query"].lower()
            if "violet" in q:
                return j({"results": [
                    {"id": 1, "name": "Violet", "first_air_date": "2001-01-01", "popularity": 1},
                    {"id": 70593, "name": "Violet Evergarden", "original_name": "ヴァイオレット・エヴァーガーデン",
                     "first_air_date": "2018-01-11", "popularity": 40}]})
            return j({"results": []})
        if path == "/search/movie":
            q = params["query"].lower()
            if "eternity" in q:
                return j({"results": [{"id": 500, "title": "Violet Evergarden: Eternity and the Auto Memory Doll",
                                       "release_date": "2019-09-06", "popularity": 5}]})
            return j({"results": []})
        if path == "/tv/70593":
            return j({
                "id": 70593, "name": "Violet Evergarden", "original_name": "VE", "original_language": "ja",
                "first_air_date": "2018-01-11", "overview": "A doll writes letters.", "tagline": "",
                "genres": [{"name": "Animation"}, {"name": "Drama"}], "vote_average": 8.63, "vote_count": 100,
                "poster_path": "/poster_default.jpg", "backdrop_path": "/backdrop_default.jpg",
                "spoken_languages": [{"iso_639_1": "ja"}],
                "seasons": [{"season_number": 0, "episode_count": 1, "name": "Specials", "poster_path": None},
                            {"season_number": 1, "episode_count": 13, "name": "Season 1", "poster_path": "/season1_poster.jpg"},
                            {"season_number": 2, "episode_count": 2, "name": "Season 2", "poster_path": None}],
                "external_ids": {"imdb_id": "tt7078180"},
                "images": {
                    "posters": [{"file_path": "/poster_ja.jpg", "iso_639_1": "ja", "vote_average": 9},
                                {"file_path": "/poster_en.jpg", "iso_639_1": "en", "vote_average": 5}],
                    "backdrops": [{"file_path": "/backdrop_text.jpg", "iso_639_1": "en", "vote_average": 9},
                                  {"file_path": "/backdrop_plain.jpg", "iso_639_1": None, "vote_average": 5}],
                    "logos": [{"file_path": "/logo_svg.svg", "iso_639_1": "en", "vote_average": 10},
                              {"file_path": "/logo_jpg.jpg", "iso_639_1": "en", "vote_average": 9},
                              {"file_path": "/logo_png.png", "iso_639_1": "en", "vote_average": 3},
                              {"file_path": "/logo_ja.png", "iso_639_1": "ja", "vote_average": 8}]},
                "aggregate_credits": {"cast": [
                    {"id": 7, "name": "Yui Ishikawa", "profile_path": "/actor_7.jpg", "order": 0,
                     "roles": [{"character": "Violet Evergarden (voice)", "episode_count": 13}]},
                    {"id": 8, "name": "Daisuke Namikawa", "profile_path": None, "order": 1,
                     "roles": [{"character": "Gilbert", "episode_count": 3}, {"character": "Other", "episode_count": 1}]}]},
            })
        if path.startswith("/tv/70593/season/"):
            n = int(path.rsplit("/", 1)[1])
            cnt = {0: 1, 1: 13, 2: 2}[n]
            return j({"episodes": [{"episode_number": e, "name": f"S{n}E{e} name", "overview": f"plot {n}x{e}",
                                    "still_path": f"/still_{n}_{e}.jpg", "air_date": "2018-01-11", "runtime": 24,
                                    "vote_average": 8.0} for e in range(1, cnt + 1)]})
        if path == "/movie/500":
            return j({"id": 500, "title": "Violet Evergarden: Eternity and the Auto Memory Doll", "original_language": "ja",
                      "release_date": "2019-09-06", "overview": "Movie plot", "genres": [{"name": "Drama"}],
                      "vote_average": 8.2, "vote_count": 10, "poster_path": "/m_poster.jpg", "backdrop_path": "/m_back.jpg",
                      "imdb_id": "tt9999999", "spoken_languages": [{"iso_639_1": "ja"}, {"iso_639_1": "en"}],
                      "external_ids": {"imdb_id": "tt9999999"}, "images": {},
                      "credits": {"cast": [{"id": 9, "name": "Someone", "character": "Violet (voice)", "order": 0, "profile_path": None}]}})
        if path.startswith("/find/"):
            return j({"tv_results": [], "movie_results": [{"id": 500}]} if path.endswith("tt9999999") else
                      {"tv_results": [{"id": 70593}], "movie_results": []})
        return 404, {}, b"{}"


def catalogue():
    items = {}
    ids = []
    for e in range(1, 15):          # 14 files in Season 1: the last one is absolute 14 (= S2E1)
        iid = f"e{e:012x}"
        items[iid] = {"id": iid, "kind": "episode", "root": "r", "season": 1, "episode": e, "title": None, "art": {}}
        ids.append(iid)
    movie = {"id": "m" + "a" * 12, "kind": "movie", "root": "r", "title": "Eternity and the Auto Memory Doll",
             "year": None, "show_id": "s" + "b" * 12, "art": {}, "external": {}}
    items[movie["id"]] = movie
    indie = {"id": "m" + "c" * 12, "kind": "movie", "root": "r", "title": "Some YouTube Video", "year": 2020, "art": {}}
    items[indie["id"]] = indie
    show = {"id": "s" + "b" * 12, "title": "Violet Evergarden", "year": None, "root": "r", "folder": "VE",
            "seasons": [{"season": 1, "title": "Season 1", "items": ids}], "extras": [], "movies": [movie["id"]],
            "art": {"poster": {"root": "r", "path": "x"}}, "external": {}, "plot": None, "genres": [], "cast": []}
    return {"items": items, "shows": {show["id"]: show}, "movies": [movie["id"], indie["id"]]}, show, movie, indie, ids


tmp = tempfile.mkdtemp()
cat, show, movie, indie, ids = catalogue()
fake = FakeTmdb()
sleeps = []
client = wm.TmdbClient(api_key="KEY123", access_token="", http=fake, min_interval=0, sleep=sleeps.append)
cache = wm.ImageCache(os.path.join(tmp, "cache"))
store = wm.MetaStore(os.path.join(tmp, "meta.json"))

# --- transport
check("no credentials: refuses to ask", not wm.TmdbClient(http=fake).configured)
try:
    wm.TmdbClient(http=fake).get("/x")
    check("no credentials: raises", False)
except wm.TmdbError as exc:
    check("no credentials: raises 401", exc.status == 401)
fake.throttle_once = True
client.get("/search/tv", query="violet")
check("429 is waited out and retried", sleeps and sleeps[0] >= 0.5 and len(fake.calls) >= 2)
check("API key goes as a parameter without a token", fake.calls[-1][1].get("api_key") == "KEY123")
c2 = wm.TmdbClient(access_token="TOK", http=fake, min_interval=0)
c2.get("/search/tv", query="x")
check("access token goes as a Bearer header, not in the URL", fake.calls[-1][2].get("Authorization") == "Bearer TOK"
      and "api_key" not in fake.calls[-1][1])
check("image path with ../ is refused", client.image("w500", "/../etc/passwd") is None)

# --- matching helpers
check("title match: exact", wm.title_similarity("Violet Evergarden", "violet evergarden!") == 1.0)
check("title match: unrelated", wm.title_similarity("Gate", "Violet Evergarden") == 0.0)
check("parse input: imdb", wm.parse_match_input("https://www.imdb.com/title/tt0903747/") == {"imdb": "tt0903747"})
check("parse input: tmdb url", wm.parse_match_input("https://www.themoviedb.org/tv/1396-breaking-bad") == {"type": "tv", "tmdb_id": 1396})
check("parse input: bare number", wm.parse_match_input("603") == {"type": None, "tmdb_id": 603})
check("parse input: junk", wm.parse_match_input("hello") is None)

# --- anime numbering
counts = {"0": 1, "1": 13, "2": 2}
check("numbering: direct", wm.map_episode(counts, 1, 5) == (1, 5))
check("numbering: absolute in season 1", wm.map_episode(counts, 1, 14) == (2, 1))
check("numbering: season folder that keeps counting", wm.map_episode(counts, 2, 15) == (2, 2))
check("numbering: beyond the end", wm.map_episode(counts, 1, 40) is None)
check("numbering: one TMDb season split into two folders", wm.map_episode({"1": 24}, 2, 1, {1: 12, 2: 12}) == (1, 13)
      and wm.map_episode({"1": 24}, 2, 12, {1: 12, 2: 12}) == (1, 24))
check("numbering: specials", wm.map_episode(counts, 0, 1) == (0, 1))

# --- the run
stats = wm.run(cat, store, client, cache)
check("run: show and movie matched, the unknown video not", stats["matched"] == 2 and stats["unmatched"] == 1, str(stats))
rec = store.record(show["id"])
check("show: tmdb id and imdb id", rec["tmdb_id"] == 70593 and rec["imdb_id"] == "tt7078180")
check("show: genres, rating", rec["genres"] == ["Animation", "Drama"] and rec["rating_tmdb"] == 8.6)
check("show: languages for the track preferences", rec["languages"] == {"original": "ja", "spoken": ["ja"]})
check("show: textless backdrop preferred", rec["art"]["backdrop"].startswith("backdrop-") and
      cache.path(show["id"], rec["art"]["backdrop"]) is not None)
check("logo: png preferred over higher-voted jpg/svg",
      any(u.endswith("/logo_png.png") or "logo_png" in u for u, _, _ in fake.calls) and rec["art"]["logo"].endswith(".png"))
check("poster: english preferred", any(u.endswith("/poster_en.jpg") for u, _, _ in fake.calls)
      and not any(u.endswith("/poster_ja.jpg") for u, _, _ in fake.calls))
check("svg logo never fetched", not any(u.endswith(".svg") for u, _, _ in fake.calls))
check("cast: voice flag and the role cleaned", rec["cast"][0] == {"name": "Yui Ishikawa", "role": "Violet Evergarden", "voice": True,
                                                                  "photo": rec["cast"][0]["photo"]} and rec["cast"][0]["photo"])
check("cast: most-played role chosen, no photo kept as none", rec["cast"][1]["role"] == "Gilbert" and not rec["cast"][1]["photo"])
check("episodes: absolute 14 is S2E1, both seasons fetched", "1:5" in rec["episodes"] and "2:1" in rec["episodes"])
check("episodes: unwanted ones are not stored", "1:13" in rec["episodes"] and "2:2" not in rec["episodes"])
mrec = store.record(movie["id"])
check("movie in a show folder matched through the show's name", mrec and mrec["tmdb_id"] == 500 and mrec["type"] == "movie")
check("movie: imdb id from the details", mrec["imdb_id"] == "tt9999999")
check("unmatched is remembered, not retried at once", indie["id"] in store.misses())
n_before = len(fake.calls)
stats = wm.run(cat, store, client, cache)
check("second run: nothing fetched again", len(fake.calls) == n_before and stats["skipped"] == 3, str(stats))

# --- keyed by id, not by path: the stored data has no paths
raw = json.dumps(store.records())
check("records hold no catalogue paths", '"path"' not in raw and "VE/" not in raw)

# --- overlay
view = {"items": cat["items"], "shows": cat["shows"], "movies": cat["movies"], "progress": {}}
ov = wm.overlay(view, store)
s2 = ov["shows"][show["id"]]
check("overlay: backdrop, logo url", s2["art"]["backdrop_url"].startswith(f"/api/watch/art/{show['id']}/")
      and s2["art"]["logo_url"].endswith(".png"))
check("overlay: catalogue's own sidecar art kept", s2["art"]["poster"] == {"root": "r", "path": "x"})
check("overlay: rating falls back to TMDb without IMDb", s2["rating"] == 8.6)
check("overlay: cast photo is a served url", s2["cast"][0]["photo"].startswith("/api/watch/art/"))
check("overlay: languages and external ids", s2["languages"]["original"] == "ja" and s2["external"]["imdb"] == "tt7078180")
e5 = ov["items"][ids[4]]
check("overlay: episode still, plot and name", e5["art"]["thumb_url"].startswith("/api/watch/art/") and e5["plot"] == "plot 1x5"
      and e5["title"] == "S1E5 name")
e14 = ov["items"][ids[13]]
check("overlay: absolute episode 14 gets S2E1's data", e14["ep_name"] == "S2E1 name")
check("overlay: the catalogue is not modified", "backdrop_url" not in cat["shows"][show["id"]]["art"]
      and cat["items"][ids[4]].get("plot") is None)
check("overlay: the unmatched movie is untouched", ov["items"][indie["id"]] is cat["items"][indie["id"]])
check("overlay: no records, same view", wm.overlay(view, wm.MetaStore(os.path.join(tmp, "empty.json"))) is view)

# --- IMDb ratings
ratings = os.path.join(tmp, "cache2", "imdb", "title.ratings.tsv.gz")


def fake_download(url, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with gzip.open(dest, "wt", encoding="utf-8") as f:
        f.write("tconst\taverageRating\tnumVotes\ntt7078180\t8.5\t45000\ntt0000001\t5.7\t2000\n")
    return True


imdb = wm.ImdbRatings(os.path.join(tmp, "cache2"), download=fake_download)
check("imdb: lookup only wanted ids", imdb.refresh() and imdb.lookup({"tt7078180", "tt9999999"}) == {"tt7078180": (8.5, 45000)})
wm.apply_imdb(store, imdb)
ov = wm.overlay(view, store)
check("overlay: IMDb rating wins, TMDb kept", ov["shows"][show["id"]]["rating"] == 8.5
      and ov["shows"][show["id"]]["ratings"]["tmdb"] == 8.6 and ov["shows"][show["id"]]["ratings"]["imdb_votes"] == 45000)
check("imdb: fresh file is not downloaded again", imdb.refresh() and imdb.updated() is not None)

# --- manual match survives a rerun, and replaces the images
store.set_manual(indie["id"], {"type": "movie", "tmdb_id": 500}, by="admin")
stats = wm.run(cat, store, client, cache, only={indie["id"]})
check("manual match: fetched and marked manual", store.record(indie["id"])["matched"] == "manual" and stats["matched"] == 1)
wm.run(cat, store, client, cache, force=False)
check("manual match: kept by later runs", store.record(indie["id"])["tmdb_id"] == 500 and store.record(indie["id"])["matched"] == "manual")
store.set_manual(show["id"], {"type": "tv", "tmdb_id": 70593}, by="admin")
check("manual on a show with the same id is not refetched needlessly",
      not wm._needs(store.record(show["id"]), None, store.manual(show["id"]), "tv", [], 1e12 and store.record(show["id"])["fetched"] + 10, False))
check("a manual change of id forces a fetch",
      wm._needs(store.record(show["id"]), None, {"type": "tv", "tmdb_id": 1}, "tv", [], store.record(show["id"])["fetched"] + 10, False))

# --- bad credentials stop the run
class Denied(FakeTmdb):
    def __call__(self, url, params=None, headers=None):
        return 401, {}, b"{}"


bad = wm.TmdbClient(api_key="x", http=Denied(), min_interval=0, sleep=lambda s: None)
st = wm.run(cat, wm.MetaStore(os.path.join(tmp, "bad.json")), bad, cache)
check("401 stops after the first title", st["errors"] == 1 and "401" in (st["error"] or ""), str(st))

# --- masking
check("mask hides the middle", wm.mask("abcdef1234567890") == "abc" + "•" * 8 + "890" and wm.mask("") == "")

# --- file names from the web are never trusted
check("cache: path traversal refused", cache.path(show["id"], "../meta.json") is None)
try:
    cache.dir("../x")
    check("cache: bad owner refused", False)
except ValueError:
    check("cache: bad owner refused", True)

# --- 4K upscaling and display sizes (real small images, a fake worker)
from PIL import Image  # noqa: E402

ustore = wm.MetaStore(os.path.join(tmp, "up.json"))
ucache = wm.ImageCache(os.path.join(tmp, "upcache"))
OW_A, OW_P = "s" + "1" * 12, "m" + "2" * 12
os.makedirs(ucache.dir(OW_A))
os.makedirs(ucache.dir(OW_P))


def make(owner, name, size):
    Image.new("RGB", size, (200, 30, 30)).save(os.path.join(ucache.dir(owner), name))


make(OW_A, "poster-aaaaaaaao.jpg", (1000, 1500))
make(OW_A, "backdrop-bbbbbbbbo.jpg", (4000, 2250))        # already 4K: left alone
make(OW_A, "still1x1-cccccccco.jpg", (1920, 1080))
make(OW_P, "poster-ddddddddo.jpg", (800, 1200))
ustore.put(OW_A, {"v": 2, "genres": ["Animation"], "art": {"poster": "poster-aaaaaaaao.jpg", "backdrop": "backdrop-bbbbbbbbo.jpg"},
                  "episodes": {"1:1": {"still": "still1x1-cccccccco.jpg"}}})
ustore.put(OW_P, {"v": 2, "genres": ["Drama"], "art": {"poster": "poster-ddddddddo.jpg"}})
todo, done = wm.pending_upscales(ustore, ucache)
check("upscale: only images under 3840 px are pending", {(o, n) for o, n, _, _ in todo} ==
      {(OW_A, "poster-aaaaaaaao.jpg"), (OW_A, "still1x1-cccccccco.jpg"), (OW_P, "poster-ddddddddo.jpg")} and done == 1, str(todo))
check("upscale: anime first, then photo, one model at a time", [k for _, _, k, _ in todo] == ["anime", "anime", "photo"])
calls = []


def fake_worker(src, kind, size, target):
    calls.append((kind, size, target))
    out = os.path.join(tmp, f"w{len(calls)}.webp")
    Image.new("RGB", target, (10, 10, 10)).save(out)
    return out


st = {}
wm.run_upscales(ustore, ucache, fake_worker, lambda: True, st, pause=0, sleep=lambda s: None)
check("upscale: nothing is sent while interactive upscales are queued", not calls and st["waiting"])
st = {}
wm.run_upscales(ustore, ucache, fake_worker, lambda: False, st, pause=0, sleep=lambda s: None)
check("upscale: three jobs, target is 3840 on the longer side", len(calls) == 3 and calls[0][2] == (2560, 3840)
      and calls[1][2] == (3840, 2160), str(calls))
up = ucache.best(OW_A, "poster-aaaaaaaao.jpg")
check("upscale: the upscaled copy is served, the master stays", up.endswith("poster-aaaaaaaao.up.webp")
      and os.path.isfile(ucache.path(OW_A, "poster-aaaaaaaao.jpg")))
check("upscale: nothing is pending afterwards", wm.pending_upscales(ustore, ucache)[0] == [] and st["done"] == 4, str(st))
v = ucache.variant(OW_A, "poster-aaaaaaaao.jpg", 380)
check("variant: 400 px wide copy of the upscaled image, kept", v.endswith("poster-aaaaaaaao.w400.jpg") and Image.open(v).width == 400)
ucache.prune(OW_A, {"poster-aaaaaaaao.jpg", "backdrop-bbbbbbbbo.jpg", "still1x1-cccccccco.jpg"})
check("prune: a kept master's upscaled and sized copies stay", os.path.isfile(up) and os.path.isfile(v))
ucache.prune(OW_A, {"backdrop-bbbbbbbbo.jpg"})
check("prune: a dropped master takes its copies along", not os.path.isfile(up) and not os.path.isfile(v))


def failing(src, kind, size, target):
    raise RuntimeError("worker down")


make(OW_P, "poster-eeeeeeeeo.jpg", (500, 750))
ustore.put(OW_P, {"v": 2, "genres": [], "art": {"poster": "poster-eeeeeeeeo.jpg"}})
st = {}
wm.run_upscales(ustore, ucache, failing, lambda: False, st, pause=0, sleep=lambda s: None)
check("upscale: a failure is remembered and not retried at once", st["failed"] >= 1 and
      not any(n == "poster-eeeeeeeeo.jpg" for _, n, _, _ in wm.pending_upscales(ustore, ucache)[0]))

print("\n" + ("%d FAILED: %s" % (len(FAILED), FAILED) if FAILED else "ALL PASS"))
sys.exit(1 if FAILED else 0)
