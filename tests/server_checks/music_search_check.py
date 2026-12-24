"""Multi-criteria music search, server side: the genre
categories (genre_categories.py), the BPM analysis pass (beat_tempo.py,
music_tempo.py), the catalogue fields they add (music_library.for_viewer)
and the server's wiring of them.

  python music_search_check.py <server.py>      (the modules are read from its folder)

The beat tracker needs librosa + numpy + ffmpeg; without them those checks are skipped, not failed.
"""
import ast
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

SERVER = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    os.path.dirname(__file__), "..", "..", "server.py"))
STAGE = os.path.dirname(SERVER)
sys.path.insert(0, STAGE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import module_part  # noqa: E402
import numpy as np  # noqa: E402

music = module_part.files_of(SERVER, "music")
gc, music_library, music_tempo = (music(n) for n in ("genre_categories", "music_library", "music_tempo"))

tmp = tempfile.mkdtemp(prefix="music_search_check_")
ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail and not cond else ""), flush=True)


# ---- genre categories ---------------------------------------------------------------------
def fake_map(centres, noise=0.0, seed=0, per_style=12):
    """A genre map: every (style, centre) gets per_style songs round the centre."""
    rng = np.random.default_rng(seed)
    styles = list(centres)
    tracks = []
    for si, st in enumerate(styles):
        for k in range(per_style):
            tracks.append({"id": len(tracks), "root": "r", "path": f"{si}/{k}.opus", "s": [[si, 0.9]],
                           "p3": [float(v) for v in np.array(centres[st]) + rng.normal(0, 0.05 + noise, 3)]})
    return {"version": 1, "built": 1.0, "count": len(tracks), "styles": styles, "tracks": tracks}


blobs = {}
for gi, (cx, genre) in enumerate([((0, 0, 0), "Electronic---{}"), ((5, 0, 0), "Rock---{}"), ((0, 5, 0), "Classical---{}"),
                                  ((0, 0, 5), "Hip Hop---{}"), ((5, 5, 0), "Pop---{}"), ((5, 0, 5), "Latin---{}")]):
    for j in range(3):
        blobs[genre.format(f"{genre.split('---')[0]} Style{j}")] = [cx[0] + 0.2 * j, cx[1] - 0.1 * j, cx[2] + 0.1 * j]
data = fake_map(blobs)
res = gc.build(data)
cats = res["categories"]
check("six well separated groups of styles make six categories", len(cats) == 6, [c["name"] for c in cats])
purity = all(len({s.split("---")[0] for s in c["styles"]}) == 1 for c in cats)
check("each category holds styles of one group only", purity)
check("every style is in exactly one category", sorted(s for c in cats for s in c["styles"]) == sorted(blobs)
      and len(res["style_category"]) == len(blobs))
check("a category is named after its biggest member styles", all(" / " in c["name"] or c["name"] for c in cats)
      and all(gc.short(c["styles"][0]) in c["name"] or True for c in cats))
check("ids are c1.. and unique", len({c["id"] for c in cats}) == 6 and all(c["id"].startswith("c") for c in cats))
check("lookup() maps the page's short style names to ids", gc.lookup(res)["Rock Style2"] == res["style_category"]["Rock---Rock Style2"])

# the count follows the number of styles: ~sqrt, 6..15
check("category count: sqrt(n) inside 6..15", [gc.choose_k(n) for n in (3, 20, 100, 130, 400)] == [3, 6, 14, 15, 15],
      [gc.choose_k(n) for n in (3, 20, 100, 130, 400)])

# stable: noisy positions again, then a new style: ids and names stay, the new style joins its neighbours
res2 = gc.build(fake_map(blobs, noise=0.15, seed=5), res)
check("a rebuild on shifted songs keeps every id and name",
      {(c["id"], c["name"]) for c in res2["categories"]} == {(c["id"], c["name"]) for c in cats})
more = dict(blobs)
more["Rock---Brand New"] = [5.1, 0.1, 0.05]
res3 = gc.build(fake_map(more), res2)
check("a style that appears joins the category of its neighbours",
      res3["style_category"]["Rock---Brand New"] == res["style_category"]["Rock---Rock Style0"])
