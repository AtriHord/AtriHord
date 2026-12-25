"""Harness: what installed modules need from the GPU worker (worker_features.py) and what Settings -> Modules says of it.

    python tests/server_checks/worker_features_check.py <staged server.py>

worker_features.py and module_manager.py are those next to the staged file; server.py's own worker_call is cut out of
it and asks a small fake worker over HTTP. The feature list is vision/features.json of this checkout. No network.
"""
import ast
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

SERVER = os.path.abspath(sys.argv[1])
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(SERVER))
import module_manager as mm  # noqa: E402
import worker_features as wf  # noqa: E402

wf.VISION_DIR = os.path.join(REPO, "vision")
FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  ({detail})"))
    if not cond:
        FAILS.append(name)


def row(mid, needs=(), extra=(), **kw):
    return dict({"id": mid, "name": mid, "installed": "1.0.0", "server_installed": "1.0.0", "pending": None,
                 "worker": {"needs": list(needs), "extra": list(extra)} if needs or extra else None}, **kw)


SMOOTH = lambda **kw: row("interp", ["interp"], **kw)
THREE_D = lambda **kw: row("stereo3d", ["stereo3d"], ["stereo3d-pictures"], **kw)
asked = []


def view(rows, state="ok", **have):
    """ov after add(): have = {feature with _ for -: list of what is missing}; [] = it is there."""
    feats = {k.replace("_", "-"): {"ok": not v, "missing": v} for k, v in have.items()}
    got = {"state": "ok", "data": {"features": feats}} if state == "ok" else state if isinstance(state, dict) else {"state": state, "error": "x"}
    asked.clear()
    return wf.add({"modules": rows}, lambda: (asked.append(1), got)[1])


def states(ov, n=0, key="needs"):
    return [(f["id"], f["state"]) for f in ov["modules"][n]["worker"][key]]


cat = wf.catalogue()
check("the feature list is read, in order, with the licence of the models",
      list(cat)[:3] == ["tags", "names", "captions"] and cat["stereo3d-pictures"]["noncommercial"] and not cat["interp"]["noncommercial"], cat)

# ---- the manifest keys ----------------------------------------------------------------------------------------
good = {"id": "x", "name": "X", "version": "1.0.0", "description": "d", "files": ["module.json", "module.js"]}
check("no keys, one or both are accepted", all(mm.check_manifest(dict(good, **k)) for k in (
    {}, {"worker": ["interp"]}, {"worker": ["stereo3d"], "worker_extra": ["stereo3d-pictures"]})))
check("a feature this server does not know is accepted (an older server must still read the online list)",
      mm.check_manifest(dict(good, worker=["thought-reading"])))
for what, bad in (("text in place of a list", {"worker": "interp"}), ("a number", {"worker": [1]}), ("capitals", {"worker": ["Interp"]}),
                  ("a command", {"worker": ["interp;reboot"]}), ("an option", {"worker_extra": ["--yes"]}), ("a line break", {"worker": ["interp\n"]}),
                  ("17 of them", {"worker": ["a%d" % i for i in range(17)]}), ("one twice", {"worker": ["interp"], "worker_extra": ["interp"]})):
    try:
        mm.check_manifest(dict(good, **bad))
        check("refused: " + what, False)
    except mm.ModuleError:
        check("refused: " + what, True)
check("the author is told of an unknown one", wf.unknown_ids({"worker": ["interp", "nope"], "worker_extra": ["also-not"]}, cat) == ["also-not", "nope"])
source = {mid: m for mid, m in mm.local_sources(os.path.join(REPO, "modules")).items()}
check("every module of this checkout names only known features",
      source and not [mid for mid, m in source.items() if "error" in m or wf.unknown_ids(m, cat)], source.keys())
check("Smooth motion and 2D to 3D say what they need", source["interp"].get("worker") == ["interp"]
      and (source["stereo3d"].get("worker"), source["stereo3d"].get("worker_extra")) == (["stereo3d"], ["stereo3d-pictures"]))
check("no module needs something non-commercial without saying it is an extra",
      not [mid for mid, m in source.items() if any(cat[i]["noncommercial"] for i in m.get("worker", []))])

