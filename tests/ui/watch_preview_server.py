"""A stand-in server for looking at watch.html without the real one.

Serves web_files/ with the watch and the VR module (modules/watch, modules/vr) installed beside it (their tags
in watch.html, their files under /js/modules/, /watch.html, /vr.html), and answers
/api/watch/* from the module's watch_library.py, built over a
folder layout recreated as empty files (default: the production layout in
tests/server_checks/watch_prod_layout.txt). /api/media/thumbnail and
/api/media/file answer from --art: a folder holding <md5(path)[:10]>.jpg
frames and copies of the sidecar images at their library paths; anything
missing gets a grey placeholder. Progress, overrides and the folder choice
are kept in a temp folder for as long as it runs. Signed in as an admin.

  python tests/ui/watch_preview_server.py [--port 8765] [--art DIR] [--layout FILE]
"""
import argparse
import hashlib
import http.server
import json
import os
import shutil
import sys
import tempfile
import urllib.parse

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
import module_pages  # noqa: E402

wl = module_pages.server_file("watch", "watch_library")

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=8765)
ap.add_argument("--art", default="")
ap.add_argument("--video", default="", help="a video file served for every video path (the VR viewer's player)")
ap.add_argument("--layout", default=os.path.join(REPO, "tests", "server_checks", "watch_prod_layout.txt"))
args = ap.parse_args()

