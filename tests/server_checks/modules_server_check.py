"""Harness: the optional-module endpoints and the module host wiring in server.py.

    python tests/server_checks/modules_server_check.py <staged server.py>

The two module sections are cut out of the staged server.py and run on a Flask app of their own; module_manager
and module_host are the real ones from next to the staged file, with every folder in a temp directory. A module
with server code is installed from a throwaway checkout (it waits), put in place and loaded the way server.py
does at its end, asked over HTTP, and then updated and removed to see what the endpoints say waits for a
restart. No network.
"""
import ast
import json
import os
import re
import shutil
import sys
import tempfile
from functools import wraps

from flask import Flask, jsonify, request

SERVER = os.path.abspath(sys.argv[1])
sys.path.insert(0, os.path.dirname(SERVER))
import module_host  # noqa: E402
import module_manager  # noqa: E402
import worker_features  # noqa: E402

SRC = open(SERVER, encoding="utf-8").read()

# APP_VERSION and APP_COMMIT as the server sets them: read_version, taken out of server.py, on this checkout.
_reader = next(n for n in ast.parse(SRC).body if isinstance(n, ast.FunctionDef) and n.name == "read_version")
_space = {"os": os, "re": re}
exec(compile(ast.Module(body=[_reader], type_ignores=[]), "server.py", "exec"), _space)
APP_VERSION, APP_COMMIT = _space["read_version"](os.path.dirname(SERVER))
FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  ({detail})"))
    if not cond:
        FAILS.append(name)


def cut(start, end):
    a = SRC.index(start)
    return SRC[a:SRC.index(end, a)]


ENDPOINTS = cut("# Optional modules (MODULE_SYSTEM_PLAN.md", "# -------------------------------------------------------------------\n# Settings (web_files")
HOST = cut("# ===== server parts of the optional modules", "# ===== background threads ====")
ASK = cut("def module_running(mid):", "system_stats_lock = ")

# What server.py hands to modules: the keys of the exports dict where MODULES is made, and the name each stands for.
EXPORTS = {}
for _node in ast.walk(ast.parse(HOST)):
    if isinstance(_node, ast.keyword) and _node.arg == "exports" and isinstance(_node.value, ast.Dict):
        EXPORTS = {k.value: (v.id if isinstance(v, ast.Name) else None) for k, v in zip(_node.value.keys, _node.value.values)}

tmp = tempfile.mkdtemp(prefix="modsrv-")
mm = module_manager
mm.SOURCE_DIR = os.path.join(tmp, "modules")
mm.INSTALL_DIR = os.path.join(tmp, "web", "js", "modules")
mm.PREVIOUS_DIR = os.path.join(mm.INSTALL_DIR, ".previous")
mm.REMOVED_DIR = os.path.join(mm.INSTALL_DIR, ".removed")
mm.SERVER_INSTALL_DIR = os.path.join(tmp, "server_modules")
mm.BASE_URL = "http://127.0.0.1:9/modules/"          # the online repo is unreachable here; overview() says so
mm.online_index = lambda force=False: (_ for _ in ()).throw(mm.ModuleError("offline in this harness"))

USER = {"who": None}
WORKER = {"asked": [], "answer": {"state": "unreachable", "error": ""}}      # the GPU worker; worker_features_check.py has the rest


def get_authenticated_user():
    return USER["who"]


def is_admin(user):
    return bool(user) and user.get("role") == "admin"


def require_admin(view_fn):
    @wraps(view_fn)
    def wrapped(*a, **kw):
        if not is_admin(get_authenticated_user()):
            return jsonify({"error": "Forbidden"}), 403
        return view_fn(*a, **kw)
    return wrapped


class FakeRestart:
    def __init__(self):
        self.probes = {}

    def add_probe(self, name, fn):
        self.probes[name] = fn

    def on_exit(self, name, fn):
        pass

    def hold_while_draining(self):
        pass


