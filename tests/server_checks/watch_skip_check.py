"""watch_skip.py without ffmpeg: synthetic fingerprints for the season vote, snapping, named
chapters and the store's corrections. Run: python tests/server_checks/watch_skip_check.py [staged server.py]"""
import os
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import module_part  # noqa: E402

ws = module_part.submodule(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "..", "server.py"), "watch", "watch_skip")

rng = np.random.default_rng(7)
fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


def noise(n):
    return rng.integers(0, 2 ** 32, n, dtype=np.uint64).astype(np.uint32)


def flip(a, share):
    """a with about `share` of its bits flipped (another encode of the same audio)."""
    mask = np.zeros(len(a), dtype=np.uint32)
    for bit in range(32):
        mask |= (rng.random(len(a)) < share).astype(np.uint32) << np.uint32(bit)
    return a ^ mask


I = ws.ITEM_S
op = noise(int(90 / I))                  # a 90 s opening
recap = noise(int(40 / I))               # "previously on", shared by two episodes only
heads, starts = [], []
for k in range(6):
    cold = int((10 + 17 * k) / I)        # a cold open of a different length each time
    parts = [noise(cold), flip(op, 0.05)]
    if k == 3:
        parts = [flip(recap, 0.03), noise(cold), flip(op, 0.05)]
    if k == 4:
        parts = [flip(recap, 0.03), noise(cold), flip(op, 0.05)]
    h = np.concatenate(parts + [noise(int(420 / I) - sum(len(p) for p in parts))])
    starts.append(sum(len(p) for p in parts[:-1]) * I)
    heads.append(h)
heads.append(noise(int(420 / I)))        # an episode without the opening

segs = ws.season_segments(heads)
for k in range(6):
    s = segs[k]
    check(f"episode {k + 1}: opening found at {starts[k]:.1f}s ({s})",
          s is not None and abs(s[0] - starts[k]) < 1.5 and abs(s[1] - (starts[k] + 90)) < 1.5)
check("an episode without it gets none", segs[6] is None)
check("the recap two episodes share does not win", all(s is None or s[0] > 5 for s in segs[3:5]))

check("snap to a near chapter mark", ws.snap(46.4, [0.0, 46.004, 135.97]) == 46.004)
check("no snap when far", ws.snap(50.0, [46.0]) == 50.0)
check("end snaps inward to the song's chapter (Dungeon People S1E02)", ws.snap_span(80.04, 174.81, [0.0, 80.0, 170.0, 854.0]) == (80.0, 170.0))
check("start does not snap outward past the tolerance", ws.snap_span(52.0, 142.0, [46.0, 142.0]) == (52.0, 142.0))
ch = [{"start": 0, "end": 30, "title": "Prologue"}, {"start": 30, "end": 120, "title": "Opening"},
      {"start": 1300, "end": 1390, "title": "ED"}]
check("named opening chapter", ws.named_chapter(ch, ws.NAMED_OP) == (30, 120))
check("named ending chapter", ws.named_chapter(ch, ws.NAMED_ED) == (1300, 1390))
check("unnamed chapters are not guessed", ws.named_chapter([{"start": 0, "end": 90, "title": "Kapitel 02"}], ws.NAMED_OP) is None)

with tempfile.TemporaryDirectory() as d:
    st = ws.SkipStore(d, log=lambda m: None)
    st.spans["r:a.mkv"] = {"intro": [46.0, 136.0], "outro": None, "source": "audio", "version": "x"}
    g = st.get("r:a.mkv")
    check("detected spans served", g["intro"] == [46.0, 136.0] and g["state"] == "ready" and g["source"] == "audio")
    g = st.correct("r:a.mkv", {"outro": [1300, 1390.5]}, by="admin")
    check("correction wins and keeps the detected intro", g["outro"] == [1300.0, 1390.5] and g["intro"] == [46.0, 136.0]
          and g["source"] == "manual")
    g = st.correct("r:a.mkv", {"intro": None})
    check("intro corrected to none", g["intro"] is None)
    st2 = ws.SkipStore(d, log=lambda m: None)
    check("corrections are kept on disk", st2.get("r:a.mkv")["manual"]["outro"] == [1300.0, 1390.5])
    g = st.correct("r:a.mkv", {"intro": "auto", "outro": "auto"})
    check("back to detected drops the correction", g["source"] == "audio" and "manual" not in g)
    try:
        st.correct("r:a.mkv", {"intro": [50, 40]})
        check("a backwards span is refused", False)
    except ValueError:
        check("a backwards span is refused", True)
    check("unknown item: state none", st.get("r:b.mkv")["state"] == "none")

cat = {"items": {"e1": {"kind": "episode", "root": "r", "path": "S/Season 1/a.mkv", "show_id": "s1", "season": 1},
                 "e2": {"kind": "episode", "root": "r", "path": "S/Season 1/b.mkv", "show_id": "s1", "season": 1},
                 "e3": {"kind": "episode", "root": "r", "path": "S/Season 2/c.mkv", "show_id": "s1", "season": 2},
                 "x1": {"kind": "extra", "root": "r", "path": "S/trailers/t.mkv", "show_id": "s1", "season": None}}}
ss = ws.seasons_of(cat, {"r": "/lib"})
check("seasons grouped, extras left out", sorted(len(s) for s in ss) == [1, 2])

print("FAILED: " + ", ".join(fails) if fails else "ALL PASS")
sys.exit(1 if fails else 0)