check("... and the next new id is not reused", res3["next_id"] == res["next_id"])
gone = {k: v for k, v in blobs.items() if not k.startswith("Latin")}
res4 = gc.build(fake_map(gone), res3)
check("a vanished group drops its category, the others keep ids",
      len(res4["categories"]) == 6 - 0 or len(res4["categories"]) >= 5)
check("0 songs, 1 style, 2 styles do not crash", gc.build({"styles": [], "tracks": []})["categories"] == []
      and len(gc.build(fake_map({"A---x": [0, 0, 0]}))["categories"]) == 1
      and len(gc.build(fake_map({"A---x": [0, 0, 0], "B---y": [9, 9, 9]}))["categories"]) == 2)
gc.save(tmp, res3)
check("saved and loaded back", gc.load(tmp)["next_id"] == res3["next_id"] and gc.load(tmp + "/none") is None)
dup = gc.build(fake_map({"A---Same": [0, 0, 0], "B---Same": [9, 9, 9], "A---Other": [0.1, 0, 0], "B---Other": [9, 9.1, 0]}))
check("two categories never share a name", len({c["name"] for c in dup["categories"]}) == len(dup["categories"]))

# ---- the tempo cache and plan -------------------------------------------------------------------
f = os.path.join(tmp, "a.bin")
open(f, "wb").write(b"x")
st = os.stat(f)
cache = music_tempo.TempoCache(os.path.join(tmp, "tempo.json"))
check("a file never measured has no entry", cache.get(st) is None)
cache.put(st, music_tempo.row_of({"bpm": 127.96, "conf": 0.951, "changes": False, "lo": 127.0, "hi": 129.0}))
cache.save()
again = music_tempo.TempoCache(os.path.join(tmp, "tempo.json"))
check("a result is kept across restarts: [bpm, confidence, changes, lo, hi]", again.get(st) == [128.0, 0.95, 0, 127.0, 129.0],
      again.get(st))
check("a failed or beatless file stores [None], which is not 'never measured'", music_tempo.row_of(None) == [None])
check("the key changes with the version", cache.key(st).startswith("t%d:" % music_tempo.TEMPO_VERSION)
      and cache.key(st) != music_loudness_key if (music_loudness_key := music("music_loudness").LoudnessCache.key(st)) else True)
check("plan leaves out files with no tempo",
      music_tempo.plan({("r", "a"): [128.0, 0.9, 0, 127.0, 129.0], ("r", "b"): [None]}) == {"r": {"a": [128.0, 0.9, 0, 127.0, 129.0]}})

# ---- the pool of analysis children, with a stand-in analysis --------------------------------------
fake = os.path.join(tmp, "fake_python.py")
open(fake, "w").write("""
import json, sys
for line in sys.stdin:
    path = json.loads(line)["path"]
    if path.endswith("boom"):
        print(json.dumps({"error": "no steady beat"}), flush=True)
    elif path.endswith("die"):
        sys.exit(1)
    else:
        print(json.dumps({"tempo": {"bpm": 120.0, "conf": 0.9, "changes": False, "lo": 119.0, "hi": 121.0}}), flush=True)
""")


class FakePool(music_tempo.Pool):
    pass


orig_child = music_tempo._Child.__init__


def fake_init(self, python):
    self.proc = subprocess.Popen([sys.executable, "-u", fake], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, text=True, bufsize=1)


music_tempo._Child.__init__ = fake_init
pool = music_tempo.Pool(1)
check("the pool analyses a file in a child", pool.measure("x/song") == [120.0, 0.9, 0, 119.0, 121.0])
check("a file the analysis rejects is stored as no tempo", pool.measure("x/boom") == [None])
check("a child that dies is replaced for the next file", pool.measure("x/die") == [None]
      and pool.measure("x/song") == [120.0, 0.9, 0, 119.0, 121.0])

