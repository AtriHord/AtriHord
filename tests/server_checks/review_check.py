"""Harness: the review queue, auto-trash, the training queue, the account profiles and the labels - the 12 routes,
who may use them, the automatic trash pass and its settings field; the rules and the rule designer.

    python tests/server_checks/review_check.py <staged server.py>

It runs the same checks against either form of the feature and says which one it found:

  server.py   the routes are still in the staged server.py: they are taken out of its AST, with media_review.py from
              next to it.
  module      they are not: modules/review (next to the staged file, else in $LIVE_DIR, else in the repo this file is
              in) is installed by module_manager into a temp folder and loaded by module_host, through the staged
              server.py's own MODULES line, so a name it does not export is found here. The feature must then also be
              gone from a server without the module. Only this form has the rules as data and their designer (/api/media/rules):
              the built-in rules against the code they were (review_rules_before.py), every fact, the dry run, the
              rule file, and what it takes to let a rule trash by itself.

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
import review_rules_before as before  # noqa: E402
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


# ---------------------------------------------------------------- the rules as data, and their designer
RULES_URL = "/api/media/rules"
RULE_ROUTES = {
    "": {"GET", "PUT"}, "/preview": {"POST"}, "/preview/<run_id>/files": {"GET"}, "/explain": {"POST"},
    "/vocabulary": {"GET"}, "/library": {"GET", "POST"}, "/<rule_id>/arm": {"POST"},
}


def leaf(fact, **rest):
    return dict({"fact": fact}, **rest)


def tags_of(least, *names, **rest):
    return dict({"fact": "tag", "tags": {n: 1 for n in names}, "min": least}, **rest)


def own_rule(*of, unless=(), match="all", outcome="suggest", name="my rule", rule_id="r-aaaaaa", enabled=True):
    return {"id": rule_id, "name": name, "enabled": enabled, "outcome": outcome,
            "when": {"match": match, "of": list(of)}, "unless": list(unless)}


class Designer:
    """The designer's requests, and the files around them."""

    def __init__(self, w):
        self.w = w
        self.part = w.code["rule_designer"], w.code["rule_store"], w.code["rules"], w.code["files"]
        self.file = os.path.join(TMP, "module_review_rules.json")
        self.good = os.path.join(TMP, "module_review_rules_good.json")

    def call(self, method, path="", body=None, user="ann"):
        return self.w.call(method, RULES_URL + path, body, user)

    def read(self):
        self.call("POST", "/library")
        for _ in range(1000):
            status, st = self.call("GET", "/library")
            if st["ready"] and not st["reading"]:
                return st
            if st["error"]:
                raise RuntimeError(st["error"])
            time.sleep(0.01)
        raise RuntimeError("the library was not read")

    def state(self):
        return self.call("GET")[1]

    def for_save(self, rules=None):
        """The list a page would send back."""
        out = []
        for r in rules if rules is not None else self.state()["rules"]:
            keep = ("id", "enabled", "outcome", "builtin") + (() if r["builtin"] else ("name",))
            out.append({k: r[k] for k in keep + (("when", "unless") if not r["builtin"] or r.get("changed") else ())})
        return out

    def save(self, rules, revision=None):
        return self.call("PUT", "", {"rules": rules, "revision": self.state()["revision"] if revision is None else revision})

    def preview(self, rule, **more):
        return self.call("POST", "/preview", dict({"rule": rule}, **more))

    def listed(self, run, name, limit=200):
        out, offset = [], 0
        while True:
            status, page = self.call("GET", "/preview/%s/files?list=%s&offset=%d&limit=%d" % (run, name, offset, limit))
            if status != 200:
                raise RuntimeError(page)
            out += page["items"]
            offset += limit
            if not page["has_more"]:
                return out

    def files(self, rule, name="goes"):
        """The paths a rule gets, as the page shows them."""
        status, out = self.preview(rule)
        if status != 200:
            raise RuntimeError(out)
        return {i["path"] for i in self.listed(out["run"], name)}

    def drop_file(self):
        for path in (self.file, self.good):
            if os.path.exists(path):
                os.remove(path)

    def write(self, data):
        with open(self.file, "w", encoding="utf-8") as fh:
            fh.write(data if isinstance(data, str) else json.dumps(data))
        os.utime(self.file, ns=(time.time_ns(), time.time_ns()))

    def content(self):
        with open(self.file, encoding="utf-8") as fh:
            return json.load(fh)


def was_checks(w):
    """The built-in rules say what the code they were says (review_rules_before.py)."""
    import random
    review, builtin = w.code["media_review"], sys.modules["atri_module_review.builtin_rules"]
    rules = w.code["rules"]
    for r in builtin.RULES:
        if rules.check_body(r) != {"when": r["when"], "unless": r["unless"]}:
            check("the built-in rule %s is a well-formed rule" % r["id"], False)
    used = {t for r in builtin.RULES for _w, c in rules.conditions(r) if c["fact"] == "tag" for t in c["tags"]}
    tags = sorted(used | set(before.NO_SUBJECT_MARKERS) | {"hat"})
    chance = random.Random(20261224)
    # On, just under and just over every threshold there is, with and without the weights.
    near = [0.3, 0.49999, 0.5, 0.55, 0.59999, 0.6, 0.66, 0.67, 0.7, 0.75, 0.84999, 0.85, 0.857, 0.8572, 0.89999, 0.9, 1.0]
    given = []
    for i in range(24000):
        some = chance.sample(tags, chance.randint(0, 7))
        if i % 2:           # half of them close to one rule
            pool = sorted({t for _w, c in rules.conditions(chance.choice(builtin.RULES)) if c["fact"] == "tag" for t in c["tags"]})
            some = chance.sample(pool, min(len(pool), chance.randint(1, 6))) + some[:2]
        given.append({"path": chance.choice(("twitter/@a/%d.jpg", "pixiv/7/%d.jpg", "youtube/%d.mp4", "%d.jpg")) % i,
                      "tags": {t: chance.choice(near) for t in some},
                      "kind": chance.choice(("cosplayer", "anime", "mixed", None)),
                      "exempt": set(chance.sample(before.EXEMPT_KEYS, chance.choice((0, 0, 1, 2))))})
    want = [before.judge(g["path"], g["tags"], g["kind"], g["exempt"]) for g in given]
    got = review.judge_many(given)
    bad = [(g, a, b) for g, a, b in zip(given, got, want) if a != b]
    check("the built-in rules are the rules that were: 24,000 files, the same reason, detail and score", not bad, bad[:1])
    seen = {}
    for said in want:
        if said:
            key = (said[0], said[1].split(" (")[0])
            seen[key] = seen.get(key, 0) + 1
    check("... with every one of the 11 rules among the answers", len(seen) == 11 and min(seen.values()) > 5, seen)
    check("... and one file by itself", all(review.judge(g["path"], g["tags"], g["kind"], g["exempt"]) == a
                                            for g, a in zip(given[:200], want)))
    shapes, off = review.profile_shapes(db()), []
    table = w.code["files"].Library(db(), review.WORLD, shapes)
    said = {int(table.ids[p]): (r["reason"], d, s) for p, r, d, s in rules.Decision(review.rules_in_force(), table).findings()}
    rows = db().execute("SELECT id, path FROM media WHERE trashed IS NULL AND kind != 'audio'").fetchall()
    for r in rows:
        shape = shapes.get(review.profile_of(r["path"])) or {}
        old = before.judge(r["path"], review._tags_of(db(), r["id"]), shape.get("kind"), shape.get("exempt") or ())
        if said.get(r["id"]) != old:
            off.append((r["path"], said.get(r["id"]), old))
    check("... and the library as the scan reads it", not off and len(rows) == table.n and said, off[:2])


