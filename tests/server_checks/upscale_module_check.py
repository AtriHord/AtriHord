"""Harness: live upscaling as an optional module (modules/upscale), with and without it.

    python tests/server_checks/upscale_module_check.py <staged server.py>

What the other upscaling harnesses (cover, shareup, model..., upscale_...) do not look at because they always have the
module and a worker that has everything:
- who gets which answer from the module's nine routes, and that server.py has none of it by itself
- the four pages with and without the module, and what a signed-out visitor may load
- the watch site's artwork on a server without upscaling: no job, no switch, the 4K copies already made still served
- a GPU worker on which upscaling, or the one model that is asked for, is not installed; one that does not say
- what the module says stays behind when it is removed

server.py's functions come out of its AST, the module is loaded the way the server does. Temp folders, a fake worker_call
and no network; the job loop is not started: a job is run by hand where one is needed.
"""
import ast
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import types
import urllib.request

BASE = os.environ.get("ATRIHORD_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER = os.path.abspath(sys.argv[1])
STAGE = os.path.dirname(SERVER)
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE)
sys.path.insert(0, STAGE)
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="upscale_module_check_")
os.environ["MEDIA_AI_DIR"] = os.path.join(TMP, "ai")
os.makedirs(os.environ["MEDIA_AI_DIR"])

import module_part                      # noqa: E402
import gpu_control                      # noqa: E402
from PIL import Image                   # noqa: E402

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail and not cond else ""), flush=True)


tree = ast.parse(open(SERVER, encoding="utf-8").read())
defs = {}
ns = {"__name__": "harness", "__file__": os.path.join(TMP, "server.py")}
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


def resolve(thunk):
    for _ in range(400):
        try:
            return thunk()
        except NameError as exc:
            missing = getattr(exc, "name", None) or str(exc).split("'")[1]
            if missing in ns or missing not in defs:
                raise
            load(missing)
    raise RuntimeError("names did not resolve")


def load(name):
    code = compile(ast.Module(body=[defs[name]], type_ignores=[]), SERVER, "exec")
    resolve(lambda: exec(code, ns))


def call(names, fn, path, *args, method="GET", body=None):
    """(status, JSON or None) of one of server.py's or the module's view functions."""
    with ns["app"].test_request_context(path, method=method, json=body):
        rv = resolve(lambda: names[fn](*args))
        resp, status = rv if isinstance(rv, tuple) else (rv, rv.status_code)
        data = resp.get_json(silent=True) if resp.mimetype == "application/json" else None
        resp.close()
    return status, data


def refuse(*a, **k):
    raise AssertionError("the harness let a request out")


urllib.request.urlopen = refuse

# ---------------------------------------------------------------- the world: one library, three people, one share
LIB = os.path.join(TMP, "lib")
CACHE = os.path.join(TMP, "cache")
os.makedirs(os.path.join(LIB, "shared"))
os.makedirs(CACHE)
for name, colour in (("one", (200, 30, 90)), ("two", (30, 200, 90)), ("three", (1, 2, 3)), ("four", (4, 5, 6))):
    Image.new("RGB", (300, 200), colour).save(os.path.join(LIB, "shared", name + ".png"))
with open(os.path.join(TMP, "config.json"), "w", encoding="utf-8") as fh:
    json.dump({}, fh)
ADMIN, GUEST = {"username": "alice", "role": "admin"}, {"username": "bob", "role": "guest"}
WHO = {"user": ADMIN}
ANSWER = {"value": {"state": "unavailable", "error": ""}, "asked": 0}


def fake_worker_call(path, timeout=3):
    ANSWER["asked"] += 1
    assert path == "/v1/features", path
    if isinstance(ANSWER["value"], Exception):
        raise ANSWER["value"]
    return ANSWER["value"]


ns.update(CONFIG_FILE=os.path.join(TMP, "config.json"), BASE_DIR=TMP, get_authenticated_user=lambda: WHO["user"],
          load_shares=lambda: [{"id": "tok", "kind": "folder", "path": "shared", "root": "downloads"}],
          get_root=lambda root_id: {"id": root_id, "path": LIB} if root_id == "downloads" else None,
          root_visible_to=lambda user, root: root == "downloads", media_dimensions_map=lambda: {})
for name in ("app", "CONFIG", "DEFAULT_CONFIG", "SETTINGS_SCHEMA"):
    load(name)
app = ns["app"]

# ================================================================ without the module
EXPORTS = next(kw.value for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "MODULES"
               for kw in n.value.keywords if kw.arg == "exports")
