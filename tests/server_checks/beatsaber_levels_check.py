"""Beat Saber levels for the music page (beatsaber_levels.py): the routes through Flask's test client with
a stub resolver and short synthetic tracks, the real generator run as a child process, the level cache, packs,
failures and access rules. Nothing outside the temp directory is touched.
Needs ffmpeg/ffprobe on PATH plus librosa, numpy and soundfile; without them the checks are skipped.

  python beatsaber_levels_check.py [server.py | dir containing beatsaber_levels.py]
"""
import ast
import io
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(HERE))
SRC = os.path.dirname(os.path.abspath(SRC)) if os.path.isfile(SRC) else SRC   # run_all.sh passes the staged server.py
sys.path.insert(0, SRC)

try:
    import numpy as np
    import soundfile
    import beatsaber_gen as bg
    import beatsaber_levels as bl
    from flask import Flask
except ImportError as e:
    print("skip: %s" % e)
    sys.exit(0)

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail and not cond else ""), flush=True)


if not bl.available():
    print("skip: librosa / ffmpeg are not installed here")
    sys.exit(0)

tmp = tempfile.mkdtemp(prefix="beatsaber_levels_check_")


def song(name, bpm, seconds=16, sr=44100):
    """Kick on every beat, a snare on every second one: enough for a level."""
    y = np.zeros(int((seconds + 1) * sr), dtype="float32")
    x = np.arange(int(0.09 * sr)) / sr
    kick = np.sin(2 * np.pi * 60 * x) * np.exp(-x * 40)
    snare = np.random.default_rng(2).standard_normal(len(x)) * np.exp(-x * 60) * 0.3
    t, i = 0.3, 0
    while t < seconds:
        j = int(t * sr)
        y[j:j + len(x)] += (kick + (snare if i % 2 else 0)).astype("float32")
        t += 60.0 / bpm
        i += 1
    path = os.path.join(tmp, name)
    soundfile.write(path, y * 0.8, sr)
    return path


files = {"a": song("a.wav", 120), "b": song("b.wav", 100), "c": song("c.wav", 140)}
songs = {"p:r:a": {"full": files["a"], "title": "Alpha Song", "artist": "The A's"},
         "p:r:b": {"full": files["b"], "title": "Beta", "artist": ""},
         "p:r:c": {"full": files["c"], "title": "Gamma: the \"third\"", "artist": "C/C"},
         "p:r:gone": {"full": os.path.join(tmp, "missing.wav"), "title": "Gone", "artist": "Nobody"}}
who = {"user": {"username": "alice", "role": "user"}}
asked = []


def resolve(user, refs):
    asked.append((user["username"], list(refs)))
    return {r: songs[r] for r in refs if r in songs}


app = Flask("check")
cache = os.path.join(tmp, "cache", "beatsaber")
jobs = bl.register(app, lambda: who["user"], resolve, cache, workers=2)
cl = app.test_client()


def start(refs):
    return cl.post("/api/music/beatsaber", json={"refs": refs})


def wait(job, limit=900):
    t0 = time.time()
    while time.time() - t0 < limit:
        st = cl.get("/api/music/beatsaber/" + job).get_json()
        if st["state"] != "running":
            return st
        time.sleep(0.5)
    return {"state": "timeout"}


# ---- access ----------------------------------------------------------------------------------
who["user"] = None
check("signed out: start is refused", start(["p:r:a"]).status_code == 401)
check("signed out: status is refused", cl.get("/api/music/beatsaber/x").status_code == 401)
check("signed out: download is refused", cl.get("/api/music/beatsaber/x/download").status_code == 401)
who["user"] = {"username": "alice", "role": "user"}
check("no refs: 400", start([]).status_code == 400)
check("refs of the wrong type: 400", cl.post("/api/music/beatsaber", json={"refs": [1, 2]}).status_code == 400)
check("more than %d songs: 400" % bl.MAX_PACK, start(["p:r:%d" % i for i in range(bl.MAX_PACK + 1)]).status_code == 400)
check("songs nobody may see: 404", start(["p:r:nothere"]).status_code == 404)
check("unknown job: 404", cl.get("/api/music/beatsaber/nope").status_code == 404)