HOUSE = "house/"            # an own folder for the files of these checks: no account, so no built-in rule looks at them


def furnish(w, lib):
    """Files with something of every fact, and what the server knows of them."""
    w.house = facts = {"favourites": set(), "dims": {}}
    world = w.code["media_review"].WORLD
    # The dimensions store locks a file, which this check does without on Windows. The rest is the server's own.
    world.dimensions = lambda: facts["dims"]
    now = time.time()
    conn = db()

    def put(name, tags, kind="image", dims=None, faces=None, text=None, size=2000000, ino=None, tagged=True):
        mid = lib.add(HOUSE + name, tags, tagged=tagged)
        conn.execute("UPDATE media SET kind = ?, size = ?, ino = ?, face_model = ?, ocr_model = ?, ocr = ? WHERE id = ?",
                     (kind, size, ino, None if faces is None else "m", None if text is None else "m", text or None, mid))
        for person in faces or ():
            conn.execute("INSERT INTO faces (media_id, cluster_id) VALUES (?, ?)", (mid, person))
        if dims:
            facts["dims"]["downloads|" + HOUSE + name] = dims
        return mid
    conn.execute("INSERT INTO clusters (id, name, face_count) VALUES (901, 'Rin Aoki', 2)")
    conn.execute("INSERT INTO clusters (id, name, face_count) VALUES (902, NULL, 1)")
    put("a.jpg", {"hat": 0.9}, dims=[4000, 3000, 1], faces=(901, 902), text="SALE 50% off today")
    put("b.jpg", {"hat": 0.7, "sword": 0.6}, dims=[600, 900, 1], faces=(), text="")
    put("c.mp4", {"hat": 0.55}, kind="video", dims=[1920, 1080, 1, 30, 3.5], size=90000000)
    put("d.mp4", {"sword": 0.95}, kind="video", dims=[1920, 1080, 1, 30, 600.0], faces=(901,))
    put("deep/e.jpg", {"hat": 0.6, "sword": 0.45}, ino="1:77")
    put("deep/e2.jpg", {"hat": 0.6, "sword": 0.45}, ino="1:77")
    put("f_none.jpg", {}, tagged=False)
    put("song.mp3", {"hat": 0.99}, kind="audio")
    conn.execute("INSERT INTO media_tags (media_id, tag, category, p) VALUES (?, 'explicit', 'rating', 0.9)", (lib.ids[HOUSE + "d.mp4"],))
    conn.execute("INSERT INTO media_tags (media_id, tag, category, p) VALUES (?, 'general', 'rating', 0.9)", (lib.ids[HOUSE + "b.jpg"],))
    conn.commit()
    try:
        media_ai.index_text(conn, lib.ids[HOUSE + "a.jpg"])
    except AttributeError:
        pass
    import sqlite3
    dates = sqlite3.connect(os.path.join(TMP, w.code["files"].media_dates.DB_NAME))
    dates.execute("CREATE TABLE IF NOT EXISTS dates (root TEXT, path TEXT, ts REAL, PRIMARY KEY (root, path)) WITHOUT ROWID")
    dates.executemany("INSERT OR REPLACE INTO dates (root, path, ts) VALUES ('downloads', ?, ?)",
                      [(HOUSE + "a.jpg", now - 400 * 86400), (HOUSE + "b.jpg", now - 2 * 86400)])
    dates.commit()
    dates.close()


def favourites(w, *paths, who="gus"):
    w.ns["_favorites"].update(loaded=True, data={who: {"downloads": {p: 1.0 for p in paths}}})


def links(w, *shares):
    with open(w.ns["SHARES_FILE"], "w", encoding="utf-8") as fh:
        json.dump(list(shares), fh)