tmp = tempfile.mkdtemp(prefix="watch_preview_")
lib = os.path.join(tmp, "lib")
for line in open(args.layout, encoding="utf-8"):
    rel = line.strip()
    if rel:
        p = os.path.join(lib, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").close()
ROOTS = [{"id": "5e43f93e1deeae1f", "name": "Jellyfin", "path": lib}]
config = wl.WatchConfig(os.path.join(tmp, "config.json"))
config.set_folders([{"root": ROOTS[0]["id"], "path": "Series"}, {"root": ROOTS[0]["id"], "path": "Cinematic"}],
                   lambda r, p: True)
overrides = wl.Overrides(os.path.join(tmp, "ov.json"))
progress = wl.Progress(os.path.join(tmp, "pr.json"))
state = {"catalog": None}


def build():
    folders = config.folders()
    scans = {(f["root"], f["path"]): wl.scan(f["root"], lib, f["path"]) for f in folders}
    cat = wl.build(folders, scans, overrides.all(), root_paths={ROOTS[0]["id"]: lib})
    if state["catalog"] and cat["built"] <= state["catalog"]["built"]:
        cat["built"] = state["catalog"]["built"] + 1
    state["catalog"] = cat
    return cat


build()
module_pages.install("vr", stubbed=("watch",))
VIDEO_EXT = {".mkv", ".mp4", ".m4v", ".avi", ".webm", ".mov", ".ts", ".wmv"}
GREY = (b"<svg xmlns='http://www.w3.org/2000/svg' width='640' height='360'><rect width='100%' height='100%'"
        b" fill='#2a2a28'/></svg>")


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=os.path.join(REPO, "web_files"), **k)

    def log_message(self, *a):
        pass

    def _json(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def _image(self, path):
        cands = []
        if args.art:
            cands = [os.path.join(args.art, path), os.path.join(args.art, hashlib.md5((path + "\n").encode()).hexdigest()[:10] + ".jpg")]
        for c in cands:
            if os.path.isfile(c):
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.end_headers()
                with open(c, "rb") as f:
                    shutil.copyfileobj(f, self.wfile)
                return
        self.send_response(200)
        self.send_header("Content-Type", "image/svg+xml")
        self.end_headers()
        self.wfile.write(GREY)

    def _send(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _module_file(self, mid, name):
        path = module_pages.file(mid, name)
        if not path:
            return self.send_error(404)
        with open(path, "rb") as f:
            return self._send(f.read(), module_pages.content_type(path))

    def _page(self, name):
        """A page of web_files with its module slots filled, or a module's root page (/vr.html)."""
        path = os.path.join(REPO, "web_files", name)
        if "/" in name or not os.path.isfile(path):
            path = module_pages.root_page(name)
        if not path:
            return self.send_error(404)
        with open(path, encoding="utf-8") as f:
            html = module_pages.page_html(name, f.read())
        return self._send(html.encode(), "text/html; charset=utf-8")

    def _video(self):
        """--video with Range requests, so the player can seek."""
        size = os.path.getsize(args.video)
        start, end = 0, size - 1
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start = int(a or 0)
            end = min(size - 1, int(b)) if b else size - 1
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(args.video, "rb") as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path in ("/", "", "/watch"):
            self.path = "/watch.html"
        elif u.path == "/api/watch/library":
            view = wl.for_viewer(state["catalog"], {ROOTS[0]["id"]}, progress.of("admin"))
            view.update(building=False, can_edit=True, configured=True, root_names={ROOTS[0]["id"]: "Jellyfin"})
            return self._json(view)
        elif u.path == "/api/watch/config":
            return self._json({"folders": [dict(f, files=None) for f in config.folders()],
                               "roots": [{"id": r["id"], "name": r["name"]} for r in ROOTS],
                               "hints": list(wl.HINTS), "built": state["catalog"]["built"]})
        elif u.path == "/api/watch/skip":
            return self._json(state.setdefault("skip", {"intro": [46.0, 136.0], "outro": [1325.95, 1412.24],
                                                        "source": "audio", "state": "ready"}))
        elif u.path == "/api/watch/overrides":
            return self._json({"overrides": overrides.all()})
        elif u.path == "/api/watch/browse":
            full = os.path.join(lib, q.get("path", ""))
            return self._json({"folders": sorted(e.name for e in os.scandir(full) if e.is_dir())})
        elif u.path == "/api/media/file" and args.video and os.path.splitext(q.get("path", ""))[1].lower() in VIDEO_EXT:
            return self._video()
        elif u.path == "/api/media/3d/status":
            return self._json({"state": "none"})
        elif u.path in ("/api/media/thumbnail", "/api/media/file"):
            return self._image(q.get("path", ""))
        elif u.path == "/api/settings":
            return self._json({"schema": [], "values": {}, "server_time": 0})
        elif u.path == "/api/me":
            return self._json({"username": "admin", "role": "admin"})
        elif u.path.startswith("/api/"):
            return self._json({"error": "Not in the preview"}, 404)
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/js/modules/") and path.count("/") > 3:
            return self._module_file(*path[len("/js/modules/"):].split("/", 1))
        if path.endswith(".html"):
            return self._page(path[1:])
        return super().do_GET()

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/watch/progress":
            d = self._body()
            return self._json(progress.set("admin", d["id"], d.get("pos"), d.get("dur"), d.get("done")))
        if u.path == "/api/watch/override":
            d = self._body()
            try:
                rec = overrides.set(d["root"], d["path"], d.get("fields") or {}, by="admin")
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)
            build()
            return self._json({"override": rec})
        if u.path == "/api/watch/skip":
            d = self._body()
            cur = state.setdefault("skip", {"intro": [46.0, 136.0], "outro": [1325.95, 1412.24], "source": "audio", "state": "ready"})
            cur.update({k: d[k] for k in ("intro", "outro") if k in d and d[k] != "auto"}, source="manual")
            return self._json(cur)
        if u.path == "/api/watch/rescan":
            build()
            return self._json({"ok": True})
        return self._json({"error": "Not in the preview"}, 404)

    def do_PUT(self):
        if urllib.parse.urlparse(self.path).path == "/api/watch/config":
            out = config.set_folders(self._body().get("folders"), lambda r, p: os.path.isdir(os.path.join(lib, p)))
            build()
            return self._json({"folders": out})
        return self._json({"error": "Not in the preview"}, 404)


print(f"watch preview on http://localhost:{args.port}/watch.html", flush=True)
http.server.ThreadingHTTPServer(("127.0.0.1", args.port), H).serve_forever()
