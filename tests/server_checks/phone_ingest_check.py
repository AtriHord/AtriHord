"""Phone backup receiver (phone_ingest.py), through Flask's test client against a
temp "Immich Phone" tree and a stub app whose only job is to say who is calling.
Nothing outside the temp directory is touched.

  python phone_ingest_check.py [dir containing phone_ingest.py]
"""
import hashlib
import os
import sqlite3
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(HERE))
SRC = os.path.dirname(os.path.abspath(SRC)) if os.path.isfile(SRC) else SRC  # run_all.sh passes the staged server.py
sys.path.insert(0, SRC)

import phone_ingest                                  # noqa: E402
from flask import Flask                              # noqa: E402

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail and not cond else ""), flush=True)


tmp = tempfile.mkdtemp(prefix="phone_ingest_check_")
root = os.path.join(tmp, "immich-phone")
state = os.path.join(tmp, "state")
os.makedirs(root)
os.makedirs(state)

who = {"user": {"username": "root", "role": "admin"}}
resets = []


def build(dest=root, invalidate_after=0.05):
    app = Flask("check")
    ing = phone_ingest.register(app, lambda: who["user"], lambda u: u.get("role") == "admin",
                                dest, state, lambda: resets.append(time.time()), invalidate_after)
    return app.test_client(), ing


def sha(b):
    return hashlib.sha256(b).hexdigest()


def upload(c, folder, name, data, mtime=0, chunk=7):
    """The whole client dance. Returns the finish response (or begin's, when
    begin already settled it)."""
    r = c.post("/api/phone/begin", json={"folder": folder, "name": name, "size": len(data),
                                         "sha256": sha(data), "mtime": mtime})
    j = r.get_json()
    if j.get("status") != "ready":
        return r
    off = j["offset"]
    while off < len(data):
        part = data[off:off + chunk]
        r = c.put(f"/api/phone/chunk/{j['id']}?offset={off}", data=part)
        assert r.status_code == 200, r.get_json()
        off = r.get_json()["offset"]
    return c.post(f"/api/phone/finish/{j['id']}")


client, ing = build()

# --- auth ---------------------------------------------------------------
who["user"] = None
check("no credentials -> 401", client.post("/api/phone/have", json={"files": []}).status_code == 401)
who["user"] = {"username": "guest", "role": "guest"}
check("guest -> 403", client.post("/api/phone/have", json={"files": []}).status_code == 403)
check("guest cannot begin", client.post("/api/phone/begin", json={}).status_code == 403)
who["user"] = {"username": "root", "role": "admin"}
unconfigured, _ = build(dest=None)
check("no destination configured -> 503",
      unconfigured.post("/api/phone/have", json={"files": []}).status_code == 503)

# --- have: the Immich export is what a first run is compared with ---------
exp = os.path.join(root, "Camera")
os.makedirs(exp)
for n, size in (("IMG_1.jpg", 5), ("IMG_2.JPG", 6), ("IMG_3.jpg", 7), ("IMG_3 (2).jpg", 9)):
    with open(os.path.join(exp, n), "wb") as fh:
        fh.write(b"x" * size)
os.makedirs(os.path.join(root, "@ex___ample"))
with open(os.path.join(root, "@ex___ample", "pic.png"), "wb") as fh:
    fh.write(b"y" * 11)


def have(*files):
    r = client.post("/api/phone/have", json={"files": [
        {"folder": f, "name": n, "size": s} for f, n, s in files]})
    return r.get_json()["have"]


check("have: exact name and size", have(("Camera", "IMG_1.jpg", 5)) == [True])
check("have: same name, other size is new", have(("Camera", "IMG_1.jpg", 6)) == [False])
check("have: extension case does not matter", have(("Camera", "IMG_2.jpg", 6)) == [True])
check("have: the export's ' (2)' clash copy matches its own size",
      have(("Camera", "IMG_3.jpg", 9), ("Camera", "IMG_3.jpg", 7), ("Camera", "IMG_3.jpg", 8)) == [True, True, False])