def fact_checks(w, d):
    h = lambda *names: {HOUSE + n for n in names}  # noqa: E731
    here = leaf("folder", **{"in": [HOUSE]})
    favourites(w, HOUSE + "a.jpg")
    links(w, {"id": "s1", "kind": "folder", "root": "downloads", "path": HOUSE + "deep"},
          {"id": "s2", "kind": "file", "root": "downloads", "path": HOUSE + "b.jpg", "revoked": True},
          {"id": "s3", "kind": "file", "root": "downloads", "path": HOUSE + "c.mp4", "expires_at": time.time() - 5},
          {"id": "s4", "kind": "pool", "items": [{"root": "second", "path": HOUSE + "d.mp4"}, {"path": HOUSE + "d.mp4"}]})
    d.read()
    every = h("a.jpg", "b.jpg", "c.mp4", "d.mp4", "deep/e.jpg", "deep/e2.jpg", "f_none.jpg")
    wanted = [
        ("folder", here, every),
        ("folder, turned round", leaf("folder", **{"in": [HOUSE + "deep"], "not": True}), every - h("deep/e.jpg", "deep/e2.jpg")),
        ("library", leaf("library", **{"in": ["second"]}), set()),
        ("source", leaf("source", **{"in": ["house"]}), every),
        ("account", leaf("account", **{"in": ["@cos"]}), set()),
        ("account_kind", leaf("account_kind", **{"in": ["none"]}), every),
        ("excused", leaf("excused", **{"in": ["sketch"], "not": True}), every),
        ("media", leaf("media", **{"in": ["video"]}), h("c.mp4", "d.mp4")),
        ("tag", tags_of(0.6, "hat"), h("a.jpg", "b.jpg", "deep/e.jpg", "deep/e2.jpg")),
        ("tag, the one that is on the threshold", tags_of(0.7, "hat"), h("a.jpg", "b.jpg")),
        ("tag with weights", {"fact": "tag", "tags": {"hat": 0.5, "sword": 1}, "min": 0.6}, h("b.jpg", "d.mp4")),
        ("two of the tags", tags_of(0.1, "hat", "sword", count=2), h("b.jpg")),
        ("tag, not there: not the file nobody has tagged", tags_of(0.5, "hat", **{"not": True}), h("d.mp4")),
        ("rating", leaf("rating", **{"in": ["sex"]}), h("d.mp4")),
        ("rating, not known is no answer", leaf("rating", **{"in": ["sex"], "not": True}), h("b.jpg")),
        ("faces, at least", leaf("faces", min=1), h("a.jpg", "d.mp4")),
        ("faces, none: only where somebody looked", leaf("faces", max=0), h("b.jpg")),
        ("person, by name", leaf("person", **{"in": ["Rin Aoki"]}), h("a.jpg", "d.mp4")),
        ("person, not", leaf("person", **{"in": ["Rin Aoki"], "not": True}), h("b.jpg")),
        ("text_length", leaf("text_length", min=5), h("a.jpg")),
        ("no text", leaf("text_length", max=0), h("b.jpg")),
        ("width", leaf("width", max=1000), h("b.jpg")),
        ("height", leaf("height", min=1080, max=3000), h("a.jpg", "c.mp4", "d.mp4")),
        ("short_side", leaf("short_side", max=600), h("b.jpg")),
        ("shape", leaf("shape", max=1), h("b.jpg")),
        ("duration", leaf("duration", max=4), h("c.mp4")),
        ("size_mb", leaf("size_mb", min=50), h("c.mp4")),
        ("age_days", leaf("age_days", min=365), h("a.jpg")),
        ("age_days, young", leaf("age_days", max=30), h("b.jpg")),
        ("name", leaf("name", **{"in": ["E2", "NONE"]}), h("deep/e2.jpg", "f_none.jpg")),
        ("copies", leaf("copies", min=1), h("deep/e.jpg", "deep/e2.jpg")),
        ("favourite", leaf("favourite"), h("a.jpg")),
        ("shared: working links only", leaf("shared"), h("deep/e.jpg", "deep/e2.jpg", "d.mp4")),
    ]
    facts = w.code["rules"].FACTS
    text = leaf("text", **{"in": ["sale"]})
    if d.files(own_rule(here, text)):
        wanted.append(("text", text, h("a.jpg")))
    check("every fact has a check here", {c["fact"] for _n, c, _w in wanted} | {"text"} == set(facts),
          set(facts) ^ {c["fact"] for _n, c, _w in wanted})
    few_off = []
    table = w.code["files"].Library
    review, rules = w.code["media_review"], w.code["rules"]
    ids = [r[0] for r in db().execute("SELECT id FROM media WHERE path LIKE 'house/%' AND trashed IS NULL")]
    for name, one, want in wanted:
        rule = own_rule(here, one)
        got = d.files(rule)
        check("a condition on %s" % name, got == want, got ^ want)
        few = table(db(), review.WORLD, review.profile_shapes(db()), ids)
        alone = {few.names[i][1] for i in rules.Verdict(rules.check_body(rule), few).yes.nonzero()[0].tolist()}
        if alone != want:
            few_off.append((name, alone ^ want))
    check("... and all of them the same when only these files are read", not few_off, few_off[:3])
    got = d.files(own_rule(tags_of(0.95, "sword"), leaf("name", **{"in": ["e2.jpg"]}), match="any"))
    check("any of", got == h("d.mp4", "deep/e2.jpg"), got)
    check("a group inside", d.files(own_rule(here, {"match": "any", "of": [leaf("duration", max=4), leaf("width", max=600)]}))
          == h("b.jpg", "c.mp4"))
    check("an exception", d.files(own_rule(here, tags_of(0.5, "hat"), unless=[{"match": "all", "of": [leaf("media", **{"in": ["video"]})]}]))
          == h("a.jpg", "b.jpg", "deep/e.jpg", "deep/e2.jpg"))
    check("... that cannot be answered spares the file", d.files(own_rule(here, tags_of(0.5, "hat"),
          unless=[{"match": "all", "of": [leaf("faces", min=1)]}])) == h("b.jpg"))
    check("music is never looked at", not d.files(own_rule(leaf("name", **{"in": ["song"]}))))
    links(w, {"id": "q", "kind": "query", "query": {}})
    w.ns["query_share_files"] = lambda share: ([], {("downloads", HOUSE + "c.mp4")})
    d.read()
    check("a live link shares what it finds now", d.files(own_rule(here, leaf("shared"))) == h("c.mp4"))
    favourites(w)
    links(w)


