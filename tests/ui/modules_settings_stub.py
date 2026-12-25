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
not signed: the page warns, and every install from it asks first. ?norelease: the channel is "release", without one yet.

Settings -> Update shows made-up answers of /api/core/update: /stub/update?<state> picks one of UPDATES below, and
the buttons play the way through them (fetching, waiting for the restart, gone, back as the new version).

The GPU worker is a made-up answer; /stub/worker?ok (has everything), ?none (lacks everything), ?dll, or a state of
server.py's worker_call (?not_configured, ?unavailable, ?unreachable, ?refused) changes it.
"""
import ast
import json
import os
import re
import sys
import tempfile
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, ROOT)
import core_update  # noqa: E402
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


def source(force=False, real=mm.online_source):
    if SIGN["is"] == "norelease":
        raise mm.NoRelease()
    return real(force)


mm.online_source = source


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


# What server.py says of an update of AtriHord itself, by the name of the state. The words are core_update.py's.
CHANGE = {"files": 42, "requirements": False, "packages": [], "local": [], "problem": None, "missing": [], "command": None}
NEWER = {"latest": "9.1.0", "update": True, "change": CHANGE}
WAITS = {"action": "update", "version": "9.1.0", "files": 42, "unsigned": None, "packages": [], "missing": [], "command": None}
LACKS = {"missing": ["libvips-tools"], "command": "sudo apt-get install --no-remove -- libvips-tools"}
DRAINS = {"state": "draining", "seconds_left": 1140, "waiting_on": [{"what": "downloads", "items": ["pixiv: 12345"], "count": 1}]}
NO_SIGNATURE = {"unsigned": "it has no signature"}
UPDATES = {
    "none": {},
    "unpublished": {"unpublished": "9.1.0"},
    "offline": {"latest": None, "error": "The online repo could not be reached (timed out)"},
    "norelease": {"latest": None, "no_release": True, "channel": "release"},
    "ahead": {"latest": "1.0.9", "ahead": True, "channel": "release"},
    "newer": NEWER,
    "unsigned": dict(NEWER, **NO_SIGNATURE),
    "packages": dict(NEWER, change=dict(CHANGE, requirements=True, packages=["pyvips"], local=["web_files/css/app.css"], **LACKS)),
    "git": dict(NEWER, kind="git", change=dict(CHANGE, problem="this git checkout has changes that are not committed (server.py): "
                                                               "update it with git")),
    "byhand": dict(NEWER, supervised=False),
    "itself": dict(NEWER, supervised=False, starts_itself=True),
    "fetching": dict(NEWER, progress={"state": "fetching", "step": "Downloading", "done": 12, "total": 42}),
    "failed": dict(NEWER, progress={"state": "failed", "error": "server.py is not the file the list names"}),
    "waits": dict(NEWER, waiting=WAITS),
    "lacks": dict(NEWER, waiting=dict(WAITS, **LACKS)),
    "drains": dict(NEWER, waiting=WAITS, restart=DRAINS),
    "exits": dict(NEWER, waiting=WAITS, restart={"state": "exiting"}),
    "done": {"running": "9.1.0", "version": "9.1.0", "latest": "9.1.0", "previous": VERSION,
             "last": {"action": "update", "version": "9.1.0", "from": VERSION, "ok": True, "error": None, "at": time.time(),
                      "unsigned": "it has no signature"}},
    "wentback": dict(NEWER, last={"action": "update", "version": "9.1.0", "from": VERSION, "ok": False,
                                  "error": "the server did not start with it", "at": time.time()}),
}
UPDATE = {"is": "none", "asked": 0, "channel": "release"}


def update_answer():
    # a started update goes on by itself, a step every few times the page asks
    played = ("fetching", "drains", "exits", "gone", "done")
    if UPDATE.get("plays"):
        UPDATE["asked"] += 1
        UPDATE["is"] = played[min(UPDATE["asked"] // 2, len(played) - 1)]
    if UPDATE["is"] == "gone":
        return None
    base = {"version": VERSION, "running": VERSION, "commit": COMMIT, "kind": "files", "latest": VERSION, "update": False,
            "unpublished": None, "unsigned": None, "warning": core_update.UNSIGNED_WARNING, "error": None, "change": None,
            "progress": {"state": "idle"}, "waiting": None, "previous": None, "last": None, "supervised": True, "starts_itself": False,
            "restart": {"state": "idle"}, "channel": UPDATE["channel"], "no_release": False, "ahead": False}
    return dict(base, **UPDATES[UPDATE["is"]])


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

    def _update(self):
        answer = update_answer()
        if answer is None:
            return self.connection.close()               # the server is gone
        return self._json(200, answer)

    def do_GET(self):
        if self.path.startswith("/api/core/update"):
            return self._update()
        if self.path.startswith("/stub/update?"):
            UPDATE.update({"is": self.path.split("?", 1)[1], "asked": 0, "plays": False})
            return self._json(200, UPDATE)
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
        if self.path in ("/api/core/update", "/api/core/back"):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if UPDATES[UPDATE["is"]].get("unsigned") and body.get("unsigned_ok") is not True:
                return self._json(409, {"error": "The file list is not properly signed", "unsigned": "it has no signature"})
            UPDATE.update(asked=0, plays=True)
            return self._update()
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

    def do_PUT(self):                    # the channel: "latest" has something newer, "release" nothing
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path != "/api/core/update":
            return self._json(404, {"error": "not found"})
        UPDATE.update({"is": "newer" if body["channel"] == "latest" else "ahead", "channel": body["channel"], "asked": 0, "plays": False})
        return self._update()

    def do_DELETE(self):
        if self.path == "/api/core/update":
            UPDATE.update({"is": "newer", "asked": 0, "plays": False})
            return self._update()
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
