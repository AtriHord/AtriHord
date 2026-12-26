#!/usr/bin/env python3
"""Local server for the watch-together harness (tests/ui/party_harness.html) - the real party module
(modules/party) on a Flask app of its own, with a fixture folder as the library. Needs Flask,
ffmpeg and ffprobe.

    python tests/ui/party_preview_server.py [port] [state dir]     # default 8795, a temp dir

The invite link itself (http://127.0.0.1:<port>/party/<token>) is the signed-out page, with the real
media-track helpers behind it (a clip with two audio tracks and subtitles is made for that: tracks.mkv).
For a song (tone.mp3 in a "music" room) it offers the visualizer, served from modules/visualizer.

Two identities by the host name the browser uses, so two tabs do not share a sign-in:
    http://localhost:<port>/tests/ui/party_harness.html    signed in as "ann"
    http://127.0.0.1:<port>/tests/ui/party_harness.html    signed out (a visitor with the invite link)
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
import media_tracks  # noqa: E402
import party_module  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8795
STATE = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else tempfile.mkdtemp(prefix="party_preview_")
MEDIA = os.path.join(STATE, "media")
os.makedirs(MEDIA, exist_ok=True)
for name, seconds in (("clip.webm", 90), ("short.webm", 8)):
    if not os.path.exists(os.path.join(MEDIA, name)):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=15:d={seconds}",
                        "-f", "lavfi", "-i", f"sine=frequency=330:d={seconds}", "-c:v", "libvpx", "-b:v", "200k",
                        "-g", "15", "-c:a", "libopus", "-shortest", os.path.join(MEDIA, name)], check=True)


TRACKS = os.path.join(MEDIA, "tracks.mkv")
if not os.path.exists(TRACKS):
    srt = os.path.join(STATE, "subs.srt")
    with open(srt, "w", encoding="utf-8") as fh:
        for i in range(30):
            fh.write("%d\n00:%02d:%02d,000 --> 00:%02d:%02d,800\nSubtitle line at %d s\n\n"
                     % (i + 1, i * 3 // 60, i * 3 % 60, (i * 3 + 2) // 60, (i * 3 + 2) % 60, i * 3))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=15:d=90",
                    "-f", "lavfi", "-i", "sine=frequency=330:d=90", "-f", "lavfi", "-i", "sine=frequency=660:d=90",
                    "-i", srt, "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:s", "-c:v", "libvpx",
                    "-b:v", "200k", "-g", "15", "-c:a", "libopus", "-c:s", "srt", "-metadata:s:a:0", "language=eng",
                    "-metadata:s:a:1", "language=jpn", "-metadata:s:s:0", "language=eng", "-shortest", TRACKS], check=True)
if not os.path.exists(os.path.join(MEDIA, "tone.mp3")):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:d=60",
                    os.path.join(MEDIA, "tone.mp3")], check=True)


def get_authenticated_user():
    return {"username": "ann", "role": "admin"} if request.host.split(":")[0] == "localhost" else None


def resolve_media_path(root_id, rel):
    target = os.path.abspath(os.path.join(MEDIA, (rel or "").strip("/")))
    return target if target.startswith(MEDIA + os.sep) else None


def get_file_thumbnail(path, turn=0):
    """A file's cover here is the picture of the same name next to it (tone.mp3 -> tone.jpg), if there is one."""
    picture = os.path.splitext(path)[0] + ".jpg"
    if not os.path.isfile(picture):
        return None
    with open(picture, "rb") as fh:
        return "image/jpeg", fh.read()


def probe_media_details(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
                         capture_output=True, text=True, check=True).stdout
    return {"duration": float(json.loads(out)["format"]["duration"])}


class Restart:
    def on_exit(self, name, fn):
        pass


app = Flask("party_preview")
SERVER = os.path.join(ROOT, "server.py")
SRC = open(SERVER, encoding="utf-8").read()
# What the module uses of server.py (its NAMES); the helpers taken out of server.py below run in this dict too.
exports = {"__name__": "server_helpers", "app": app, "os": os, "Response": Response, "jsonify": jsonify,
      "request": request, "send_file": send_file, "send_from_directory": send_from_directory,
      "DEFAULT_ROOT_ID": "downloads", "PUBLIC_URL": "",
      "external_base_url": lambda: f"{request.scheme}://{request.host}",
      "get_authenticated_user": get_authenticated_user,
      "root_visible_to": lambda user, root_id: root_id == "downloads", "resolve_media_path": resolve_media_path,
      "classify_media_path": lambda p: ("video" if p.endswith((".webm", ".mkv"))
                                        else "audio" if p.endswith(".mp3") else "other"),
      "turn_of": lambda root, rel: (0, 0, None), "media_tracks": media_tracks,
      "_tracks_probe": media_tracks.ProbeCache(),
      "_tracks_extractor": media_tracks.Extractor(os.path.join(STATE, "tracks_cache")),
      "login_redirect_for": lambda url: ("sign-in would happen here, then back to " + url, 401),
      "_music_cover_response": lambda root, rel, size: ("no cover", 404),
      "get_file_thumbnail": get_file_thumbnail,
      "probe_media_details": probe_media_details, "_is_hidden_or_partial": lambda n: n.startswith("."),
      "playable_media_path": lambda p: (p, None)}
wanted = {"send_media_file", "reject_cross_site_writes", "add_security_headers", "_tracks_of",
          "_tracks_list_response", "_tracks_sub_response", "_tracks_audio_response"}
exec(compile(ast.Module(body=[n for n in ast.parse(SRC).body if isinstance(n, ast.FunctionDef) and n.name in wanted],
                        type_ignores=[]), SERVER, "exec"), exports)
host, _ = party_module.load(app, STATE, exports, restart=Restart())


@app.route("/js/modules/party/<name>")
def party_files(name):
    path = party_module.installed_file(name)
    if not path:
        return "404 Not Found", 404
    resp = send_from_directory(os.path.dirname(path), name)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/public/assets/js/modules/party/<name>")
def public_party_files(name):
    if "js/modules/party/" + name not in host.public_files():
        return "404 Not Found", 404
    return party_files(name)


@app.route("/api/public/assets/js/modules/visualizer/<path:name>")
def public_visualizer_files(name):
    """The optional visualizer, straight from its source: the signed-out page offers it while a song is on."""
    resp = send_from_directory(os.path.join(ROOT, "modules", "visualizer"), name)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/public/assets/<path:name>")
@app.route("/web_files/<path:name>")
def web_files(name):
    resp = send_from_directory(os.path.join(ROOT, "web_files"), name)
    if name.endswith(".html"):
        resp.close()                                    # found; sent with its module slots filled
        resp = Response(party_module.page_html(host, os.path.join(ROOT, "web_files", name)), mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/tests/ui/<path:name>")
def harness(name):
    resp = send_from_directory(os.path.join(ROOT, "tests", "ui"), name)
    resp.headers["Cache-Control"] = "no-store"
    return resp


host.start()
app.run(host="127.0.0.1", port=PORT, threaded=True)