def dry_run_checks(w, lib, d):
    here = leaf("folder", **{"in": [HOUSE]})
    rule = own_rule(here, tags_of(0.6, "hat"), unless=[{"match": "all", "of": [leaf("height", min=2000)]}])
    kept, listing, trashed = everything(), sorted(os.listdir(TMP)), len(w.trash.calls)
    w.code["DESIGNER"].forget()
    status, out = d.preview(rule)
    check("a dry run before the library is read says so and starts reading", status == 202 and out["reading"] is True, (status, out))
    st = d.read()
    n = db().execute("SELECT COUNT(*) FROM media WHERE trashed IS NULL AND kind != 'audio'").fetchone()[0]
    check("... which then has every file but the music and the trash", st["files"] == n, (st, n))
    favourites(w, HOUSE + "b.jpg")
    d.read()
    status, out = d.preview(rule)
    # a: 0.9 but tall. b: 0.7. c: 0.55. d: no hat. e, e2: 0.6, height not known: spared. f: not tagged.
    check("a dry run counts what goes, what stays and what is not known", status == 200 and (out["files"], out["reach"], out["goes"],
          out["stays"], out["unknown"]) == (n, 7, 1, 6, 3), {k: out.get(k) for k in ("files", "reach", "goes", "stays", "unknown")})
    goes, stays = d.listed(out["run"], "goes"), d.listed(out["run"], "stays")
    check("... and shows them", [i["path"] for i in goes] == [HOUSE + "b.jpg"] and len(stays) == 6
          and goes[0]["shown"] == "hat 0.70" and goes[0]["type"] == "image", goes)
    check("... a favourite that the rule finds is marked, and would not be trashed", goes[0]["becomes"] == {"what": "favourite"}
          and out["favourites"] == 1 and out["open"] == out["would_trash"] == 0, (goes[0]["becomes"], out["favourites"]))
    hat = next(c for c in out["conditions"] if c["where"] == ["when", 1])
    tall = next(c for c in out["conditions"] if c["where"] == ["unless", 0, 0])
    check("a condition's own files are those it alone decides", hat["rests"] == 3 and sum(hat["decided"]) == 2
          and hat["nothing"] == 1 and hat["meeting_goes"] is True and len(hat["edges"]) == 41, hat)
    check("... an exception works the other way round", tall["meeting_goes"] is False and tall["rests"] == 4, tall)
    edge = d.listed(out["run"], "edge:when.1")
    check("the borderline: nearest to the threshold first, from both sides", [(i["path"], i["goes"]) for i in edge]
          == [(HOUSE + "c.mp4", False), (HOUSE + "b.jpg", True)], [(i["path"], i["shown"]) for i in edge])

    wide = own_rule(tags_of(0.01, "1girl", "no_humans", "realistic", "blush", "hat"))
    status, big = d.preview(wide)
    once, again = d.listed(big["run"], "goes", 7), d.listed(big["run"], "goes", 50)
    seen = {i["path"] for i in once}
    visible = {r[0] for r in db().execute(
        "SELECT DISTINCT m.path FROM media m JOIN media_tags t ON t.media_id = m.id WHERE m.trashed IS NULL AND m.kind != 'audio'"
        " AND t.p >= 0.01 AND t.tag IN ('1girl','no_humans','realistic','blush','hat')")} - {GONE, MISSING, "twitter/@pair/c.jpg"}       # not in a library, not on the disk
    check("the list can be paged: every file once, in the same order", len(once) == len(seen) and seen == visible
          and [i["path"] for i in once] == [i["path"] for i in again], (len(once), len(seen), len(visible), seen ^ visible))
    check("... mixed, not one account after the other", len({i["path"].rsplit("/", 1)[0] for i in once[:12]}) > 2)
    check("a rule in front of it takes files first, a decided file is no longer asked about",
          any(t["id"] == "no-subject" for t in big["taken"]) and big["own"] == big["goes"] - sum(t["n"] for t in big["taken"]), big["taken"])
    status, first = d.preview(wide, place=0)
    check("... unless it is put in front itself", status == 200 and not first["taken"], first.get("taken"))
    check("the person's own answers are the measure", big["answers"]["bad"] + big["answers"]["good"]
          == len(labels("verdict != 'unsure'")) and 0 < big["answers"]["bad_found"] <= big["answers"]["bad"], big["answers"])
    check("a list that does not exist", d.call("GET", "/preview/%s/files?list=nothing" % big["run"])[0] == 400)
    check("... a dry run that does not exist", d.call("GET", "/preview/abc/files")[0] == 410)
    check("... an offset that is no number", d.call("GET", "/preview/%s/files?offset=x" % big["run"])[0] == 400)
    for bad in (None, [], {"when": 3}, own_rule()):
        check("a dry run of what is no rule: %.30r" % (bad,), d.preview(bad)[0] == 400)
    check("a dry run changes nothing: no suggestion, no label, no file, nothing in the trash, no rule",
          everything() == kept and len(w.trash.calls) == trashed and not os.path.exists(d.file)
          and set(os.listdir(TMP)) - set(listing) <= {"module_review_rules.json"}, sorted(set(os.listdir(TMP)) - set(listing)))
    favourites(w)

    status, why = d.call("POST", "/explain", {"media_id": lib.ids[HOUSE + "b.jpg"], "rule": rule})
    this = why.get("this") or {}
    check("why: each condition with what the file has", status == 200 and this["applies"] is True
          and [(c["where"], c["met"], c["shown"]) for c in this["conditions"]]
          == [(["when", 0], True, "Folder: house"), (["when", 1], True, "hat 0.70"), (["unless", 0, 0], False, "Height 900 px")], this)
    check("... and the ones that decided", this["decided"] == [["when", 0], ["when", 1], ["unless", 0, 0]], this["decided"])
    status, why = d.call("POST", "/explain", {"media_id": lib.ids[HOUSE + "c.mp4"], "rule": rule})
    check("... for a file that stays: the one that kept it", why["this"]["applies"] is False and why["this"]["decided"] == [["when", 1]], why["this"])
    status, why = d.call("POST", "/explain", {"media_id": lib.ids[HOUSE + "deep/e.jpg"], "rule": rule})
    check("... or that nobody knows", why["this"]["applies"] is False and why["this"]["unknown"] is True, why["this"])
    status, why = d.call("POST", "/explain", {"media_id": lib.ids[ART + "photo.jpg"]})
    check("... and without a rule: what the rules in force say", status == 200 and why["this"] is None
          and why["winner"]["name"] == "photo in a drawn profile" and len(why["rules"]) == 11 and why["account"]["kind"] == "anime", why.get("winner"))
    check("... no such file, or no number, or one in a library that is gone",
          d.call("POST", "/explain", {"media_id": 10 ** 9})[0] == 404 and d.call("POST", "/explain", {"media_id": "1"})[0] == 400
          and d.call("POST", "/explain", {"media_id": lib.ids[GONE]})[0] == 404)
    names = lambda fact, q: [i["name"] for i in d.call("GET", "/vocabulary?fact=%s&q=%s" % (fact, q))[1]["items"]]  # noqa: E731
    check("names to choose from: tags, people, accounts, sources", names("tag", "ha")[:1] == ["hat"] and names("tag", "no%20hum") == ["no_humans"]
          and names("person", "rin") == ["Rin Aoki"] and names("account", "art") == ["twitter/@art"] and "house" in names("source", ""),
          (names("tag", "ha"), names("person", "rin"), names("account", "art"), names("source", "")))