check("have: folder with '@' and unknown folder",
      have(("@ex___ample", "pic.png", 11), ("Nope", "pic.png", 11)) == [True, False])
check("have: junk entries are false, not errors",
      client.post("/api/phone/have", json={"files": [None, {"folder": "Camera"}, {"name": "a.jpg", "size": "5"}]})
      .get_json()["have"] == [False, False, False])
check("have: more than 1000 refused",
      client.post("/api/phone/have", json={"files": [{}] * 1001}).status_code == 400)

# --- a whole upload -------------------------------------------------------
data = os.urandom(100) + b"photo"
stamp = int((time.time() - 40 * 86400) * 1000)
r = upload(client, "Camera", "IMG_new.jpg", data, mtime=stamp)
check("upload: stored, 201", r.status_code == 201 and r.get_json() == {"status": "stored", "name": "IMG_new.jpg"}, r.get_data(True))
dest = os.path.join(root, "Camera", "IMG_new.jpg")
check("upload: bytes identical", os.path.exists(dest) and open(dest, "rb").read() == data)
check("upload: mtime is the phone's", abs(os.path.getmtime(dest) - stamp / 1000) < 2)
check("upload: no part or meta left behind", os.listdir(os.path.join(root, ".incoming")) == [])
check("upload: now reported as present", have(("Camera", "IMG_new.jpg", len(data))) == [True])

# --- resume ----------------------------------------------------------------
big = os.urandom(50)
j = client.post("/api/phone/begin", json={"folder": "Videos", "name": "clip.mp4", "size": 50,
                                          "sha256": sha(big), "mtime": 0}).get_json()
check("begin: ready at 0", j["status"] == "ready" and j["offset"] == 0)
client.put(f"/api/phone/chunk/{j['id']}?offset=0", data=big[:20])
j2 = client.post("/api/phone/begin", json={"folder": "Videos", "name": "clip.mp4", "size": 50,
                                           "sha256": sha(big), "mtime": 0}).get_json()
check("resume: same id, offset 20", j2["id"] == j["id"] and j2["offset"] == 20, j2)
r = client.put(f"/api/phone/chunk/{j['id']}?offset=0", data=big[:20])
check("stale offset -> 409 carrying the real one", r.status_code == 409 and r.get_json()["offset"] == 20)
r = client.put(f"/api/phone/chunk/{j['id']}?offset=20", data=big[20:45],
               environ_overrides={"CONTENT_LENGTH": "40"})
check("short body -> 400 and the part file is untouched",
      r.status_code == 400 and r.get_json()["offset"] == 20
      and os.path.getsize(os.path.join(root, ".incoming", j["id"] + ".part")) == 20, r.get_data(True))
r = client.post(f"/api/phone/finish/{j['id']}")
check("finish too early -> 409 incomplete", r.status_code == 409 and r.get_json()["offset"] == 20)
r = client.put(f"/api/phone/chunk/{j['id']}?offset=20", data=big[20:] + b"extra")
check("more bytes than declared -> 400", r.status_code == 400)
client2, ing2 = build()                                  # a restarted server
j3 = client2.post("/api/phone/begin", json={"folder": "Videos", "name": "clip.mp4", "size": 50,
                                            "sha256": sha(big), "mtime": 0}).get_json()
check("resume survives a restart", j3["offset"] == 20)
client2.put(f"/api/phone/chunk/{j['id']}?offset=20", data=big[20:])
r = client2.post(f"/api/phone/finish/{j['id']}")
check("resumed upload completes", r.status_code == 201 and open(os.path.join(root, "Videos", "clip.mp4"), "rb").read() == big)

# --- corruption --------------------------------------------------------------
good = os.urandom(30)
j = client.post("/api/phone/begin", json={"folder": "Camera", "name": "bad.jpg", "size": 30,
                                          "sha256": sha(good), "mtime": 0}).get_json()
