#!/usr/bin/env python3
"""Watch together in the AtriHord main view, locally: the real media.html and its scripts, a stubbed media
library, and the real party and VR modules (modules/party, modules/vr). Needs Flask, ffmpeg and ffprobe.

    python tests/ui/party_media_preview_server.py [port] [state dir]     # default 8796, a temp dir

    http://localhost:<port>/media.html    "ann", admin: sees both folders, hosts
    http://127.0.0.1:<port>/media.html    "bob", guest: signed in, does not see the "private" root

The check that drives it starts this server itself: tests/ui/party_media_ui_check.py (page:
tests/ui/party_media_check.html). media.html gets a small hook so that page can drive both users.
"""
import ast
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
from flask import Flask, Response, jsonify, redirect, request, send_file, send_from_directory  # noqa: E402
import module_pages  # noqa: E402
import party_module  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8796
STATE = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else tempfile.mkdtemp(prefix="party_media_")
ROOTS = {"downloads": os.path.join(STATE, "downloads"), "private": os.path.join(STATE, "private")}
for folder in ROOTS.values():
    os.makedirs(folder, exist_ok=True)


def ffmpeg(path, *args):
    if not os.path.exists(path):
        subprocess.run(["ffmpeg", "-v", "error", "-y", *args, path], check=True)


def video(path, seconds):
    ffmpeg(path, "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=15:d={seconds}", "-f", "lavfi", "-i",
           f"sine=frequency=330:d={seconds}", "-c:v", "libvpx", "-b:v", "200k", "-g", "15", "-c:a", "libopus", "-shortest")


video(os.path.join(ROOTS["downloads"], "clip.webm"), 90)
video(os.path.join(ROOTS["downloads"], "short.webm"), 8)
video(os.path.join(ROOTS["private"], "secret.webm"), 60)
ffmpeg(os.path.join(ROOTS["downloads"], "picture.png"), "-f", "lavfi", "-i", "testsrc=size=640x360", "-frames:v", "1")
ffmpeg(os.path.join(ROOTS["downloads"], "second.png"), "-f", "lavfi", "-i", "smptebars=size=360x640", "-frames:v", "1")
ffmpeg(os.path.join(ROOTS["downloads"], "tone.ogg"), "-f", "lavfi", "-i", "sine=frequency=440:d=60", "-c:a", "libopus")

KINDS = {".webm": "video", ".png": "image", ".ogg": "audio"}


def get_authenticated_user():
    if request.host.split(":")[0] == "localhost":
        return {"username": "ann", "role": "admin"}
    return {"username": "bob", "role": "guest"}


def root_visible_to(user, root_id):
    return root_id == "downloads" or (root_id == "private" and bool(user) and user.get("role") == "admin")


def resolve_media_path(root_id, rel):
    base = ROOTS.get(root_id or "downloads")
    if not base:
        return None
    target = os.path.abspath(os.path.join(base, (rel or "").strip("/")))
    return target if target.startswith(base + os.sep) else None


def classify_media_path(path):
    return KINDS.get(os.path.splitext(path)[1].lower(), "other")


def probe_media_details(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
                         capture_output=True, text=True, check=True).stdout
    return {"duration": float(json.loads(out)["format"]["duration"])}


class Restart:
    def on_exit(self, name, fn):
        pass


app = Flask("party_media_preview", static_folder=None)
SERVER = os.path.join(ROOT, "server.py")
SRC = open(SERVER, encoding="utf-8").read()
# What the module uses of server.py (its NAMES); the helpers taken out of server.py below run in this dict too.
exports = {"__name__": "server_helpers", "app": app, "os": os, "jsonify": jsonify, "request": request,
      "send_file": send_file, "send_from_directory": send_from_directory,
      "DEFAULT_ROOT_ID": "downloads", "PUBLIC_URL": "",
      "external_base_url": lambda: f"{request.scheme}://{request.host}",
      "get_authenticated_user": get_authenticated_user, "root_visible_to": root_visible_to,
      "resolve_media_path": resolve_media_path, "classify_media_path": classify_media_path,
      "probe_media_details": probe_media_details, "_is_hidden_or_partial": lambda n: n.startswith("."),
      "turn_of": lambda root_id, rel: (0, 0, None),
      "playable_media_path": lambda p: (p, None),
      # Parts of the module this preview does not show: covers, media tracks and the signed-out sign-in.
      "get_file_thumbnail": lambda *a: None, "_music_cover_response": lambda *a: ("404", 404),
      "_tracks_list_response": lambda *a: ("404", 404), "_tracks_sub_response": lambda *a: ("404", 404),
      "_tracks_audio_response": lambda *a: ("404", 404), "login_redirect_for": lambda url: ("sign in", 401)}
