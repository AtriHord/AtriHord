"""Checks of the server side of optional modules (module_host.py, and module_manager.py's server parts).

    py -3 tests/server_checks/module_host_check.py [<staged server.py>]

With a staged server.py (run_all.sh) the module_host.py and module_manager.py next to it are the ones checked.

No Flask, no server.py, nothing outside a temp folder: modules are written into a throwaway checkout, installed with
module_manager and loaded into a fake app. Covers: the manifest rules for server files; that a module with server
code waits for the next server start and is then put in place, both halves or neither; that the code a running
server loaded is never changed under it; every door of Core; all-or-nothing on a failing module; "requires";
events; settings from modules; the stand-in for the server's decorators, and that tools/module_names.py knows it;
what state() and overview() say along the way.
"""
import json
import os
import shutil
import sys
import tempfile
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])) if len(sys.argv) > 1 else ROOT)
import module_manager as mm  # noqa: E402
import module_host  # noqa: E402

FAILS = []


def check(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def refused(fn, what, needle=""):
    try:
        fn()
    except mm.ModuleError as e:
        check(needle.lower() in str(e).lower(), "%s (message: %s)" % (what, e))
        return
    check(False, "not refused: " + what)


class FakeBlueprint:
    def __init__(self, name, import_name):
        self.name = name
        self.import_name = import_name


class FakeApp:
    def __init__(self):
        self.blueprints = {}

    def register_blueprint(self, bp):
        self.blueprints[bp.name] = bp


class FakeRestart:
    def __init__(self):
        self.probes, self.exits, self.held = {}, {}, 0

    def add_probe(self, name, fn):
        self.probes[name] = fn

    def on_exit(self, name, fn):
        self.exits[name] = fn

    def hold_while_draining(self):
        self.held += 1


tmp = tempfile.mkdtemp(prefix="modhost-")
src = os.path.join(tmp, "modules")
mm.SOURCE_DIR = src
mm.INSTALL_DIR = os.path.join(tmp, "web", "js", "modules")
mm.PREVIOUS_DIR = os.path.join(mm.INSTALL_DIR, ".previous")
mm.REMOVED_DIR = os.path.join(mm.INSTALL_DIR, ".removed")
mm.SERVER_INSTALL_DIR = os.path.join(tmp, "server_modules")
LOG = []
PLAIN = "def register(core):\n    pass\n"


def write_module(mid, version="1.0.0", server=None, requires=None):
    """A module in the throwaway checkout; `server` is {file under server/: source}."""
    folder = os.path.join(src, mid)
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(os.path.join(folder, "server"), exist_ok=True)
    files = ["module.json", "module.js"] + ["server/" + f for f in (server or {})]
    manifest = {"id": mid, "name": mid.title(), "version": version, "description": "test module", "files": files}
    if requires:
        manifest["requires"] = requires
    with open(os.path.join(folder, "module.json"), "w") as f:
        json.dump(manifest, f)
    with open(os.path.join(folder, "module.js"), "w") as f:
        f.write("window.AtriModules = window.AtriModules || {};\n")
    for name, text in (server or {}).items():
        with open(os.path.join(folder, "server", name), "w") as f:
            f.write(text)
    return manifest


def host(app=None, **kw):
    """A server start: a new Host. load_all() on it is what puts waiting changes in place."""
    del LOG[:]
    return module_host.Host(app or FakeApp(), tmp, blueprint_factory=FakeBlueprint, log=LOG.append, cache_s=0, **kw)


def restart(**kw):
    h = host(**kw)
    h.load_all()
    return h


def row(mid):
    return next((r for r in mm.overview(online=False)["modules"] if r["id"] == mid), None)


def web(mid, *more):
    return os.path.join(mm.INSTALL_DIR, mid, *more)


def srv(mid, *more):
    return os.path.join(mm.SERVER_INSTALL_DIR, mid, *more)


ALPHA = """
VERSION = %r

def register(core):
    events = core.need("events")
    bp = core.blueprint()
    events.append(("same blueprint", core.blueprint() is bp, bp.name, bp.import_name))
    core.provide("alpha.answer", answer)
    core.on_start(lambda: events.append("start"))
    core.on_shutdown(lambda: events.append("stop alpha"))
    core.on("thing.happened", lambda what, n=0: events.append(("heard", what, n)))
    core.on("thing.happened", lambda *a, **k: 1 / 0)
    core.restart_probe("alpha jobs", lambda: ["one job"])
    core.on_restart_exit("alpha state", lambda: None)
    core.hold_while_draining()
    events.append(("registered", core.id, core.version, core.data_path("rooms.json")))
    for what in (lambda: core.need("nothing_like_this"), lambda: core.data_path("../users.json"),
                 lambda: core.blueprint("Bad_Name"), lambda: core.blueprint("main", url_prefix="/x")):
        try:
            what()
        except Exception as exc:
            events.append(("refused", type(exc).__name__))


def answer():
    from . import late          # imported at the first call, not at start
    return VERSION, late.VERSION
"""


def forget_late():
    """As if answer() had not been called yet: its next call reads late.py from the disk again."""
    sys.modules.pop("atri_module_alpha.late", None)
    package = sys.modules.get("atri_module_alpha")
    if package is not None and hasattr(package, "late"):
        del package.late


def alpha(version):
    return write_module("alpha", version, server={"__init__.py": ALPHA % version, "late.py": "VERSION = %r\n" % version})


try:
    # ---- manifest rules for server files ------------------------------------------------------------------------
    base = {"id": "demo", "name": "Demo", "version": "1.0.0", "description": "", "files": ["module.json", "module.js"]}
    check(not mm.has_server(base), "a module without server/ files has no server part")
    good = dict(base, files=base["files"] + ["server/__init__.py", "server/rooms.py"])
    check(mm.has_server(mm.check_manifest(good)), "server/*.py files are accepted")
    for bad, needle in [
        (dict(base, files=base["files"] + ["server/rooms.py"]), "needs server/__init__.py"),
        (dict(base, files=base["files"] + ["server/__init__.py", "server/run.sh"]), "not a .py file"),
        (dict(base, files=base["files"] + ["server/__init__.py", "server/x.js"]), "not a .py file"),
        (dict(base, files=base["files"] + ["evil.py"]), "may carry"),
        (dict(base, files=base["files"] + ["tool.exe"]), "may carry"),
        (dict(base, pages={"music.html": {"before": ["nothere.js"]}}), "must list .js files"),
        (dict(base, pages={"music.html": {"head": ["module.js"]}}), "must list .css files"),
        (dict(base, pages={"../music.html": {"before": ["module.js"]}}), "bad pages entry"),
        (dict(base, pages={"music.html": {"footer": ["module.js"]}}), "bad pages entry"),
        (dict(base, files=base["files"] + ["server/__init__.py"], pages={"music.html": {"before": ["server/__init__.py"]}}), "must list .js files"),
        (dict(base, public=["module.json"]), "public must list"),
        (dict(base, files=base["files"] + ["server/__init__.py"], public=["server/__init__.py"]), "public must list"),
        (dict(base, files=base["files"] + ["server/../../server.py"]), "bad file name"),
        (dict(base, requires=["demo"]), "bad requires"),
        (dict(base, requires=["../x"]), "bad requires"),
        (dict(base, requires="party"), "bad requires"),
        (dict(base, esm=["nothere.js"]), "esm must list"),
        (dict(base, esm=["module.json"]), "esm must list"),
        (dict(base, files=base["files"] + ["page.html"], esm=["page.html"]), "esm must list"),
        (dict(base, root_pages=["page.html"]), "root_pages must list"),
        (dict(base, files=base["files"] + ["sub/page.html"], root_pages=["sub/page.html"]), "root_pages must list"),
        (dict(base, root_pages=["module.js"]), "root_pages must list"),
        (dict(base, files=base["files"] + ["page.html"], root_pages="page.html"), "root_pages must list"),
        (dict(base, files=base["files"] + ["notes.md"]), "not a file a module may carry"),
    ]:
        refused(lambda b=bad: mm.check_manifest(b), "manifest: " + needle, needle)

    rich = dict(base, files=base["files"] + ["look.css", "page.html", "sky.webp", "sub/more.js"],
                pages={"music.html": {"head": ["look.css"], "before": ["module.js"], "after": ["sub/more.js"]}},
                public=["page.html", "look.css"])
    check(mm.check_manifest(rich) is rich, "styles, pages and pictures are accepted, with page slots and public files")
    richer = dict(rich, files=rich["files"] + ["vendor/LICENSE.txt"], esm=["sub/more.js"], root_pages=["page.html"])
    check(mm.check_manifest(richer) is richer, "... and ES-module scripts, a root page and a licence text")
    check(mm.legacy_ok(base) and not mm.legacy_ok(rich) and not mm.legacy_ok(good),
          "legacy_ok: only a module of .js files without server code goes into the old index")

    # ---- a module with server code waits for the server's start -------------------------------------------------
    alpha("1.0.0")
    mm.install_local("alpha")
    check(mm.pending() == {"alpha": {"action": "install", "version": "1.0.0", "server": True}}, "an install with server code waits")
    check(not os.path.exists(web("alpha")) and not os.path.exists(srv("alpha")), "... and neither half is in place yet")
    r = row("alpha")
    check(r["installed"] is None and r["pending"] == {"action": "install", "version": "1.0.0"} and r["server"],
          "overview: it waits, and it is server code")
    events = []
    fake_restart = FakeRestart()
    h = host(exports={"events": events}, restart=fake_restart)
    check(h.state()["alpha"]["restart"] == "load" and not h.state()["alpha"]["running"], "state before the start: load")

    h.load_all()
    check(os.path.isfile(web("alpha", "module.js")) and not os.path.exists(web("alpha", "server")),
          "the start puts the browser part in place, without the server files")
    check(os.path.isfile(srv("alpha", "server", "late.py")) and os.path.isfile(srv("alpha", "module.json"))
          and not os.path.exists(srv("alpha", "module.js")),
          "... and the server part outside the web folder, with its module.json and no browser file")
    check(mm.pending() == {} and row("alpha")["installed"] == "1.0.0" and row("alpha")["server_installed"] == "1.0.0",
          "nothing waits any more")

    # ---- loading ------------------------------------------------------------------------------------------------
    check(h.running("alpha") and h.enabled() == {"alpha": "1.0.0"} and h.off() == [], "the module is loaded and enabled")
    check(events[0] == ("same blueprint", True, "module_alpha_main", "atri_module_alpha"),
          "core.blueprint() gives the same blueprint again; it is rooted in the module's package")
    check(events[1] == ("registered", "alpha", "1.0.0", os.path.join(tmp, "module_alpha_rooms.json")),
          "register(core) ran with id, version and a data path of its own")
    check(events[2:6] == [("refused", "ModuleHostError")] * 4,
          "refused: an unexported name, a path as data file, a bad blueprint name, options for a blueprint that exists")
    check(list(h.app.blueprints) == ["module_alpha_main"], "its blueprint is registered, once")
    check(h.get("alpha.answer")() == ("1.0.0", "1.0.0") and h.get("beta.answer") is None,
          "provide / get, and None for what nobody provides")
    check(fake_restart.probes["alpha jobs"]() == ["one job"] and "alpha state" in fake_restart.exits and fake_restart.held == 1,
          "restart probe, exit hook and hold_while_draining reach the restart coordinator")
    check("start" not in events, "on_start does not run at load")
    h.start()
    h.start()
    check(events.count("start") == 1, "on_start runs once, when the server starts")
    h.emit("thing.happened", "a download", n=3)
    h.emit("nobody.listens")
    check(("heard", "a download", 3) in events, "an event reaches its listener")
    check(any("thing.happened listener failed" in line for line in LOG), "a failing listener is logged, the caller goes on")
    h.shutdown()
    check(events[-1] == "stop alpha", "on_shutdown runs at shutdown")
    check(h.state()["alpha"] == {"version": "1.0.0", "running": True, "error": None, "restart": None, "note": None},
          "running: nothing waits")

    # ---- an update waits; the running code is not touched ---------------------------------------------------------
    forget_late()
    fp = mm.server_fingerprint("alpha")
    alpha("1.1.0")
    mm.install_local("alpha")
    check(mm.server_fingerprint("alpha") == fp and mm.installed()["alpha"]["version"] == "1.0.0",
          "an update leaves both halves of the running version in place")
    check(h.state()["alpha"]["restart"] == "update" and h.enabled() == {"alpha": "1.0.0"}, "state: update, 1.0.0 still enabled")
    r = row("alpha")
    check(r["installed"] == "1.0.0" and r["pending"] == {"action": "install", "version": "1.1.0"}, "overview: 1.1.0 waits")
    check(h.get("alpha.answer")() == ("1.0.0", "1.0.0"), "what the running module imports later is still its own version")

    # ---- removal: the browser half at once, the server part at the next start -------------------------------------
    mm.remove("alpha")
    check(not os.path.exists(web("alpha")) and os.path.isdir(srv("alpha")), "remove: browser half gone, server part stays for now")
    check(mm.pending()["alpha"]["action"] == "remove" and h.state()["alpha"]["restart"] == "unload" and h.running("alpha"),
          "the removal waits (and replaced the waiting update); the module runs until the restart")
    forget_late()
    check(h.get("alpha.answer")() == ("1.0.0", "1.0.0"), "... and still finds its own files")
    refused(lambda: mm.remove("alpha"), "removing it a second time", "not installed")
    check(mm.pending()["alpha"]["action"] == "remove", "... which leaves the waiting removal alone")
    h = restart()
    check(h.loaded == {} and not os.path.exists(srv("alpha")) and mm.pending() == {} and row("alpha")["server_installed"] is None,
          "after the restart the server part is gone and nothing is loaded")
    refused(lambda: mm.remove("alpha"), "removing what is not installed", "not installed")

    # an install that only waits is dropped by remove
    alpha("1.2.0")
    mm.install_local("alpha")
    mm.remove("alpha")
    check(mm.pending() == {} and not os.path.exists(web("alpha")) and not os.path.exists(srv("alpha")),
          "remove drops an install that only waited")

    # a version without server files takes the server part away - at the next start
    mm.install_local("alpha")
    restart()
    write_module("alpha", version="1.3.0")
    mm.install_local("alpha")
    check(mm.pending()["alpha"] == {"action": "install", "version": "1.3.0", "server": False}
          and mm.installed()["alpha"]["version"] == "1.2.0" and host().state()["alpha"]["restart"] == "unload",
          "a browser-only version of a module with a server part waits too")
    restart()
    check("alpha" not in mm.server_installed() and mm.installed()["alpha"]["version"] == "1.3.0",
          "... and the start puts it in place and takes the server part away")
    write_module("alpha", version="1.3.1")
    mm.install_local("alpha")
    check(mm.installed()["alpha"]["version"] == "1.3.1" and mm.pending() == {}, "a browser-only module is in place at once")
    mm.remove("alpha")

    # ---- both halves or neither -----------------------------------------------------------------------------------
    write_module("beta", "1.0.0", server={"__init__.py": PLAIN})
    mm.install_local("beta")
    restart()
    fp = mm.server_fingerprint("beta")
    write_module("beta", "1.1.0", server={"__init__.py": PLAIN + "# changed\n"})
    mm.install_local("beta")
    real_swap = mm._swap_in

    def browser_half_fails(mid, staged, server=False):
        if not server:
            raise OSError("no space left on device")
        return real_swap(mid, staged, server)

    mm._swap_in = browser_half_fails
    try:
        h = restart()
    finally:
        mm._swap_in = real_swap
    check(mm.server_fingerprint("beta") == fp and mm.installed()["beta"]["version"] == "1.0.0",
          "when the browser half cannot be put in place, the server half goes back to what it was")
    check(h.enabled() == {"beta": "1.0.0"} and "not put in place" in (h.state()["beta"]["note"] or "") and mm.pending() == {},
          "... the old version runs, the failure is noted and the waiting update is dropped")
    check(not any(n.startswith(".staging") for d in (mm.INSTALL_DIR, mm.SERVER_INSTALL_DIR) for n in os.listdir(d)),
          "... and no staging folder is left behind")
    mm.remove("beta")
    restart()

    # ---- a failing module is left out whole -----------------------------------------------------------------------
    write_module("broken", server={"__init__.py": """
def register(core):
    core.blueprint()
    core.provide("broken.thing", 1)
    core.on_start(lambda: core.need("events").append("broken started"))
    core.on("thing.happened", lambda *a, **k: core.need("events").append("broken heard"))
    raise RuntimeError("no good")
"""})
    write_module("fine", server={"__init__.py": "def register(core):\n    core.provide('fine.thing', 1)\n"})
    write_module("nosyntax", server={"__init__.py": "def register(core:\n"})
    write_module("quits", server={"__init__.py": "import sys\n\ndef register(core):\n    sys.exit(3)\n"})
    write_module("taken", server={"__init__.py": "def register(core):\n    core.blueprint()\n    core.provide('taken.thing', 1)\n"})
    failing = ("broken", "fine", "nosyntax", "quits", "taken")
    for mid in failing:
        mm.install_local(mid)
    events = []
    app = FakeApp()
    app.blueprints["module_taken_main"] = object()          # the name is in use on the app
    h = host(app=app, exports={"events": events})
    try:
        h.load_all()
        check(True, "a module that calls sys.exit does not stop the server's start")
    except BaseException as exc:
        check(False, "a module that calls sys.exit does not stop the server's start (%r)" % (exc,))
    h.start()
    h.emit("thing.happened")
    check(h.enabled() == {"fine": "1.0.0"}, "the server starts with the modules that work")
    check(h.off() == ["broken", "nosyntax", "quits", "taken"], "off(): the ones that are in place but did not load")
    check("RuntimeError: no good" in h.loaded["broken"]["error"], "the failing module's error is kept")
    check("SyntaxError" in h.loaded["nosyntax"]["error"], "a module that does not compile is reported")
    check("SystemExit" in h.loaded["quits"]["error"], "... and so is one that exits")
    check("already in use" in h.loaded["taken"]["error"], "a blueprint name that is taken fails the module")
    check(list(app.blueprints) == ["module_taken_main"] and h.get("broken.thing") is None and h.get("taken.thing") is None
          and events == [], "nothing of a failed module is attached: no route, nothing provided, no hook, no listener")
    check(not any(k.startswith(module_host.PACKAGE_PREFIX + "broken") for k in sys.modules), "its package is dropped")
    check(h.state()["broken"]["restart"] is None and h.state()["broken"]["error"], "state() shows the error, not a pending restart")
    for mid in failing:
        mm.remove(mid)
    restart()

    # ---- folders that cannot be read: a server without modules, not a server that does not start --------------------
    mm.install_local("fine")
    restart()
    real_scan = mm.server_installed

    def unreadable():
        raise PermissionError(13, "Permission denied", mm.SERVER_INSTALL_DIR)

    mm.server_installed = unreadable
    try:
        h = host()
        try:
            got = h.load_all()
            check(got == {} and any("cannot be read" in line for line in LOG), "an unreadable modules folder: no modules, one log line")
        except OSError as exc:
            check(False, "an unreadable modules folder does not stop the start (%r)" % (exc,))
        check(h.state() == {}, "... and state() still answers")
    finally:
        mm.server_installed = real_scan
    mm.remove("fine")
    restart()

    # ---- requires ---------------------------------------------------------------------------------------------------
    order = []
    reg = "def register(core):\n    core.need('order').append(core.id)\n"
    write_module("zzz-base", server={"__init__.py": reg})
    write_module("aaa-needs", server={"__init__.py": reg}, requires=["zzz-base"])
    write_module("pages", "1.0.0")                                   # browser-only
    write_module("with-pages", server={"__init__.py": reg}, requires=["pages"])
    write_module("chain", server={"__init__.py": reg}, requires=["aaa-needs"])
    refused(lambda: mm.install_local("aaa-needs"), "an install whose requirement is not installed", "install them first")
    for mid in ("zzz-base", "aaa-needs", "pages", "with-pages", "chain"):
        mm.install_local(mid)
    h = restart(exports={"order": order})
    check(order.index("zzz-base") < order.index("aaa-needs") < order.index("chain"), "a module loads after the one it requires")
    check(h.running("with-pages"), "a required module without server code only has to be installed")
    refused(lambda: mm.remove("zzz-base"), "removing a module another one needs", "needed by")
    shutil.rmtree(srv("zzz-base"))                                   # gone behind module_manager's back
    h = restart(exports={"order": []})
    check("zzz-base" in h.loaded["aaa-needs"]["error"] and "aaa-needs" in h.loaded["chain"]["error"] and h.running("with-pages"),
          "a module whose requirement is not running is refused, and so is what needs it")

    # ---- overview: what the Settings page is told ---------------------------------------------------------------------
    write_module("gamma", "1.0.0")
    mm.install_local("gamma")
    write_module("gamma", "2.0.0", server={"__init__.py": PLAIN})
    r = row("gamma")
    check(r["installed"] == "1.0.0" and r["local"] == "2.0.0" and r["adds_server"] and r["server"],
          "an offered version that brings the first server code is marked")
    mm.install_local("gamma")
    check(not row("gamma")["adds_server"] and row("gamma")["pending"]["version"] == "2.0.0", "... until it waits to be installed")
    restart()
    shutil.rmtree(web("gamma"))
    shutil.rmtree(os.path.join(src, "gamma"))
    r = row("gamma")
    check(r is not None and r["installed"] is None and r["server_installed"] == "2.0.0" and r["server"],
          "a server part without its browser half has a row")
    mm.install_local("fine")
    h = restart()
    check("fine" not in h.off() and "pages" not in h.off(), "off(): not a module whose server part runs, nor a browser-only one")
    shutil.rmtree(srv("fine"))
    check("fine" in restart().off(), "off(): browser files whose server part is not there")
    shutil.rmtree(web("fine"))
    mm.remove("gamma")
    check(mm.pending()["gamma"]["action"] == "remove", "... and can be removed")

    # ---- what the pages get: slots, public files, the module's browser folder ------------------------------------------
    def page_module(mid, server=None, version="1.0.0"):
        m = write_module(mid, version, server=server)
        folder = os.path.join(src, mid)
        m["files"] += ["look.css", "view.js", "guest.html"]
        m["pages"] = {"music.html": {"head": ["look.css"], "before": ["module.js"], "after": ["view.js"]},
                      "watch.html": {"before": ["view.js"]}}
        m["public"] = ["guest.html", "look.css"]
        m["esm"] = ["view.js"]
        m["root_pages"] = ["guest.html"]
        for name in ("look.css", "view.js", "guest.html"):
            open(os.path.join(folder, name), "w").write("/* %s */" % name)
        json.dump(m, open(os.path.join(folder, "module.json"), "w"))

    BOUND = """
import module_host
routes = module_host.Routes()
NAMES = ("answer",)

@routes.route("/api/slots/hello", methods=["GET"])
def hello():
    return answer            # a name of the server, bound by register()

def register(core):
    core.bind(globals(), NAMES)
    routes.attach(core.blueprint())
    core.provide("slots.page", core.web_path("guest.html"))
    core.provide("slots.folder", core.web_path())
    for bad in ("server/__init__.py", "../x", "nothere.js"):
        try:
            core.web_path(bad)
        except Exception as exc:
            core.need("refusals").append(type(exc).__name__)
"""

    class RuleBlueprint(FakeBlueprint):
        def add_url_rule(self, rule, endpoint, view_fn, **options):
            self.rules = getattr(self, "rules", []) + [(rule, endpoint, view_fn, options)]

    page_module("aslots")                                               # browser-only
    page_module("bslots", server={"__init__.py": BOUND}, version="2.1.0")
    mm.install_local("aslots")
    mm.install_local("bslots")
    PAGE = "<head><!--modules:head--></head><body><!--modules:before--><script src=own.js></script><!--modules:after--></body>"
    h = host()
    got = h.page_html("music.html", PAGE)
    check('href="/js/modules/aslots/look.css?v=1.0.0"' in got and "bslots" not in got,
          "a page gets the files of a browser-only module at once, and nothing of a server module that waits")
    refusals = []
    del LOG[:]
    h = module_host.Host(FakeApp(), tmp, blueprint_factory=RuleBlueprint, log=LOG.append, cache_s=0,
                         exports={"answer": 42, "refusals": refusals})
    h.load_all()
    got = h.page_html("music.html", PAGE)
    head, rest = got.split("</head>")
    check(head.count("<link") == 2 and head.index("aslots/look.css") < head.index("bslots/look.css?v=2.1.0") and "<script" not in head,
          "head slot: the styles of every active module, in order of their ids")
    check(rest.index("aslots/module.js") < rest.index("bslots/module.js") < rest.index("own.js") < rest.index("aslots/view.js")
          and "<!--modules" not in got, "before and after slots: scripts around the page's own")
    check(h.page_html("watch.html", PAGE).count("<script") == 3 and h.page_html("other.html", PAGE).count("<script") == 1,
          "each page gets what is named for it; a page nobody names gets empty slots")
    check(h.page_html("music.html", "<p>plain</p>") == "<p>plain</p>", "a page without slots is left alone")
    check('<script type="module" src="/js/modules/aslots/view.js?v=1.0.0"></script>' in got
          and '<script src="/js/modules/aslots/module.js?v=1.0.0"></script>' in got,
          "a script the module lists as esm is loaded as an ES module, the others as plain scripts")
    shared = h.page_html("music.html", PAGE, public=True)
    check(shared.count('href="/api/public/assets/js/modules/') == 2 and '"/js/modules/' not in shared
          and shared.count("<script") == 1 and "<!--modules" not in shared,
          "a page for signed-out visitors gets only the public files, from below /api/public/")
    check(h.root_pages() == {"guest.html": web("aslots", "guest.html")},
          "root pages: the pages modules bring to /<name>; one name goes to the module whose id sorts first")
    check(h.public_files() == {"js/modules/aslots/guest.html", "js/modules/aslots/look.css",
                               "js/modules/bslots/guest.html", "js/modules/bslots/look.css"},
          "public files: exactly what the active modules list")
    rules = h.app.blueprints["module_bslots_main"].rules
    check(len(rules) == 1 and rules[0][:2] == ("/api/slots/hello", "hello") and rules[0][3] == {"methods": ["GET"]}
          and rules[0][2]() == 42, "Routes: collected at import, attached in register; core.bind gives the server's names")
    check(h.get("slots.page") == web("bslots", "guest.html") and h.get("slots.folder") == web("bslots")
          and refusals == ["ModuleHostError"] * 3, "core.web_path: the module's own browser files and nothing else")
    shutil.rmtree(srv("bslots"))
    h = host()
    h.load_all()
    check("bslots" not in h.page_html("music.html", PAGE) and not any("bslots" in f for f in h.public_files()),
          "a module whose server part is not running adds nothing to pages or public files")
    shutil.rmtree(web("aslots"))
    check(h.root_pages() == {}, "... and brings no root page; neither does a module that is gone")
    os.makedirs(web("aslots"))
    for mid in ("aslots", "bslots"):
        shutil.rmtree(web(mid))

    # ---- the page a shared link opens -----------------------------------------------------------------------------------
    for mid in ("discs", "tapes"):
        m = write_module(mid, server={"__init__.py": "def register(core):\n    pass\n" if mid == "discs" else "def register(core):\n    raise ValueError('no')\n"})
        m.update(files=m["files"] + ["link.html"], share_pages={mid: "link.html"})
        open(os.path.join(src, mid, "link.html"), "w").write(mid)
        json.dump(m, open(os.path.join(src, mid, "module.json"), "w"))
        mm.install_local(mid)
    h = restart()
    page = h.share_page("discs")
    check(page and open(page).read() == "discs", "share_page: the file of the running module's page for that kind of link")
    check([h.share_page(v) for v in ("tapes", "other", "", None)] == [None] * 4,
          "... none for a module that did not load, an unknown kind, or a link without one")
    mm.remove("discs")
    check(restart().share_page("discs") is None, "... and none once the module is gone")
    mm.remove("tapes")

    # ---- a setting's section goes behind the first section that is there ------------------------------------------------
    book = module_host.Settings([{"id": i, "title": i, "fields": []} for i in ("a", "b", "c")], {}, {}, {}, [])
    for new, after in (("x", ("gone", "a")), ("y", ("b", "a")), ("z", ("gone", "too")), ("last", ("c",))):
        book._place(book.schema, [{"id": new, "title": new, "fields": []}], after, "id")
    check([s["id"] for s in book.schema] == ["a", "x", "b", "y", "c", "last", "z"], "after may name several sections: the first one there counts")

    # ---- sites: a page on hosts of its own, a short path, pieces and links in core pages ----------------------------------
    def site_module(mid, name=None, after=None):
        name = name or mid
        m = write_module(mid, server={"__init__.py": "def register(core):\n    core.site_addresses({'id': %r, 'title': 'T'}, after=%r)\n    core.provide(%r, core)\n"
                                                     % (mid, after, mid + ".core")})
        m.update(files=m["files"] + [name + ".html"], root_pages=[name + ".html"], hosts={name: name + ".html"})
        open(os.path.join(src, mid, name + ".html"), "w").write(mid)
        json.dump(m, open(os.path.join(src, mid, "module.json"), "w"))
        mm.install_local(mid)

    site_module("films")
    site_module("songs")
    config = {}
    book_of = lambda: module_host.Settings([{"id": "general", "title": "G", "fields": []}], {}, config, {}, [])
    h = restart(settings=book_of(), exports={"PUBLIC_URL": "https://media.example.org", "AUTH_URLS": ["https://auth.example.org"]})
    check(h.running("films") and config == {"films_site": {"addresses": ["films.*"]}, "songs_site": {"addresses": ["songs.*"]}},
          "sites: the setting is there with its default")
    fronts = lambda *hosts: [h.front_page(x) for x in hosts]
    check(fronts("films.example.org", "FILMS.x:81", "songs.example.org", "media.example.org", "filmsx.example.org", "films", "", None)
          == ["films.html", "films.html", "songs.html", None, None, None, None, None], "... the front page of films.* and of nothing else")
    config["films_site"]["addresses"] = ["films.*", "https://songs.example.org", "https://cinema.example.net:8443", "junk", 7]
    check(fronts("songs.example.org", "songs.example.org:443", "songs.other.org", "cinema.example.net:8443", "cinema.example.net")
          == ["films.html", "films.html", "songs.html", "films.html", None], "... a full address goes before a prefix, with its port; junk is passed over")
    check([h.short_page(x) for x in ("films", "films/", "Films", "films//", "/films", "films/x", "", "/", "films.html")]
          == ["films.html"] * 2 + [None] * 7, "... the short path: the exact name, one slash at most")
    check(h.site_url("films") == "https://songs.example.org" and h.site_url("songs") == h.site_url("nobody") == "", "... site_url: the first full address")
    check(h.site_links("media.example.org") == {"films": "https://songs.example.org/"}
          and h.site_links("cinema.example.net:8443") == {"main": "https://media.example.org", "songs": "https://media.example.org/songs"}
          and h.site_links("films.example.org") == h.site_links("192.168.1.5:8000") == h.site_links(None) == {}, "... links: full ones only on a host that is known")
    MARKED = ('<head><!--modules:head--></head><!--module:films--><a class="x" href="/films" data-site="films">F</a><!--/module:films-->'
              '<!--module:gone--><a href="/gone">G</a><!--/module:gone--><a data-site="main" href="/media.html#a">M</a>')
    got = h.page_html("p.html", MARKED, host="media.example.org")
    check('href="https://songs.example.org/" data-site="films"' in got and 'href="/media.html#a"' in got and "gone" not in got and "<!--" not in got
          and '<script>window.AtriSites = {"films": "https://songs.example.org/"};</script></head>' in got, "pieces and links of a core page")
    got = h.page_html("p.html", MARKED, host="cinema.example.net:8443")
    check('href="https://media.example.org/media.html#a"' in got and 'href="/films"' in got, "... and on the site's own address: back to the main one")
    check(h.page_html("p.html", MARKED, host="media.example.org", public=True) == h.page_html("p.html", MARKED)
          == '<head></head><a class="x" href="/films" data-site="films">F</a><a data-site="main" href="/media.html#a">M</a>',
          "... a page for signed-out visitors, or on an unknown host, keeps its links")
    check(h.page_html("p.html", "<!--module:films--><b>1</b><!--/module:films-->") == "<b>1</b>", "... a page needs no slot for that")
    ask = lambda name, *lines: h.site_problems(name, "k", list(lines))
    check(ask("songs", "songs.*", "https://a.example.net") == {} and "main address" in ask("songs", "https://media.example.org/")["k"]
          and "sign-in site" in ask("songs", "https://AUTH.example.org:443")["k"] and 'site "films"' in ask("songs", "https://songs.example.org")["k"]
          and ask("films", "https://songs.example.org") == {} and "whole address" in ask("songs", "films.*")["k"], "the check of the setting: taken addresses")
    good = {"https://Films.Example.NET/": "https://films.example.net", "http://h:80": "http://h", "https://h:8443": "https://h:8443",
            "http://192.168.1.5:8000": "http://192.168.1.5:8000", "https://b\u00fccher.example": "https://xn--bcher-kva.example"}
    check(all(module_host.site_address(k) == v for k, v in good.items()), "an address in its one form")
    for bad in ("", "films", "films.example.net", "//films.example.net", "https://", "https://a/b", "https://a?b", "https://a#b", "https://a:b@c", "https://*.a.b",
                "https://a b", "https://a_b.c", "https://a:99999", "https://[::1]", "javascript:alert(1)", "https://a..b", 'https://a".b'):
        try:
            module_host.site_address(bad)
            check(False, "not an address: %r" % bad)
        except ValueError:
            check(True, "not an address: %r" % bad)
    core_of = h.get("films.core")
    check(core_of.site_url("films") == "https://songs.example.org" and core_of.page_there("songs.html") and not core_of.page_there("nothing.html"),
          "core.site_url, core.page_there")
    config["films_site"]["addresses"] = []
    check(h.front_page("films.example.org") is None and h.short_page("films") == "films.html" and h.site_links("media.example.org") == {},
          "an empty list: no host of its own, the short path stays")
    h = restart(settings=book_of(), exports={})
    check(config["films_site"]["addresses"] == [] and h.front_page("films.example.org") is None, "... also after a restart")
    config["films_site"]["addresses"] = ["https://f.example.net"]
    check(h.site_links("f.example.net") == {} and h.front_page("f.example.net") == "films.html", "without MEDIA_PUBLIC_URL: no full links, the address works")
    old = os.path.join(h.web_dir(), "films.html")
    open(old, "w").write("the page from before")
    os.makedirs(os.path.join(h.web_dir(), "songs"))
    h = restart(settings=book_of())
    check("web_files/films.html hides" in h.notes.get("films", "") and any("[Warning] module films" in line for line in LOG)
          and h.short_page("songs") is None and "web_files/songs hides" in h.notes.get("songs", ""), "an old page or folder that hides a module's is said")
    os.remove(old)
    os.rmdir(os.path.join(h.web_dir(), "songs"))
    site_module("aaa", "films")
    h = restart(settings=book_of())
    check(h.short_page("films") == "films.html" and h.root_pages()["films.html"] == web("aaa", "films.html"),
          "two modules with one name: the one whose id sorts first has it")
    for mid in ("aaa", "films", "songs"):
        shutil.rmtree(srv(mid))
        shutil.rmtree(web(mid))

    # ---- settings from modules ------------------------------------------------------------------------------------------
    SETTER = """
def problems(clean):
    return {"tint.cap": "must be one of the caps"} if clean.get("tint.cap") not in (None, 10, 20) else {}

def register(core):
    core.settings({"id": "tint", "title": "Tint"},
                  [{"key": "tint.on", "type": "bool", "label": "On"}],
                  defaults={"tint": {"on": True, "cap": 10, "list": [1]}, "loose": 3}, after=%r)
    core.settings("tint", [{"key": "tint.cap", "type": "int", "label": "Cap"}], after="", check=problems)
    core.settings("general", [{"key": "loose", "type": "int", "label": "Loose"}], after="b")
    core.settings("general", [{"key": "first", "type": "int", "label": "First"}], after="", read={"first": lambda: 7})
    core.settings("general", [{"key": "tint.list", "type": "ints", "label": "Last"}], after="nobody has this key")
"""

    def book(config=None):
        return module_host.Settings(
            [{"id": "general", "title": "General", "fields": [{"key": k, "type": "int", "label": k} for k in ("a", "b", "c")]},
             {"id": "zoo", "title": "Zoo", "fields": [{"key": "z", "type": "int", "label": "z"}]}],
            {"a": 1, "b": 2, "c": 3, "z": 4}, {"a": 1, "b": 2, "c": 3, "z": 4} if config is None else config, {}, [])

    def with_module(server, config=None, extra=()):
        """A start with these modules only: (host, settings book)."""
        for mid in mm.server_installed():
            shutil.rmtree(srv(mid))
            shutil.rmtree(web(mid), ignore_errors=True)
        for mid, text in [("setter", server)] + list(extra):
            write_module(mid, server={"__init__.py": text})
            mm.install_local(mid)
        b = book(config)
        return restart(settings=b), b

    before = json.dumps([book().schema, book().defaults])
    h, b = with_module(SETTER % "general")
    general = [f["key"] for f in b.section("general")["fields"]]
    check(h.running("setter") and [s["id"] for s in b.schema] == ["general", "tint", "zoo"], "a module's section goes behind the one it names")
    check([f["key"] for f in b.section("tint")["fields"]] == ["tint.cap", "tint.on"], "more fields in the module's own section; \"\" puts them first")
    check(general == ["first", "a", "b", "loose", "c", "tint.list"],
          "fields in one of the server's sections: first, behind a named field, and last when that field is not there")
    check(b.defaults["tint"]["cap"] == 10 and b.defaults["loose"] == 3, "the defaults are the server's defaults")
    check(b.config["tint"] == {"on": True, "cap": 10, "list": [1]} and b.config["loose"] == 3
          and b.config["tint"] is not b.defaults["tint"] and b.config["tint"]["list"] is not b.defaults["tint"]["list"],
          "what config.json lacks is filled in, with a copy")
    check(b.readers["first"]() == 7 and len(b.checks) == 1 and b.checks[0][0] == ("tint.cap",)
          and b.checks[0][1]({"tint.cap": 11}) == {"tint.cap": "must be one of the caps"} and b.checks[0][1]({"tint.cap": 20}) == {},
          "a reader for its key; a check with the keys of its own call")
    cfg = {"a": 1, "tint": {"cap": 20, "old": "kept"}, "loose": 9}
    h, b = with_module(SETTER % "general", cfg)
    check(cfg["tint"] == {"cap": 20, "old": "kept", "on": True, "list": [1]} and cfg["loose"] == 9, "what config.json holds wins over the defaults")
    cfg = {"tint": "broken by hand"}
    h, b = with_module(SETTER % "general", cfg)
    check(h.running("setter") and cfg["tint"] == "broken by hand", "a block that is no block in config.json is left as it is")
    h, b = with_module(SETTER % "a section of a module that is not installed")
    check([s["id"] for s in b.schema] == ["general", "zoo", "tint"], "a section whose \"after\" is not there goes last")
    h, b = with_module(SETTER % "")
    check([s["id"] for s in b.schema] == ["tint", "general", "zoo"], "after \"\": the first section")

    h, b = with_module(SETTER % "general" + "    raise RuntimeError('late')\n")
    check(not h.running("setter") and json.dumps([b.schema, b.defaults]) == before and not b.readers and not b.checks
          and "tint" not in b.config, "a module that fails after asking leaves no setting behind")
    one = 'def register(core):\n    core.settings(%s)\n'
    ok_field = '[{"key": "new", "type": "int", "label": "New"}]'
    for args, needle, what in (
            ('"general", [{"key": "a", "type": "int", "label": "A"}]', "exist already: a", "a key the server has"),
            ('"nowhere", %s, defaults={"new": 1}' % ok_field, "no settings section 'nowhere'", "a section that does not exist"),
            ('{"id": "zoo", "title": "Zoo"}, %s, defaults={"new": 1}' % ok_field, "section 'zoo' already", "a new section with a taken id"),
            ('{"id": "x"}, %s, defaults={"new": 1}' % ok_field, "a new settings section is", "a new section without a title"),
            ('"general", %s' % ok_field, "'new' has no default", "a field without a default"),
            ('"general", %s, defaults={"new": 1, "z": 5}' % ok_field, "defaults that exist already: z", "a default the server has"),
            ('"general", [{"key": "new", "type": "int"}], defaults={"new": 1}', "needs a key, a type and a label", "a field without a label"),
            ('"general", [], defaults={"new": 1}', "needs a key", "no field at all"),
            ('"general", %s, defaults={"new": {1}}' % ok_field, "plain JSON", "a default that is no JSON"),
            ('"general", %s, defaults={"new": 1}, read={"other": len}' % ok_field, "names no field of this call", "a reader for another key")):
        h, b = with_module(one % args)
        err = h.state()["setter"]["error"] or ""
        check(needle in err and json.dumps([b.schema, b.defaults]) == before, "refused: %s (%s)" % (what, err))
    h, b = with_module(one % ('"general", %s, defaults={"new": 1}' % ok_field),
                       extra=[("setter-two", one % ('"general", %s, defaults={"new": 2}' % ok_field))])
    check(h.running("setter") and not h.running("setter-two") and b.defaults["new"] == 1, "two modules cannot have the same key: the second is left out")
    h = restart()
    check("takes no settings" in h.state()["setter"]["error"], "a host without settings refuses the module that asks for some")
    for mid in ("setter", "setter-two"):
        shutil.rmtree(srv(mid))
        shutil.rmtree(web(mid))

    # ---- decorators of the server on a moved section's views --------------------------------------------------------------
    LATE = """import module_host
NAMES = ("guard",)
guard = module_host.late_decorator(globals(), "guard")

@guard
def view(x):
    "what it does"
    return "in " + x

def register(core):
    core.provide("late.view", view)
    core.provide("late.unbound", module_host.late_decorator({}, "nobody")(lambda: "in"))
    core.bind(globals(), NAMES)
"""
    door = {"open": False}

    def guard(fn):
        return lambda *a: fn(*a) if door["open"] else "refused"
    h, b = with_module(LATE)
    check("does not export 'guard'" in (h.state()["setter"]["error"] or ""), "the name of a late decorator is asked for like any other")
    h = restart(exports={"guard": guard})
    view = h.get("late.view")
    check(h.running("setter") and view.__name__ == "view" and view.__doc__ == "what it does", "a view under a late decorator keeps its name")
    check(view("x") == "refused", "... and is refused by the server's real decorator")
    door["open"] = True
    check(view("x") == "in x", "... which also lets it through")
    try:
        got = h.get("late.unbound")()
    except (KeyError, RecursionError) as exc:
        got = type(exc).__name__
    check(got == "KeyError", "a late decorator nobody bound never runs the view (%s)" % got)
    space = {}
    space["g"] = module_host.late_decorator(space, "g")
    try:
        got = space["g"](lambda: "in")()
    except (KeyError, RecursionError) as exc:
        got = type(exc).__name__
    check(got == "RecursionError", "... nor one that still stands for itself (%s)" % got)
    for mid in ("setter",):
        shutil.rmtree(srv(mid))
        shutil.rmtree(web(mid))
    names_tool = os.path.join(ROOT, "tools", "module_names.py")
    if os.path.isfile(names_tool):
        import importlib.util
        spec = importlib.util.spec_from_file_location("module_names", names_tool)
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        path = os.path.join(tmp, "late.py")
        for text, want in ((LATE, ([], [])), (LATE.replace('("guard",)', "()"), (["guard"], []))):
            with open(path, "w") as f:
                f.write(text)
            check(tool.check(path) == want, "module_names.py: a late decorator counts as asked for only when NAMES has it %s" % (want,))

    # ---- the modules in this checkout ---------------------------------------------------------------------------------
    real = os.path.join(ROOT, "modules")
    for mid, m in mm.local_sources(real).items():
        check("error" not in m, "modules/%s is a valid module%s" % (mid, ": " + m["error"] if "error" in m else ""))
except Exception:
    traceback.print_exc()
    check(False, "exception")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("ALL PASS" if not FAILS else "%d FAILED: %s" % (len(FAILS), FAILS))
sys.exit(1 if FAILS else 0)