client.put(f"/api/phone/chunk/{j['id']}?offset=0", data=os.urandom(30))
r = client.post(f"/api/phone/finish/{j['id']}")
check("wrong content -> 422 and nothing kept",
      r.status_code == 422 and not os.path.exists(os.path.join(root, "Camera", "bad.jpg"))
      and not any(n.startswith(j["id"]) for n in os.listdir(os.path.join(root, ".incoming"))))

# --- duplicates ----------------------------------------------------------------
r = upload(client, "Elsewhere", "copy.jpg", data)
check("same bytes under another folder -> duplicate", r.get_json() == {"status": "duplicate"})
os.unlink(dest)
r = upload(client, "Camera", "IMG_new.jpg", data)
check("a deleted upload does not come back", r.get_json() == {"status": "duplicate"})

# --- clash ---------------------------------------------------------------------
a, b = os.urandom(21), os.urandom(22)
upload(client, "Screens", "shot.png", a)
r = upload(client, "Screens", "shot.png", b)
check("same name, other bytes -> ' (2)'", r.status_code == 201 and r.get_json()["name"] == "shot (2).png", r.get_data(True))
c3 = os.urandom(23)
r = upload(client, "Screens", "shot.png", c3)
check("third one -> ' (3)'", r.get_json()["name"] == "shot (3).png")
check("have sees every clash copy", have(("Screens", "shot.png", 23), ("Screens", "shot.png", 21)) == [True, True])

# --- refusals ---------------------------------------------------------------------
def begin(**kw):
    body = {"folder": "Camera", "name": "z.jpg", "size": 5, "sha256": sha(b"zzzzz"), "mtime": 0}
    body.update(kw)
    return client.post("/api/phone/begin", json=body)


check("script extension refused", begin(name="evil.php").status_code == 400)
check("no extension refused", begin(name="README").status_code == 400)
check("zero bytes refused", begin(size=0).status_code == 400)
check("bad hash refused", begin(sha256="abc").status_code == 400)
check("over the size cap -> 413", begin(size=phone_ingest.MAX_BYTES + 1).status_code == 413)
saved = phone_ingest.FREE_RESERVE
phone_ingest.FREE_RESERVE = 1 << 60
check("full disk -> 507", begin().status_code == 507)
phone_ingest.FREE_RESERVE = saved
saved = phone_ingest.MAX_CHUNK
j = begin(name="chunky.jpg", size=40, sha256=sha(b"c" * 40)).get_json()
phone_ingest.MAX_CHUNK = 10
check("oversized chunk -> 413", client.put(f"/api/phone/chunk/{j['id']}?offset=0", data=b"c" * 40).status_code == 413)
phone_ingest.MAX_CHUNK = saved
check("unknown id -> 404", client.put("/api/phone/chunk/" + "0" * 32 + "?offset=0", data=b"a").status_code == 404)
check("malformed id -> 404", client.post("/api/phone/finish/..%2f..%2fetc").status_code == 404)

# --- traversal ----------------------------------------------------------------------
evil = os.urandom(15)
r = upload(client, "../../outside", "../../../escape.jpg", evil)
landed = [os.path.join(d, f) for d, _, fs in os.walk(tmp) for f in fs if open(os.path.join(d, f), "rb").read() == evil]
check("traversal in folder and name stays inside the root",
      r.status_code == 201 and len(landed) == 1 and os.path.realpath(landed[0]).startswith(os.path.realpath(root) + os.sep),
      landed)
check("names are cleaned, not rejected: no component is '..' or starts with a dot",
      all(not p.startswith(".") for p in os.path.relpath(landed[0], root).split(os.sep)))
