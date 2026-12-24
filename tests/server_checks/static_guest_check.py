"""serve_static's gate for signed-in non-admins (guests, users) and anonymous visitors, out of a
STAGED server.py's AST over a temp web_files tree: every signed-in account gets the front end's
scripts (js/ incl. js/vendor/ - the media browser's and the VR viewer's modules), still gets the
redirect to /media.html for admin pages and the pages not on the list, a path trick through the
js/ prefix (.. / backslash / non-.js) gets nothing, and an anonymous visitor still gets only the
public share's scripts and css.

The VR viewer is an optional module: /vr.html (the standalone VR entry page) is a root page of that
module, so every signed-in account gets it while the module is installed and nobody does without it; its
scripts come with the js/ rule, its pictures with the module asset rule, and anonymous visitors still get
the login redirect. The module here is a stand-in with the same shape, installed by module_manager into the
temp tree and served through module_host (both from next to the staged server.py).

  venv/bin/python static_guest_check.py /tmp/.../server.py     (via writeguard.py in run_all.sh)
"""
import ast
import json
import os
import shutil
import sys
import tempfile

BASE = os.environ.get("ATRIHORD_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER = os.path.abspath(sys.argv[1])
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(SERVER))
tmp = tempfile.mkdtemp(prefix="static_guest_check_")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f" - {detail}" if detail and not ok else ""))


