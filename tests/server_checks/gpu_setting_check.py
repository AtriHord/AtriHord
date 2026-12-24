"""The GPU setting on the server side (gpu_control.py, its routes in a STAGED server.py, media_indexer.py and
the engine of modules/stereo3d, the player's question of modules/interp, the jobs of modules/upscale): on, off, a missing GPU, a worker that is unreachable, too old or not set up, and a restart.
Everything runs on temporary files against a fake worker on localhost that keeps the setting
the way vision/gpus.py does.

  venv/bin/python gpu_setting_check.py <staged server.py>
"""
import ast
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.environ.get("ATRIHORD_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER = os.path.abspath(sys.argv[1])
STAGE = os.path.dirname(SERVER)
sys.path.insert(0, BASE)
sys.path.insert(0, STAGE)
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp(prefix="gpu_setting_check_")
os.environ.pop("MEDIA_VISION_WORKER", None)
CONFIG_FILE = os.path.join(tmp, "config.json")
with open(CONFIG_FILE, "w") as fh:
    json.dump({"trash_purge_days": 12}, fh)

import gpu_control                          # noqa: E402
import media_indexer                        # noqa: E402
import module_part                          # noqa: E402

stereo3d = module_part.submodule(SERVER, "stereo3d", "engine")
stereo3d_settings = module_part.submodule(SERVER, "stereo3d", "settings").DEFAULTS

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail and not cond else ""), flush=True)


# ---------------------------------------------------------------- the fake worker
A, B = "GPU-aaaa-1", "GPU-bbbb-2"
W = {"mode": "ok", "cards": [A], "policy": None, "puts": 0, "auth": set(), "work": []}


def describe():
    p = W["policy"] or {"enabled": True, "tasks": {t: "auto" for t in gpu_control.TASK_IDS}}
    tasks = {}
    for t, c in p["tasks"].items():
        row = {"choice": c, "first_only": t in ("interp", "stereo"), "gpu": None, "state": "ready", "reason": None}
        if not p["enabled"]:
            row.update(state="off", reason="GPU use is switched off in AtriHord's settings")
        elif c == "off":
            row.update(state="task_off", reason="kept off")
        elif c != "auto" and c not in W["cards"]:
            row.update(state="missing", reason="the GPU chosen for this task is not there (%s)" % c)
        elif not W["cards"]:
            row.update(state="no_gpu", reason="no GPU was found on the vision worker")
        else:
            row["gpu"] = W["cards"][0] if c == "auto" else c
        tasks[t] = row
    return {"host": "gpu-host", "policy": p, "error": None, "tasks": tasks,
            "gpus": [{"uuid": u, "ordinal": i, "index": i, "name": "Card " + u[4].upper(), "memory_total_mb": 8000,
                      "memory_used_mb": 100} for i, u in enumerate(W["cards"])]}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        W["auth"].add(self.headers.get("Authorization"))
        path = self.path.split("?")[0]
        if path != "/v1/gpu":
            W["work"].append(path)
            if path == "/v1/stereo/status":
                return self.reply(200, {"available": True})
            return self.reply(503, {"error": "the GPU chosen for this task is not there", "gpu": "missing"})
        if W["mode"] == "old":
            return self.reply(404, {"error": "no such route"})
        if self.command == "PUT":
            W["policy"] = json.loads(body)
            W["puts"] += 1
        self.reply(200, describe())

    do_PUT = do_POST = do_GET


httpd = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
URL = "http://127.0.0.1:%d" % httpd.server_address[1]
DEAD = "http://127.0.0.1:9"


def worker_at(url):
    with open(os.path.join(tmp, "indexer_config.json"), "w") as f:
        json.dump({"worker": url, "token": "tok"}, f)


worker_at(URL)

