"""Stands in for vision_worker.py in install_check.py: the routes the installer uses, no models, no GPU.
$FAKE/broken names features that answer with an error."""
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FAKE = os.environ["FAKE"]
CONFIG = os.environ["MEDIA_VISION_CONFIG"]
STATE = {"paused": False}
FEATURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../vision/features.json")


def note(text):
    with open(FAKE + "/worker_calls", "a") as fh:
        fh.write("%s %s\n" % (os.environ["MEDIA_VISION_PORT"], text))


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def answer(self, code, body, raw=None):
        data = raw if raw is not None else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        cfg = json.load(open(CONFIG))
        path = self.path.split("?")[0]
        try:
            broken = open(FAKE + "/broken").read().split()
        except OSError:
            broken = []
        if path == "/v1/status":
            return self.answer(200, dict(STATE))
        if cfg.get("token") and "no-auth" not in broken and self.headers.get("Authorization") != "Bearer " + cfg["token"]:
            return self.answer(401, {"error": "unauthorised"})
        note(self.command + " " + path + (" " + body.decode() if path == "/v1/pause" else ""))
        if path == "/v1/features":
            return self.answer(200, {"features": {f["id"]: {"ok": f["id"] + "-unreported" not in broken, "missing": ["x"]}
                                                  for f in json.load(open(FEATURES))["features"]}})
        if path == "/v1/pause":
            STATE["paused"] = json.loads(body)["paused"]
            return self.answer(200, dict(STATE))
        if path == "/v1/analyze":
            task = re.search(rb'name="tasks"\r\n\r\n(\w+)', body).group(1).decode()
            if task in broken:
                return self.answer(500, {"error": "the %s model does not load" % task})
            return self.answer(200, {"results": [{task: {"x": 1}}]})
        if path == "/v1/upscale":
            return self.answer(200, None, b"x" * 1000)
        if path in ("/v1/interp/status", "/v1/stereo/status"):
            dll = os.path.isfile(cfg.get("interp_home", "") + "/lsfg-vk.dll")
            return self.answer(200, {"available": dll, "missing": [] if dll else ["lsfg-vk.dll"], "gate": {"reason": "open"}})
        if path.startswith("/v1/interp/stream/"):
            return self.answer(200, None, b"\0\0\0\x20ftypisom" + b"x" * 6000)
        if path.startswith("/v1/stereo/jobs/"):
            return self.answer(200, {"state": "done"})
        self.answer(200, {})

    do_GET = do_POST = do_PUT = handle_any


if "does-not-start" in (open(FAKE + "/broken").read() if os.path.exists(FAKE + "/broken") else ""):
    sys.exit("fake: no module named flask")
ThreadingHTTPServer(("127.0.0.1", int(os.environ["MEDIA_VISION_PORT"])), H).serve_forever()
