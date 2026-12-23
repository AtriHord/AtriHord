"""Search by image: the compact face copy (face_vectors.py) and what a search answers.

Synthetic AI index and pictures in a temp folder, the vision worker faked; nothing under the live
folder is read or written.   venv/bin/python image_search_check.py [<staged server.py>]
"""
import base64
import json
import os
import shutil
import sys
import tempfile
import threading
import time

BASE = os.environ.get("ATRIHORD_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE)
if len(sys.argv) > 1:
    sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
tmp = tempfile.mkdtemp(prefix="image_search_check_")
os.environ["MEDIA_AI_DIR"] = os.path.join(tmp, "ai")
os.makedirs(os.environ["MEDIA_AI_DIR"])
import numpy as np            # noqa: E402
from PIL import Image         # noqa: E402
import face_vectors           # noqa: E402
import image_search           # noqa: E402
import media_ai               # noqa: E402

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail != "" and not cond else ""))


rng = np.random.default_rng(7)
connect = lambda: media_ai.connect(tmp)      # noqa: E731
conn = connect()
unit = lambda v: (v / np.linalg.norm(v)).astype("<f4")      # noqa: E731
people = [unit(rng.normal(size=512)) for _ in range(12)]
lib = os.path.join(tmp, "lib")
os.makedirs(lib)
truth = {}                                   # face id -> (media id, vector, still picture?)


def add_media(name, tags=("realistic",), kind="image", root="r", caption="", trashed=None):
    raw = json.dumps({"general": [{"tag": t, "p": .9} for t in tags]}) if tags is not None else None
    mid = conn.execute("INSERT INTO media(root,path,size,kind,caption,tags,trashed) VALUES(?,?,?,?,?,?,?)",
                       (root, name, 1, kind, caption, raw, trashed)).lastrowid
    for t in tags or ():
        conn.execute("INSERT INTO media_tags VALUES(?,?,?,?)", (mid, t, "general", .9))
    return mid


def add_face(mid, vector, frame=None, cluster=None):
    fid = conn.execute("INSERT INTO faces(media_id,embedding,frame_ts,cluster_id) VALUES(?,?,?,?)",
                       (mid, None if vector is None else vector.tobytes(), frame, cluster)).lastrowid
    truth[fid] = (mid, vector, frame is None)
    return fid


def near(person, noise):
    return unit(people[person] + unit(rng.normal(size=512)) * noise)


def expected(query, floor=.55):
    """What comparing with every row of the database finds."""
    out = {}
    for mid, v, still in truth.values():
        if v is not None and still:
            s = float(query @ v)
            if s >= floor:
                out[mid] = max(out.get(mid, -1), s)
    return out


def same(a, b, floor=.55, tol=.004):
    """Equal but for scores within the rounding of the copy."""
    return all(abs(a.get(k, floor) - b.get(k, floor)) <= tol for k in set(a) | set(b))


for i in range(1500):
    mid = add_media("f%04d.jpg" % i)
    for _ in range(int(rng.integers(1, 4))):
        add_face(mid, near(int(rng.integers(12)), rng.uniform(.2, 2)), frame=1.5 if rng.random() < .25 else None)
add_face(add_media("none.jpg"), None)
conn.commit()

store = os.path.join(tmp, "store")
fv = face_vectors.FaceVectors(store, connect)
check("before the first copy there is no answer, rather than an empty one", fv.matches(people[0]) is None)
fv.sync()
for p in range(4):
    e, f = expected(people[p]), fv.matches(people[p])
    check(f"person {p}: the copy finds what the database holds ({len(e)} pictures)", len(e) > 20 and same(e, f))
e, f = expected(people[1], -1), fv.matches(people[1], floor=-1)
check("every score agrees, the low ones too", set(e) == set(f) and same(e, f, -1), len(e))
check("faces on video frames are not copied", not any(not truth[int(i)][2] for i in fv.state[1]))
size = os.path.getsize(fv.state[0])
check("the copy is one byte per number", size == len(fv.state[1]) * 512, size)

reads = []
real = fv.connect


class Watched:
    def execute(self, sql, args=()):
        if "frame_ts" in sql:            # the read that fetches faces to copy
            reads.append(sql)
        return real().execute(sql, args)


fv.connect = Watched
fv.sync()
check("nothing changed: no face is read again", not reads)
new = add_face(add_media("new.jpg"), near(0, .3))
conn.commit()
fv.sync()
check("a new face is added, with one small read", len(reads) == 1 and truth[new][0] in fv.matches(people[0]))
gone = truth[1][0]
for fid in [k for k, v in truth.items() if v[0] == gone]:
    truth.pop(fid)