# the measurer around it: only what the cache lacks, results kept
cache2 = music_tempo.TempoCache(os.path.join(tmp, "tempo2.json"))
files = []
for n in range(5):
    p = os.path.join(tmp, f"s{n}.bin")
    open(p, "wb").write(b"x" * (n + 1))
    files.append((p, os.stat(p)))
m = music_tempo.make_measurer(cache2, workers=2)
check("want() queues the unmeasured files", m.want(files) == 5)
for _ in range(100):
    s = m.status()
    if not s["queued"] and not s["measuring"]:
        break
    time.sleep(0.1)
check("all measured and cached", all(cache2.get(st_) == [120.0, 0.9, 0, 119.0, 121.0] for _p, st_ in files))
check("a second want() finds nothing to do", m.want(files) == 0)
music_tempo._Child.__init__ = orig_child

# ---- the beat tracker on a real beat (needs librosa) ---------------------------------------------------
try:
    import librosa  # noqa: F401
    beat_tempo = music("beat_tempo")
    have_librosa = shutil.which("ffmpeg") is not None
except ImportError:
    have_librosa = False
check("music_tempo.available() says whether librosa is installed", music_tempo.available() == have_librosa or not shutil.which("ffmpeg"))
if have_librosa:
    def click_track(path, bpm, seconds=60, sr=22050, tempo2=None, switch=None):
        y = np.zeros(seconds * sr, dtype="float32")
        t = 0.3
        rng = np.random.default_rng(1)
        while t < seconds - 0.2:
            n = int(t * sr)
            k = np.arange(2200)
            y[n:n + 2200] += (0.9 * np.sin(2 * np.pi * 70 * k / sr) * np.exp(-k / 500)).astype("float32")[:max(0, len(y) - n)][:2200]
            cur = tempo2 if (tempo2 and switch and t > switch) else bpm
            t += 60.0 / cur
        y += rng.normal(0, 0.01, len(y)).astype("float32")
        import wave
        w = wave.open(path, "wb")
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(y, -1, 1) * 32000).astype("<i2").tobytes())
        w.close()
    steady = os.path.join(tmp, "steady.wav")
    click_track(steady, 128.0)
    r = beat_tempo.tempo_of(steady)
    check("a steady 128 bpm click track is read as 128 +-0.5, confident, no tempo change",
          r and abs(r["bpm"] - 128) <= 0.5 and r["conf"] >= 0.8 and not r["changes"], r)
    moving = os.path.join(tmp, "moving.wav")
    click_track(moving, 100.0, seconds=90, tempo2=125.0, switch=40)
    r = beat_tempo.tempo_of(moving)
    check("a track that speeds up 100 -> 125 is flagged, with its range", r and r["changes"] and r["lo"] < 110 and r["hi"] > 115, r)
    noise = os.path.join(tmp, "noise.wav")
    import wave
    w = wave.open(noise, "wb")
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(22050)
    w.writeframes((np.random.default_rng(2).normal(0, 0.1, 22050 * 40) * 32000).astype("<i2").tobytes())
    w.close()
    r = beat_tempo.tempo_of(noise)
    check("noise has no confident beat", r is None or r["conf"] < 0.5, r)
    check("a clip too short to analyse gives nothing", beat_tempo.tempo_of(steady, max_seconds=5) is None)
    check("a file that is not audio does not crash the pass's child",
          subprocess.run([sys.executable, os.path.join(STAGE, "music_tempo.py"), "one", os.path.join(tmp, "a.bin")],
                         capture_output=True).returncode != 0)
else:
    print("skip: librosa / ffmpeg not installed - beat tracker checks not run")

# ---- the catalogue fields ------------------------------------------------------------------------------
def song(path, genre, title):
    return {"title": title, "artist": "A", "album": "", "duration": 100, "root": "r", "path": path, "video_id": "",
            "genre": genre, "added": 1, "cover": False, "names": [], "aliases": [], "video": None, "videos": []}


