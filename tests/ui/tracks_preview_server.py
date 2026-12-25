#!/usr/bin/env python3
"""Local server for the audio/subtitle track harness (tests/ui/tracks_harness.html) - no Flask, no library.

    py tests/ui/tracks_preview_server.py [port] [media dir]     # default 8794, a fresh fixture in a temp dir

Serves the repo root (so /web_files/... and /tests/ui/...; the VR module's source under /js/modules/vr/ and
web_files/js under /js/, as installed, for tests/ui/vr_tracks_harness.html), and the parts of server.py the players use:
/api/media/file (with Range, so seeking works), /api/media/tracks, /tracks/sub, /tracks/audio, /tracks/prefs
(kept in memory). The media dir holds the fixture of tests/server_checks/media_tracks_check.py (made with
--make), served as root "downloads"; 3D outputs for the VR test: /api/media/3d/file?path= the same folder."""
import json
import os
import re
import subprocess
import sys
import tempfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, ROOT)
import media_tracks as mt  # noqa: E402
import module_pages  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8794
if len(sys.argv) > 2:
    MEDIA = os.path.abspath(sys.argv[2])
else:
    MEDIA = tempfile.mkdtemp(prefix="tracks_preview_")
if not os.path.exists(os.path.join(MEDIA, "Movie.mkv")):
    subprocess.run([sys.executable, os.path.join(ROOT, "tests", "server_checks", "media_tracks_check.py"), "--make", MEDIA],
                   check=True)
probe = mt.ProbeCache()
extractor = mt.Extractor(os.path.join(MEDIA, ".tracks_cache"))
PREFS = dict(mt.DEFAULT_TRACK_PREFS)
TYPES = {".mkv": "video/x-matroska", ".mp4": "video/mp4", ".webm": "video/webm"}


class Handler(module_pages.SourceLayout, SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        if "/api/" in self.path:
            super().log_message(fmt, *args)

    def json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def media_path(self, q):
        rel = (q.get("path") or [""])[0].replace("\\", "/").strip("/")
        if ".." in rel.split("/"):
            return None
        p = os.path.join(MEDIA, rel)
        return p if os.path.isfile(p) else None

    def send_range(self, path):
        size = os.path.getsize(path)
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)", rng or "")
        if m:
            if m.group(1):
                start = int(m.group(1))
                if m.group(2):
                    end = min(size - 1, int(m.group(2)))
            elif m.group(2):
                start = max(0, size - int(m.group(2)))
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", TYPES.get(os.path.splitext(path)[1].lower(), "application/octet-stream"))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if m:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(left, 1 << 16))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    def do_GET(self):
        u = urlsplit(self.path)
        q = parse_qs(u.query)
        if u.path in ("/api/media/file", "/api/media/3d/file"):
            p = self.media_path(q)
            return self.send_range(p) if p else self.send_error(404)
        if u.path == "/api/media/tracks/prefs":
            return self.json(200, dict(PREFS, stored=True))
        if u.path.startswith("/api/media/tracks"):
            p = self.media_path(q)
            if not p:
                return self.send_error(404)
            tracks = probe.get(p)
            if u.path == "/api/media/tracks":
                state = extractor.state(p, tracks)
                if state == "idle":
                    extractor.start(p, tracks)
                    state = "running"
                return self.json(200, dict(tracks, extraction=state))
            if u.path == "/api/media/tracks/sub":
                state, data, mime = mt.subtitle_payload(p, tracks, (q.get("id") or [""])[0], extractor)
                if state == "pending":
                    return self.json(202, {"pending": True, "state": data})
                if state == "missing":
                    return self.json(404, {"error": data})
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if u.path == "/api/media/tracks/audio":
                n = int((q.get("n") or ["0"])[0])
                t = float((q.get("t") or ["0"])[0])
                self.send_response(200)
                self.send_header("Content-Type", "audio/aac")
                self.end_headers()
                gen = mt.stream_process(mt.audio_stream_cmd(p, n, t))
                try:
                    for chunk in gen:
                        self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                finally:
                    gen.close()
                return
        return super().do_GET()

    def do_PUT(self):
        if urlsplit(self.path).path != "/api/media/tracks/prefs":
            return self.send_error(404)
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            PREFS.update(mt.clean_track_prefs(json.loads(body or b"{}")))
        except ValueError as exc:
            return self.json(400, {"error": str(exc)})
        return self.json(200, dict(PREFS, stored=True))


if __name__ == "__main__":
    print(f"tracks preview on http://127.0.0.1:{PORT}/tests/ui/tracks_harness.html  (media {MEDIA})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), partial(Handler, directory=ROOT)).serve_forever()
