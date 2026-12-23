"""The names pass (media_indexer "names"): which files it asks the second tagger about, what it
stores, and that nothing the main tagger said changes.

Synthetic AI index and library in a temp folder, the worker faked; nothing under the live folder
is read or written.   venv/bin/python names_pass_check.py [<staged server.py>]
"""
import json
import os
import shutil
import sys
import tempfile

BASE = os.environ.get("ATRIHORD_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE)
if len(sys.argv) > 1:
    sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
tmp = tempfile.mkdtemp(prefix="names_pass_check_")
os.environ["MEDIA_AI_DIR"] = os.path.join(tmp, "ai")
os.makedirs(os.environ["MEDIA_AI_DIR"])
import media_ai               # noqa: E402
import media_indexer as mi    # noqa: E402

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail and not cond else ""))


lib = os.path.join(tmp, "lib")
os.makedirs(lib)
TAGGER, NAMER = "main-1", "namer-1"
conn = media_ai.connect(tmp)


def add(name, general=("1girl",), character=(), stamp=TAGGER, kind="image", store=True):
    with open(os.path.join(lib, name), "wb") as fh:
        fh.write(name.encode())
    if store:
        tags = {"character": [{"tag": c, "p": 0.6} for c in character],
                "general": [{"tag": g, "p": 0.9} for g in general], "rating": [{"tag": "general", "p": 0.8}]}
        mi.store(conn, "r", name, len(name), kind, ("", "", tags, []), {"tag_model": stamp})
        conn.commit()


def row(name):
    r = conn.execute("SELECT * FROM media WHERE path = ?", (name,)).fetchone()
    tags = {(t["tag"], t["category"]) for t in conn.execute("SELECT * FROM media_tags WHERE media_id = ?", (r["id"],))}
    return r, json.loads(r["tags"]) if r["tags"] else {}, tags


add("blank.png")
add("nobody_known.png")
add("known.png", character=("miku",))
add("landscape.png", general=("no_humans", "sky"))
add("cosplay.png", general=("cosplay",))
add("old_stamp.png", stamp="main-0")
add("never_tagged.png", store=False)
add("trashed.png")
media_ai.set_trashed(conn, [("r", "trashed.png")])
add("clip.mp4", kind="video")
add("turned.mp4", kind="video", stamp=TAGGER + "+t90")

SAYS = {"blank.png": [{"tag": "tirpitz_(azur_lane)", "p": 0.97}, {"tag": "rappa", "p": 0.91}],
        "cosplay.png": [{"tag": "crown_(nikke)", "p": 0.95}], "known.png": [{"tag": "wrong", "p": 1.0}]}
asked, reply_id = [], [NAMER]
status = {"tagger": {"id": TAGGER}, "namer": {"id": NAMER}}
mi.worker_status = lambda cfg: status


def fake_post(cfg, items, urgent=False):
    assert cfg["tasks"] == "names"
    results = []
    for label, _blob in items:
        name = label.split("|", 1)[1]
        asked.append(name)
        said = SAYS.get(name, [])
        if name == "clip.mp4":          # three frames: one name in two of them, one in a single frame
            n = int(label.split("|")[0].split("_")[1])
            said = [{"tag": "twice_seen", "p": 0.9 + n / 100}] * (n < 2) + [{"tag": "once_seen", "p": 0.99}] * (n == 2)
        results.append({"name": label, "names": said})
    return {"results": results, "failed": [], "models": {"names": reply_id[0]}}


mi.post_batch = fake_post
mi.video_frames = lambda path, rel=None, turn=0: [(float(n), b"x") for n in range(3)]
mi.effective_turns = lambda conn, base: {("r", "turned.mp4"): 90}
cfg = {"tasks": "names", "max_image_mb": 64, "batch_size": 3, "prep_workers": 2, "auto_recluster": False}
sweep = lambda **kw: mi.sweep(dict(cfg, **kw), tmp, [("r", lib)], verbose=False)

before = row("blank.png")
status["namer"] = None
check("a worker without the model: the pass is skipped, nothing stamped",
      sweep() == (0, 0, 0) and row("blank.png")[0]["name_model"] is None and not asked)
status["namer"] = {"id": NAMER}