r = upload(client, "日本語 folder", "写真 (1).jpg", os.urandom(12))
check("unicode survives", r.status_code == 201 and os.path.exists(os.path.join(root, "日本語 folder", "写真 (1).jpg")), r.get_data(True))
r = upload(client, "Camera", "x" * 300 + ".jpg", os.urandom(13))
stored = r.get_json()["name"]
check("over-long name is clipped to fit a filesystem, extension kept",
      len(stored.encode()) <= 200 and stored.endswith(".jpg"))

# --- cache reset is debounced --------------------------------------------------------
# A throttle: the first upload of a burst starts the window, the rest ride along,
# and the reset lands after it. The window must outlast the burst to see that.
time.sleep(0.4)                      # let the earlier uploads' 50 ms timers fire first
resets.clear()
burst, _ = build(invalidate_after=1.0)
for i in range(5):
    upload(burst, "Burst", f"b{i}.jpg", os.urandom(10 + i))
check("nothing reset while the burst is still inside the window", len(resets) == 0, len(resets))
time.sleep(1.5)
check("five uploads in a burst -> one cache reset", len(resets) == 1, len(resets))
upload(burst, "Burst", "later.jpg", os.urandom(40))
time.sleep(1.5)
check("an upload after the window -> another reset", len(resets) == 2, len(resets))

# --- the walkers must not see the working files ----------------------------------------
j = begin(name="hidden.jpg", size=40, sha256=sha(b"h" * 40)).get_json()
visible = [n for n in os.listdir(root) if not n.startswith(".")]
check("in-progress parts live in a dot-directory", ".incoming" in os.listdir(root) and ".incoming" not in visible)

# --- verify: does the library hold this exact content? ---------------------------------
def post(path, **body):
    return client.post("/api/phone/" + path, json=body)


def files(*rows):
    return [{"folder": f, "name": n, "size": s, "sha256": h} for f, n, s, h in rows]


exp_bytes = os.urandom(200)
os.makedirs(os.path.join(root, "Album"), exist_ok=True)
with open(os.path.join(root, "Camera", "export_a.jpg"), "wb") as fh:
    fh.write(exp_bytes)
os.link(os.path.join(root, "Camera", "export_a.jpg"), os.path.join(root, "Album", "export_a.jpg"))
h_exp = sha(exp_bytes)

counted = {"n": 0}
real_sha_of = phone_ingest.PhoneIngest.sha_of


def counting_sha_of(path):
    counted["n"] += 1
    return real_sha_of(path)


phone_ingest.PhoneIngest.sha_of = staticmethod(counting_sha_of)
r = post("verify", files=files(("Camera", "export_a.jpg", 200, h_exp), ("Camera", "export_a.jpg", 200, sha(b"other")),
                               ("Camera", "export_a.jpg", 200, ""), ("Nope", "export_a.jpg", 200, h_exp),
                               ("Camera", "export_a.jpg", 201, h_exp)))
check("verify: right content true; wrong content, no hash, other folder, other size false",
      r.get_json()["verified"] == [True, False, False, False, False], r.get_data(True))
before = counted["n"]
post("verify", files=files(("Camera", "export_a.jpg", 200, h_exp)))
check("verify: an export file is hashed once, then it is a table lookup", counted["n"] == before, (before, counted["n"]))
phone_ingest.PhoneIngest.sha_of = staticmethod(real_sha_of)
check("verify: an uploaded file verifies too", post("verify", files=files(("Screens", "shot.png", 21, sha(a)))).get_json()["verified"] == [True])
check("verify: guest -> 403, more than 50 -> 400",
      post("verify", files=[{}] * 51).status_code == 400)

# --- remove: the user deleted it on the phone ---------------------------------------------
r = post("remove", files=files(("Camera", "export_a.jpg", 200, sha(b"not the file"))))
check("remove: same name and size but other content is left alone", r.get_json()["results"] == ["mismatch"]
      and os.path.exists(os.path.join(root, "Camera", "export_a.jpg")))
r = post("remove", files=files(("Camera", "export_a.jpg", 200, h_exp), ("Camera", "never_was.jpg", 10, ""),
                               ("Camera", "export_a.jpg", 0, "")))
