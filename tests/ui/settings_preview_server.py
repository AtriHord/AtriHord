#!/usr/bin/env python3
"""The Settings destination by hand, without the real server (which would start its downloaders):

    python tests/ui/settings_preview_server.py [port]     # default 8793 -> http://127.0.0.1:8793/media.html#settings

Serves web_files/. The settings, GPU and environment routes are the REAL ones, taken out of server.py and run
on throw-away files; the modules with settings (downloads, music, upscale, stereo3d, review, watch) are loaded beside them, others by name in
PREVIEW_MODULES="stereo3d" ("" = none). The Downloads destination (#downloads) is there with its module: the real routes on a
made-up queue that nothing works off, so a link that is added only waits. The rest of the API answers with small made-up data. The vision worker is a fake that keeps the
GPU setting with the real vision/gpus.py. What it shows is chosen with /__worker?cards=1|2|0 and
/__worker?state=ok|down|old. Needs flask, numpy, pillow, psutil."""
import ast
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
WEB = os.path.join(ROOT, "web_files")
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8793
TMP = tempfile.mkdtemp(prefix="settings_preview_")
sys.path.insert(0, os.path.join(ROOT, "vision"))
sys.path.insert(0, ROOT)
os.environ["MEDIA_VISION_CONFIG"] = os.path.join(TMP, "worker", "vision_config.json")
os.makedirs(os.path.join(TMP, "worker"))
os.makedirs(os.path.join(TMP, "phone"))
os.environ.setdefault("MEDIA_PUBLIC_URL", "https://media.example.org")
import gpus                                 # noqa: E402

for missing in ("fcntl", "resource", "pwd"):       # Windows has none of them; the settings routes need none either
    try:
        __import__(missing)
    except ImportError:
        import types
        sys.modules[missing] = types.ModuleType(missing)

CARDS = [{"index": 0, "uuid": "GPU-aaaa-1", "name": "NVIDIA GeForce RTX 5060", "memory_total_mb": 8151, "memory_used_mb": 480,
          "memory_free_mb": 7671, "utilization": 3, "driver": "580.1", "ordinal": 0},
         {"index": 1, "uuid": "GPU-bbbb-2", "name": "NVIDIA RTX A5000", "memory_total_mb": 24564, "memory_used_mb": 11200,
          "memory_free_mb": 13364, "utilization": 71, "driver": "580.1", "ordinal": 1}]
FAKE = {"cards": 1, "state": "ok"}


def fake_query():
    if not FAKE["cards"]:
        raise RuntimeError("NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver.")
    return CARDS[:FAKE["cards"]]


gpus.query = fake_query
gpus.LIST_CACHE_S = gpus.LIST_KEEP_S = 0


