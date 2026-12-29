"""modules/replica: a primary (the module on a Flask app, over real HTTP on this machine) and secondaries that copy
from it. What is chosen and in which order, the space limit, transfers that break off, lists that cannot be trusted,
files that are not the module's, favourites, 3D versions with the real cache of modules/stereo3d, keys and paths.

Everything is in a temp folder; nothing leaves this machine.

  venv/bin/python replica_check.py /tmp/<stage>/server.py
"""
import functools
import importlib.util
import json
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import types

import flask
import requests
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import module_part  # noqa: E402

SERVER = os.path.abspath(sys.argv[1])
logging.getLogger("werkzeug").setLevel(logging.ERROR)
ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if not cond and detail != "" else ""), flush=True)


def raises(kind, fn, *args):
    try:
        fn(*args)
    except kind as exc:
        return str(exc) or "yes"
    return None


TMP = tempfile.mkdtemp(prefix="replica_check_")
LIB, PRIVATE = os.path.join(TMP, "lib"), os.path.join(TMP, "private")
CONFIG, FAVS = {}, {"owner": {}}
USERS = [{"username": "owner", "role": "admin"}, {"username": "guest", "role": "guest"}]
ROOTS = [{"id": "downloads", "name": "Downloads", "path": LIB, "guest_visible": True},
         {"id": "abc123", "name": "Private", "path": PRIVATE},
         {"id": "replica-far", "name": "Another primary's", "path": os.path.join(TMP, "far")}]


def put(base, rel, data, at=1_700_000_000):
    full = os.path.join(base, *rel.split("/"))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else os.urandom(data))
    os.utime(full, (at, at))
    return full


