"""Harness: the review queue, auto-trash, the training queue, the account profiles and the labels - the 12 routes,
who may use them, the automatic trash pass and its settings field.

    python tests/server_checks/review_check.py <staged server.py>

It runs the same checks against either form of the feature and says which one it found:

  server.py   the routes are still in the staged server.py: they are taken out of its AST, with media_review.py from
              next to it.
  module      they are not: modules/review (next to the staged file, else in $LIVE_DIR, else in the repo this file is
              in) is installed by module_manager into a temp folder and loaded by module_host, through the staged
              server.py's own MODULES line, so a name it does not export is found here. The feature must then also be
              gone from a server without the module.

Everything is driven over HTTP on a Flask app of the check's own. Real: the routes, require_admin, root visibility,
path resolving, the settings routes, load_config, media_ai and its database. Faked: who is signed in, the list of
libraries, build_entries_for (a listing entry per file that exists) and trash_resolved (moves the files into a temp
folder, marks them in the index as the real one does, and notes how it was called). Database, config and media files
are in a temp folder; nothing of the live server is read or touched.
"""
import ast
import dis
import gc
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback

sys.dont_write_bytecode = True      # no __pycache__ beside the staged files or the module's source

SERVER = os.path.abspath(sys.argv[1])
PLACES = [os.path.dirname(SERVER)]
if os.environ.get("LIVE_DIR"):
    PLACES.append(os.environ["LIVE_DIR"])
PLACES.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path[:0] = [p for i, p in enumerate(PLACES) if p not in PLACES[:i]]

TMP = os.path.realpath(tempfile.mkdtemp(prefix="review_check_"))
os.environ["MEDIA_AI_DIR"] = os.path.join(TMP, "ai")        # before media_ai is imported: never the live index
os.makedirs(os.environ["MEDIA_AI_DIR"])

try:
    import fcntl  # noqa: F401
except ImportError:                 # not Linux: server.py's settings import modules that need it. Empty on purpose:
    sys.modules["fcntl"] = type(sys)("fcntl")       # nothing checked here locks a file, and what tried would fail

import media_ai  # noqa: E402
import module_host  # noqa: E402
import module_manager as mm  # noqa: E402
from flask import Flask, jsonify, request  # noqa: E402

SRC = open(SERVER, encoding="utf-8").read()
TREE = ast.parse(SRC)
FAILS = []

ROUTES = {
    "/api/media/profiles": {"GET"},
    "/api/media/profiles/<source>/<handle>": {"POST"},
    "/api/media/review": {"GET"},
    "/api/media/review/auto": {"GET", "POST"},
    "/api/media/review/scan": {"POST"},
    "/api/media/review/decide": {"POST"},
    "/api/media/training": {"GET"},
    "/api/media/training/decide": {"POST"},
    "/api/media/labels/mine": {"GET"},
    "/api/media/labels/<int:label_id>": {"POST"},
    "/api/media/labels/stats": {"GET"},
    "/api/media/labels/export": {"GET"},
}
KEY = "auto_trash_reasons"
NO_SUBJECT, SCREENSHOT = "no subject", "screenshot in a photo profile"
OPTIONS = ["no subject", "screenshot in a photo profile", "reaction meme", "official or promotional art",
           "photo in a drawn profile", "sketch in an art profile", "drawing in a photo profile", "photo on pixiv"]
COS, ART = "twitter/@cos/", "twitter/@art/"


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  ({str(detail)[:600]})"))
    if not cond:
        FAILS.append(name)


# ---------------------------------------------------------------- server.py out of its AST
DEFS, IMPORTS = {}, {}
for _node in TREE.body:
    if isinstance(_node, (ast.Import, ast.ImportFrom)):
        for _a in _node.names:
            IMPORTS[(_a.asname or _a.name).split(".")[0]] = _node
    elif isinstance(_node, (ast.FunctionDef, ast.ClassDef)):
        DEFS[_node.name] = _node
    elif isinstance(_node, (ast.Assign, ast.AnnAssign)):
        for _t in (_node.targets if isinstance(_node, ast.Assign) else [_node.target]):
            for _n in ast.walk(_t):
                if isinstance(_n, ast.Name):
                    DEFS.setdefault(_n.id, _node)


def routes_of(node):
    """The URL rules a function is decorated with."""
    return [d.args[0].value for d in getattr(node, "decorator_list", ())
            if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr == "route"
            and d.args and isinstance(d.args[0], ast.Constant)]


IN_SERVER = {n.name: r for n in DEFS.values() for r in routes_of(n) if r in ROUTES}
MODE = "server.py" if IN_SERVER else "module"


def names_used(code):
    out = set()
    for ins in dis.get_instructions(code):
        if ins.opname in ("LOAD_GLOBAL", "LOAD_NAME"):
            out.add(ins.argval)
    for const in code.co_consts:
        if hasattr(const, "co_code"):
            out |= names_used(const)
    return out


class Trash:
    """trash_resolved as far as its callers see it."""

    def __init__(self, folder):
        self.folder, self.calls = folder, []
        self.fail, self.error, self.gate = set(), None, None

    def __call__(self, resolved, mode, user, reason=None):
        conn = media_ai.connect(TMP)
        thread = threading.current_thread()
        self.calls.append({"items": [(r, p) for r, p, _ in resolved], "mode": mode, "user": dict(user),
                           "reason": reason, "thread": thread.name, "daemon": thread.daemon,
                           "labels": conn.execute("SELECT COUNT(*) FROM labels").fetchone()[0]})
        if self.gate is not None:
            self.gate.wait(20)
        if self.error:
            raise RuntimeError(self.error)
        batch = "batch-%d" % len(self.calls)
        deleted, failed = [], []
        for root, path, full in resolved:
            if path in self.fail:
                failed.append({"path": path, "error": "in use"})
                continue
            os.makedirs(os.path.join(self.folder, batch), exist_ok=True)
            os.replace(full, os.path.join(self.folder, batch, "%d" % len(deleted)))
            deleted.append({"root": root, "path": path, "files": [], "category": None})
        media_ai.set_trashed(conn, [(d["root"], d["path"]) for d in deleted], True)
        return batch, deleted, [], failed


