#!/usr/bin/env python3
"""Browser check of the video player on the four pages that have it (library, music, watch site, share page): with
the Smooth motion module (modules/interp) and on a server without it, against a STUBBED API.

    python tests/ui/player_video_ui_check.py [--chrome PATH]

A small stub server serves the real web_files/ pages with their module slots filled and answers /api/*. The
interpolated video is a small clip cut into segments by ffmpeg, so Smooth motion really plays through Media Source
Extensions. Headless Chrome loads player_video_harness.html, which drives the pages in iframes and reports each check
back (/__stub/result). Output follows the server harnesses: PASS/FAIL lines and ALL PASS. Needs Python, Chrome and
ffmpeg. Nothing here touches a live server."""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
WEB = os.path.join(ROOT, "web_files")
sys.path.insert(0, ROOT)
import module_pages  # noqa: E402

wl = module_pages.server_file("watch", "watch_library")

FPS, SECONDS, MADE_FPS, SHARE = 30, 12, 120, "tok"
STATE = {"lock": threading.Lock(), "log": [], "results": [], "done": threading.Event(), "without": False,
         "config": {}, "clip": "", "seg": "", "catalog": None}
INTERP_CONFIG = {"available": True, "reason": None, "bitrates_mbps": [5, 20, 0], "default_mbps": 20,
                 "max_output_fps": 240, "engine": "Lossless Scaling frame generation"}
HOOK = ("<script>window.__errors=[];(function(){var ce=console.error;console.error=function(){"
        "window.__errors.push(Array.prototype.map.call(arguments,String).join(' '));ce.apply(console,arguments)};"
        "window.addEventListener('error',function(e){window.__errors.push('error: '+e.message)});"
        "window.addEventListener('unhandledrejection',function(e){window.__errors.push('rejection: '+"
        "(e.reason&&e.reason.message||e.reason))})})();</script>")


def make_media(folder):
    """The clip (30 fps) and its "interpolated" version (120 fps) as init.mp4 + seg_00000.m4s ..., 2 s each."""
    clip, seg = os.path.join(folder, "clip.mp4"), os.path.join(folder, "seg")
    os.makedirs(seg)
    enc = ["-c:v", "libx264", "-profile:v", "main", "-pix_fmt", "yuv420p", "-preset", "ultrafast", "-bf", "0"]
    src = ["-f", "lavfi", "-i", "testsrc=size=320x180:rate=%d:duration=%d"]
    run = lambda *a: subprocess.run(["ffmpeg", "-y", "-v", "error", *a], check=True, timeout=120, cwd=seg)
    run(*src[:3], src[3] % (FPS, SECONDS), *enc, "-movflags", "+faststart", clip)
    run(*src[:3], src[3] % (MADE_FPS, SECONDS), *enc, "-g", str(2 * MADE_FPS), "-keyint_min", str(2 * MADE_FPS),
        "-sc_threshold", "0", "-f", "hls", "-hls_time", "2", "-hls_playlist_type", "vod", "-hls_segment_type",
        "fmp4", "-hls_fmp4_init_filename", "init.mp4", "-hls_segment_filename", "seg_%05d.m4s", "list.m3u8")
    return clip, seg


def meta():
    init = open(os.path.join(STATE["seg"], "init.mp4"), "rb").read()
    avcc = init.index(b"avcC") + 4                       # version, then profile, constraints, level
    return {"segments": len(glob.glob(os.path.join(STATE["seg"], "*.m4s"))), "segment_frames": 2 * FPS,
            "fps": [FPS, 1], "out_fps": [MADE_FPS, 1], "duration": SECONDS, "audio_codec": None,
            "video_codec": "avc1.%s" % init[avcc + 1:avcc + 4].hex()}


def catalog(folder):
    lib = os.path.join(folder, "lib")
    film = os.path.join(lib, "Cinematic", "Film (2020)", "Film (2020).mp4")
    os.makedirs(os.path.dirname(film))
    open(film, "wb").close()
    folders = [{"root": "downloads", "path": "Cinematic"}]
    return wl.build(folders, {("downloads", "Cinematic"): wl.scan("downloads", lib, "Cinematic")}, {},
                    root_paths={"downloads": lib})


FIELDS = ["title", "artist", "album", "duration", "root", "path", "video_id", "genre", "added", "cover", "p3",
          "video", "gain", "video_gain", "level", "video_level", "bpm", "cat"]
