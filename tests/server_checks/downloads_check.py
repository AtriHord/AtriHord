"""Harness: the downloads (queue, workers, running a download, state file, shutdown, safe restart, the 14 routes).

    python tests/server_checks/downloads_check.py <staged server.py>

Written to prove a move: the same assertions run on either layout.
  * server.py still holds the downloads: its functions are cut out of the staged file's AST;
  * it does not: modules/downloads (next to the staged server.py, else in $LIVE_DIR, else in this repo) is
    installed by module_manager into a temp folder and loaded by module_host, and what server.py exports to it is
    cut out of the staged file.

Real here: the download code, the admin guard, graceful_restart, the shutdown handler, the workers' threads and the
processes they start. Faked: yt-dlp, gallery-dl and PixivUtil2 (small programs in a temp folder, found through
PYTHONPATH, that write a few bytes and print what the real ones print), the song extractor, and the library's side of
a finished download (it notes the calls). No request leaves the machine: connecting raises and is a FAIL. Everything
written goes to a temp folder. Runs on Linux and Windows.
"""
import ast
import atexit
import builtins
import importlib
import io
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.request

sys.dont_write_bytecode = True          # no __pycache__ beside the staged files
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

SERVER = os.path.abspath(sys.argv[1])
STAGE = os.path.dirname(SERVER)
PLACES = [STAGE]
if os.environ.get("LIVE_DIR"):
    PLACES.append(os.environ["LIVE_DIR"])
PLACES.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
for _place in reversed(PLACES):
    sys.path.insert(0, _place)
try:
    import fcntl  # noqa: F401
except ImportError:                     # Windows: the song index only takes a file lock with it
    sys.modules["fcntl"] = types.SimpleNamespace(flock=lambda *a: None, LOCK_EX=2, LOCK_SH=1, LOCK_UN=8, LOCK_NB=4)
import graceful_restart  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  ({str(detail)[:600]})"), flush=True)
    if not cond:
        FAILS.append(name)


def until(fn, timeout=30.0):
    """Waits for fn() to be true and returns its value; the last value when the time is up."""
    end = time.time() + timeout
    while True:
        value = fn()
        if value or time.time() > end:
            return value
        time.sleep(0.03)


def https(rest):
    """A link to one of the sites the pipelines know: https("bsky.app/profile/a.b"). None is ever opened here."""
    return "https://" + rest


# ------------------------------------------------------------------ nothing leaves the machine
OUTSIDE = []
SHORT_LINKS = {https("b23.tv/abc"): https("www.bilibili.com/video/BV1short")}


def _no_connect(self, address, *args):
    OUTSIDE.append(f"connect {address}")
    raise OSError("downloads_check: no network here")


def _fake_urlopen(req, *args, **kwargs):
    url = getattr(req, "full_url", req)
    if url not in SHORT_LINKS:
        OUTSIDE.append(f"urlopen {url}")
        raise OSError("downloads_check: no network here")
    answer = io.BytesIO(b"")
    answer.geturl = lambda: SHORT_LINKS[url]
    return answer


socket.socket.connect = _no_connect
socket.socket.connect_ex = _no_connect
urllib.request.urlopen = _fake_urlopen

# ------------------------------------------------------------------ the fake tools
TMP = os.path.realpath(tempfile.mkdtemp(prefix="downloads_check_"))
TOOLS = os.path.join(TMP, "tools")
FLAGS = os.path.join(TMP, "flags")          # "release-<name>" lets a held download go on, "interrupt-<pid>" is Ctrl-C
COMMON = '''
import json, os, sys, time
FLAGS = os.environ["DOWNLOADS_CHECK_FLAGS"]
args = sys.argv[1:]

def say(text):
    print(text, flush=True)

def options(flag):
    return [args[i + 1] for i, a in enumerate(args[:-1]) if a == flag]

def save(folder, name, body=b"0123456789"):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path, "wb") as fh:
        fh.write(body)
    return path

def hold(name):
    """Runs until the check lets it go (or for a minute, so that nothing is left behind)."""
    end = time.time() + 60
    while time.time() < end and not os.path.exists(os.path.join(FLAGS, "release-" + name)):
        time.sleep(0.03)

def sleep_until_interrupted():
    end = time.time() + 60
    while time.time() < end:
        # the parent as well: on Windows a venv's python.exe starts the real one, and the server knows the first
        if any(os.path.exists(os.path.join(FLAGS, "interrupt-%d" % pid)) for pid in (os.getpid(), os.getppid())):
            raise KeyboardInterrupt
        time.sleep(0.03)
'''
GALLERY_DL = COMMON + '''
opts = dict(o.split("=", 1) for o in options("-o"))
url = args[-1]
if "-j" in args:
    print(json.dumps([[2, {"category": "civitai", "user": {"username": "maker"}, "model": {"name": "Model: One"}}]]))
    sys.exit(0)
who = url.rstrip("/").split("/")[-1].split("?")[0]
if "/status/" in url:
    who = url.split("/")[3]
base = opts.get("base-directory") or options("--directory")[0]
folder = os.path.join(base, "@" + who)

def wait_line():
    until = time.strftime("%H:%M:%S", time.localtime(time.time() + 600))
    say("[twitter][info] Waiting for 10 minutes until %s (rate limit)" % until)

if who.startswith("fail"):
    say("[twitter][error] HttpError: '500 Internal Server Error'")
    sys.exit(4)
if who.startswith("hold"):
    say("[gallery] holding " + who)
    hold(who)
if who.startswith("stall"):
    wait_line()
    wait_line()
    hold(who)
if who.startswith("limit") and "cursor" not in opts:
    say(save(folder, "100_1.jpg"))
    wait_line()
    try:
        sleep_until_interrupted()
    except KeyboardInterrupt:
        say("[twitter][info] Use '-o cursor=2_123/ab' to continue downloading from the current position")
        sys.exit(1)
say("[download] writing 50.0% at 2.00MiB/s")
say(save(folder, "200_1.jpg"))
'''
YT_DLP = COMMON + '''
import shlex, subprocess
urls = [a for a in args if a.startswith("http")]
TITLES = {"aaaaaaaaaaa": "Song A", "bbbbbbbbbbb": "Song B", "ccccccccccc": "Song C"}

def video(url):
    return url.split("v=")[-1].split("&")[0] if "v=" in url else url.rstrip("/").split("/")[-1]

def entry(vid):
    return {"id": vid, "title": TITLES.get(vid, "Clip " + vid), "uploader": "Kessler Line - Topic", "thumbnail": ""}

if "--dump-single-json" in args:
    url = urls[0]
    if "list=" in url:
        print(json.dumps({"_type": "playlist", "id": url.split("list=")[1], "channel_id": "UCowner", "title": "Mix: 1",
                          "uploader": "Owner", "entries": [entry(v) for v in sorted(TITLES)]}))
    elif "/channel/" in url:
        print(json.dumps({"_type": "playlist", "id": "UCchan", "channel_id": "UCchan", "title": "Chan - Videos",
                          "uploader": "Chan", "entries": [{"id": "tab", "entries": [entry("ddddddddddd")]}]}))
    elif "gone" in url:
        sys.stderr.write("WARNING: x\\nERROR: [youtube] gone0000000: Private video. Sign in\\n")
        sys.exit(1)
    else:
        print(json.dumps(dict(entry(video(url)), _type="video")))
    sys.exit(0)

archive = options("--download-archive")[0]
have = open(archive).read().split() if os.path.exists(archive) else []
code = 0
for url in urls:
    vid = video(url)
    if vid.startswith("hold"):
        say("[youtube] holding " + vid)
        hold(vid)
    if vid.startswith("age"):
        say("ERROR: [youtube] %s: Sign in to confirm your age" % vid)
        code = 1
        continue
    if vid in have:
        say("[download] %s has already been recorded in the archive" % vid)
        continue
    folder = options("-P")[0]
    if "bilibili" in url:
        folder = os.path.join(folder, "Uploader")
    info = entry(vid)
    path = save(folder, "%s [%s].mp4" % (info["title"], vid))
    say("[download] Destination: " + path)
    with open(archive, "a") as fh:
        fh.write("youtube %s\\n" % vid)
    for cmd in options("--exec"):
        for key, value in dict(info, filepath=path, thumbnail="NA").items():
            cmd = cmd.replace("%(" + key + ")q", shlex.quote(value))
        subprocess.run(shlex.split(cmd))
sys.exit(code)
'''
PIXIV = COMMON + '''
say("PixivUtil2 member " + args[args.index("-s") + 2])
if args[args.index("-s") + 2] == "404":
    say("No images for Member Id: 404")
    sys.exit(1)
say("Downloading " + save(os.path.join(os.getcwd(), "artist (1)"), "77_p0.jpg"))
'''
EXTRACTOR = '''
import json, os, sys
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "extracted.jsonl"), "a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")
if "--keep-video" not in sys.argv:
    os.remove(sys.argv[1])
'''


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