def read(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def require_admin(fn):
    @functools.wraps(fn)
    def view(*args, **kwargs):
        if flask.request.headers.get("X-Test") != "admin":
            return flask.jsonify({"error": "Forbidden"}), 403
        return fn(*args, **kwargs)
    return view


is_admin = lambda u: u.get("role") == "admin"      # noqa: E731
part = module_part.load(SERVER, "replica", {
    "CONFIG": CONFIG, "require_admin": require_admin, "is_admin": is_admin, "load_users": lambda: USERS,
    "_is_hidden_or_partial": lambda n: n.startswith(".") or n.lower().endswith((".part", ".js", ".nfo")),
    "get_all_roots": lambda: ROOTS, "roots_for_user": lambda u: [r for r in ROOTS if is_admin(u) or r.get("guest_visible")],
    "get_authenticated_user": lambda: USERS[0], "user_favorites": lambda name: {r: dict(p) for r, p in FAVS.get(name, {}).items()},
    "ensure_root": lambda *a: None, "set_favorites": lambda *a: None, "invalidate_media_caches": lambda: None, "request_date_rescan": lambda: None,
}, base_dir=TMP, config=CONFIG)
m, primary, secondary = part.names, part.package.primary, part.package.secondary
Entry = part.package.common.Entry

# ---- the 3D cache of both sides: the real engine
spec = importlib.util.spec_from_file_location(
    "stereo_engine", os.path.join(module_part.source(SERVER, "stereo3d"), "server", "engine.py"))
stereo = importlib.util.module_from_spec(spec)
sys.dont_write_bytecode = True
spec.loader.exec_module(stereo)
CFG3D = {"enabled": True, "divergence": 2.0, "convergence": 0.5, "max_eye_long_side": 2160, "mbps_1080": 30,
         "mbps_1440": 50, "mbps_2160": 80, "cache_max_gb": 150}


def stereo_service(name, resolve, **more):
    cache = os.path.join(TMP, "3d-" + name)
    os.makedirs(cache, exist_ok=True)
    return stereo.Service(os.path.join(TMP, name + "-queue.json"), lambda: dict(CFG3D, cache_dir=cache), resolve,
                          lambda: ("http://127.0.0.1:9", ""), **more)


P3D = stereo_service("primary", lambda root, path: os.path.join({r["id"]: r["path"] for r in ROOTS}[root], path))
m["LIBRARY"].stereo = P3D.finished


def convert(root, path, tag=b"3d"):
    """What the primary's worker would have made of the file."""
    ver = stereo.file_version(P3D.resolve_fn(root, path))
    kind = stereo.kind_of(path)
    key = stereo.item_key(ver, "some profile")
    folder = os.path.join(P3D.index().dir, stereo.cache_rel(kind, key))
    os.makedirs(folder, exist_ok=True)
    for name in stereo.RESULT_NAMES[kind]:
        with open(os.path.join(folder, name), "wb") as fh:
            fh.write(tag + name.encode())
    P3D.index().put(key, {"kind": kind, "root": root, "path": path, "version": ver, "created": time.time(), "bytes": 30,
                          "eye_w": 100, "eye_h": 50})


# ---- the wire: counts requests, cuts answers off when told to
class Wire:
    cut = None              # (bytes of a file answer that arrive, or None)
    cut_list = False
    seen = []


@part.app.after_request
def wire(resp):
    route = flask.request.path.rsplit("/", 1)[-1]
    Wire.seen.append((route, flask.request.args.get("path"), flask.request.headers.get("Range"), resp.status_code))
    if route == "file" and Wire.cut is not None and resp.status_code in (200, 206):
        resp.direct_passthrough = False
        data, length = resp.get_data(), resp.headers["Content-Length"]
        if len(data) > Wire.cut:
            resp = flask.Response(iter([data[:Wire.cut]]), resp.status_code, dict(resp.headers))
            resp.headers["Content-Length"] = length
    if route == "manifest" and Wire.cut_list:
        lines = b"".join(x if isinstance(x, bytes) else x.encode() for x in resp.response).splitlines(True)
        resp = flask.Response(b"".join(lines[:-1]), 200)
    return resp


@part.app.route("/other/api/replica/hello")
def elsewhere():
    return flask.redirect(URL + "/api/replica/hello")


httpd = make_server("127.0.0.1", 0, part.app, threaded=True)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
URL = "http://127.0.0.1:%d" % httpd.server_port


class Plain(secondary.Client):
    """Without gzip, so that Wire can cut the list."""
    def __init__(self, *a):
        super().__init__(*a)
        self.http.headers["Accept-Encoding"] = "identity"


class Second:
    """A secondary, without its thread."""

    def __init__(self, name, key, client=secondary.Client, **settings):
        self.dir = os.path.join(TMP, name)
        os.makedirs(self.dir, exist_ok=True)
        self.name, self.client = name, client
        self.settings = dict(m["DEFAULTS"], **settings)
        self.roots, self.favs, self.changes = {}, {}, 0
        s = secondary.Server()
        s.settings, s.folder = lambda: self.settings, lambda: os.path.join(self.dir, "files")
        s.ensure_root = lambda rid, label, path: self.roots.__setitem__(rid, (label, path))
        s.account, s.set_favorites = lambda: "me", self._favourites
        self.rescans = 0
        s.date_rescan = lambda: setattr(self, "rescans", self.rescans + 1)
        s.library_changed = lambda: setattr(self, "changes", self.changes + 1)
        self.s3d = stereo_service(name, lambda root, path: os.path.join(self.dir, "files", root[8:], path),
                                  is_copy_fn=m["is_copy"])
        s.stereo_put, s.stereo_drop, s.stereo_has = self.s3d.put_copy, self.s3d.drop_copy, self.s3d.has_copy
        self.server = s
        self.start()
        self.engine.connection.save(address=URL, key=key)

    def start(self):
        self.engine = secondary.Engine(secondary.Store(os.path.join(self.dir, "state.sqlite")),
                                       secondary.Connection(os.path.join(self.dir, "primary.json")), self.server, self.client)

    def _favourites(self, account, changes):
        for r, p, at in changes:
            if at is None:
                self.favs.pop((r, p), None)
            else:
                self.favs[(r, p)] = at

    def sync(self):
        Wire.seen = []
        self.engine.sync()
        return [s for s in Wire.seen if s[0] == "file"]

    def file(self, rel, root="downloads"):
        return os.path.join(self.dir, "files", root, *rel.split("/"))

    def files(self):
        top = os.path.join(self.dir, "files")
        return sorted(os.path.relpath(os.path.join(d, f), top).replace(os.sep, "/") for d, dirs, fs in os.walk(top)
                      for f in fs if ".partial" not in d)


# ============================================================ what has to happen (no files, no network)
def e(path, size=10, fav=None, at=0, variant="original", version="v1"):
    return Entry("r", path, size, at * 10 ** 9, version, variant=variant, favorite_at=fav)


def paths(entries):
    return [x.path + ("+3d" if x.variant == "3d" else "") for x in entries]


plan = secondary.plan
p = plan([e("old", at=1), e("new", at=9), e("fav1", fav=5), e("fav2", fav=7), e("fav2", fav=7, variant="3d")], {}, 1000)
check("favourites first, then folders, each newest first; 3D right behind its file",
      paths(p.fetch) == ["fav2", "fav2+3d", "fav1", "new", "old"], paths(p.fetch))
p = plan([e("a", fav=3), e("big", 95, fav=2), e("c", fav=1)], {}, 30)
check("what does not fit is left out, smaller ones behind it still come", paths(p.fetch) == ["a", "c"] and paths(p.no_room) == ["big"])
p = plan([e("big", 95), e("big", 5, variant="3d")], {}, 30)
check("no 3D version without its file", not p.fetch and len(p.no_room) == 2)
k = lambda path, variant="original": ("r", path, variant)       # noqa: E731
p = plan([e("a", fav=9), e("b", fav=1)], {k("b"): ("v1", 10)}, 10)
check("a new favourite takes the place of the oldest", paths(p.fetch) == ["a"] and p.delete == [k("b")])
p = plan([e("a"), e("a", variant="3d")], {k("a"): ("v0", 10), k("a", "3d"): ("v1", 10)}, 100)
check("a changed file is fetched again, its 3D version with it", paths(p.fetch) == ["a", "a+3d"] and not p.delete)
have = {k("a"): ("v1", 10), k("gone"): ("v1", 10)}
check("nothing to do when all is there", (lambda p: not p.fetch and not p.delete)(plan([e("a")], {k("a"): ("v1", 10)}, 100)))
check("what left the list goes", plan([e("a")], have, 100).delete == [k("gone")])
p = plan([e("a"), e("b", 85)], have, 100, complete=False)
check("with an incomplete list nothing goes for not being in it, and its space counts", p.delete == [] and paths(p.no_room) == ["b"])

# ============================================================ keys
put(LIB, "pics/one.jpg", b"one" * 1000, 1_600_000_000)
put(LIB, "pics/two.jpg", b"two" * 1000)
put(LIB, "pics/sub/Ünï – 日本.png", b"three" * 10)
put(LIB, "pics/anim.zip", b"zip" * 10)
put(LIB, "pics/anim.js", b"{}")
put(LIB, "pics/empty.jpg", b"")
put(LIB, "pics/x.nfo", b"hidden")
put(LIB, "pics/.trash/gone.jpg", b"trash")
put(LIB, "vids/clip.mp4", 3_000_000)
put(PRIVATE, "secret.jpg", b"secret")
os.makedirs(os.path.join(TMP, "far"))
admin = {"X-Test": "admin"}
web = part.app.test_client()
check("adding a device is for admins", web.post("/api/settings/replica/devices", json={"label": "x"}).status_code == 403)
KEY = web.post("/api/settings/replica/devices", json={"label": "headset"}, headers=admin).get_json()["key"]
check("two devices of one name are refused", web.post("/api/settings/replica/devices", json={"label": "Headset"}, headers=admin).status_code == 400)
check("the key itself is not on the disk", KEY not in open(os.path.join(TMP, "module_replica_devices.json")).read())
check("nor in the settings page's answer", KEY not in web.get("/api/settings/replica", headers=admin).get_data(as_text=True))
rules = [(r.rule, next(iter(r.methods - {"HEAD", "OPTIONS"}))) for r in part.app.url_map.iter_rules() if r.rule.startswith("/api/replica/")]
check("no device route without a key", len(rules) == 6 and all(
    web.open(r, method=x, headers=h).status_code == 401 for r, x in rules for h in ({}, admin, {"X-Replica-Key": "x"})), rules)
_, GUEST = m["DEVICES"].add("guest's", "guest")
get = lambda key, route, **q: requests.get(URL + "/api/replica/" + route, params=q, headers={"X-Replica-Key": key})     # noqa: E731
check("a device sees what its account sees, and no copies of another primary",
      [f["root"] for f in get(KEY, "folders").json()["folders"]] == ["downloads", "abc123"]
      and [f["root"] for f in get(GUEST, "folders").json()["folders"]] == ["downloads"])
check("folders to choose from", [f["path"] for f in get(KEY, "folders", root="downloads", path="pics").json()["folders"]] == ["pics/sub"])
st = os.stat(os.path.join(PRIVATE, "secret.jpg"))
q = dict(root="abc123", path="secret.jpg", variant="original", version="%d-%d" % (st.st_size, st.st_mtime_ns))
check("a file of a library the account does not see is not there", get(KEY, "file", **q).status_code == 200 and get(GUEST, "file", **q).status_code == 404)
check("no way out of a library", all(get(KEY, "file", root="downloads", path=x, variant="original", version="1").status_code == 404
                                     for x in ("../private/secret.jpg", "pics/../../private/secret.jpg", "/etc/passwd", "pics/.trash/gone.jpg")))
os.symlink(PRIVATE, os.path.join(LIB, "link"))
check("nor through a link", get(KEY, "file", **dict(q, root="downloads", path="link/secret.jpg")).status_code == 404)
os.remove(os.path.join(LIB, "link"))
check("another version than the list's is refused", get(KEY, "file", **dict(q, version="1-1")).status_code == 409)

# ============================================================ copying
FAVS["owner"] = {"downloads": {"pics/one.jpg": 1000.5, "vids/clip.mp4": 2000.0, "pics/deleted.jpg": 5.0}}
convert("downloads", "vids/clip.mp4")
a = Second("a", KEY)
got = a.sync()
check("the favourites are there, byte for byte", a.files() == ["downloads/pics/one.jpg", "downloads/vids/clip.mp4"]
      and all(read(a.file(x)) == read(os.path.join(LIB, x)) for x in ("pics/one.jpg", "vids/clip.mp4")), a.files())
check("with their dates", int(os.stat(a.file("pics/one.jpg")).st_mtime) == 1_600_000_000)
check("newest favourite first", [s[1] for s in got] == ["vids/clip.mp4"] * 4 + ["pics/one.jpg"], got)
check("in a library of its own", a.roots == {"replica-downloads": ("Downloads (copy)", os.path.join(a.dir, "files", "downloads"))}, a.roots)
check("marked as favourites, at the time they became some",
      a.favs == {("replica-downloads", "pics/one.jpg"): 1000.5, ("replica-downloads", "vids/clip.mp4"): 2000.0}, a.favs)
st3 = a.s3d.status_for("replica-downloads", "vids/clip.mp4")
folder, _ = a.s3d.entry_files(st3.get("key"))
check("the 3D version is found like one made here", st3["state"] == "done" and read(os.path.join(folder, "sbs.mp4")) == b"3dsbs.mp4", st3)
CFG3D["divergence"] = 3.0
check("whatever this server's 3D settings are", a.s3d.status_for("replica-downloads", "vids/clip.mp4")["state"] == "done")
CFG3D.update(divergence=2.0, cache_max_gb=0)
a.s3d.maintenance()
CFG3D["cache_max_gb"] = 150
check("the 3D cache's own limit does not throw copies out", a.s3d.has_copy("replica-downloads", "vids/clip.mp4"))
check("a favourite copy without 3D is not queued for conversion, asking for it by hand works",
      a.s3d.favourite_added("replica-downloads", "pics/one.jpg", "me") is None or not a.s3d.queue.items)
check("... by hand", a.s3d.request("replica-downloads", "pics/one.jpg")["status"] == "queued")
check("a second run fetches nothing, and the timeline is only told of the first", a.sync() == [] and a.engine.status["no_room"] == 0 and a.rescans == 1)
check("the primary knows how the device is", m["DEVICES"].listing()[0]["status"]["files"] == 2)

a.engine.connection.save(folders=[{"root": "downloads", "path": "pics", "name": "pics"}])
a.sync()
check("a folder: everything a listing shows, and the frame times an animation needs",
      a.files() == ["downloads/pics/anim.js", "downloads/pics/anim.zip", "downloads/pics/one.jpg",
                    "downloads/pics/sub/Ünï – 日本.png", "downloads/pics/two.jpg", "downloads/vids/clip.mp4"], a.files())

put(LIB, "pics/two.jpg", b"TWO" * 1500, 1_700_000_500)
check("a changed file is fetched again", [s[1] for s in a.sync()] == ["pics/two.jpg"] and read(a.file("pics/two.jpg")) == b"TWO" * 1500)
os.remove(a.file("pics/two.jpg"))
check("a copy deleted here comes back", [s[1] for s in a.sync()] == ["pics/two.jpg"])
put(LIB, "vids/clip.mp4", 2_000_000, 1_700_000_600)
a.sync()
check("a changed video loses its old 3D version", a.s3d.status_for("replica-downloads", "vids/clip.mp4")["state"] == "none"
      and not a.s3d.index().entries, a.s3d.index().entries)
convert("downloads", "vids/clip.mp4", b"new")
check("and gets the new one without the video again", {s[1] for s in a.sync()} == {"vids/clip.mp4"}
      and a.s3d.has_copy("replica-downloads", "vids/clip.mp4"))

# ============================================================ favourites
a.favs[("replica-downloads", "pics/two.jpg")] = 77.0
del FAVS["owner"]["downloads"]["pics/one.jpg"]
a.sync()
check("a favourite taken away on the primary goes, one set here stays, the file is still in its folder",
      set(a.favs) == {("replica-downloads", "vids/clip.mp4"), ("replica-downloads", "pics/two.jpg")}
      and os.path.exists(a.file("pics/one.jpg")), a.favs)
del FAVS["owner"]["downloads"]["vids/clip.mp4"]
a.sync()
check("without a reason to keep it the file goes, its 3D version, mark and empty folder too",
      not os.path.exists(a.file("vids")) and not a.s3d.index().entries and ("replica-downloads", "vids/clip.mp4") not in a.favs)

# ============================================================ files that are not the module's
mine = put(a.dir, "files/downloads/pics/mine.jpg", b"my own")
clash = put(a.dir, "files/downloads/pics/new.jpg", b"my new")
put(LIB, "pics/new.jpg", b"their new one")
a.sync()
check("a file of the owner in the way is left alone, and said", read(clash) == b"my new" and "new.jpg" in str(a.engine.status["problems"]))
a.engine.connection.save(folders=[])
a.sync()
check("nothing selected: the copies go, the owner's files stay", a.files() == ["downloads/pics/mine.jpg", "downloads/pics/new.jpg"], a.files())

# ============================================================ lists that cannot be trusted
FAVS["owner"] = {"downloads": {"pics/one.jpg": 1.0}, "abc123": {"secret.jpg": 2.0}}
b = Second("b", KEY, client=Plain)
b.sync()
both = ["abc123/secret.jpg", "downloads/pics/one.jpg"]
check("two libraries", b.files() == both, b.files())
shutil.move(os.path.join(PRIVATE, "secret.jpg"), os.path.join(TMP, "secret.jpg"))
b.sync()
check("an empty library on the primary is a missing drive: the copies stay", b.files() == both and "Private" not in str(b.favs)
      and "abc123" in str(b.engine.status["problems"]), b.engine.status)
check("and so do their marks", ("replica-abc123", "secret.jpg") in b.favs)
shutil.move(os.path.join(TMP, "secret.jpg"), os.path.join(PRIVATE, "secret.jpg"))
FAVS["owner"] = {}
Wire.cut_list = True
check("a list that was cut off changes nothing", raises(secondary.Unreachable, b.sync) and b.files() == both)
Wire.cut_list = False
b.sync()
check("the same list, whole: they go", b.files() == [])
real = primary.Folder.entries
b.engine.connection.save(folders=[{"root": "downloads", "path": "pics", "name": "pics"}])
b.sync()
n = len(b.files())


def breaks(listing, args):
    yield next(real(listing, args))
    raise OSError("disk error")


primary.Folder.entries = staticmethod(breaks)
b.sync()
primary.Folder.entries = staticmethod(real)
check("an error in the middle of the list: nothing goes", len(b.files()) == n and "disk error" in str(b.engine.status["problems"]))
b.engine.connection.save(folders=[{"root": "downloads", "path": "nowhere", "name": "x"}])
b.sync()
check("a chosen folder that is not there: nothing goes, and it is said", len(b.files()) == n and "nowhere" in str(b.engine.status["problems"]))
bad = [{"root": "r", "path": x, "size": 1, "mtime_ns": 1, "version": "1"} for x in ("../x", "/x", "a/../../x", "a\\..\\x", ".x/y", "a//b", "")]
bad += [dict(bad[0], path="x", root="../r"), dict(bad[0], path="x", parts=[["../x.jpg", 1]]), dict(bad[0], path="x", size=-1), {"root": "r"}]
check("a primary cannot name a place outside", all(raises(part.package.common.ReplicaError, Entry.from_json, x) for x in bad))

# ============================================================ only favourites
put(LIB, "only/liked.jpg", 700)
put(LIB, "only/other.jpg", 700)
put(LIB, "elsewhere/liked.jpg", 700)
before = {r: dict(p) for r, p in FAVS[USERS[0]["username"]].items()}
FAVS[USERS[0]["username"]] = {"downloads": {"only/liked.jpg": 5.0, "elsewhere/liked.jpg": 6.0}}
o = Second("o", KEY)
o.engine.connection.save(folders=[{"root": "downloads", "path": "only", "name": "only"}])
o.sync()
every = ["elsewhere/liked.jpg", "only/liked.jpg", "only/other.jpg"]
names = lambda: sorted(p for p in every if os.path.exists(o.file(p)))      # noqa: E731
check("off: the chosen folders and the favourites", names() == every, names())
o.settings["only_favorites"] = True
got = o.sync()
check("only favourites: the rest of the folder goes, nothing is fetched twice", names() == every[:2] and got == [], (names(), got))
check("... and the choice of folders is kept", [f["path"] for f in o.engine.connection.folders] == ["only"])
check("... also when favourites beside folders were switched off", o.engine.selections(dict(o.settings, favorites=False)) == [{"kind": "favorites"}])
o.settings["only_favorites"] = False
o.sync()
check("off again: the folder comes back", names() == every, names())
check("the settings page is told", web.get("/api/settings/replica", headers=admin).get_json()["only_favorites"] is False)
FAVS[USERS[0]["username"]] = before
for rel in every:
    os.remove(os.path.join(LIB, *rel.split("/")))

# ============================================================ transfers that break off, restarts, space
put(LIB, "big/film.mp4", 5_000_000)
c = Second("c", KEY, favorites=False)
c.engine.connection.save(folders=[{"root": "downloads", "path": "big", "name": "big"}])
Wire.cut = 3_500_000
check("a transfer that breaks off leaves no file in the library", raises(secondary.Unreachable, c.sync) and c.files() == [])
Wire.cut = None
c.start()
got = c.sync()
check("after a restart it goes on where it was", [s[2:] for s in got] == [("bytes=3145728-", 206)]
      and read(c.file("big/film.mp4")) == read(os.path.join(LIB, "big/film.mp4")), got)
check("and tidies up", os.listdir(os.path.join(c.dir, "files", ".partial")) == [])
Wire.cut = 1_000_000
put(LIB, "big/film.mp4", 4_000_000, 1_700_001_000)
raises(secondary.Unreachable, c.sync)
Wire.cut = None
put(LIB, "big/film.mp4", 4_000_000, 1_700_002_000)
got = c.sync()
check("a file that changed in between is not pieced together from two", got[0][2] is None
      and read(c.file("big/film.mp4")) == read(os.path.join(LIB, "big/film.mp4")), got)
os.rename(os.path.join(c.dir, "files"), os.path.join(c.dir, "away"))
os.makedirs(os.path.join(c.dir, "files"))
check("the drive for copies is missing: nothing is written under it, nothing forgotten", raises(part.package.common.ReplicaError, c.sync)
      and os.listdir(os.path.join(c.dir, "files")) == [] and c.engine.store.totals()["files"] == 1)
os.rmdir(os.path.join(c.dir, "files"))
os.rename(os.path.join(c.dir, "away"), os.path.join(c.dir, "files"))
c.engine.store.db.close()
with open(os.path.join(c.dir, "state.sqlite"), "wb") as fh:
    fh.write(b"not a database" * 1000)
for ext in ("-wal", "-shm"):
    if os.path.exists(os.path.join(c.dir, "state.sqlite" + ext)):
        os.remove(os.path.join(c.dir, "state.sqlite" + ext))
c.start()
got = c.sync()
check("a damaged list of copies is rebuilt from the files, without fetching them", got == [] and c.engine.store.totals()["files"] == 1, got)
c.engine.store.db.execute("PRAGMA user_version=99")
c.engine.store.db.close()
check("one of a newer version is not touched", raises(part.package.common.ReplicaError, c.start))

real_usage = secondary.shutil.disk_usage
secondary.GB, GB = 1000, secondary.GB               # limits in KB, to have small files
secondary.KEEP_FREE = 0
for i in range(5):
    put(LIB, "many/%d.jpg" % i, 1000, 1_700_000_000 + i)
d = Second("d", KEY, favorites=False, max_gb=3)
d.engine.connection.save(folders=[{"root": "downloads", "path": "many", "name": "many"}])
d.sync()
check("the limit holds, the newest are kept", d.files() == ["downloads/many/%d.jpg" % i for i in (2, 3, 4)] and d.engine.status["no_room"] == 2, d.files())
put(LIB, "many/9.jpg", 1000, 1_700_000_100)
d.sync()
check("a newer one takes the oldest one's place", d.files() == ["downloads/many/%d.jpg" % i for i in (3, 4, 9)], d.files())
secondary.shutil.disk_usage = lambda p: types.SimpleNamespace(free=0)
d.settings["max_gb"] = 100
d.sync()
check("a full disk: what is there stays, nothing is added", d.files() == ["downloads/many/%d.jpg" % i for i in (3, 4, 9)])
secondary.shutil.disk_usage = real_usage
secondary.GB, secondary.KEEP_FREE = GB, 2 * GB

# ============================================================ the wake-up, and the thread
mark = m["CHANGES"].mark()
t = time.monotonic()
check("nothing new: the wait ends by itself", get(KEY, "wait", since=mark, seconds=1).json()["mark"] == mark and 0.9 < time.monotonic() - t < 4)
threading.Timer(0.3, part.host.emit, ("favorite.changed", "owner", "downloads", "x", True, 1)).start()
t = time.monotonic()
check("a favourite ends it at once", get(KEY, "wait", since=mark, seconds=30).json()["mark"] != mark and time.monotonic() - t < 5)
check("a mark of before a restart of the primary ends it at once", get(KEY, "wait", since="old:1", seconds=30).json()["mark"] != "old:1")


def eventually(cond, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not cond():
        time.sleep(0.05)
    return bool(cond())


secondary.Engine.MIN_GAP_S = secondary.Engine.SETTLE_S = 0.2
secondary.Engine.BACKOFF_S = (0.3, 0.6)
FAVS["owner"] = {"downloads": {"pics/one.jpg": 1.0}}
f = Second("f", KEY)
runner = threading.Thread(target=f.engine.run, daemon=True)
runner.start()
check("the thread compares at its start", eventually(lambda: f.files() == ["downloads/pics/one.jpg"]))
time.sleep(0.5)
FAVS["owner"]["downloads"]["pics/two.jpg"] = 2.0
part.host.emit("favorite.changed", "owner", "downloads", "pics/two.jpg", True, 2.0)
check("and a new favourite arrives by itself", eventually(lambda: len(f.files()) == 2))
good = f.engine.connection.data["address"]
f.engine.connection.save(address="http://127.0.0.1:9")
part.host.emit("library.changed")
check("away from the primary the copies stay, and it says why", eventually(lambda: "does not answer" in str(f.engine.status["error"])) and len(f.files()) == 2)
FAVS["owner"]["downloads"]["vids/clip.mp4"] = 3.0
f.engine.connection.save(address=good)
check("back again it catches up", eventually(lambda: len(f.files()) == 3 and f.engine.status["error"] is None), f.engine.status)
slow = threading.Event()
f.server.hold = lambda: slow.wait(0.4)
f.engine.connection.save(folders=[{"root": "downloads", "path": "many", "name": "many"}])
f.engine.compare_now()
eventually(lambda: f.engine.progress and f.engine.progress["done"] >= 1)
f.engine.connection.save(folders=[])
f.engine.compare_now()
f.engine.compare_now()
check("another selection during a run is taken up at once", eventually(lambda: f.engine.status["state"] == "idle" and len(f.files()) == 3), f.files())
f.engine.stop()
part.host.emit("library.changed")               # it may be listening
runner.join(5)
check("the thread ends when the server does", not runner.is_alive())

# ============================================================ connecting
put_ = lambda **b: web.put("/api/settings/replica/primary", json=b, headers=admin)        # noqa: E731
check("a wrong key is said", "key" in put_(address=URL, key="nonsense").get_json()["error"])
check("so is an address where nobody is", "not answer" in put_(address="127.0.0.1:9", key=KEY).get_json()["error"])


check("the key does not follow a redirect", "sign-in" in put_(address=URL + "/other", key=KEY).get_json()["error"])
CONFIG["replica"]["enabled"] = False            # this one shall not copy from itself
r = put_(address=URL, key=KEY)
check("connected", r.status_code == 200 and r.get_json()["name"], r.get_data())
over = web.get("/api/settings/replica", headers=admin).get_json()
check("the page hears of it, without the key", over["primary"]["address"] == URL and KEY not in json.dumps(over))
check("the primary's folders can be looked at from here", len(web.get("/api/settings/replica/browse", headers=admin).get_json()["folders"]) == 2)
r = web.put("/api/settings/replica/folders", json={"root": "downloads", "path": "../x", "on": True}, headers=admin)
check("a folder outside cannot be chosen", r.status_code == 400)
web.delete("/api/settings/replica/primary", headers=admin)
check("disconnected", web.get("/api/settings/replica", headers=admin).get_json()["primary"] is None)
did = next(x["id"] for x in m["DEVICES"].listing() if x["label"] == "headset")
web.delete("/api/settings/replica/devices/" + did, headers=admin)
check("a removed device is refused", get(KEY, "hello").status_code == 401 and "key" in str(raises(part.package.common.ReplicaError, d.sync)))

httpd.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS" if ok else "FAILED", flush=True)
sys.exit(0 if ok else 1)
