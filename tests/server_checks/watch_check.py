"""Harness: the watch site (movies and series) - its 18 routes, who may use them, the catalogue and when it is built
again, corrections, progress, intro and outro detection, TMDb metadata and artwork, its page and its host name.

    python tests/server_checks/watch_check.py <staged server.py>

Written to prove a move: the same assertions run on either form of the feature, and it says which one it found.

  server.py   the routes are still in the staged server.py: they are taken out of its AST, with watch_library.py,
              watch_metadata.py and watch_skip.py from next to it.
  module      they are not: modules/watch (next to the staged file, else in $LIVE_DIR, else in the repo this file is
              in) is installed by module_manager into a temp folder and loaded by module_host, through the staged
              server.py's own MODULES line, so a name it does not export is found here. The feature must then also be
              gone from a server without the module.

Everything is driven over HTTP on a Flask app of the check's own. Real: the routes, require_admin, root visibility,
path resolving, serve_static, what a safe restart waits for, the three watch files with their threads, and video files
(a few bytes each) in a temp folder. Faked: who is signed in, the list of libraries, the path index, the `requests`
package (a small TMDb, its images and IMDb's ratings file), ffprobe and the sound of an episode, the GPU setting and
the upscaling pipeline, and the clock. No request leaves the machine: connecting raises and is a FAIL. Nothing is
written outside the temp folder. Needs flask, numpy and Pillow. Runs on Linux and Windows.
"""
import ast
import ctypes
import dis
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import types

sys.dont_write_bytecode = True      # no __pycache__ beside the staged files or the module's source

SERVER = os.path.abspath(sys.argv[1])
PLACES = [os.path.dirname(SERVER)]
if os.environ.get("LIVE_DIR"):
    PLACES.append(os.environ["LIVE_DIR"])
PLACES.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path[:0] = [p for i, p in enumerate(PLACES) if p not in PLACES[:i]]
os.environ.pop("WATCH_TMDB_FILE", None)         # a real key file must not be read, nor written

try:
    import fcntl  # noqa: F401
except ImportError:                 # not Linux: only file locks use it, and nothing checked here takes one
    sys.modules["fcntl"] = types.ModuleType("fcntl")

import numpy as np  # noqa: E402
from flask import Flask, Response, request, send_from_directory  # noqa: E402
from PIL import Image  # noqa: E402

import module_host  # noqa: E402
import module_manager as mm  # noqa: E402

TMP = os.path.realpath(tempfile.mkdtemp(prefix="watch_check_"))
SRC = open(SERVER, encoding="utf-8").read()
TREE = ast.parse(SRC)
FAILS = []

ANYONE, ADMIN = "signed in", "admin"
ROUTES = {                          # (method, rule): who may use it
    ("GET", "/api/watch/library"): ANYONE,
    ("POST", "/api/watch/progress"): ANYONE,
    ("GET", "/api/watch/config"): ADMIN,
    ("PUT", "/api/watch/config"): ADMIN,
    ("GET", "/api/watch/browse"): ADMIN,
    ("GET", "/api/watch/overrides"): ADMIN,
    ("POST", "/api/watch/override"): ADMIN,
    ("POST", "/api/watch/rescan"): ADMIN,
    ("GET", "/api/watch/skip"): ANYONE,
    ("POST", "/api/watch/skip"): ADMIN,
    ("GET", "/api/watch/meta/settings"): ADMIN,
    ("PUT", "/api/watch/meta/settings"): ADMIN,
    ("POST", "/api/watch/meta/upscale"): ADMIN,
    ("POST", "/api/watch/meta/refresh"): ADMIN,
    ("GET", "/api/watch/meta/search"): ADMIN,
    ("GET", "/api/watch/meta/preview"): ADMIN,
    ("POST", "/api/watch/meta/match"): ADMIN,
    ("GET", "/api/watch/art/<owner>/<name>"): ANYONE,
}
RULES = {rule for _, rule in ROUTES}
STATE_FILES = {"watch_config.json", "watch_overrides.json", "watch_progress.json", "watch_tmdb.json",
               "watch_metadata.json", "watch_cache", "watch_skip.json", "watch_skip_manual.json", "watch_skip_fp"}
KEY = "goodkey0123456789abcdef"
TOKEN = "eyJhbGciOiJIUzI1NiJ9.goodtoken0123456789"
WATCH_HOST = "http://watch.example.test"
MAIN_HOST, SIGN_IN = "https://media.example.test", "https://auth.example.test"


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  ({str(detail)[:700]})"), flush=True)
    if not cond:
        FAILS.append(name)


def until(fn, timeout=30.0):
    """Waits for fn() to be true and returns its value; the last value when the time is up."""
    end = time.monotonic() + timeout
    while True:
        value = fn()
        if value or time.monotonic() > end:
            return value
        time.sleep(0.01)


# ------------------------------------------------------------------ nothing leaves the machine
OUTSIDE = []


def _no_connect(self, address, *args):
    OUTSIDE.append(f"connect {address}")
    raise OSError("watch_check: no network here")


socket.socket.connect = _no_connect
socket.socket.connect_ex = _no_connect
_real_os_open = os.open
OPENED = []                         # (file name, mode) of every os.open: how the TMDb file is made


def _noting_open(path, flags, mode=0o777, *args, **kwargs):
    OPENED.append((os.path.basename(os.fspath(path)) if not isinstance(path, int) else path, mode))
    return _real_os_open(path, flags, mode, *args, **kwargs)


os.open = _noting_open


class Clock:
    """`time` for the routes and the metadata code: runs with the real one, can be put forward, never sleeps."""

    def __init__(self):
        self.ahead, self.slept, self.on_sleep = 0.0, [], None

    def time(self):
        return time.time() + self.ahead

    def monotonic(self):
        return time.monotonic() + self.ahead

    def sleep(self, seconds):
        self.slept.append(seconds)
        if self.on_sleep:
            self.on_sleep(seconds)


# ------------------------------------------------------------------ a small TMDb, as the `requests` package
def picture(w, h, kind="JPEG", colour=(40, 90, 160)):
    out = io.BytesIO()
    Image.new("RGB", (w, h), colour).save(out, kind)
    return out.getvalue()


def _title(kind, tid, name, year, imdb, genres, overview, **more):
    out = {"id": tid, "original_language": "ja", "vote_average": 7.44, "vote_count": 120, "overview": overview,
           "genres": [{"name": g} for g in genres], "external_ids": {"imdb_id": imdb}, "popularity": 5,
           "spoken_languages": [{"iso_639_1": "ja"}], "poster_path": "/poster%d.jpg" % tid}
    if kind == "tv":
        out.update(name=name, original_name=name, first_air_date="%d-04-01" % year)
    else:
        out.update(title=name, original_title=name, release_date="%d-04-01" % year)
    out.update(more)
    return out


class Tmdb:
    """requests.get for the three hosts the watch site talks to; anything else is noted and refused."""

    def __init__(self):
        self.log = []               # (path, params) of every request
        self.gate = None            # an Event: requests wait for it
        self.down = False           # every API request answers 503
        self.titles = {
            ("tv", 100): _title("tv", 100, "Paper Lanterns", 2015, "tt0000100", ["Animation", "Drama"], "Lanterns go out.",
                                backdrop_path="/backdrop100.jpg", tagline="Keep one lit.",
                                images={"logos": [{"file_path": "/logolarge.svg", "iso_639_1": "en"},
                                                  {"file_path": "/logo100.png", "iso_639_1": "en"}]},
                                seasons=[{"season_number": 1, "episode_count": 3, "poster_path": "/season1.jpg",
                                          "overview": "The first year."},
                                         {"season_number": 2, "episode_count": 1}],
                                aggregate_credits={"cast": [
                                    {"id": 7, "name": "Second Billed", "order": 1, "roles": [{"character": "Aunt", "episode_count": 1}]},
                                    {"id": 6, "name": "First Billed", "order": 0, "profile_path": "/face6.jpg",
                                     "roles": [{"character": "Mio (voice)", "episode_count": 4}]}]}),
            ("tv", 101): _title("tv", 101, "Paper Lanterns Live", 2019, "tt0000101", ["Drama"], "On a stage.",
                                seasons=[{"season_number": 1, "episode_count": 3}]),
            ("tv", 200): _title("tv", 200, "Locked Room", 2010, "tt0000200", ["Drama"], "Nobody leaves.",
                                seasons=[{"season_number": 1, "episode_count": 2}]),
            ("movie", 10): _title("movie", 10, "Big Film", 1999, "tt0000010", ["Drama"], "It is big.",
                                  credits={"cast": [{"id": 9, "name": "Somebody", "order": 0, "character": "Self"}]}),
            ("movie", 11): _title("movie", 11, "Big Film", 2020, "tt0000011", ["Drama"], "The other one."),
        }
        self.images = {"/backdrop100.jpg": picture(3840, 60), "/logo100.png": picture(60, 20, "PNG")}

    # what a request gets
    def get(self, url, params=None, headers=None, timeout=None, stream=False):
        params, headers = dict(params or {}), dict(headers or {})
        self.log.append((url, params))
        if self.gate is not None:
            self.gate.wait(30)
        if url.startswith("https://api.themoviedb.org/3/"):
            return self.api(url[len("https://api.themoviedb.org/3"):], params, headers)
        m = re.fullmatch(r"https://image\.tmdb\.org/t/p/(\w+)(/.+)", url)
        if m:
            if m.group(2) == "/missing0.jpg":
                return self.answer(404, b"")
            return self.answer(200, self.images.get(m.group(2)) or picture(300, 450))
        if url == "https://datasets.imdbws.com/title.ratings.tsv.gz":
            return self.answer(200, gzip.compress(b"tconst\taverageRating\tnumVotes\ntt0000010\t6.1\t900\n"
                                                  b"tt0000100\t8.8\t4321\n"))
        OUTSIDE.append("request " + url)
        raise OSError("watch_check: no network here")

    @staticmethod
    def answer(status, body):
        content = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        out = types.SimpleNamespace(status_code=status, headers={}, content=content)
        out.iter_content = lambda size: (content[i:i + size] for i in range(0, len(content), size))

        class Answer(types.SimpleNamespace):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False
        return Answer(**vars(out))

    def api(self, path, params, headers):
        if self.down:
            return self.answer(503, {})
        if headers.get("Authorization") != "Bearer " + TOKEN and params.get("api_key") != KEY:
            return self.answer(401, {"status_message": "Invalid API key"})
        if path == "/configuration":
            return self.answer(200, {"images": {}})
        m = re.fullmatch(r"/search/(tv|movie)", path)
        if m:
            q = re.sub(r"\W", "", params.get("query", "").lower())
            year = params.get("first_air_date_year") or params.get("year")
            found = [t for (kind, _), t in self.titles.items() if kind == m.group(1)
                     and q in re.sub(r"\W", "", (t.get("name") or t.get("title")).lower())
                     and (not year or (t.get("first_air_date") or t["release_date"]).startswith(str(year)))]
            return self.answer(200, {"results": found})
        m = re.fullmatch(r"/find/(tt\d+)", path)
        if m:
            out = {"tv_results": [], "movie_results": []}
            for (kind, tid), t in self.titles.items():
                if t["external_ids"]["imdb_id"] == m.group(1):
                    out[kind + "_results"].append({"id": tid})
            return self.answer(200, out)
        m = re.fullmatch(r"/tv/(\d+)/season/(\d+)", path)
        if m:
            tid, n = int(m.group(1)), int(m.group(2))
            return self.answer(200, {"episodes": [
                {"episode_number": e, "name": "Night %d-%d" % (n, e), "overview": "What happens in %d-%d." % (n, e),
                 "air_date": "2015-04-%02d" % e, "runtime": 24, "still_path": "/still%d%d%d.jpg" % (tid, n, e)}
                for e in range(1, 4)]})
        m = re.fullmatch(r"/(tv|movie)/(\d+)", path)
        if m and (m.group(1), int(m.group(2))) in self.titles:
            return self.answer(200, self.titles[(m.group(1), int(m.group(2)))])
        return self.answer(404, {"status_message": "not found"})

    def asked(self, part):
        return [url for url, _ in self.log if part in url]