# ---- what the page gets ----------------------------------------------------------------------------------------
ov = view([SMOOTH(), row("party")], interp=[])
check("all there: said in the row, no command", states(ov) == [("interp", "there")] and ov["worker"] is None, ov)
check("a module that needs nothing has nothing", ov["modules"][1]["worker"] is None)
ov = view([SMOOTH(), THREE_D()], interp=["vidinterp-gpu"], stereo3d=["stereo_job.py", "vidinterp-gpu"], stereo3d_pictures=["x"])
check("two missing: one command that adds both and keeps the rest", ov["worker"]["command"] == "bash vision/install.sh --features +interp,+stereo3d", ov["worker"])
check("... named for a person, with what is missing in the row", "Smooth motion, 2D to 3D" in ov["worker"]["text"]
      and ov["modules"][0]["worker"]["needs"][0]["missing"] == ["vidinterp-gpu"], ov)
check("an extra is mentioned with its licence and is never in the command", states(ov, 1, "extra") == [("stereo3d-pictures", "missing")]
      and ov["modules"][1]["worker"]["extra"][0]["noncommercial"] and "pictures" not in ov["worker"]["command"] + ov["worker"]["text"])
ov = view([SMOOTH()], interp=["lsfg-vk.dll"])
check("only the DLL missing: the command has a place for it, the note says where it comes from",
      ov["worker"]["command"] == "bash vision/install.sh --features +interp --dll /path/to/lsfg-vk.dll" and "Lossless Scaling" in ov["worker"]["note"], ov["worker"])
ov = view([SMOOTH()], "not_configured")
check("no worker yet: a full list, the server's own features and the module's, without upscaling",
      ov["worker"]["command"] == "bash vision/install.sh --features tags,names,captions,interp --dll /path/to/lsfg-vk.dll", ov["worker"])
ov = view([THREE_D()], "not_configured")
check("... for 3D too, which needs the DLL through Smooth motion", "captions,stereo3d --dll" in ov["worker"]["command"], ov["worker"])
ov = view([SMOOTH()], "unavailable")
check("an older worker: update it, nothing claimed", ov["worker"]["command"] == "bash vision/install.sh" and states(ov) == [("interp", "unknown")], ov)
check("... the same when it answers something else", view([SMOOTH()], {"state": "ok", "data": {}})["worker"]["command"] == "bash vision/install.sh"
      and view([SMOOTH()], {"state": "ok", "data": {"features": []}})["worker"]["command"] == "bash vision/install.sh")
for state, word in (("unreachable", "does not answer"), ("refused", "refuses the token")):
    ov = view([SMOOTH()], state)
    check("%s: said, no command, nothing called missing" % state, word in ov["worker"]["text"] and not ov["worker"]["command"] and states(ov) == [("interp", "unknown")], ov)
ov = view([row("mind", ["thought-reading"])], tags=[])
check("a feature neither side knows is shown by its id and not put into a command", states(ov) == [("thought-reading", "unknown")] and ov["worker"] is None, ov)
ov = view([SMOOTH()], tags=[])
check("one that only the worker does not know yet: the command adds it", ov["worker"]["command"].endswith("--features +interp"), ov)

view([SMOOTH(installed=None, server_installed=None), row("party")])
check("nothing installed needs the worker: it is not asked", not asked)
ov = view([SMOOTH(installed=None, server_installed=None), THREE_D()], interp=["x"], stereo3d=[])
check("a module that is only offered says what it will need, and asks for nothing", states(ov) == [("interp", "unknown")] and ov["worker"] is None, ov)
ov = view([SMOOTH(installed=None, server_installed=None, pending={"action": "install", "version": "1.0.0"})], interp=["x"])
check("one that waits for the restart counts", ov["worker"] and states(ov) == [("interp", "missing")], ov)
ov = view([SMOOTH(pending={"action": "remove", "version": None})], interp=["x"])
check("one that is being removed does not", ov["worker"] is None and not asked, ov)
hostile = view([SMOOTH()], {"state": "ok", "data": {"features": {"interp": {"ok": False, "missing": ["a" * 999, 5] + ["b"] * 99}}}})
check("what the worker says is cut to size", [len(x) for x in hostile["modules"][0]["worker"]["needs"][0]["missing"]][:2] == [120, 1]
      and len(hostile["modules"][0]["worker"]["needs"][0]["missing"]) == 12)
check("... and never ends up in the command", hostile["worker"]["command"] == "bash vision/install.sh --features +interp", hostile["worker"])