routes = [d.args[0].value for f in defs.values() if isinstance(f, ast.FunctionDef) for d in f.decorator_list
          if isinstance(d, ast.Call) and getattr(d.func, "attr", "") == "route" and "upscale" in str(d.args[0].value)]
check("server.py has no upscaling route of its own", routes == [], routes)
check("... no default and no section", "live_upscale" not in ns["DEFAULT_CONFIG"]
      and "live_upscale" not in [s["id"] for s in ns["SETTINGS_SCHEMA"]])


class Nobody:
    """MODULES of a server on which no module runs."""
    running = staticmethod(lambda mid: False)
    get = staticmethod(lambda name, default=None: default)
    emit = staticmethod(lambda *a, **k: None)


ns["MODULES"] = Nobody
check("the GPU settings have no row for it", "upscale" not in
      [t["id"] for t in gpu_control.TASKS if not t.get("module") or Nobody.running(t["module"])]
      and "upscale" in gpu_control.TASK_IDS)

# ---- the watch site's artwork (modules/watch), on a host of its own that has no upscaling
watch_part = module_part.load_beside(SERVER, "watch", ns, load, TMP, GPU=gpu_control.Control(lambda: {}, None, None))
watch = watch_part.names
watch_metadata = watch["watch_metadata"]
ART = os.path.join(TMP, "art", "show1")
os.makedirs(ART)
for name, data in (("poster.jpg", b"master"), ("poster.up.webp", b"4K copy")):
    with open(os.path.join(ART, name), "wb") as fh:
        fh.write(data)
failed = []
store = types.SimpleNamespace(mark_upscale_failed=lambda *a: failed.append(a))
meta_cache = types.SimpleNamespace(path=lambda owner, name: os.path.join(TMP, "art", owner, name),
                                   best=lambda owner, name: os.path.join(ART, "poster.up.webp"), variant=lambda *a: None,
                                   dir=lambda owner: ART)
todo = [("show1", "poster.jpg", "photo", (1000, 1500))]
watch_metadata.pending_upscales = lambda *a: (list(todo), 3)
watch_metadata.summary = lambda *a: {}
watch.update(_meta_store=store, _meta_cache=meta_cache, _meta_creds=lambda: {},
             _meta_catalog=lambda: {"shows": {"show1": {"root": "downloads"}}},
             _meta_imdb=types.SimpleNamespace(updated=lambda: None))
status, data = call(watch, "watch_meta_settings_get", "/api/watch/meta/settings")
check("the watch settings answer, and say there is no upscaling", status == 200 and data["upscale"] is None, (status, data))
check("... its button is gone too", call(watch, "watch_meta_upscale", "/api/watch/meta/upscale", method="POST")[0] == 404)
check("... and the hourly round starts no job", watch["_meta_upscale_job"]() is False)
with app.test_request_context("/api/watch/art/show1/poster.jpg"):
    resp = watch["watch_art"]("show1", "poster.jpg")
    resp.direct_passthrough = False
    body = resp.get_data()
    resp.close()
check("a 4K copy made earlier is still what the watch site shows", resp.status_code == 200 and body == b"4K copy", body)

# ================================================================ with it
part = module_part.load_beside(SERVER, "upscale", ns, load, TMP, worker_call=fake_worker_call)
up, host = part.names, part.host
ns["MODULES"] = host
watch_part.host.provided.update({name: host.get(name) for name in ("upscale.artwork", "upscale.busy", "upscale.lacks")})
ns["CONFIG"]["live_upscale"].update(cache_dir=CACHE)
up["worker_upscale_limit_px"] = lambda refresh=False: 256_000_000
exported = {k.value for k in EXPORTS.keys}
check("server.py exports everything the module asks for", set(up["NAMES"]) <= exported, sorted(set(up["NAMES"]) - exported))
MANIFEST = json.load(open(os.path.join(module_part.source(SERVER, "upscale"), "module.json"), encoding="utf-8"))
check("module.json: a default install, with what it needs of the GPU worker", MANIFEST.get("install_default") is True
      and MANIFEST.get("worker") == ["upscale"] and MANIFEST.get("worker_extra") == ["ultrasharp"], MANIFEST)
ids = [s["id"] for s in ns["SETTINGS_SCHEMA"]]
check("its section is behind the trimmed videos' (behind the song covers with the music module: settings_server_check)",
      "live_upscale" in ids and ids.index("live_upscale") == ids.index("video_trim") + 1, ids)