reply_id[0] = "namer-2"
try:
    sweep()
    check("a model switched mid-sweep stops the sweep", False)
except RuntimeError:
    check("a model switched mid-sweep stops the sweep", row("blank.png")[0]["name_model"] is None)
conn.rollback()
asked.clear()
reply_id[0] = NAMER

done, failed, total = sweep()
check("asks about people without a name, and only those",
      set(asked) == {"blank.png", "nobody_known.png", "cosplay.png", "clip.mp4", "turned.mp4"}
      and (done, failed, total) == (5, 0, 5), (sorted(set(asked)), done, failed, total))

r, tags, rows = row("blank.png")
check("both names stored, surest first, and marked as the second tagger's",
      [(c["tag"], c["p"], c["by"]) for c in tags["character"]]
      == [("tirpitz_(azur_lane)", 0.97, NAMER), ("rappa", 0.91, NAMER)], tags.get("character"))
check("the other tags are unchanged", tags["general"] == before[1]["general"] and tags["rating"] == before[1]["rating"]
      and rows == before[2] | {("tirpitz_(azur_lane)", "character"), ("rappa", "character")})
check("the main tagger's stamp is unchanged, the names stamp set", r["tag_model"] == TAGGER and r["name_model"] == NAMER)
check("found by word search", ("r", "blank.png") in [tuple(x)[:2] for x in media_ai.search(conn, "tirpitz", "tags")]
      or "tirpitz azur lane" in " ".join(tags["_text"].split()), tags["_text"])
check("shown as a character pool", any(p["tag"] == "tirpitz_(azur_lane)" for p in media_ai.tag_pools(conn, limit=50)))
r, tags, _ = row("nobody_known.png")
check("no name found: stamped, still nameless", r["name_model"] == NAMER and not tags.get("character"))
check("a file with a name keeps it", [c["tag"] for c in row("known.png")[1]["character"]] == ["miku"])
check("video: only the name seen in two frames", [(c["tag"], c["p"]) for c in row("clip.mp4")[1]["character"]]
      == [("twice_seen", 0.91)], row("clip.mp4")[1].get("character"))

asked.clear()
check("a second sweep has nothing left", sweep() == (0, 0, 0) and not asked, asked)

mi.store(conn, "r", "blank.png", len("blank.png"), "image",
         ("", "", {"general": [{"tag": "1girl", "p": 0.9}]}, []), {"tag_model": TAGGER})
conn.commit()
check("tagged anew: the name goes with the old tags and the file is asked about again",
      row("blank.png")[0]["name_model"] is None and sweep()[0] == 1 and asked == ["blank.png"]
      and row("blank.png")[1]["character"][0]["tag"] == "tirpitz_(azur_lane)")

mi.store(conn, "r", "blank.png", len("blank.png"), "image",
         ("", "", {"character": [{"tag": "miku", "p": 0.7}]}, []), {"tag_model": TAGGER})
check("a name that arrived meanwhile wins", mi.store_names(conn, "r", "blank.png", SAYS["blank.png"], NAMER) is False
      and [c["tag"] for c in row("blank.png")[1]["character"]] == ["miku"])
check("a purged file is not brought back", mi.store_names(conn, "r", "gone.png", SAYS["blank.png"], NAMER) is False
      and conn.execute("SELECT 1 FROM media WHERE path = 'gone.png'").fetchone() is None)

store = mi.models_for("faces")
media_ai.upsert(conn, "r", "cosplay.png", None, None, store)
check("another pass leaves the names alone", row("cosplay.png")[0]["name_model"] == NAMER
      and row("cosplay.png")[1]["character"][0]["tag"] == "crown_(nikke)")

add("later.png")                         # ids past the list the first sweep read
add("later_named.png", character=("miku",))
asked.clear()
check("a file tagged after the first sweep is asked about, a named one is not",
      sweep()[0] == 1 and asked == ["later.png"], asked)
kept = bytes(mi._nameless).rstrip(b"\0")
mi._nameless = None
check("the list kept in memory equals one read afresh", kept == bytes(mi.nameless(conn)).rstrip(b"\0") and 1 in kept)

conn.close()
shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if ok else "FAILED")
sys.exit(0 if ok else 1)