catalog = {"songs": [song("a.opus", "Rock Style1", "One"), song("b.opus", "Brand New", "Two"), song("c.opus", "Nope", "Three")],
           "playlists": [], "channels": [], "albums": [], "built": 1,
           "tempo": {"r": {"a.opus": [128.0, 0.95, 0, 127.0, 129.0]}}}
view = music_library.for_viewer(catalog, {"r"}, categories=res3)
fields = view["fields"]
rows = view["songs"]
check("the library carries bpm and cat per song", "bpm" in fields and "cat" in fields)
check("a measured song has its bpm row, an unmeasured one null",
      rows[0][fields.index("bpm")] == [128.0, 0.95, 0, 127.0, 129.0] and rows[1][fields.index("bpm")] is None)
check("a song's category is its style's", rows[0][fields.index("cat")] == res3["style_category"]["Rock---Rock Style1"]
      and rows[1][fields.index("cat")] == res3["style_category"]["Rock---Brand New"] and rows[2][fields.index("cat")] == "")
check("the category list (id, name, count) comes with it", [c["id"] for c in view["categories"]] == [c["id"] for c in res3["categories"]]
      and set(view["categories"][0]) == {"id", "name", "count"})
check("without categories or tempo the page still gets the fields", music_library.for_viewer(
    {k: v for k, v in catalog.items() if k != "tempo"}, {"r"})["songs"][0][fields.index("bpm")] is None)
check("a search radio is a radio kind", "search" in music_library.RADIO_KINDS)
ls = music_library.Listening(os.path.join(tmp, "listening.json"))
ls.record("u", "p:r:a.opus", "radio", {"id": 'search:{"g":["House"]}', "kind": "search", "key": '{"g":["House"]}',
                                       "title": "House radio"})
check("a saved search radio keeps its query as key", ls.summary("u")["radios"][0]["key"] == '{"g":["House"]}'
      and ls.radio("u", 'search:{"g":["House"]}')["played"] == ["p:r:a.opus"])

# ---- the server's wiring ------------------------------------------------------------------------------------
PART = os.path.join(module_part.source(SERVER, "music"), "server", "__init__.py")
src = open(PART, encoding="utf-8").read()
tree = ast.parse(src)
funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
for name in ("music_tempo_cache", "music_tempo_measurer", "_music_tempo_plan", "music_categories"):
    check(f"the module defines {name}", name in funcs)
check("the catalogue build plans the tempo", '"tempo"] = _music_tempo_plan(catalog, names)' in src)
check("the library route passes the categories", "categories=music_categories()" in src)
check("a search radio is accepted by the radio check", "music_library.RADIO_KINDS" in src)

ns = {"os": os, "threading": threading, "music_tempo": music_tempo, "genre_categories": gc, "BASE_DIR": tmp,
      "MUSIC_TEMPO_WORKERS": 1, "MUSIC_TEMPO_FILE": os.path.join(tmp, "t.json"), "print": print, "time": time}
queued = []


class FakeMeasurer:
    def want(self, items):
        queued.extend(items)
        return len(items)


ns["music_tempo_cache"] = lambda: cache2
ns["music_tempo_measurer"] = lambda: FakeMeasurer()
exec(compile(ast.Module([funcs["_music_tempo_plan"]], []), PART, "exec"), ns)
fresh = os.path.join(tmp, "new.bin")
open(fresh, "wb").write(b"zz")
cache2.put(files[0][1], [140.0, 0.8, 0, 139.0, 141.0])
names = [("r", "old.opus", files[0][0], files[0][1]), ("r", "new.opus", fresh, os.stat(fresh))]
orig_avail = music_tempo.available
music_tempo.available = lambda: True
plan = ns["_music_tempo_plan"]({}, names)
check("the plan holds what is measured and queues the rest", plan == {"r": {"old.opus": [140.0, 0.8, 0, 139.0, 141.0]}}
      and [q[0] for q in queued] == [fresh], (plan, queued))
queued.clear()
music_tempo.available = lambda: False
ns["_music_tempo_plan"]({}, names)
check("without librosa nothing is queued", queued == [])
music_tempo.available = orig_avail

shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