# ---- the nine routes: signed out, a guest, an admin
PIC = {"root": "downloads", "path": "shared/one.png", "need_w": 600, "need_h": 400}
app.testing = True                      # an error in a view comes out here: resolve() loads what it still misses
client = app.test_client()


def web(method, url, body=None):
    return resolve(lambda: client.open(url, method=method, json=body))


KEY = "0" * 40
for method, url, want in (
        ("GET", "/api/media/upscale/config", (401, 200, 200)),
        ("POST", "/api/media/upscale", (401, 200, 200)),
        ("POST", "/api/media/upscale/model", (401, 200, 200)),
        ("GET", "/api/media/upscaled?key=" + KEY, (401, 404, 404)),
        ("GET", "/api/media/upscale/stats", (401, 403, 200)),
        ("POST", "/api/media/upscale/clear", (401, 403, 200)),
        ("GET", "/api/public/share/tok/upscale/config", (200, 200, 200)),
        ("POST", "/api/public/share/tok/upscale", (200, 200, 200)),
        ("GET", "/api/public/share/tok/upscaled?key=" + KEY, (404, 404, 404))):
    got = []
    for user in (None, GUEST, ADMIN):
        WHO["user"] = user
        got.append(web(method, url, dict(PIC, model=None, check_only=True) if method == "POST" else None).status_code)
    check(f"{method} {url.split('?')[0]}: signed out, guest, admin", tuple(got) == want, got)
WHO["user"] = ADMIN
rules = {r.rule for r in app.url_map.iter_rules() if "upscale" in r.rule and not r.rule.startswith("/api/watch/")}
check("... and those are all of them", len(rules) == 9, sorted(rules))
check("an unknown link is 404", web("GET", "/api/public/share/nope/upscale/config").status_code == 404)


# ---- the pages
MUSIC_PAGES = {"music.html": "js/modules/music/music.js", "music_share.html": "js/modules/music/music_share.js"}


def web_file(name):
    if name in MUSIC_PAGES:
        page = open(os.path.join(module_part.source(SERVER, "music"), name), encoding="utf-8").read()
        return page.replace("<!--modules:after-->", '<script src="/%s"></script><!--modules:after-->' % MUSIC_PAGES[name])
    for root in (STAGE, os.environ.get("LIVE_DIR") or STAGE, BASE, REPO):
        path = os.path.join(root, "web_files", name)
        if os.path.isfile(path):
            return open(path, encoding="utf-8").read()
    sys.exit("FAIL no web_files/" + name)


import module_host  # noqa: E402
UPSCALE_TAG = re.compile(r"<script[^>]*upscale")
bare = module_host.Host(None, TMP, exports={}, cache_s=0)
for page, public in (("media.html", False), ("music.html", False), ("public_share.html", True), ("music_share.html", True)):
    html = web_file(page)
    check(f"{page} itself names no upscaling script", not UPSCALE_TAG.search(html))
    shown = host.page_html(page, html, public=public)
    at = shown.find("/js/modules/upscale/upscale.js")
    own = shown.find("/" + (MUSIC_PAGES.get(page) or "js/" + page[:-5] + ".js"))
    check("... with the module it is loaded before the page's own script", 0 < at < own, (at, own))
    check("... its settings part only where the settings are", ("settings-upscale.js" in shown) == (page == "media.html"))
    left = bare.page_html(page, html, public=public)
    check("... without it nothing is left of it", not UPSCALE_TAG.search(left) and UPSCALE_TAG.search(shown))
check("a signed-out visitor may load that one script of it", host.public_files() == {"js/modules/upscale/upscale.js"}, host.public_files())


# ================================================================ what the GPU worker has
def worker_has(**features):
    ANSWER["value"] = {"state": "ok", "data": {"features": {k: v for k, v in features.items()}}}
    host.emit("gpu.changed")


def ask(path="shared/one.png", **more):
    return call(up, "media_upscale", "/api/media/upscale", method="POST", body=dict(PIC, path=path, **more))[1]


def forget():
    with up["_upscale_cv"]:
        up["_upscale_jobs"].clear()
        del up["_upscale_queue"][:]


PHOTO = "nomoswebphoto-realplksr"
ALL = [PHOTO, "nmkd-siax", "nomos2-otf-esrgan", "anime", "general"]
GONE = {"ok": False, "missing": ["models/upscale/4xNomosWebPhoto.safetensors"], "models": []}
said = []