CLIP = {"name": "clip.mp4", "type": "video", "size": 1000, "mtime": 1.7e9, "added": 1.7e9, "root": "downloads",
        "path": "clip.mp4", "favorite": False, "duration": SECONDS, "width": 320, "height": 180}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            pass                                         # a page was closed in the middle of an answer

    def send(self, code, body=b"", ctype="application/json", headers=()):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(code)
        for name, value in (("Content-Type", ctype), ("Content-Length", str(len(body))),
                            ("Cache-Control", "no-store"), *headers):
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def file(self, path, ctype=None):
        data = open(path, "rb").read()
        ctype = ctype or module_pages.content_type(path)
        m = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
        if not m:
            return self.send(200, data, ctype, (("Accept-Ranges", "bytes"),))
        a, b = int(m.group(1)), int(m.group(2) or len(data) - 1)
        self.send(206, data[a:b + 1], ctype, (("Accept-Ranges", "bytes"),
                                              ("Content-Range", "bytes %d-%d/%d" % (a, b, len(data)))))

    def do_POST(self):
        self.do_GET()

    def do_GET(self):
        size = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(size) if size else b""
        url = urlparse(self.path)
        path, q = url.path, {k: v[0] for k, v in parse_qs(url.query).items()}
        if path.startswith("/__stub/"):
            return self.stub(path[len("/__stub/"):], json.loads(body or b"{}"))
        if path.startswith("/__harness/"):
            return self.file(os.path.join(HERE, os.path.basename(path)))
        if path.startswith("/share/"):
            return self.page("public_share.html", public=True)
        assets = "/api/public/assets/"
        if path.startswith("/api/") and not path.startswith(assets):
            with STATE["lock"]:
                STATE["log"].append(self.path)
            return self.api(path, q)
        rel = path[len(assets):] if path.startswith(assets) else path.lstrip("/")
        if rel.endswith(".html") and "/" not in rel:
            return self.page(rel)
        m = re.match(r"js/modules/(\w+)/(.+)$", rel)
        full = os.path.normpath(os.path.join(WEB, rel))
        if m:
            full = None if STATE["without"] and m.group(1) == "interp" else module_pages.file(m.group(1), m.group(2))
        if not full or not os.path.isfile(full) or not (m or full.startswith(WEB)):
            return self.send(404, b"not found", "text/plain")
        return self.file(full)

    def page(self, name, public=False):
        path = os.path.join(WEB, name) if os.path.isfile(os.path.join(WEB, name)) else module_pages.root_page(name)
        if not path:
            return self.send(404, b"not found", "text/plain")
        html = module_pages.page_html(name, open(path, encoding="utf-8").read(), public=public,
                                      without=("interp",) if STATE["without"] else ())
        html = re.sub(r"<script[^>]*src=\"https?://[^>]*></script>|<link[^>]*href=\"https?://[^>]*>", "", html)
        self.send(200, html.replace("<head>", "<head>" + HOOK, 1).encode(), "text/html; charset=utf-8")

    def stub(self, name, body):
        with STATE["lock"]:
            if name == "config":
                STATE["without"] = bool(body.pop("without", STATE["without"]))
                STATE["config"] = dict(INTERP_CONFIG, **body)
                STATE["log"].clear()
            elif name == "log":
                return self.send(200, list(STATE["log"]))
            elif name == "result":
                STATE["results"].append(body)
            elif name == "done":
                STATE["done"].set()
        return self.send(200, {})

    def interp(self, name, q):
        """/api/media/interp/<name>, and the share page's two."""
        if STATE["without"]:
            return self.send(404, {"error": "Not found"})
        if name == "config":
            return self.send(200, STATE["config"])
        if name == "seg":
            if q.get("name") == "meta.json":
                return self.send(200, meta())
            full = os.path.join(STATE["seg"], os.path.basename(q.get("name", "")))
            return self.file(full, "video/mp4") if os.path.isfile(full) else self.send(404, {"error": "Not found"})
        if name == "complete":
            return self.send(200, {"complete": True, "name": "clip.smooth-120fps.mp4", "fps": MADE_FPS})
        return self.send(404, {"error": "Not found"})

    def api(self, path, q):
        share = "/api/public/share/%s" % SHARE
        info = {"fps": FPS, "duration": SECONDS, "width": 320, "height": 180, "video_codec": "h264", "bit_rate": 90000}
        if path.startswith("/api/media/interp/"):
            return self.interp(path.rsplit("/", 1)[1], q)
        if path.startswith(share + "/interp/"):
            return self.interp(path.rsplit("/", 1)[1], q)
        if path in ("/api/media/file", share + "/file"):
            return self.file(STATE["clip"], "video/mp4")
        if path in ("/api/media/info", share + "/info"):
            return self.send(200, info)
        if path == share:
            return self.send(200, {"id": "s1", "kind": "file", "label": "A clip", "cover_url": share + "/cover",
                                   "file": dict(CLIP, url=share + "/file?path=clip.mp4")})
        if path == "/api/me":
            return self.send(200, {"role": "admin", "username": "tester"})
        if path == "/api/media/browse":
            files = [dict(CLIP, url="/api/media/file?root=downloads&path=clip.mp4")]
            return self.send(200, {"root": "downloads", "root_name": "Downloads", "path": q.get("path", ""),
                                   "is_root_listing": False, "multi_root": False, "filtered": False, "total_files": 1,
                                   "dirs": [], "dir_info": [], "files": files})
        if path == "/api/watch/library":
            view = wl.for_viewer(STATE["catalog"], {"downloads"}, {})
            view.update(building=False, can_edit=False, configured=True, root_names={"downloads": "Library"})
            return self.send(200, view)
        if path == "/api/music/library":
            song = ["Song", "Artist", "", SECONDS, "downloads", "song.ogg", "vid00000001", "House", 1700000000, 0, None,
                    ["downloads", "clip.mp4"], None, None, None, None, None, None, ""]
            return self.send(200, {"fields": FIELDS, "songs": [song], "playlists": [], "channels": [], "albums": [],
                                   "aliases": {}, "mine": [], "can_sync": False, "built": 1, "categories": [],
                                   "loudness": {"target": None, "unknown": 0.0},
                                   "me": {"events": [], "radios": [], "autoplay": False}})
        if path == "/api/settings":
            section = {"id": "interpolation", "title": "Smooth motion", "fields": [
                {"key": "interpolation.enabled", "type": "bool", "label": "Offer Smooth motion in the video player"}]}
            return self.send(200, {"schema": [] if STATE["without"] else [section], "server_time": "12:00 UTC",
                                   "values": {} if STATE["without"] else {"interpolation.enabled": True}})
        if path in ("/api/roots", "/api/share"):
            return self.send(200, [])
        if path in ("/api/media/characters", "/api/media/people", "/api/media/profiles", "/api/share/manage"):
            return self.send(200, {"items": [], "people": [], "characters": [], "profiles": [], "shares": [], "categories": []})
        if path in ("/api/media/search", "/api/media/recent"):
            return self.send(200, {"items": [], "total": 0, "has_more": False})
        if path.startswith("/api/media/tracks") or "thumb" in path or path.endswith("/cover"):
            return self.send(404, {"error": "Not found"})
        return self.send(200, {})


