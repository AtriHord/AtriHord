"""The People and Characters overviews (discovery_catalogue.Catalogue, media_faces): a snapshot stays
usable through changes and restarts, and the lean reads give what the plain joins give.

Synthetic data in a temp folder.   venv/bin/python discovery_snapshot_check.py [<staged server.py>]
"""
import collections
import json
import os
import random
import shutil
import sys
import tempfile
import threading
import time

BASE = os.environ.get("ATRIHORD_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE)
if len(sys.argv) > 1:
    sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
tmp = tempfile.mkdtemp(prefix="discovery_snapshot_check_")
os.environ["MEDIA_AI_DIR"] = os.path.join(tmp, "ai")
os.makedirs(os.environ["MEDIA_AI_DIR"])
import discovery_catalogue    # noqa: E402
import media_ai               # noqa: E402
import media_faces            # noqa: E402

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail != "" and not cond else ""))


def settle(cat, key="people"):
    for _ in range(400):
        if not cat.status(key)["refreshing"]:
            return
        time.sleep(.01)


folder = os.path.join(tmp, "snap")
new = lambda: discovery_catalogue.Catalogue(folder)      # noqa: E731
cat = new()
check("nothing built yet: None", cat.get("people", lambda: "one") is None)
settle(cat)
check("then the snapshot", cat.get("people", lambda: "unused") == "one")
cat.invalidate()
gate = threading.Event()
slow = lambda: (gate.wait(10), "two")[1]                 # noqa: E731
killed = threading.Event()


def dies():                 # the build a restart cuts off: it never writes anything
    killed.wait(10)
    raise RuntimeError("cut off (expected)")


check("after a change the old one stays in use while the new one is built", cat.get("people", dies) == "one")
killed.set()
settle(cat)
restarted = new()
check("a restart in between still has it", restarted.get("people", slow) == "one")
check("... and builds a new one at once", restarted.status("people")["refreshing"])
gate.set()
settle(restarted)
check("the new one takes over", restarted.get("people", lambda: "unused") == "two")
check("... and counts as fresh after the next restart", (lambda c: (c.get("people", lambda: "unused"), c.status("people")["refreshing"]))(new()) == ("two", False))
shutil.rmtree(folder)
cat, gate = new(), threading.Event()
cat.get("people", lambda: (gate.wait(10), "three")[1])
cat.invalidate()
gate.set()
settle(cat)
calls = []
check("a change during the very first build does not throw its result away", cat.get("people", lambda: calls.append(1) or "four") == "three")
settle(cat)
check("... but it is built again", calls == [1] and cat.get("people", lambda: "unused") == "four")

# -- the same answers as the plain joins ---------------------------------------------------
rnd = random.Random(5)
conn = media_ai.connect(tmp)
for i in range(3000):
    tags = rnd.choice((None, "", "{}", '{"general":[]}', "x"))
    account = rnd.randrange(12)
    mid = conn.execute("INSERT INTO media(root,path,size,kind,tags,trashed) VALUES(?,?,1,'image',?,?)",
                       (rnd.choice("ab"), f"twitter/@handle{account}/{i}.jpg", tags, rnd.choice((None, None, None, 1.0)))).lastrowid
    if tags == "x":
        for t in rnd.sample(["realistic", "photo_background", "lips", "depth_of_field", "car", "sky", "sketch"], 3):
            conn.execute("INSERT INTO media_tags VALUES(?,?,'general',?)", (mid, t, round(rnd.random(), 2)))
    for _ in range(rnd.randrange(4)):
        conn.execute("INSERT INTO faces(media_id,cluster_id) VALUES(?,?)", (mid, rnd.choice((None, account, account, account, rnd.randrange(60)))))
conn.commit()
expected = {}
for cid, photo, tagged in conn.execute(
        "SELECT cid, photo, tagged FROM (SELECT DISTINCT f.cluster_id AS cid, m.id AS mid,"
        " (SELECT MAX(t.p) FROM media_tags t WHERE t.media_id=m.id AND t.tag IN ('realistic','photo_background','lips','depth_of_field')) AS photo,"
        " (m.tags IS NOT NULL AND m.tags != '') AS tagged FROM faces f JOIN media m ON m.id=f.media_id"
        " WHERE f.cluster_id IS NOT NULL AND m.trashed IS NULL)"):
    if tagged:
        expected.setdefault(cid, [0, 0])[0 if (photo or 0) >= .5 else 1] += 1
got = {cid: [c["photo"], c["drawn"]] for cid, c in media_faces.realness(conn).items()}
check("real or drawn: as counted by the plain join", got == expected and len(got) > 40, len(got))
roots = {}
names = media_faces.auto_names(conn, roots=roots)
want_roots, files = collections.defaultdict(set), collections.defaultdict(set)
for cid, mid, root in conn.execute("SELECT f.cluster_id, m.id, m.root FROM faces f JOIN media m ON m.id=f.media_id"
                                   " WHERE f.cluster_id IS NOT NULL AND m.trashed IS NULL"):
    want_roots[cid].add(root)
    files[cid].add(mid)
check("folders of each person: the same", roots == dict(want_roots))
check("guessed names and their file counts: the same", len(names) >= 8 and all(n["total"] == len(files[c]) for c, n in names.items()), len(names))
json.dumps(names)

conn.close()
shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if ok else "SOME CHECKS FAILED")
sys.exit(0 if ok else 1)
