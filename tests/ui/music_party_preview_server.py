#!/usr/bin/env python3
"""The real music page with "Listen together" on a local server: the real party module (modules/party),
the page of the music module (modules/music), a made-up music library over generated audio files. Needs Flask, ffmpeg and ffprobe.

    python tests/ui/music_party_preview_server.py [port] [state dir]     # default 8796, a temp dir

Who is signed in follows the host name, so two tabs do not share an identity:
    http://localhost:<port>/music.html     "ann", admin: sees both folders
    http://127.0.0.1:<port>/music.html     "bob", guest: does not see the "private" folder
An invite link (/party/<token>) leads to the music page of the same host, as the real one does for a
signed-in visitor. GET /__played lists what POST /api/music/played was sent, with who.
"""
import ast
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, ROOT)
from flask import Flask, Response, jsonify, redirect, request, send_file, send_from_directory  # noqa: E402
import module_pages  # noqa: E402
import party_module  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8796
STATE = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else tempfile.mkdtemp(prefix="music_party_")
WEB = os.path.join(ROOT, "web_files")
USERS = {"localhost": {"username": "ann", "role": "admin"}, "127.0.0.1": {"username": "bob", "role": "guest"}}
FIELDS = ["title", "artist", "album", "duration", "root", "path", "video_id", "genre", "added", "cover", "p3",
          "video", "gain", "video_gain", "level", "video_level", "bpm", "cat"]
# (root, file, title, artist, seconds)
SONGS = [("downloads", "alpha.ogg", "Alpha", "Ann Artist", 90), ("downloads", "bravo.ogg", "Bravo", "Ann Artist", 90),
         ("downloads", "charlie.ogg", "Charlie", "Cee", 90), ("downloads", "short.ogg", "Short One", "Cee", 8),
         ("private", "secret.ogg", "Secret Song", "Hidden", 90)] + [
         ("downloads", "n%02d.ogg" % n, "Neighbour %02d" % n, "Many", 30) for n in range(24)]
PLAYED = []


def media_root(root_id):
    return os.path.join(STATE, root_id)


def make_files():
    for n, (root_id, name, _title, _artist, seconds) in enumerate(SONGS):
        os.makedirs(media_root(root_id), exist_ok=True)
        path = os.path.join(media_root(root_id), name)
        if not os.path.exists(path):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                            f"sine=frequency={220 + 20 * (n % 20)}:duration={seconds}", "-c:a", "libopus",
                            "-b:a", "32k", path], check=True)


def get_authenticated_user():
    return USERS.get(request.host.split(":")[0])


def root_visible_to(user, root_id):
    return root_id == "downloads" or (root_id == "private" and bool(user) and user["role"] == "admin")


def resolve_media_path(root_id, rel):
    if root_id not in ("downloads", "private"):
        return None
    base = media_root(root_id)
    target = os.path.abspath(os.path.join(base, (rel or "").strip("/")))
    return target if target.startswith(base + os.sep) else None


def probe_media_details(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
                         capture_output=True, text=True, check=True).stdout
    return {"duration": float(json.loads(out)["format"]["duration"])}


class Restart:
    def on_exit(self, name, fn):
        pass


make_files()
app = Flask("music_party_preview")
SERVER = os.path.join(ROOT, "server.py")
SRC = open(SERVER, encoding="utf-8").read()
# What the module uses of server.py (its NAMES); the helpers taken out of server.py below run in this dict too.
exports = {"__name__": "server_helpers", "app": app, "os": os, "jsonify": jsonify, "request": request,
      "send_file": send_file, "send_from_directory": send_from_directory,
      "DEFAULT_ROOT_ID": "downloads", "PUBLIC_URL": "",
      "external_base_url": lambda: f"{request.scheme}://{request.host}",
      "get_authenticated_user": get_authenticated_user, "root_visible_to": root_visible_to,
      "resolve_media_path": resolve_media_path,
      "classify_media_path": lambda p: "audio" if p.endswith(".ogg") else "other",
      "probe_media_details": probe_media_details, "_is_hidden_or_partial": lambda n: n.startswith("."),
      "playable_media_path": lambda p: (p, None),
      "login_redirect_for": lambda url: ("sign in first", 401),
      # Video and picture parts of the module; the library here has songs only.
      "turn_of": lambda root_id, rel: (0, 0, None), "get_file_thumbnail": lambda *a: None,
      "_tracks_list_response": lambda *a: ("404", 404), "_tracks_sub_response": lambda *a: ("404", 404),
      "_tracks_audio_response": lambda *a: ("404", 404)}
wanted = {"send_media_file", "reject_cross_site_writes", "add_security_headers"}
exec(compile(ast.Module(body=[n for n in ast.parse(SRC).body if isinstance(n, ast.FunctionDef) and n.name in wanted],
                        type_ignores=[]), SERVER, "exec"), exports)
# modules/music is put in place for its page and scripts; its server part is not loaded, /api/music/* is answered below.
host, _ = party_module.load(app, STATE, exports, restart=Restart(), stubbed=("music",))
host.provided["music.cover_response"] = lambda root_id, rel, size: ("no picture", 404)


@app.route("/api/music/library")
def library():
    user = get_authenticated_user()
    rows = []
    for n, (root_id, name, title, artist, seconds) in enumerate(SONGS):
        if root_visible_to(user, root_id):
            rows.append([title, artist, "", seconds, root_id, name, "vid%08d" % n, "House", 1700000000 - n, 0,
                         [n * 0.1, 0, 0], None, None, None, None, None, None, "c1"])
    return jsonify({"fields": FIELDS, "songs": rows, "playlists": [], "channels": [], "albums": [], "aliases": {},
                    "mine": [], "can_sync": False, "built": 1, "loudness": {"target": None, "unknown": 0.0},
                    "categories": [{"id": "c1", "name": "House", "count": len(rows)}],
                    "me": {"events": [], "radios": [], "autoplay": False}})


@app.route("/api/media/file")
def media_file():
    root_id = request.args.get("root", "downloads")
    path = resolve_media_path(root_id, request.args.get("path", ""))
    if not root_visible_to(get_authenticated_user(), root_id) or not path or not os.path.isfile(path):
        return "404 Not Found", 404
    return send_file(path, conditional=True)


@app.route("/api/music/played", methods=["POST"])
def played():
    PLAYED.append(dict(request.get_json(), user=(get_authenticated_user() or {}).get("username")))
    return jsonify({"success": True})


@app.route("/__played")
def played_list():
    return jsonify(PLAYED)


@app.route("/api/music/radio")
def radio():
    return jsonify({"error": "Not found"}), 404


@app.route("/js/modules/<any(party, music):mid>/<path:name>")
def module_files(mid, name):
    path = party_module.module_file(mid, name)
    if not path:
        return "404 Not Found", 404
    resp = send_file(path, mimetype=module_pages.content_type(path))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/music")
@app.route("/music.html")
def music_page():
    resp = Response(party_module.page_html(host, host.root_pages()["music.html"]), mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/<path:name>")
def web_files(name):
    resp = send_from_directory(WEB, name)
    if name.endswith(".html"):
        resp.close()                                    # found; sent with its module slots filled
        resp = Response(party_module.page_html(host, os.path.join(WEB, name)), mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


host.start()
app.run(host="127.0.0.1", port=PORT, threaded=True)