class World:
    """One server: a Flask app with the feature on it, and what it needs of the staged server.py."""

    def __init__(self, name, with_module):
        self.dir = os.path.join(TMP, name)
        self.media = os.path.join(self.dir, "media")
        self.second = os.path.join(self.dir, "second")
        self.gone = os.path.join(self.dir, "gone")      # no library any more; its files are still there
        for d in (self.media, self.second, self.gone, os.path.join(self.dir, "trash")):
            os.makedirs(d)
        self.roots = [{"id": "downloads", "name": "Downloads", "path": self.media, "guest_visible": True},
                      {"id": "second", "name": "Second", "path": self.second}]
        self.trash = Trash(os.path.join(self.dir, "trash"))
        self.app = Flask("review_check_" + name)
        self.app.testing = True             # a NameError in a route reaches call(), which loads what is missing
        users = {"ann": {"username": "ann", "role": "admin"}, "gus": {"username": "gus", "role": "guest"}}

        def unreachable(*_a, **_k):
            raise RuntimeError("not to be called in this check")

        self.ns = {
            "__name__": "review_check_server", "__file__": os.path.join(self.dir, "server.py"),
            "app": self.app, "BASE_DIR": TMP, "CONFIG_FILE": os.path.join(self.dir, "config.json"),
            "INDEXER_CONFIG_FILE": os.path.join(self.dir, "indexer_config.json"),
            "WEB_FILES_DIR": os.path.join(self.dir, "web"),
            "get_authenticated_user": lambda: users.get(request.headers.get("Remote-User", "")),
            "get_all_roots": lambda: self.roots,
            "get_root": lambda rid: next((r for r in self.roots if r["id"] == (rid or "downloads")), None),
            "build_entries_for": self.entries, "trash_resolved": self.trash,
            "RESTART": type("Restart", (), {"add_probe": lambda *a: None, "on_exit": lambda *a: None,
                                            "hold_while_draining": lambda *a: None})(),
            "GPU": type("NoWorker", (), {"sync": staticmethod(lambda: None)})(), "_gpu_changed": lambda: None,
            "_stereo3d_backfill_wake": threading.Event(), "subprocess": type("No", (), {"run": unreachable})(),
        }
        mm.INSTALL_DIR = os.path.join(self.dir, "web", "js", "modules")
        mm.PREVIOUS_DIR = os.path.join(mm.INSTALL_DIR, ".previous")
        mm.REMOVED_DIR = os.path.join(mm.INSTALL_DIR, ".removed")
        mm.SERVER_INSTALL_DIR = os.path.join(self.dir, "server_modules")
        self.code = None                    # the globals the routes run in
        asked = ()
        if with_module:
            source = next((os.path.join(p, "modules") for p in PLACES
                           if os.path.isfile(os.path.join(p, "modules", "review", "module.json"))), None)
            if source is None:
                raise RuntimeError("the routes are not in server.py and there is no modules/review in "
                                   + ", ".join(PLACES))
            mm.install_local("review", source_dir=source)
            asked = self.module_names(os.path.join(source, "review", "server", "__init__.py"))
        self.make_host(asked)
        if with_module:
            for key in [k for k in sys.modules if k.split(".")[0] == "atri_module_review"]:
                del sys.modules[key]
            self.host.load_all()
            check("the module is installed and running", self.host.running("review"), self.host.loaded)
            self.code = vars(sys.modules["atri_module_review"])
        elif MODE == "server.py":
            for fn in sorted(IN_SERVER, key=lambda n: DEFS[n].lineno):
                self.load_deep(fn)
            self.code = self.ns
        for fn in ("get_settings", "put_settings"):
            self.load(fn)

    @staticmethod
    def module_names(path):
        for node in ast.parse(open(path, encoding="utf-8").read()).body:
            if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "NAMES" for t in node.targets):
                return ast.literal_eval(node.value)
        return ()

    def make_host(self, asked):
        """MODULES as the staged server.py makes it, exporting only what the module asks for (the rest of the
        exports would pull half of server.py in)."""
        node = next(n for n in TREE.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", "") == "MODULES" for t in n.targets))
        node = ast.parse(ast.unparse(node)).body[0]
        for kw in node.value.keywords:
            if kw.arg == "exports":
                keep = [(k, v) for k, v in zip(kw.value.keys, kw.value.values) if k.value in asked]
                kw.value.keys, kw.value.values = [k for k, _ in keep], [v for _, v in keep]
                for _, v in keep:
                    for n in ast.walk(v):
                        if isinstance(n, ast.Name) and n.id not in self.ns:
                            self.load_deep(n.id)
        self.ns.setdefault("module_host", module_host)
        self.resolve(lambda: exec(compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec"), self.ns))
        self.host = self.ns["MODULES"]
        self.host.cache_s = 0
        self.host.log = lambda text: "[Warning]" in text and print("     " + text)

    # ---- names of server.py, on demand
    def load(self, name):
        node = IMPORTS.get(name) or DEFS[name]
        code = compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec")
        self.resolve(lambda: exec(code, self.ns))

    def load_deep(self, name):
        """Load a name and everything its code mentions: a route that catches its own exceptions would hide a
        name that is missing."""
        if name in self.ns or (name not in DEFS and name not in IMPORTS):
            return
        node = DEFS.get(name)
        if node is not None:
            for used in names_used(compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec")):
                if used != name and used not in self.ns:
                    if used in IMPORTS or not isinstance(DEFS.get(used), ast.FunctionDef):
                        self.load_deep(used)
        self.load(name)
        if isinstance(node, ast.FunctionDef):
            for used in names_used(compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec")):
                self.load_deep(used)

    def resolve(self, thunk):
        for _ in range(400):
            try:
                return thunk()
            except NameError as exc:
                missing = getattr(exc, "name", None) or str(exc).split("'")[1]
                if missing in self.ns or (missing not in DEFS and missing not in IMPORTS):
                    raise
                self.load(missing)
        raise RuntimeError("names did not resolve")

    # ---- fakes and requests
    def full(self, root, path):
        base = {"downloads": self.media, "second": self.second, "gone": self.gone}.get(root)
        return os.path.join(base, *path.split("/")) if base else None

    def entries(self, pairs):
        out = []
        for row in pairs:
            full = self.full(row[0], row[1])
            if full and os.path.isfile(full) and os.path.getsize(full):
                out.append({"root": row[0], "path": row[1], "name": os.path.basename(row[1]), "is_dir": False,
                            "size": os.path.getsize(full), "mtime": os.path.getmtime(full), "type": "image"})
        return out

    def call(self, method, url, body=None, user="ann"):
        """(status, JSON) of one request."""
        resp = self.raw(method, url, body, user)
        return resp.status_code, resp.get_json(silent=True)

    def raw(self, method, url, body=None, user="ann"):
        headers = {"Remote-User": user} if user else {}
        return self.resolve(lambda: self.app.test_client().open(url, method=method, json=body, headers=headers))

    def set_rules(self, rules):
        status, out = self.call("PUT", "/api/settings", {"values": {KEY: rules}})
        if status != 200:
            raise RuntimeError("could not set the rules: %s" % out)

    def wait_auto(self):
        for _ in range(1500):
            status, st = self.call("GET", "/api/media/review/auto")
            if not st["running"]:
                return st
            time.sleep(0.02)
        raise RuntimeError("the auto-trash pass did not end")


# ---------------------------------------------------------------- the library
def db():
    return media_ai.connect(TMP)


class Library:
    def __init__(self, world):
        self.w, self.ids = world, {}

    def add(self, path, tags, root="downloads", on_disk=True, trashed=None, tagged=True):
        cur = db().execute("INSERT INTO media (root, path, kind, tags, trashed) VALUES (?,?,'image',?,?)",
                           (root, path, json.dumps(tags) if tagged else "", trashed))
        mid = self.ids[path] = cur.lastrowid
        db().executemany("INSERT INTO media_tags (media_id, tag, category, p) VALUES (?,?,'general',?)",
                         [(mid, t, p) for t, p in tags.items()])
        db().commit()
        full = self.w.full(root, path)
        if on_disk and full:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as fh:
                fh.write(b"picture")
        return mid

    def there(self, path, root="downloads"):
        return os.path.isfile(self.w.full(root, path))


# path -> (tags, reason, detail, score): one file for each thing a rule can say.
FLAGGED = {
    COS + "meme.jpg": ({"meme": 0.95, "english_text": 0.8},
                       "reaction meme", "a meme with a caption (english_text)", 0.95),
    COS + "merch.jpg": ({"merchandise": 0.92, "magazine_cover": 0.7},
                        "merchandise, not a photo of a person",
                        "printed goods on display (merchandise, magazine_cover)", 0.92),
    COS + "food.jpg": ({"no_humans": 0.99, "food": 0.9},
                       NO_SUBJECT, "nobody in the picture (no_humans, food)", 0.99),
    COS + "shot.jpg": ({"gameplay_mechanics": 0.9}, SCREENSHOT, "game or app capture (gameplay_mechanics)", 0.9),
    COS + "chibi.jpg": ({"chibi": 0.85}, "drawing in a photo profile", "a chibi drawing", 0.85),
    COS + "drawn.jpg": ({"sketch": 0.9, "monochrome": 0.8},
                        "drawing in a photo profile", "drawn (sketch, monochrome)", 0.9),
    ART + "photo.jpg": ({"realistic": 0.9, "lips": 0.7},
                        "photo in a drawn profile", "photographic (realistic, lips)", 0.9),
    ART + "desk.jpg": ({"realistic": 0.88, "no_humans": 0.55},
                       "photo of no-one in an art profile", "photographic, nobody in it (realistic)", 0.88),
    ART + "sketch.jpg": ({"sketch": 0.8, "monochrome": 0.75},
                         "sketch in an art profile", "black and white, not a comic (sketch, monochrome)", 0.8),
    ART + "promo.jpg": ({"copyright_name": 0.9, "logo": 0.6}, "official or promotional art",
                        "carries a company credit (copyright_name, logo)", 0.9),
    "pixiv/77/photo.jpg": ({"realistic": 0.9}, "photo on pixiv", "photographic (realistic)", 0.9),
    # the kind comes from the owner's mark: these accounts are too small to be measured
    "twitter/@mark/photo.jpg": ({"realistic": 0.95}, "photo in a drawn profile", "photographic (realistic)", 0.95),
    "twitter/@mix/empty.jpg": ({"no_humans": 0.9}, NO_SUBJECT, "nobody in the picture (no_humans)", 0.9),
}
# path -> tags: close to a rule, and not to be suggested.
FINE = {
    COS + "meme_without_caption.jpg": {"meme": 0.97},
    COS + "strip_game.jpg": {"meme": 0.9, "english_text": 0.9, "twitter_strip_game_(meme)": 0.9},
    COS + "somebody_in_one_frame.mp4": {"no_humans": 0.99, "1girl": 0.99},
    COS + "poster_on_the_wall.jpg": {"poster_(object)": 0.9, "solo": 0.95, "realistic": 0.8},
    COS + "game_overlay.mp4": {"gameplay_mechanics": 0.9, "cosplay": 0.95},
    COS + "one_drawn_marker.jpg": {"monochrome": 0.9},
    COS + "sticker_on_a_photo.jpg": {"chibi": 0.9, "chibi_inset": 0.9},
    COS + "no_marker_at_all.jpg": {"1girl": 0.9},
    ART + "manga.jpg": {"monochrome": 0.9, "comic": 0.9},
    ART + "hardly_a_photo.jpg": {"realistic": 0.55},
    ART + "drawn_over_a_photo.jpg": {"photo_background": 0.9, "speech_bubble": 0.8},
    "twitter/@few/1.jpg": {"no_humans": 0.99},          # too few files to be any kind of account
    "twitter/@few/2.jpg": {"no_humans": 0.99},
    "twitter/@mark/sketch.jpg": {"sketch": 0.9},        # the account is excused from the sketch rule
    "twitter/@mix/photo.jpg": {"realistic": 0.9},       # mixed: a photo is as good as a drawing
    "pixiv/77/drawing.jpg": {"blush": 0.9},
    "youtube/clip.mp4": {"no_humans": 0.99, "english_text": 0.9},      # belongs to no account
}
SECOND, GONE, MISSING = COS + "second.jpg", COS + "gone.jpg", COS + "missing.jpg"
UMLAUT = ART + "gr\u00fcn.jpg"


def fill(lib):
    for i in range(12):
        lib.add(COS + "b%02d.jpg" % i, {"realistic": 0.9, "1girl": 0.9, "solo": 0.9})
    for i in range(29):
        lib.add(ART + "b%02d.jpg" % i, {"blush": 0.9, "1girl": 0.9})
    lib.add(UMLAUT, {"blush": 0.9, "1girl": 0.9})
    for path, row in FLAGGED.items():
        lib.add(path, row[0])
    for path, tags in FINE.items():
        lib.add(path, tags)
    lib.add(SECOND, {"no_humans": 0.97}, root="second")
    lib.add(GONE, {"no_humans": 0.96}, root="gone")                 # a library that is no longer configured
    lib.add(MISSING, {"no_humans": 0.94}, on_disk=False)            # in the index, not on the disk
    lib.add(COS + "in_the_trash.jpg", {"no_humans": 0.99}, trashed=1.0)
    lib.add(COS + "not_tagged.jpg", {}, tagged=False)


def suggestions():
    return {r["path"]: (r["reason"], r["detail"], r["score"], r["state"]) for r in db().execute(
        "SELECT m.path, s.reason, s.detail, s.score, s.state FROM suggestions s JOIN media m ON m.id = s.media_id")}


def labels(where="1=1"):
    return [dict(r) for r in db().execute("SELECT * FROM labels WHERE %s ORDER BY id" % where)]


def everything():
    return [[tuple(r) for r in db().execute("SELECT * FROM %s ORDER BY 1, 2" % t)]
            for t in ("suggestions", "labels", "profiles")]


# ---------------------------------------------------------------- the checks
def route_checks(w):
    found = {}
    for rule in w.app.url_map.iter_rules():
        if re.match(r"/api/media/(review|training|labels|profiles)\b", rule.rule):
            found.setdefault(rule.rule, set()).update(rule.methods - {"HEAD", "OPTIONS"})
    check("the 12 routes with their methods, and no other below them", found == ROUTES, found)


def requests_of_all():
    for rule, methods in ROUTES.items():
        for method in sorted(methods):
            url = rule.replace("<source>/<handle>", "twitter/@cos").replace("<int:label_id>", "1")
            yield method, url


def access_checks(w, lib):
    db().execute("INSERT INTO suggestions (media_id, reason, score, state) VALUES (?, ?, 0.9, 'pending')",
                 (lib.ids[COS + "food.jpg"], NO_SUBJECT))
    db().execute("INSERT INTO labels (id, queue, path, flagged, verdict) VALUES (1, 'training', 'x', 0, 'belongs')")
    db().commit()
    before, threads = everything(), threading.active_count()
    # a body that would do something, sent to every route that takes one
    body = {"kind": "anime", "media_ids": [lib.ids[COS + "food.jpg"]], "decision": "delete", "delete": True,
            "decisions": [{"media_id": lib.ids[COS + "food.jpg"], "verdict": "belongs"}]}
    for method, url in requests_of_all():
        for who, status, error in ((None, 401, "Unauthorized"), ("gus", 403, "Forbidden")):
            got = w.call(method, url, body if method == "POST" else None, user=who)
            check("%s %s: %s gets %d" % (method, url, "nobody signed in" if who is None else "a guest", status),
                  got == (status, {"error": error}), got)
    check("... and none of those requests changed or started anything",
          everything() == before and not w.trash.calls and threading.active_count() == threads
          and lib.there(COS + "food.jpg"))
    db().execute("DELETE FROM suggestions")
    db().execute("DELETE FROM labels")
    db().commit()


def settings_checks(w):
    status, data = w.call("GET", "/api/settings")
    section = next((s for s in data["schema"] if any(f["key"] == KEY for f in s["fields"])), {"id": None, "fields": []})
    keys = [f["key"] for f in section["fields"]]
    check("settings: one field for the trusted rules, in Image processing",
          status == 200 and section["id"] == "image_processing"
          and sum(f["key"] == KEY for s in data["schema"] for f in s["fields"]) == 1, section["id"])
    field = next((f for f in section["fields"] if f["key"] == KEY), {})
    check("... with its type, options, label and warning colour",
          field.get("type") == "multi" and field.get("options") == OPTIONS and field.get("danger") is True
          and field.get("label") == "Rules that trash without review" and "ban" in field.get("help", ""), field)
    at = keys.index(KEY) if KEY in keys else -1
    check("... where it was: after the files read in parallel, before the nightly measuring",
          at > 0 and keys[at - 1:at + 2] == ["indexer.prep_workers", KEY, "dimensions_backfill.enabled"], keys)
    check("the default: no subject, and screenshots in a photo profile",
          data["values"].get(KEY) == [NO_SUBJECT, SCREENSHOT], data["values"].get(KEY))
    auto = lambda: w.call("GET", "/api/media/review/auto")[1]["reasons"]  # noqa: E731
    check("... and the pass uses it", auto() == [NO_SUBJECT, SCREENSHOT], auto())

    def stored():
        with open(w.ns["CONFIG_FILE"], encoding="utf-8") as fh:
            return json.load(fh)

    w.set_rules(["photo on pixiv", NO_SUBJECT])
    check("saved: written to config.json under the same key, in the rules' own order",
          stored().get(KEY) == [NO_SUBJECT, "photo on pixiv"], stored().get(KEY))
    check("... shown by the settings page and followed by the pass at once",
          w.call("GET", "/api/settings")[1]["values"][KEY] == [NO_SUBJECT, "photo on pixiv"] == auto(), auto())
    for bad in (["delete everything"], "no subject", None, ["merchandise, not a photo of a person"]):
        status, out = w.call("PUT", "/api/settings", {"values": {KEY: bad, "trash_purge_days": 77}})
        check("refused, and nothing written: %r" % (bad,),
              status == 400 and list(out["errors"]) == [KEY] and stored()[KEY] == [NO_SUBJECT, "photo on pixiv"]
              and stored().get("trash_purge_days") != 77, out)
    w.ns["CONFIG"][KEY] = ["no such rule", SCREENSHOT]
    check("a rule name in config.json that does not exist is ignored",
          auto() == [SCREENSHOT] == w.call("GET", "/api/settings")[1]["values"][KEY], auto())
    w.ns["CONFIG"][KEY] = "everything"
    check("something that is not a list means the default",
          auto() == [NO_SUBJECT, SCREENSHOT] == w.call("GET", "/api/settings")[1]["values"][KEY], auto())
    w.set_rules([])
    check("no trusted rule is a setting of its own, not the default", auto() == [] == stored()[KEY], auto())


def profile_checks(w):
    status, data = w.call("GET", "/api/media/profiles")
    items = {(p["source"], p["handle"]): p for p in data["items"]}
    check("profiles: every account, most files first",
          status == 200 and data["total"] == len(items) == 5
          and [p["files"] for p in data["items"]] == sorted((p["files"] for p in data["items"]), reverse=True), data)
    cos, art, few = (items.get(("twitter", h), {}) for h in ("@cos", "@art", "@few"))
    check("... an account of photos is measured as one", cos.get("measured") == cos.get("kind") == "cosplayer"
          and cos.get("mark") is None and cos.get("exempt") == [], cos)
    check("... trashed and untagged files do not count", cos.get("files") == 29 and cos.get("photo_share") == 0.448
          and cos.get("drawn_share") == 0.138, cos)
    check("... an account of drawings", art.get("measured") == art.get("kind") == "anime" and art.get("files") == 37, art)
    check("... too few files: no kind", few.get("files") == 2 and few.get("measured") is None is few.get("kind"), few)

    post = lambda handle, body: w.call("POST", "/api/media/profiles/twitter/" + handle, body)  # noqa: E731
    row = lambda handle: next((tuple(r) for r in db().execute(  # noqa: E731
        "SELECT kind, exempt FROM profiles WHERE source = 'twitter' AND handle = ?", (handle,))), None)
    status, out = post("@mark", {"kind": "Anime"})
    check("marking an account", (status, out) == (200, {"ok": True, "source": "twitter", "handle": "@mark",
                                                        "kind": "anime", "exempt": []}) and row("@mark") == ("anime", ""), out)
    status, out = post("@mark", {"exempt": ["sketch", "meme"]})
    check("an exemption leaves the kind", status == 200 and out["kind"] == "anime" and out["exempt"] == ["meme", "sketch"]
          and row("@mark") == ("anime", "meme,sketch"), out)
    status, out = post("@mark", {"kind": "mixed"})
    check("... and a kind leaves the exemptions", out["kind"] == "mixed" and out["exempt"] == ["meme", "sketch"], out)
    status, out = post("@mark", {"exempt": "sketch"})
    check("exemptions as text", out["exempt"] == ["sketch"], out)
    status, out = post("@mark", {"allow_sketch": False})
    check("the older single flag, off", out["exempt"] == [], out)
    status, out = post("@mark", {"allow_sketch": True, "kind": "anime"})
    check("... and on", out["exempt"] == ["sketch"] and row("@mark") == ("anime", "sketch"), out)
    status, out = post("@mark", {"kind": ""})
    check("an empty kind leaves the mark as it is", out["kind"] == "anime" and row("@mark") == ("anime", "sketch"), out)
    check("an unknown kind is refused", post("@mark", {"kind": "food"}) == (400, {"error": "unknown kind"}))
    status, out = post("@mark", {"exempt": ["sketch", "everything"]})
    check("an unknown exemption is refused, with the known ones", status == 400
          and out == {"error": "unknown exemption(s): everything", "known": ["sketch", "meme", "screenshot", "promo"]}
          and row("@mark") == ("anime", "sketch"), out)
    status, out = post("@nobody", {"exempt": []})
    check("no kind and no exemption: no row", status == 200 and out["kind"] is None and row("@nobody") is None, out)
    status, out = post("@excused", {"exempt": ["promo"]})
    check("an exemption without a kind is kept", row("@excused") == ("", "promo") and out["kind"] is None, out)
    post("@mix", {"kind": "mixed"})
    marked = {p["handle"]: p for p in w.call("GET", "/api/media/profiles")[1]["items"]}
    check("the list shows the mark, and the mark is what counts", marked["@mark"]["mark"] == "anime" == marked["@mark"]["kind"]
          and marked["@mark"]["measured"] is None and marked["@mark"]["exempt"] == ["sketch"], marked["@mark"])


EXPECTED = {p: (r[1], r[2], r[3], "pending") for p, r in FLAGGED.items()}
EXPECTED.update({SECOND: (NO_SUBJECT, "nobody in the picture (no_humans)", 0.97, "pending"),
                 GONE: (NO_SUBJECT, "nobody in the picture (no_humans)", 0.96, "pending"),
                 MISSING: (NO_SUBJECT, "nobody in the picture (no_humans)", 0.94, "pending")})


def scan_checks(w, lib):
    tagged = db().execute("SELECT COUNT(*) FROM media WHERE tags != '' AND trashed IS NULL").fetchone()[0]
    status, out = w.call("POST", "/api/media/review/scan")
    check("a scan says what it did", (status, out) == (200, {"looked": tagged, "suggested": len(EXPECTED), "profiles": 4,
                                                             "auto_trash_started": False}), out)
    got = suggestions()
    for path, want in EXPECTED.items():
        check("suggested: %s - %s" % (path, want[0]), got.get(path) == want, got.get(path))
    for path in FINE:
        check("not suggested: " + path, path not in got, got.get(path))
    check("nothing else was suggested", set(got) == set(EXPECTED), set(got) ^ set(EXPECTED))
    check("no trusted rule: nothing was trashed", not w.trash.calls and lib.there(COS + "food.jpg"))

    w.code["_review_sweep"]["running"] = True
    check("a second scan while one runs is refused",
          w.call("POST", "/api/media/review/scan") == (409, {"error": "a scan is already running"}))
    w.code["_review_sweep"]["running"] = False
    rules = w.code["media_review"]
    real = rules.sweep

    def broken(*_a, **_k):
        raise ValueError("index locked")

    rules.sweep = broken
    try:
        check("a scan that fails says so", w.call("POST", "/api/media/review/scan") == (500, {"error": "index locked"}))
    finally:
        rules.sweep = real
    check("... and does not block the next one", w.call("POST", "/api/media/review/scan")[0] == 200)


def queue_checks(w, lib):
    order = sorted(EXPECTED, key=lambda p: (-EXPECTED[p][2], lib.ids[p]))
    shown = [p for p in order if p not in (GONE, MISSING)]
    status, page = w.call("GET", "/api/media/review")
    check("the queue: surest first, without files that are gone or in an unknown library",
          status == 200 and [i["path"] for i in page["items"]] == shown, [i["path"] for i in page["items"]])
    first = next(i for i in page["items"] if i["path"] == COS + "merch.jpg")
    check("... an item is the listing's entry with the suggestion on it",
          first["media_id"] == lib.ids[COS + "merch.jpg"] and first["root"] == "downloads" and first["type"] == "image"
          and (first["reason"], first["detail"], first["score"]) == EXPECTED[COS + "merch.jpg"][:3]
          and first["profile"] == "@cos", first)
    check("... no account on pixiv", next(i for i in page["items"] if i["path"].startswith("pixiv/"))["profile"] is None)
    n = len(EXPECTED)
    check("... the counts", page["counts"] == {"pending": n} and page["state"] == "pending" and page["reason"] is None
          and page["pending_in_view"] == n and page["has_more"] is False, {k: page[k] for k in ("counts", "has_more")})
    per_rule = {}
    for row in EXPECTED.values():
        per_rule[row[0]] = per_rule.get(row[0], 0) + 1
    check("... and per rule, most first", {r["reason"]: r["n"] for r in page["reasons"]} == per_rule
          and page["reasons"][0] == {"reason": NO_SUBJECT, "n": 5}, page["reasons"])
    check("... with the label statistics", page["stats"].get("review_precision", 0) is None
          and page["stats"].get("kept_anyway") == 0, page["stats"])

    seen, url, pages = [], "/api/media/review?limit=3", 0
    while pages < 20:
        status, part = w.call("GET", url)
        seen += [i["path"] for i in part["items"]]
        pages += 1
        if pages == 2:
            check("a later page has no per-rule counts", part["reasons"] is None is part["pending_in_view"], part["reasons"])
        if not part["has_more"]:
            break
        url = "/api/media/review?limit=3&after_score=%r&after_id=%d" % (part["next_score"], part["next_id"])
    check("paging by the last row seen shows everything once, equal scores included", seen == shown, seen)
    status, part = w.call("GET", "/api/media/review?reason=no%20subject")
    check("one rule at a time", [i["path"] for i in part["items"]] == [p for p in shown if EXPECTED[p][0] == NO_SUBJECT]
          and part["reason"] == NO_SUBJECT and part["pending_in_view"] == 5 and len(part["reasons"]) == len(per_rule), part["reasons"])
    status, part = w.call("GET", "/api/media/review?reason=drawing%20in%20a%20photo%20profile")
    check("... another one", [i["path"] for i in part["items"]] == [COS + "drawn.jpg", COS + "chibi.jpg"]
          and part["pending_in_view"] == 2, [i["path"] for i in part["items"]])
    check("a limit that is no number, or too small", len(w.call("GET", "/api/media/review?limit=x")[1]["items"]) == len(shown)
          and w.call("GET", "/api/media/review?limit=0")[1]["next_id"] == lib.ids[order[0]])
    check("an unknown state means pending", w.call("GET", "/api/media/review?state=all")[1]["state"] == "pending")
    check("a broken page mark means the first page",
          [i["path"] for i in w.call("GET", "/api/media/review?after_score=x&after_id=1")[1]["items"]] == shown)


def decide_checks(w, lib):
    decide = lambda **body: w.call("POST", "/api/media/review/decide", body)  # noqa: E731
    ids = lambda *paths: [lib.ids[p] for p in paths]  # noqa: E731
    check("nothing to decide on", decide(media_ids=[], decision="keep") == (400, {"error": "nothing to decide on"})
          and decide(media_ids=["x", None], decision="keep")[0] == 400)
    check("an unknown decision", decide(media_ids=ids(COS + "shot.jpg"), decision="burn")
          == (400, {"error": "decision must be keep, keep_anyway or delete"}))
    check("... and nothing came of it", not labels() and not w.trash.calls and suggestions() == EXPECTED)

    status, out = decide(media_ids=ids(COS + "shot.jpg"), decision="keep")
    check("keep", status == 200 and out["kept"] == 1 and out["decision"] == "keep"
          and suggestions()[COS + "shot.jpg"][3] == "kept" and lib.there(COS + "shot.jpg"), out)
    label = (labels() or [{}])[-1]
    want = {"queue": "review", "root": "downloads", "path": COS + "shot.jpg", "media_id": lib.ids[COS + "shot.jpg"],
            "profile": "@cos", "profile_kind": "cosplayer", "reason": SCREENSHOT, "score": 0.9, "flagged": 1,
            "verdict": "belongs", "acted": "kept", "decided_by": "ann"}
    check("... is a label: the rule was wrong", {k: label.get(k) for k in want} == want, label)
    check("... with the tags as they were", json.loads(label.get("tags") or "{}") == {"gameplay_mechanics": 0.9}, label.get("tags"))
    status, out = decide(media_ids=ids(COS + "merch.jpg"), decision="keep_anyway")
    label = labels()[-1]
    check("keep anyway: the file stays, the rule was right", out["kept"] == 1 and out["decision"] == "keep_anyway"
          and label["verdict"] == "not_belongs" and label["acted"] == "kept"
          and suggestions()[COS + "merch.jpg"][3] == "kept" and lib.there(COS + "merch.jpg"), (out, label))
    check("... and counts as a right suggestion", out["stats"]["review_precision"] == 0.5
          and out["stats"]["review_precision_n"] == 2 and out["stats"]["kept_anyway"] == 1, out["stats"])
    check("keeping trashes nothing", not w.trash.calls)

    before = len(labels())
    status, out = decide(media_ids=ids(COS + "chibi.jpg", GONE, MISSING), decision="delete")
    call = (w.trash.calls or [{}])[-1]
    check("delete: only what is there and visible goes", status == 200 and out["deleted"] == 1
          and call.get("items") == [("downloads", COS + "chibi.jpg")] and not lib.there(COS + "chibi.jpg"), out)
    check("... the rest is reported", sorted((f["path"], f["error"]) for f in out["failed"])
          == [(GONE, "forbidden"), (MISSING, "not found")], out["failed"])
    check("... through the ordinary trash, with a ban, in the person's name",
          out["mode"] == "ban" == call.get("mode") and out["batch"] == "batch-1"
          and call.get("user", {}).get("username") == "ann" and call.get("reason") is None, (out, call))
    check("... a label for the deleted file only, written before it moves", call.get("labels") == before + 1 == len(labels())
          and labels()[-1]["path"] == COS + "chibi.jpg" and labels()[-1]["verdict"] == "not_belongs"
          and labels()[-1]["acted"] == "deleted" and json.loads(labels()[-1]["tags"]) == {"chibi": 0.85}, labels()[-1])
    states = suggestions()
    check("... and only that suggestion is done", states[COS + "chibi.jpg"][3] == "deleted"
          and states[GONE][3] == states[MISSING][3] == "pending", states)
    status, out = decide(media_ids=ids(ART + "promo.jpg"), decision="delete", mode="release")
    check("delete without a ban", out["mode"] == "release" == w.trash.calls[-1]["mode"] and out["deleted"] == 1, out)
    w.trash.fail = {ART + "sketch.jpg"}
    status, out = decide(media_ids=ids(ART + "sketch.jpg"), decision="delete")
    w.trash.fail = set()
    check("a file that cannot be moved is reported and stays in the queue", status == 200 and out["deleted"] == 0
          and out["failed"] == [{"path": ART + "sketch.jpg", "error": "in use"}]
          and suggestions()[ART + "sketch.jpg"][3] == "pending", out)

    status, page = w.call("GET", "/api/media/review")
    check("the queue counts what was decided", page["counts"] == {"pending": len(EXPECTED) - 4, "kept": 2, "deleted": 2}, page["counts"])
    check("... and lists the kept ones on request",
          {i["path"] for i in w.call("GET", "/api/media/review?state=kept")[1]["items"]} == {COS + "shot.jpg", COS + "merch.jpg"})
    db().execute("UPDATE media_tags SET p = 0.77 WHERE tag = 'sketch' AND media_id = ?", (lib.ids[ART + "sketch.jpg"],))
    db().execute("DELETE FROM media_tags WHERE media_id = ?", (lib.ids[COS + "meme.jpg"],))
    db().commit()
    status, out = w.call("POST", "/api/media/review/scan")
    after = suggestions()
    check("the next scan leaves decided files alone", out["suggested"] == len(EXPECTED) - 5 and after[COS + "shot.jpg"][3] == after[COS + "merch.jpg"][3] == "kept", out)
    check("... scores a waiting one afresh", after[ART + "sketch.jpg"][2] == 0.77, after[ART + "sketch.jpg"])
    check("... and does not take a suggestion back", after[COS + "meme.jpg"] == EXPECTED[COS + "meme.jpg"], after[COS + "meme.jpg"])


def auto_checks(w, lib):
    auto = lambda method="GET": w.call(method, "/api/media/review/auto")[1]  # noqa: E731
    st = auto()
    check("auto-trash before its first run", st == {
        "running": False, "started": False, "finished": 0.0, "total": 0, "done": 0, "trashed": 0, "missing": 0,
        "failed": 0, "batches": [], "by_reason": {}, "error": None, "reasons": []}, st)
    st = auto("POST")
    check("no trusted rule: it does not start", st["started"] is False and st["running"] is False, st)

    many = ["pixiv/9/n%03d.jpg" % i for i in range(503)]
    for path in many:
        lib.add(path, {"no_humans": 0.9})
    lib.add(COS + "shot2.jpg", {"video_game": 0.9})
    w.set_rules([SCREENSHOT, NO_SUBJECT])
    w.trash.calls, w.trash.fail, before = [], {many[0]}, labels()
    status, out = w.call("POST", "/api/media/review/scan")
    check("a scan with trusted rules starts the pass", status == 200 and out["auto_trash_started"] is True, out)
    st = w.wait_auto()
    calls = w.trash.calls
    waiting = 503 + 5 + 1                   # the many, five more without a subject, one screenshot
    check("every waiting suggestion of the trusted rules was looked at", st["total"] == st["done"] == waiting, st)
    check("... what is missing or cannot be moved is counted", st["missing"] == 2 and st["failed"] == 1
          and st["trashed"] == waiting - 3 and st["error"] is None, st)
    check("... by rule", st["by_reason"] == {NO_SUBJECT: waiting - 4, SCREENSHOT: 1}, st["by_reason"])
    check("... with its times", 0 < st["finished"] <= time.time(), st["finished"])
    check("one batch per rule, no more than 500 files looked at for each",
          [c["user"] for c in calls] == [{"username": "auto: " + NO_SUBJECT}] * 2 + [{"username": "auto: " + SCREENSHOT}]
          and sum(len(c["items"]) for c in calls) == waiting - 2 and max(len(c["items"]) for c in calls) <= 500
          and sorted(len(c["items"]) for c in calls)[0] == 1 and w.code["AUTO_TRASH_CHUNK"] == 500,
          [(c["user"], len(c["items"])) for c in calls])
    check("... named in the status", st["batches"] == ["batch-1", "batch-2", "batch-3"], st["batches"])
    check("... always with a ban, and no reason of its own", all(c["mode"] == "ban" and c["reason"] is None for c in calls))
    check("... in the background thread auto-trash", all(c["thread"] == "auto-trash" and c["daemon"] for c in calls),
          {c["thread"] for c in calls})
    check("the files are gone, other libraries included", not lib.there(many[1]) and not lib.there(COS + "food.jpg")
          and not lib.there(SECOND, "second") and lib.there(many[0]))
    states = suggestions()
    check("their suggestions are done", all(states[p][3] == "deleted" for p in many[1:] + [COS + "food.jpg", SECOND, COS + "shot2.jpg"]))
    check("... those that did not go still wait", states[many[0]][3] == states[GONE][3] == states[MISSING][3] == "pending")
    check("the other rules still wait for a person", all(states[p][3] == "pending" and lib.there(p) for p in (
        COS + "drawn.jpg", ART + "photo.jpg", ART + "desk.jpg", "pixiv/77/photo.jpg")))
    check("a file a person kept is not touched", states[COS + "shot.jpg"][3] == "kept" and lib.there(COS + "shot.jpg"))
    check("no label is written: a label is a person's answer", labels() == before)

    w.trash.calls, w.trash.fail, w.trash.gate = [], set(), threading.Event()
    try:
        st = auto("POST")
        check("started by hand", st["started"] is True and st["running"] is True and st["reasons"] == [NO_SUBJECT, SCREENSHOT], st)
        for _ in range(500):
            if w.trash.calls:
                break
            time.sleep(0.01)
        check("not twice at once", auto("POST")["started"] is False and auto()["running"] is True)
    finally:
        w.trash.gate.set()
    st = w.wait_auto()
    w.trash.gate = None
    check("... and it starts its count afresh", st["total"] == 3 and st["trashed"] == 1 and st["missing"] == 2
          and st["batches"] == ["batch-1"] and len(w.trash.calls) == 1, st)
    lib.add("pixiv/9/late.jpg", {"no_humans": 0.9})
    w.trash.error = "disk full"
    w.call("POST", "/api/media/review/scan")
    st = w.wait_auto()
    check("a pass that breaks says why and ends", st["error"] == "disk full" and st["running"] is False
          and suggestions()["pixiv/9/late.jpg"][3] == "pending", st)
    w.trash.error = None
    auto("POST")
    st = w.wait_auto()
    check("... and the next one runs", st["error"] is None and st["trashed"] == 1, st)
    w.set_rules([])


def training_checks(w, lib):
    pool = {r[0] for r in db().execute("SELECT path FROM media WHERE tags != '' AND trashed IS NULL AND path LIKE '%/@%/%'"
                                       " AND path NOT IN (SELECT path FROM labels)")} - {GONE, MISSING}
    status, data = w.call("GET", "/api/media/training?limit=100")
    check("training: any tagged file of an account that has no label yet",
          status == 200 and {i["path"] for i in data["items"]} == pool and len(data["items"]) == len(pool),
          {i["path"] for i in data["items"]} ^ pool)
    told = {k for i in data["items"] for k in i} & {"reason", "detail", "score", "flagged", "state", "rule_said"}
    check("... without a word on what the rules think", not told, told)
    check("... with the account and the statistics", all(i["profile"] == i["path"].split("/")[1] and i["media_id"] == lib.ids[i["path"]]
                                                       for i in data["items"]) and "recall" in data["stats"])
    check("... and no file that is itself asked about among those to compare with",
          not {s["path"] for i in data["items"] for s in i["siblings"]} & pool)
    check("a limit that is no number means 24", 22 <= len(w.call("GET", "/api/media/training?limit=x")[1]["items"]) <= 24)
    strips = 0
    for _ in range(6):
        for item in w.call("GET", "/api/media/training?limit=2")[1]["items"]:
            strip = item["siblings"]
            strips += len(strip)
            if len(strip) > 4 or any(set(s) != {"root", "path", "mtime", "type"} or s["path"] == item["path"]
                                     or s["path"].split("/")[:2] != item["path"].split("/")[:2] for s in strip):
                strips = -10 ** 6
    check("up to four other files of the same account to compare with", strips > 0, strips)

    decide = lambda body: w.call("POST", "/api/media/training/decide", body)  # noqa: E731
    before = everything()
    check("nothing to record", decide({"decisions": []}) == (400, {"error": "nothing to record"}))
    check("an unknown answer", decide({"decisions": [{"media_id": 1, "verdict": "nice"}]}) == (400, {"error": "unknown verdict: nice"}))
    check("an answer to nothing", decide({"verdict": "belongs"}) == (400, {"error": "media_id required"}))
    check("a file that does not exist", decide({"media_id": 10 ** 9, "verdict": "belongs"}) == (404, {"error": "no such file"}))
    check("... and none of these was recorded", everything() == before)

    trashed = len(w.trash.calls)
    answers = {ART + "b00.jpg": "belongs",       # nothing wrong with it, and the rules agree
               ART + "photo.jpg": "belongs",     # the rules flagged it wrongly
               COS + "b01.jpg": "not_belongs",   # the rules missed it
               COS + "b02.jpg": "unsure"}
    status, out = decide({"decisions": [{"media_id": lib.ids[p], "verdict": v} for p, v in answers.items()]})
    check("answers sent together", status == 200 and out["ok"] is True and out["recorded"] == 4, out)
    status, out = decide({"media_id": lib.ids[ART + "desk.jpg"], "verdict": "Not_Belongs"})
    check("one answer by itself", status == 200 and out["recorded"] == 1, out)
    check("how the rules do against the answers", out["stats"]["confusion"] == {
        "flagged_and_wrong": 1, "flagged_but_fine": 1, "missed": 1, "correctly_left_alone": 1}
        and out["stats"]["precision"] == out["stats"]["recall"] == 0.5
        and out["stats"]["training"] == {"belongs": 2, "not_belongs": 2, "unsure": 1}, out["stats"])
    row = next(r for r in labels("queue = 'training'") if r["path"] == ART + "photo.jpg")
    check("an answer is a label of its own kind", (row["path"], row["verdict"], row["acted"], row["flagged"], row["reason"],
                                                  row["profile"], row["profile_kind"], row["decided_by"])
          == (ART + "photo.jpg", "belongs", "none", 1, "photo in a drawn profile", "@art", "anime", "ann"), row)
    check("nothing is deleted by an answer", len(w.trash.calls) == trashed and lib.there(COS + "b01.jpg")
          and suggestions()[ART + "desk.jpg"][3] == "pending")
    status, out = decide({"decisions": [{"media_id": lib.ids[GONE], "verdict": "belongs"},
                                        {"media_id": lib.ids[UMLAUT], "verdict": "belongs"}]})
    check("a file in a library one cannot see is refused by name, the others count", status == 403
          and out == {"error": "Forbidden", "paths": [GONE]} and labels()[-1]["path"] == UMLAUT, out)
    asked = {i["path"] for i in w.call("GET", "/api/media/training?limit=100")[1]["items"]}
    check("an answered file is not asked about again", asked == pool - set(answers) - {ART + "desk.jpg", UMLAUT}, asked ^ pool)


def label_checks(w, lib):
    mine = lambda q="": w.call("GET", "/api/media/labels/mine" + q)[1]  # noqa: E731
    data = mine()
    check("my answers: where the rules and I disagree, wrong suggestions first",
          [(i["path"], i["verdict"], i["rule_said"], i["disagreement"]) for i in data["items"]] == [
              (ART + "photo.jpg", "belongs", "photo in a drawn profile",
               "the tagger flagged this (photo in a drawn profile) and you kept it"),
              (COS + "b01.jpg", "not_belongs", None, "the tagger saw nothing wrong with this")]
          and data["verdict"] == "disagree", data["items"])
    check("... with the totals", data["counts"] == {"belongs": 3, "not_belongs": 2, "unsure": 1} and data["missed"] == 1
          and data["kept_over_rule"] == 1 and data["suspect_total"] == 0, data["counts"])
    check("... each with its label and other files of the account", all(i["label_id"] and 0 < len(i["siblings"]) <= 4
          and all(set(s) == {"root", "path", "mtime"} for s in i["siblings"]) for i in data["items"]), data["items"])
    check("by answer", [i["path"] for i in mine("?verdict=unsure")["items"]] == [COS + "b02.jpg"]
          and {i["path"] for i in mine("?verdict=belongs")["items"]} == {ART + "b00.jpg", ART + "photo.jpg", UMLAUT})
    check("all of them, and a limit", len(mine("?verdict=all")["items"]) == 6 and len(mine("?verdict=all&limit=2")["items"]) == 2)
    check("something unknown means the disagreements", mine("?verdict=nonsense")["verdict"] == "disagree")

    for n, verdict in ((1, "belongs"), (2, "not_belongs")):
        lib.add(ART + "900_%d.jpg" % n, {"blush": 0.9, "hat": 0.9, "sword": 0.9})
        w.call("POST", "/api/media/training/decide", {"media_id": lib.ids[ART + "900_%d.jpg" % n], "verdict": verdict})
    check("a newer miss still comes after a wrong suggestion", [i["path"] for i in mine()["items"]]
          == [ART + "photo.jpg", ART + "900_2.jpg", COS + "b01.jpg"], [i["path"] for i in mine()["items"]])
    data = mine("?verdict=all")
    top = data["items"][:2]
    check("one post answered both ways is pointed out, first in the list", data["suspect_total"] == 2
          and {i["path"] for i in top} == {ART + "900_1.jpg", ART + "900_2.jpg"} and all(i["suspect_weight"] >= 0.92 for i in top)
          and "same post, answered both ways" in {i["suspect"] for i in top}
          and all(i["suspect"] is None for i in data["items"][2:]), [(i["path"], i["suspect"]) for i in data["items"]])

    label = next(r for r in labels() if r["path"] == ART + "900_2.jpg")
    url = "/api/media/labels/%d" % label["id"]
    check("an unknown answer cannot be put in", w.call("POST", url, {"verdict": "nice"}) == (400, {"error": "unknown verdict"}))
    status, out = w.call("POST", url, {"verdict": "belongs"})
    now = next(r for r in labels() if r["id"] == label["id"])
    check("changing an answer", status == 200 and out["ok"] is True and out["id"] == label["id"] and out["verdict"] == "belongs"
          and now["verdict"] == "belongs" and now["decided_at"] >= label["decided_at"]
          and {k: v for k, v in now.items() if k not in ("verdict", "decided_at")}
          == {k: v for k, v in label.items() if k not in ("verdict", "decided_at")}, (out, now))
    check("... settles the doubt", mine("?verdict=all")["suspect_total"] == 0)
    check("the statistics by themselves are the same ones",
          w.call("GET", "/api/media/labels/stats") == (200, out["stats"])
          and set(out["stats"]) == {"review", "training", "precision", "recall", "precision_n", "recall_n",
                                    "review_precision", "review_precision_n", "kept_anyway", "confusion"}, out["stats"])
    check("withdrawing an answer", w.call("POST", url, {"delete": True}) == (200, {"ok": True, "deleted": label["id"]})
          and not [r for r in labels() if r["id"] == label["id"]])
    check("... puts the file back into the pool", ART + "900_2.jpg" in {
        i["path"] for i in w.call("GET", "/api/media/training?limit=100")[1]["items"]})

    for name, root in (("a", "downloads"), ("b", "downloads"), ("c", "gone")):
        lib.add("twitter/@pair/%s.jpg" % name, {"1girl": 0.9}, root=root)
    w.call("POST", "/api/media/training/decide", {"media_id": lib.ids["twitter/@pair/a.jpg"], "verdict": "unsure"})
    strip = next(i for i in mine("?verdict=unsure")["items"] if i["path"] == "twitter/@pair/a.jpg")["siblings"]
    check("the files to compare with leave out libraries one cannot see", [s["path"] for s in strip] == ["twitter/@pair/b.jpg"], strip)

    resp = w.raw("GET", "/api/media/labels/export")
    text = resp.get_data().decode("utf-8")
    rows = [json.loads(line) for line in text.splitlines()]
    check("the export: a file of JSON lines", resp.status_code == 200 and resp.mimetype == "application/x-ndjson"
          and resp.headers["Content-Disposition"] == 'attachment; filename="media-labels.jsonl"', dict(resp.headers))
    check("... every label of both queues, oldest first", len(rows) == len(labels()) and {r["queue"] for r in rows} == {"review", "training"}
          and [r["decided_at"] for r in rows] == sorted(r["decided_at"] for r in rows), len(rows))
    check("... each complete", all(set(r) == {"queue", "root", "path", "profile", "profile_kind", "reason", "score", "flagged",
                                              "verdict", "acted", "tags", "decided_at", "decided_by"}
                                   and isinstance(r["tags"], dict) for r in rows), rows[0])
    check("... names as they are written", UMLAUT in text)


def absent_checks():
    """The feature is a module: a server without it has none of it."""
    w = World("without", with_module=False)
    for method, url in requests_of_all():
        got = w.raw(method, url, {} if method == "POST" else None).status_code
        check("without the module: %s %s is 404" % (method, url), got == 404, got)
    data = w.call("GET", "/api/settings")[1]
    check("... no settings field", KEY not in {f["key"] for s in data["schema"] for f in s["fields"]} and KEY not in data["values"])
    status, out = w.call("PUT", "/api/settings", {"values": {KEY: [NO_SUBJECT]}})
    check("... and none can be saved", status == 400 and list(out["errors"]) == [KEY], out)
    with open(w.ns["CONFIG_FILE"], encoding="utf-8") as fh:
        config = json.load(fh)
    config[KEY] = ["photo on pixiv"]
    with open(w.ns["CONFIG_FILE"], "w", encoding="utf-8") as fh:
        json.dump(config, fh)
    w.ns["CONFIG"] = w.resolve(lambda: w.ns["load_config"]())
    status, out = w.call("PUT", "/api/settings", {"values": {"trash_purge_days": 12}})
    with open(w.ns["CONFIG_FILE"], encoding="utf-8") as fh:
        config = json.load(fh)
    check("... but what was set before stays in config.json for when it comes back", status == 200
          and config["trash_purge_days"] == 12 and config.get(KEY) == ["photo on pixiv"], config.get(KEY))


def contract_checks():
    """What the fakes stand for is still what server.py has."""
    trash, entries = DEFS.get("trash_resolved"), DEFS.get("build_entries_for")
    returns = [ast.unparse(n.value) for n in ast.walk(trash) if isinstance(n, ast.Return)] if trash else []
    check("server.py's trash_resolved still takes and returns what the routes expect", trash is not None
          and [a.arg for a in trash.args.args] == ["resolved", "mode", "user", "reason"]
          and returns == ["(batch, deleted, notes, failed)"], returns)
    check("... and build_entries_for", entries is not None and [a.arg for a in entries.args.args] == ["pairs"])


try:
    print("     the feature is in: " + MODE)
    if MODE == "server.py":
        check("every route is still in server.py", set(IN_SERVER.values()) == set(ROUTES), set(ROUTES) - set(IN_SERVER.values()))
    contract_checks()
    world = World("with", with_module=MODE == "module")
    library = Library(world)
    fill(library)
    route_checks(world)
    access_checks(world, library)
    settings_checks(world)
    profile_checks(world)
    scan_checks(world, library)
    queue_checks(world, library)
    decide_checks(world, library)
    auto_checks(world, library)
    training_checks(world, library)
    label_checks(world, library)
    if MODE == "module":
        absent_checks()
except Exception:
    traceback.print_exc()
    FAILS.append("exception")
    print("FAIL exception")
finally:
    try:
        media_ai.connect(TMP).close()
    except Exception:
        pass
    gc.collect()                    # the background threads' connections: Windows keeps the file while one is open
    shutil.rmtree(TMP, ignore_errors=True)

print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
sys.exit(1 if FAILS else 0)