kept, wf.VISION_DIR = wf.VISION_DIR, os.path.join(REPO, "no-such-folder")
ov = view([SMOOTH()], interp=["x"])
check("a server without the vision folder: ids for names, the command still right",
      ov["worker"]["command"].endswith("--features +interp") and ov["modules"][0]["worker"]["needs"][0]["name"] == "interp", ov)
ov = view([SMOOTH()], "not_configured")
check("... and for a new worker the installer that asks", ov["worker"]["command"] == "bash vision/install.sh", ov["worker"])
wf.VISION_DIR = kept

# ---- module_manager.overview() hands the keys over --------------------------------------------------------------
tmp = tempfile.mkdtemp(prefix="workerfeat-")
mm.INSTALL_DIR, mm.SERVER_INSTALL_DIR = os.path.join(tmp, "web"), os.path.join(tmp, "server")
mm.PREVIOUS_DIR, mm.REMOVED_DIR = os.path.join(mm.INSTALL_DIR, ".previous"), os.path.join(mm.INSTALL_DIR, ".removed")
mm.SOURCE_DIR = os.path.join(REPO, "modules")
rows = {r["id"]: r for r in mm.overview(online=False)["modules"]}
check("overview: the keys of the offered modules", rows["interp"]["worker"] == {"needs": ["interp"], "extra": []}
      and rows["stereo3d"]["worker"]["extra"] == ["stereo3d-pictures"] and rows["party"]["worker"] is None, rows["interp"])
folder = os.path.join(mm.INSTALL_DIR, "interp")            # installed: a version from before the key
os.makedirs(folder)
with open(os.path.join(folder, "module.json"), "w") as fh:
    json.dump({k: v for k, v in source["interp"].items() if k != "worker"}, fh)
check("overview: an installed version speaks for itself", {r["id"]: r for r in mm.overview(online=False)["modules"]}["interp"]["worker"] is None)
mm.install_local("interp")
rows = {r["id"]: r for r in mm.overview(online=False)["modules"]}
check("... and the one that waits for the restart goes first", rows["interp"]["pending"] and rows["interp"]["worker"], rows["interp"])
shutil.rmtree(tmp, ignore_errors=True)

# ---- server.py's worker_call against a worker over HTTP ----------------------------------------------------------
MODE = {"code": 200, "seen": []}

class Worker(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        MODE["seen"].append((self.path, self.headers.get("Authorization")))
        body = json.dumps({"features": {"interp": {"ok": False, "missing": ["lsfg-vk.dll"]}}} if MODE["code"] == 200 else {"error": "no"}).encode()
        self.send_response(MODE["code"])
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Worker)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
text = open(SERVER, encoding="utf-8").read()
where = {"url": "http://127.0.0.1:%d" % httpd.server_port}
ns = {"time": time, "json": json, "threading": threading, "urllib": urllib,
      "_worker_config": lambda: (where["url"], "secret-token", True)}
for node in ast.parse(text).body:
    names = {getattr(t, "id", "") for t in node.targets} if isinstance(node, ast.Assign) else {getattr(node, "name", "")}
    if names & {"WORKER_CALL_CACHE_S", "_worker_call_cache", "_worker_call_lock", "worker_call"}:
        exec(compile(ast.Module([node], []), SERVER, "exec"), ns)
line = next(l.strip() for l in text.splitlines() if "worker_features.add(" in l)
overview = eval(compile("lambda ov: " + line.replace("return ", "", 1), SERVER, "eval"), dict(ns, worker_features=wf))
out = overview({"modules": [SMOOTH()]})
check("server.py asks /v1/features with the token", MODE["seen"] == [("/v1/features", "Bearer secret-token")], MODE["seen"])
check("... the answer names what is missing, and the token is not in it", "lsfg-vk.dll" in json.dumps(out) and "secret-token" not in json.dumps(out), out)
overview({"modules": [SMOOTH()]})
check("... asked again within seconds: from the cache", len(MODE["seen"]) == 1)
for code, word in ((401, "refuses the token"), (404, "older version")):
    MODE["code"] = code
    ns["_worker_call_cache"].clear()
    check("a worker that answers %d: %s" % (code, word), word in overview({"modules": [SMOOTH()]})["worker"]["text"])
httpd.shutdown()
httpd.server_close()
ns["_worker_call_cache"].clear()
check("a worker that is away", "does not answer" in overview({"modules": [SMOOTH()]})["worker"]["text"])
print("ALL PASS" if not FAILS else "%d FAILED" % len(FAILS))
sys.exit(bool(FAILS))