os.makedirs(FLAGS)
write(os.path.join(TOOLS, "gallery_dl", "__init__.py"), "")
write(os.path.join(TOOLS, "gallery_dl", "__main__.py"), GALLERY_DL)
write(os.path.join(TOOLS, "yt_dlp", "__init__.py"), "")
write(os.path.join(TOOLS, "yt_dlp", "__main__.py"), YT_DLP)
os.environ["DOWNLOADS_CHECK_FLAGS"] = FLAGS
os.environ["PYTHONPATH"] = TOOLS


def release(name):
    write(os.path.join(FLAGS, "release-" + name), "")


COMMANDS = []           # every command line the download code started
PROCS = []


def _checked(cmd):
    """The command as it can run here: only this Python with a fake tool, never another program."""
    cmd = [str(c) for c in cmd]
    COMMANDS.append(cmd)
    if cmd[0].replace(os.sep, "/").endswith("PixivUtil2/pixiv_venv/bin/python"):
        return [sys.executable] + cmd[1:]
    if cmd[0] != sys.executable:
        raise RuntimeError(f"downloads_check: would start {cmd[0]}")
    return cmd


class FakePopen(subprocess.Popen):
    def __init__(self, cmd, *args, **kwargs):
        super().__init__(_checked(cmd), *args, **kwargs)
        PROCS.append(self)

    def send_signal(self, sig):
        if os.name == "nt" and sig == signal.SIGINT:        # Windows cannot send one; the fake tool looks for this
            write(os.path.join(FLAGS, f"interrupt-{self.pid}"), "")
            return
        super().send_signal(sig)


FAKE_SUBPROCESS = types.SimpleNamespace(**{k: getattr(subprocess, k) for k in subprocess.__all__})
FAKE_SUBPROCESS.Popen = FakePopen
FAKE_SUBPROCESS.run = lambda cmd, *a, **k: subprocess.run(_checked(cmd), *a, **k)


@atexit.register
def _clean_up():
    for proc in PROCS:
        if proc.poll() is None:
            subprocess.Popen.kill(proc)
            proc.wait(5)
    shutil.rmtree(TMP, ignore_errors=True)


def command_with(text, start=0):
    return next((c for c in COMMANDS[start:] if any(text in part for part in c)
                 and "--dump-single-json" not in c and "-j" not in c), [])


def option(cmd, flag):
    return [cmd[i + 1] for i, a in enumerate(cmd[:-1]) if a == flag]


# ------------------------------------------------------------------ the staged server.py, taken apart
with open(SERVER, encoding="utf-8") as _fh:
    TREE = ast.parse(_fh.read())
DEFS = {}
for _node in TREE.body:
    if isinstance(_node, (ast.FunctionDef, ast.ClassDef)):
        DEFS[_node.name] = _node
    elif isinstance(_node, (ast.Import, ast.ImportFrom)):
        for _a in _node.names:
            DEFS.setdefault((_a.asname or _a.name).split(".")[0], _node)
    elif isinstance(_node, (ast.Assign, ast.AnnAssign)):
        for _t in (_node.targets if isinstance(_node, ast.Assign) else [_node.target]):
            if isinstance(_t, ast.Name):
                DEFS.setdefault(_t.id, _node)
IN_SERVER = "execute_download_task" in DEFS
MODULES_SRC = None
if not IN_SERVER:
    MODULES_SRC = next((os.path.join(d, "modules") for d in PLACES
                        if os.path.isfile(os.path.join(d, "modules", "downloads", "module.json"))), None)
    if MODULES_SRC is None:
        sys.exit("FAIL no download code in server.py and no modules/downloads in " + ", ".join(PLACES))
print("downloads are in " + ("server.py" if IN_SERVER else os.path.join(MODULES_SRC, "downloads")))


def names_in(nodes):
    return {n.id for node in nodes if node is not None for n in ast.walk(node)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}