BAD_RULES = [
    ("no conditions", own_rule()), ("an unknown fact", own_rule(leaf("colour", **{"in": ["red"]}))),
    ("an unknown entry in a condition", own_rule(tags_of(0.5, "hat", floor=1))),
    ("an unknown entry in a rule", dict(own_rule(tags_of(0.5, "hat")), colour="red")),
    ("a threshold above 1", own_rule(tags_of(1.5, "hat"))), ("a threshold that is a text", own_rule(tags_of("0.5", "hat"))),
    ("a threshold that is true", own_rule(tags_of(True, "hat"))), ("no tag", own_rule(tags_of(0.5))),
    ("more tags wanted than named", own_rule(tags_of(0.5, "hat", count=2))),
    ("a weight of nothing", own_rule({"fact": "tag", "tags": {"hat": 0}, "min": 0.5})),
    ("a number without an end", own_rule(leaf("duration"))), ("ends the wrong way round", own_rule(leaf("duration", min=5, max=2))),
    ("a choice there is not", own_rule(leaf("media", **{"in": ["music"]}))), ("no choice", own_rule(leaf("media", **{"in": []}))),
    ("the whole library as a folder", own_rule(leaf("folder", **{"in": ["/"]}))),
    ("a group in a group in a group", own_rule({"match": "all", "of": [{"match": "any", "of": [tags_of(0.5, "hat")]}]})),
    ("a match there is not", own_rule(tags_of(0.5, "hat"), match="none")),
    ("an outcome there is not", own_rule(tags_of(0.5, "hat"), outcome="delete")),
    ("no name", own_rule(tags_of(0.5, "hat"), name=" ")), ("a name that is too long", own_rule(tags_of(0.5, "hat"), name="x" * 81)),
    ("the name of a built-in rule", own_rule(tags_of(0.5, "hat"), name="No subject")),
    ("an id that is none", own_rule(tags_of(0.5, "hat"), rule_id="../x")),
    ("a built-in rule there is not", {"id": "nothing", "builtin": True, "outcome": "suggest"}),
    ("trash automatically, by saving", own_rule(tags_of(0.5, "hat"), outcome="trash")),
]