TMDB = Tmdb()
sys.modules["requests"] = types.ModuleType("requests")
sys.modules["requests"].get = lambda *a, **k: TMDB.get(*a, **k)


# ------------------------------------------------------------------ the upscaling pipeline
class Upscaler:
    """Upscaling as the watch site sees it: the functions of server.py's upscaling section, and the two services an
    upscaling module provides (upscale.busy, upscale.artwork). Both end in the same note of what was asked for."""

    def __init__(self, folder):
        self.folder = folder
        self.calls, self.specs = [], []
        self.off, self.fail, self.gate = None, False, None
        self.queue, self.jobs = [], {}

    def refusal(self, task):
        return self.off if task == "upscale" else None

    def make(self, src, model, target):
        self.calls.append({"src": src, "model": model, "target": tuple(target)})
        if self.gate is not None:
            self.gate.wait(30)
        if self.fail:
            raise RuntimeError("worker is restarting")
        name = "up%d.png" % len(self.calls)
        with open(os.path.join(self.folder, name), "wb") as fh:
            fh.write(picture(500, 750, "PNG", (200, 30, 30)))
        return name

    def run_upscale(self, spec):
        self.specs.append(dict(spec))
        return {"file": self.make(spec["full"], spec["model"], spec["target"])}

    def artwork(self, src, kind, size, target):
        return os.path.join(self.folder, self.make(src, "anime" if kind == "anime" else "photo-model", target))

    def busy(self):
        return bool(self.off or self.queue or any(j["status"] in ("queued", "working") for j in self.jobs.values()))

    def names(self):
        """What the section uses of server.py while upscaling is still part of it."""
        return {"_run_upscale": self.run_upscale, "_upscale_cv": threading.Condition(), "_upscale_queue": self.queue,
                "_upscale_jobs": self.jobs, "upscale_cache_dir": lambda: self.folder,
                "upscale_settings": lambda: {"max_factor": 8, "max_output_megapixels": 50},
                "photo_upscale_model": lambda cfg: "photo-model", "worker_upscale_limit_px": lambda: 30_000_000}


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
    """[(method, URL rule)] a function is decorated with."""
    out = []
    for d in getattr(node, "decorator_list", ()):
        if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr == "route" \
                and d.args and isinstance(d.args[0], ast.Constant):
            methods = next((ast.literal_eval(k.value) for k in d.keywords if k.arg == "methods"), ["GET"])
            out += [(m, d.args[0].value) for m in methods]
    return out


IN_SERVER = {n.name: r for n in DEFS.values() for r in [routes_of(n)] if any(rule in RULES for _, rule in r)}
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


def place_of(*parts):
    """The first of the places that has this file or folder, or None."""
    return next((p for p in (os.path.join(place, *parts) for place in PLACES) if os.path.exists(p)), None)


ANSWERS = []                        # the text of every answer, for "the key is never sent back"
USERS = {"ann": {"username": "ann", "role": "admin"}, "gus": {"username": "gus", "role": "guest"},
         "eve": {"username": "eve", "role": "guest"}}