conn.execute("DELETE FROM faces WHERE media_id=?", (gone,))
conn.commit()
fv.sync()
check("deleted faces are gone", gone not in fv.matches(people[0], floor=-1) and same(expected(people[0]), fv.matches(people[0])))
# the last faces of the table, found anew: sqlite gives them the same numbers
mid = truth[new][0]
truth.pop(new)
conn.execute("DELETE FROM faces WHERE media_id=?", (mid,))
again = add_face(mid, near(5, .2))
conn.commit()
fv.sync()
check("the same face number with another face is noticed", again == new and mid in fv.matches(people[5]) and mid not in fv.matches(people[0]))
fresh = face_vectors.FaceVectors(store, connect)
fresh.connect = Watched
reads.clear()
fresh.sync()
check("after a restart the copy is loaded, not built", fresh.state[1].size == fv.state[1].size and not reads, len(reads))
check("... and answers the same", same(fresh.matches(people[3]), fv.matches(people[3]), tol=0))
with open(fresh.state[0], "r+b") as fh:
    fh.truncate(1000)
broken = face_vectors.FaceVectors(store, connect)
broken.sync()
check("a cut-short copy is built again", same(expected(people[2]), broken.matches(people[2])))
face_vectors.COMPACT_MIN = 10
for fid in [k for k in truth if k % 2][:1200]:
    conn.execute("DELETE FROM faces WHERE id=?", (fid,))
    truth.pop(fid)
conn.commit()
broken.sync()
check("many dropped faces: the file is rewritten without them", (broken.state[1] >= 0).all()
      and os.path.getsize(broken.state[0]) == len(broken.state[1]) * 512 and same(expected(people[4]), broken.matches(people[4])))
member = next(k for k, v in truth.items() if v[2] and v[1] is not None and float(v[1] @ people[6]) < .3)
check("a face already filed under the same person counts as .99", abs(broken.matches(people[6], [member])[truth[member][0]] - .99) < 1e-6)

# -- a whole search --------------------------------------------------------------------------
rows, pics = [], {}
for i in range(30):
    name = "p%02d.png" % i
    Image.fromarray(rng.integers(0, 255, (6, 6, 3), dtype=np.uint8)).resize((96, 96)).save(os.path.join(lib, name))
    rows.append(("r", name, False))
pic_face = add_media("p01.png", caption="lighthouse beside harbour")
add_face(pic_face, near(8, .2))
drawn = add_media("p02.png", tags=("sketch",))
add_face(drawn, near(8, .2))
hidden = add_media("p03.png", root="private")
add_face(hidden, near(8, .2))
trash = add_media("p04.png", trashed=1.0)
add_face(trash, near(8, .2))
tagged = add_media("p05.png", tags=("realistic", "umbrella", "snow", "bridge"))
conn.commit()
gate, called = threading.Event(), []


def analyze(blob):
    called.append(1)
    gate.wait(20)
    return {"caption": "a lighthouse near the harbour", "tags": {"general": [
        {"tag": t, "p": .9} for t in ("realistic", "umbrella", "snow", "bridge")]},
        "faces": [{"embedding_b64": base64.b64encode(people[8].tobytes()).decode()}]}


resolved = []


def resolve(root, path):
    resolved.append(path)
    return os.path.join(lib, path)


library = [rows]
search = image_search.ImageSearch(os.path.join(tmp, "cache"), connect, lambda: library[0], resolve, analyze)


def settle():
    for _ in range(400):
        if not search.indexing and search.faces.state is not None:
            return
        time.sleep(.02)


def wait(key, want):
    for _ in range(400):
        job = search.get(key, "me")
        if want(job):
            return job
        time.sleep(.02)
    return job


search.start_index()
search.start_faces()
settle()
blob = open(os.path.join(lib, "p00.png"), "rb").read()
key = search.start("me", {"r"}, blob)
early = wait(key, lambda j: j["scores"])
check("look-alikes are there while the GPU is still at work", early["state"] == "working"
      and early["scores"].get(("r", "p00.png"), {}).get("visual", 0) > .95, early)
gate.set()
done = wait(key, lambda j: j["state"] != "working")
s = done["scores"]
check("then the search finishes", done["state"] == "ready" and not done["warnings"], done)
check("the face match is found", s.get(("r", "p01.png"), {}).get("faces", 0) > .9)
check("... not on a drawing, in the trash or in a folder the viewer may not see",
      "faces" not in s.get(("r", "p02.png"), {}) and "faces" not in s.get(("r", "p04.png"), {}) and not any(r == "private" for r, _ in s))
check("description and tags are matched", "description" in s.get(("r", "p01.png"), {}) and "description" in s.get(("r", "p05.png"), {}))
check("the look-alikes are still in the answer", "visual" in s.get(("r", "p00.png"), {}))
check("another user cannot read it", search.get(key, "other") is None)

resolved.clear()
Image.new("RGB", (50, 50), (200, 10, 10)).save(os.path.join(lib, "later.png"))
library[0] = rows + [("r", "later.png", False)]
search.start_index()
settle()
check("a changed library list: only the new picture is read", resolved == ["later.png"], resolved[:4])
search.rechecked = 0
library[0] = list(library[0])
resolved.clear()
search.start_index()
settle()
check("... and once a day all of them", len(resolved) == 31, len(resolved))

conn.close()
shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if ok else "SOME CHECKS FAILED")
sys.stdout.flush()
os._exit(0 if ok else 1)
