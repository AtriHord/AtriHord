#!/usr/bin/env python3
"""watch.html with watch together, locally: the real web_files/, the real party module (modules/party)
the real VR viewer (modules/vr) and the real page and watch_library.py of the watch module (modules/watch) over a small fixture library of generated clips. Needs Flask,
ffmpeg and ffprobe (without a local Flask the pure-Python one in the repo's venv/ is used).

    python tests/ui/watch_party_preview_server.py [port] [state dir]     # default 8895, a temp dir

Two identities by the host name the browser uses, so two tabs do not share a sign-in:
    http://localhost:<port>/watch.html    signed in as "ann" (admin)
    http://127.0.0.1:<port>/watch.html    signed in as "bob" (guest)
Check: node tests/ui/watch_party_ui_check.mjs
"""
import ast
import glob
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, ROOT)
try:
    import flask  # noqa: F401
except ImportError:
    sys.path.extend(glob.glob(os.path.join(ROOT, "venv", "lib", "python*", "site-packages")))
from flask import Flask, Response, jsonify, redirect, request, send_file, send_from_directory  # noqa: E402

import module_pages  # noqa: E402
import party_module  # noqa: E402

wl = module_pages.server_file("watch", "watch_library")
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8895
STATE = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else tempfile.mkdtemp(prefix="watch_party_")
MEDIA = os.path.join(STATE, "media")
ROOT_ID = "downloads"
SHOW = "Series/Test Show/Season 1"
FILES = [(f"{SHOW}/Test Show S01E01 Beginnings.webm", 90), (f"{SHOW}/Test Show S01E02 Middles.webm", 60),
         (f"{SHOW}/Test Show S01E03 Endings.webm", 8), ("Cinematic/Short Film (2020)/Short Film (2020).webm", 9),
         ("Cinematic/Long Film (2021)/Long Film (2021).webm", 120)]
for rel, seconds in FILES:
    target = os.path.join(MEDIA, rel)
    if os.path.exists(target):
        continue
    os.makedirs(os.path.dirname(target), exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=15:d={seconds}",
                    "-f", "lavfi", "-i", f"sine=frequency=330:d={seconds}", "-c:v", "libvpx", "-b:v", "150k",
                    "-g", "15", "-c:a", "libopus", "-shortest", target], check=True)

config = wl.WatchConfig(os.path.join(STATE, "watch_config.json"))
config.set_folders([{"root": ROOT_ID, "path": "Series"}, {"root": ROOT_ID, "path": "Cinematic"}], lambda r, p: True)
progress = wl.Progress(os.path.join(STATE, "watch_progress.json"))
folders = config.folders()
CATALOG = wl.build(folders, {(f["root"], f["path"]): wl.scan(f["root"], MEDIA, f["path"]) for f in folders},
                   {}, root_paths={ROOT_ID: MEDIA})


def get_authenticated_user():
    if request.host.split(":")[0] == "localhost":
        return {"username": "ann", "role": "admin"}
    return {"username": "bob", "role": "guest"}


def resolve_media_path(root_id, rel):
    target = os.path.abspath(os.path.join(MEDIA, (rel or "").strip("/")))
    return target if root_id == ROOT_ID and target.startswith(MEDIA + os.sep) else None


def probe_media_details(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
                         capture_output=True, text=True, check=True).stdout
    return {"duration": float(json.loads(out)["format"]["duration"])}


class Restart:
    def on_exit(self, name, fn):
        pass