worker_has(upscale=GONE)
ANSWER["asked"] = 0
got = ask(check_only=True)
check("opening a picture does not ask the worker what it has", got.get("status") == "none" and ANSWER["asked"] == 0, (got, ANSWER["asked"]))
got = ask()
said.append(got.get("reason"))
check("upscaling not installed on the worker: 'not available', and why", got.get("status") == "disabled"
      and "not installed on the GPU worker" in got["reason"], got)
check("... nothing is queued", not up["_upscale_jobs"] and not up["_upscale_queue"])
got = web("POST", "/api/public/share/tok/upscale", PIC).get_json()
check("... a share's visitor hears the same", got == {"status": "disabled", "reason": said[0]}, got)
check("... the worker was asked once for both", ANSWER["asked"] == 1, ANSWER["asked"])
host.emit("gpu.changed")
ask()
check("... and again once the GPU setting or the worker's address changed", ANSWER["asked"] == 2, ANSWER["asked"])
up["_worker_features"]["at"] -= up["WORKER_FEATURES_S"] + 1
ask()
check("... or a minute later", ANSWER["asked"] == 3, ANSWER["asked"])

worker_has(upscale={"ok": True, "missing": [], "models": ["anime"]})
got = ask()
said.append(got.get("reason"))
check("only the photo model is missing there: the text names it", got.get("status") == "disabled"
      and up["UPSCALE_MODEL_LABELS"][PHOTO] in got["reason"], got)
call(up, "media_upscale_model", "/api/media/upscale/model", method="POST", body=dict(PIC, model="anime"))
check("... artwork still works", ask().get("status") == "queued")
call(up, "media_upscale_model", "/api/media/upscale/model", method="POST", body=dict(PIC, model=None))
forget()

ns["CONFIG"]["live_upscale"]["photo_model"] = "ultrasharp"
worker_has(upscale=GONE, ultrasharp={"ok": True, "missing": []})
check("UltraSharp chosen and there, the others not: it works", ask().get("status") == "queued")
forget()
worker_has(upscale={"ok": True, "missing": [], "models": ALL}, ultrasharp={"ok": False, "missing": ["models/upscale/4x-UltraSharp.pth"]})
got = ask()
said.append(got.get("reason"))
check("... the others there, UltraSharp not: it is named, nothing else is taken instead", got.get("status") == "disabled"
      and up["UPSCALE_MODEL_LABELS"]["ultrasharp"] in got["reason"] and not up["_upscale_jobs"], got)
del ns["CONFIG"]["live_upscale"]["photo_model"]

for label, value in (("away", {"state": "unreachable", "error": "http://gpu-host:8410 did not answer"}),
                     ("with another token", {"state": "refused", "error": "401"}),
                     ("too old to say", {"state": "unavailable", "error": "404"}),
                     ("that answers something else", {"state": "ok", "data": {}}),
                     ("whose list is no list", {"state": "ok", "data": {"features": ["upscale"]}}),
                     ("that has never heard of upscaling", {"state": "ok", "data": {"features": {}}}),
                     ("that has it all", {"state": "ok", "data": {"features": {"upscale": {"ok": True, "missing": [], "models": ALL}}}}),
                     ("that has it and names no models", {"state": "ok", "data": {"features": {"upscale": {"ok": True, "missing": []}}}})):
    ANSWER["value"] = value
    host.emit("gpu.changed")
    check(f"a worker {label}: nothing is refused", ask().get("status") == "queued" and host.get("upscale.lacks")() == "")
    forget()

# ---- a copy made before, and a job queued before
worker_has(upscale={"ok": True, "missing": [], "models": ALL})
check("a job is queued while the worker has everything", ask().get("status") == "queued")
key = up["_upscale_queue"][-1]
spec = up["_upscale_jobs"][key]["spec"]
worker_has(upscale=GONE)


class Stop(BaseException):
    """Ends the job loop where it looks for the next one."""


turns = []


def one_turn():
    turns.append(1)
    if len(turns) > 1:
        raise Stop


up["HOLD"] = one_turn
try:
    up["_upscale_worker_loop"]()
except Stop:
    pass
check("a job queued before the model went: dropped, not a failure of the picture", key not in up["_upscale_jobs"]
      and not up["_upscale_queue"], up["_upscale_jobs"])
with open(os.path.join(CACHE, key + ".webp"), "wb") as fh:
    fh.write(b"RIFF0000WEBP")
with up["_upscale_cv"]:
    up["_upscale_entries"]()[key] = {
        "root": "downloads", "path": "shared/one.png", "factor": 2, "model": spec["model"], "reason": "r", "file": key + ".webp",
        "bytes": 12, "src": [300, 200], "out": [600, 400], "created": time.time(), "last_viewed": time.time(),
        "version": spec["version"]}