check("remove: removed / absent / bad", r.get_json()["results"] == ["removed", "absent", "bad"], r.get_data(True))
check("remove: gone from the folder, still in the other album's hardlink",
      not os.path.exists(os.path.join(root, "Camera", "export_a.jpg"))
      and os.path.exists(os.path.join(root, "Album", "export_a.jpg")))
trashed = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(root, ".trash")) for f in fs if f == "export_a.jpg"]
check("remove: it is in the trash, recoverable, with a manifest",
      len(trashed) == 1 and os.path.relpath(trashed[0], root).replace(os.sep, "/").endswith("/Camera/export_a.jpg")
      and os.path.exists(os.path.join(os.path.dirname(os.path.dirname(trashed[0])), "_manifest.json")), trashed)
check("remove: have() no longer says so", have(("Camera", "export_a.jpg", 200)) == [False])
r = upload(client, "Camera", "export_a.jpg", exp_bytes)
check("remove forgets the hash: the same photo, restored on the phone, is accepted again",
      r.status_code == 201 and r.get_json()["status"] == "stored", r.get_data(True))

twin1, twin2 = b"t" * 9, b"u" * 9
for n, data in (("pair.jpg", twin1), ("pair (2).jpg", twin2)):
    with open(os.path.join(root, "Camera", n), "wb") as fh:
        fh.write(data)
r = post("remove", files=files(("Camera", "pair.jpg", 9, "")))
check("remove: two candidates and no hash -> ambiguous, nothing touched",
      r.get_json()["results"] == ["ambiguous"] and os.path.exists(os.path.join(root, "Camera", "pair.jpg"))
      and os.path.exists(os.path.join(root, "Camera", "pair (2).jpg")))
r = post("remove", files=files(("Camera", "pair.jpg", 9, sha(twin2))))
check("remove: the hash picks the right clash copy",
      r.get_json()["results"] == ["removed"] and os.path.exists(os.path.join(root, "Camera", "pair.jpg"))
      and not os.path.exists(os.path.join(root, "Camera", "pair (2).jpg")))
check("remove: more than 50 -> 400", post("remove", files=[{}] * 51).status_code == 400)

who["user"] = {"username": "guest", "role": "guest"}
check("verify and remove refuse a guest", post("verify", files=[]).status_code == 403 and post("remove", files=[]).status_code == 403)
who["user"] = {"username": "root", "role": "admin"}

# the host application's own trash is used when it supplies one
calls = []
os.makedirs(os.path.join(root, "Hooked"), exist_ok=True)
for n, data in (("h1.jpg", b"1" * 11), ("h2.jpg", b"2" * 12)):
    with open(os.path.join(root, "Hooked", n), "wb") as fh:
        fh.write(data)
app2 = Flask("hooked")
phone_ingest.register(app2, lambda: who["user"], lambda u: True, root, state, lambda: None, 0.05,
                      trash=lambda rels, reason: (calls.append((list(rels), reason)), rels[:1])[1])
r = app2.test_client().post("/api/phone/remove", json={"files": files(("Hooked", "h1.jpg", 11, sha(b"1" * 11)),
                                                                        ("Hooked", "h2.jpg", 12, sha(b"2" * 12)))})
check("remove: uses the host's trash hook and reports what it did not move as failed",
      r.get_json()["results"] == ["removed", "failed"] and calls == [(["Hooked/h1.jpg", "Hooked/h2.jpg"], "deleted on the phone")], (r.get_data(True), calls))
app3 = Flask("hook-raises")
phone_ingest.register(app3, lambda: who["user"], lambda u: True, root, state, lambda: None, 0.05,
                      trash=lambda rels, reason: 1 / 0)
r = app3.test_client().post("/api/phone/remove", json={"files": files(("Hooked", "h2.jpg", 12, sha(b"2" * 12)))})
check("remove: a trash hook that raises -> 500, the file is untouched",
      r.status_code == 500 and os.path.exists(os.path.join(root, "Hooked", "h2.jpg")))

