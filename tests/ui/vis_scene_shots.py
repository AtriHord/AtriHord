#!/usr/bin/env python3
"""Pictures and a reactivity report of our own visualizer scenes, without a person at the browser.

    py -3 tests/ui/vis_scene_shots.py OUT_DIR [--query "new=1&scheme=ember"] [--shots 4,9,14] [--measure 5]
                                      [--size 640x360] [--chrome PATH] [--timeout 120]

Serves the repo root on a free local port, opens tests/ui/vis_scene_sheet.html in headless Chrome (audio may start
without a click there) and waits for the page to POST its sheets (OUT_DIR/<tag>_<sec>s.png) and its report
(OUT_DIR/report.json: shader and equation errors, and with --measure the numbers with music against silence).
Exit code 0 when the report arrived and holds no errors. Needs only Python and Chrome; nothing touches a live server."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
CHROMES = [r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
           "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"]
NAME = re.compile(r"^[a-z0-9_]{1,60}\.png$")
done = threading.Event()
OUT = None


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=ROOT, **k)

    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        name = self.path[len("/__shot/"):] if self.path.startswith("/__shot/") else ""
        if NAME.match(name) and body[:4] == b"\x89PNG":
            with open(os.path.join(OUT, name), "wb") as f:
                f.write(body)
            print("shot", name, len(body), flush=True)
        elif self.path == "/__report":
            with open(os.path.join(OUT, "report.json"), "wb") as f:
                f.write(body)
            done.set()
        else:
            self.send_error(400)
            return
        self.send_response(204)
        self.end_headers()


def main():
    global OUT
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--query", default="")
    ap.add_argument("--shots", default="4,9")
    ap.add_argument("--measure", default="")
    ap.add_argument("--size", default="640x360")
    ap.add_argument("--chrome", default="")
    ap.add_argument("--timeout", type=int, default=120)
    a = ap.parse_args()
    OUT = os.path.abspath(a.out)
    os.makedirs(OUT, exist_ok=True)
    chrome = a.chrome or next((c for c in CHROMES if os.path.exists(c)), None) or shutil.which("chrome") or shutil.which("chromium")
    if not chrome:
        sys.exit("Chrome not found: pass --chrome PATH")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    w, h = a.size.split("x")
    url = "http://127.0.0.1:%d/tests/ui/vis_scene_sheet.html?auto=1&shots=%s&w=%s&h=%s" % (srv.server_address[1], a.shots, w, h)
    if a.measure:
        url += "&measure=" + a.measure
    if a.query:
        url += "&" + a.query
    profile = tempfile.mkdtemp(prefix="visshots_")
    proc = subprocess.Popen([chrome, "--headless=new", "--autoplay-policy=no-user-gesture-required", "--mute-audio",
                             "--enable-gpu", "--ignore-gpu-blocklist", "--enable-unsafe-swiftshader",
                             "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                             "--no-first-run", "--no-default-browser-check", "--window-size=1600,1000",
                             "--user-data-dir=" + profile, url],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ok = done.wait(a.timeout)
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
    shutil.rmtree(profile, ignore_errors=True)
    if not ok:
        sys.exit("FAIL: no report within %d s" % a.timeout)
    with open(os.path.join(OUT, "report.json"), encoding="utf-8") as f:
        report = json.load(f)
    print(json.dumps(report, indent=1))
    if report.get("failed") or report.get("errors"):
        sys.exit("FAIL: the page reported errors")
    print("ALL PASS")


if __name__ == "__main__":
    main()