check("a copy made before is still shown", ask().get("status") == "ready" and ask(check_only=True).get("status") == "ready", ask())
check("... and served", web("GET", "/api/media/upscaled?key=" + key).status_code == 200)

# ---- the watch site's artwork waits
state = {}


def round_of_artwork():
    state.clear()
    return watch_metadata.run_upscales(store, meta_cache, host.get("upscale.artwork"), host.get("upscale.busy"), state, pause=0)


round_of_artwork()
check("the watch artwork waits, no picture is marked as failed", state["waiting"] and not failed, (state, failed))
status, data = call(watch, "watch_meta_settings_get", "/api/watch/meta/settings")
said.append(data["upscale"]["gpu_off"])
check("... and its settings say why", data["upscale"]["enabled"] and data["upscale"]["pending"] == 1
      and "not installed on the GPU worker" in (data["upscale"]["gpu_off"] or ""), data["upscale"])
worker_has(upscale={"ok": True, "missing": [], "models": ["anime"]})
round_of_artwork()
check("... the same when one of its two models is missing", state["waiting"] and not failed, (state, failed))
worker_has(upscale={"ok": True, "missing": [], "models": ALL})
check("with everything there it does not wait, and nothing is said", host.get("upscale.busy")() is False
      and call(watch, "watch_meta_settings_get", "/api/watch/meta/settings")[1]["upscale"]["gpu_off"] is None)
ask("shared/two.png")
check("somebody's own picture goes before the artwork", host.get("upscale.busy")() is True)
forget()
sent = {}


def fake_run(spec):
    sent.update(spec)
    name = spec["key"] + ".webp"
    with open(os.path.join(CACHE, name), "wb") as fh:
        fh.write(b"upscaled artwork")
    return {"file": name}


real_run, up["_run_upscale"] = up["_run_upscale"], fake_run
round_of_artwork()
up["_run_upscale"] = real_run
check("the artwork job gets its picture from the module and keeps it beside the original", state["done"] == 4 and not failed
      and open(os.path.join(ART, "poster.up.webp"), "rb").read() == b"upscaled artwork"
      and sent["model"] == PHOTO and sent["src"] == [1000, 1500], (state, sent))
check("no text names a file, a folder or the worker's address", len(said) == 4 and all(said)
      and not [t for t in said if any(x in t for x in ("models/", ".pth", ".safetensors", "http", "8410", TMP))], said)

# ---- the GPU setting comes first
ns["GPU"].refusal = up["GPU"].refusal = lambda task: "GPU use is switched off" if task == "upscale" else None
ANSWER["asked"] = 0
host.emit("gpu.changed")
got = ask("shared/three.png")
check("switched off in the GPU setting: that is the reason, and the worker is not asked", got == {"status": "disabled",
      "reason": "GPU use is switched off"} and ANSWER["asked"] == 0, (got, ANSWER["asked"]))

# ================================================================ a restart, and what is left behind
leaves = host.get("upscale.leaves")
with up["_upscale_cv"]:
    up["_upscale_entries"]()["b" * 40] = {"root": "downloads", "path": "x", "file": "b.webp", "bytes": 3 * 1024 ** 3}
text = leaves()
check("removing it says what stays: how many copies, how much, where", "2 copies" in text and "3.0 GB" in text and CACHE in text, text)
up["_restart_flush_upscale_index"]()
kept = json.load(open(os.path.join(CACHE, "index.json"), encoding="utf-8"))
check("the index is written before a restart", set(kept) == {key, "b" * 40}, list(kept))
up["_upscale_jobs"]["k"] = {"status": "working", "spec": {"path": "a.jpg"}}
up["_upscale_jobs"]["q"] = {"status": "queued", "spec": {"path": "b.jpg"}}
check("a safe restart waits for the picture on the GPU, not for the queue", up["_restart_probe_upscales"]() == ["a.jpg"])
forget()
with up["_upscale_cv"]:
    up["_upscale_entries"]().clear()
check("an empty cache leaves nothing to say", not leaves(), leaves())
names_before = {t.name for t in threading.enumerate()}
check("no thread runs before the server says so", not names_before & {"upscale", "upscale-upkeep"}, names_before)
up["HOLD"] = lambda: None
host.start()
running = {t.name for t in threading.enumerate()}
check("... and then its two do", {"upscale", "upscale-upkeep"} <= running, running)

shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS" if ok else "SOME CHECKS FAILED")
sys.exit(0 if ok else 1)