# --- the review's findings: nothing is decided on a name and a size --------------------------
solo = b"s" * 13
with open(os.path.join(root, "Camera", "solo.jpg"), "wb") as fh:
    fh.write(solo)
r = post("remove", files=files(("Camera", "solo.jpg", 13, "")))
check("remove with no hash: even a single candidate is NOT taken (same name and size is not evidence)",
      r.get_json()["results"] == ["ambiguous"] and os.path.exists(os.path.join(root, "Camera", "solo.jpg")), r.get_data(True))
check("verify with no hash is false", post("verify", files=files(("Camera", "solo.jpg", 13, ""))).get_json()["verified"] == [False])

# a hash-table entry is trusted only while the file at that path is the one that was hashed
stale = os.urandom(40)
with open(os.path.join(root, "Camera", "stale.jpg"), "wb") as fh:
    fh.write(stale)
h_stale = sha(stale)
check("verify: a file of the library verifies (and is now in the hash table)",
      post("verify", files=files(("Camera", "stale.jpg", 40, h_stale))).get_json()["verified"] == [True])
other = bytearray(stale)
other[0] ^= 0x7f
time.sleep(0.02)
with open(os.path.join(root, "Camera", "stale.jpg"), "wb") as fh:    # another file, same name, same size, a new mtime
    fh.write(other)
check("verify: another file now at the recorded path is NOT taken for the hashed one",
      post("verify", files=files(("Camera", "stale.jpg", 40, h_stale))).get_json()["verified"] == [False])
r = post("remove", files=files(("Camera", "stale.jpg", 40, h_stale)))
check("remove: ...and is not removed on the strength of a stale hash-table entry",
      r.get_json()["results"] == ["mismatch"] and os.path.exists(os.path.join(root, "Camera", "stale.jpg")), r.get_data(True))

# begin says "duplicate" only for the same CONTENT
photo_a = os.urandom(64)
photo_b = bytearray(photo_a)
photo_b[10] ^= 0x01                                  # same name, same size, different bytes
r = upload(client, "Camera", "twin.jpg", photo_a)
check("twin setup stored", r.status_code == 201, r.get_data(True))
b = client.post("/api/phone/begin", json={"folder": "Camera", "name": "twin.jpg", "size": 64, "sha256": sha(bytes(photo_b)), "mtime": 0})
check("begin: same name and size but other bytes is NOT a duplicate (it would be left with no backup)",
      b.get_json().get("status") == "ready", b.get_data(True))
r = upload(client, "Camera", "twin.jpg", bytes(photo_b))
check("...it is stored beside the first as a clash copy",
      r.status_code == 201 and os.path.exists(os.path.join(root, "Camera", "twin (2).jpg")), r.get_data(True))
b = client.post("/api/phone/begin", json={"folder": "Camera", "name": "twin.jpg", "size": 64, "sha256": sha(photo_a), "mtime": 0})
check("begin: the same bytes again is a duplicate", b.get_json().get("status") == "duplicate", b.get_data(True))

# a folder name must never leave the root
dots = ("..", ". ..", ". . .", " .. ", "...", ".  .")
check("clean: '. ..' and friends are not a path", all(phone_ingest.clean(x, "Unsorted") == "Unsorted" for x in dots),
      [phone_ingest.clean(x, "Unsorted") for x in dots])
check("clean: separators never survive, whatever surrounds them",
      all(c not in phone_ingest.clean(x, "U") for x in ("../x", ". / ..", "a/../b", "..\\..") for c in "/\\"))
check("clean: no result is '.' or '..'", all(phone_ingest.clean(x, "U") not in (".", "..")
      for x in ("..", ". .", "...", " . ", "\t..\t")))
