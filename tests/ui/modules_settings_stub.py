#!/usr/bin/env python3
"""Stub server for trying Settings -> Modules without the real server (which would start its downloaders):

    py -3 tests/ui/modules_settings_stub.py [port [modules folder]]
    # default 8792 -> http://127.0.0.1:8792/media.html#settings/modules; the folder stands for the server's checkout

Serves web_files/, answers /api/settings with an empty schema and the module endpoints the way server.py does,
through module_manager. Installs go into a temp folder; the "online repo" is this checkout's modules/ folder
(served at /modules-src/), so the real signed index and the real public key are checked.

No module code runs here. A module with server code waits for a restart, like on the real server; open
/stub/restart to play that restart (what waits is put in place) and look at the page again.

/stub/sign?none (the list has no signature), ?wrong (one that is not the key's) or ?ok plays an online list that is
not signed: the page warns, and every install from it asks first.

The GPU worker is a made-up answer; /stub/worker?ok (has everything), ?none (lacks everything), ?dll, or a state of
server.py's worker_call (?not_configured, ?unavailable, ?unreachable, ?refused) changes it.
"""
import ast
import json
import os
import re
import sys
import tempfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, ROOT)
import module_manager as mm  # noqa: E402
import worker_features  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8792
TMP = tempfile.mkdtemp(prefix="modstub-")
mm.INSTALL_DIR = os.path.join(TMP, "installed")
mm.PREVIOUS_DIR = os.path.join(mm.INSTALL_DIR, ".previous")
mm.REMOVED_DIR = os.path.join(mm.INSTALL_DIR, ".removed")
mm.SERVER_INSTALL_DIR = os.path.join(TMP, "server_modules")   # server parts, and what waits for a "restart"
mm.BASE_URL = "http://127.0.0.1:%d/modules-src/" % PORT
mm.SOURCE_DIR = sys.argv[2] if len(sys.argv) > 2 else os.path.join(TMP, "no-checkout")   # else: no local modules/


# The version as the real server reads it: read_version, taken out of server.py, on this checkout.
with open(os.path.join(ROOT, "server.py"), encoding="utf-8") as f:
    _reader = next(n for n in ast.parse(f.read()).body if isinstance(n, ast.FunctionDef) and n.name == "read_version")
_space = {"os": os, "re": re}
exec(compile(ast.Module(body=[_reader], type_ignores=[]), "server.py", "exec"), _space)
VERSION, COMMIT = _space["read_version"](ROOT)


def overview():
    ov = mm.overview(online=True)
    ov["restart_needed"] = sorted(mid for mid in mm.pending() if not mm.held_back(mid))
    ov["core"] = {"version": VERSION, "commit": COMMIT}
    return worker_features.add(ov, lambda: worker_answer(WORKER["is"]))


WORKER = {"is": "none"}
SIGN = {"is": "ok"}
WRONG_SIG = os.path.join(TMP, "wrong.sig")
with open(WRONG_SIG, "w") as f:
    f.write("A" * 86 + "==\n")


def worker_answer(state):
    lacks = {"ok": [], "none": ["vidinterp-gpu", "lsfg-vk.dll"], "dll": ["lsfg-vk.dll"]}.get(state)
    if lacks is None:
        return {"state": state, "error": ""}
    return {"state": "ok", "data": {"features": {f: {"ok": not lacks, "missing": lacks} for f in worker_features.catalogue()}}}


class H(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=os.path.join(ROOT, "web_files"), **k)

    def log_message(self, *a):
        pass

    def translate_path(self, path):
        if path.startswith("/modules-src/"):
            rel = path[len("/modules-src/"):].split("?")[0]
            if rel.endswith(".sig") and SIGN["is"] != "ok":
                return WRONG_SIG if SIGN["is"] == "wrong" else os.path.join(TMP, "no-such-file")
            return os.path.join(ROOT, "modules", *rel.split("/"))
        return super().translate_path(path)

    def _json(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/me":                       # the page opens Settings for an admin only
            return self._json(200, {"username": "alice", "role": "admin", "version": VERSION, "commit": COMMIT})
        if self.path == "/api/settings/environment":     # Configuration: the shape of server.py's answer, made up
            return self._json(200, {"items": [
                {"name": "MEDIA_BIND", "label": "Address it listens on", "value": "127.0.0.1", "unset": "127.0.0.1"},
                {"name": "MEDIA_PORT", "label": "Port", "value": None, "unset": "8000"},
                {"name": "MEDIA_SINGLE_USER", "label": "Single user without a sign-in", "value": "me", "unset": "off"}]})
        if self.path == "/api/media/worker-status":      # Vision worker: the same worker as /stub/worker?...
            state = WORKER["is"] if WORKER["is"] in ("not_configured", "unavailable", "unreachable", "refused") else "ok"
            return self._json(200, {"at": 0, "indexer": {"seen": False, "state": "stopped"},
                                    "worker": {"state": state, "error": "", "tagger": {}},
                                    "tagging": {"done": 0, "total": 0}, "repo": mm.REPO})
        if self.path == "/api/settings":
            return self._json(200, {"schema": [{"id": "vision_worker", "title": "Vision worker", "fields": [   # two of them
                {"key": "indexer.worker", "type": "url", "label": "Address"},
                {"key": "indexer.token", "type": "secret", "label": "Access token"}]}], "values": {}, "server_time": "--"})
        if self.path.startswith("/api/modules"):
            if "refresh=1" in self.path:
                try:
                    mm.online_index(force=True)
                except mm.ModuleError:
                    pass
            return self._json(200, overview())
        if self.path.startswith("/stub/worker?"):
            WORKER["is"] = self.path.split("?", 1)[1]
            return self._json(200, WORKER)
        if self.path.startswith("/stub/sign?"):
            SIGN["is"] = self.path.split("?", 1)[1]
            try:
                mm.online_index(force=True)
            except mm.ModuleError:
                pass
            return self._json(200, SIGN)
        if self.path == "/stub/restart":
            return self._json(200, {"put in place": mm.apply_pending()})
        return super().do_GET()

    def do_POST(self):
        retry = re.fullmatch(r"/api/modules/([^/]+)/setup", self.path)
        if retry:
            try:
                mm.retry_setup(retry.group(1))
            except mm.ModuleError as e:
                return self._json(400, {"error": str(e)})
            return self._json(200, {"retry": retry.group(1), "overview": overview()})
        m = re.fullmatch(r"/api/modules/([^/]+)/install", self.path)
        if not m:
            return self._json(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        try:
            got = (mm.install_local(m.group(1)) if body.get("source") == "local"
                   else mm.install_online(m.group(1), unsigned_ok=body.get("unsigned") is True))
        except mm.Unsigned as e:
            return self._json(409, {"error": str(e), "unsigned": e.why})
        except mm.ModuleError as e:
            return self._json(400, {"error": str(e)})
        return self._json(200, {"installed": got.get("version"), "pending": m.group(1) in mm.pending(),
                                "overview": overview()})

    def do_DELETE(self):
        m = re.fullmatch(r"/api/modules/([^/]+)", self.path)
        if not m:
            return self._json(404, {"error": "not found"})
        try:
            mm.remove(m.group(1))
        except mm.ModuleError as e:
            return self._json(400, {"error": str(e)})
        return self._json(200, {"removed": m.group(1), "overview": overview()})


print("installs go to " + mm.INSTALL_DIR, flush=True)
ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
