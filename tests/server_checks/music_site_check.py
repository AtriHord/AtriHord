"""Harness: the music site as a whole - who may use each of its routes and pages, deleting a song with every copy of
it, the review of merge proposals, and a shared music link.

    python tests/server_checks/music_site_check.py <staged server.py>

Written to prove a move: the same checks run on either form of the site, and it says which one it found.

  server.py   the routes are still in the staged server.py: they are taken out of its AST, with the music_*.py files
              from next to it.
  module      they are not: modules/music (next to the staged file, else in $LIVE_DIR, else in the repo this file is
              in) is installed by module_manager into a temp folder and loaded by module_host, through the staged
              server.py's own MODULES line, so a name it does not export is found here. The site must then also be
              gone from a server without the module, and its old links must still open.

What the other harnesses check (the catalogue, radios, covers, loudness, finding and applying merges) is not repeated.
/api/music/sync and /api/music/task/<id> belong to the downloads: downloads_check.py.

Everything is driven over HTTP on a Flask app of the check's own. Real: the routes and pages, require_admin, root
visibility, path resolving, the share store, the catalogue and its files (made with ffmpeg, with real hard links).
Faked: who is signed in, the list of libraries, the path index (a walk of the temp folders), trash_resolved (moves the
files into a temp folder and notes how it was called), listening to songs (song_merge.run and run_plan note what they
are given), and what would only burn time: loudness, tempo and building a Beat Saber level. No request leaves the
machine: connecting raises and is a FAIL. Everything written goes to a temp folder; no real song is read or touched.
"""
import ast
import builtins
import dis
import gc
import hashlib
import importlib
import json
import os
import posixpath
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import types
import urllib.parse
import urllib.request
import zipfile

sys.dont_write_bytecode = True      # no __pycache__ beside the staged files or the module's source

SERVER = os.path.abspath(sys.argv[1])
PLACES = [os.path.dirname(SERVER)]
if os.environ.get("LIVE_DIR"):
    PLACES.append(os.environ["LIVE_DIR"])
PLACES.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path[:0] = [p for i, p in enumerate(PLACES) if p not in PLACES[:i]]
SEARCH = list(sys.path)

TMP = os.path.realpath(tempfile.mkdtemp(prefix="music_site_check_"))
AUTH, SITE = "https://auth.example.org", "https://media.example.org"
# Before anything of ours is imported: never the live index, the live folder of originals or somebody's own addresses.
os.environ.update(MEDIA_AI_DIR=os.path.join(TMP, "ai"), MEDIA_MUSIC_ORIGINALS_DIR=os.path.join(TMP, "originals"),
                  MEDIA_AUTH_URL=AUTH, MEDIA_PUBLIC_URL=SITE, MEDIA_BRIDGE_SOURCE="local", MEDIA_BRIDGE_DOWNLOAD_URL="")
os.makedirs(os.environ["MEDIA_AI_DIR"])

try:
    import fcntl  # noqa: F401
except ImportError:                 # Windows: song_merge and the song index only take file locks with it
    sys.modules["fcntl"] = types.SimpleNamespace(flock=lambda *a: None, LOCK_EX=2, LOCK_SH=1, LOCK_UN=8, LOCK_NB=4)

import module_host  # noqa: E402
import module_manager as mm  # noqa: E402
import flask  # noqa: E402
from flask import Flask, request  # noqa: E402

if os.sep != "/":                   # Windows only: server.py compares and sends paths with "/", as on its real host
    _normpath = os.path.normpath
    os.path.normpath = lambda p: (posixpath.normpath(p) if isinstance(p, str) and "/" in p and "\\" not in p
                                  and ":" not in p else _normpath(p))

with open(SERVER, encoding="utf-8") as _fh:
    TREE = ast.parse(_fh.read())
FAILS = []


def say(text):
    sys.stdout.write(text + "\n")       # in one piece: the background threads print too
    sys.stdout.flush()