def store_checks(w, lib, d):
    w.set_rules([SCREENSHOT])
    state = d.state()
    check("without a rule file: the 11 built-in rules, the ones that Settings trusts trash", state["custom"] is False and state["revision"] == 0
          and [r["id"] for r in state["rules"] if r["outcome"] == "trash"] == ["screenshot-in-photos"] and len(state["rules"]) == 11
          and {r["reason"] for r in state["rules"]} >= set(OPTIONS), [(r["id"], r["outcome"]) for r in state["rules"]])
    check("... with their record", next(r for r in state["rules"] if r["id"] == "screenshot-in-photos")["wrong"] == 1
          and next(r for r in state["rules"] if r["id"] == "merchandise")["right"] == 1)
    plain = d.for_save()
    for what, bad in BAD_RULES:
        status, out = d.save(plain + [bad])
        check("refused: " + what, status == 400 and out["error"] and out["where"][:1] == [len(plain)] and not os.path.exists(d.file), (status, out))
    status, out = d.save(plain + [own_rule(tags_of(0.5, "hat")), own_rule(tags_of(0.6, "hat"), name="another")])
    check("refused: one id twice", status == 400, out)
    status, out = d.save(plain + [own_rule(tags_of(0.5, "hat")), own_rule(tags_of(0.6, "hat"), name="My Rule", rule_id="r-bbbbbb")])
    check("refused: one name twice", status == 400, out)
    split = [dict(r, outcome="keep") if r["id"] == "chibi-in-photos" else r for r in plain]
    check("refused: two rules that say the same, with different outcomes", d.save(split)[0] == 400 and not os.path.exists(d.file))

    status, out = d.save(plain + [own_rule(tags_of(0.5, "hat"))])
    check("a save is the first revision", status == 200 and out["custom"] is True and out["revision"] == 1 and out["saved_by"] == "ann"
          and out["disarmed"] == [] and out["rules"][-1]["name"] == "my rule", out)
    check("... the rule that trashed still does", w.call("GET", "/api/media/review/auto")[1]["reasons"] == [SCREENSHOT])
    data = d.content()
    check("... the file has a version, and of an unchanged built-in rule only its switch", data["version"] == 1
          and data["rules"][0] == {"id": "reaction-meme", "enabled": True, "outcome": "suggest", "builtin": True}, data["rules"][0])
    status, out = d.save(plain, revision=0)
    check("two pages open: the older one is told", status == 409 and out["revision"] == 1 and d.content() == data, out)
    status, out = w.call("PUT", "/api/settings", {"values": {KEY: [NO_SUBJECT, SCREENSHOT]}})
    check("the settings field can no longer be a way round", status == 400 and "designer" in out["errors"][KEY], out)
    check("... and shows what holds", w.call("GET", "/api/settings")[1]["values"][KEY] == [SCREENSHOT]
          and w.call("PUT", "/api/settings", {"values": {KEY: [SCREENSHOT]}})[0] == 200)

    for what, text in (("no JSON", "{"), ("a list", "[]"), ("no version", {"revision": 1, "rules": []}),
                       ("a later version", dict(data, version=99)), ("one bad rule", dict(data, rules=data["rules"] + [BAD_RULES[1][1]])),
                       ("no rules", {"version": 1, "revision": 3})):
        d.write(text)
        state = d.state()
        check("a file by hand that is wrong (%s) is refused and what was in force stays" % what, state["problem"]
              and "module_review_rules.json" in state["problem"] and [r["id"] for r in state["rules"]] == [r["id"] for r in out_rules(data)]
              and w.call("GET", "/api/media/review/auto")[1]["reasons"] == [SCREENSHOT], state["problem"])
    new = lambda: d.part[1].Store(d.file, lambda: (NO_SUBJECT,))  # noqa: E731
    fresh = new()
    check("... at the next start too: the last good one", fresh.trusted() == (SCREENSHOT,) and fresh.problem and fresh.custom
          and fresh.all()[-1]["name"] == "my rule", fresh.problem)
    os.remove(d.good)
    fresh = new()
    check("... and with no good one left nothing is trashed by itself", fresh.trusted() == () and len(fresh.all()) == 11
          and "nothing is trashed" in fresh.problem, fresh.problem)
    d.write(dict(data, revision=7))
    state = d.state()
    check("a file by hand that is right counts at once", state["revision"] == 7 and state["problem"] is None and os.path.exists(d.good), state["problem"])
    d.write(dict(data, revision=8, rules=data["rules"][:3]))
    check("a built-in rule the file does not name is there and suggests", len(d.state()["rules"]) == 11
          and w.call("GET", "/api/media/review/auto")[1]["reasons"] == [], d.state()["problem"])
    store = d.part[1]
    store.VERSION, store.UPGRADES[1] = 2, lambda old: dict(old, rules=[dict(r, outcome=r["outcome"].lower()) for r in old["rules"]])
    try:
        d.write(dict(data, revision=9, rules=[dict(r, outcome=r["outcome"].upper()) for r in data["rules"]]))
        state = d.state()
        check("a file of an older version is read through its upgrade", state["problem"] is None and state["revision"] == 9
              and len(state["rules"]) == 12, state["problem"])
    finally:
        store.VERSION = 1
        store.UPGRADES.clear()
    d.drop_file()
    state = d.state()
    check("without the file Settings counts again", state["custom"] is False
          and w.call("GET", "/api/media/review/auto")[1]["reasons"] == [SCREENSHOT], state["custom"])
    changed = [dict(r, when={"match": "all", "of": [tags_of(0.9, "no_humans")]}, unless=[]) if r["id"] == "no-subject" else r for r in plain]
    d.save(changed)
    rule = next(r for r in d.state()["rules"] if r["id"] == "no-subject")
    check("a changed built-in rule is in the file with its conditions and says so", rule["changed"] is True
          and "when" in next(r for r in d.content()["rules"] if r["id"] == "no-subject"))
    status, out = d.save([r if r["id"] != "no-subject" else {k: r[k] for k in ("id", "builtin", "enabled", "outcome")}
                          for r in d.for_save()])
    rule = next(r for r in d.state()["rules"] if r["id"] == "no-subject")
    check("... and is itself again without them", status == 200 and "changed" not in rule and len(rule["when"]["of"]) == 3, (status, out.get("error")))
    d.drop_file()
    w.set_rules([])


def out_rules(data):
    return data["rules"]