def write_module(version, body):
    folder = os.path.join(mm.SOURCE_DIR, "echo")
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(os.path.join(folder, "server"))
    with open(os.path.join(folder, "module.json"), "w") as f:
        json.dump({"id": "echo", "name": "Echo", "version": version, "description": "test module",
                   "files": ["module.json", "module.js", "echo.css", "guest.html", "server/__init__.py"],
                   "pages": {"music.html": {"head": ["echo.css"], "before": ["module.js"]},
                             "public_share.html": {"head": ["echo.css"], "before": ["module.js"]}},
                   "public": ["echo.css"], "root_pages": ["guest.html"]}, f)
    open(os.path.join(folder, "module.js"), "w").write("// manifest\n")
    open(os.path.join(folder, "echo.css"), "w").write("/* style */\n")
    open(os.path.join(folder, "guest.html"), "w").write("<p>guest</p>\n")
    open(os.path.join(folder, "server", "__init__.py"), "w").write(body)


MODULE = '''
from flask import jsonify

def register(core):
    bp = core.blueprint()
    require_admin = core.need("require_admin")

    @bp.route("/api/echo/hello")
    def hello():
        return jsonify({"hello": core.version, "user": (core.need("get_authenticated_user")() or {}).get("username")})

    @bp.route("/api/echo/admin")
    @require_admin
    def admin_only():
        return jsonify({"ok": True})

    @bp.route("/api/echo/root")
    def root():
        return jsonify({"root": bp.root_path})

    core.restart_probe("echo jobs", lambda: [])
    core.settings({"id": "echo", "title": "Echo"}, [{"key": "echo.loud", "type": "bool", "label": "Loud"}],
                  defaults={"echo": {"loud": False}})
    core.provide("echo.heard", heard)
    core.provide("echo.leaves", lambda: KEPT[0])
    core.on("settings.changed", lambda saved: heard.append(saved))

heard = []
KEPT = ["3 files are kept in /srv/echo."]
'''

# Its first blueprint is fine; the second cannot be registered (two views, one endpoint name). Flask says so only
# when the blueprint is registered on an app, after register() has returned.
HALF = '''
def register(core):
    one = core.blueprint("one")
    one.add_url_rule("/api/echo/one", "view", lambda: "one")
    two = core.blueprint("two")
    two.add_url_rule("/api/echo/two", "view", lambda: "two")
    two.add_url_rule("/api/echo/three", "view", lambda: "three")
'''


def boot():
    """What server.py does at import: the endpoints, then (at its end) the host."""
    app = Flask("modsrv")
    module_host.Host.__init__.__defaults__ = module_host.Host.__init__.__defaults__[:-1] + (0,)    # cache_s: none here
    ns = {"app": app, "os": os, "jsonify": jsonify, "request": request, "module_manager": mm, "module_host": module_host,
          "require_admin": require_admin, "get_authenticated_user": get_authenticated_user, "is_admin": is_admin,
          "BASE_DIR": tmp, "WEB_FILES_DIR": os.path.join(tmp, "web"), "SHUTTING_DOWN": None, "RESTART": FakeRestart(),
          "login_redirect_for": None, "resolve_media_path": None, "send_media_file": None,
          "SETTINGS_SCHEMA": [{"id": "general", "title": "General", "fields": []}], "DEFAULT_CONFIG": {}, "CONFIG": {},
          "SETTINGS_READERS": {}, "SETTINGS_CHECKS": [], "worker_features": worker_features,
          "worker_call": lambda path: (WORKER["asked"].append(path), WORKER["answer"])[1],
          "APP_VERSION": APP_VERSION, "APP_COMMIT": APP_COMMIT}
    for name in EXPORTS.values():           # the rest of what server.py exports: not used by the modules of this check
        ns.setdefault(name, None)
    exec(compile(ASK, "server.py:asking modules", "exec"), ns)
    exec(compile(ENDPOINTS, "server.py:modules", "exec"), ns)
    exec(compile(HOST, "server.py:module host", "exec"), ns)
    return app.test_client(), ns