class Pieces(dict):
    """A namespace that takes what it needs out of server.py: a name that is set beforehand is a fake and stays."""

    def want(self, *names):
        for name in names:
            if name in self or name not in DEFS:
                continue
            node = DEFS[name]
            later = []
            if isinstance(node, ast.FunctionDef):
                now = node.decorator_list + node.args.defaults + node.args.kw_defaults
                later = node.body
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                now = []
            else:
                now = [node]
            self.want(*sorted(names_in(now) - {name}))
            if name not in self:
                exec(compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec"), self)
            self.want(*sorted(names_in(later)))

    def run(self, node):
        """One top-level statement of server.py."""
        self.want(*sorted(names_in([node])))
        exec(compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec"), self)


def top_level_calls(name):
    """server.py's top-level statements that call `name` ("load_state" or "RESTART.add_probe")."""
    return [n for n in TREE.body if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)
            and ast.unparse(n.value.func) == name]


ROUTES = {
    ("POST", "/api/download"), ("GET", "/api/tasks"), ("GET", "/api/pipes"),
    ("POST", "/api/task/<task_id>/terminate"), ("POST", "/api/task/<task_id>/dismiss"),
    ("POST", "/api/task/<task_id>/prioritize"), ("POST", "/api/pipe/<category>/purge"),
    ("GET", "/api/downloads/tool-updates"), ("POST", "/api/downloads/tool-updates/check"),
    ("GET", "/api/downloads/tool-health"), ("GET", "/api/downloads/cookies"),
    ("POST", "/api/downloads/cookies/<site>"), ("POST", "/api/music/sync"), ("GET", "/api/music/task/<task_id>"),
}
ROUTE_FUNCTIONS = [n.name for n in TREE.body if isinstance(n, ast.FunctionDef) for d in n.decorator_list
                   if isinstance(d, ast.Call) and ast.unparse(d.func) == "app.route"
                   and d.args[0].value in {rule for _m, rule in ROUTES}]
SITES = ("youtube", "twitter", "pixiv", "danbooru", "civitai", "patreon", "bluesky", "deviantart", "discord",
         "bilibili", "instagram")
USERS = {"ann": {"username": "ann", "role": "admin"}, "gus": {"username": "gus", "role": "guest"}}


class FakeUpdater:
    """Stands in for tool_updater's ToolUpdater: its thread asks PyPI and runs pip."""

    def __init__(self):
        self._run_lock = threading.Lock()
        self.calls = []

    def before_launch(self, cmd, *args, **kwargs):
        self.calls.append(("launch", cmd[3] if len(cmd) > 3 else ""))

    def download_failed(self, cmd):
        self.calls.append(("failed", cmd[3] if len(cmd) > 3 else ""))

    def request_check(self):
        self.calls.append(("check",))

    def snapshot(self):
        return {"tools": {"yt-dlp": {"version": "1"}}}

    def start(self):
        self.calls.append(("start",))


class Life:
    """One life of the server on the app folder `base`: made, started, told to stop. A second one on the same folder
    is the process after a restart."""

    def __init__(self, base, with_module=True):
        from flask import Flask, request
        self.base = base
        self.downloads = os.path.join(base, "downloads")
        for site in SITES:
            os.makedirs(os.path.join(self.downloads, site), exist_ok=True)
        self.library = []               # what the library heard of finished downloads, in order
        self.switches = {"stitch": True, "dedup": True, "scan_fails": False}
        self.catalog = {"songs": [], "playlists": []}
        self.sources = {}
        self.exits = []
        self.loaded = False
        self.events = []                # what the server announced to the modules
        self.log = []
        self.restart = graceful_restart.RestartCoordinator(
            exit_fn=lambda: self.exits.append(time.time()), state_dir=base, poll_s=0.05, log=lambda text: None)
        self.app = Flask("downloads_check")
        self.host = None

        def scan(folder, since):
            self.library.append(("scan", self.rel(folder), since))
            if self.switches["scan_fails"]:
                raise RuntimeError("the library is broken")
            return [{"root": "downloads", "path": self.rel(os.path.join(d, f))}
                    for d, _dirs, files in os.walk(folder) for f in sorted(files)
                    if not f.startswith(".") and os.stat(os.path.join(d, f)).st_mtime >= since - 1]

        def stitch(paths, then=None):
            self.library.append(("stitch", paths))
            if then:
                then()

        def note(what):
            return lambda *args: self.library.append((what, *args))

        class Sources:
            get = staticmethod(self.sources.get)

            @staticmethod
            def put(key, **values):
                self.sources.setdefault(key, {}).update(values)

        self.music = {"music.catalog": lambda: (self.catalog, False), "music.sources": lambda: Sources}
        self.config = {"pipeline_wait_seconds": {s: 0 for s in SITES}, "max_displayed_tasks_per_pipe": 5,
                       "youtube_playlist_sleep": {"min_seconds": 0, "max_seconds": 0, "threshold_count": 100,
                                                  "window_minutes": 60}}
        write(os.path.join(base, "config.json"), json.dumps(self.config))
        self.core = core = Pieces({
            "__name__": "downloads_check_server", "__file__": os.path.join(base, "server.py"),
            "__builtins__": builtins, "app": self.app, "BASE_DIR": base, "DOWNLOADS_DIR": self.downloads,
            "CONFIG": self.config, "RESTART": self.restart, "SHUTTING_DOWN": threading.Event(),
            "get_authenticated_user": lambda: USERS.get(request.headers.get("Remote-User", "")),
            "get_sso_user": lambda: USERS.get(request.headers.get("X-Sso-User", "")),
            "resolve_media_path": lambda root, rel: os.path.join(self.downloads, *rel.split("/")),
            # the library's side of a finished download
            "scan_new_media_since": scan, "record_download_volume": note("volume"),
            "recent_media_store": types.SimpleNamespace(record_recent_media=lambda _b, p: note("recent")(p)),
            "invalidate_media_caches": note("caches"), "stitch_after_download": stitch,
            "twitter_stitch_enabled": lambda: self.switches["stitch"],
            "image_dedup_enabled": lambda: self.switches["dedup"], "image_dedup_after_download": note("dedup"),
            "_video_trim": types.SimpleNamespace(enqueue_paths=note("trim")),
            # what else the kept functions look at
            "_stereo3d_stepping": threading.Event(), "genre_map_building": lambda: False,
            "compute_downloaded_bytes_since": lambda seconds: 1234, "_dimensions_run": {"running": False},
        })
        if IN_SERVER:
            core["subprocess"] = FAKE_SUBPROCESS
            core.want(*ROUTE_FUNCTIONS, "start_pipeline_workers", "load_state", "count_items_last_minutes")
            self.d = core
        elif with_module:
            self.d = self._load_module()
        else:
            self.d = None
            self._make_host({})
            self.host.load_all()
        core.want("handle_shutdown_signal", "downloads_busy", "settings_stats")
        for node in top_level_calls("RESTART.add_probe"):
            if node.value.args[0].value in ("downloads", "other"):
                core.run(node)
        if self.d is not None:
            self.real_updater = self.d["TOOL_UPDATER"]
            self.updater = self.d["TOOL_UPDATER"] = FakeUpdater()

    def _make_host(self, exports):
        import module_host
        import module_manager as mm
        mm.INSTALL_DIR = os.path.join(self.base, "web", "js", "modules")
        mm.PREVIOUS_DIR = os.path.join(mm.INSTALL_DIR, ".previous")
        mm.REMOVED_DIR = os.path.join(mm.INSTALL_DIR, ".removed")
        mm.SERVER_INSTALL_DIR = os.path.join(self.base, "server_modules")
        # the two sections this module adds to, with one of the fields that stay the server's in each
        self.schema = [{"id": "general", "title": "General", "fields": [
                            {"key": "max_recent_media_items", "type": "int", "label": "x"},
                            {"key": "trash_purge_days", "type": "int", "label": "x"}]},
                       {"id": "downloads", "title": "Download behaviour", "fields": [
                            {"key": "image_dedup.enabled", "type": "bool", "label": "x"}]}]
        self.setting_checks = []
        self.host = self.core["MODULES"] = module_host.Host(
            self.app, self.base, exports=exports, restart=self.restart, log=self.log.append,
            settings=module_host.Settings(self.schema, dict(self.config), self.config, {}, self.setting_checks))
        self.host.provided.update(self.music)       # what the music module offers
        tell = self.host.emit
        self.host.emit = lambda event, *args: (self.events.append((event, *args)), tell(event, *args))
        return module_host, mm

    def _load_module(self):
        with open(os.path.join(MODULES_SRC, "downloads", "server", "__init__.py"), encoding="utf-8") as fh:
            asked = next(ast.literal_eval(n.value) for n in ast.parse(fh.read()).body if isinstance(n, ast.Assign)
                         and getattr(n.targets[0], "id", "") == "NAMES")
        # only what server.py really exports: a name missing there is refused by the host, as in the real server
        exported = {k.value: v for n in ast.walk(TREE) if isinstance(n, ast.keyword) and n.arg == "exports"
                    and isinstance(n.value, ast.Dict) for k, v in zip(n.value.keys, n.value.values)}
        exports = {}
        for name in asked:
            if name in exported:
                self.core.want(*names_in([exported[name]]))
                exports[name] = eval(compile(ast.Expression(exported[name]), SERVER, "eval"), self.core)
        module_host, mm = self._make_host(exports)
        if not mm.server_installed().get("downloads"):
            mm.install_local("downloads", source_dir=MODULES_SRC)
        self.host.load_all()
        if not self.host.running("downloads"):
            sys.exit(f"FAIL the downloads module did not load: {self.host.loaded.get('downloads')}")
        d = sys.modules[module_host.package_name("downloads")].__dict__
        d["subprocess"] = FAKE_SUBPROCESS
        return d

    def load(self):
        """Reads tasks.json, as the start does first; the workers do not run yet."""
        if self.loaded:
            return
        self.loaded = True
        if IN_SERVER:
            for node in top_level_calls("load_state"):
                self.core.run(node)
        else:
            self.d["load_queue"]()

    def start(self):
        """What the real server does once everything is defined."""
        if self.host is not None:
            self.host.start()
            return
        self.load()
        calls = [n for name in ("start_pipeline_workers", "TOOL_UPDATER.start") for n in top_level_calls(name)]
        for node in sorted(calls, key=lambda n: n.lineno):
            self.core.run(node)

    def stop(self):
        """SIGTERM, as the handler gets it. True when it ended the process."""
        try:
            self.core["handle_shutdown_signal"](signal.SIGTERM, None)
        except SystemExit:
            return True
        return False

    def rel(self, path):
        return os.path.relpath(path, self.downloads).replace(os.sep, "/")

    # ---- over HTTP
    def http(self, method, path, body=None, user="ann", sso=False, **kwargs):
        headers = {"Remote-User": user} if user else {}
        if sso:
            headers["X-Sso-User"] = user
        if body is not None:
            kwargs["json"] = body
        r = self.app.test_client().open(path, method=method, headers=headers, **kwargs)
        return r.status_code, r.get_json(silent=True)

    def add(self, url, **kwargs):
        code, data = self.http("POST", "/api/download", {"url": url}, **kwargs)
        return data["task_id"] if code == 200 else f"refused {code}: {data}"

    def tasks(self):
        return {t["id"]: t for t in self.http("GET", "/api/tasks")[1]}

    def task(self, tid):
        return self.tasks().get(tid) or {}

    def finished(self, tid):
        """The task once it is finished and its worker has handed the files on."""
        until(lambda: self.task(tid).get("status") in ("Completed", "Failed", "Terminated", None))
        return self.task(tid)

    def running(self, tid):
        """True once the task runs and its tool has said something."""
        return bool(until(lambda: self.task(tid).get("status") == "Running" and self.task(tid).get("logs")))

    def heard(self, since=0):
        return [entry[0] for entry in self.library[since:]]

    def saved(self):
        """tasks.json, read under the lock save_state() writes under: Windows refuses to replace a file somebody has
        open, and save_state() does not try twice, so a look at the wrong moment would lose the last save."""
        with self.d["_state_file_lock"], open(os.path.join(self.base, "tasks.json"), encoding="utf-8") as fh:
            return {t["id"]: t for t in json.load(fh)}


def app_folder(name):
    base = os.path.join(TMP, name)
    write(os.path.join(base, "PixivUtil2", "PixivUtil2.py"), PIXIV)
    write(os.path.join(base, "youtube_music_extractor.py"), EXTRACTOR)
    for script in ("youtube_music_hook.py", "youtube_rate_limit_guard.py"):
        if IN_SERVER:                   # the module brings its own; the app folder has none then
            shutil.copy(next(p for p in (os.path.join(d, script) for d in PLACES) if os.path.isfile(p)), base)
    return base


# ------------------------------------------------------------------ 1. the routes and who may use them
def routes_and_access(life):
    rules = {(m, r.rule) for r in life.app.url_map.iter_rules() for m in r.methods - {"HEAD", "OPTIONS"}
             if r.rule not in ("/static/<path:filename>", "/api/settings/stats")}
    check("the 14 routes are there, and no other", rules == ROUTES, rules ^ ROUTES)
    if not IN_SERVER:
        check("server.py has none of them left", not ROUTE_FUNCTIONS, ROUTE_FUNCTIONS)
    for method, rule in sorted(ROUTES, key=lambda r: r[1]):
        path = rule.replace("<task_id>", "nope").replace("<category>", "nope").replace("<site>", "nope")
        body = {} if method == "POST" else None
        got = [life.http(method, path, body, user=u)[0] for u in (None, "gus", "ann")]
        check(f"{method} {rule}: signed out 401, guest 403, admin let in",
              got[:2] == [401, 403] and got[2] not in (401, 403, 405, 500), got)
    check("none of those requests queued anything", life.tasks() == {}, life.tasks())


# ------------------------------------------------------------------ 2. queueing, with the workers not started yet
def queueing(life):
    links = {
        "https://www.youtube.com/watch?v=xxxxxxxxxxx": "youtube", https("youtu.be/xxxxxxxxxxx"): "youtube",
        "https://x.com/someone/status/1": "twitter", "@someone": "twitter", https("vxtwitter.com/a/status/2"): "twitter",
        "https://www.instagram.com/max.com/": "instagram", "https://www.pixiv.net/en/users/11": "pixiv",
        https("danbooru.donmai.us/posts/1"): "danbooru", https("civitai.com/images/1"): "civitai",
        https("www.patreon.com/someone"): "patreon", https("bsky.app/profile/a.b"): "bluesky",
        https("www.deviantart.com/someone"): "deviantart", https("discord.com/channels/1/2"): "discord",
        https("www.bilibili.com/video/BV1"): "bilibili", "b23.tv/abc": "bilibili",
    }
    got = {url: (life.http("POST", "/api/download", {"url": url})[1] or {}).get("category") for url in links}
    check("each link goes to its site's pipeline", got == links, {u: c for u, c in got.items() if links[u] != c})
    n = len(life.tasks())
    check("one task for each", n == len(links), n)
    for label, url in (("nothing", ""), ("an option for the tool", "--exec=rm x.com"),
                       ("a short option", "-x.com"), ("two words", "https://x.com/a b"),
                       ("a line break", "https://x.com/a\n--exec"), ("another scheme", "file:///x.com"),
                       ("an unknown site", "https://example.com/a")):
        code, data = life.http("POST", "/api/download", {"url": url})
        check(f"refused with a reason: {label}", code == 400 and data.get("error"), (code, data))
    code, _ = life.http("POST", "/api/download", data="not json", content_type="text/plain")
    check("refused: a body that is not JSON", code == 400, code)
    check("a refused link leaves no task", len(life.tasks()) == n, len(life.tasks()))

    code, data = life.http("POST", "/api/download", {"url": "yt-dual/" + https("youtu.be/xxxxxxxxxxx")})
    check("yt-dual/ is refused from an API key", code == 400 and "API" in data["error"], (code, data))
    code, data = life.http("POST", "/api/download", {"url": "yt-dual/https://x.com/a/status/1"}, sso=True)
    check("yt-dual/ is refused for another site", code == 400 and "YouTube" in data["error"], (code, data))
    dual = life.add("yt-dual: youtu.be/yyyyyyyyyyy", sso=True)
    check("yt-dual/ from the web page keeps its prefix", life.task(dual).get("url") == "yt-dual/" + https("youtu.be/yyyyyyyyyyy"),
          life.task(dual))

    task = next(t for t in life.tasks().values() if t["url"] == "@someone")
    check("a new task: queued, with every field the page reads",
          task["status"] == "Queued" and task["progress"] == "0%" and task["logs"] == [] and task["started_at"] is None
          and task["completed_at"] is None and task["media_path"] is None and time.time() - task["created_at"] < 60, task)
    check("the state file holds the same tasks", life.saved() == life.tasks())

    code, pipes = life.http("GET", "/api/pipes")
    tw = pipes["twitter"]
    check("pipes: every site, with what waits", sorted(pipes) == sorted(SITES) and tw["queued"] == 3
          and [t["url"] for t in tw["upcoming_tasks"]] == ["https://x.com/someone/status/1", "@someone",
                                                          https("vxtwitter.com/a/status/2")], tw)
    check("pipes: the fields of one", set(tw) == {"queued", "rate_mbps", "items_per_hr", "total_mb", "current_task",
                                                 "upcoming_tasks", "weekly_usage"} and tw["current_task"] is None, tw)
    check("pipes: this week's use is counted", tw["weekly_usage"] == 3 and pipes["pixiv"]["weekly_usage"] == 1, tw)
    check("the use is kept on disk", os.path.isfile(os.path.join(life.base, "pipeline_usage.json")))
    life.config["max_displayed_tasks_per_pipe"] = 2
    check("pipes: no more tasks listed than the setting says",
          len(life.http("GET", "/api/pipes")[1]["twitter"]["upcoming_tasks"]) == 2)
    life.config["max_displayed_tasks_per_pipe"] = 5

    ids = {t["url"]: t["id"] for t in life.tasks().values()}
    last = ids[https("vxtwitter.com/a/status/2")]
    code, _ = life.http("POST", f"/api/task/{last}/prioritize")
    order = [t["id"] for t in life.http("GET", "/api/pipes")[1]["twitter"]["upcoming_tasks"]]
    check("prioritize puts a task first and loses none", code == 200 and order[0] == last and len(order) == 3, order)
    check("dismiss: only a finished task", life.http("POST", f"/api/task/{last}/dismiss")[0] == 409)
    code, _ = life.http("POST", f"/api/task/{last}/terminate")
    check("terminate a waiting task", code == 200 and life.task(last)["status"] == "Terminated"
          and life.saved()[last]["status"] == "Terminated", life.task(last))
    check("... which can no longer be prioritized", life.http("POST", f"/api/task/{last}/prioritize")[0] == 400)
    code, _ = life.http("POST", f"/api/task/{last}/dismiss")
    check("dismiss takes it off the list and the file", code == 200 and last not in life.tasks()
          and last not in life.saved())
    for action in ("terminate", "dismiss"):
        check(f"{action}: an unknown task is a 404", life.http("POST", f"/api/task/nope/{action}")[0] == 404)
    check("purge: an unknown pipeline is a 404", life.http("POST", "/api/pipe/nope/purge")[0] == 404)
    for site in SITES:
        life.http("POST", f"/api/pipe/{site}/purge")
    left = [t for t in life.tasks().values() if t["status"] != "Terminated"]
    pipes = life.http("GET", "/api/pipes")[1]
    check("purge ends all that waits", not left and not any(p["queued"] for p in pipes.values()), left)
    check("nothing ran before the start", COMMANDS == [] and life.library == [], COMMANDS)


# ------------------------------------------------------------------ 3. running downloads
def twitter_and_library(life):
    updater = life.real_updater
    check("the tool updater keeps its file in the app folder",
          updater.state_path == os.path.join(life.base, "tool_updates.json"), updater.state_path)
    check("... and follows the setting", updater.enabled() is True
          and not life.config.__setitem__("tool_auto_update", False) and updater.enabled() is False)
    life.start()
    check("the start starts the tool updater", ("start",) in life.updater.calls, life.updater.calls)
    workers = {t.name for t in threading.enumerate()}
    check("one worker for each site", {f"pipe-{s}" for s in SITES} <= workers, workers)

    began = time.time()
    tid = life.add("https://x.com/okone/status/1")
    task = life.finished(tid)
    check("a download runs and completes", task.get("status") == "Completed" and task["progress"] == "100% Finished", task)
    check("... with its times", began - 1 <= task["started_at"] <= task["completed_at"] <= time.time() + 1, task)
    check("... its place", task["media_path"] == "twitter", task["media_path"])
    check("... and the tool's words in its log", any("50.0%" in line for line in task["logs"]), task["logs"])
    check("the file is there", os.path.isfile(os.path.join(life.downloads, "twitter", "@okone", "200_1.jpg")))
    until(lambda: "trim" in life.heard())
    heard = life.heard()
    check("the library hears of it, step by step in this order",
          heard == ["scan", "recent", "volume", "caches", "stitch", "dedup", "trim"], heard)
    if not IN_SERVER:
        until(lambda: life.events)
        check("... and then the modules do", life.events == [
            ("download.finished", "twitter", [{"root": "downloads", "path": "twitter/@okone/200_1.jpg"}])], life.events)
    entries = {e[0]: e[1:] for e in life.library}
    paths = [{"root": "downloads", "path": "twitter/@okone/200_1.jpg"}]
    check("... looking only at its own folder, since its own start",
          entries["scan"] == ("twitter", task["started_at"]), entries["scan"])
    check("... each step with the new files", entries["recent"] == entries["stitch"] == entries["dedup"]
          == entries["trim"] == (paths,), entries)
    check("... and their size", entries["volume"] == (10,), entries["volume"])
    check("the tool updater is asked before a tool is launched", ("launch", "gallery_dl") in life.updater.calls,
          life.updater.calls)
    check("the finished state is saved", until(lambda: life.saved().get(tid, {}).get("status") == "Completed"))
    pipe = life.http("GET", "/api/pipes")[1]["twitter"]
    check("the speed is read from the output", pipe["rate_mbps"] == 2.0 and pipe["items_per_hr"] > 0, pipe)
    with life.d["task_lock"]:
        recent = life.d["count_items_last_minutes"](60)
    check("... and the item counted for the last hour", recent >= 1, recent)

    for stitch, dedup, want in ((False, True, ["dedup"]), (True, False, ["stitch"]), (False, False, [])):
        life.switches.update(stitch=stitch, dedup=dedup)
        mark = len(life.library)
        life.finished(life.add(f"https://x.com/ok{int(stitch)}{int(dedup)}/status/1"))
        until(lambda: "trim" in life.heard(mark))
        got = [h for h in life.heard(mark) if h in ("stitch", "dedup")]
        check(f"switches: joining {'on' if stitch else 'off'}, one copy {'on' if dedup else 'off'}", got == want, got)
    life.switches.update(stitch=True, dedup=True)

    life.switches["scan_fails"] = True
    task = life.finished(life.add("https://x.com/okbroken/status/1"))
    life.switches["scan_fails"] = False
    check("a library that fails does not fail the download", task["status"] == "Completed", task)

    mark, calls, told = len(life.library), len(life.updater.calls), len(life.events)
    task = life.finished(life.add("https://x.com/failone/status/1"))
    check("a failing tool: Failed, with its exit code", task["status"] == "Failed" and task["progress"] == "Exited code 4", task)
    check("... the updater hears of it", ("failed", "gallery_dl") in life.updater.calls[calls:], life.updater.calls[calls:])
    code, data = life.http("GET", "/api/downloads/tool-health")
    check("one failure is not yet a failing tool", code == 200 and data == {"tools": {}}, data)
    second = life.finished(life.add("https://x.com/failtwo/status/1"))
    data = life.http("GET", "/api/downloads/tool-health")[1]["tools"].get("gallery-dl") or {}
    check("two in a row are, with the error", data.get("failing") and data["failures"] == 2
          and data["task_id"] == second["id"] and "500" in data["error"], data)
    check("nothing of a failed download reaches the library", life.heard(mark) == [], life.heard(mark))
    check("... nor the modules", len(life.events) == told, life.events[told:])
    life.finished(life.add("https://x.com/okafter/status/1"))
    check("the worker carries on, and a success clears the warning",
          until(lambda: life.http("GET", "/api/downloads/tool-health")[1] == {"tools": {}}))

    begin = len(COMMANDS)
    task = life.finished(life.add("https://x.com/stallone/status/1"))
    check("two rate-limit waits with nothing in between: stopped", task["status"] == "Failed"
          and task["progress"].startswith("Rate limited with no progress"), task)
    check("... and its process ended", until(lambda: PROCS[-1].poll() is not None), COMMANDS[begin:])


def other_sites(life):
    def run(url, **kwargs):
        start, mark = len(COMMANDS), len(life.library)
        task = life.finished(life.add(url, **kwargs))
        if task.get("status") == "Completed":
            until(lambda: "trim" in life.heard(mark) or "scan" in life.heard(mark) and not life.library[-1][1])
        return task, [c for c in COMMANDS[start:]], life.heard(mark)

    site = lambda name: os.path.join(life.downloads, name)  # noqa: E731

    task, cmds, _ = run("@handle")
    check("twitter: @name is the account's media page", cmds[-1][-1] == "https://x.com/handle/media", cmds)
    task, cmds, _ = run(https("vxtwitter.com/okmirror/status/5"))
    check("twitter: a mirror's link is x.com's", cmds[-1][-1] == "https://x.com/okmirror/status/5", cmds)
    check("twitter: a folder for each account", f"base-directory={site('twitter')}" in cmds[-1]
          and 'directory=["@{author[name]}"]' in cmds[-1], cmds)
    check("twitter: no cookies option without a file", "--cookies" not in cmds[-1], cmds)

    task, cmds, heard = run("https://www.pixiv.net/en/users/11")
    check("pixiv: PixivUtil2 for an artist, in its own Python", cmds[-1][0].startswith(os.path.join(life.base, "PixivUtil2"))
          and cmds[-1][-4:] == ["-s", "1", "11", "-x"] and task["status"] == "Completed", (cmds, task))
    check("pixiv: no Twitter joining", "stitch" not in heard and "dedup" in heard, heard)
    task, cmds, _ = run("https://www.pixiv.net/artworks/22")
    check("pixiv: one work", cmds[-1][-4:] == ["-s", "2", "22", "-x"], cmds)
    task, cmds, _ = run("https://www.pixiv.net/tags/x")
    check("pixiv: anything else fails without starting a tool", task["status"] == "Failed" and not cmds, (task, cmds))

    for name, url, folder in (("danbooru", https("danbooru.donmai.us/posts?tags=x"), 'directory=["{search_tags}"]'),
                              ("bluesky", https("bsky.app/profile/a.b"), 'directory=["@{author[handle]}"]')):
        task, cmds, _ = run(url)
        check(f"{name}: its folders", task["status"] == "Completed" and folder in cmds[-1]
              and f"base-directory={site(name)}" in cmds[-1] and cmds[-1][-1] == url, cmds)
    task, cmds, _ = run(https("discord.com/channels/1/2"))
    check("discord: straight into its folder", option(cmds[-1], "--directory") == [site("discord")], cmds)

    task, cmds, _ = run("https://www.instagram.com/someone/")
    check("instagram without cookies: said so, no tool started", task["status"] == "Failed" and not cmds
          and "cookies_instagram.txt" in task["progress"], (task, cmds))
    for name, url in (("instagram", "https://www.instagram.com/someone/"), ("patreon", https("www.patreon.com/someone")),
                      ("deviantart", https("www.deviantart.com/someone")), ("twitter", "https://x.com/okc/status/1")):
        code, data = life.http("POST", f"/api/downloads/cookies/{name}",
                               data={"file": (io.BytesIO(b"# Netscape HTTP Cookie File\n"), "cookies.txt")})
        task, cmds, _ = run(url)
        check(f"{name}: the uploaded cookies are used", code == 200 and data["filename"] == f"cookies_{name}.txt"
              and option(cmds[-1], "--cookies") == [os.path.join(life.base, f"cookies_{name}.txt")]
              and task["status"] == "Completed", (code, data, cmds, task))

    task, cmds, _ = run(https("civitai.com/images/1"))
    check("civitai: asked first, then a folder of maker and model", "-j" in cmds[0]
          and f"base-directory={os.path.join(site('civitai'), 'maker____Model One')}" in cmds[1]
          and task["media_path"] == "civitai/maker____Model One", (cmds, task))

    task, cmds, _ = run(https("www.bilibili.com/video/BV1abc"))
    check("bilibili: a video by yt-dlp", cmds[-1][3] == "yt_dlp" and task["status"] == "Completed"
          and os.path.isfile(os.path.join(site("bilibili"), "Uploader", "Clip BV1abc [BV1abc].mp4")), (cmds, task))
    task, cmds, _ = run(https("www.bilibili.com/opus/99"))
    check("bilibili: pictures by gallery-dl", cmds[-1][3] == "gallery_dl"
          and f"base-directory={life.downloads}" in cmds[-1], cmds)
    task, cmds, _ = run(https("b23.tv/abc"))
    check("bilibili: a short link is followed", cmds[-1][-1] == https("www.bilibili.com/video/BV1short"), cmds)
    task, cmds, _ = run("https://evil.example/b23.tv/abc")
    check("bilibili: a look-alike is not fetched by the server", cmds[-1][-1] == "https://evil.example/b23.tv/abc"
          and not OUTSIDE, (cmds, OUTSIDE))


def extracted(life):
    try:
        with open(os.path.join(life.base, "extracted.jsonl"), encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]
    except OSError:
        return []


def no_extraction_running(life):
    """The task reads Completed a moment before its worker starts the thread, so the worker has to be done first."""
    until(lambda: not life.d["pipelines"]["youtube"].unfinished_tasks)
    return until(lambda: not any(t.name == "music-extract" for t in threading.enumerate()))


def youtube(life):
    yt = os.path.join(life.downloads, "youtube")
    archive = os.path.join(yt, ".yt_dlp_archive.txt")

    start = len(COMMANDS)
    task = life.finished(life.add("https://www.youtube.com/watch?v=vid00000001"))
    cmd = command_with("--download-archive", start)
    check("youtube: a video in its uploader's folder", task["status"] == "Completed"
          and task["media_path"] == "youtube/Kessler Line - Topic"
          and os.path.isfile(os.path.join(yt, "Kessler Line - Topic", "Clip vid00000001 [vid00000001].mp4")), task)
    check("youtube: resumes, remembers and stamps", {"--continue", "--embed-metadata", "--no-playlist"} <= set(cmd)
          and option(cmd, "--download-archive") == [archive], cmd)
    check("youtube: a single video never pauses", "--exec" not in cmd, cmd)
    check("youtube: a plain video is not turned into a song", no_extraction_running(life) and extracted(life) == [], extracted(life))

    task = life.finished(life.add("https://www.youtube.com/channel/UCchan"))
    guard = option(command_with("ddddddddddd", start), "--exec")
    check("youtube: a channel's folder, found through its tabs", task["media_path"] == "youtube/Chan"
          and os.path.isfile(os.path.join(yt, "Chan", "Clip ddddddddddd [ddddddddddd].mp4")), task)
    events = os.path.join(life.base, "youtube_download_events.json")
    check("youtube: the rate-limit guard runs and keeps its count in the app folder", len(guard) == 1
          and "youtube_rate_limit_guard.py" in guard[0] and os.path.isfile(events)
          and len(json.load(open(events, encoding="utf-8"))) == 1, (guard, os.listdir(life.base)))
    mark = len(COMMANDS)
    task = life.finished(life.add("https://www.youtube.com/channel/UCchan"))
    check("youtube: a list that is complete asks for no video", task["status"] == "Completed"
          and "already downloaded" in task["progress"] and not command_with("--download-archive", mark), task)

    task = life.finished(life.add("https://www.youtube.com/watch?v=gone"))
    check("youtube: a private video: Failed, with the site's reason", task["status"] == "Failed"
          and "Private video" in task["progress"] and task["skipped"] == {"private": 1}, task)
    task = life.finished(life.add("https://www.youtube.com/watch?v=age00000001"))
    check("youtube: a refused video is skipped, not a failure", task["status"] == "Completed"
          and task["skipped"] == {"age_restricted": 1} and "1 age-restricted" in task["progress"], task)

    # a playlist of three songs, one of which is stored already
    music = os.path.join(life.downloads, "youtube_music")
    stored = os.path.join(music, "Kessler Line", "Song A.opus")
    write(stored, "song a")
    importlib.import_module("youtube_music_extractor").record_song(life.downloads, "aaaaaaaaaaa", stored)
    with open(archive, "a", encoding="utf-8") as fh:
        fh.write("youtube aaaaaaaaaaa\n")
    mark = len(COMMANDS)
    link = "https://music.youtube.com/playlist?list=PLmix"
    task = life.finished(life.add(link))
    cmd = command_with("--download-archive", mark)
    asked = [a for a in cmd if a.startswith("https://")]
    check("music: only the songs that are missing are fetched", asked == [
        "https://www.youtube.com/watch?v=bbbbbbbbbbb", "https://www.youtube.com/watch?v=ccccccccccc"], asked)
    check("music: owner and playlist make the folder", task["media_path"] == "youtube/Owner/Mix 1", task)
    no_extraction_running(life)
    got = extracted(life)
    check("music: each video becomes a song as it lands, under its artist, linked into the playlist",
          [g[4] for g in got] == ["bbbbbbbbbbb", "ccccccccccc"]
          and all(os.path.normpath(g[1]) == os.path.join(music, "Kessler Line") and g[2].startswith("Song ")
                  and os.path.normpath(g[g.index("--link") + 1]) == os.path.join(music, "Owner", "Mix 1") for g in got), got)
    linked = os.path.join(music, "Owner", "Mix 1", "Song A.opus")
    check("music: the stored song is linked in, not stored twice", os.path.isfile(linked)
          and os.path.samefile(linked, stored), os.listdir(music))
    source = life.sources.get("downloads:youtube_music/Owner/Mix 1") or {}
    check("music: where the playlist came from is kept, in its order", source.get("url") == link
          and source.get("tracks") == ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"], source)

    count = len(extracted(life))
    life.finished(life.add("https://music.youtube.com/watch?v=song0000001"))
    until(lambda: len(extracted(life)) > count)
    no_extraction_running(life)
    got = extracted(life)[count:]
    check("music: a single song, by the pass after the download", len(got) == 1 and got[0][4] == "song0000001"
          and "--link" not in got[0] and "--keep-video" not in got[0], got)

    # both a song and a video
    count, mark = len(extracted(life)), len(COMMANDS)
    tid = life.add("yt-dual/https://www.youtube.com/playlist?list=PLdual", sso=True)
    task = life.finished(tid)
    cmd = command_with("--download-archive", mark)
    no_extraction_running(life)
    got = extracted(life)[count:]
    check("yt-dual: past the shared memory, every song again", task["status"] == "Completed"
          and len([a for a in cmd if a.startswith("https://")]) == 3
          and option(cmd, "--download-archive") == [os.path.join(yt, f".yt_dlp_archive.dual-{tid}.txt")], cmd)
    check("yt-dual: the videos are kept", len(got) >= 3 and all("--keep-video" in g for g in got), got)
    lines = open(archive, encoding="utf-8").read().split("\n")
    check("yt-dual: its memory joins the shared one, once",
          not os.path.exists(os.path.join(yt, f".yt_dlp_archive.dual-{tid}.txt"))
          and lines.count("youtube bbbbbbbbbbb") == 1, lines)


# ------------------------------------------------------------------ 4. music page, cookies, tools
def music_routes(life):
    playlist = {"id": "p1", "source": "youtube", "root": "downloads", "folder": "youtube_music/Owner/Old"}
    life.catalog = {"songs": [], "playlists": [playlist, {"id": "u1", "source": "user", "root": "", "folder": ""}]}
    for label, body, want in (("an unknown playlist", {"playlist": "nope"}, 404), ("a playlist of one's own", {"playlist": "u1"}, 404)):
        check(f"sync: {label} is a {want}", life.http("POST", "/api/music/sync", body)[0] == want)
    code, data = life.http("POST", "/api/music/sync", {"playlist": "p1"})
    check("sync: asks for the link when none is kept", code == 400 and data.get("need_url") is True, (code, data))
    code, data = life.http("POST", "/api/music/sync", {"playlist": "p1", "url": "https://example.com/?list=PLx"})
    check("sync: refuses another site's link", code == 400 and "need_url" not in data, (code, data))
    code, data = life.http("POST", "/api/music/sync", {"playlist": "p1", "url": "https://www.youtube.com/playlist?list=PLold"})
    link = "https://music.youtube.com/playlist?list=PLold"
    check("sync: queues the playlist as music, and keeps the link", code == 200 and data["url"] == link
          and life.task(data["task_id"]).get("category") == "youtube"
          and life.sources["downloads:youtube_music/Owner/Old"]["url"] == link, (code, data))
    life.finished(data["task_id"])
    code, snap = life.http("GET", f"/api/music/task/{data['task_id']}")
    check("sync: its state, without the log", code == 200 and snap["status"] == "Completed" and "logs" not in snap
          and set(snap) == {"id", "status", "progress", "created_at", "started_at", "completed_at", "skipped"}, snap)
    check("sync: an unknown task is a 404", life.http("GET", "/api/music/task/nope")[0] == 404)
    code, data = life.http("POST", "/api/music/sync", {"playlist": "p1"})
    check("sync: from then on without a link", code == 200 and data["url"] == link, (code, data))
    life.finished(data["task_id"])
    life.catalog = None
    check("sync: waits while the library is read", life.http("POST", "/api/music/sync", {"playlist": "p1"})[0] == 409)
    life.catalog = {"songs": [], "playlists": []}
    no_extraction_running(life)


def cookies_and_tools(life):
    def upload(site, content, name="cookies.txt"):
        return life.http("POST", f"/api/downloads/cookies/{site}", data={"file": (io.BytesIO(content), name)})[0]
    check("cookies: a site without any is a 404", upload("danbooru", b"x") == 404)
    got = [upload("youtube", b""), upload("youtube", b"x", "cookies.json"), upload("youtube", b"\xff\xfe\x00"),
           life.http("POST", "/api/downloads/cookies/youtube")[0], upload("youtube", b"x" * (16 * 1024 * 1024 + 1))]
    check("cookies: empty, not .txt, not text, none, too big", got == [400, 400, 400, 400, 413], got)
    path = os.path.join(life.base, "cookies_youtube.txt")
    check("cookies: a refused file is not written", not os.path.exists(path))
    row = ".youtube.com\tTRUE\t/\tTRUE\t%d\t%s\tsecret-value\n"
    far = int(time.time()) + 86400
    code = upload("youtube", (row % (far, "SAPISID")).encode())
    data = life.http("GET", "/api/downloads/cookies")[1]
    check("cookies: a signed-out YouTube file is seen as such", code == 200 and data["youtube"]["present"]
          and not data["youtube"]["signed_in"], data)
    upload("youtube", (row % (far, "SAPISID") + row % (far, "LOGIN_INFO")).encode())
    data = life.http("GET", "/api/downloads/cookies")[1]
    check("cookies: a signed-in one too", data["youtube"]["signed_in"] is True, data)
    check("cookies: what each site has", {s: v["present"] for s, v in data["sites"].items()} == {
        "youtube": True, "twitter": True, "patreon": True, "deviantart": True, "instagram": True, "bilibili": False}, data)
    check("cookies: never a value in an answer", "secret-value" not in json.dumps(data))
    if os.name == "posix":
        check("cookies: readable by the server alone", os.stat(path).st_mode & 0o777 == 0o600, oct(os.stat(path).st_mode))
    check("cookies: no temporary file left", not [f for f in os.listdir(life.base) if f.startswith(".cookies-")])
    check("tools: their state", life.http("GET", "/api/downloads/tool-updates") == (200, life.updater.snapshot()))
    code, data = life.http("POST", "/api/downloads/tool-updates/check")
    check("tools: look for updates now", code == 200 and life.updater.calls[-1] == ("check",), life.updater.calls[-1:])


# ------------------------------------------------------------------ 5. while one runs, and terminate
def while_running(life):
    held = life.add("https://x.com/hold1/status/1")
    after = life.add("https://x.com/okqueued/status/1")
    check("a long download runs", life.running(held), life.task(held))
    check("... and the next of its site waits", life.task(after)["status"] == "Queued", life.task(after))
    other = life.finished(life.add(https("bsky.app/profile/parallel")))
    check("... while another site's goes through", other["status"] == "Completed", other)
    pipe = life.http("GET", "/api/pipes")[1]["twitter"]
    check("pipes: what runs and what waits", (pipe["current_task"] or {}).get("id") == held and pipe["queued"] == 1
          and [t["id"] for t in pipe["upcoming_tasks"]] == [after], pipe)
    check("the cover job is told that downloads run", life.core["downloads_busy"]() is True)
    code, stats = life.http("GET", "/api/settings/stats")
    check("the settings page's numbers", code == 200 and stats["task_statuses"].get("Running") == 1
          and stats["pipelines"]["twitter"]["queued"] == 1 and stats["youtube_cookies"]["signed_in"] is True
          and stats["volume_24h_bytes"] == 1234 and "dimensions" in stats, stats)
    proc = life.d["running_processes"][held]
    code, _ = life.http("POST", f"/api/task/{held}/terminate")
    check("terminate ends the process", code == 200 and until(lambda: proc.poll() is not None), proc.poll())
    check("... and the next one follows", life.finished(after)["status"] == "Completed", life.task(after))
    check("a terminated task stays Terminated, not Failed", life.task(held)["status"] == "Terminated", life.task(held))
    check("the cover job is told when all is done", until(lambda: life.core["downloads_busy"]() is False))


# ------------------------------------------------------------------ 6. safe restart
def blockers(life):
    return {b["what"]: b["items"] for b in life.restart.blockers()}


def safe_restart(life):
    check("nothing runs: nothing holds a restart", blockers(life) == {}, blockers(life))
    with life.updater._run_lock:
        seen = [i for items in blockers(life).values() for i in items]
        check("a tool update holds a restart", any("tool update" in i for i in seen), seen)

    held = life.add("https://x.com/hold2/status/1")
    waiting = life.add("https://x.com/okwaiting/status/1")
    life.running(held)
    seen = blockers(life).get("downloads") or []
    check("a running download holds a restart, a waiting one does not", len(seen) == 1 and "hold2" in seen[0], seen)
    limited = life.add(https("danbooru.donmai.us/limit1"))
    until(lambda: any("(rate limit)" in line for line in life.task(limited).get("logs") or []))
    seen = blockers(life).get("downloads") or []
    check("one asleep on a rate limit does not", len(seen) == 1 and "hold2" in seen[0], seen)
    life.http("POST", f"/api/task/{limited}/terminate")

    life.restart.request(by="check")
    until(lambda: life.restart.status()["waiting_on"])
    release("hold2")
    task = life.finished(held)
    check("draining: what runs is let finish", task["status"] == "Completed", task)


def drain_then_cancel(base):
    """A drain that is called off, on a life of its own: held workers go on."""
    life = Life(base)
    life.start()
    held = life.add("https://x.com/hold3/status/1")
    waiting = life.add("https://x.com/okheld/status/1")
    life.running(held)
    life.restart.request(by="check")
    fresh = life.add(https("bsky.app/profile/fresh"))
    check("draining: a new link is still taken", life.task(fresh).get("status") == "Queued", life.task(fresh))
    time.sleep(0.4)
    check("... but not started, on a free pipeline either", life.task(fresh)["status"] == "Queued", life.task(fresh))
    check("... and it is in the state file", life.saved().get(fresh, {}).get("status") == "Queued")
    check("the restart waits", life.restart.status()["state"] == "draining" and not life.exits, life.restart.status())
    check("called off", life.restart.cancel(by="check") is True)
    check("... held work starts", life.finished(fresh)["status"] == "Completed", life.task(fresh))
    release("hold3")
    check("... and what waited behind the long one", life.finished(waiting)["status"] == "Completed", life.task(waiting))
    return life


# ------------------------------------------------------------------ 7. shutdown and the next life
def restart_cycle(base):
    life = Life(base)
    life.start()
    done = life.add(https("bsky.app/profile/done"))
    life.finished(done)
    failed = life.add(https("bsky.app/profile/fail3"))
    life.finished(failed)
    held = life.add(https("bsky.app/profile/hold4"))
    behind = life.add(https("bsky.app/profile/okbehind"))
    video = life.add("https://www.youtube.com/watch?v=hold0000005")
    before = life.add("https://x.com/hold6/status/1")
    limited = life.add("https://x.com/limit2/status/1")
    release("hold6")
    life.finished(before)
    queued = life.add("https://x.com/okafterlimit/status/1")
    ready = life.running(held) and life.running(video) and until(
        lambda: any("(rate limit)" in line for line in life.task(limited).get("logs") or []))
    check("shutdown: two run, one sleeps off a rate limit, two wait", ready
          and life.task(behind)["status"] == life.task(queued)["status"] == "Queued", life.tasks())
    procs = dict(life.d["running_processes"])
    began = time.time()
    check("the handler ends the process", life.stop())
    took = time.time() - began
    check("... well inside systemd's 30 seconds", took < 15, took)
    check("the workers were told", life.core["SHUTTING_DOWN"].is_set())
    check("no tool is left running", len(procs) == 3 and until(lambda: all(p.poll() is not None for p in procs.values())),
          {k: p.poll() for k, p in procs.items()})
    time.sleep(0.5)                     # the workers see their tools die and save once more: that must not undo it
    kept = life.saved()
    check("all that ran or waited is Queued in the file, never Failed",
          all(kept[t]["status"] == "Queued" for t in (held, behind, video, limited, queued)),
          {t: v["status"] for t, v in kept.items()})
    check("what was finished stays finished", kept[done]["status"] == "Completed" and kept[failed]["status"] == "Failed")
    check("the sleeping one keeps its position and its time", kept[limited].get("resume_cursor") == "cursor=2_123/ab"
          and 500 < kept[limited].get("resume_not_before", 0) - time.time() < 700, kept[limited])
    check("the others have neither", not any("resume_cursor" in kept[t] or "resume_not_before" in kept[t]
                                             for t in (held, behind, video, queued)))

    # the reset comes in a few seconds instead of ten minutes (counted from when the next life is ready to start)
    state = os.path.join(base, "tasks.json")
    tasks = list(kept.values())
    # ... and the file has the one queued later first: the sleeper must get its pipeline back all the same
    tasks.sort(key=lambda t: t["id"] != queued)
    write(state, json.dumps(tasks))
    with open(state, "rb") as fh:
        written = fh.read()
    release("hold4")
    release("hold0000005")
    start = len(COMMANDS)
    life = Life(base)
    with open(state, "rb") as fh:
        check("making the next life does not touch the state file", fh.read() == written)
    next(t for t in tasks if t["id"] == limited)["resume_not_before"] = time.time() + 4
    write(state, json.dumps(tasks))
    life.start()
    check("the next life has every task, under its old id", set(life.tasks()) == set(kept), set(life.tasks()) ^ set(kept))
    until(lambda: life.task(limited).get("waiting_for_rate_limit"))
    task = life.task(limited)
    check("the sleeper waits for the reset, still Queued", task["status"] == "Queued"
          and task["progress"].startswith("Waiting for the rate limit until") and life.task(queued)["status"] == "Queued",
          (task, life.task(queued)))
    check("... and cannot be queued twice", life.http("POST", f"/api/task/{limited}/prioritize")[0] == 400)
    check("... and does not hold a restart", not any("limit2" in i for i in blockers(life).get("downloads") or []))
    result = {t: life.finished(t)["status"] for t in (held, behind, video, limited, queued)}
    check("all of them are finished now", set(result.values()) == {"Completed"}, result)
    cmd = command_with("limit2", start)
    check("the sleeper went on from its position", "cursor=2_123/ab" in option(cmd, "-o"), cmd)
    order = [c[-1] for c in COMMANDS[start:] if "x.com" in c[-1]]
    check("... before the one queued behind it", order == ["https://x.com/limit2/status/1",
                                                           "https://x.com/okafterlimit/status/1"], order)
    task = life.task(limited)
    check("... and carries nothing of it on", not {"resume_cursor", "resume_not_before", "waiting_for_rate_limit"} & set(task),
          task)
    until(lambda: life.saved()[queued]["status"] == "Completed")
    return life


def drained_exit(base):
    """The whole way: drain, exit, SIGTERM, next life."""
    life = Life(base)
    life.start()
    held = life.add("https://x.com/hold7/status/1")
    waiting = life.add("https://x.com/okseven/status/1")
    life.running(held)
    life.restart.request(by="check")
    until(lambda: life.restart.status()["waiting_on"])
    release("hold7")
    check("drained: the server is told to end", until(lambda: life.exits), life.restart.status())
    time.sleep(0.3)
    check("... with the next download not started", life.task(waiting)["status"] == "Queued"
          and life.task(held)["status"] == "Completed", life.tasks())
    life.stop()
    life = Life(base)
    life.start()
    check("... and it runs in the next life", life.finished(waiting)["status"] == "Completed", life.task(waiting))
    life.stop()


def odd_state_files():
    base = app_folder("odd")
    write(os.path.join(base, "tasks.json"), "{ not json")
    life = Life(base)
    life.start()
    check("a broken state file: an empty list, and downloads work", life.tasks() == {}
          and life.finished(life.add(https("bsky.app/profile/odd")))["status"] == "Completed", life.tasks())
    life.stop()


def before_the_queue_is_read(life):
    """The module's routes answer from the moment it is loaded; the queue of the last run is read at the start."""
    queue, tasks = life.host.get("downloads.queue"), life.host.get("downloads.tasks")
    check("not read yet: the tasks are unknown, not none", tasks() is None and tasks("twitter") is None, tasks())
    try:
        got = queue("https://x.com/a/status/1")
    except Exception as exc:
        got = exc
    check("not read yet: a module is told to try later", isinstance(got, RuntimeError), repr(got))
    code, data = life.http("POST", "/api/download", {"url": "https://x.com/a/status/1"})
    check("not read yet: a link is a 503 with a reason", code == 503 and data.get("error"), (code, data))
    life.catalog = {"songs": [], "playlists": [{"id": "p1", "source": "youtube", "root": "downloads", "folder": "f"}]}
    code, data = life.http("POST", "/api/music/sync", {"playlist": "p1", "url": "https://music.youtube.com/playlist?list=PLx"})
    check("not read yet: so is a playlist's Sync", code == 503 and data.get("error"), (code, data))
    life.catalog = {"songs": [], "playlists": []}
    check("not read yet: nothing was queued or written", life.http("GET", "/api/tasks") == (200, [])
          and not os.path.exists(os.path.join(life.base, "tasks.json")), os.listdir(life.base))
    life.load()
    check("read, and there was no file: no tasks", tasks() == [], tasks())


def services(life):
    """What other modules get: downloads.queue and downloads.tasks (the library sync lives on them)."""
    life.load()
    queue, tasks = life.host.get("downloads.queue"), life.host.get("downloads.tasks")
    tid, site = queue("https://www.pixiv.net/en/users/11")
    check("a module queues like the page", site == "pixiv" and life.task(tid).get("status") == "Queued"
          and life.saved()[tid]["url"] == "https://www.pixiv.net/en/users/11", life.task(tid))
    other, _site = queue("@someone")
    mine = next(t for t in tasks() if t["id"] == tid)
    check("tasks: at once, with these six fields and no more", mine == {
        "id": tid, "url": "https://www.pixiv.net/en/users/11", "category": "pixiv", "status": "Queued",
        "started_at": None, "completed_at": None}, mine)
    check("tasks: of one site when asked", [t["id"] for t in tasks("pixiv")] == [tid] and tasks("discord") == []
          and {t["id"] for t in tasks()} == {tid, other}, tasks())
    mine["status"] = "Completed"
    check("tasks: copies", life.task(tid)["status"] == "Queued")
    for label, url in (("an unknown site", "https://example.com/a"), ("an option", "--exec=x"), ("no text", None),
                       ("yt-dual/", "yt-dual/" + https("youtu.be/xxxxxxxxxxx")), ("yt-dual:", "yt-dual: youtu.be/xxxxxxxxxxx")):
        try:
            got = queue(url)
        except Exception as exc:
            got = exc
        check(f"a module's link is refused with ValueError: {label}", isinstance(got, ValueError) and str(got), repr(got))
    check("... and leaves no task", len(tasks()) == 2, tasks())
    for t in (tid, other):
        life.http("POST", f"/api/task/{t}/terminate")
        life.http("POST", f"/api/task/{t}/dismiss")


def services_after_a_restart(life):
    got = {t["id"]: t["status"] for t in life.host.get("downloads.tasks")()}
    check("tasks: the finished and the failed ones of the run before are there too",
          {"Completed", "Failed"} <= set(got.values()) and set(got) == set(life.tasks()), got)


def settings_fields(life):
    keys = {s["id"]: [f["key"] for f in s["fields"]] for s in life.schema}
    check("settings: the pauses stand first in Download behaviour, as they did", keys["downloads"] == [
        "pipeline_wait_seconds", "youtube_playlist_sleep.min_seconds", "youtube_playlist_sleep.max_seconds",
        "youtube_playlist_sleep.threshold_count", "youtube_playlist_sleep.window_minutes", "image_dedup.enabled"], keys)
    check("settings: the length of the site cards is second in General", keys["general"] == [
        "max_recent_media_items", "max_displayed_tasks_per_pipe", "trash_purge_days"], keys)

    def wrong(**new):
        new = {f"youtube_playlist_sleep.{k}": v for k, v in new.items()}
        return {k: v for asked, fn in life.setting_checks if set(asked) & set(new) for k, v in fn(new).items()}
    sleep = dict(life.config["youtube_playlist_sleep"])
    life.config["youtube_playlist_sleep"].update(min_seconds=10, max_seconds=20)
    got = [bool(wrong(min_seconds=21)), bool(wrong(max_seconds=9)), wrong(min_seconds=20), wrong(min_seconds=30, max_seconds=40)]
    check("settings: the shortest pause may not be longer than the longest, saved or being saved",
          got == [True, True, {}, {}], got)
    life.config["youtube_playlist_sleep"].update(sleep)


def queue_that_cannot_be_read():
    """tasks.json is JSON, but not a list of tasks: as a part of server.py this stopped the start. Now the server runs,
    and the file has to survive that."""
    base = app_folder("unreadable")
    path = os.path.join(base, "tasks.json")
    write(path, '["not a task", 2]')
    life = Life(base)
    life.start()
    check("a queue that cannot be read: said in the log", any("start hook failed" in line for line in life.log), life.log)
    check("... no worker starts", not any(t.name.startswith("pipe-") and t.is_alive() and t not in WORKERS_BEFORE
                                         for t in threading.enumerate()) and life.updater.calls == [], life.updater.calls)
    check("... its tasks are unknown", life.host.get("downloads.tasks")() is None)
    check("... a link is a 503", life.http("POST", "/api/download", {"url": "@a"})[0] == 503)
    check("... the rest of the server is not held up", life.core["downloads_busy"]() is False and blockers(life) == {}
          and life.http("GET", "/api/settings/stats")[0] == 200)
    # every button that ends in a save, and the save itself: whatever calls it, the unread file must not be written over
    for method, rule in sorted((m, r) for m, r in ROUTES if m != "GET" and r.startswith(("/api/task", "/api/pipe"))):
        life.http(method, rule.replace("<task_id>", "t1").replace("<category>", "twitter"), {})
    life.d["save_state"]()
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    check("... no save writes over it", text == '["not a task", 2]', text)
    check("... it still stops", life.stop())
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    check("... and the file is what it was", text == '["not a task", 2]', text)


def without_the_module():
    """Only once the downloads are a module: the server without it."""
    base = app_folder("absent")
    text = json.dumps([{"id": "t1", "url": "https://x.com/a/status/1", "category": "twitter", "status": "Queued"}])
    write(os.path.join(base, "tasks.json"), text)
    life = Life(base, with_module=False)
    life.start()
    rules = {(m, r.rule) for r in life.app.url_map.iter_rules() for m in r.methods}
    check("without the module: none of its routes", not rules & ROUTES, rules & ROUTES)
    check("without the module: nothing holds a restart", blockers(life) == {}, blockers(life))
    check("without the module: the cover job may work", life.core["downloads_busy"]() is False)
    code, stats = life.http("GET", "/api/settings/stats")
    check("without the module: the settings page's other numbers", code == 200 and stats["volume_24h_bytes"] == 1234
          and "dimensions" in stats and "pipelines" not in stats, (code, stats))
    check("without the module: the server still stops", life.stop())
    with open(os.path.join(base, "tasks.json"), encoding="utf-8") as fh:
        check("without the module: the queue on disk is not touched", fh.read() == text)


WORKERS_BEFORE = set()              # the threads of the lives before: their workers sleep on, daemons all


def main():
    first = Life(app_folder("first"))
    routes_and_access(first)
    if not IN_SERVER:
        before_the_queue_is_read(first)
        settings_fields(first)
        services(Life(app_folder("services")))
    first.load()
    queueing(first)
    twitter_and_library(first)
    other_sites(first)
    youtube(first)
    music_routes(first)
    cookies_and_tools(first)
    while_running(first)
    safe_restart(first)
    drain_then_cancel(app_folder("cancel")).stop()
    cycle = restart_cycle(app_folder("cycle"))
    if not IN_SERVER:
        services_after_a_restart(cycle)
    cycle.stop()
    drained_exit(app_folder("drained"))
    odd_state_files()
    if not IN_SERVER:
        WORKERS_BEFORE.update(threading.enumerate())
        queue_that_cannot_be_read()
        without_the_module()
    check("nothing tried to reach the network", not OUTSIDE, OUTSIDE)


try:
    main()
except Exception:
    import traceback
    traceback.print_exc()
    check("the check ran to its end", False, traceback.format_exc().strip().splitlines()[-1])
print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED", flush=True)
_clean_up()
os._exit(1 if FAILS else 0)             # the workers are daemon threads in the middle of a wait
