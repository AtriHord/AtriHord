"""The dimensions store: conversion of the old JSON file, writes from two processes,
and DimsMap giving the same answers as a plain dict. Works in a temporary folder only.

  python dimensions_store_check.py [server.py next to the media_dimensions.py to test]
"""
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])) if len(sys.argv) > 1 else BASE)
import media_dimensions as md  # noqa: E402

fails = 0


def check(name, cond, got=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f": {got!r}"))
    fails += 0 if cond else 1


tmp = tempfile.mkdtemp(prefix="dims-check-")
try:
    rnd = random.Random(4)
    old = {}
    for i in range(20000):
        video = i % 3 == 0
        name = f"downloads|a \"q\" \\ b/日本 {i}" + (".MP4" if video else ".jpg")
        e = [rnd.randint(1, 9000), rnd.randint(1, 9000), rnd.randint(1, 2 ** 40)]
        if video:
            e += rnd.choice([[], [29.97], [None, 3.1], [round(rnd.uniform(1, 240), 2), round(rnd.uniform(0.01, 90000), 2)]])
        old[name] = e
    old["downloads|[x]/{y}: 1.png"] = [5, 6, 7]
    legacy = os.path.join(tmp, md.LEGACY_NAME)
    with open(legacy, "w", encoding="utf-8") as fh:
        json.dump(old, fh, separators=(",", ":"))
    before = open(legacy, "rb").read()

    m = md.DimsMap()
    check("first refresh converts and reads the old file", m.refresh(tmp) == len(old), len(m))
    check("every entry is the same as in the old file", all(m.get(k) == v for k, v in old.items()),
          next(((k, v, m.get(k)) for k, v in old.items() if m.get(k) != v), None))
    check("load() gives the old dict", md.load(tmp) == old)
    check("the old file is left as it was", open(legacy, "rb").read() == before)
    check("length", len(m) == len(old), len(m))
    videos = [v for k, v in old.items() if md.is_video_name(k)]
    check("video counts", (m.videos, m.videos_with_rate) == (len(videos), sum(len(v) > 3 for v in videos)))
    check("an unknown file is None", m.get("downloads|nope.jpg") is None and "downloads|nope.jpg" not in m)
    check("nothing new: nothing read", m.refresh(tmp) == 0)

    some = random.Random(1).sample(sorted(old), 500)
    changed = {k: [1, 2, 3, 24.0, 9.0] for k in some[:300]}
    changed["downloads|new.mp4"] = [4, 5, 6, 60.0, None]
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import media_dimensions as md;"
            "md.merge(sys.argv[2], json.loads(sys.stdin.read()))")
    subprocess.run([sys.executable, "-c", code, os.path.dirname(md.__file__), tmp],
                   input=json.dumps(changed), text=True, check=True)
    check("another process's writes: only those are read", m.refresh(tmp) == 301)
    now = {**old, **changed}
    check("... and answer right", all(m.get(k) == v for k, v in now.items()) and len(m) == len(now))

    gone = some[300:] + ["downloads|never there.jpg"]
    check("prune says how many it removed", md.prune(tmp, gone) == 200)
    check("pruning again removes nothing", md.prune(tmp, gone) == 0)
    m.refresh(tmp)
    for k in some[300:]:
        now.pop(k)
    check("pruned files are gone from the map", all(m.get(k) is None for k in gone) and len(m) == len(now), len(m))
    md.merge(tmp, {some[300]: [7, 8, 9]})
    now[some[300]] = [7, 8, 9]
    m.refresh(tmp)
    check("a file that comes back is known again", m.get(some[300]) == [7, 8, 9] and len(m) == len(now))
    videos = [v for k, v in now.items() if md.is_video_name(k)]
    check("video counts after all that", (m.videos, m.videos_with_rate)
          == (len(videos), sum(len(v) > 3 for v in videos)), (m.videos, m.videos_with_rate))
    check("a file name that is not UTF-8 is skipped, the rest is stored",
          md.merge(tmp, {"downloads|bad\udcff.jpg": [1, 1, 1], "downloads|new.mp4": now["downloads|new.mp4"]}) is not None
          and md.prune(tmp, ["downloads|bad\udcff.jpg"]) == 0 and m.refresh(tmp) == 1 and len(m) == len(now))
    check("iter_keys", set(md.iter_keys(tmp)) == set(now))
    fresh = md.DimsMap()
    fresh.refresh(tmp)
    check("a fresh map agrees", len(fresh) == len(now) and all(fresh.get(k) == v for k, v in now.items()))

    # Readers while the table grows and entries change.
    bad, stop = [], threading.Event()
    stable = [(k, now[k]) for k in sorted(now)[:2000] if k not in changed]

    def reader():
        while not stop.is_set():
            for k, v in stable:
                if m.get(k) != v:
                    bad.append(k)

    threads = [threading.Thread(target=reader) for _ in range(4)]
    [t.start() for t in threads]
    for part in range(6):
        md.merge(tmp, {f"downloads|grow/{part}/{i}.jpg": [i + 1, 1, 1] for i in range(12000)})
        m.refresh(tmp)
    stop.set()
    [t.join() for t in threads]
    check("readers see right answers while it grows", not bad and len(m) == len(now) + 72000, (bad[:2], len(m)))

    md.save(tmp, {"downloads|only.jpg": [1, 1, 1]})
    m.refresh(tmp)
    check("save() leaves exactly what it was given", md.load(tmp) == {"downloads|only.jpg": [1, 1, 1]} and len(m) == 1)
    os.replace(shutil.copy(legacy, legacy + ".2"), legacy)
    for f in ("", "-wal", "-shm"):
        if os.path.exists(md.store_path(tmp) + f):
            os.unlink(md.store_path(tmp) + f)
    m.refresh(tmp)
    check("a replaced store is read from the start", len(m) == len(old) and m.get(some[0]) == old[some[0]])
    empty = os.path.join(tmp, "empty")
    os.mkdir(empty)
    e = md.DimsMap()
    check("a new install starts empty", e.refresh(empty) == 0 and len(e) == 0 and md.load(empty) == {})
finally:
    shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