app = Flask("watch_party_preview", static_folder=None)
SERVER = os.path.join(ROOT, "server.py")
SRC = open(SERVER, encoding="utf-8").read()
# What the module uses of server.py (its NAMES); the helpers taken out of server.py below run in this dict too.
exports = {"__name__": "server_helpers", "app": app, "os": os, "jsonify": jsonify, "request": request,
      "send_file": send_file, "send_from_directory": send_from_directory,
      "DEFAULT_ROOT_ID": ROOT_ID, "PUBLIC_URL": "",
      "external_base_url": lambda: f"{request.scheme}://{request.host}",
      "get_authenticated_user": get_authenticated_user,
      "root_visible_to": lambda user, root_id: root_id == ROOT_ID, "resolve_media_path": resolve_media_path,
      "classify_media_path": lambda p: "video" if p.endswith(".webm") else "other",
      "probe_media_details": probe_media_details, "_is_hidden_or_partial": lambda n: n.startswith("."),
      "playable_media_path": lambda p: (p, None),
      # The signed-out party page's parts of the module; this preview is about the watch page.
      "turn_of": lambda root_id, rel: (0, None),
      "login_redirect_for": lambda url: ("sign in", 401), "get_file_thumbnail": lambda *a: None,
      "_music_cover_response": lambda *a: ("404", 404), "_tracks_list_response": lambda *a: ("404", 404),
      "_tracks_sub_response": lambda *a: ("404", 404), "_tracks_audio_response": lambda *a: ("404", 404)}
wanted = {"send_media_file", "reject_cross_site_writes", "add_security_headers"}
exec(compile(ast.Module(body=[n for n in ast.parse(SRC).body if isinstance(n, ast.FunctionDef) and n.name in wanted],
                        type_ignores=[]), SERVER, "exec"), exports)
# modules/watch is put in place for its page and scripts; its server part is not loaded, /api/watch/* is answered below.
host, _ = party_module.load(app, STATE, exports, restart=Restart(), also=("vr",), stubbed=("watch",))


@app.route("/api/watch/library")
def library():
    view = wl.for_viewer(CATALOG, {ROOT_ID}, progress.of(get_authenticated_user()["username"]))
    view.update(building=False, can_edit=False, configured=True, root_names={ROOT_ID: "Library"})
    return jsonify(view)


@app.route("/api/watch/progress", methods=["POST"])
def watch_progress():
    data = request.get_json(force=True, silent=True) or {}
    return jsonify(progress.set(get_authenticated_user()["username"], data.get("id"), data.get("pos"),
                                data.get("dur"), data.get("done")))


@app.route("/api/watch/skip")
def watch_skip():
    return jsonify({"intro": [20.0, 35.0], "outro": None, "source": "manual", "state": "ready"})


@app.route("/api/media/file")
def media_file():
    path = resolve_media_path(request.args.get("root") or ROOT_ID, request.args.get("path"))
    if not path or not os.path.isfile(path):
        return "404", 404
    return send_file(path, conditional=True)


@app.route("/api/me")
def me():
    return jsonify(get_authenticated_user())


@app.route("/api/<path:rest>")
def other_api(rest):
    return jsonify({"error": "Not in the preview"}), 404


@app.route("/js/modules/party/<name>")
def party_files(name):
    path = party_module.installed_file(name)
    if not path:
        return "404 Not Found", 404
    resp = send_from_directory(os.path.dirname(path), name)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/js/modules/<any(vr, watch):mid>/<path:name>")
def module_files(mid, name):
    path = party_module.module_file(mid, name)
    if not path:
        return "404 Not Found", 404
    resp = send_file(path, mimetype=module_pages.content_type(path))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/vr.html")
def vr_page():
    resp = send_file(host.root_pages()["vr.html"], mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/")
@app.route("/watch")
@app.route("/watch.html")
def watch_page():
    resp = Response(party_module.page_html(host, host.root_pages()["watch.html"]), mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/<path:name>")
def web(name):
    resp = send_from_directory(os.path.join(ROOT, "web_files"), name)
    if name.endswith(".html"):
        resp.close()                                    # found; sent with its module slots filled
        resp = Response(party_module.page_html(host, os.path.join(ROOT, "web_files", name)), mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


host.start()
print(f"watch party preview on http://localhost:{PORT}/watch.html", flush=True)
app.run(host="127.0.0.1", port=PORT, threaded=True)