def check(name, cond, detail=""):
    say(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  ({str(detail)[:600]})"))
    if not cond:
        FAILS.append(name)


def until(fn, what, timeout=60.0):
    end = time.time() + timeout
    while True:
        value = fn()
        if value:
            return value
        if time.time() > end:
            raise RuntimeError("waited too long for " + what)
        time.sleep(0.02)


# ---------------------------------------------------------------- nothing leaves the machine
OUTSIDE = []


def _no_network(*args, **kwargs):
    OUTSIDE.append(str(args[1:2] or args))
    raise OSError("music_site_check: no network here")


socket.socket.connect = socket.socket.connect_ex = _no_network
urllib.request.urlopen = _no_network

# Every database opened here is closed at the end, whichever thread has it: Windows keeps an open file in place.
DATABASES = []
_connect = sqlite3.connect


def _noted_connect(*args, **kwargs):
    DATABASES.append(_connect(*args, **dict(kwargs, check_same_thread=False)))
    return DATABASES[-1]


sqlite3.connect = _noted_connect

# ---------------------------------------------------------------- the routes, and who may use each
# rule -> {method: who}. "public": anybody (a share token or a fixed file name is the only key), "user": every
# signed-in account, "admin": admins only.
ROUTES = {
    "/api/music/library": {"GET": "user"},
    "/api/music/share": {"POST": "user"},
    "/api/music/cover": {"GET": "user"},
    "/api/music/playlists": {"POST": "user"},
    "/api/music/playlists/<pid>": {"PATCH": "user", "DELETE": "user"},
    "/api/music/played": {"POST": "user"},
    "/api/music/listened": {"GET": "user", "POST": "user"},
    "/api/music/history": {"GET": "user"},
    "/api/music/radio": {"GET": "user"},
    "/api/music/settings": {"PUT": "user"},
    "/api/music/beatsaber": {"POST": "user"},
    "/api/music/beatsaber/<job_id>": {"GET": "user"},
    "/api/music/beatsaber/<job_id>/download": {"GET": "user"},
    "/api/music/covers": {"GET": "admin"},
    "/api/music/covers/scan": {"POST": "admin"},
    "/api/music/covers/song": {"POST": "admin"},
    "/api/music/song/copies": {"POST": "admin"},
    "/api/music/song/delete": {"POST": "admin"},
    "/api/music/merge-proposals": {"GET": "admin"},
    "/api/music/merge-proposals/decide": {"POST": "admin"},
    "/api/media/genre-map": {"GET": "user"},
    "/app/atribridge.exe": {"GET": "user"},
    "/api/public/spatial-bridge/<name>": {"GET": "public"},
    "/api/public/share/<token>/music": {"GET": "public"},
    "/api/public/share/<token>/music/cover": {"GET": "public"},
}
OF_DOWNLOADS = {"/api/music/sync", "/api/music/task/<task_id>"}
FAMILY = re.compile(r"^/api/music(/|$)|^/api/media/genre-map|^/app/|^/api/public/spatial-bridge|/<token>/music")

# ---------------------------------------------------------------- server.py out of its AST
DEFS, IMPORTS, SERVER_ROUTES = {}, {}, {}
for _node in TREE.body:
    if isinstance(_node, (ast.Import, ast.ImportFrom)):
        for _a in _node.names:
            IMPORTS[(_a.asname or _a.name).split(".")[0]] = _node
    elif isinstance(_node, (ast.FunctionDef, ast.ClassDef)):
        DEFS[_node.name] = _node
        for _d in _node.decorator_list:
            if (isinstance(_d, ast.Call) and isinstance(_d.func, ast.Attribute) and _d.func.attr == "route"
                    and _d.args and isinstance(_d.args[0], ast.Constant)):
                SERVER_ROUTES.setdefault(_d.args[0].value, []).append(_node.name)
    elif isinstance(_node, (ast.Assign, ast.AnnAssign)):
        for _t in (_node.targets if isinstance(_node, ast.Assign) else [_node.target]):
            for _n in ast.walk(_t):
                if isinstance(_n, ast.Name):
                    DEFS.setdefault(_n.id, _node)

MODE = "server.py" if "/api/music/library" in SERVER_ROUTES else "module"
PACKAGE = module_host.package_name("music")
# What of the server itself (not of the music site) is asked over HTTP here.
CORE_VIEWS = ("serve_static", "public_share_page", "public_share_asset", "public_share_info", "public_share_file")


def names_used(node):
    """The global names a top-level statement's code mentions, nested functions included."""
    out, todo = set(), [compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec")]
    while todo:
        code = todo.pop()
        out |= {i.argval for i in dis.get_instructions(code) if i.opname in ("LOAD_GLOBAL", "LOAD_NAME")}
        todo += [c for c in code.co_consts if hasattr(c, "co_code")]
    return out


# ---------------------------------------------------------------- the songs
def make_song(path, title, artist, video_id=None, tone=440):
    """A second of sound with tags, as the extractor leaves them."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i", f"sine=frequency={tone}:duration=1",
           "-metadata", "title=" + title, "-metadata", "artist=" + artist]
    if video_id:
        cmd += ["-metadata", "comment=https://www.youtube.com/watch?v=" + video_id]
    subprocess.run(cmd + ["-c:a", "libopus", "-b:a", "32k", path], check=True, stdin=subprocess.DEVNULL)


STORE = "youtube_music/"
FIRST = STORE + "Anna/First Light.opus"             # three names in two libraries, one file
FIRST_LIST = STORE + "Anna/Night Drive/First Light.opus"
FIRST_SECOND = "albums/First Light.opus"
SECOND, THIRD = STORE + "Ben/Second Wind.opus", STORE + "Ben/Third Rail.opus"
FOURTH, FIFTH = STORE + "Cleo/Fourth Wall.opus", STORE + "Cleo/Fifth Season.opus"
SECRET = "albums/Secret Song.opus"                  # in the library guests do not see
TRASHED = ".trash/20260101-000000-abcdef/Old Song.opus"
VID_FIRST, VID_FOURTH = "firstLight1", "fourthWall4"


class Trash:
    """trash_resolved as far as its callers see it."""

    def __init__(self, folder):
        self.folder, self.calls, self.fail = folder, [], set()
        os.makedirs(folder)

    def __call__(self, resolved, mode, user, reason=None):
        batch = "batch-%d" % (len(self.calls) + 1)
        self.calls.append({"items": [(r, p) for r, p, _ in resolved], "mode": mode, "user": user["username"]})
        deleted, failed = [], []
        for n, (root, path, full) in enumerate(resolved):
            if (root, path) in self.fail:
                failed.append({"path": path, "error": "in use"})
                continue
            os.makedirs(os.path.join(self.folder, batch), exist_ok=True)
            os.replace(full, os.path.join(self.folder, batch, "%d" % n))
            deleted.append({"root": root, "path": path, "files": [], "category": None})
        return batch, deleted, ["noted"] * len(deleted), failed


class World:
    """One server: a Flask app with the music site on it, its libraries, and what it needs of the staged server.py."""

    def __init__(self, name, with_music, config=None):
        self.dir = os.path.join(TMP, name)
        self.base = os.path.join(self.dir, "server")            # BASE_DIR: the state files
        self.web = os.path.join(self.dir, "web_files")
        self.downloads = os.path.join(self.dir, "downloads")
        self.second = os.path.join(self.dir, "second")
        for d in (self.base, self.downloads, self.second):
            os.makedirs(d)
        if config is not None:                  # what an earlier process of this server saved
            with open(os.path.join(self.base, "config.json"), "w", encoding="utf-8") as fh:
                json.dump(config, fh)
        self.roots = [{"id": "downloads", "name": "Downloads", "path": self.downloads, "guest_visible": True},
                      {"id": "second", "name": "Second", "path": self.second}]
        self.trash = Trash(os.path.join(self.dir, "trashed"))
        self.index, self.printed = [], []
        self.merges, self.pairs = [], []        # what song_merge was given; what the next listening round finds
        self.may_build = threading.Event()      # cleared: a catalogue build waits
        self.may_build.set()
        self.lay_out_web()
        self.app = Flask("music_site_check_" + name)
        self.app.register_error_handler(500, self.crashed)      # a route that raises is an answer like any other
        users = {"ann": {"username": "ann", "role": "admin"}, "gus": {"username": "gus", "role": "guest"},
                 "gil": {"username": "gil", "role": "guest"}}

        def refuse(*args, **_kwargs):
            raise RuntimeError("server.py started a program: %s" % (args,))

        self.ns = {
            "__name__": "music_site_check_server", "__file__": os.path.join(self.base, "server.py"),
            "print": lambda *a, **k: self.printed.append(" ".join(map(str, a))),
            "app": self.app, "BASE_DIR": self.base, "WEB_FILES_DIR": self.web, "DOWNLOADS_DIR": self.downloads,
            "CONFIG_FILE": os.path.join(self.base, "config.json"), "MKA_CACHE_DIR": os.path.join(self.base, "mka"),
            "get_authenticated_user": lambda: users.get(request.headers.get("Remote-User", "")),
            "get_all_roots": lambda: self.roots, "get_media_index": lambda: self.index,
            "media_dimensions_map": lambda: {}, "trash_resolved": self.trash, "ai_index_trashed": lambda *a: None,
            "invalidate_media_caches": lambda: None, "active_tasks": {}, "task_lock": threading.RLock(),
            "subprocess": types.SimpleNamespace(Popen=refuse, run=refuse, PIPE=-1, STDOUT=-2, DEVNULL=-3),
            "RESTART": types.SimpleNamespace(add_probe=lambda *a: None, on_exit=lambda *a: None,
                                             hold_while_draining=lambda *a: None),
            "GPU": types.SimpleNamespace(sync=lambda: None), "module_host": module_host,
        }
        if os.sep != "/":
            self.ns["send_from_directory"] = lambda folder, path, **kw: flask.send_from_directory(
                folder, path.replace(os.sep, "/"), **kw)
        mm.INSTALL_DIR = os.path.join(self.web, "js", "modules")
        mm.PREVIOUS_DIR = os.path.join(mm.INSTALL_DIR, ".previous")
        mm.REMOVED_DIR = os.path.join(mm.INSTALL_DIR, ".removed")
        mm.SERVER_INSTALL_DIR = os.path.join(self.dir, "server_modules")
        asked = ()
        if with_music and MODE == "module":
            source = next((os.path.join(p, "modules") for p in PLACES
                           if os.path.isfile(os.path.join(p, "modules", "music", "module.json"))), None)
            if source is None:
                raise RuntimeError("the routes are not in server.py and there is no modules/music in " + ", ".join(PLACES))
            mm.install_local("music", source_dir=source)
            asked = self.asked_for(os.path.join(source, "music", "server"))
        # What module_host itself asks for, about the addresses of the sites.
        self.make_host(set(asked) | {"PUBLIC_URL", "AUTH_URLS", "WEB_FILES_DIR"})
        if with_music and MODE == "module":
            for key in [k for k in sys.modules if k.split(".")[0] == PACKAGE]:
                del sys.modules[key]
            self.host.load_all()
            check("the module is installed and running", self.host.running("music"), self.host.loaded)
        elif with_music:
            for rule in ROUTES:
                for fn in SERVER_ROUTES.get(rule, ()):
                    self.load_deep(fn)
            self.load_deep("beatsaber_jobs")        # the line that registers the Beat Saber routes
        for fn in CORE_VIEWS + (("get_settings", "put_settings") if MODE == "module" else ()):
            self.load_deep(fn)
        if with_music:
            self.quieten()

    def lay_out_web(self):
        """The staged pages, scripts and styles, without any installed module."""
        source = next(os.path.join(p, "web_files") for p in PLACES
                      if os.path.isfile(os.path.join(p, "web_files", "media.html")))
        os.makedirs(self.web)
        for name in os.listdir(source):
            full = os.path.join(source, name)
            if name.endswith(".html"):
                shutil.copyfile(full, os.path.join(self.web, name))
            elif name in ("js", "css"):
                os.makedirs(os.path.join(self.web, name))
                for sub in os.listdir(full):
                    if sub.endswith((".js", ".css")):
                        shutil.copyfile(os.path.join(full, sub), os.path.join(self.web, name, sub))
        self.bridge = os.path.join(self.web, "app", "spatial-bridge")
        os.makedirs(self.bridge)
        for name, body in (("atribridge.exe", b"the program"), ("latest.json", b'{"version": "1.2.3"}'),
                           ("notes.txt", b"private")):
            with open(os.path.join(self.bridge, name), "wb") as fh:
                fh.write(body)

    @staticmethod
    def asked_for(folder):
        """Every name the module's files list in NAMES or ask core for."""
        out = set()
        for name in os.listdir(folder):
            if not name.endswith(".py"):
                continue
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "NAMES" for t in node.targets):
                    out |= set(ast.literal_eval(node.value))
                elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "need"
                      and node.args and isinstance(node.args[0], ast.Constant)):
                    out.add(node.args[0].value)
        return out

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
                        if isinstance(n, ast.Name):
                            self.load_deep(n.id)
        self.resolve(lambda: exec(compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec"), self.ns))
        self.host = self.ns["MODULES"]
        self.host.cache_s = 0
        self.host.log = lambda text: "[Warning]" in text and say("     " + text)

    # ---- names of server.py, on demand
    def load(self, name):
        node = IMPORTS.get(name) or DEFS[name]
        code = compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec")
        faked = dict(self.ns) if name in IMPORTS else {}
        self.resolve(lambda: exec(code, self.ns))
        self.ns.update(faked)           # "from flask import a, b" must not put back what stands in for b
        sys.path[:] = SEARCH            # some files put their own folder first: the staged copies would lose

    def load_deep(self, name):
        """Load a name and everything its code mentions: a thread, or a route that catches its own exceptions, would
        hide a name that is missing."""
        todo = [name]
        while todo:
            name = todo.pop()
            if name in self.ns or (name not in DEFS and name not in IMPORTS):
                continue
            self.load(name)
            if name in DEFS:
                todo += names_used(DEFS[name])

    def resolve(self, thunk):
        for _ in range(400):
            try:
                return thunk()
            except NameError as exc:
                missing = getattr(exc, "name", None) or str(exc).split("'")[1]
                if missing in self.ns or (missing not in DEFS and missing not in IMPORTS):
                    raise
                self.load_deep(missing)
        raise RuntimeError("names did not resolve")

    # ---- the site's own Python, wherever it lives
    def lib(self, name):
        """One of the music_*.py files: the module's copy when there is one."""
        return sys.modules.get(PACKAGE + "." + name) or importlib.import_module(name)

    def state(self, name):
        """A top-level value of the site's code: in server.py, or in whichever file of the module defines it."""
        if MODE == "server.py":
            return self.ns[name]
        for key, mod in sorted(sys.modules.items()):
            if key.split(".")[0] == PACKAGE and name in vars(mod):
                return vars(mod)[name]
        raise KeyError(name)

    def quieten(self):
        """The heavy work stays out: measuring, listening, building levels. The catalogue itself is the real one."""
        library, merge, beat = self.lib("music_library"), self.lib("song_merge"), self.lib("beatsaber_levels")
        build = getattr(library.build, "real", library.build)

        def gated(*args, **kwargs):
            self.may_build.wait(60)
            return build(*args, **kwargs)
        gated.real = build
        library.build = gated
        self.lib("music_loudness").Measurer.want = lambda *_a, **_k: 0
        self.lib("music_tempo").available = lambda: False

        def note(kind, answer):
            def run(*args, **_kwargs):
                plan, songs = (args[0], args[1]) if kind == "plan" else (None, args[0])
                self.merges.append({"kind": kind, "plan": plan, "songs": [s["title"] for s in songs]})
                return dict(answer, pairs=list(self.pairs)) if kind == "listen" else dict(answer)
            return run
        merge.run = note("listen", {"candidates": 0, "listened": 0, "same": 0, "merged": 0, "failed": 0,
                                    "batch": None, "stopped": None})
        merge.run_plan = note("plan", {"merged": 0, "skipped": 0, "failed": 0, "batch": None, "entries": []})

        def level(builder, full, title, artist):
            path = os.path.join(builder.cache_dir, hashlib.sha1(full.encode()).hexdigest() + ".zip")
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("song.txt", title)
            return path, "abcdef0123"
        beat.available, beat.Builder.level = (lambda: True), level

    # ---- requests
    @staticmethod
    def crashed(error):
        cause = getattr(error, "original_exception", None) or error
        where = traceback.extract_tb(cause.__traceback__)[-1]
        return "crashed: %s: %s, in %s line %s" % (type(cause).__name__, cause, where.name, where.lineno), 500

    def raw(self, method, url, body=None, user="ann", host=None):
        headers = {"Remote-User": user} if user else {}
        if host:
            headers["Host"] = host
        return self.app.test_client().open(url, method=method, json=body, headers=headers)

    def saved_config(self):
        with open(os.path.join(self.base, "config.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def call(self, method, url, body=None, user="ann"):
        """(status, JSON) of one request."""
        resp = self.raw(method, url, body, user)
        return resp.status_code, resp.get_json(silent=True)

    # ---- the library
    def full(self, root, path):
        return os.path.join({"downloads": self.downloads, "second": self.second}[root], *path.split("/"))

    def fill(self):
        make_song(self.full("downloads", FIRST), "First Light", "Anna", VID_FIRST)
        for root, path in (("downloads", FIRST_LIST), ("second", FIRST_SECOND)):
            os.makedirs(os.path.dirname(self.full(root, path)), exist_ok=True)
            os.link(self.full("downloads", FIRST), self.full(root, path))
        for n, (root, path, title, artist, vid) in enumerate((
                ("downloads", SECOND, "Second Wind", "Ben", None), ("downloads", THIRD, "Third Rail", "Ben", None),
                ("downloads", FOURTH, "Fourth Wall", "Cleo", VID_FOURTH),
                ("downloads", FIFTH, "Fifth Season", "Cleo", None), ("second", SECRET, "Secret Song", "Dora", None),
                ("downloads", TRASHED, "Old Song", "Eve", None))):
            make_song(self.full(root, path), title, artist, vid, 300 + 50 * n)
        self.walk()

    def walk(self):
        """A new path index, as the server has one after files changed: (root, path, is a folder)."""
        out = []
        for root in self.roots:
            for folder, _dirs, files in os.walk(root["path"]):
                out += [(root["id"], os.path.relpath(os.path.join(folder, f), root["path"]).replace(os.sep, "/"), False)
                        for f in sorted(files)]
        self.index = out

    def settle(self):
        """Waits until no catalogue build and no merge round runs; the library as ann sees it."""
        def ready():
            status, view = self.call("GET", "/api/music/library")
            if status not in (200, 202) or (view or {}).get("error"):
                raise RuntimeError("the catalogue was not built: %s %s %s" % (status, view, self.printed[-3:]))
            return status == 200 and not view["building"] and not self.rounds() and view
        return until(ready, "the catalogue")

    @staticmethod
    def rounds():
        return [t for t in threading.enumerate() if t.name == "song-merge"]

    def rebuild(self):
        """The next catalogue, as after a download: the index is new and the last build is long ago."""
        self.walk()
        self.state("_music")["last_start"] = 0.0
        return self.settle()

    def titles(self, user="ann"):
        view = self.call("GET", "/api/music/library", user=user)[1]
        at = view["fields"].index("title")
        return sorted(row[at] for row in view["songs"])

    def snapshot(self):
        """Every file of this server and its libraries, with its content."""
        out = {}
        for top in (self.base, self.downloads, self.second, self.trash.folder):
            for folder, _dirs, files in os.walk(top):
                for name in files:
                    path = os.path.join(folder, name)
                    try:
                        with open(path, "rb") as fh:
                            out[os.path.relpath(path, self.dir)] = hashlib.sha1(fh.read()).hexdigest()
                    except OSError:
                        out[os.path.relpath(path, self.dir)] = "unreadable"
        return out

    def state_file(self, name):
        with open(os.path.join(self.base, name), encoding="utf-8") as fh:
            return json.load(fh)


def ref(path, root="downloads"):
    return "p:%s:%s" % (root, path)


def changed(before, after):
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


# ---------------------------------------------------------------- 1. the routes there are
def route_checks(w):
    have = {}
    for rule in w.app.url_map.iter_rules():
        if FAMILY.search(rule.rule):
            have.setdefault(rule.rule, set()).update(rule.methods - {"HEAD", "OPTIONS"})
    if MODE == "server.py":             # the app has only what was loaded; the file may hold more
        for rule in SERVER_ROUTES:
            if FAMILY.search(rule):
                have.setdefault(rule, set())
    for rule in OF_DOWNLOADS:
        have.pop(rule, None)
    want = {rule: set(methods) for rule, methods in ROUTES.items()}
    check("the site has exactly the routes whose access rule is written down here", have == want,
          {k: (have.get(k), want.get(k)) for k in set(have) | set(want) if have.get(k) != want.get(k)})


# ---------------------------------------------------------------- 2. who may use them
def requests_of_all(w, token):
    """(who, method, url, body): one request for each route and method that would do something if it were let in."""
    song = {"root": "downloads", "path": SECOND}
    q = "?root=downloads&path=" + SECOND.replace(" ", "%20")
    at = {
        ("GET", "/api/music/library"): ("/api/music/library", None),
        ("POST", "/api/music/share"): ("/api/music/share", {"refs": [ref(SECOND)]}),
        ("GET", "/api/music/cover"): ("/api/music/cover" + q, None),
        ("POST", "/api/music/playlists"): ("/api/music/playlists", {"name": "Mine", "songs": [ref(SECOND)]}),
        ("PATCH", "/api/music/playlists/<pid>"): ("/api/music/playlists/" + w.playlist, {"name": "Taken over"}),
        ("DELETE", "/api/music/playlists/<pid>"): ("/api/music/playlists/" + w.playlist, None),
        ("POST", "/api/music/played"): ("/api/music/played", {"ref": ref(SECOND), "src": "user"}),
        ("GET", "/api/music/listened"): ("/api/music/listened", None),
        ("POST", "/api/music/listened"): ("/api/music/listened", {"items": [{"ref": ref(SECOND), "s": 5}]}),
        ("GET", "/api/music/history"): ("/api/music/history", None),
        ("GET", "/api/music/radio"): ("/api/music/radio?id=song:" + ref(SECOND).replace(" ", "%20"), None),
        ("PUT", "/api/music/settings"): ("/api/music/settings", {"autoplay": False}),
        ("POST", "/api/music/beatsaber"): ("/api/music/beatsaber", {"refs": [ref(SECOND)]}),
        ("GET", "/api/music/beatsaber/<job_id>"): ("/api/music/beatsaber/" + w.job, None),
        ("GET", "/api/music/beatsaber/<job_id>/download"): ("/api/music/beatsaber/%s/download" % w.job, None),
        ("GET", "/api/music/covers"): ("/api/music/covers", None),
        ("POST", "/api/music/covers/scan"): ("/api/music/covers/scan", {}),
        ("POST", "/api/music/covers/song"): ("/api/music/covers/song", song),
        ("POST", "/api/music/song/copies"): ("/api/music/song/copies", song),
        ("POST", "/api/music/song/delete"): ("/api/music/song/delete", dict(song, copies=["downloads:" + SECOND])),
        ("GET", "/api/music/merge-proposals"): ("/api/music/merge-proposals", None),
        ("POST", "/api/music/merge-proposals/decide"): ("/api/music/merge-proposals/decide",
                                                        {"id": w.proposal, "action": "merge"}),
        ("GET", "/api/media/genre-map"): ("/api/media/genre-map", None),
        ("GET", "/app/atribridge.exe"): ("/app/atribridge.exe", None),
        ("GET", "/api/public/spatial-bridge/<name>"): ("/api/public/spatial-bridge/latest.json", None),
        ("GET", "/api/public/share/<token>/music"): ("/api/public/share/%s/music" % token, None),
        ("GET", "/api/public/share/<token>/music/cover"): (
            "/api/public/share/%s/music/cover?root=downloads&path=%s" % (token, THIRD.replace(" ", "%20")), None),
    }
    out = [(who,) + (method,) + at.pop((method, rule)) for rule, methods in ROUTES.items()
           for method, who in methods.items()]
    if at:
        raise RuntimeError("requests without a rule: %s" % list(at))
    return out


def access_checks(w, token):
    # The public ones first: they may fill the cover cache.
    everything = sorted(requests_of_all(w, token), key=lambda row: row[0] != "public")
    before = None
    for who, method, url, body in everything:
        if who != "public" and before is None:
            before = w.snapshot()
        what = "%s %s" % (method, url.split("?")[0].replace(token, "<token>").replace(w.job, "<job>")
                          .replace(w.playlist, "<playlist>"))
        resp = w.raw(method, url, body, user=None)
        if who == "public":
            check("signed out: %s answers" % what, resp.status_code not in (301, 302, 401, 403), resp.status_code)
        elif url.startswith("/app/"):
            check("signed out: %s goes to the login" % what,
                  resp.status_code == 302 and resp.headers["Location"].startswith(AUTH + "/?rd="), resp.status_code)
        else:
            check("signed out: %s is 401" % what, resp.status_code == 401
                  and resp.get_json(silent=True) == {"error": "Unauthorized"}, (resp.status_code, resp.data[:200]))
    for who, method, url, body in everything:
        if who == "admin":
            resp = w.raw(method, url, body, user="gus")
            check("a guest: %s %s is 403" % (method, url), resp.status_code == 403
                  and resp.get_json(silent=True) == {"error": "Forbidden"}, (resp.status_code, resp.data[:200]))
    after = w.snapshot()
    check("... and not one of these refused requests changed a file, the trash or a proposal",
          before == after and not w.trash.calls and not w.rounds(), (changed(before, after), w.trash.calls))
    # Let in: the answer is about the request, not about who asks. gus does it for himself, so nothing of ann's goes.
    for who, method, url, body in everything:
        if who == "user" and w.playlist not in url and w.job not in url:
            resp = w.raw(method, url, body, user="gus")
            check("a guest: %s %s is let in" % (method, url.split("?")[0]),
                  resp.status_code not in (301, 302, 401, 403) and resp.status_code < 500,
                  (resp.status_code, resp.data[:200]))
    for method, url in (("GET", "/api/music/covers"), ("POST", "/api/music/covers/scan"),
                        ("GET", "/api/music/merge-proposals")):
        status, out = w.call(method, url, {} if method == "POST" else None)
        check("an admin: %s %s is let in" % (method, url), status == 200, (status, out))
    status, out = w.call("POST", "/api/music/covers/song", {"root": "downloads", "path": STORE + "No/Such.opus"})
    check("an admin: a cover asked for a song that is not there: 404", status == 404, (status, out))


def guest_library_checks(w):
    """A guest sees nothing of a library that is not marked for guests - through any of the routes."""
    check("a guest's library leaves the other library out",
          w.titles("gus") == ["Fifth Season", "First Light", "Fourth Wall", "Old Song", "Second Wind", "Third Rail"],
          w.titles("gus"))
    check("... and an admin's has it", "Secret Song" in w.titles("ann"), w.titles("ann"))
    page = w.raw("GET", "/api/music/library", user="gus").get_data(as_text=True)
    check("... with no name of it anywhere in the answer", "Secret" not in page and FIRST_SECOND not in page)
    status, view = w.call("GET", "/api/music/library", user="gus")
    check("... and says that a guest may not sync", view["can_sync"] is False
          and w.call("GET", "/api/music/library")[1]["can_sync"] is True)
    secret = {"refs": [ref(SECRET, "second")]}
    status, _ = w.call("GET", "/api/music/cover?root=second&path=" + SECRET.replace(" ", "%20"), user="gus")
    check("a guest: a cover from the hidden library is 403", status == 403, status)
    for what, url in (("a link to", "/api/music/share"), ("a Beat Saber level of", "/api/music/beatsaber")):
        status, out = w.call("POST", url, secret, user="gus")
        check("a guest: %s a hidden song: 404" % what, status == 404, (status, out))
    status, out = w.call("POST", "/api/music/listened",
                         {"items": [{"ref": ref(SECRET, "second"), "s": 5}, {"root": "second", "path": SECRET, "s": 5}]},
                         user="gus")
    check("a guest: time on a hidden song is not counted", (status, out) == (200, {"counted": [False, False]}), out)


def own_things_checks(w):
    """What belongs to one account is not another account's."""
    status, _ = w.call("PATCH", "/api/music/playlists/" + w.playlist, {"name": "Taken over"}, user="gus")
    gone, _ = w.call("DELETE", "/api/music/playlists/" + w.playlist, user="gus")
    mine = {p["title"] for p in w.call("GET", "/api/music/library")[1]["mine"]}
    check("somebody else's playlist cannot be renamed or deleted", (status, gone) == (404, 404) and "Ann's" in mine,
          (status, gone, mine))
    theirs = {p["title"] for p in w.call("GET", "/api/music/library", user="gil")[1]["mine"]}
    check("... and is not in their library", "Ann's" not in theirs, theirs)
    w.call("POST", "/api/music/played", {"ref": ref(THIRD), "src": "user"}, user="ann")
    theirs = w.raw("GET", "/api/music/history", user="gil").get_data(as_text=True)
    mine = w.raw("GET", "/api/music/history").get_data(as_text=True)
    check("the history shows one's own plays only", "Third Rail" in mine and "Third Rail" not in theirs, theirs)
    job = "/api/music/beatsaber/" + w.job
    done = until(lambda: (lambda j: j["state"] != "running" and j)(w.call("GET", job)[1]), "the Beat Saber job")
    check("a Beat Saber job is its owner's", done["state"] == "done" and w.raw("GET", job + "/download").status_code == 200,
          done)
    check("... and 404 for everybody else, its file too", (w.call("GET", job, user="gus")[0],
          w.call("GET", job + "/download", user="gus")[0]) == (404, 404))


def bridge_checks(w):
    got = w.app.test_client().get("/app/atribridge.exe", headers={
        "Remote-User": "gus", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "media.example.org"})
    check("the companion app downloads under a name with its version and this server's address",
          got.data == b"the program" and "atribridge-1.2.3@media.example.org.exe" in got.headers["Content-Disposition"],
          got.headers)
    names = [w.raw("GET", "/api/public/spatial-bridge/" + n, user=None) for n in ("latest.json", "atribridge.exe",
                                                                                  "notes.txt", "..%2fatribridge.exe")]
    check("without a login exactly its two update files are served",
          [r.status_code for r in names[:3]] == [200, 200, 404] and names[3].status_code != 200
          and names[1].data == b"the program",
          [r.status_code for r in names])


# ---------------------------------------------------------------- 3. the pages
def files_of(html):
    return re.findall(r'<(?:script|link)\b[^>]*?\b(?:src|href)="(/[^"]+\.(?:js|css)[^"]*)"', html)


def page_checks(w):
    for page, script in (("/music.html", "music.js"), ("/genres.html", "genres.js")):
        got = {u: w.raw("GET", page, user=u) for u in ("ann", "gus")}
        html = got["gus"].get_data(as_text=True)
        check("%s opens for an admin and for a guest" % page,
              [r.status_code for r in got.values()] == [200, 200] and "/" + script in html,
              [r.status_code for r in got.values()])
        bad = [u for u in files_of(html) if w.raw("GET", u, user="gus").status_code != 200]
        check("... and a guest gets every script and style it names", len(files_of(html)) >= 3 and not bad, bad)
        check("... with no module mark left in it", "<!--modules:" not in html)
        out = w.raw("GET", page, user=None)
        check("... signed out it goes to the login", out.status_code == 302 and out.headers["Location"].startswith(AUTH),
              out.status_code)
    got = [w.raw("GET", "/merges.html", user=u) for u in ("ann", "gus", None)]
    check("/merges.html opens for an admin", got[0].status_code == 200
          and "/api/music/merge-proposals" in got[0].get_data(as_text=True), got[0].status_code)
    check("... sends a guest to the media page", got[1].status_code == 302
          and got[1].headers["Location"].endswith("/media.html"), got[1].headers)
    check("... and signed out to the login", got[2].status_code == 302 and got[2].headers["Location"].startswith(AUTH),
          got[2].status_code)
    front = {h: w.raw("GET", "/", user="ann", host=h).get_data(as_text=True)
             for h in ("music.example.org", "MUSIC.example.org:8080", "media.example.org", "notmusic.example.org")}
    check("the front page of a music.* host is the music page", "/music.js" in front["music.example.org"]
          and "/music.js" in front["MUSIC.example.org:8080"])
    check("... of any other host it is not", "/music.js" not in front["media.example.org"]
          and "/music.js" not in front["notmusic.example.org"])
    check("... a guest gets it as well, and signed out the login",
          "/music.js" in w.raw("GET", "/", user="gus", host="music.example.org").get_data(as_text=True)
          and w.raw("GET", "/", user=None, host="music.example.org").status_code == 302)
    html = w.raw("GET", "/media.html").get_data(as_text=True)
    check("the media page links to the music page and the genre map",
          'href="%s"' % ("/music" if MODE == "module" else "/music.html") in html and 'href="/genres.html"' in html)


def save_addresses(w, lines):
    """What the settings page does; the status and the answer."""
    return w.call("PUT", "/api/settings", {"values": {"music_site.addresses": lines}})


def address_checks(w):
    """Where the page answers is a setting (Settings > Music); /music is there whatever it says. That any other kind of
    entry is refused, and how links between the sites are made, is module_host_check.py's and watch_check.py's."""
    old, own, main = "music.example.org", "songs.other.test", "media.example.org"

    def is_music(host, path="/", user="ann"):
        return b"/music.js" in w.raw("GET", path, user=user, host=host).get_data()

    def media_link(host):
        html = w.raw("GET", "/media.html", host=host).get_data(as_text=True)
        return re.search(r'<a [^>]*href="([^"]*)" data-site="music"', html).group(1)
    got = w.raw("GET", "/api/settings").get_json()
    section = next((s for s in got["schema"] if s["id"] == "music"), None)
    check("Settings has a Music section with the addresses, music.* by default", section is not None
          and [f["key"] for f in section["fields"]] == ["music_site.addresses", "song_merge.enabled"]
          and got["values"]["music_site.addresses"] == ["music.*"] and got["values"]["song_merge.enabled"] is True, section)
    ids = [s["id"] for s in got["schema"]]
    check("... after the downloads', and the song covers' where it always was, after the trimmed videos'",
          ids[ids.index("downloads") + 1] == "music" and ids[ids.index("video_trim") + 1] == "song_covers", ids)
    check("/music is the page on every host", all(is_music(h, "/music") for h in (old, own, main)) and is_music(main, "/music", "gus"))
    out = w.raw("GET", "/music?party=x", user=None)
    check("... signed out it goes to the login and comes back with its query", out.status_code == 302
          and out.headers["Location"].endswith(urllib.parse.quote("/music?party=x", safe="")), out.headers.get("Location"))
    out = w.raw("GET", "/music/?party=x")
    check("... /music/ leads to it", out.status_code == 302 and out.headers["Location"].endswith("/music?party=x"), out.headers)
    check("the library links to /music while the page has no address of its own", media_link(main) == "/music", media_link(main))

    status, out = save_addresses(w, ["music.*", "https://" + own])
    check("an address on another domain: its front page is the music page", status == 200 and is_music(own) and is_music(own, user="gus"), out)
    check("... music.* stays, the main address keeps its own front page", is_music(old) and not is_music(main))
    check("... the library links to it in full", media_link(main) == "https://" + own + "/", media_link(main))
    page = w.raw("GET", "/", host=own).get_data(as_text=True)
    check("... and the page leads back to the main address", 'href="%s/media.html" data-site="main"' % SITE in page)
    check("... the page's own requests and pages work there", w.raw("GET", "/api/music/library", host=own).status_code == 200
          and w.raw("GET", "/genres.html", host=own).status_code == 200)

    status, out = save_addresses(w, ["https://" + own])
    check("music.* can be deleted, at once", status == 200 and not is_music(old) and is_music(own), out)
    status, out = save_addresses(w, [])
    check("... and the last address too", status == 200 and not is_music(old) and not is_music(own)
          and w.raw("GET", "/", host=old).get_data() == w.raw("GET", "/", host=main).get_data(), out)
    check("... /music and /music.html still open the site, for a guest too",
          all(is_music(h, p, u) for h in (main, old) for p in ("/music", "/music.html") for u in ("ann", "gus")))
    check("... Settings shows the empty list, not the default",
          w.raw("GET", "/api/settings").get_json()["values"]["music_site.addresses"] == [])
    again = World("restarted", with_music=True, config=w.saved_config())
    check("... it stays deleted after a restart", again.ns["CONFIG"]["music_site"]["addresses"] == []
          and b"/music.js" not in again.raw("GET", "/", host=old).get_data()
          and b"/music.js" in again.raw("GET", "/music", host=old).get_data(), again.ns["CONFIG"].get("music_site"))
    removed = World("removed", with_music=False, config=w.saved_config())
    status, out = removed.call("PUT", "/api/settings", {"values": {"trash_purge_days": 31}})
    kept = removed.saved_config()
    check("... and while the module is away, whatever else is saved", status == 200 and kept["trash_purge_days"] == 31
          and kept["music_site"] == {"addresses": []} and kept["song_covers"] == w.saved_config()["song_covers"], (status, out))
    back = World("back", with_music=True, config=kept)
    check("... so it is still deleted when the module comes back", back.ns["CONFIG"]["music_site"]["addresses"] == [])
    status, out = save_addresses(w, ["music.*"])
    check("music.* can be entered again", status == 200 and is_music(old) and not is_music(own), out)


def names_checks():
    """Every file of the server part uses only names it has: a name lost in a move shows up only when its line runs."""
    folder = next(os.path.join(p, "modules", "music", "server") for p in PLACES if os.path.isdir(os.path.join(p, "modules", "music", "server")))
    tool = next((p for p in (os.path.join(q, "tools", "module_names.py") for q in PLACES) if os.path.isfile(p)), None)
    if tool is None:
        say("     tools/module_names.py is not here: the names were not looked at")
        return
    out = subprocess.run([sys.executable, tool] + [os.path.join(folder, n) for n in sorted(os.listdir(folder)) if n.endswith(".py")],
                         capture_output=True, text=True)
    check("no file of the server part uses a name it does not have", out.returncode == 0,
          [l.strip() for l in (out.stdout + out.stderr).splitlines() if "not defined" in l or "Error" in l])


# ---------------------------------------------------------------- 4. a shared music link
def share_checks(w, token):
    status, out = w.call("GET", "/api/public/share/%s/music" % token, user=None)
    check("a music link lists its songs in the order they were shared", status == 200
          and [s["path"] for s in out["songs"]] == [THIRD, FIRST] and out["title"] == "For you", out)
    song = w.raw("GET", out["songs"][0]["url"], user=None)
    with open(w.full("downloads", THIRD), "rb") as fh:
        check("... and plays them without a login", song.status_code == 200 and song.data == fh.read(), song.status_code)
    cover = "/api/public/share/%s/music/cover?root=%s&path=%s"
    check("... a cover only of a song it holds",
          w.raw("GET", cover % (token, "downloads", SECOND.replace(" ", "%20")), user=None).status_code == 403
          and w.raw("GET", cover % (token, "second", SECRET.replace(" ", "%20")), user=None).status_code == 403)
    page = w.raw("GET", "/share/" + token, user=None)
    html = page.get_data(as_text=True)
    check("/share/<token> of a music link is the music viewer", page.status_code == 200 and "/music_share.js" in html,
          page.status_code)
    check("... with a preview that names it", 'property="og:title"' in html and "For you" in html)
    bad = [u for u in files_of(html) if w.raw("GET", u, user=None).status_code != 200]
    check("... and every script and style it names comes without a login", len(files_of(html)) >= 3 and not bad, bad)
    # What the general share page would be given: the way these links stay open on a server without the music site.
    general_page_checks(w, token)
    shares = w.state_file("shares.json")
    other = dict(shares[-1], id="plain-pool-token", view=None)
    old = dict(shares[-1], id="expired-token", expires_at=time.time() - 60)
    with open(os.path.join(w.base, "shares.json"), "w", encoding="utf-8") as fh:
        json.dump(shares + [other, old], fh)
    got = [w.call("GET", "/api/public/share/%s/music" % t, user=None)[0]
           for t in ("no-such-token", "plain-pool-token", "expired-token")]
    check("no such link: 404; a link that is not music: 404; one that ran out: 410", got == [404, 404, 410], got)
    html = w.raw("GET", "/share/plain-pool-token", user=None).get_data(as_text=True)
    check("... and the page of a link that is not music is the general one",
          "/public_share.js" in html and "/music_share.js" not in html)


def general_page_checks(w, token):
    status, out = w.call("GET", "/api/public/share/" + token, user=None)
    items = (out or {}).get("items") or []
    check("the general share page is given the same songs, as audio files that open without a login",
          status == 200 and out["kind"] == "pool" and [i["path"] for i in items] == [THIRD, FIRST]
          and all(i["type"] == "audio" and w.raw("GET", i["url"], user=None).status_code == 200 for i in items),
          (status, out))


# ---------------------------------------------------------------- 5. every copy of a song
def copies_checks(w):
    copies = "/api/music/song/copies"
    names = [("downloads", FIRST), ("downloads", FIRST_LIST), ("second", FIRST_SECOND)]
    for what, body in (("its first name", {"root": "downloads", "path": FIRST}),
                       ("its name in a playlist folder", {"root": "downloads", "path": FIRST_LIST}),
                       ("its name in another library", {"root": "second", "path": FIRST_SECOND}),
                       ("a path with slashes around it, no library named", {"path": "/%s/" % FIRST}),
                       ("a path with backslashes", {"path": FIRST.replace("/", "\\")})):
        status, out = w.call("POST", copies, body)
        check("the copies of a song, asked by %s: all three" % what, status == 200
              and sorted((c["root"], c["path"]) for c in out["copies"]) == sorted(names)
              and (out["nlink"], out["unlisted"]) == (3, 0), out)
    check("... each with its library's name and nothing about where it is on the disk",
          {c["root"]: c["root_name"] for c in out["copies"]} == {"downloads": "Downloads", "second": "Second"}
          and all(set(c) == {"root", "root_name", "path"} for c in out["copies"]), out)
    status, out = w.call("POST", copies, {"root": "downloads", "path": SECOND})
    check("a song with one name has one copy", status == 200 and [c["path"] for c in out["copies"]] == [SECOND], out)

    extra = os.path.join(w.dir, "somewhere else.opus")
    os.link(w.full("downloads", FIRST), extra)
    status, out = w.call("POST", copies, {"path": FIRST})
    check("a link outside the libraries is counted as one the page cannot list",
          (len(out["copies"]), out["nlink"], out["unlisted"]) == (3, 4, 1), out)
    os.remove(extra)

    # Since the catalogue was built one name became another file: it is not this song any more.
    aside = w.full("downloads", FIRST_LIST) + ".aside"
    os.replace(w.full("downloads", FIRST_LIST), aside)
    shutil.copyfile(w.full("downloads", THIRD), w.full("downloads", FIRST_LIST))
    status, out = w.call("POST", copies, {"path": FIRST})
    check("a name that is another file by now is left out",
          sorted(c["path"] for c in out["copies"]) == sorted([FIRST, FIRST_SECOND]), out)
    os.replace(aside, w.full("downloads", FIRST_LIST))

    for what, body in (("a path that is no song", {"path": STORE + "Anna/Nothing.opus"}), ("no path", {}),
                       ("a path out of the library", {"path": "../server/config.json"})):
        status, out = w.call("POST", copies, body)
        check("%s: 404" % what, status == 404 and out == {"error": "No such song"}, (status, out))
    full = w.full("downloads", SECOND)
    os.replace(full, full + ".away")
    status, out = w.call("POST", copies, {"path": SECOND})
    check("a song whose file is gone: 404, said as such", status == 404 and "gone" in out["error"], (status, out))
    os.replace(full + ".away", full)


def delete_checks(w):
    delete = "/api/music/song/delete"
    all_three = ["downloads:" + FIRST, "downloads:" + FIRST_LIST, "second:" + FIRST_SECOND]
    before = w.snapshot()
    for what, body, want in (
            ("without the list the dialog showed", {"path": FIRST}, 400),
            ("with an empty list", {"path": FIRST, "copies": []}, 400),
            ("with something that is no list", {"path": FIRST, "copies": all_three[0]}, 400),
            ("of a path that is no song", {"path": STORE + "Anna/Nothing.opus", "copies": ["downloads:x"]}, 404),
            ("when the dialog showed fewer copies than there are", {"path": FIRST, "copies": all_three[:2]}, 409),
            ("when it showed one that is not a copy", {"path": FIRST, "copies": all_three + ["downloads:" + THIRD]}, 409),
            ("of a file that lies in the trash", {"path": TRASHED, "copies": ["downloads:" + TRASHED]}, 403)):
        status, out = w.call("POST", delete, body)
        check("deleting %s: %d" % (what, want), status == want and out.get("error"), (status, out))
        if want == 409:
            check("... with the copies there are now", sorted("%s:%s" % (c["root"], c["path"]) for c in out["copies"])
                  == sorted(all_three), out)
    after = w.snapshot()
    check("... and nothing was deleted by any of them", before == after and not w.trash.calls, changed(before, after))

    # The catalogue is built again behind the answer; until that is done the song must be off the page already.
    w.may_build.clear()
    status, out = w.call("POST", delete, {"path": FIRST_LIST, "copies": list(reversed(all_three))})
    call = w.trash.calls[-1] if w.trash.calls else {}
    check("deleting a song moves every copy to the trash, in one batch, in the admin's name",
          status == 200 and len(w.trash.calls) == 1 and call["user"] == "ann"
          and sorted("%s:%s" % c for c in call["items"]) == sorted(all_three), (status, out, w.trash.calls))
    check("... banned from being downloaded again", call.get("mode") == "ban" and out["mode"] == "ban", (call, out))
    check("... and says what went", out["batch"] == "batch-1" and out["failed"] == [] and out["unlisted"] == 0
          and out["records"] == ["noted"]
          and sorted("%s:%s" % (d["root"], d["path"]) for d in out["deleted"]) == sorted(all_three), out)
    check("... every name is gone, and only those", changed(before, w.snapshot()) == sorted(
        [os.path.relpath(w.full(*c.split(":", 1)), w.dir) for c in all_three]
        + [os.path.join("trashed", "batch-1", str(n)) for n in range(3)]), changed(before, w.snapshot()))
    view = w.call("GET", "/api/music/library")[1]
    check("... it is off the page at once, while the catalogue is still being built", view["building"]
          and "First Light" not in w.titles() and "First Light" not in w.titles("gus"), (view["building"], w.titles()))
    w.may_build.set()
    w.settle()
    check("... and stays off it", "First Light" not in w.titles() and "Second Wind" in w.titles(), w.titles())
    os.replace(os.path.join(w.trash.folder, "batch-1", "0"), w.full("downloads", FIRST))
    w.rebuild()
    check("... until it is restored from the trash", "First Light" in w.titles(), w.titles())

    status, out = w.call("POST", delete, {"path": SECOND, "copies": ["downloads:" + SECOND], "allow_redownload": True})
    check("with \"may be downloaded again\" the trash is told to release it",
          status == 200 and w.trash.calls[-1]["mode"] == "release" and out["mode"] == "release", (out, w.trash.calls[-1]))
    w.settle()
    w.trash.fail.add(("downloads", THIRD))
    status, out = w.call("POST", delete, {"path": THIRD, "copies": ["downloads:" + THIRD]})
    check("a file that could not be moved is reported and stays on the page", status == 200 and out["deleted"] == []
          and out["failed"] == [{"path": THIRD, "error": "in use"}] and "Third Rail" in w.titles(), (out, w.titles()))
    w.trash.fail.clear()
    w.settle()


# ---------------------------------------------------------------- 6. merge proposals
def pair(keep, drop, title, artist):
    """A pair the listening round judged one recording, as song_merge.run reports it."""
    return {"kind": "title", "keep": ("downloads", keep), "drop": ("downloads", drop), "keep_was": "Kept", "drop_was": "Dropped",
            "title": title, "artist": artist, "keep_quality": [128, 48000], "drop_quality": [96, 48000], "ber": 0.01,
            "tone": 0.2, "apart": 0, "keep_duration": 1.0, "drop_duration": 1.0, "internal": "not for the page"}


def proposal_checks(w):
    """Before anything is decided: what the round found is there to be looked at. Leaves two open."""
    proposals = "/api/music/merge-proposals"
    status, out = w.call("GET", proposals)
    check("without proposals the list is empty", (status, out) == (200, {"proposals": [], "declined": 0}), out)
    w.pairs = [pair(FOURTH, FIFTH, "Fourth & Fifth", "Cleo"), pair(SECOND, THIRD, "Second Third", "Ben")]
    w.rebuild()
    status, out = w.call("GET", proposals)
    rows = {r["title"]: r for r in out["proposals"]}
    check("what the listening round finds becomes a proposal", set(rows) == {"Fourth & Fifth", "Second Third"}
          and out["declined"] == 0, out)
    row = rows["Fourth & Fifth"]
    check("... with its two files, their quality and where to hear and see them", row["keep"] == ["downloads", FOURTH]
          and row["drop"] == ["downloads", FIFTH] and row["keep_quality"] == [128, 48000]
          and all(w.raw("GET", row[s + "_cover"]).status_code in (200, 404) for s in ("keep", "drop"))
          and row["keep_url"].startswith("/api/media/file?root=downloads&path=" + FOURTH[:13].replace("/", "%2F")), row)
    check("... and nothing else of the round's notes", "internal" not in row and re.fullmatch(r"[0-9a-f]{12}", row["id"]), row)
    ids = {r["id"] for r in rows.values()}
    w.pairs = [pair(FIFTH, FOURTH, "The other way round", "Cleo")]
    w.rebuild()
    status, out = w.call("GET", proposals)
    check("the same two songs found again, either way round, are not proposed twice",
          {r["id"] for r in out["proposals"]} == ids and len(out["proposals"]) == 2, out)
    w.proposal = row["id"]
    w.second_proposal = rows["Second Third"]["id"]


def decide_checks(w):
    proposals, decide = "/api/music/merge-proposals", "/api/music/merge-proposals/decide"
    plan_file = os.path.join(w.base, "song_merge_plan.json")
    before = w.snapshot()
    for what, body, want in (("no action", {"id": w.proposal}, 400), ("another action", {"id": w.proposal, "action": "drop"}, 400),
                             ("no such proposal", {"id": "0123456789ab", "action": "merge"}, 404),
                             ("no id", {"action": "decline"}, 404)):
        status, out = w.call("POST", decide, body)
        check("a decision with %s: %d" % (what, want), status == want and out.get("error"), (status, out))
    check("... changes nothing", before == w.snapshot(), changed(before, w.snapshot()))

    status, out = w.call("POST", decide, {"id": w.second_proposal, "action": "decline"})
    check("declining closes the proposal and starts no round", (status, out) == (200, {"ok": True, "round_started": False}),
          (status, out))
    status, out = w.call("GET", proposals)
    check("... it is counted, not listed, and no merge is planned", [r["id"] for r in out["proposals"]] == [w.proposal]
          and out["declined"] == 1 and not os.path.exists(plan_file), out)
    w.pairs = [pair(SECOND, THIRD, "Second Third", "Ben"), pair(FIRST, FIFTH, "First & Fifth", "Anna")]
    w.rebuild()
    status, out = w.call("GET", proposals)
    rows = {r["title"]: r["id"] for r in out["proposals"]}
    check("... and it is not proposed again by a later round, another pair is", set(rows) == {"Fourth & Fifth", "First & Fifth"}
          and out["declined"] == 1, out)
    w.pairs = []

    # A download runs: the decision is kept, the round waits.
    w.ns["active_tasks"]["t"] = {"status": "Running"}           # a server.py with the downloads in it
    feature = w.ns.get("module_feature")                        # one that asks modules/downloads
    w.ns["module_feature"] = lambda name: (lambda: True) if name == "downloads.busy" else feature(name)
    rounds = len(w.merges)
    status, out = w.call("POST", decide, {"id": rows["First & Fifth"], "action": "merge", "title": "First Fifth",
                                          "artist": "Anna & Cleo", "cover": "drop"})
    plan = w.state_file("song_merge_plan.json")
    check("approving while a download runs plans the merge and starts nothing",
          (status, out) == (200, {"ok": True, "round_started": False}) and len(w.merges) == rounds, (status, out))
    check("... the plan has the two files, the title and artist typed in, the cover picked and the video id",
          plan == {"entries": [{"keep": ["downloads", FIRST], "drops": [["downloads", FIFTH]], "title": "First Fifth",
                                "artist": "Anna & Cleo", "cover": ["downloads", FIFTH], "video_id": VID_FIRST}]}, plan)
    w.ns["active_tasks"].clear()
    w.ns["module_feature"] = feature
    status, _ = w.call("POST", decide, {"id": rows["First & Fifth"], "action": "merge"})
    check("... and it cannot be decided a second time", status == 404
          and len(w.state_file("song_merge_plan.json")["entries"]) == 1, status)

    # Regression test for a bug fixed on 2026-12-24: the route handed maybe_merge_songs() the pair (catalogue, building)
    # that music_catalog() returns. It answered "a round was started", and that round died on its first look at the songs.
    before = {p: v for p, v in w.snapshot().items() if p.endswith(".opus")}
    status, out = w.call("POST", decide, {"id": w.proposal, "action": "merge"})
    until(lambda: not w.rounds(), "the merge round")
    ran, error = w.merges[rounds:], w.state("_song_merge")["error"]
    check("approving with a catalogue there starts a round and says so", (status, out)
          == (200, {"ok": True, "round_started": True}), (status, out))
    check("... the round gets the catalogue and applies the plan at once", error is None
          and [r["kind"] for r in ran] == ["plan"] and "Fourth Wall" in ran[0]["songs"], (error, ran))
    entries = ran[0]["plan"]["entries"] if ran and ran[0]["plan"] else []
    check("... with the earlier approval and this one, which has the proposal's own title and no cover of its own",
          entries == plan["entries"] + [{"keep": ["downloads", FOURTH], "drops": [["downloads", FIFTH]], "title": "Fourth & Fifth",
                                         "artist": "Cleo", "cover": None, "video_id": VID_FOURTH}], entries)
    check("... once: the plan is set aside", not os.path.exists(plan_file) and os.path.exists(plan_file + ".done"))
    check("... and the route itself touches no song",
          before == {p: v for p, v in w.snapshot().items() if p.endswith(".opus")})
    w.pairs = [pair(SECOND, FOURTH, "Second & Fourth", "Ben")]
    w.rebuild()
    check("the build after that listens again", w.merges[-1]["kind"] == "listen", w.merges[-1])

    # Right after a start there is no catalogue yet: nothing to start a round over, but the approval must not be lost.
    if not w.call("GET", proposals)[1]["proposals"]:
        w.rebuild()                     # only when the plan was not applied above: go on, so that the rest is still said
    proposal = w.call("GET", proposals)[1]["proposals"][0]["id"]
    w.pairs, rounds = [], len(w.merges)
    w.may_build.clear()
    w.state("_music")["catalog"] = None
    status, out = w.call("POST", decide, {"id": proposal, "action": "merge"})
    waiting = w.state_file("song_merge_plan.json") if os.path.exists(plan_file) else None
    building = w.state("_music")["building"]
    check("approving with no catalogue yet says that no round was started", (status, out)
          == (200, {"ok": True, "round_started": False}) and len(w.merges) == rounds, (status, out))
    check("... the approval is in the plan", waiting and [(e["keep"], e["drops"]) for e in waiting["entries"]]
          == [(["downloads", SECOND], [["downloads", FOURTH]])], waiting)
    check("... and the catalogue is being built", building is True, building)
    w.may_build.set()
    w.settle()
    ran = w.merges[rounds:]
    check("... which applies the plan when it is done", [r["kind"] for r in ran] == ["plan"] and ran[0]["plan"] == waiting
          and "Fourth Wall" in ran[0]["songs"] and not os.path.exists(plan_file), ran)

    for text, what in (("{ not json", "a damaged list of proposals"), (None, "none at all")):
        path = os.path.join(w.base, "song_merge_proposals.json")
        if text is None:
            os.remove(path)
        else:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        status, out = w.call("GET", proposals)
        check("%s reads as empty" % what, (status, out) == (200, {"proposals": [], "declined": 0}), out)


# ---------------------------------------------------------------- 7. a server without the module
def absent_checks(before):
    w = World("without", with_music=False)
    for root, path in (("downloads", FIRST), ("downloads", THIRD)):
        make_song(w.full(root, path), "Song", "Artist")
    token = "old-music-link"
    with open(os.path.join(w.base, "shares.json"), "w", encoding="utf-8") as fh:
        json.dump([dict(before, id=token)], fh)
    for rule, methods in ROUTES.items():
        url = re.sub(r"<[^>]+>", "x", rule.replace("<token>", token))
        for method in methods:
            got = w.raw(method, url, None if method == "GET" else {}).status_code
            # 405: only the catch-all page route knows the address, and it takes no other method
            check("without the module: %s %s is not there" % (method, rule), got == 404 or (got == 405 and method != "GET"), got)
    for page in ("/music", "/music.html", "/genres.html", "/merges.html"):
        got = [w.raw("GET", page, user=u) for u in ("ann", "gus")]
        check("... %s is gone, a guest is sent to the media page" % page, got[0].status_code == 404
              and got[1].status_code == 302, [r.status_code for r in got])
    html = w.raw("GET", "/media.html").get_data(as_text=True)
    check("... and nothing on the media page links to it", '"/music"' not in html
          and "/music.html" not in html and "/genres.html" not in html and "data-site=\"music\"" not in html)
    check("... the music.* host has the normal front page",
          w.raw("GET", "/", host="music.example.org").data == w.raw("GET", "/", host="media.example.org").data)
    page = w.raw("GET", "/share/" + token, user=None)
    html = page.get_data(as_text=True)
    check("... an old music link opens the general share page", page.status_code == 200 and "/public_share.js" in html
          and 'property="og:title"' in html, page.status_code)
    general_page_checks(w, token)


def origin_checks():
    """What was tested is what is staged: a file the stage has must not have come from another folder."""
    stage = PLACES[0]
    wrong = [m.__name__ for m in list(sys.modules.values()) if getattr(m, "__file__", None)
             and "." not in m.__name__ and m.__name__ != "__main__"
             and os.path.isfile(os.path.join(stage, m.__name__ + ".py"))
             and os.path.realpath(os.path.dirname(m.__file__)) != os.path.realpath(stage)]
    check("every file of the server came from the staged folder where it has one", not wrong, wrong)


def contract_checks():
    """What the fakes stand for is still what the staged files have."""
    trash = DEFS.get("trash_resolved")
    returns = [ast.unparse(n.value) for n in ast.walk(trash) if isinstance(n, ast.Return)] if trash else []
    check("server.py's trash_resolved still takes and returns what the delete expects", trash is not None
          and [a.arg for a in trash.args.args] == ["resolved", "mode", "user", "reason"]
          and returns == ["(batch, deleted, notes, failed)"], returns)


REAL_PRINT = builtins.print
try:
    say("     the music site is in: " + MODE)
    builtins.print = lambda *a, **k: None if k.get("file") is None else REAL_PRINT(*a, **k)     # the workers' own lines
    contract_checks()
    world = World("with", with_music=True)
    route_checks(world)
    world.fill()
    first, body = world.call("POST", "/api/music/song/copies", {"path": FIRST})
    check("before the first catalogue is built the copies are not known: 404, said as such",
          first == 404 and "still being built" in body["error"], (first, body))
    world.settle()
    proposal_checks(world)
    world.playlist = world.call("POST", "/api/music/playlists", {"name": "Ann's", "songs": [ref(FIRST)]})[1]["id"]
    world.job = world.call("POST", "/api/music/beatsaber", {"refs": [ref(FIRST), ref(THIRD)]})[1]["job"]
    until(lambda: world.call("GET", "/api/music/beatsaber/" + world.job)[1]["state"] != "running", "the job")
    link = world.call("POST", "/api/music/share", {"refs": [ref(THIRD), ref(FIRST), ref(THIRD)], "label": "For you"})[1]
    TOKEN = link["id"]
    the_share = world.state_file("shares.json")[-1]
    access_checks(world, TOKEN)
    guest_library_checks(world)
    own_things_checks(world)
    bridge_checks(world)
    page_checks(world)
    share_checks(world, TOKEN)
    copies_checks(world)
    if MODE == "module":
        names_checks()
    decide_checks(world)
    delete_checks(world)
    if MODE == "module":
        address_checks(world)           # makes more servers, so nothing after it may reach into the module of this one
        absent_checks(the_share)
    origin_checks()
    check("no request left the machine", not OUTSIDE, OUTSIDE)
except Exception:
    traceback.print_exc(file=sys.stdout)
    FAILS.append("exception")
    say("FAIL exception")
finally:
    builtins.print = REAL_PRINT
    for db in DATABASES:
        try:
            db.close()
        except sqlite3.Error:
            pass
    gc.collect()                        # the files of answers that were not read to their end
    shutil.rmtree(TMP, ignore_errors=True)

say("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
sys.stdout.flush()
os._exit(1 if FAILS else 0)         # idle worker threads of the site must not hold the exit