wanted = {"send_media_file", "reject_cross_site_writes", "add_security_headers"}
exec(compile(ast.Module(body=[n for n in ast.parse(SRC).body if isinstance(n, ast.FunctionDef) and n.name in wanted],
                        type_ignores=[]), SERVER, "exec"), exports)
host, _ = party_module.load(app, STATE, exports, restart=Restart(), also=("vr",))


# ----------------------------------------------------------------------------------- the stubbed library
def file_url(root_id, rel):
    from urllib.parse import quote
    return f"/api/media/file?root={root_id}&path={quote(rel)}"


@app.route("/api/me")
def me():
    return jsonify(get_authenticated_user())


@app.route("/api/media/browse")
def browse():
    user = get_authenticated_user()
    root_id = request.args.get("root") or ""
    visible = [r for r in ROOTS if root_visible_to(user, r)]
    if not root_id and len(visible) > 1:
        return jsonify(is_root_listing=True, multi_root=True, roots=[{"id": r, "name": r.title()} for r in visible])
    root_id = root_id or "downloads"
    if root_id not in visible:
        return jsonify(error="forbidden"), 403
    files = []
    for name in sorted(os.listdir(ROOTS[root_id])):
        st = os.stat(os.path.join(ROOTS[root_id], name))
        files.append({"name": name, "path": name, "type": classify_media_path(name), "url": file_url(root_id, name),
                      "size": st.st_size, "mtime": st.st_mtime, "added": st.st_mtime})
    return jsonify(root=root_id, root_name=root_id.title(), path="", is_root_listing=False,
                   multi_root=len(visible) > 1, filtered=False, total_files=len(files), dirs=[], files=files)


@app.route("/api/media/file")
def media_file():
    root_id = request.args.get("root") or "downloads"
    path = resolve_media_path(root_id, request.args.get("path"))
    if not root_visible_to(get_authenticated_user(), root_id) or not path or not os.path.isfile(path):
        return "404 Not Found", 404
    return exports["send_media_file"](path)


@app.route("/api/media/thumbnail")
def thumbnail():
    root_id = request.args.get("root") or "downloads"
    path = resolve_media_path(root_id, request.args.get("path"))
    if path and root_visible_to(get_authenticated_user(), root_id) and classify_media_path(path) == "image":
        return send_file(path)
    return "404 Not Found", 404


@app.route("/api/<path:rest>", methods=["GET", "POST", "PUT", "DELETE"])
def other_api(rest):
    return jsonify(error="not in the preview"), 404


# Lets tests/ui/party_media_check.html drive the page across the two origins (localhost / 127.0.0.1).
HOOK = """<script>(function(){window.__errors=[];var ce=console.error;console.error=function(){
window.__errors.push(Array.prototype.map.call(arguments,String).join(' '));ce.apply(console,arguments)};
window.addEventListener('error',function(e){if(e.message)window.__errors.push('error: '+e.message)});
window.addEventListener('unhandledrejection',function(e){window.__errors.push('rejection: '+(e.reason&&e.reason.message||e.reason))});
window.addEventListener('message',async function(e){if(!e.data||!e.data.run)return;var r,err;
try{r=await (0,eval)(e.data.run)}catch(x){err=String(x&&x.stack||x)}
e.source.postMessage({id:e.data.id,r:r,err:err},'*')});})();</script>"""
RESULTS = os.path.join(STATE, "results.jsonl")


@app.route("/__result", methods=["POST"])
def result():
    with open(RESULTS, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(request.get_json(force=True)) + "\n")
    return jsonify(ok=True)


@app.route("/media.html")
def media_page():
    html = party_module.page_html(host, os.path.join(ROOT, "web_files", "media.html"))
    resp = Response(html.replace("<head>", "<head>" + HOOK, 1), mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/js/modules/party/<name>")
def party_files(name):
    path = party_module.installed_file(name)
    if not path:
        return "404 Not Found", 404
    resp = send_from_directory(os.path.dirname(path), name)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/js/modules/vr/<path:name>")
def vr_files(name):
    path = party_module.module_file("vr", name)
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


@app.route("/<path:name>")
def static_files(name):
    if name.startswith("tests/ui/"):
        resp = send_from_directory(ROOT, name)
    else:
        resp = send_from_directory(os.path.join(ROOT, "web_files"), name)
        if name.endswith(".html"):
            resp.close()                                # found; sent with its module slots filled
            resp = Response(party_module.page_html(host, os.path.join(ROOT, "web_files", name)), mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.after_request
def allow_the_check_to_frame(resp):
    resp.headers.pop("X-Frame-Options", None)
    return resp


# after_request hooks run last-registered first: this one has to be first in the list to run last.
app.after_request_funcs[None].insert(0, app.after_request_funcs[None].pop())
host.start()
app.run(host="127.0.0.1", port=PORT, threaded=True)