class World:
    """One server: a Flask app with the watch site on it and what it needs of the staged server.py. Two worlds on
    the same folder are a server before and after a restart."""

    def __init__(self, folder, with_module, detector=True):
        self.dir = os.path.join(TMP, folder)
        first = not os.path.isdir(self.dir)
        self.media, self.second = os.path.join(self.dir, "media"), os.path.join(self.dir, "second")
        self.base, self.web = os.path.join(self.dir, "app"), os.path.join(self.dir, "web")
        self.up = Upscaler(tempfile.mkdtemp(prefix="upscales_", dir=TMP))
        if first:
            for d in (self.media, self.second, self.base):
                os.makedirs(d)
            self.make_web()
        self.roots = [{"id": "downloads", "name": "Downloads", "path": self.media, "guest_visible": True},
                      {"id": "second", "name": "Second", "path": self.second}]
        self.index = object()               # the path index: a new object when it was built again
        self.clock, self.probes = Clock(), []
        self.app = Flask("watch_check")
        self.app.testing = True             # a NameError in a route reaches call(), which loads what is missing
        self.ns = {
            "__name__": "watch_check_server", "__file__": os.path.join(self.base, "server.py"),
            "app": self.app, "BASE_DIR": self.base, "WEB_FILES_DIR": self.web, "DEFAULT_ROOT_ID": "downloads",
            "get_authenticated_user": lambda: USERS.get(request.headers.get("Remote-User", "")),
            "get_all_roots": lambda: self.roots, "get_media_index": lambda: self.index,
            "GPU": types.SimpleNamespace(refusal=self.up.refusal),
            "RESTART": types.SimpleNamespace(add_probe=lambda label, fn: self.probes.append((label, fn)),
                                             on_exit=lambda *a: None, hold_while_draining=lambda *a: None),
            "login_redirect_for": lambda url: Response("", 302, {"Location": "https://login.example.test/"}),
            # On Windows serve_static asks for "js\\watch.js", which Flask refuses there
            "send_from_directory": lambda d, name: send_from_directory(d, name.replace(os.sep, "/")),
            "media_page_response": lambda path: Response("MEDIA PAGE"),
            "SETTINGS_SCHEMA": [], "DEFAULT_CONFIG": {}, "CONFIG": self.saved_config(), "SETTINGS_READERS": {}, "SETTINGS_CHECKS": [],
            "CONFIG_FILE": os.path.join(self.base, "config.json"), "PUBLIC_URL": MAIN_HOST, "AUTH_URL": SIGN_IN, "AUTH_URLS": [SIGN_IN],
            **self.up.names(),
        }
        mm.INSTALL_DIR = os.path.join(self.web, "js", "modules")
        mm.PREVIOUS_DIR = os.path.join(mm.INSTALL_DIR, ".previous")
        mm.REMOVED_DIR = os.path.join(mm.INSTALL_DIR, ".removed")
        mm.SERVER_INSTALL_DIR = os.path.join(self.dir, "server_modules")
        self.code = None                    # the globals the routes run in
        asked, source = (), place_of("modules", "watch", "module.json")
        if with_module:
            if source is None:
                raise RuntimeError("the routes are not in server.py and there is no modules/watch in " + ", ".join(PLACES))
            source = os.path.dirname(source)
            if first:
                mm.install_local("watch", source_dir=os.path.dirname(source))
            asked = self.module_names(os.path.join(source, "server", "__init__.py"))
        self.make_host(asked)
        self.host.provided.update({"upscale.busy": self.up.busy, "upscale.artwork": self.up.artwork})
        if with_module:
            for key in [k for k in sys.modules if k.split(".")[0] == "atri_module_watch"]:
                del sys.modules[key]
            self.host.load_all()
            check("the module is installed and running", self.host.running("watch"), self.host.loaded)
            self.code = vars(sys.modules["atri_module_watch"])
        elif MODE == "server.py":
            for fn in sorted(IN_SERVER, key=lambda n: DEFS[n].lineno):
                self.load_deep(fn)
            self.load_deep("_meta_loop")
            self.code = self.ns
        for fn in ("serve_static", "_restart_probe_threads", "module_page_html") \
                + (("get_settings", "put_settings", "auth_url_for", "logout") if with_module else ()):
            self.load_deep(fn)
        if self.code:
            self.fake_the_slow_parts(detector)

    def make_web(self):
        """web_files: the scripts and styles as they are, the page itself only where it still belongs to core."""
        for sub in ("js", "css"):
            os.makedirs(os.path.join(self.web, sub))
            for place in reversed(PLACES):
                have = os.path.join(place, "web_files", sub)
                for name in os.listdir(have) if os.path.isdir(have) else ():
                    if os.path.isfile(os.path.join(have, name)):
                        shutil.copyfile(os.path.join(have, name), os.path.join(self.web, sub, name))
        for name in ("index.html", "media.html"):
            with open(os.path.join(self.web, name), "w", encoding="utf-8") as fh:
                fh.write(name.upper())
        if MODE == "server.py":
            page = place_of("web_files", "watch.html")
            if page:
                shutil.copyfile(page, os.path.join(self.web, "watch.html"))

    def fake_the_slow_parts(self, detector):
        lib, meta, skip = (self.code[n] for n in ("watch_library", "watch_metadata", "watch_skip"))
        self.lib, self.meta, self.skip = lib, meta, skip
        self.code["time"] = meta.time = self.clock
        for fn in (meta.run_upscales, meta.TmdbClient.__init__):    # time.sleep as a default is bound for good
            fn.__defaults__ = tuple(self.clock.sleep if d is time.sleep or getattr(d, "__name__", "") == "sleep" else d
                                    for d in fn.__defaults__)
        self.builds, self.build_gate, self.build_error = [], None, None
        real = getattr(lib.build, "real", lib.build)

        def build(*args, **kwargs):
            self.builds.append(threading.current_thread().name)
            if self.build_gate is not None:
                self.build_gate.wait(30)
            if self.build_error:
                raise RuntimeError(self.build_error)
            return real(*args, **kwargs)
        build.real = real
        lib.build = build
        self.sound, self.detected = Sound(), []
        detect = getattr(skip.detect_season, "real", skip.detect_season)

        def detect_season(files, *args, **kwargs):
            self.detected.append(sorted(f["key"] for f in files))
            return detect(files, *args, **kwargs)
        detect_season.real = detect
        skip.detect_season = detect_season
        skip.probe, skip.fingerprint = self.sound.probe, self.sound.fingerprint
        skip.subprocess = types.SimpleNamespace(run=self.sound.no_program, TimeoutExpired=subprocess.TimeoutExpired)
        if not detector:
            self.code["_watch_skip"].queue = lambda seasons: None

    def saved_config(self):
        path = os.path.join(self.base, "config.json")
        if not os.path.isfile(path):
            return {}
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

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
                keep = [(k, v) for k, v in zip(kw.value.keys, kw.value.values)
                        if k.value in asked or k.value in ("PUBLIC_URL", "AUTH_URLS", "WEB_FILES_DIR")]
                kw.value.keys, kw.value.values = [k for k, _ in keep], [v for _, v in keep]
                for _, v in keep:
                    for n in ast.walk(v):
                        if isinstance(n, ast.Name) and n.id not in self.ns:
                            self.load_deep(n.id)
        self.ns.setdefault("module_host", module_host)
        self.resolve(lambda: exec(compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec"), self.ns))
        self.host = self.ns["MODULES"]
        self.host.cache_s = 0
        self.host.log = lambda text: ("[Warning]" in text or "Traceback" in text) and print("     " + text)

    # ---- names of server.py, on demand
    def load(self, name):
        if name in IMPORTS:                 # brings its neighbours along: they must not replace a fake
            found = {"__name__": self.ns["__name__"]}
            exec(compile(ast.Module(body=[IMPORTS[name]], type_ignores=[]), SERVER, "exec"), found)
            for key, value in found.items():
                self.ns.setdefault(key, value)
            return
        code = compile(ast.Module(body=[DEFS[name]], type_ignores=[]), SERVER, "exec")
        self.resolve(lambda: exec(code, self.ns))

    def load_deep(self, name):
        """Load a name and everything its code mentions: a thread that catches its own exceptions would hide a
        name that is missing."""
        if name in self.ns or (name not in DEFS and name not in IMPORTS):
            return
        node = DEFS.get(name)
        code = compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec") if node is not None else None
        if code:
            for used in names_used(code):
                if used != name and used not in self.ns:
                    if used in IMPORTS or not isinstance(DEFS.get(used), ast.FunctionDef):
                        self.load_deep(used)
        self.load(name)
        if isinstance(node, ast.FunctionDef):
            for used in names_used(code):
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

    # ---- requests
    def raw(self, method, url, body=None, user="ann", host=None, headers=None):
        headers = dict(headers or {}, **({"Remote-User": user} if user else {}))
        resp = self.resolve(lambda: self.app.test_client().open(url, method=method, json=body, headers=headers,
                                                                base_url=host or "http://media.example.test"))
        ANSWERS.append(resp.get_data())
        return resp

    def call(self, method, url, body=None, user="ann"):
        """(status, JSON) of one request."""
        resp = self.raw(method, url, body, user)
        return resp.status_code, resp.get_json(silent=True)

    def view(self, user="ann"):
        """The library as this person sees it, once nothing is being built."""
        def ready():
            status, out = self.call("GET", "/api/watch/library", user=user)
            return out if status == 200 and not out["building"] else None
        out = until(ready)
        if not out:
            raise RuntimeError("the catalogue was not built: %s" % (self.call("GET", "/api/watch/library", user=user),))
        return out

    def settings(self):
        return self.call("GET", "/api/watch/meta/settings")[1]

    # The threads are watched and not the settings route: it reads the records while a pass adds to them, and then
    # now and then fails ("dictionary changed size during iteration"); and the upscaling job says it is not running
    # between two of its batches.
    @staticmethod
    def metadata_done():
        return until(lambda: not any(t.name == "watch-metadata" for t in threading.enumerate()))

    @staticmethod
    def upscales_done():
        return until(lambda: not any(t.name == "watch-art-upscale" for t in threading.enumerate()))

    def waiting_on(self):
        """What a safe restart would wait for, in words."""
        out = list(self.resolve(lambda: self.ns["_restart_probe_threads"]()))
        for label, fn in self.probes:
            found = fn()
            if found:
                out.append("%s: %s" % (label, found))
        return out

    def start(self):
        """What the start of the server starts for the watch site."""
        if MODE == "module":
            self.host.start()
            return True
        started = [n for n in TREE.body if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)
                   and "_meta_loop" in ast.unparse(n) and ast.unparse(n).endswith(".start()")]
        for node in started:
            self.resolve(lambda: exec(compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec"), self.ns))
        return len(started) == 1


# ---------------------------------------------------------------- the videos
SHOW = "Series/Paper Lanterns"
E1, E2, E3 = (SHOW + "/Season 1/Paper Lanterns S01E0%d.mkv" % n for n in (1, 2, 3))
E21 = SHOW + "/Season 2/Paper Lanterns S02E01.mkv"
TEASER = SHOW + "/trailers/Teaser.mkv"
PART = SHOW + "/The Movie/Paper Lanterns The Movie.mkv"
FIRST, OTHER = "Films/Indie/First Film (2001).mkv", "Films/Indie/Unheard Of (2002).mkv"
BIG = "Films/Big Film (1999)/Big Film.mkv"
LOOSE = ["Loose/[Grp] Night Garden - 0%d [1080p].mkv" % n for n in (1, 2)]
ROOM = ["Rooms/Locked Room/Locked Room S01E0%d.mkv" % n for n in (1, 2)]
HIDDEN = "Series/.stash/Hidden S01E01.mkv"


def put(base, path, text="x", age=None):
    full = os.path.join(base, *path.split("/"))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as fh:
        fh.write(text)
    if age is not None:
        os.utime(full, (1_700_000_000 - age, 1_700_000_000 - age))


def fill(w):
    for n, path in enumerate([E1, E2, E3, E21, TEASER, PART, FIRST, OTHER, BIG, HIDDEN] + LOOSE):
        put(w.media, path, "video %d" % n, age=1000 * n)
    for n, path in enumerate(ROOM):
        put(w.second, path, "room %d" % n, age=50_000 + n)
    put(w.media, SHOW + "/poster.jpg", "p")
    put(w.media, SHOW + "/tvshow.nfo", "<tvshow><title>Paper Lanterns</title><year>2015</year></tvshow>")
    put(w.media, SHOW + "/Season 1/Paper Lanterns S01E03.nfo", "<episodedetails><title>From the nfo</title></episodedetails>")
    put(w.media, "Series/notes.txt")


class Sound:
    """ffprobe and Chromaprint: season 1 of Paper Lanterns shares an opening, season 2 only has a chapter named
    Opening, the two episodes of Locked Room share nothing, the loose files cannot be read."""
    OPENING_S = 40.0

    def __init__(self):
        self.probed, self.programs, self.break_on = [], [], None
        self.rng = np.random.default_rng(5)
        self.opening = self.noise(self.OPENING_S)

    def noise(self, seconds):
        return self.rng.integers(0, 2 ** 32, int(seconds / 0.1238), dtype=np.uint64).astype(np.uint32)

    def probe(self, path):
        self.probed.append(os.path.basename(path))
        if self.break_on and self.break_on in path:
            raise RuntimeError("a broken file")
        if "Night Garden" in path:
            return None
        chapters = [{"start": 5.0, "end": 65.0, "title": "Opening"}] if "S02E01" in path else []
        return {"duration": 400.0, "chapters": chapters}

    @staticmethod
    def opening_at(path):
        return {"1": 10.0, "2": 30.0, "3": 55.0}[path[-5]]

    def fingerprint(self, path, start, length):
        if "Paper Lanterns S01" in path and start == 0:
            before = self.noise(self.opening_at(path))
            return np.concatenate([before, self.opening, self.noise(length - self.OPENING_S - self.opening_at(path))])
        return self.noise(length)

    def no_program(self, cmd, *args, **kwargs):
        self.programs.append(cmd)
        raise OSError("watch_check: no program is started here")


def by_path(view, path):
    return next((i for i in view["items"].values() if i["path"] == path), None)


def show_of(view, title):
    return next((s for s in view["shows"].values() if s["title"] == title), None)


def next_second():
    """The detection tells catalogues apart by the second they were built in: one that is built in the same second as
    the one before is not handed to it."""
    time.sleep(1.05)


def sample(method, rule):
    """One request that means something for this rule, as (url, body)."""
    url = rule.replace("<owner>", "s" + "0" * 12).replace("<name>", "poster.jpg")
    query = {"/api/watch/skip": "?id=e" + "0" * 12, "/api/watch/meta/search": "?q=x",
             "/api/watch/meta/preview": "?path=/abcdef.jpg"}.get(rule, "")
    return (url + query if method == "GET" else url), ({} if method != "GET" else None)


# ---------------------------------------------------------------- the checks
def fingerprint_check():
    """The real fingerprint() with a stand-in for libchromaprint and for ffmpeg: a name it cannot import would only
    be a line in the log of the detection thread. Before anything else, so that no binding is kept from before."""
    if MODE == "module":
        sys.modules["song_merge"] = None        # the music site's: it may not be there
        sys.path.insert(0, os.path.dirname(place_of("modules", "watch", "server", "watch_skip.py")))
    import watch_skip
    want = (ctypes.c_uint32 * 3)(7, 8, 9)
    fed = []

    class Lib:
        def __init__(self):
            for name, fn in {
                    "new": lambda algorithm: 1, "start": lambda ctx, rate, channels: fed.append((rate, channels)),
                    "feed": lambda ctx, pcm, n: fed.append(n), "finish": lambda ctx: 1, "free": lambda ctx: None,
                    "dealloc": lambda ptr: None, "get_raw_fingerprint": self.raw}.items():
                setattr(self, "chromaprint_" + name, self.settable(fn))

        @staticmethod
        def settable(fn):
            return lambda *a: fn(*a)            # a plain function takes .argtypes and .restype

        @staticmethod
        def raw(ctx, ptr, n):
            ctypes.pointer(ptr._obj)[0] = ctypes.cast(want, ctypes.POINTER(ctypes.c_uint32))
            n._obj.value = 3
            return 1

    commands, real_cdll, real_run = [], ctypes.CDLL, subprocess.run

    def run(cmd, **kwargs):
        commands.append(cmd)
        return types.SimpleNamespace(stdout=b"\0\0" * 60_000)
    ctypes.CDLL, subprocess.run = (lambda name, *a, **k: Lib()), run
    try:
        got = watch_skip.fingerprint("/lib/a.mkv", 12.5, 30.0)
    except Exception as exc:  # noqa: BLE001
        got = exc
    finally:
        ctypes.CDLL, subprocess.run = real_cdll, real_run
        if MODE == "module":
            sys.path.pop(0)
            del sys.modules["song_merge"]
        sys.modules.pop("watch_skip", None)
    check("the sound of an episode is read: the binding to libchromaprint is found",
          isinstance(got, np.ndarray) and list(got) == [7, 8, 9], repr(got))
    check("... as low-priority ffmpeg on the part asked for", len(commands) == 1 and commands[0][0] == "nice"
          and commands[0][commands[0].index("-ss") + 1] == "12.500" and "/lib/a.mkv" in commands[0]
          and fed == [(11025, 1), 60_000], (commands, fed))


def contract_checks():
    """What the fakes stand for is still what server.py has."""
    for name, args in (("get_media_index", []), ("get_all_roots", []), ("_run_upscale", ["spec"]),
                       ("upscale_cache_dir", []), ("photo_upscale_model", ["cfg"])):
        if name in DEFS:                        # upscaling may have become a module of its own
            check("server.py's %s is called as the check fakes it" % name,
                  [a.arg for a in DEFS[name].args.args][:len(args)] == args
                  and len(DEFS[name].args.args) - len(DEFS[name].args.defaults) <= len(args), ast.unparse(DEFS[name].args))
    if MODE == "server.py":
        have = {r for routes in IN_SERVER.values() for r in routes}
        check("every route is still in server.py", have == set(ROUTES), have ^ set(ROUTES))


def route_checks(w):
    have = {(m, str(r)) for r in w.app.url_map.iter_rules() for m in r.methods - {"HEAD", "OPTIONS"}
            if str(r).startswith("/api/watch")}
    check("the watch site has exactly its 18 routes", have == set(ROUTES) and len(ROUTES) == 18, have ^ set(ROUTES))


def access_checks(w):
    for (method, rule), who in ROUTES.items():
        url, body = sample(method, rule)
        got = {u: w.raw(method, url, body, user=u).status_code for u in (None, "gus")}
        check("%s %s: signed out 401, a guest %s" % (method, rule, "403" if who == ADMIN else "is let in"),
              got[None] == 401 and (got["gus"] == 403) == (who == ADMIN) and got["gus"] not in (401, 500), got)


def first_build_checks(w):
    status, out = w.call("GET", "/api/watch/config")
    check("no folder is chosen at first", status == 200 and out["folders"] == [] and out["hints"] == ["auto", "series", "movies"]
          and out["roots"] == [{"id": "downloads", "name": "Downloads"}, {"id": "second", "name": "Second"}], out)
    view = w.view()
    check("... and the page is told so", view["configured"] is False and view["items"] == {} and view["shows"] == {}
          and view["can_edit"] is True and view["meta"] == {"configured": False}, view)
    status, out = w.call("GET", "/api/watch/browse")
    check("the folder picker: the first library", status == 200
          and out == {"root": "downloads", "path": "", "folders": ["Films", "Loose", "Series"]}, out)
    status, out = w.call("GET", "/api/watch/browse?root=downloads&path=Series")
    check("... hidden folders and files are left out", out["folders"] == ["Paper Lanterns"], out)
    check("... nothing outside a library", [w.call("GET", "/api/watch/browse?" + q)[0] for q in
          ("root=downloads&path=../second", "root=none", "root=downloads&path=Nope")] == [404] * 3)
    for bad in ([{"root": "none", "path": ""}], [{"root": "downloads", "path": "../second"}], [{"root": "downloads", "path": "Nope"}],
                [{"path": "Series"}]):
        status, out = w.call("PUT", "/api/watch/config", {"folders": bad})
        check("a folder that is none is refused: %s" % json.dumps(bad[0]), status == 400 and "not a folder" in out["error"], out)
    next_second()
    w.build_gate = threading.Event()
    n = len(w.builds)
    status, out = w.call("PUT", "/api/watch/config", {"folders": [
        {"root": "downloads", "path": "/Series/", "hint": "series"}, {"root": "downloads", "path": "Series"},
        {"root": "downloads", "path": "Films", "hint": "nonsense"}, {"root": "downloads", "path": "Loose"},
        {"root": "second", "path": "Rooms", "hint": "series"}]})
    check("choosing folders: cleaned, once each, an unknown hint is auto", status == 200 and out["folders"] == [
        {"root": "downloads", "path": "Series", "hint": "series"}, {"root": "downloads", "path": "Films", "hint": "auto"},
        {"root": "downloads", "path": "Loose", "hint": "auto"}, {"root": "second", "path": "Rooms", "hint": "series"}], out)
    until(lambda: len(w.builds) > n)
    status, out = w.call("GET", "/api/watch/library")
    check("the old catalogue is served while the new one is built", status == 200 and out["building"] is True
          and out["items"] == {}, out)
    w.call("POST", "/api/watch/rescan")
    w.call("POST", "/api/watch/rescan")
    check("... changes during a build start no second one beside it", len(w.builds) == n + 1, len(w.builds) - n)
    w.build_gate.set()
    w.view()
    until(lambda: len(w.builds) >= n + 2)
    w.view()
    check("... but one more after it", len(w.builds) == n + 2, len(w.builds) - n)
    w.build_gate = None
    check("the catalogue is built in the background", set(w.builds) == {"watch-catalog"}, set(w.builds))


def catalogue_checks(w):
    view = w.view()
    show = show_of(view, "Paper Lanterns")
    kinds = {i["path"]: i["kind"] for i in view["items"].values()}
    check("every video is in, hidden ones are not", sorted(kinds) == sorted([E1, E2, E3, E21, TEASER, PART, FIRST, OTHER, BIG]
          + LOOSE + ROOM), sorted(kinds))
    check("a series with its seasons", show and [(s["season"], s["title"], [view["items"][i]["path"] for i in s["items"]])
          for s in show["seasons"]] == [(1, "Season 1", [E1, E2, E3]), (2, "Season 2", [E21])]
          and show["episode_count"] == 4 and show["year"] == 2015, show)
    check("... its trailer and its film hang off it", kinds[TEASER] == "extra" and kinds[PART] == "movie"
          and [view["items"][i]["path"] for i in show["extras"]] == [TEASER]
          and [view["items"][i]["path"] for i in show["movies"]] == [PART], show)
    check("... the poster beside it is its artwork", show["art"]["poster"] == SHOW + "/poster.jpg", show["art"])
    check("... an .nfo names an episode", by_path(view, E3)["title"] == "From the nfo", by_path(view, E3))
    sid = "s" + hashlib.sha1(("downloads\0" + SHOW).encode()).hexdigest()[:12]
    iid = "e" + hashlib.sha1(("downloads\0" + E1).encode()).hexdigest()[:12]
    check("ids come from library and path (progress and artwork are kept under them)",
          show["id"] == sid and by_path(view, E1)["id"] == iid, (show["id"], by_path(view, E1)["id"]))
    garden = show_of(view, "Night Garden")
    check("loose files with numbers are a series by their name", garden and [view["items"][i]["path"]
          for i in garden["seasons"][0]["items"]] == LOOSE, garden)
    big, first = by_path(view, BIG), by_path(view, FIRST)
    check("films: title and year, in their own folder or in a collection",
          (big["title"], big["year"], big["collection"]) == ("Big Film", 1999, None)
          and (first["title"], first["year"], first["collection"]) == ("First Film", 2001, "Indie"), (big, first))
    check("... newest first", [view["items"][i]["path"] for i in view["movies"]] == [PART, FIRST, OTHER, BIG], view["movies"])
    status, out = w.call("GET", "/api/watch/config")
    check("the settings page counts the files of each folder", [f["files"] for f in out["folders"]] == [6, 3, 2, 2]
          and out["built"] == view["built"], out)
    raw = w.raw("GET", "/api/watch/library", headers={"Accept-Encoding": "gzip"})
    check("a large answer is compressed for who takes it", raw.headers.get("Content-Encoding") == "gzip"
          and json.loads(gzip.decompress(raw.get_data()))["shows"].keys() == view["shows"].keys(), dict(raw.headers))

    guest = w.view("gus")
    check("a guest sees only the libraries open to guests", {i["root"] for i in guest["items"].values()} == {"downloads"}
          and len(guest["items"]) == 11 and show_of(guest, "Locked Room") is None and show_of(view, "Locked Room") is not None, len(guest["items"]))
    check("... may not edit, and is not told the other library's name", guest["can_edit"] is False
          and guest["root_names"] == {"downloads": "Downloads"} and view["root_names"] == {"downloads": "Downloads", "second": "Second"}, guest["root_names"])


def rebuild_checks(w):
    w.view()
    n = len(w.builds)

    def built():
        w.view()
        return len(w.builds) - n
    w.clock.ahead += 100
    check("nothing changed: not built again after 100 seconds", built() == 0, built())
    put(w.media, "Films/Indie/Late Film (2003).mkv", "late", age=99_000)
    w.index = object()
    check("the path index is new (a download finished): built again", built() == 1 and by_path(w.view(), "Films/Indie/Late Film (2003).mkv"), built())
    w.index = object()
    check("... but at most once a minute", built() == 1, built())
    w.clock.ahead += 61
    check("... then again", built() == 2, built())
    w.clock.ahead += 601
    check("ten minutes old: built again without any change", built() == 3, built())
    w.build_error = "disk gone"
    w.call("POST", "/api/watch/rescan")
    until(lambda: len(w.builds) - n == 4)
    view = w.view()
    check("a build that fails leaves the old catalogue", by_path(view, E1) is not None and len(w.builds) - n == 4, len(w.builds) - n)
    w.build_error = None
    os.remove(os.path.join(w.media, "Films", "Indie", "Late Film (2003).mkv"))
    check("the rescan button builds at once", w.call("POST", "/api/watch/rescan") == (200, {"ok": True}) and built() == 5
          and by_path(w.view(), "Films/Indie/Late Film (2003).mkv") is None, len(w.builds) - n)


def override_checks(w):
    def fix(path, fields, root="downloads"):
        status, out = w.call("POST", "/api/watch/override", {"root": root, "path": path, "fields": fields})
        return status, out, w.view()
    status, out, view = fix(SHOW, {"title": "Lanterns"})
    check("a correction: the title of a series", status == 200 and out["override"]["title"] == "Lanterns"
          and out["override"].get("_by") == "ann", out)
    os.remove(os.path.join(w.media, *SHOW.split("/"), "tvshow.nfo"))
    w.call("POST", "/api/watch/rescan")
    check("... shows once no .nfo names it", show_of(w.view(), "Lanterns") is not None, [s["title"] for s in w.view()["shows"].values()])
    status, out, view = fix(E21, {"season": 3, "episode": "7", "title": "Moved"})
    item = by_path(view, E21)
    check("... season, number and title of an episode", (item["season"], item["episode"], item["title"]) == (3, 7, "Moved"), item)
    status, out, view = fix(BIG, {"kind": "ignore"})
    check("... a file left out", by_path(view, BIG) is None)
    garden = show_of(view, "Night Garden")["id"]
    status, out, view = fix(ROOM[1], {"show": show_of(view, "Lanterns")["id"], "season": 4}, root="second")
    check("... a file put with another series", by_path(view, ROOM[1])["show_id"] == show_of(view, "Lanterns")["id"], by_path(view, ROOM[1]))
    status, out = w.call("GET", "/api/watch/overrides")
    check("the corrections are listed", status == 200 and set(out["overrides"]) == {
        "downloads:" + SHOW, "downloads:" + E21, "downloads:" + BIG, "second:" + ROOM[1]}, out)
    for what, body, want in (("an unknown field", {"path": BIG, "fields": {"colour": "red"}}, 400),
                             ("an unknown kind", {"path": BIG, "fields": {"kind": "song"}}, 400),
                             ("a number out of range", {"path": BIG, "fields": {"season": 10_000}}, 400),
                             ("a number that is none", {"path": BIG, "fields": {"episode": "one"}}, 400),
                             ("a series id that is none", {"path": BIG, "fields": {"show": garden[:-1]}}, 400),
                             ("a file that is not there", {"path": "Films/None.mkv", "fields": {"title": "x"}}, 404),
                             ("a path out of the library", {"path": "../second/" + ROOM[0], "fields": {"title": "x"}}, 404)):
        status, out = w.call("POST", "/api/watch/override", dict(body, root="downloads"))
        check("refused: " + what, status == want and out.get("error"), (status, out))
    for path, fields, root in ((SHOW, {"title": None}, "downloads"), (E21, {"season": None, "episode": "", "title": None}, "downloads"),
                               (BIG, {"kind": "auto"}, "downloads"), (ROOM[1], {"show": None, "season": None}, "second")):
        status, out, view = fix(path, fields, root)
        check("taken back: " + path, status == 200 and out["override"] is None, out)
    check("... and everything is as it was", w.call("GET", "/api/watch/overrides")[1] == {"overrides": {}}
          and by_path(view, E21)["season"] == 2 and by_path(view, BIG)["kind"] == "movie"
          and by_path(view, ROOM[1])["show_id"] == show_of(view, "Locked Room")["id"], view["shows"])
    fix(FIRST, {"title": "First Film, restored"})       # stays: a restart has to keep it


def progress_checks(w):
    view = w.view()
    ids = {p: by_path(view, p)["id"] for p in (E1, E2, E3, E21, FIRST, ROOM[0])}

    def at(path, user="ann", **more):
        return w.call("POST", "/api/watch/progress", dict({"id": ids[path]}, **more), user=user)
    status, out = at(E1, pos=60.04, dur=1000)
    check("where somebody is", status == 200 and (out["pos"], out["dur"]) == (60.0, 1000.0) and "done" not in out, out)
    check("... to go on from", w.view()["continue"] == [{"id": ids[E1], "pos": 60.0, "dur": 1000.0}], w.view()["continue"])
    check("... and only theirs", w.view("gus")["continue"] == [] and w.view("gus")["progress"] == {}, w.view("gus")["progress"])
    status, out = at(E1, pos=930, dur=1000)
    check("watched to 92 percent is watched", out.get("done") is True, out)
    check("... then the next episode is offered", w.view()["continue"] == [{"id": ids[E2], "pos": 0, "dur": None, "next": True}], w.view()["continue"])
    at(E3, pos=0, done=True)
    check("... over the end of a season", [c["id"] for c in w.view()["continue"]] in ([ids[E21]], [ids[E2]]), w.view()["continue"])
    status, out = at(E1, pos=-5, done=False)
    check("marked as not watched", (out["pos"], out["done"], out["dur"]) == (0.0, False, 1000.0), out)
    check("a film too", at(FIRST, pos=100, dur=5000, user="gus")[0] == 200
          and w.view("gus")["continue"] == [{"id": ids[FIRST], "pos": 100.0, "dur": 5000.0}], w.view("gus")["continue"])
    check("a guest cannot note a file of a closed library", at(ROOM[0], pos=5, user="gus")[0] == 404 and at(ROOM[0], pos=5)[0] == 200)
    check("no such item", w.call("POST", "/api/watch/progress", {"id": "e" + "0" * 12, "pos": 1})[0] == 404
          and w.call("POST", "/api/watch/progress", {})[0] == 404)
    check("a position that is no number", at(E2, pos="soon")[0] == 400 and at(E2, pos=1, dur=[2])[0] == 400)


def skip_checks(w):
    view = w.view()
    ids = {p: by_path(view, p)["id"] for p in [E1, E2, E3, E21, FIRST] + ROOM + LOOSE}

    def of(path, user="ann"):
        return w.call("GET", "/api/watch/skip?id=" + ids[path], user=user)
    until(lambda: w.sound.probed)
    check("opening the library is enough to start the detection", "Paper Lanterns S01E01.mkv" in w.sound.probed, w.sound.probed)
    until(lambda: of(E1)[1]["state"] == "ready" and of(E21)[1]["state"] == "ready" and of(ROOM[0])[1]["state"] == "ready"
          and not w.code["_watch_skip"].pending and not w.code["_watch_skip"].running)
    for path in (E1, E2, E3):
        status, out = of(path, "gus")
        want = w.sound.opening_at(path)
        check("the opening the season shares is found: %s" % path[-10:-4], status == 200 and out["intro"]
              and abs(out["intro"][0] - want) < 2 and abs(out["intro"][1] - want - 40) < 2 and out["outro"] is None
              and (out["source"], out["state"]) == ("audio", "ready"), out)
    check("a chapter named Opening is taken where the sound finds nothing", (of(E21)[1]["intro"], of(E21)[1]["source"])
          == ([5.0, 65.0], "chapters"), of(E21)[1])
    check("episodes that share nothing have none", of(ROOM[0])[1]["intro"] is None and of(ROOM[0])[1]["state"] == "ready", of(ROOM[0])[1])
    check("a file that cannot be read stays without", of(LOOSE[0])[1]["state"] == "none", of(LOOSE[0])[1])
    check("a film has none, and nothing looks for it", of(FIRST)[1]["state"] == "none", of(FIRST)[1])
    check("no such item, or one of a closed library", w.call("GET", "/api/watch/skip?id=e" + "0" * 12)[0] == 404
          and w.call("GET", "/api/watch/skip")[0] == 404 and of(ROOM[0], "gus")[0] == 404)

    def correct(path, **fields):
        return w.call("POST", "/api/watch/skip", dict({"id": ids[path]}, **fields))
    status, out = correct(E1, outro=[350, 390.5], duration=400)
    check("a correction by hand", status == 200 and out["outro"] == [350.0, 390.5] and out["source"] == "manual"
          and out["intro"] == of(E1)[1]["detected"]["intro"] and out["manual"]["by"] == "ann", out)
    status, out = correct(E1, intro=None)
    check("... to none", out["intro"] is None and out["detected"]["intro"], out)
    status, out = correct(E1, intro="auto")
    check("... and back to what was found", out["intro"] == out["detected"]["intro"] and out["outro"] == [350.0, 390.5], out)
    check("a span that cannot be", [correct(E1, intro=v, duration=400)[0] for v in ([50, 40], [10, 900], ["a", "b"], 5)] == [400] * 4)

    # A new episode has its season looked at again, and only that. (The season's older episodes are read again too:
    # the name of the cache file depends on how many episodes there are. Not asserted either way.)
    done = len(w.sound.probed)
    next_second()
    new = SHOW + "/Season 2/Paper Lanterns S02E02.mkv"
    put(w.media, new, "new episode", age=400)
    put(w.media, "Series/A Broken One/Broken S01E01.mkv", "b", age=400)       # sorts before the good one
    w.sound.break_on = "Broken"
    w.call("POST", "/api/watch/rescan")
    view = w.view()
    ids[new] = by_path(view, new)["id"]
    until(lambda: of(new)[1]["state"] == "ready" and not w.code["_watch_skip"].pending and not w.code["_watch_skip"].running)
    probed = set(w.sound.probed[done:]) - {"Paper Lanterns S02E01.mkv"}
    check("a new episode: no other season is read again", probed == {"Broken S01E01.mkv", "Paper Lanterns S02E02.mkv"}, probed)
    check("a season that fails does not end the detection", of(new)[1]["state"] == "ready", of(new)[1])
    check("a restart does not wait for the detection", not any("skip" in t for t in w.waiting_on()), w.waiting_on())
    shutil.rmtree(os.path.join(w.media, "Series", "A Broken One"))
    os.remove(os.path.join(w.media, *new.split("/")))
    w.call("POST", "/api/watch/rescan")
    w.view()
    check("no program was started for any of this", w.sound.programs == [], w.sound.programs)


def key_checks(w):
    check("without a TMDb key: no metadata, and it says what is missing",
          w.settings()["configured"] is False and w.settings()["api_key"] == "" and w.settings()["language"] == "en-US"
          and w.call("POST", "/api/watch/meta/refresh", {})[0] == 400 and w.call("GET", "/api/watch/meta/search?q=big")[0] == 400
          and w.call("POST", "/api/watch/meta/match", {"id": show_of(w.view(), "Paper Lanterns")["id"], "input": "tv/100"})[0] == 400
          and TMDB.log == [], (w.settings(), TMDB.log))
    total = w.settings()["summary"]
    check("... it counts what there is to look up", total == {"total": 7, "matched": 0, "unmatched": 0, "pending": 7}, total)
    for body in ({"api_key": "with space"}, {"language": "english"}, {"access_token": "a\nb"}):
        status, out = w.call("PUT", "/api/watch/meta/settings", body)
        check("refused: %s" % json.dumps(body), status == 400 and next(iter(body)) in out["error"]
              and not os.path.exists(os.path.join(w.base, "watch_tmdb.json")), out)
    status, out = w.call("PUT", "/api/watch/meta/settings", {"api_key": "wrongkey", "upscale": False})
    check("a key TMDb refuses", status == 200 and out["configured"] is True and out["valid"] is False and "401" in out["message"]
          and not w.settings()["job"]["running"], out)
    TMDB.gate = threading.Event()
    done = []
    asking = threading.Thread(target=lambda: done.append(w.call("PUT", "/api/watch/meta/settings", {"api_key": KEY})))
    asking.start()
    TMDB.gate.set()
    asking.join(30)
    check("a key TMDb takes", done and done[0][0] == 200 and done[0][1] == {"configured": True, "valid": True, "message": None}, done)
    TMDB.gate = None
    w.metadata_done()
    s = w.settings()
    check("... and the titles are looked up right away", s["summary"]["matched"] == 3 and s["job"]["stats"]["fetched"] == 3, s["job"])
    check("... the page only gets a mask of it", s["configured"] and s["api_key"].startswith("goo") and s["api_key"].endswith("def")
          and KEY not in s["api_key"] and len(s["api_key"]) == 14 and s["access_token"] == "", s["api_key"])
    path = os.path.join(w.base, "watch_tmdb.json")
    with open(path, encoding="utf-8") as fh:
        kept = json.load(fh)
    modes = {m for n, m in OPENED if n == "watch_tmdb.json.tmp"}
    check("... it is kept in a file only the server's user may read", kept == {"api_key": KEY, "upscale": False} and modes == {0o600}
          and (os.name != "posix" or os.stat(path).st_mode & 0o777 == 0o600), (sorted(kept), modes))
    w.call("PUT", "/api/watch/meta/settings", {"access_token": TOKEN, "language": "de-DE"})
    w.metadata_done()
    TMDB.log.clear()
    w.call("PUT", "/api/watch/meta/settings", {"api_key": "", "language": ""})
    w.metadata_done()
    check("the token alone is enough, and then no key is in an address", w.settings()["configured"] and w.settings()["api_key"] == ""
          and TMDB.log and not any("api_key" in p for _, p in TMDB.log), TMDB.log[:2])


def metadata_checks(w):
    status, out = w.call("POST", "/api/watch/meta/refresh", {"force": True})
    check("looking everything up again", status == 200 and out["started"] is True, out)
    w.metadata_done()
    s = w.settings()
    check("what was found", s["summary"] == {"total": 7, "matched": 3, "unmatched": 4, "pending": 0} and s["job"]["error"] is None
          and s["job"]["stats"]["fetched"] == 3 and s["imdb_updated"], (s["summary"], s["job"]))
    view = w.view()
    show, big = show_of(view, "Paper Lanterns"), by_path(view, BIG)
    check("a series: TMDb's words and IMDb's rating", show["plot"] == "Lanterns go out." and show["genres"] == ["Animation", "Drama"]
          and show["rating"] == 8.8 and show["ratings"] == {"imdb": 8.8, "imdb_votes": 4321, "tmdb": 7.4, "tmdb_votes": 120}
          and show["external"] == {"tmdb": 100, "imdb": "tt0000100"} and show["tagline"] == "Keep one lit."
          and show["tmdb"]["matched"] == "auto", show)
    check("... its cast in order", [(c["name"], c["role"], c["voice"], "photo" in c) for c in show["cast"]]
          == [("First Billed", "Mio", True, True), ("Second Billed", "Aunt", False, False)], show["cast"])
    base = "/api/watch/art/%s/" % show["id"]
    check("... its artwork, beside the file's own", show["art"]["poster"] == SHOW + "/poster.jpg"
          and all(show["art"][k + "_url"].startswith(base + k + "-") for k in ("poster", "backdrop", "logo"))
          and show["art"]["logo_url"].endswith(".png") and show["seasons"][0]["poster_url"].startswith(base + "season1-")
          and show["seasons"][0]["plot"] == "The first year.", show["art"])
    e1, e3 = by_path(view, E1), by_path(view, E3)
    check("... its episodes; a name of the file's own wins", (e1["title"], e1["plot"], e1["runtime_min"], e1["air_date"])
          == ("Night 1-1", "What happens in 1-1.", 24, "2015-04-01") and e1["art"]["thumb_url"].startswith(base + "still1x1-")
          and (e3["title"], e3["ep_name"]) == ("From the nfo", "Night 1-3"), (e1, e3))
    check("a film: the year decides between two of a name", big["tmdb"]["id"] == 10 and big["rating"] == 6.1, big["tmdb"])
    check("the page knows that metadata is on", view["meta"] == {"configured": True}, view["meta"])

    art = show["art"]["poster_url"]
    resp = w.raw("GET", art, user="gus")
    check("artwork: a guest gets it for a library open to guests", resp.status_code == 200 and resp.mimetype == "image/jpeg"
          and Image.open(io.BytesIO(resp.get_data())).size == (300, 450)
          and resp.headers["Cache-Control"] == "private, max-age=3600", dict(resp.headers))
    room = show_of(view, "Locked Room")["art"]["poster_url"]
    check("... not for a closed one, and nobody signed out", w.raw("GET", room, user="gus").status_code == 404
          and w.raw("GET", room).status_code == 200 and w.raw("GET", art, user=None).status_code == 401)
    small = w.raw("GET", art + "?w=150").get_data()
    check("... a smaller copy for a small place", Image.open(io.BytesIO(small)).size == (200, 300), Image.open(io.BytesIO(small)).size)
    check("... nothing else from that folder", [w.raw("GET", base + n).status_code for n in
          ("nothing.jpg", "..%2f..%2f..%2fwatch_tmdb.json", "%2e%2e")] == [404] * 3
          and w.raw("GET", "/api/watch/art/nobody/poster.jpg").status_code == 404)

    n = len(TMDB.log)
    status, out = w.call("POST", "/api/watch/meta/refresh", {})
    w.metadata_done()
    check("looking for new titles asks for nothing twice", out["started"] is True and len(TMDB.log) == n
          and w.settings()["job"]["stats"]["skipped"] == 7, TMDB.log[n:])
    TMDB.gate = threading.Event()
    status, out = w.call("POST", "/api/watch/meta/refresh", {"force": True})
    until(lambda: w.settings()["job"]["running"])
    again = w.call("POST", "/api/watch/meta/refresh", {"force": True})[1]
    waits = w.waiting_on()
    check("one pass at a time", out["started"] is True and again == {"started": False, "running": True}, (out, again))
    check("a safe restart waits for it", any("watch" in t.lower() for t in waits), waits)
    TMDB.gate.set()
    w.metadata_done()
    TMDB.gate = None
    until(lambda: not w.waiting_on())
    check("... and only as long as it runs", w.waiting_on() == [], w.waiting_on())
    TMDB.down = True
    w.call("POST", "/api/watch/meta/refresh", {"force": True})
    w.metadata_done()
    s = w.settings()
    check("TMDb is down: said so, and what was known stays", "503" in (s["job"]["error"] or "") and s["summary"]["matched"] == 3
          and show_of(w.view(), "Paper Lanterns")["plot"] == "Lanterns go out.", s["job"])
    check("... the match dialog says so too", w.call("GET", "/api/watch/meta/search?q=big")[0] == 502
          and w.call("POST", "/api/watch/meta/match", {"id": show["id"], "input": "tv/101"})[0] == 502)
    TMDB.down = False


def match_checks(w):
    view = w.view()
    show, first = show_of(view, "Paper Lanterns"), by_path(view, FIRST)
    status, out = w.call("GET", "/api/watch/meta/search?type=tv&q=lanterns")
    check("the match dialog finds a series", status == 200 and [(r["id"], r["type"], r["title"], r["year"]) for r in out["results"]]
          == [(100, "tv", "Paper Lanterns", 2015), (101, "tv", "Paper Lanterns Live", 2019)]
          and out["results"][0]["poster"] == "/api/watch/meta/preview?path=%2Fposter100.jpg", out)
    check("... a film by its year", [r["id"] for r in w.call("GET", "/api/watch/meta/search?type=movie&q=big&year=2020")[1]["results"]] == [11])
    check("... nothing for nothing", w.call("GET", "/api/watch/meta/search?type=tv&q=")[1] == {"results": []})
    n = len(TMDB.log)
    first_try = w.raw("GET", out["results"][0]["poster"])
    second = w.raw("GET", out["results"][0]["poster"])
    check("its small posters come through the server, once", first_try.status_code == second.status_code == 200
          and first_try.get_data() == second.get_data() and len(TMDB.log) == n + 1 and "/w92/" in TMDB.log[-1][0], TMDB.log[n:])
    check("... and only TMDb's", [w.call("GET", "/api/watch/meta/preview?path=" + p)[0] for p in
          ("", "/../secret.jpg", "https://evil.example/a.jpg", "/abcdef.svg")] == [400] * 4
          and w.call("GET", "/api/watch/meta/preview?path=/missing0.jpg")[0] == 404)

    def match(owner, **body):
        return w.call("POST", "/api/watch/meta/match", dict({"id": owner}, **body))
    status, out = match(show["id"], input="https://www.themoviedb.org/tv/101-paper-lanterns-live")
    check("another match by its address", status == 200 and out["ok"] is True
          and out["tmdb"] == {"id": 101, "title": "Paper Lanterns Live", "year": 2019}, out)
    now = show_of(w.view(), "Paper Lanterns")
    check("... is what the page shows", now["plot"] == "On a stage." and now["tmdb"]["matched"] == "manual", now["tmdb"])
    check("... with nothing left of the one before", now["ratings"]["imdb"] is None and "tagline" not in now
          and "logo_url" not in now["art"] and w.raw("GET", show["art"]["poster_url"]).status_code == 404, (now["ratings"], now["art"]))
    w.call("POST", "/api/watch/meta/refresh", {"force": True})
    w.metadata_done()
    check("... and stays through a full pass", show_of(w.view(), "Paper Lanterns")["tmdb"]["id"] == 101)
    status, out = match(show["id"], clear=True)
    check("back to the automatic match", out == {"ok": True, "matched": True} and show_of(w.view(), "Paper Lanterns")["tmdb"]["id"] == 100, out)
    for text, tid in (("tt0000101", 101), ("tmdb:101", 101), ("100", 100)):
        check("by %s" % text, match(show["id"], input=text)[1].get("tmdb", {}).get("id") == tid)
    check("a film with nothing found, by hand", match(first["id"], tmdb_id=11, type="movie")[1]["tmdb"]["id"] == 11
          and by_path(w.view(), FIRST)["tmdb"]["id"] == 11)
    for what, args, want in (("a film for a series", dict(input="movie/10"), 400), ("words", dict(input="that one"), 400),
                             ("an id TMDb does not have", dict(input="tv/999"), 404), ("an IMDb id it does not know", dict(input="tt9999999"), 404),
                             ("a number that is none", dict(tmdb_id="x"), 400), ("nothing", {}, 400)):
        status, out = match(show["id"], **args)
        check("refused: " + what, status == want and out.get("error"), (status, out))
    check("no such title, or an episode", match("s" + "0" * 12, input="tv/100")[0] == 404
          and match(by_path(view, E1)["id"], input="tv/100")[0] == 404)


def upscale_checks(w):
    s = w.settings()["upscale"]
    check("artwork upscaling is off when it was switched off", s["enabled"] is False and s["target"] == 3840 and s["pending"] > 0
          and w.call("POST", "/api/watch/meta/upscale")[1] == {"started": False, "running": False} and w.up.calls == [], s)
    pending = s["pending"]
    w.up.off = "GPU work is off"
    w.call("PUT", "/api/watch/meta/settings", {"upscale": True})
    w.metadata_done()
    w.upscales_done()
    s = w.settings()["upscale"]
    check("no GPU for it: it waits, nothing counts as failed", s["enabled"] and s["waiting"] and s["gpu_off"] == "GPU work is off"
          and s["failed"] == 0 and s["pending"] == pending and w.up.calls == [], s)
    w.up.off = None
    w.up.queue.append("somebody's picture")
    w.call("POST", "/api/watch/meta/upscale")
    w.upscales_done()
    check("somebody's own upscale goes first", w.settings()["upscale"]["waiting"] and w.up.calls == [], w.up.calls)
    w.up.queue.clear()
    w.up.jobs["1"] = {"status": "working"}
    w.call("POST", "/api/watch/meta/upscale")
    w.upscales_done()
    check("... also while it is being made", w.settings()["upscale"]["waiting"] and w.up.calls == [], w.up.calls)
    w.up.jobs["1"]["status"] = "done"
    w.up.fail = True
    w.call("POST", "/api/watch/meta/upscale")
    w.upscales_done()
    s = w.settings()["upscale"]
    check("a failure is said, and not tried again at once", s["failed"] == pending == len(w.up.calls) and s["pending"] == 0
          and "restarting" in s["error"], (s, len(w.up.calls)))
    w.up.fail, w.up.calls[:], w.up.specs[:] = False, [], []
    w.clock.ahead += 3601
    w.up.gate = threading.Event()
    out = w.call("POST", "/api/watch/meta/upscale")[1]
    until(lambda: w.up.calls)
    check("... an hour later it is", out == {"started": True, "running": True}
          and w.call("POST", "/api/watch/meta/upscale")[1] == {"started": False, "running": True}, out)
    check("a safe restart waits for it", any("watch" in t.lower() for t in w.waiting_on()), w.waiting_on())
    w.up.gate.set()
    w.upscales_done()
    w.up.gate = None
    s = w.settings()["upscale"]
    check("every picture under 4K, once", len(w.up.calls) == pending and len({c["src"] for c in w.up.calls}) == pending
          and s["pending"] == 0 and s["done"] == pending + 1 and s["running"] is False, (s, len(w.up.calls), pending))
    models = [c["model"] for c in w.up.calls]
    check("animation first, with its own model", models == sorted(models) and set(models) == {"anime", "photo-model"}, models)
    check("... to 3840 on the longer side, from the cached picture", {max(c["target"]) for c in w.up.calls} == {3840}
          and all(os.path.realpath(c["src"]).startswith(os.path.join(w.base, "watch_cache", "art") + os.sep) for c in w.up.calls), w.up.calls[:2])
    if w.up.specs:                  # what goes into server.py's own pipeline, as long as that is where it is
        spec = next(p for p in w.up.specs if "poster-" in p["full"])
        check("... as a job of the upscaling pipeline", (spec["factor"], spec["max_scale"], spec["max_px"], spec["src"], spec["reason"])
              == (8, 8, 30_000_000, [300, 450], "watch artwork") and spec["key"].startswith("watchart-"), spec)
    show = show_of(w.view(), "Paper Lanterns")
    big = Image.open(io.BytesIO(w.raw("GET", show["art"]["poster_url"]).get_data()))
    small = Image.open(io.BytesIO(w.raw("GET", show["art"]["poster_url"] + "?w=200").get_data()))
    red = small.convert("RGB").getpixel((50, 50))
    check("the upscaled copy is what the page gets", big.size == (500, 750) and small.size == (200, 300) and red[0] > 150 > red[2],
          (big.size, small.size, red))
    w.call("PUT", "/api/watch/meta/settings", {"upscale": False})
    w.metadata_done()
    check("switched off again", w.settings()["upscale"]["enabled"] is False)


def loop_checks(w):
    """The thread that looks for new titles by itself. Its two rounds here take no time: the clock does not sleep."""
    class Stop(BaseException):
        pass
    slept = []
    hook, threading.excepthook = threading.excepthook, lambda a: None if a.exc_type is Stop else hook(a)

    def on_sleep(seconds):
        if threading.current_thread().name != "watch-metadata-loop" or seconds < 1:     # < 1: between two requests
            return
        slept.append(seconds)
        if len(slept) == 1:
            w.code["_meta_store"].drop(owner)               # as good as new: the round has to find it
        if len(slept) == 2:
            raise Stop
    owner = by_path(w.view(), BIG)["id"]
    w.clock.on_sleep = on_sleep
    try:
        check("the server starts one thread for new titles", w.start())
        until(lambda: len(slept) == 2)
        w.metadata_done()
    finally:
        w.clock.on_sleep = None
        until(lambda: not any(t.name == "watch-metadata-loop" for t in threading.enumerate()))
        threading.excepthook = hook
    check("... it waits 90 seconds first, then looks every 10 minutes", slept == [90, 600], slept)
    check("... and finds them by itself", by_path(w.view(), BIG).get("tmdb", {}).get("id") == 10, by_path(w.view(), BIG))


def short_path_checks(w, get, html):
    short = get("/watch")
    check("/watch is the same page, on every host", short.status_code == 200 and short.get_data(as_text=True) == html
          and get("/watch", host=WATCH_HOST).get_data(as_text=True) == html, short.status_code)
    check("... for a guest", get("/watch", "gus").get_data(as_text=True) == html)
    check("... signed out: to the sign-in", get("/watch", None).headers.get("Location") == "https://login.example.test/")
    check("... with a query", get("/watch?party=abc").get_data(as_text=True) == html)
    slash = get("/watch/?party=a%20b&x=1")
    check("/watch/ leads to /watch and keeps the query", slash.status_code == 302 and slash.headers["Location"] == "/watch?party=a%20b&x=1",
          slash.headers.get("Location"))
    check("nothing else is a short path", [get(p).status_code for p in ("/Watch", "/watch/x", "/watch//", "/watc", "/watch.htm")] == [404] * 5,
          [get(p).status_code for p in ("/Watch", "/watch/x", "/watch//", "/watc", "/watch.htm")])
    hidden = os.path.join(w.web, "watch")
    os.makedirs(hidden)
    check("a folder of that name in web_files goes first, and the server says so", get("/watch").status_code == 404
          and "web_files/watch hides" in w.host.hidden_pages().get("watch", ""), w.host.hidden_pages())
    os.rmdir(hidden)


def page_checks(w, there=True):
    """The page, on the watch host and on every other."""
    def get(path, user="ann", host=None):
        return w.raw("GET", path, user=user, host=host)
    if not there:
        check("without the module: the watch host shows the normal front page", get("/", host=WATCH_HOST).get_data() == b"INDEX.HTML")
        check("... /watch.html is not there; a guest goes to the media page", get("/watch.html").status_code == 404
              and get("/watch.html", "gus").headers.get("Location") == "/media.html", get("/watch.html").status_code)
        for path in ("/watch", "/watch/"):
            check("... nor is %s" % path, get(path).status_code == 404 and get(path, "gus").headers.get("Location") == "/media.html",
                  get(path).status_code)
        return
    page = get("/watch.html")
    html = page.get_data(as_text=True)
    check("/watch.html is the watch page", page.status_code == 200
          and re.search(r'<script src="/js/(modules/watch/)?watch\.js', html) and "/js/player.js" in html, html[:300])
    for host in (WATCH_HOST, WATCH_HOST + ":8443"):
        check("... and the front page of %s" % host[7:], get("/", host=host).get_data(as_text=True) == html, get("/", host=host).get_data()[:80])
    upper = w.raw("GET", "/", headers={"Host": "WATCH.Example.Test"})
    check("... however it is written", upper.get_data(as_text=True) == html, upper.get_data()[:80])
    check("no other host has it as its front page", [get("/", host="http://" + h).get_data()[:10] for h in
          ("media.example.test", "watchtower.example.test", "my.watch.example.test", "music.example.test")]
          == [b"INDEX.HTML"] * 4, [get("/", host="http://" + h).get_data()[:10] for h in ("media.example.test", "watchtower.example.test")])
    check("a guest may open it, on both", get("/watch.html", "gus").get_data(as_text=True) == html
          and get("/", "gus", WATCH_HOST).get_data(as_text=True) == html)
    check("signed out: to the sign-in", [get(p, None, h).headers.get("Location") for p, h in
          (("/watch.html", None), ("/", WATCH_HOST))] == ["https://login.example.test/"] * 2)
    check("the other pages are the same on the watch host", (get("/media.html", host=WATCH_HOST).status_code, get("/media.html", host=WATCH_HOST).get_data())
          == (200, get("/media.html").get_data()), get("/media.html", host=WATCH_HOST).get_data()[:80])
    files = re.findall(r'(?:src|href)="(/(?:js|css)/[^"]+)"', html)
    missing = [f for f in files if get(f).status_code != 200]
    check("every script and style it names is there", len(files) >= 8 and not missing, missing or files)
    if MODE == "module":
        short_path_checks(w, get, html)
    check("no module's mark is left in it", "<!--module" not in html and page.headers.get("Cache-Control") == "no-cache", page.headers.get("Cache-Control"))


def link_checks(w, there=True):
    path = place_of("web_files", "media.html")
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    html = w.resolve(lambda: w.ns["module_page_html"]("media.html", text))
    check("the navigation %s the watch page" % ("leads to" if there else "of a server without the module does not name"),
          (html.count('href="/watch"' if MODE == "module" else 'href="/watch.html"') == 1) == there and (">Watch</span>" in html) == there and "<!--module:" not in html,
          html.count('href="/watch"'))
    if MODE != "module":
        return
    check("the settings page %s" % ("gets the section's script and style" if there else "has nothing of the section"),
          ("settings-watch.js" in html, "settings-watch.css" in html) == (there, there))
    own = open(place_of("web_files", "js", "next-settings.js"), encoding="utf-8").read()
    check("... and nothing of it is in the core script", "renderWatch" not in own and "api/watch" not in own)


def media_link(w, host):
    """href of the Watch entry in the navigation of the media page asked on this host."""
    path = place_of("web_files", "media.html")
    with open(path, encoding="utf-8", errors="replace") as fh:
        html = w.resolve(lambda: w.ns["module_page_html"]("media.html", fh.read(), host))
    return re.search(r'<a [^>]*href="([^"]*)"[^>]*data-site="watch"', html).group(1), "window.AtriSites" in html


def save_addresses(w, lines):
    """What the settings page does: PUT /api/settings; (status, answer)."""
    resp = w.raw("PUT", "/api/settings", {"values": {"watch_site.addresses": lines}})
    return resp.status_code, resp.get_json()


def address_checks(w):
    """The host names of the site are a setting: watch.* is only its default, and /watch is there whatever it says."""
    def front(host, path="/", user="ann"):
        return w.raw("GET", path, host=host, user=user)

    def is_watch(host, path="/"):
        return b"js/modules/watch/watch.js" in front(host, path).get_data()
    got = w.raw("GET", "/api/settings").get_json()
    section = next((s for s in got["schema"] if s["id"] == "watch"), None)
    check("the setting is on the settings page, with its default", section and [f["key"] for f in section["fields"]] == ["watch_site.addresses"]
          and got["values"]["watch_site.addresses"] == ["watch.*"], section)
    check("... a guest may not change it", w.raw("PUT", "/api/settings", {"values": {"watch_site.addresses": []}}, user="gus").status_code == 403)
    main, films, other = MAIN_HOST, "https://films.other.test", "http://media.local:8000"
    check("without an address of its own the links stay on the host", media_link(w, "media.example.test") == ("/watch", False)
          and media_link(w, "watch.example.test") == ("/watch", False), media_link(w, "media.example.test"))

    status, out = save_addresses(w, ["watch.*", " https://Films.Other.test/ "])
    check("an address on another domain is accepted", status == 200, out)
    check("... its front page is the watch page", is_watch(films) and is_watch("https://films.other.test:443"))
    check("... watch.* still is too", is_watch(WATCH_HOST) and is_watch("http://watch.anything.test"))
    check("... every other host is as before", not is_watch(main) and not is_watch("https://films.other.test:8443")
          and not is_watch("https://x.films.other.test") and front("http://music.example.test").get_data() == b"INDEX.HTML")
    check("... /watch stays, everywhere", all(is_watch(h, "/watch") for h in (main, films, other, WATCH_HOST)))
    check("the library links to it in full", media_link(w, "media.example.test") == ("https://films.other.test/", True), media_link(w, "media.example.test"))
    check("... but not for somebody on a host the server does not know", media_link(w, "media.local:8000") == ("/watch", False), media_link(w, "media.local:8000"))
    page = front(films).get_data(as_text=True)
    back = re.findall(r'<a [^>]*href="([^"]*)"[^>]*data-site="main"', page)
    check("the watch page leads back to the main address", back == [main + "/media.html#settings/watch", main + "/media.html"], back)
    sites = json.loads(re.search(r"window\.AtriSites = (.*?);</script>", page).group(1))
    check("... and tells its scripts", sites == {"main": main}, sites)
    plain = front(WATCH_HOST).get_data(as_text=True)
    check("... on watch.*, which is no full address, nothing changes", "window.AtriSites" not in plain and 'href="/media.html"' in plain)
    check("a guest and somebody signed out get there the same way", b"js/modules/watch/watch.js" in front(films, user="gus").get_data()
          and front(films, user=None).headers.get("Location") == "https://login.example.test/")
    out = w.raw("GET", "/api/watch/library", host=films)
    check("the page's own requests work there", out.status_code == 200, out.status_code)

    for bad, why in (("films.other.test", "whole address"), ("https://films.other.test/watch", "without a path"),
                     ("https://*.other.test", "not a host name"), ("ftp://films.other.test", "whole address"),
                     ("https://a:b@films.other.test", "only https"), ("https://films.other.test?x", "only https"),
                     (main, "main address"), (SIGN_IN, "sign-in site"), ("music.*", "whole address"), ("https://", "whole address")):
        status, out = save_addresses(w, ["watch.*", bad])
        check("refused: %s" % bad, status == 400 and why in out["errors"]["watch_site.addresses"], out)
    check("... and nothing of it was saved", w.raw("GET", "/api/settings").get_json()["values"]["watch_site.addresses"]
          == ["watch.*", "https://Films.Other.test/"] and is_watch(films))

    status, out = save_addresses(w, ["https://films.other.test"])
    check("watch.* can be deleted", status == 200 and not is_watch(WATCH_HOST) and is_watch(films), out)
    status, out = save_addresses(w, [])
    check("... and everything else", status == 200 and not is_watch(films) and not is_watch(WATCH_HOST), out)
    check("... then /watch is the way in, and the links lead there", is_watch(main, "/watch") and media_link(w, "media.example.test") == ("/watch", False))
    again = World("with", with_module=True, detector=False)
    check("... it stays deleted after a restart", again.ns["CONFIG"]["watch_site"]["addresses"] == []
          and b"watch.js" not in again.raw("GET", "/", host=WATCH_HOST).get_data()
          and b"watch.js" in again.raw("GET", "/watch", host=WATCH_HOST).get_data(), again.ns["CONFIG"].get("watch_site"))
    with open(os.path.join(w.base, "config.json"), encoding="utf-8") as fh:
        kept = json.load(fh)
    kept["watch_site"]["addresses"] = ["nonsense", "https://films.other.test/x", "https://ok.other.test"]
    w.ns["CONFIG"]["watch_site"]["addresses"] = kept["watch_site"]["addresses"]
    check("a line that is wrong in config.json is passed over", is_watch("https://ok.other.test") and not is_watch(films)
          and front(main).status_code == 200)
    os.remove(os.path.join(w.base, "config.json"))
    w.ns["CONFIG"].pop("watch_site")
    check("without the block in config.json: the default", is_watch(WATCH_HOST))
    w.ns["CONFIG"]["watch_site"] = {"addresses": ["watch.*"]}


def sign_in_checks(w):
    """Several sign-in sites (MEDIA_AUTH_URL with commas): one per domain."""
    ns = w.ns
    kept = {k: ns[k] for k in ("AUTH_URLS", "AUTH_URL", "login_redirect_for")}
    exec(compile(ast.Module(body=[DEFS["login_redirect_for"]], type_ignores=[]), SERVER, "exec"), ns)
    w.resolve(lambda: ns["login_redirect_for"]("https://media.example.test/"))
    ns["AUTH_URLS"], ns["AUTH_URL"] = [SIGN_IN, "https://login.other.test"], SIGN_IN
    got = [ns["auth_url_for"](h) for h in ("media.example.test", "films.other.test:443", "somewhere.else.org", "localhost", "", None)]
    check("the sign-in site of the same domain, else the first", got == [SIGN_IN, "https://login.other.test"] + [SIGN_IN] * 4, got)
    to = w.raw("GET", "/watch?party=1", host="https://films.other.test", user=None).headers["Location"]
    check("signed out: to that one, and back to where one was", to == "https://login.other.test/?rd=https%3A%2F%2Ffilms.other.test%2Fwatch%3Fparty%3D1", to)
    ns["CONFIG"]["watch_site"]["addresses"] = ["https://films.other.test"]
    to = [w.raw("GET", "/logout", host=h).headers["Location"] for h in ("https://films.other.test", MAIN_HOST, "http://media.local")]
    check("signing out there: back to the site's address, elsewhere to the main one", to == [
        "https://login.other.test/logout?rd=https%3A%2F%2Ffilms.other.test%2F", SIGN_IN + "/logout?rd=https%3A%2F%2Fmedia.example.test%2F",
        SIGN_IN + "/logout?rd=https%3A%2F%2Fmedia.example.test%2F"], to)
    ns["CONFIG"]["watch_site"]["addresses"] = ["watch.*"]
    ns.update(kept)


def restart_checks(w):
    """The same folder, a new process."""
    before = w.view()
    guest = w.view("gus")
    have = {n for n in os.listdir(w.base) if not n.endswith(".tmp")}
    check("everything is kept beside server.py, under the names it always had", have == STATE_FILES, have ^ STATE_FILES)
    n, asked = len(w.sound.probed), len(TMDB.log)
    again = World("with", with_module=MODE == "module")
    status, out = again.call("GET", "/api/watch/library")
    check("after a restart: 202 until the first catalogue is there", status == 202 and out == {"building": True, "error": None}, (status, out))
    after = again.view()
    for part in ("shows", "items", "movies", "progress", "continue", "root_names", "configured", "meta"):
        check("... the same %s" % part, after[part] == before[part], [k for k in before[part] if after[part].get(k) != before[part][k]]
              if isinstance(before[part], dict) else after[part])
    check("... a guest's own place too", again.view("gus")["continue"] == guest["continue"] != [], again.view("gus")["continue"])
    check("... the correction", by_path(after, FIRST)["title"] == "First Film, restored", by_path(after, FIRST)["title"])
    skip = "/api/watch/skip?id=" + by_path(after, E1)["id"]
    check("... intro and outro", again.call("GET", skip) == w.call("GET", skip) and again.call("GET", skip)[1]["manual"]["outro"] == [350.0, 390.5])
    check("... the folders and the key", again.call("GET", "/api/watch/config")[1]["folders"] == w.call("GET", "/api/watch/config")[1]["folders"]
          and again.settings()["access_token"] == w.settings()["access_token"] != "" and again.settings()["summary"] == w.settings()["summary"])
    time.sleep(0.2)
    probed = again.sound.probed
    check("... and nothing was looked up or listened to again", len(TMDB.log) == asked and probed == [] and len(w.sound.probed) == n, (TMDB.log[asked:], probed))
    check("... nor worked out again", not [k for s in again.detected for k in s if "Night Garden" not in k], again.detected)
    broken = World("broken", with_module=MODE == "module", detector=False)
    broken.build_error = "no such disk"
    broken.call("GET", "/api/watch/library")
    until(lambda: broken.call("GET", "/api/watch/library")[1].get("error"))
    status, out = broken.call("GET", "/api/watch/library")
    check("a first build that fails says why", status == 202 and out["error"] == "no such disk", out)
    broken.build_error = None

    other = os.path.join(TMP, "elsewhere", "tmdb.json")
    os.makedirs(os.path.dirname(other))
    os.environ["WATCH_TMDB_FILE"] = other
    try:
        w3 = World("env", with_module=MODE == "module", detector=False)
        w3.call("PUT", "/api/watch/meta/settings", {"api_key": KEY, "upscale": False})
    finally:
        del os.environ["WATCH_TMDB_FILE"]
    check("WATCH_TMDB_FILE keeps the key somewhere else", os.path.isfile(other) and not os.path.exists(os.path.join(w3.base, "watch_tmdb.json")))


def service_checks():
    """Once the upscaling is a module of its own: the watch site on a server without it."""
    w = World("noupscale", with_module=MODE == "module", detector=False)
    source = SRC if MODE == "server.py" else open(place_of("modules", "watch", "server", "__init__.py"), encoding="utf-8").read()
    if "upscale.artwork" not in source:
        return
    for name in ("upscale.busy", "upscale.artwork"):
        w.host.provided.pop(name)
    check("without the upscaling module: the settings have no upscaling", w.settings()["upscale"] is None, w.settings()["upscale"])
    check("... it cannot be started", w.call("POST", "/api/watch/meta/upscale")[0] == 404)
    status, out = w.call("PUT", "/api/watch/meta/settings", {"api_key": KEY, "upscale": True})
    check("... the rest works", status == 200 and out["valid"] is True and w.up.calls == [], out)


def absent_checks(folder):
    """The watch site is a module: a server without it has none of it, and keeps what is on disk."""
    base = os.path.join(TMP, folder, "app")

    def contents():
        out = {}
        for d, _, names in os.walk(base):
            for name in names:
                with open(os.path.join(d, name), "rb") as fh:
                    out[os.path.relpath(os.path.join(d, name), base)] = hashlib.sha1(fh.read()).hexdigest()
        return out
    before = contents()
    w = World(folder, with_module=False)
    shutil.rmtree(os.path.join(mm.INSTALL_DIR, "watch"))
    shutil.rmtree(os.path.join(mm.SERVER_INSTALL_DIR, "watch"))
    for method, rule in ROUTES:
        url, body = sample(method, rule)
        got = w.raw(method, url, body).status_code
        check("without the module: %s %s is 404" % (method, rule), got in (404, 405), got)
    page_checks(w, there=False)
    link_checks(w, there=False)
    check("... nothing holds a restart", w.waiting_on() == [], w.waiting_on())
    check("... and what is on disk stays as it is", contents() == before and before, sorted(set(contents()) ^ set(before)))
    left = sorted(n for n in ("is_watch_host", "_meta_loop", "_watch", "watch_library", "watch_metadata", "watch_skip")
                  if n in DEFS or n in IMPORTS)
    check("... server.py has nothing of it left", not left, left)


try:
    print("     the feature is in: " + MODE)
    fingerprint_check()
    contract_checks()
    world = World("with", with_module=MODE == "module")
    fill(world)
    route_checks(world)
    access_checks(world)
    first_build_checks(world)
    catalogue_checks(world)
    rebuild_checks(world)
    skip_checks(world)
    key_checks(world)
    metadata_checks(world)
    match_checks(world)
    upscale_checks(world)
    loop_checks(world)
    override_checks(world)
    progress_checks(world)
    page_checks(world)
    link_checks(world)
    if MODE == "module":
        address_checks(world)
        sign_in_checks(world)
    restart_checks(world)
    service_checks()
    if MODE == "module":
        absent_checks("with")
    leaked = [a[:200] for a in ANSWERS if KEY.encode() in a or TOKEN.encode() in a]
    check("no answer ever held the TMDb key or token (%d answers)" % len(ANSWERS), not leaked and len(ANSWERS) > 200, leaked[:2])
    check("nothing tried to reach the network", not OUTSIDE, OUTSIDE)
except Exception:
    traceback.print_exc()
    FAILS.append("exception")
    print("FAIL exception")
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
sys.exit(1 if FAILS else 0)