def find_chrome(explicit):
    cands = [explicit, os.environ.get("CHROME"), r"C:\Program Files\Google\Chrome\Application\chrome.exe",
             r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"]
    cands += [shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser", "chrome")]
    return next((c for c in cands if c and os.path.isfile(c)), None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome")
    ap.add_argument("--timeout", type=int, default=150)
    args = ap.parse_args()
    chrome = find_chrome(args.chrome)
    if not chrome or not shutil.which("ffmpeg"):
        print("FAIL Chrome and ffmpeg are needed (--chrome PATH)")
        return 1
    tmp = tempfile.mkdtemp(prefix="player_video_")
    STATE["clip"], STATE["seg"] = make_media(tmp)
    STATE["catalog"] = catalog(tmp)
    module_pages.install(stubbed=("interp", "music", "upscale", "watch"))      # upscale: Smooth motion's settings stand behind its own
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    proc = subprocess.Popen(
        [chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--mute-audio",
         "--window-size=1300,900", "--autoplay-policy=no-user-gesture-required",
         "--user-data-dir=" + os.path.join(tmp, "chrome"),
         "http://127.0.0.1:%d/__harness/player_video_harness.html" % server.server_address[1]],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finished = STATE["done"].wait(args.timeout)
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
    server.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
    failed = [r for r in STATE["results"] if not r["ok"]]
    for r in STATE["results"]:
        print("PASS" if r["ok"] else "FAIL", r["name"] + ("" if r["ok"] else " - " + str(r["detail"])[:400]))
    if not finished:
        print("FAIL the harness did not finish within %d s" % args.timeout)
    print("%d pass, %d fail" % (len(STATE["results"]) - len(failed), len(failed) + (not finished)))
    if not failed and finished:
        print("ALL PASS")
    return 1 if failed or not finished else 0


if __name__ == "__main__":
    sys.exit(main())