tree = ast.parse(open(SERVER, encoding="utf-8").read())
defs = {}
ns = {"__name__": "harness", "__file__": os.path.join(BASE, "server.py")}
for node in tree.body:
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        try:
            exec(compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec"), ns)
        except Exception:
            pass
    elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
        defs[node.name] = node
    elif isinstance(node, ast.Assign):
        for t in node.targets:
            if isinstance(t, ast.Name):
                defs.setdefault(t.id, node)


def load(name):
    code = compile(ast.Module(body=[defs[name]], type_ignores=[]), SERVER, "exec")
    exec(code, ns)


WEB = os.path.join(tmp, "web_files")
files = {"index.html": "admin", "settings.html": "admin", "media.html": "m", "music.html": "m", "genres.html": "g",
         "music_share.html": "s", "public_share.html": "p", "js/app.js": "a", "js/settings.js": "s",
         "js/media.js": "m", "js/media-select.js": "ms", "js/vendor/leaflet.js": "t",
         "js/vendor/leaflet.LICENSE.txt": "lic",
         "js/media.js.bak_sourceid": "bak", "js/public_share.js": "ps", "css/main.css": "c", "downloads/x.jpg": "d"}
for rel, text in files.items():
    full = os.path.join(WEB, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    open(full, "w").write(text)

for n in ("app", "GUEST_ALLOWED_FILES", "guest_script_ok", "media_page_response", "module_page_html",
          "module_page_response", "module_root_page", "module_asset_ok",
          "FILTER_OPTIONS_PLACEHOLDER", "serve_static", "is_admin"):
    load(n)
ns["WEB_FILES_DIR"] = WEB

# The stand-in VR module: a root page, scripts, a vendored library with its licence, a picture.
import module_host  # noqa: E402
import module_manager as mm  # noqa: E402
VR_FILES = {"module.js": "m", "vr.html": "vr", "app.js": "va", "host.js": "vh", "page.js": "vp", "vr-logic.js": "l",
            "vr-viewer.js": "v", "vendor/three.module.min.js": "t", "vendor/three.LICENSE.txt": "lic", "scene.webp": "w"}
MANIFEST = {"id": "vr", "name": "VR viewer", "version": "1.0.0", "description": "stand-in",
            "files": ["module.json"] + sorted(VR_FILES), "root_pages": ["vr.html"]}
SOURCE = os.path.join(tmp, "modules")
for rel, text in dict(VR_FILES, **{"module.json": json.dumps(MANIFEST)}).items():
    full = os.path.join(SOURCE, "vr", *rel.split("/"))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    open(full, "w").write(text)
# ... and one of the 2D to 3D module's, browser-only here: only where its script may be loaded is looked at.
for rel, text in {"module.json": json.dumps({"id": "stereo3d", "name": "2D to 3D", "version": "1.0.0", "description": "stand-in",
                                             "files": ["module.json", "module.js", "stereo3d.js"], "public": ["stereo3d.js"]}),
                  "module.js": "m", "stereo3d.js": "3"}.items():
    full = os.path.join(SOURCE, "stereo3d", rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    open(full, "w").write(text)
mm.INSTALL_DIR = os.path.join(WEB, "js", "modules")
mm.PREVIOUS_DIR = os.path.join(mm.INSTALL_DIR, ".previous")
mm.REMOVED_DIR = os.path.join(mm.INSTALL_DIR, ".removed")
mm.SERVER_INSTALL_DIR = os.path.join(tmp, "server_modules")
HOST = module_host.Host(ns["app"], tmp, exports={}, log=lambda line: None, cache_s=0)
HOST.load_all()
ns["MODULES"] = HOST
ns["is_watch_host"] = lambda: False
USER = {"cur": None}
ns["get_authenticated_user"] = lambda: USER["cur"]
ns["is_music_host"] = lambda: False
ns["static_filter_options"] = lambda: {}
ns["login_redirect_for"] = lambda url: ns["redirect"]("/login-elsewhere")
ns["send_from_directory"] = lambda d, p: ns["app"].response_class(open(os.path.join(d, p)).read(), 200)
app = ns["app"]


def get(filename, user):
    USER["cur"] = user
    with app.test_request_context("/" + filename):
        resp = ns["serve_static"](filename)
        if isinstance(resp, tuple):
            return resp[1], None
        return resp.status_code, resp.headers.get("Location")


GUEST = {"username": "g", "role": "guest"}
USERR = {"username": "u", "role": "user"}
ADMIN = {"username": "a", "role": "admin"}
SCRIPTS = ["js/modules/stereo3d/stereo3d.js", "js/media-select.js", "js/vendor/leaflet.js", "js/media.js", "js/public_share.js"]
VR_SCRIPTS = ["js/modules/vr/vr-viewer.js", "js/modules/vr/vr-logic.js", "js/modules/vr/vendor/three.module.min.js",
              "js/modules/vr/app.js", "js/modules/vr/host.js", "js/modules/vr/page.js"]
for who, u in (("guest", GUEST), ("user", USERR)):
    check("%s: without the VR module there is no vr.html (redirect, like any page not on the list)" % who,
          get("vr.html", u) == (302, "/media.html"), get("vr.html", u))
check("admin: without the VR module vr.html is a 404", get("vr.html", ADMIN)[0] == 404, get("vr.html", ADMIN))
check("the list no longer names vr.html: it comes with the module", "vr.html" not in ns["GUEST_ALLOWED_FILES"])
mm.install_local("vr", source_dir=SOURCE)
mm.install_local("stereo3d", source_dir=SOURCE)
check("the VR stand-in is installed and brings vr.html", HOST.root_pages().get("vr.html", "").endswith("vr.html"), HOST.root_pages())
for who, u in (("guest", GUEST), ("user", USERR)):
    check("%s: the VR module's scripts incl. its vendored library are 200" % who, all(get(s, u)[0] == 200 for s in VR_SCRIPTS),
          [(s, get(s, u)) for s in VR_SCRIPTS if get(s, u)[0] != 200])
    check("%s: the VR module's pictures are 200, its licence text and its files behind /vr.html's back are not" % who,
          get("js/modules/vr/scene.webp", u)[0] == 200
          and all(get(s, u) == (302, "/media.html") for s in ("js/modules/vr/vendor/three.LICENSE.txt", "js/modules/vr/vr.html",
                                                              "js/modules/vr/module.json")),
          [(s, get(s, u)) for s in ("js/modules/vr/scene.webp", "js/modules/vr/vendor/three.LICENSE.txt", "js/modules/vr/vr.html")])
    check("%s: every front-end script incl. js/vendor/ is 200" % who, all(get(s, u)[0] == 200 for s in SCRIPTS),
          [(s, get(s, u)) for s in SCRIPTS if get(s, u)[0] != 200])
    check("%s: the listed pages and css/downloads still work" % who,
          all(get(s, u)[0] == 200 for s in ("media.html", "music.html", "genres.html", "css/main.css", "downloads/x.jpg")))
    check("%s: vr.html (the standalone VR page) is served" % who, get("vr.html", u)[0] == 200, get("vr.html", u))
    check("%s: vr.html's look-alikes are not: another page, a path trick and a directory" % who,
          all(get(s, u) == (302, "/media.html") for s in ("vr.htm", "vr.html/", "VR.html", "js/vr.html", "vr")),
          [(s, get(s, u)) for s in ("vr.htm", "vr.html/", "VR.html", "js/vr.html", "vr")])
    check("%s: admin HTML pages are still redirected to /media.html" % who,
          all(get(s, u) == (302, "/media.html") for s in ("index.html", "settings.html", "music_share.html", "public_share.html")),
          [(s, get(s, u)) for s in ("index.html", "settings.html")])
    check("%s: a .bak, a .txt or a non-js file under js/ is not served" % who,
          all(get(s, u) == (302, "/media.html") for s in ("js/media.js.bak_sourceid", "js/vendor/leaflet.LICENSE.txt", "js/")))
    tricks = ["js/../settings.html", "js/vendor/../../settings.html", "js/../index.html", "js/./media.js",
              "js//media.js", "js\\..\\settings.html", "js/..%2fsettings.html", "js/../js/../settings.html",
              "js/../../server.py"]
    got = [(t, get(t, u)) for t in tricks]
    check("%s: path tricks through the js/ prefix get nothing (redirect, never the file)" % who,
          all(r[0] == 302 for _, r in got), got)
check("guest_script_ok is a pure path rule", ns["guest_script_ok"]("js/a.js") and not ns["guest_script_ok"]("a.js")
      and not ns["guest_script_ok"]("css/a.js") and not ns["guest_script_ok"]("js/a.html") and not ns["guest_script_ok"]("js/../a.js"))
check("admin: everything incl. admin pages, scripts and vendor, and vr.html",
      all(get(s, ADMIN)[0] == 200 for s in ("index.html", "settings.html", "js/app.js", "js/vendor/leaflet.js", "vr.html",
                                            "js/modules/vr/vendor/three.module.min.js")))
check("anonymous: the VR scripts, vendor and admin pages get the login redirect, nothing served",
      all(get(s, None) == (302, "/login-elsewhere") for s in
          ("js/modules/vr/vr-viewer.js", "js/modules/vr/vr-logic.js", "js/modules/stereo3d/stereo3d.js", "js/modules/vr/vendor/three.module.min.js",
           "js/media-select.js", "index.html", "settings.html", "media.html", "js/app.js", "vr.html", "js/modules/vr/app.js",
           "js/modules/vr/scene.webp")))
check("anonymous: the public share's own scripts and css are unchanged",
      all(get(s, None)[0] == 200 for s in ("js/public_share.js", "css/main.css")))
open(os.path.join(WEB, "vr.html"), "w").write("the server's own")
USER["cur"] = GUEST
with app.test_request_context("/vr.html"):
    own = ns["serve_static"]("vr.html")
check("a page of web_files goes before a module's page of the same name", own.get_data() == b"the server's own", own.get_data())
os.remove(os.path.join(WEB, "vr.html"))
# the real module, where this checkout has it: /vr.html is its root page
for place in (os.path.dirname(SERVER), os.environ.get("LIVE_DIR") or "", BASE):
    real = os.path.join(place, "modules", "vr", "module.json")
    if place and os.path.isfile(real):
        check("modules/vr brings vr.html as a root page", json.load(open(real, encoding="utf-8")).get("root_pages") == ["vr.html"])
        break
else:
    print("SKIP modules/vr is not in the stage, the app folder or this checkout")
shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if RESULTS and all(RESULTS) else f"{RESULTS.count(False)} FAILED")