def arm_checks(w, lib, d):
    """Trash automatically: what it takes, and that nothing goes that is protected, whatever a rule says."""
    paths = [HOUSE + "arm/%02d.jpg" % i for i in range(12)]
    for i, path in enumerate(paths):
        lib.add(path, {"junk": round(0.5 + i / 25, 2)})
    fav, shared, kept, live, late = paths[11], paths[10], paths[9], paths[8], paths[7]
    favourites(w, fav)
    links(w, {"id": "s", "kind": "folder", "root": "downloads", "path": HOUSE + "arm/10.jpg"}, {"id": "q", "kind": "query", "query": {}})
    w.ns["query_share_files"] = lambda share: ([], {("downloads", live)})
    db().execute("INSERT INTO suggestions (media_id, reason, state) VALUES (?, 'x', 'kept')", (lib.ids[kept],))
    db().commit()
    rule = own_rule(leaf("folder", **{"in": [HOUSE + "arm"]}), tags_of(0.6, "junk"), name="junk", rule_id="r-cccccc")
    plain = d.for_save()
    d.save(plain + [rule])
    d.read()
    arm = lambda run, count, **more: d.call("POST", "/r-cccccc/arm", dict(  # noqa: E731
        {"run": run, "count": count, "revision": d.state()["revision"]}, **more))
    reasons = lambda: w.call("GET", "/api/media/review/auto")[1]["reasons"]  # noqa: E731
    status, out = d.preview(rule)
    # 0.62 to 0.94 match: 3..11, nine files; one a favourite, two shared, one kept by a person: five are left
    check("what it would trash leaves out favourites, shared files and what a person decided", status == 200
          and (out["goes"], out["favourites"], out["shared"], out["decided"], out["would_trash"]) == (9, 1, 2, 1, 5),
          {k: out.get(k) for k in ("goes", "favourites", "shared", "decided", "would_trash")})
    run = out["run"]
    refused = [("without a dry run", arm("nothing", 5)), ("before the files were looked at", arm(run, 5))]
    d.listed(run, "goes")
    refused.append(("... the list of what goes is not the list of what would be trashed", arm(run, 5)))
    listed = {i["path"] for i in d.listed(run, "trash")}
    check("the list of what it would trash", listed == set(paths[3:8]), listed ^ set(paths[3:8]))
    refused += [("another number than the one shown", arm(run, 4)), ("a larger number than the one shown", arm(run, 50)),
                ("no number", arm(run, None)), ("a page that is out of date", arm(run, 5, revision=0))]
    other = d.preview(dict(rule, when={"match": "all", "of": [tags_of(0.5, "junk")]}))[1]["run"]
    d.listed(other, "trash")
    refused.append(("a dry run of conditions that were not saved", arm(other, 7)))
    refused.append(("... whatever the number", arm(other, d.preview(dict(rule, when={"match": "all", "of": [tags_of(0.5, "junk")]}))[1]["would_trash"])))
    designer = w.code["DESIGNER"]
    designer.runs[run].at -= 3700
    refused.append(("a dry run from more than an hour ago", arm(run, 5)))
    designer.runs[run].at += 3700
    designer.library.at -= 7 * 3600
    refused.append(("a library that was read this morning", arm(run, 5)))
    designer.library.at += 7 * 3600
    for what, (status, got) in refused:
        check("trash automatically is refused: " + what, status == 409 and got["error"], (status, got))
    check("... and none of it switched anything on", reasons() == [] and d.state()["rules"][-1]["outcome"] == "suggest")
    keeper = own_rule(tags_of(0.6, "junk"), name="stays", rule_id="r-abcdef", outcome="keep")
    d.save(d.for_save() + [keeper])
    run = d.preview(keeper)[1]["run"]
    d.listed(run, "trash")
    status, out = d.call("POST", "/r-abcdef/arm", {"run": run, "count": 0, "revision": d.state()["revision"]})
    check("... and a rule that keeps can never be made to trash", status == 400 and out["error"] and reasons() == []
          and [r["outcome"] for r in d.state()["rules"] if r["id"] == "r-abcdef"] == ["keep"], (status, out.get("error")))
    d.save([r for r in d.for_save() if r["id"] != "r-abcdef"])
    run = d.preview(rule)[1]["run"]
    d.listed(run, "trash")
    lib.add(HOUSE + "arm/99.jpg", {"junk": 0.99})
    db().execute("DELETE FROM suggestions WHERE media_id = ?", (lib.ids[kept],))
    db().commit()
    status, out = arm(run, 5)
    check("... when there are more files now than were seen", status == 409 and "6" in out["error"], out)
    d.read()
    status, out = d.preview(rule)
    d.listed(out["run"], "trash")
    check("... a new dry run has them", out["would_trash"] == 7, out["would_trash"])
    status, armed = arm(out["run"], 7)
    check("then it is accepted, with who, when and how many", status == 200 and armed["count"] == 7 and reasons() == ["junk"]
          and armed["rules"][-1]["armed"]["by"] == "ann" and armed["rules"][-1]["armed"]["count"] == 7, (status, armed.get("error")))
    check("... and nothing is trashed by the switch itself", all(lib.there(p) for p in paths) and not w.call("GET", "/api/media/review/auto")[1]["running"])
    db().execute("INSERT INTO suggestions (media_id, reason, state) VALUES (?, 'x', 'kept')", (lib.ids[kept],))
    db().commit()

    # a rule is trusted for what was seen: what could make it catch more takes that away
    ruleset = d.for_save()
    front = own_rule(leaf("name", **{"in": ["zzz"]}), name="in front", rule_id="r-dddddd")
    safe = own_rule(leaf("name", **{"in": ["yyy"]}), name="keeper", rule_id="r-eeeeee", outcome="keep")
    with_front = ruleset[:-1] + [front, ruleset[-1], safe]
    status, out = d.save(with_front)
    check("a rule in front of it, or one that keeps, can only take files away: it stays on", out["disarmed"] == [] and reasons() == ["junk"], out)
    armed_file = d.content()
    renamed = [dict(r, name="renamed") if r["id"] == "r-dddddd" else r for r in with_front]
    check("... renaming another one changes nothing", d.save(renamed)[1]["disarmed"] == [])
    cases = {
        "its own conditions changed": [dict(r, when={"match": "all", "of": [tags_of(0.7, "junk")]}) if r["id"] == "r-cccccc" else r for r in with_front],
        "the one in front removed": [r for r in with_front if r["id"] != "r-dddddd"],
        "the one in front switched off": [dict(r, enabled=False) if r["id"] == "r-dddddd" else r for r in with_front],
        "the one in front changed": [dict(r, when={"match": "all", "of": [leaf("name", **{"in": ["xxx"]})]}) if r["id"] == "r-dddddd" else r for r in with_front],
        "moved in front of the other": ruleset[:-1] + [ruleset[-1], front, safe],
        "the keeper removed": with_front[:-1],
        "the keeper made to suggest": with_front[:-1] + [dict(safe, outcome="suggest")],
        "switched off itself": [dict(r, enabled=False) if r["id"] == "r-cccccc" else r for r in with_front],
        "renamed": [dict(r, name="other junk") if r["id"] == "r-cccccc" else r for r in with_front],
    }
    for what, now in cases.items():
        d.write(dict(armed_file, revision=d.state()["revision"] + 1))
        check("... (on again)", reasons() == ["junk"], d.state()["problem"])
        status, out = d.save(now)
        check("back to suggest, by name: " + what, status == 200 and len(out["disarmed"]) == 1 and "junk" in out["disarmed"][0]
              and reasons() == [], (status, out.get("disarmed"), out.get("error")))

    # the pass itself
    d.write(dict(armed_file, revision=d.state()["revision"] + 1))
    w.trash.calls = []
    status, out = w.call("POST", "/api/media/review/scan")
    st = w.wait_auto()
    gone = {p for c in w.trash.calls for _r, p in c["items"]}
    want = set(paths[3:8]) | {HOUSE + "arm/99.jpg"}
    check("the pass trashes what the rule finds", out["auto_trash_started"] is True and gone == want and st["trashed"] == 6, gone ^ want)
    check("... in the rule's name, with a ban", w.trash.calls[0]["user"] == {"username": "auto: junk"} and w.trash.calls[0]["mode"] == "ban")
    states = suggestions()
    check("... and never a favourite or a shared file: they wait for a person", st["protected"] == 3
          and all(lib.there(p) and states[p][3] == "pending" for p in (fav, shared, live)), st)
    check("... nor what a person kept", lib.there(kept) and states[kept][3] == "kept")

    # a person keeps a file while the pass is at work on the batch before it
    slow = [HOUSE + "arm/slow%d.jpg" % i for i in range(2)]
    for path in slow:
        lib.add(path, {"junk": 0.9})
        db().execute("INSERT INTO suggestions (media_id, reason, state, created_at) VALUES (?, 'junk', 'pending', 1)", (lib.ids[path],))
    db().commit()
    w.trash.calls, w.trash.gate, chunk = [], threading.Event(), w.code["AUTO_TRASH_CHUNK"]
    w.code["AUTO_TRASH_CHUNK"] = 1
    w.call("POST", "/api/media/review/auto")
    end = time.time() + 10
    while not w.trash.calls and time.time() < end:
        time.sleep(0.01)
    first = {p for c in w.trash.calls for _r, p in c["items"]}
    w.call("POST", "/api/media/review/decide", {"media_ids": [lib.ids[p] for p in slow if p not in first], "decision": "keep"})
    w.trash.gate.set()
    w.wait_auto()
    w.trash.gate, w.code["AUTO_TRASH_CHUNK"] = None, chunk
    check("a file that somebody keeps while the pass runs stays", len(first & set(slow)) == 1
          and {p for c in w.trash.calls for _r, p in c["items"]} == first, [c["items"] for c in w.trash.calls])

    # every rule there is, all of them set to trash, on a protected file that all of them would take
    review, rules = w.code["media_review"], w.code["rules"]
    store, state = review.STORE, dict(vars(review.STORE))
    try:
        store.custom, store._seen = True, store._stat()
        everything_goes = own_rule(tags_of(0.01, "junk", "no_humans", "realistic", "meme"), name="junk", outcome="trash")
        store._rules = [dict(everything_goes, reason="junk", builtin=False)]
        w.trash.calls = []
        w.call("POST", "/api/media/review/auto")
        w.wait_auto()
        check("a rule that takes everything trashes no protected file either", not {fav, shared, live, kept}
              & {p for c in w.trash.calls for _r, p in c["items"]})
    finally:
        vars(store).update(state)

    # a suggestion from before a change is asked about again
    old = HOUSE + "arm/old.jpg"
    lib.add(old, {"junk": 0.2})
    db().execute("INSERT INTO suggestions (media_id, reason, state, created_at) VALUES (?, 'junk', 'pending', 1)", (lib.ids[old],))
    db().commit()
    w.trash.calls = []
    w.call("POST", "/api/media/review/auto")
    st = w.wait_auto()
    check("a suggestion the rules no longer make is not trashed", lib.there(old) and st.get("outdated") == 1 and not w.trash.calls, st)
    w.call("POST", "/api/media/review/scan")
    w.wait_auto()
    check("... and the next scan takes it back", old not in suggestions())
    broken = open(w.ns["SHARES_FILE"], "w", encoding="utf-8")
    broken.write("{")
    broken.close()
    lib.add(HOUSE + "arm/late.jpg", {"junk": 0.95})
    w.call("POST", "/api/media/review/scan")
    st = w.wait_auto()
    check("when the links cannot be read nothing is trashed", st["error"] and lib.there(HOUSE + "arm/late.jpg"), st)
    links(w)
    keep = own_rule(leaf("name", **{"in": ["late"]}), name="keep late", rule_id="r-ffffff", outcome="keep")
    d.save(d.for_save() + [keep])
    check("a rule that keeps, last in the list, is asked first", reasons() == ["junk"])
    w.call("POST", "/api/media/review/scan")
    w.wait_auto()
    check("... and the file stays, out of the queue", lib.there(HOUSE + "arm/late.jpg") and HOUSE + "arm/late.jpg" not in suggestions())
    favourites(w)
    os.remove(d.file)                       # by hand; what the owner's rules suggested still waits under a reason Settings trusts
    wide = HOUSE + "arm/wide.jpg"
    lib.add(wide, {"no_humans": 0.4})
    db().execute("INSERT INTO suggestions (media_id, reason, state, created_at) VALUES (?, ?, 'pending', 1)", (lib.ids[wide], NO_SUBJECT))
    db().commit()
    w.set_rules([NO_SUBJECT])
    w.call("POST", "/api/media/review/auto")
    st = w.wait_auto()
    check("the rule file deleted: Settings decides again, but old suggestions are asked about first",
          d.state()["custom"] is False and st.get("outdated", 0) >= 1 and lib.there(wide), st)
    w.set_rules([])
    db().execute("DELETE FROM suggestions WHERE media_id = ?", (lib.ids[wide],))
    db().commit()
    d.drop_file()
    w.call("POST", "/api/media/training/decide", {"media_id": lib.ids[HOUSE + "a.jpg"], "verdict": "belongs"})
    facts = json.loads(labels()[-1]["facts"] or "{}")
    check("an answer keeps what was known of the file", facts.get("faces") == 2 and facts.get("width") == 4000
          and facts.get("favourite") is False and facts.get("media") == "image" and facts.get("age_days", 0) >= 399, facts)