try:
    admin = {"username": "boss", "role": "admin"}
    guest = {"username": "visitor", "role": "guest"}

    # ---- nothing installed --------------------------------------------------------------------------------------
    c, ns = boot()
    check("signed out: /api/modules/enabled is refused", c.get("/api/modules/enabled").status_code == 401)
    USER["who"] = guest
    r = c.get("/api/modules/enabled")
    check("a guest may ask which modules run", r.status_code == 200 and r.get_json() == {"modules": {}, "off": []},
          r.get_data(as_text=True))
    check("a guest may not see the module list", c.get("/api/modules").status_code == 403)
    check("... nor install", c.post("/api/modules/echo/install", json={"source": "local"}).status_code == 403)

    check("... nor try a setup again", c.post("/api/modules/echo/setup").status_code == 403)

    # ---- a module whose setup fails: said with its output, tried again on request only (module_setup_check.py) -----
    USER["who"] = admin
    write_module("1.0.0", MODULE)
    folder = os.path.join(mm.SOURCE_DIR, "echo")
    manifest = json.load(open(os.path.join(folder, "module.json")))
    manifest["files"].append("setup/user.py")
    manifest["setup"] = {"user": True}
    json.dump(manifest, open(os.path.join(folder, "module.json"), "w"))
    os.makedirs(os.path.join(folder, "setup"))
    open(os.path.join(folder, "setup", "user.py"), "w").write("print('disk full')\nraise SystemExit(1)\n")
    check("nothing to try again: 400", c.post("/api/modules/echo/setup").status_code == 400)
    c.post("/api/modules/echo/install", json={"source": "local"})
    c, ns = boot()
    body = c.get("/api/modules").get_json()
    row = next(m for m in body["modules"] if m["id"] == "echo")
    check("the overview says that its setup failed, with the output", "exit code 1" in row["needs"]["error"]
          and row["needs"]["log"] == "disk full" and body["restart_needed"] == [], (row, body["restart_needed"]))
    r = c.post("/api/modules/echo/setup")
    check("try again: the next restart does", r.status_code == 200 and r.get_json()["overview"]["restart_needed"] == ["echo"],
          r.get_data(as_text=True))
    c.delete("/api/modules/echo")
    check("the waiting install can be dropped", mm.pending() == {})
    c, ns = boot()

    # ---- install while running: nothing is put in place or loaded, the overview says what waits -----------------
    write_module("1.0.0", MODULE)
    r = c.post("/api/modules/echo/install", json={"source": "local"})
    body = r.get_json()
    row = next(m for m in body["overview"]["modules"] if m["id"] == "echo")
    check("install says that the module waits for the restart",
          r.status_code == 200 and body["installed"] == "1.0.0" and body["pending"] is True, r.get_data(as_text=True))
    check("the row says so too: not installed, 1.0.0 waiting, server code",
          row["installed"] is None and row["pending"] == {"action": "install", "version": "1.0.0"} and row["server"], row)
    check("... and what the server will do with it",
          row["server_state"] == {"version": None, "running": False, "error": None, "restart": "load", "note": None}, row)
    check("the GPU worker is not asked for a module that needs nothing of it", body["overview"]["worker"] is None and not WORKER["asked"], WORKER)
    m_file = os.path.join(mm.SOURCE_DIR, "echo", "module.json")
    needy = dict(json.load(open(m_file)), worker=["interp"])
    json.dump(needy, open(m_file, "w"))
    c.post("/api/modules/echo/install", json={"source": "local"})
    WORKER["asked"].clear()
    WORKER["answer"] = {"state": "ok", "data": {"features": {"interp": {"ok": False, "missing": ["vidinterp-gpu"]}}}}
    ov = c.get("/api/modules").get_json()
    check("a module that needs the GPU worker: the list says what the worker lacks and the command for it",
          WORKER["asked"] == ["/v1/features"] and ov["worker"]["command"].endswith("vision/install.sh --features +interp")
          and next(m for m in ov["modules"] if m["id"] == "echo")["worker"]["needs"][0]["state"] == "missing", ov)
    write_module("1.0.0", MODULE)
    c.post("/api/modules/echo/install", json={"source": "local"})
    check("the overview lists it under restart_needed", body["overview"]["restart_needed"] == ["echo"])
    check("neither half is in place before the restart",
          not os.path.exists(os.path.join(mm.INSTALL_DIR, "echo")) and not os.path.exists(os.path.join(mm.SERVER_INSTALL_DIR, "echo")))
    check("its routes do not exist before the restart", c.get("/api/echo/hello").status_code == 404)
    check("it is not reported as running", c.get("/api/modules/enabled").get_json() == {"modules": {}, "off": []})
    PAGE = "<head><!--modules:head--></head><!--modules:before--><script src=/js/own.js></script><!--modules:after-->"
    page_file = os.path.join(tmp, "music.html")
    open(page_file, "w").write(PAGE)
    plain_file = os.path.join(tmp, "plain.html")
    open(plain_file, "w").write("<p>no slots</p>")
    with ns["app"].test_request_context("/music.html"):
        waiting = ns["module_page_response"](page_file, "music.html")
        check("a page's slots are empty while the module waits", waiting.get_data(as_text=True) ==
              "<head></head><script src=/js/own.js></script>", waiting.get_data(as_text=True))
        check("a page without slots is sent as the file it is", ns["module_page_response"](plain_file, "plain.html") is None)
    check("no public files before the restart", ns["module_public_files"]() == frozenset())

    # ---- the restart ----------------------------------------------------------------------------------------------
    c, ns = boot()
    check("after the restart the module runs", c.get("/api/modules/enabled").get_json() == {"modules": {"echo": "1.0.0"}, "off": []})
    check("... with both halves in place", os.path.isfile(os.path.join(mm.INSTALL_DIR, "echo", "module.js"))
          and os.path.isfile(os.path.join(mm.SERVER_INSTALL_DIR, "echo", "server", "__init__.py")))
    r = c.get("/api/echo/hello")
    check("its route answers, with the server's own helpers", r.get_json() == {"hello": "1.0.0", "user": "boss"}, r.get_data(as_text=True))
    root = c.get("/api/echo/root").get_json()["root"]
    check("its blueprint is rooted in the module's server folder",
          os.path.realpath(root) == os.path.realpath(os.path.join(mm.SERVER_INSTALL_DIR, "echo", "server")), root)
    with ns["app"].test_request_context("/music.html"):
        r = ns["module_page_response"](page_file, "music.html")
        html = r.get_data(as_text=True)
    check("after the restart the page loads the module's style and script, in the page's order",
          html == '<head><link rel="stylesheet" href="/js/modules/echo/echo.css?v=1.0.0"></head>'
                  '<script src="/js/modules/echo/module.js?v=1.0.0"></script><script src=/js/own.js></script>'
          and r.mimetype == "text/html" and r.headers["Cache-Control"] == "no-cache", html)
    check("... and the same through module_page_html (media.html's way)", ns["module_page_html"]("music.html", PAGE) == html)
    shared = ns["module_public_page_html"]("public_share.html", PAGE)
    check("a share page gets only the module's public files, from below /api/public/",
          shared == '<head><link rel="stylesheet" href="/api/public/assets/js/modules/echo/echo.css?v=1.0.0"></head>'
                    '<script src=/js/own.js></script>', shared)
    found = ns["module_root_page"]
    check("a page the module brings to /<name> is found by that plain name only",
          found("guest.html") == os.path.join(mm.INSTALL_DIR, "echo", "guest.html") and found("x/guest.html") is None
          and found("guest.htm") is None and found("module.js") is None and found("other.html") is None,
          found("guest.html"))
    check("signed-out visitors may load what the module lists as public, and only that",
          ns["module_public_files"]() == {"js/modules/echo/echo.css"}, ns["module_public_files"]())
    ok = ns["module_asset_ok"]
    check("a module's styles and pictures are files every signed-in account may load",
          ok("js/modules/echo/echo.css") and ok("js/modules/vr/sky/day.webp"))
    check("... its pages and anything outside the modules folder are not",
          not ok("js/modules/echo/guest.html") and not ok("js/modules/../../settings.css") and not ok("css/../x.css")
          and not ok("js/modules/echo\\x.css") and not ok("js/echo.css"))
    USER["who"] = guest
    check("the server's require_admin guards a module route", c.get("/api/echo/admin").status_code == 403)
    USER["who"] = admin
    check("... and lets an admin in", c.get("/api/echo/admin").status_code == 200)
    check("its restart probe reached the coordinator", "echo jobs" in ns["RESTART"].probes)
    ov = c.get("/api/modules").get_json()
    row = next(m for m in ov["modules"] if m["id"] == "echo")
    check("the overview shows it installed and running, nothing waiting",
          row["installed"] == "1.0.0" and row["pending"] is None and row["server_state"]["running"]
          and row["server_state"]["restart"] is None and ov["restart_needed"] == [], row)
    check("the overview carries what the module leaves behind when it is removed", row["leaves"] == "3 files are kept in /srv/echo.", row)
    sys.modules["atri_module_echo"].KEPT.clear()
    row = next(m for m in c.get("/api/modules").get_json()["modules"] if m["id"] == "echo")
    check("... and a module that fails at saying it can still be removed: the note is empty", row["leaves"] == "", row)
    check("the unreachable online repo is reported, not fatal", "offline" in (ov["online_error"] or ""), ov["online_error"])
    check("... and no list is not an unsigned list", ov["unsigned"] is None, ov["unsigned"])

    # ---- an online list that is not signed: only with the admin's yes ---------------------------------------------
    asked = []

    def from_unsigned_list(mid, index=None, unsigned_ok=False):
        asked.append(unsigned_ok)
        if not unsigned_ok:
            raise mm.Unsigned("it has no signature")
        return {"id": mid, "version": "9.9.9", "unsigned": "it has no signature"}

    real_install, mm.install_online = mm.install_online, from_unsigned_list
    try:
        r = c.post("/api/modules/echo/install", json={"source": "online"})
        check("an install from an unsigned list is refused with 409 and what is wrong with the signature",
              r.status_code == 409 and r.get_json()["unsigned"] == "it has no signature" and "not signed" in r.get_json()["error"], r.get_json())
        for word in ("yes", 1, "true"):
            c.post("/api/modules/echo/install", json={"source": "online", "unsigned": word})
        check("... and only true is the yes", asked == [False] * 4, asked)
        r = c.post("/api/modules/echo/install", json={"source": "online", "unsigned": True})
        check("with the yes it goes through", r.status_code == 200 and r.get_json()["installed"] == "9.9.9" and asked[-1] is True, r.get_json())
        check("... and a local install never asks", c.post("/api/modules/echo/install", json={"source": "local", "unsigned": True}).status_code == 200
              and len(asked) == 5, asked)
    finally:
        mm.install_online = real_install
    defined = set()
    for node in ast.parse(SRC).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Assign):
            defined |= {t.id for t in node.targets if isinstance(t, ast.Name)}
    check("the exports are a plain dict of names, each under its own name",
          bool(EXPORTS) and all(k == v for k, v in EXPORTS.items()), {k: v for k, v in EXPORTS.items() if k != v})
    check("everything exported to modules is defined in server.py",
          set(EXPORTS) <= defined and set(ns["MODULES"].exports) == set(EXPORTS), sorted(set(EXPORTS) - defined))

    # ---- update and removal wait too ---------------------------------------------------------------------------------
    write_module("1.1.0", MODULE)
    r = c.post("/api/modules/echo/install", json={"source": "local"})
    row = next(m for m in r.get_json()["overview"]["modules"] if m["id"] == "echo")
    check("an update waits for the restart: 1.0.0 stays installed, both halves",
          row["installed"] == "1.0.0" and row["pending"] == {"action": "install", "version": "1.1.0"}
          and row["server_state"]["restart"] == "update" and row["server_state"]["version"] == "1.0.0", row)
    check("the running version still answers", c.get("/api/echo/hello").get_json()["hello"] == "1.0.0")
    r = c.delete("/api/modules/echo")
    ov = r.get_json()["overview"]
    row = next(m for m in ov["modules"] if m["id"] == "echo")
    check("removal is accepted and waits for the restart",
          r.status_code == 200 and ov["restart_needed"] == ["echo"] and row["pending"]["action"] == "remove"
          and row["server_state"]["restart"] == "unload", ov)
    check("... while its browser files are gone at once", not os.path.exists(os.path.join(mm.INSTALL_DIR, "echo")))
    check("removing it again is an error, not a crash", c.delete("/api/modules/echo").status_code == 400)
    c, ns = boot()
    check("after the restart it is gone", c.get("/api/echo/hello").status_code == 404
          and c.get("/api/modules/enabled").get_json() == {"modules": {}, "off": []})
    check("... from the pages and the public files too", "echo" not in ns["module_page_html"]("music.html", PAGE)
          and ns["module_public_files"]() == frozenset())
    check("... and its root page with it", ns["module_root_page"]("guest.html") is None
          and "echo" not in ns["module_public_page_html"]("public_share.html", PAGE))

    # ---- a module that fails does not stop the server, and leaves nothing attached ------------------------------------
    write_module("2.0.0", "def register(core):\n    core.blueprint()\n    raise RuntimeError('boom')\n")
    mm.install_local("echo")
    c, ns = boot()
    row = next(m for m in c.get("/api/modules").get_json()["modules"] if m["id"] == "echo")
    check("a failing module is reported in the overview", "boom" in (row["server_state"]["error"] or ""), row)
    check("... and the server answers without it, and tells the pages it is off",
          c.get("/api/modules/enabled").get_json() == {"modules": {}, "off": ["echo"]})
    write_module("2.1.0", HALF)
    mm.install_local("echo")
    c, ns = boot()
    row = next(m for m in c.get("/api/modules").get_json()["modules"] if m["id"] == "echo")
    check("a blueprint that cannot be registered fails the module", bool(row["server_state"]["error"]), row)
    check("... and none of its routes is attached, the first blueprint's included",
          c.get("/api/echo/one").status_code == 404 and c.get("/api/echo/two").status_code == 404
          and not [n for n in ns["app"].blueprints if n.startswith("module_echo")], sorted(ns["app"].blueprints))

    # ---- what server.py asks of the modules ---------------------------------------------------------------------------
    ask = {}
    exec(compile(ASK, "server.py:asking modules", "exec"), ask)
    ask["modules_emit"]("settings.changed", {})
    check("before MODULES is made no module runs, nothing is provided and an event goes nowhere",
          ask["module_running"]("echo") is False and ask["module_feature"]("echo.heard") is None)
    write_module("3.0.0", MODULE)
    mm.install_local("echo")
    c, ns = boot()
    ask["MODULES"] = ns["MODULES"]
    ask["modules_emit"]("settings.changed", {"a": 1})
    check("with it: running, provided, and the event is heard", ask["module_running"]("echo") is True
          and ask["module_running"]("other") is False and ask["module_feature"]("echo.heard") == [{"a": 1}]
          and ask["module_feature"]("echo.nothing") is None)
    check("a module's settings land in the server's own schema, defaults and config",
          [s["id"] for s in ns["SETTINGS_SCHEMA"]] == ["general", "echo"] and ns["DEFAULT_CONFIG"] == {"echo": {"loud": False}}
          and ns["CONFIG"] == {"echo": {"loud": False}})
    check("saving settings asks the modules' checks and tells the modules afterwards",
          "for keys, problems in SETTINGS_CHECKS:" in cut("def put_settings():", "if errors:")
          and 'modules_emit("settings.changed", dict(clean))' in cut("def put_settings():", "ENVIRONMENT_SETTINGS")
          and "SETTINGS_READERS[key]()" in cut("def settings_values():", "def _coerce_setting"))
    check("a changed GPU setting and a changed favourite are announced", 'modules_emit("gpu.changed")' in cut("def _gpu_changed():", "GPU = gpu_control")
          and "_favorite_listeners.append(_announce_favorite)" in SRC
          and 'modules_emit("favorite.changed", username, root_id, rel_path, on, stamp)' in SRC)
    check("new downloads are announced once the library has them", cut("def library_intake(", "\n\n\n").rstrip().endswith(
        'modules_emit("download.finished", category, new_paths)'))
    check("no background thread starts before the modules are loaded",
          SRC.index("MODULES.load_all()") < SRC.index("\nthreading.Thread(target=stats_sampler_loop") < SRC.index("RESTART.announce_up()")
          and all(SRC.index("MODULES.load_all()") < SRC.index("\n%s\n" % line)
                  for line in ("_video_trim.start()",))
          and not [n.lineno for n in ast.parse(SRC[:SRC.index("MODULES = module_host.Host(")]).body
                   if isinstance(n, ast.Expr) and ".start()" in (ast.get_source_segment(SRC, n) or "").split("\n")[-1]])

    # ---- load_config merges only blocks that have defaults ------------------------------------------------------------
    # cfg[key].update() on a key DEFAULT_CONFIG no longer has raises, load_config takes the file for unreadable and
    # writes the defaults over the user's config.json: a feature's defaults and its key here leave together.
    tree = ast.parse(SRC)
    defaults = next(n.value for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "DEFAULT_CONFIG")
    default_keys = {k.value for k in defaults.keys}
    loader = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "load_config")
    merged = [ast.literal_eval(n.comparators[0]) for n in ast.walk(loader)
              if isinstance(n, ast.Compare) and isinstance(n.ops[0], ast.In) and isinstance(n.comparators[0], ast.Tuple)]
    check("every block load_config merges has its defaults in DEFAULT_CONFIG", len(merged) == 1 and merged[0]
          and set(merged[0]) <= default_keys, sorted(set(merged[0] if merged else ()) - default_keys))

    # ---- the rest of the wiring, read from the source -----------------------------------------------------------------
    main = SRC[SRC.rindex('if __name__ == "__main__":'):]
    check("the real server runs the modules' on_start hooks", "MODULES.start()" in main)
    sig = cut("def handle_shutdown_signal", "signal.signal(signal.SIGTERM")
    check("shutdown runs the modules' hooks before exiting",
          "modules.shutdown()" in sig and sig.index("modules.shutdown()") < sig.rindex("sys.exit(0)"))
    check("the host is made after every route of server.py", SRC.index("MODULES = module_host.Host(") > SRC.rindex("@app.route("))
    check("the shared loader is served to share pages", '"js/modules.js"' in cut("PUBLIC_SHARE_ASSETS", "PUBLIC_MODULES"))
    # every module of this checkout gets the names it asks for (its NAMES): a missing one would leave it out at start
    exported = set(EXPORTS)
    repo_modules = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "modules")
    for mid in sorted(os.listdir(repo_modules)):
        entry = os.path.join(repo_modules, mid, "server", "__init__.py")
        if not os.path.isfile(entry):
            continue
        asked = set()
        for node in ast.parse(open(entry, encoding="utf-8").read()).body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "NAMES" for t in node.targets):
                asked = set(ast.literal_eval(node.value))
        check("server.py exports what the module %s asks for" % mid, asked <= (exported or set()), sorted(asked - (exported or set())))
    static = cut("def serve_static(filename):", "FILTER_OPTIONS_PLACEHOLDER")
    check("pages are served with their module slots filled", "module_page_response(requested_path" in static
          and static.index("media_page_response(requested_path)") < static.index("module_page_response(requested_path")
          < static.rindex("send_from_directory(WEB_FILES_DIR, relative_path)"))
    check("guests may load module styles", "or module_asset_ok(filename)" in static)
    check("a module's root page is open to every signed-in account, and served where web_files has no such page",
          "or module_root_page(filename) is not None" in static
          and static.index("if not os.path.exists(requested_path)") < static.index("page = module_root_page(filename)")
          < static.index('return "404 Not Found", 404'))
    check("the share page fills its slots from the modules' public files",
          "page = module_public_page_html(name, page)" in cut("def public_share_page", "# Revoking a share must actually stop"))
    check("media.html fills its slots too", 'module_page_html("media.html", html, request.host)' in cut("def media_page_response", "def warm_media_caches"))
    check("public assets include the modules' public files",
          "relative_path not in module_public_files()" in cut("def public_share_asset", "def public_share_page"))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print()
print("FAILED: " + ", ".join(FAILS) if FAILS else "ALL PASS")
sys.exit(1 if FAILS else 0)