# ---------------------------------------------------------------- the staged server's functions
tree = ast.parse(open(SERVER, encoding="utf-8").read())
defs, ns = {}, {"__name__": "harness", "__file__": os.path.join(BASE, "server.py")}
for node in tree.body:
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        try:
            exec(compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec"), ns)
        except Exception:
            pass
    elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
        defs[node.name] = node
    elif isinstance(node, ast.Assign):
        for t in node.targets:
            if isinstance(t, ast.Name):
                defs.setdefault(t.id, node)


def resolve(thunk):
    for _ in range(400):
        try:
            return thunk()
        except NameError as exc:
            missing = getattr(exc, "name", None) or str(exc).split("'")[1]
            if missing in ns or missing not in defs:
                raise
            load(missing)
    raise RuntimeError("names did not resolve")


def load(name):
    code = compile(ast.Module(body=[defs[name]], type_ignores=[]), SERVER, "exec")
    resolve(lambda: exec(code, ns))


USER = {"who": {"username": "alice", "role": "admin"}}
ns.update(CONFIG_FILE=CONFIG_FILE, get_authenticated_user=lambda: USER["who"])
for name in ("BASE_DIR", "app"):
    load(name)
ns["BASE_DIR"] = tmp
for name in ("CONFIG", "_worker_config", "_worker_call_lock", "_worker_call_cache", "_worker_status_cache", "_settings_write_lock",
             "_atomic_json_write", "_gpu_worker_call", "_gpu_save", "_gpu_changed", "GPU", "get_gpu_settings", "put_gpu_settings",
             "modules_emit"):
    load(name)
HAS = {"stereo3d": True, "interp": True, "upscale": True}         # the optional modules that are running


def server_name(name):
    """What server.py exports to modules/interp and modules/upscale; nothing here calls more of them than the GPU setting reaches."""
    if name not in ns:
        try:
            load(name)
        except Exception:
            ns[name] = None
    return ns[name]


interp = module_part.load(SERVER, "interp", server_name, base_dir=tmp, config=ns["CONFIG"])
upscale = module_part.load(SERVER, "upscale", server_name, base_dir=tmp, config=ns["CONFIG"])
up = upscale.names


def emit(event, **data):
    for part in (interp, upscale):
        part.host.emit(event, **data)


ns["MODULES"] = type("Modules", (), {"running": staticmethod(lambda mid: HAS.get(mid, False)), "emit": staticmethod(emit)})()
app, GPU = ns["app"], ns["GPU"]


def call(fn, path, method="GET", body=None):
    with app.test_request_context(path, method=method, json=body):
        resp = resolve(lambda: ns[fn]())
    status = 200
    if isinstance(resp, tuple):
        resp, status = resp[0], resp[1]
    return status, (resp.get_json() if hasattr(resp, "get_json") else resp)


def put(**body):
    return call("put_gpu_settings", "/api/settings/gpu", "PUT", body)


def stored():
    return json.load(open(CONFIG_FILE, encoding="utf-8"))


def refused(fn, *args):
    try:
        resolve(lambda: fn(*args))
    except gpu_control.Refused as exc:
        return str(exc)
    except Exception as exc:                  # noqa: BLE001 - anything else means it was let through
        return "LET THROUGH: %r" % exc
    return None


# ---------------------------------------------------------------- who may, and the default
USER["who"] = {"username": "guest", "role": "guest"}
check("a guest may not read it", call("get_gpu_settings", "/api/settings/gpu")[0] == 403)
check("a guest may not change it", put(enabled=False)[0] == 403 and stored().get("gpu", {}).get("enabled") is not False)
USER["who"] = {"username": "alice", "role": "admin"}
status, d = call("get_gpu_settings", "/api/settings/gpu")
check("ON by default, everything automatic, on the worker's card", status == 200 and d["enabled"]
      and all(t["choice"] == "auto" and t["state"] == "ready" and t["gpu"] == A for t in d["tasks"]), d["tasks"])
check("the machine and its card are listed", [(m["host"], m["state"], m["sync"], [g["name"] for g in m["gpus"]]) for m in d["machines"]]
      == [("gpu-host", "ok", "applied", ["Card A"])], d["machines"])
check("the worker was asked with its token, which stays here", W["auth"] == {"Bearer tok"} and "tok" not in json.dumps(d).replace("token", ""))
check("every task says what happens without a GPU", all(t["when_off"] and t["effect"] in ("waits", "unavailable", "partly") for t in d["tasks"]))
check("no refusal while on", all(GPU.refusal(t) is None for t in gpu_control.TASK_IDS))

check("3D is one of the tasks while its module is there; no row says which module it is of",
      "stereo" in [t["id"] for t in d["tasks"]] and not any("module" in t for t in d["tasks"]), d["tasks"])
before = GPU.policy()
HAS["stereo3d"] = False
rows = [t["id"] for t in call("get_gpu_settings", "/api/settings/gpu")[1]["tasks"]]
check("without the 3D module its row is gone, the others and the stored policy stay",
      rows == [t["id"] for t in d["tasks"] if t["id"] != "stereo"] and GPU.policy() == before and "stereo" in before["tasks"], (rows, before))
HAS["stereo3d"] = True
HAS["interp"] = False
rows = [t["id"] for t in call("get_gpu_settings", "/api/settings/gpu")[1]["tasks"]]
check("the same for Smooth motion", rows == [t["id"] for t in d["tasks"] if t["id"] != "interp"] and GPU.policy() == before
      and "interp" in before["tasks"], (rows, before))
HAS["interp"] = True
HAS["upscale"] = False
rows = [t["id"] for t in call("get_gpu_settings", "/api/settings/gpu")[1]["tasks"]]
check("and for Live upscaling", rows == [t["id"] for t in d["tasks"] if t["id"] != "upscale"] and GPU.policy() == before
      and "upscale" in before["tasks"], (rows, before))
HAS["upscale"] = True
interp.names["_interp_worker"].update(at=time.time(), status={"available": True})
up["_worker_features"]["at"] = time.time()
ns["_gpu_changed"]()
check("a changed GPU setting: the Smooth motion module forgets what the worker said", interp.names["_interp_worker"]["status"] is None,
      interp.names["_interp_worker"])

check("... and Live upscaling what the worker has", up["_worker_features"]["at"] == 0, up["_worker_features"])

# ---------------------------------------------------------------- off
status, d = put(enabled=False)
check("OFF: stored, other settings untouched", status == 200 and stored()["gpu"]["enabled"] is False and stored()["trash_purge_days"] == 12)
check("OFF: the worker has it at once", W["policy"]["enabled"] is False and d["machines"][0]["sync"] == "applied")
check("OFF: every task is off", all(t["state"] == "off" and t["reason"] for t in d["tasks"]))
W["work"].clear()
check("OFF: an upscale is refused before anything is sent", "switched off" in refused(up["_run_upscale"], {}))
load("_image_search_analyze")
check("OFF: the song cover check too", "switched off" in refused(up["analyse_cover"], b"x"))
check("OFF: search by image too", "switched off" in refused(ns["_image_search_analyze"], b"x"))
d = interp.app.test_client().get("/api/media/interp/config").get_json()
check("OFF: the player hears that Smooth motion is not available, and why", d["available"] is False and "switched off" in d["reason"], d)
check("OFF: nothing reached the worker", not W["work"], W["work"])
up["plan_upscale"] = lambda *a, **k: ({"key": "k" * 40, "factor": 2, "model": "anime", "reason": "x"}, None)
up["_touch_upscale"] = lambda key: None
up["cached_upscale_of"] = lambda *a, **k: None
got, _ = resolve(lambda: up["upscale_answer"]("downloads", "a.jpg", {"need_w": 100, "need_h": 100}, lambda k: k))
check("OFF: a picture gets 'disabled' with the reason, no job", got["status"] == "disabled" and "switched off" in got["reason"], got)
up["cached_upscale_of"] = lambda *a, **k: ("k", {})
up["_ready_answer"] = lambda *a: {"status": "ready"}
got, _ = resolve(lambda: up["upscale_answer"]("downloads", "a.jpg", {"need_w": 100, "need_h": 100}, lambda k: k))
check("OFF: a copy made earlier is still shown", got["status"] == "ready", got)

# the indexer: a process of its own, reading the same file
media_indexer.BASE_DIR = tmp


def raised(fn, *args):
    try:
        fn(*args)
    except Exception as exc:                  # noqa: BLE001
        return exc
    return None


cfg = media_indexer.load_config(tmp)
exc = raised(media_indexer.post_batch, dict(cfg, tasks="tags"), [("a.jpg", b"x")])
check("OFF: the indexer waits (not an error), with the reason", isinstance(exc, media_indexer.GpuOff) and isinstance(exc, media_indexer.WindowClosed)
      and "switched off" in json.loads(str(exc))["error"], repr(exc))
check("OFF: music too", isinstance(raised(media_indexer.post_audio, cfg, b"x"), media_indexer.GpuOff))
check("OFF: it sent nothing", not W["work"], W["work"])

# 3D: the queue is kept, nothing starts
queue = os.path.join(tmp, "stereo3d_queue.json")
cache = os.path.join(tmp, "cache3d")
os.makedirs(cache)
video = os.path.join(tmp, "v.mp4")
with open(video, "wb") as fh:
    fh.write(b"video")


def service(holds=True):
    return stereo3d.Service(queue, lambda: dict(stereo3d_settings, cache_dir=cache), lambda r, p: video, lambda: (URL, "tok"),
                            gpu_off_fn=lambda: GPU.refusal("stereo"), worker_holds_fn=lambda: holds)


svc = service()
got = svc.request("downloads", "v.mp4")
check("OFF: a 3D request is still queued", got["status"] == "queued", got)
W["work"].clear()
step = svc.step()
check("OFF: the 3D dispatcher waits and says why", step.startswith("waiting: ") and "switched off" in step, step)
check("OFF: no upload, no job", not [p for p in W["work"] if "source" in p or p.endswith("/jobs")], W["work"])
check("OFF: the queue view carries the reason", "switched off" in (svc.overview()["gpu_off"] or ""))
key = got["key"]
svc.queue.update(key, state="submitted", worker_key="w" * 32)
calls = []
svc = service(holds=False)
svc.worker.get_job = lambda k: (200, {"state": "converting"})
svc.worker.call = lambda path, method="GET", *a, **k: calls.append((method, path)) or (200, {"state": "held"})
svc.step()
check("OFF: a worker too old to know the setting has its running 3D job held", calls == [("POST", "/v1/stereo/jobs/%s/hold" % ("w" * 32))], calls)

# ---------------------------------------------------------------- a restart
fresh = gpu_control.Control(lambda: stored(), lambda v: None, lambda m, b: {"state": "unreachable", "error": "x"})
check("a restart keeps it off, before the worker was asked", "switched off" in fresh.refusal("upscale"))
load("load_config")
check("load_config keeps it off", ns["load_config"]()["gpu"]["enabled"] is False)

# ---------------------------------------------------------------- on again, one task off, choices
status, d = put(enabled=True, tasks={"index": "off"})
check("one task off: that task only", GPU.refusal("index") and not GPU.refusal("genre") and not GPU.refusal("upscale"))
check("one task off: the indexer skips that pass and may run the other",
      isinstance(raised(media_indexer.check_gpu, "tags"), media_indexer.GpuOff) and raised(media_indexer.check_gpu, "genre") is None)
before = stored()["gpu"]
for label, body in (("an unknown GPU", {"tasks": {"index": "GPU-nope"}}), ("an unknown task", {"tasks": {"mining": "auto"}}),
                    ("a switch that is not one", {"enabled": "yes"}), ("nothing", {}), ("another key", {"enabled": True, "x": 1})):
    status, out = put(**body)
    check(f"refused, nothing stored: {label}", status == 400 and out["errors"] and stored()["gpu"] == before, out)
W["cards"] = [A, B]
GPU.sync()
status, out = put(tasks={"interp": B})
check("Smooth motion cannot be given the second GPU", status == 400 and "first GPU" in out["errors"]["interp"], out)

# ---------------------------------------------------------------- a missing GPU
status, d = put(tasks={"index": B})
check("a second GPU can be chosen", status == 200 and stored()["gpu"]["tasks"]["index"] == B and stored()["gpu"]["names"] == {B: "Card B"}, stored()["gpu"])
W["cards"] = [A]
GPU.sync()
row = next(t for t in GPU.view()["tasks"] if t["id"] == "index")
check("MISSING: shown as missing, by name, not replaced", row["state"] == "missing" and row["choice_name"] == "Card B" and row["gpu"] is None, row)
check("MISSING: refused here too; the others go on", "not there" in GPU.refusal("index") and GPU.refusal("upscale") is None)
status, _ = put(enabled=True)
check("MISSING: other changes can still be saved", status == 200 and stored()["gpu"]["tasks"]["index"] == B)
exc = raised(media_indexer.post_batch, dict(cfg, tasks="tags"), [("a.jpg", b"x")])
check("MISSING: the worker's refusal makes the indexer wait, nothing is marked failed", isinstance(exc, media_indexer.GpuOff) and "not there" in str(exc), repr(exc))
W["cards"] = []
GPU.sync()
check("NO GPU at all: every automatic task is refused", all(GPU.refusal(t) for t in gpu_control.TASK_IDS))
W["cards"] = [A]
put(tasks={"index": "auto"})

# ---------------------------------------------------------------- an unreachable worker
worker_at(DEAD)
status, d = put(enabled=False)
check("UNREACHABLE: the switch is stored and holds here", status == 200 and stored()["gpu"]["enabled"] is False and GPU.refusal("upscale"))
check("UNREACHABLE: shown, and the hand-over is pending", d["machines"][0]["state"] == "unreachable" and d["machines"][0]["sync"] == "pending"
      and not d["machines"][0]["gpus"], d["machines"])
check("UNREACHABLE: the worker still has the old setting", W["policy"]["enabled"] is True)
worker_at(URL)
GPU.sync()
check("... and gets the new one when it is back", W["policy"]["enabled"] is False and GPU.view()["machines"][0]["sync"] == "applied")
W["policy"] = None
GPU.sync()
check("a worker that lost its copy gets it again", W["policy"]["enabled"] is False)
n = W["puts"]
GPU.sync()
check("nothing is sent when both agree", W["puts"] == n)
worker_at(DEAD)
put(enabled=True)
check("UNREACHABLE and on: tasks say so", all(t["state"] == "unreachable" for t in GPU.view()["tasks"]))

# ---------------------------------------------------------------- an old worker, and none
worker_at(URL)
W["mode"] = "old"
GPU.sync()
d = GPU.view()
check("OLD worker: 'unsupported', and the switch still holds here", d["machines"][0]["sync"] == "unsupported" and not GPU.supported()
      and put(enabled=False)[0] == 200 and "switched off" in GPU.refusal("genre"))
put(enabled=True)
check("OLD worker, on: nothing is refused", GPU.refusal("index") is None)
os.remove(os.path.join(tmp, "indexer_config.json"))
ns["DEFAULT_WORKER_URL"] = DEAD
GPU.sync()
check("NO worker: said as such", GPU.view()["machines"][0]["sync"] == "none" and GPU.view()["tasks"][0]["state"] == "no_worker")

# ---------------------------------------------------------------- the indexer notices the switch quickly
gpu = dict(stored(), gpu={"enabled": False, "tasks": {}})
json.dump(gpu, open(CONFIG_FILE, "w"))
media_indexer.GPU_POLL_S = 0.1
threading.Timer(0.5, lambda: json.dump(dict(gpu, gpu={"enabled": True, "tasks": {}}), open(CONFIG_FILE, "w"))).start()
t0 = time.time()
media_indexer.wait_closed(20, ["tags"])
check("switched on again: the waiting indexer looks at once, not after ten minutes", 0.3 < time.time() - t0 < 5, time.time() - t0)

shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