def rule_access_checks(w, d):
    found = {}
    for rule in w.app.url_map.iter_rules():
        if rule.rule.startswith(RULES_URL):
            found.setdefault(rule.rule[len(RULES_URL):], set()).update(rule.methods - {"HEAD", "OPTIONS"})
    check("the designer's 7 routes with their methods", found == RULE_ROUTES, found)
    kept = everything()
    for path, methods in RULE_ROUTES.items():
        for method in sorted(methods):
            url = path.replace("<run_id>", "x").replace("<rule_id>", "no-subject")
            body = None if method == "GET" else {"rules": [], "revision": 0, "rule": own_rule(tags_of(0.5, "hat")), "media_id": 1}
            for who, status in ((None, 401), ("gus", 403)):
                got = d.call(method, url, body, user=who)[0]
                check("%s %s: %s gets %d" % (method, RULES_URL + url, who or "nobody signed in", status), got == status, got)
    check("... and none of those requests changed anything or read the library", everything() == kept
          and not os.path.exists(d.file) and not w.code["DESIGNER"].reading and w.code["DESIGNER"].library is None)


def rule_checks(w, lib):
    d = Designer(w)
    was_checks(w)
    rule_access_checks(w, d)
    furnish(w, lib)
    fact_checks(w, d)
    dry_run_checks(w, lib, d)
    store_checks(w, lib, d)
    arm_checks(w, lib, d)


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
        rule_checks(world, library)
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