# ---- one song --------------------------------------------------------------------------------
r = start(["p:r:a"])
check("one song: job started", r.status_code == 200 and r.get_json()["total"] == 1, r.get_data(as_text=True))
job1 = r.get_json()["job"]
check("a second job while one runs: 429", start(["p:r:b"]).status_code == 429)
who["user"] = {"username": "bob", "role": "user"}
check("another user cannot see the job", cl.get("/api/music/beatsaber/" + job1).status_code == 404)
check("another user cannot download it", cl.get("/api/music/beatsaber/%s/download" % job1).status_code == 404)
who["user"] = {"username": "alice", "role": "user"}
check("download before it is done: 404", cl.get("/api/music/beatsaber/%s/download" % job1).status_code == 404)
st = wait(job1)
check("one song: done, nothing failed", st["state"] == "done" and not st["failed"] and st["done"] == 1, json.dumps(st))
d = cl.get("/api/music/beatsaber/%s/download" % job1)
check("one song: a zip comes back named after the song", d.status_code == 200 and d.mimetype == "application/zip"
      and "Alpha Song" in d.headers.get("Content-Disposition", ""), d.headers.get("Content-Disposition"))
z = zipfile.ZipFile(io.BytesIO(d.data))
names = sorted(z.namelist())
check("one song: the level's files sit at the zip root", names == sorted(
    ["BPMInfo.dat", "Easy.dat", "Expert.dat", "ExpertPlus.dat", "Hard.dat", "Info.dat", "Normal.dat", "cover.png", "song.ogg"]), str(names))
check("one song: the zip is sound", z.testzip() is None)
out1 = os.path.join(tmp, "unpacked-a")
z.extractall(out1)
check("one song: the unpacked level validates", bg.validate_level(out1) == [], str(bg.validate_level(out1)))
info = json.load(open(os.path.join(out1, "Info.dat")))
check("one song: title and artist are in Info.dat", info["_songName"] == "Alpha Song" and info["_songAuthorName"] == "The A's")
check("one song: the tempo is the song's (%.1f)" % info["_beatsPerMinute"], abs(info["_beatsPerMinute"] - 120) < 2.0)

# ---- the cache -------------------------------------------------------------------------------
cached = sorted(f for f in os.listdir(cache) if f.endswith(".zip"))
check("the level is cached as one zip", len(cached) == 1, str(cached))
mtime = os.path.getmtime(os.path.join(cache, cached[0]))
calls = []
real_generate = bl.Builder._generate
bl.Builder._generate = lambda self, *a, **k: (calls.append(a), real_generate(self, *a, **k))[1]
time.sleep(0.05)
st = wait(start(["p:r:a"]).get_json()["job"])
check("same song again: served from the cache, the generator did not run", st["state"] == "done" and not calls, str(calls))
check("same song again: cache file not rebuilt", os.path.getmtime(os.path.join(cache, cached[0])) >= mtime
      and len([f for f in os.listdir(cache) if f.endswith(".zip")]) == 1)
st0 = os.stat(files["a"])
k1 = bl.level_key(st0, "Alpha Song", "The A's")
check("key: changes with the title", k1 != bl.level_key(st0, "Alpha Song 2", "The A's"))
check("key: changes with the artist", k1 != bl.level_key(st0, "Alpha Song", "Someone"))
version = bg.GEN_VERSION
bg.GEN_VERSION = version + 1
k2 = bl.level_key(st0, "Alpha Song", "The A's")
bg.GEN_VERSION = version
check("key: changes with the generator version", k1 != k2)
os.utime(files["a"], (time.time() + 5, time.time() + 5))
check("key: changes with the file's version", k1 != bl.level_key(os.stat(files["a"]), "Alpha Song", "The A's"))
who_calls = len(calls)

# ---- a pack, with a song that is gone and one cached ---------------------------------------------
who["user"] = {"username": "alice", "role": "user"}
r = start(["p:r:a", "p:r:b", "p:r:gone", "p:r:c", "p:r:b", "p:r:unknown"])
check("pack: a duplicate ref is dropped, an unknown one counted as skipped (4 songs, 1 skipped)", r.get_json()["total"] == 4 and r.get_json()["skipped"] == 1,
      r.get_data(as_text=True))