class Worker(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def answer(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        if FAKE["state"] == "down":
            self.connection.close()
            return
        if self.path != "/v1/gpu" or FAKE["state"] == "old":
            return self.answer(404, {"error": "not found"})
        if self.command == "PUT":
            gpus.save_policy(json.loads(body))
        self.answer(200, dict(gpus.describe(), host="gpu-host"))

    do_PUT = do_GET


worker = ThreadingHTTPServer(("127.0.0.1", 0), Worker)
threading.Thread(target=worker.serve_forever, daemon=True).start()

with open(os.path.join(TMP, "indexer_config.json"), "w") as fh:
    json.dump({"worker": "http://127.0.0.1:%d" % worker.server_address[1], "token": "preview", "pipeline": ["tags", "faces"]}, fh)

# ------------------------------------------------------------- the real routes, out of server.py
SERVER = os.path.join(ROOT, "server.py")
defs, ns = {}, {"__name__": "preview", "__file__": SERVER}
for node in ast.parse(open(SERVER, encoding="utf-8").read()).body:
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
            name = getattr(exc, "name", None) or str(exc).split("'")[1]
            if name in ns or name not in defs:
                raise
            load(name)
    raise RuntimeError("names did not resolve")


def load(name):
    code = compile(ast.Module(body=[defs[name]], type_ignores=[]), SERVER, "exec")
    resolve(lambda: exec(code, ns))


ns.update(CONFIG_FILE=os.path.join(TMP, "config.json"), INDEXER_CONFIG_FILE=os.path.join(TMP, "indexer_config.json"),
          get_authenticated_user=lambda: {"username": "alice", "role": "admin"},
          get_all_roots=lambda: [{"id": "downloads", "path": TMP, "name": "Downloads"}, {"id": "phone", "path": TMP, "name": "Phone"}])
FIXED = set(ns) - {"BASE_DIR"}                 # imports and the stand-ins above: never replaced by server.py's own
for name in ("BASE_DIR", "app"):
    load(name)
ns["BASE_DIR"] = TMP


def load_with_what_it_uses(name):
    """A request handler and every top-level name its code mentions, so that nothing is missing at request time."""
    todo, done = [name], set(FIXED)
    while todo:
        n = todo.pop()
        if n in done or n not in defs:
            continue
        done.add(n)
        if n not in ns:
            load(n)
        todo += [x.id for x in ast.walk(defs[n]) if isinstance(x, ast.Name)]


for name in ("get_settings", "put_settings", "settings_environment", "get_gpu_settings", "put_gpu_settings"):
    load_with_what_it_uses(name)
ns["GPU"].sync()
app = ns["app"]

from flask import jsonify, request, send_file, send_from_directory      # noqa: E402

import module_pages                          # noqa: E402

NOW = time.time()
CANNED = {
    "/api/me": {"username": "alice", "role": "admin"},
    "/api/prefs": {"advanced_mode": True},
    "/api/settings/users": {"me": "alice", "groups": {"admin": ["admins"], "guest": ["media"]},
                            "users": [{"username": "alice", "role": "admin", "last_seen": NOW - 30, "tokens": [
                                {"id": "t1", "label": "phone", "scope": "full", "created": NOW - 9e5, "last_used": NOW - 4000}]},
                                {"username": "bob", "role": "guest", "last_seen": NOW - 9e4, "tokens": []}],
                            "roots": [{"id": "downloads", "name": "Downloads", "guest_visible": True}, {"id": "phone", "name": "Phone", "guest_visible": False}]},
    "/api/settings/stats": {"volume_1h_bytes": 5e8, "volume_24h_bytes": 9e9, "task_statuses": {"Queued": 3}, "server_time": "12:00 UTC",
                            "pipelines": {"youtube": {"queued": 2, "rate_mbps": 1.5, "session_total_mb": 812, "weekly_usage": 40}},
                            "dimensions": {}, "youtube_cookies": {"present": True, "signed_in": False, "cookies": 21, "modified_at": NOW - 7000}},
    "/api/media/upscale/stats": {"cache_dir": "/srv/cache/upscale", "entries": 210, "bytes": 3e9, "models": {"anime": 150, "general": 60},
                                 "avg_seconds": 4.2, "jobs": [], "worker_max_output_mp": 256},
    "/api/media/upscale/config": {"enabled": True, "view_seconds": 5, "zoom_factor": 2, "model_labels": {"anime": "Anime", "general": "Photo"}},
    "/api/music/covers": {"enabled": True, "states": {"queued": 12, "kept": 3}, "queued_by_reason": {"black": 12}, "hours_left": 1, "changed": 40,
                          "recent": [{"path": "youtube_music/Some channel/A song with a long name.opus", "state": "changed", "note": "frame at 61 s", "last": NOW - 500}]},
    "/api/media/trim": {"status": {"enabled": True, "queued": 0, "last_pass": NOW - 5e4}, "redo": None, "signatures": [
        {"id": "s1", "kind": "intro", "root": "downloads", "folder": "youtube/Some channel", "status": "pending", "videos": 7, "length_s": 5.2,
         "counts": {}, "errors": [], "preview_frames": 0, "originals_kept": 0}]},
    "/api/media/characters/blacklist": {"status": {}, "entries": [{"tag": "some_character", "matches": 4, "include_variants": True, "variants": ["a", "b"],
                                                                 "added_by": "alice", "added_at": NOW - 8e5}], "exemptions": [], "min_p": 0.35, "max_per_sweep": 5000},
    "/api/media/worker-status": {"indexer": {"seen": True, "state": "waiting", "task": "tags", "why": "GPU use is switched off in Settings", "left": 0, "failed": 0, "beat_age_s": 20, "retry_at": NOW + 500},
                                 "worker": {"state": "ok", "paused": False, "loaded": ["tagger"], "idle_for_s": 12, "upscales": 7, "upscale_waiting": 0, "vram_allocated_mb": 1800, "windows": "any time", "tagger": {"id": "tagger-1", "source": "x"}},
                                 "tagging": {"done": 100, "total": 250, "model": "tagger-1"},
                                 "stereo": {"enabled": True, "worker": {"state": "ok", "waiting": 1, "counts": {}, "gate": {"open": True}}, "queue": {"state": "ok", "counts": {"queued": 2}}}},
    "/api/modules": {"repo": "AtriHord/AtriHord", "branch": "main", "modules": [{"id": "visualizer", "name": "Music visualizer", "description": "Pictures that move with the music.", "installed": "1.2.0", "available": "1.3.0", "update": True, "size": 900000}]},
    "/api/watch/config": {"folders": [{"root": "downloads", "path": "shows", "hint": "auto", "files": 120}], "hints": ["auto", "series", "movies"], "built": NOW - 900,
                          "roots": [{"id": "downloads", "name": "Downloads"}, {"id": "phone", "name": "Phone"}]},
    "/api/watch/browse": {"folders": ["shows", "films", "A folder with quite a long name"]},
    "/api/watch/overrides": {"overrides": {}},
    "/api/watch/meta/settings": {"configured": True, "api_key": "\u2022\u2022\u2022\u20221234", "access_token": "", "language": "en-US", "summary": {"matched": 9, "total": 10, "unmatched": 1}, "job": {},
                                 "upscale": {"enabled": True, "done": 5, "pending": 2}},
    "/api/tracks/prefs": {"schema": [{"key": "sub_lang", "type": "text", "label": "Subtitle language"}, {"key": "subs", "type": "bool", "label": "Subtitles on"}], "values": {"sub_lang": "en", "subs": True}},
    "/api/media/browse": {"path": "", "root": "downloads", "root_name": "Downloads", "files": [], "dirs": [], "multi_root": True},
    "/api/roots": [], "/api/share": [], "/api/share/manage": {"shares": [], "categories": []},
}


@app.route("/__worker")
def fake_worker():
    if request.args.get("cards"):
        FAKE["cards"] = int(request.args["cards"])
    if request.args.get("state"):
        FAKE["state"] = request.args["state"]
    return jsonify(FAKE)


@app.route("/api/settings/3d")
def overview_3d():
    return jsonify({"enabled": True, "gpu_off": ns["GPU"].refusal("stereo"), "cache": {"entries": 7, "gb": 12.34, "max_gb": 150, "dir": "/srv/cache/3d"},
                    "worker": {"status": {"available": True, "disk_free_gb": 340, "counts": {"waiting_gpu": 1}}}, "last_step": "idle",
                    "items": [{"key": "k1", "path": "youtube/Some channel/Holiday in the mountains.mp4", "kind": "video", "lane": "manual", "state": "queued", "attempts": 0},
                              {"key": "k2", "path": "a.jpg", "kind": "picture", "lane": "favorite", "state": "failed", "error": "NVENC open failed", "attempts": 2}]})


def server_name(name):
    """What server.py exports to a module."""
    if name not in ns:
        load_with_what_it_uses(name)
    return ns[name]


class Exports(dict):
    def __missing__(self, name):
        return server_name(name)


# The modules, for their sections and their settings; their cards are answered above and here (those routes came first),
# and their threads are never started.
WITH = tuple(os.environ.get("PREVIEW_MODULES", "downloads music upscale stereo3d review watch").split())
for url in ("/api/media/upscale/stats", "/api/media/upscale/config"):
    app.add_url_rule(url, url, lambda url=url: jsonify(CANNED[url]) if "upscale" in WITH else (jsonify({}), 404))
for url in [u for u in CANNED if u.startswith("/api/watch/")]:
    app.add_url_rule(url, url, lambda url=url: jsonify(CANNED[url]) if "watch" in WITH else (jsonify({}), 404))
if "downloads" not in WITH:
    for key in ("pipelines", "task_statuses", "youtube_cookies"):
        del CANNED["/api/settings/stats"][key]
app.add_url_rule("/api/music/covers", "/api/music/covers", lambda: jsonify(CANNED["/api/music/covers"]) if "music" in WITH else (jsonify({}), 404))
if "upscale" not in WITH:
    CANNED["/api/watch/meta/settings"]["upscale"] = None
module_pages.temp_install(WITH, "settings_preview_modules_")
module_host = module_pages.imports()[0]
MODULES = module_host.Host(app, TMP, cache_s=0, settings=module_host.Settings(
    ns["SETTINGS_SCHEMA"], ns["DEFAULT_CONFIG"], ns["CONFIG"], ns["SETTINGS_READERS"], ns["SETTINGS_CHECKS"]))
MODULES.exports = Exports()
MODULES.load_all()
ns["MODULES"] = MODULES
if "downloads" in WITH:                      # its workers and its start hook never run: a queue to look at
    import collections
    dl = vars(sys.modules[module_host.package_name("downloads")])
    dl["_queue"]["loaded"] = True
    for n, (cat, url, status, progress) in enumerate((
            ("youtube", "https://music.youtube.com/playlist?list=PLexample", "Running", "42%"),
            ("youtube", "https://www.youtube.com/watch?v=aaaaaaaaaaa", "Queued", "Queued"),
            ("twitter", "https://x.com/someone", "Queued", "Queued"),
            ("pixiv", "https://www.pixiv.net/en/users/11", "Completed", "100% Finished"),
            ("twitter", "https://x.com/other/status/1", "Failed", "Exited code 1"))):
        dl["active_tasks"][f"task{n}"] = {
            "id": f"task{n}", "url": url, "category": cat, "status": status, "progress": progress,
            "logs": collections.deque(["[download] a line of the log"]), "created_at": NOW - 900 + n, "media_path": None,
            "started_at": None if status == "Queued" else NOW - 600, "completed_at": NOW - 60 if status in ("Completed", "Failed") else None}
        if status == "Queued":
            dl["pipelines"][cat].put(f"task{n}")


@app.route("/<path:path>", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
def anything(path):
    if "/" + path in CANNED:
        return jsonify(CANNED["/" + path])
    if path.startswith("api/"):
        return jsonify({}), (200 if request.method == "GET" else 501)
    if path.startswith("js/modules/") and path.count("/") > 2:
        full = module_pages.file(*path[len("js/modules/"):].split("/", 1))
        return send_file(full, mimetype=module_pages.content_type(full)) if full else ("", 404)
    if path == "media.html":
        with open(os.path.join(WEB, path), encoding="utf-8") as fh:
            return MODULES.page_html(path, fh.read())
    resp = send_from_directory(WEB, path)
    resp.headers["Cache-Control"] = "no-store"
    return resp


print(f"http://127.0.0.1:{PORT}/media.html#settings   (files in {TMP})", flush=True)
app.run(host="127.0.0.1", port=PORT, threaded=True)