r = client.post("/api/phone/begin", json={"folder": ". ..", "name": "escape.jpg", "size": 5, "sha256": sha(b"abcde"), "mtime": 0})
check("begin with the folder '. ..' lands in the fallback folder, not above the root",
      r.status_code == 200 and not os.path.exists(os.path.join(os.path.dirname(root), "escape.jpg")), r.get_data(True))

# an older hash table (no mtime_ns column) is upgraded in place
old_db = os.path.join(state, "old_style.sqlite3")
con = sqlite3.connect(old_db)
con.execute("CREATE TABLE uploads (sha256 TEXT PRIMARY KEY, rel TEXT NOT NULL, size INTEGER NOT NULL, stored INTEGER NOT NULL)")
con.execute("INSERT INTO uploads VALUES ('" + "a" * 64 + "', 'X/y.jpg', 3, 1)")
con.commit()
con.close()
upgraded = phone_ingest.Hashes(old_db)
check("an older hash table gains mtime_ns and keeps its rows; such an entry is re-read, not trusted",
      upgraded.entry("a" * 64) == ("X/y.jpg", 3, 0), upgraded.entry("a" * 64))

# --- a burst into a big folder must not re-list the folder for every file ---------------
# Each stored file changes the folder's mtime, which used to throw the cached listing away:
# with 78,000 files in the folder every upload then cost ~340 ms (about 3 files a second).
burst = os.path.join(root, "BigFolder")
os.makedirs(burst)
for i, n in enumerate((10, 11, 12)):
    with open(os.path.join(burst, "pre%d.jpg" % i), "wb") as fh:
        fh.write(b"p" * n)
real_scandir, scans = os.scandir, []


def counting_scandir(path=".", *a, **k):
    scans.append(os.fspath(path))
    return real_scandir(path, *a, **k)


os.scandir = counting_scandir
try:
    primed = have(("BigFolder", "pre0.jpg", 10)) == [True]
    n0 = scans.count(burst)
    stored = [upload(client, "BigFolder", "new%d.jpg" % i, bytes([65 + i]) * (30 + i)).status_code for i in range(5)]
    rescans = scans.count(burst) - n0
finally:
    os.scandir = real_scandir
check("bigfolder: the folder is listed once, then each stored file joins the listing in place (no rescan)",
      primed and n0 == 1 and stored == [201] * 5 and rescans == 0, (n0, rescans, stored))
check("bigfolder: the listing knows what was just stored, not what is absent",
      have(("BigFolder", "new0.jpg", 30), ("BigFolder", "new4.jpg", 34), ("BigFolder", "new0.jpg", 31),
           ("BigFolder", "nope.jpg", 30)) == [True, True, False, False])
time.sleep(0.05)
os.unlink(os.path.join(burst, "pre1.jpg"))                       # the web UI trashes one behind our back
time.sleep(0.05)
check("bigfolder: an outside change is still noticed on the next lookup",
      have(("BigFolder", "pre1.jpg", 11), ("BigFolder", "new2.jpg", 32)) == [False, True])

f = phone_ingest.FolderIndex()
f.has(burst, "pre0.jpg", 10)                                     # listing cached
time.sleep(0.05)
os.unlink(os.path.join(burst, "pre2.jpg"))                       # outside change BEFORE our store began
time.sleep(0.05)
before = f.stamp(burst)
with open(os.path.join(burst, "late.jpg"), "wb") as fh:
    fh.write(b"l" * 7)
f.added(burst, "late.jpg", 7, before)
check("bigfolder: an outside change is not papered over by the in-place update (stale stamp -> rescan)",
      f.has(burst, "pre2.jpg", 12) is False and f.has(burst, "late.jpg", 7) is True)
check("bigfolder: added() on a folder nobody listed yet is a no-op, not an error",
      phone_ingest.FolderIndex().added(os.path.join(root, "NeverListed"), "x.jpg", 1, None) is None)

shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if ok else "SOME FAILED", flush=True)
sys.exit(0 if ok else 1)