st = wait(r.get_json()["job"])
check("pack: done with one failure that names the song", st["state"] == "done" and len(st["failed"]) == 1
      and st["failed"][0]["title"] == "Gone" and "gone" in st["failed"][0]["error"], json.dumps(st))
check("pack: three levels in it", st["levels"] == 3 and st["name"] == "Beat Saber pack (3 songs).zip", json.dumps(st))
d = cl.get("/api/music/beatsaber/%s/download" % r.get_json()["job"])
z = zipfile.ZipFile(io.BytesIO(d.data))
d.close()                                   # send_file keeps the file open until the response is closed (Windows cannot delete it)
folders = sorted({n.split("/")[0] for n in z.namelist()})
check("pack: one folder per level, readable and unique", len(folders) == 3 and len(set(folders)) == 3 and all("-" in f for f in folders), str(folders))
check("pack: every folder holds a whole level", all(len([n for n in z.namelist() if n.startswith(f + "/")]) == 9 for f in folders))
check("pack: file names with slashes or quotes did not leak into paths", all(".." not in n and not n.startswith("/") for n in z.namelist()))
out = os.path.join(tmp, "unpacked-pack")
z.extractall(out)
check("pack: every unpacked level validates", all(bg.validate_level(os.path.join(out, f)) == [] for f in folders))
check("pack: only a (its file changed above), b and c were built (%d builds)" % (len(calls) - who_calls), len(calls) - who_calls == 3)
check("pack: the pack zip lives in the cache's packs folder", os.path.isdir(os.path.join(cache, "packs")))

# ---- a job that only fails -------------------------------------------------------------------------
st = wait(start(["p:r:gone"]).get_json()["job"])
check("only failures: state error, nothing to download", st["state"] == "error" and len(st["failed"]) == 1, json.dumps(st))

# ---- sweeping and expiry ---------------------------------------------------------------------------
old = os.path.join(cache, "0" * 24 + ".zip")
open(old, "wb").write(b"x")
os.utime(old, (time.time() - bl.CACHE_KEEP_S - 100, time.time() - bl.CACHE_KEEP_S - 100))
part = os.path.join(cache, "1" * 24 + ".zip.part")
open(part, "wb").write(b"x")
os.utime(part, (time.time() - 99999, time.time() - 99999))
fresh = len([f for f in os.listdir(cache) if f.endswith(".zip")]) - 1
jobs.builder.sweep()
check("sweep: an unused level is removed, a stale .part too, the fresh levels stay (%d)" % fresh,
      not os.path.exists(old) and not os.path.exists(part) and len([f for f in os.listdir(cache) if f.endswith(".zip")]) == fresh)
pack_path = [j for j in jobs.jobs.values() if j["download"] and os.path.dirname(j["download"]) == jobs.packs][0]["download"]
for j in jobs.jobs.values():
    j["finished"] = time.time() - bl.JOB_KEEP_S - 10
jobs.expire()
check("expiry: old jobs and their pack zips are dropped", not jobs.jobs and not os.path.exists(pack_path),
      "%d jobs, pack exists %s" % (len(jobs.jobs), os.path.exists(pack_path)))

# ---- wiring in the server ----------------------------------------------------------------------------
server = os.path.join(SRC, "server.py")
if os.path.exists(server):
    src = open(server, encoding="utf-8").read()
    tree = ast.parse(src)
    check("server.py imports beatsaber_levels", any(isinstance(n, ast.Import) and any(a.name == "beatsaber_levels" for a in n.names)
                                                    for n in ast.walk(tree)))
    check("server.py registers the routes with the signed-in user and its own resolver",
          "beatsaber_levels.register(app, get_authenticated_user, _beatsaber_resolve" in src)
    fn = next((n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_beatsaber_resolve"), None)
    body = ast.get_source_segment(src, fn) if fn else ""
    check("the resolver only offers songs of roots the caller may see, from inside the root",
          "roots_for_user(user)" in body and "commonpath" in body and "isfile" in body)
else:
    print("skip: server.py wiring (no server.py next to the module)")

shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
