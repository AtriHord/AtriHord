"""The GPU setting on the worker (vision/gpus.py and what vision_worker.py does with it):
on, off, a task kept off, a chosen GPU that is missing, two GPUs, and a restart.

Runs on the vision host in the worker's venv, next to nothing real: nvidia-smi is a script
in a temp folder, the models are fakes, no GPU is touched, and the running worker is not
asked. genre, grain and upscaler come from $VISION_DIR like in vision_lock_check.py.

  .venv/bin/python vision_gpu_check.py <vision_worker.py to test>
"""
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from PIL import Image

WORKER = os.path.abspath(sys.argv[1])
if "def use_gpu(" not in open(WORKER, encoding="utf-8").read():
    sys.exit(f"{WORKER} has no GPU setting (use_gpu) - not imported")
TMP = tempfile.mkdtemp(prefix="vision_gpu_check_")
os.environ["MEDIA_VISION_CONFIG"] = os.path.join(TMP, "vision_config.json")
os.environ.pop("CUDA_VISIBLE_DEVICES", None)
sys.path.insert(0, os.environ.get("VISION_DIR", "/opt/atrihord-vision"))
sys.path.insert(0, os.path.dirname(WORKER))

A, B = "GPU-aaaa-1", "GPU-bbbb-2"
CARD = {A: "0, GPU-aaaa-1, Test Card A, 8151, 480, 7671, 3, 580.1",
        B: "1, GPU-bbbb-2, Test Card B, 24576, 100, 24476, [N/A], 580.1"}
SMI = os.path.join(TMP, "bin", "nvidia-smi")
os.makedirs(os.path.dirname(SMI))
os.environ["PATH"] = os.path.dirname(SMI) + os.pathsep + os.environ["PATH"]


def cards(*uuids, fail=None):
    """What nvidia-smi shows from now on."""
    with open(SMI + ".new", "w") as fh:
        fh.write("#!/bin/sh\n" + (f"echo '{fail}'\nexit 9\n" if fail else
                                  "cat <<'X'\n" + "".join(CARD[u] + "\n" for u in uuids) + "X\n"))
    os.chmod(SMI + ".new", 0o755)
    os.replace(SMI + ".new", SMI)
    if "vw" in globals():
        vw.gpus._seen.update(at=0.0, ok_at=0.0, gpus=[], error=None)


cards(A)
spec = importlib.util.spec_from_file_location("vision_worker_under_test", WORKER)
vw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vw)
gpus = vw.gpus

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail and not cond else ""), flush=True)


STUB = os.path.join(TMP, "vidinterp_stub.sh")
with open(STUB, "w") as fh:
    fh.write("#!/bin/sh\nprintf abc\nexec sleep 30\n")
os.chmod(STUB, 0o755)
CFG = {"token": "tok", "windows": [], "allow_urgent_anytime": True, "reserve_mb": 1000, "batch_size": 8,
       "genre_model_dir": TMP, "upscale_model_dir": TMP, "upscale_max_output_px": 64_000_000,
       "interp_bin": STUB, "interp_dll": STUB, "interp_cache_dir": os.path.join(TMP, "interp"),
       "stereo_work_dir": os.path.join(TMP, "work"), "stereo_python": sys.executable, "stereo_driver": STUB,
       "stereo_home": TMP, "stereo_min_free_gb": 0, "stereo_abort_free_gb": 0, "stereo_idle_s": 0,
       "stereo_interp_idle_s": 0, "stereo_vram_mb_uhd": 100, "stereo_vram_mb_hd": 100}
os.makedirs(CFG["interp_cache_dir"])
vw.config = lambda: dict(CFG)
used = []                                   # (what ran, on which ordinal)


def fake_load(name, keys):
    def load():
        for k in keys:
            vw.MODELS[k] = vw._device["ordinal"]
    return load


vw.load_florence = fake_load("florence", ("florence", "processor"))
vw.load_tagger = fake_load("tagger", ("tagger", "tag_names", "tag_cats", "tag_input"))
vw.load_faces = fake_load("faces", ("faces",))
vw.florence = lambda images, task: used.append(("florence", vw.MODELS["florence"])) or ["x"] * len(images)
vw.tag = lambda images: used.append(("tagger", vw.MODELS["tagger"])) or [{}] * len(images)
vw.detect_faces = lambda images: [[] for _ in images]
PROVIDER = {"name": "CUDAExecutionProvider"}
vw.genre.load = lambda *a, **k: {"provider": PROVIDER["name"], "device": k.get("device_id"), "styles": ["a"]}
import numpy as np                          # noqa: E402
vw.genre.analyse = lambda model, audio: used.append(("genre", model["device"])) or (np.array([0.5]), np.zeros(4, np.float32), 1)

client = vw.app.test_client()
AUTH = {"Authorization": "Bearer tok"}


def png():
    buf = io.BytesIO()
    Image.new("RGB", (32, 32)).save(buf, "PNG")
    return buf.getvalue()


def analyze(tasks="tags", **form):
    return client.post("/v1/analyze", headers=AUTH, content_type="multipart/form-data",
                       data={"file": (io.BytesIO(png()), "a.png"), "tasks": tasks, **form})


def audio():
    return client.post("/v1/audio", headers=AUTH, data=b"\0\0" * vw.genre.SAMPLE_RATE * 4)


def upscale():
    return client.post("/v1/upscale", headers=AUTH, content_type="multipart/form-data",
                       data={"file": (io.BytesIO(png()), "a.png"), "model": "general", "factor": "2"})


def put(enabled=True, **tasks):
    r = client.put("/v1/gpu", headers=AUTH, json={"enabled": enabled, "tasks": tasks})
    for t in threading.enumerate():
        if t.name == "gpu-release":
            t.join(5)
    return r


# ---------------------------------------------------------------- what is seen, and who may ask
check("GET without the token is refused", client.get("/v1/gpu").status_code == 401)
check("PUT without the token is refused", client.put("/v1/gpu", json={"enabled": False}).status_code == 401)
check("nothing was written by it", not os.path.exists(gpus.policy_path()))
d = client.get("/v1/gpu", headers=AUTH).get_json()
check("the card is listed", [(g["uuid"], g["name"], g["memory_total_mb"]) for g in d["gpus"]] == [(A, "Test Card A", 8151)], d["gpus"])
check("with no setting yet every task gets the first card",
      d["policy"]["enabled"] and all(t["gpu"] == A and t["state"] == "ready" for t in d["tasks"].values()), d["tasks"])
r = client.put("/v1/gpu", headers=AUTH, json={"enabled": True, "tasks": {"upscale": "cuda:0"}})
check("a choice that is not a GPU is refused", r.status_code == 400 and "upscale" in r.get_json()["error"])

# ---------------------------------------------------------------- on
check("ON: a batch runs on card 0", analyze().status_code == 200 and used[-1] == ("tagger", 0), used)
check("ON: music runs on card 0", audio().status_code == 200 and used[-1] == ("genre", 0), used)
check("ON: Smooth motion is available", client.get("/v1/interp/status", headers=AUTH).get_json()["available"])
check("ON: the 3D gate is open", vw.stereo_gate()[0], vw.stereo_gate())

# ---------------------------------------------------------------- off
KEY = "ab" * 16
with open(vw.interp_source_path(vw.interp_config(), KEY), "wb") as fh:
    fh.write(b"video")
stream = client.get(f"/v1/interp/stream/{KEY}?start=0&mult=2", headers=AUTH, buffered=False)
chunks = iter(stream.response)
first = next(chunks)
job = subprocess.Popen(["sleep", "30"], start_new_session=True)
vw.stereo_jobs()[KEY] = {"key": KEY, "state": "running", "kind": "video", "profile": {}, "source": "src.mp4", "queued_at": 1}
os.makedirs(os.path.join(CFG["stereo_work_dir"], KEY), exist_ok=True)
vw._stereo["active"] = {"key": KEY, "proc": job, "out": open(os.devnull, "w"), "started": time.time(), "gpu": A}
n = len(used)
r = put(False)
check("OFF: accepted", r.status_code == 200 and r.get_json()["policy"]["enabled"] is False)
check("OFF: every task says so", all(t["state"] == "off" and t["gpu"] is None for t in r.get_json()["tasks"].values()))
check("OFF: the loaded models are gone", not [k for k in ("florence", "tagger", "faces", "genre") if k in vw.MODELS], list(vw.MODELS))
t0 = time.time()
rest = b"".join(chunks)
check("OFF: an open Smooth motion stream ends", first and time.time() - t0 < 8, time.time() - t0)
vw.stereo_manage_once()
check("OFF: the running 3D job is stopped", job.poll() is not None)
check("OFF: ... and waits instead of failing", vw.stereo_jobs()[KEY]["state"] == "waiting_gpu", vw.stereo_jobs()[KEY])
vw.stereo_manage_once()
check("OFF: it is not started again", vw._stereo["active"] is None and "switched off" in vw._stereo["gate"], vw._stereo["gate"])
for label, got in (("the indexer's batch", analyze()), ("an urgent picture", analyze(urgent="1")), ("music", audio()), ("an upscale", upscale())):
    check(f"OFF: {label} is refused with the reason", got.status_code == 503 and got.get_json()["gpu"] == "off"
          and "switched off" in got.get_json()["error"], got.get_data()[:200])
check("OFF: nothing ran", len(used) == n, used[n:])
got = client.get(f"/v1/interp/seg/{KEY}/m2_h1080_r20/meta.json", headers=AUTH)
check("OFF: a Smooth motion segment is refused at once, not with 'come back in a second'", got.status_code == 409, got.status_code)
check("OFF: Smooth motion reports itself unavailable, with the reason",
      (lambda b: b["available"] is False and "switched off" in b["reason"])(client.get("/v1/interp/status", headers=AUTH).get_json()))

# a restart: a fresh process reads the same file
out = subprocess.run([sys.executable, "-c", "import gpus, json; print(json.dumps(gpus.policy()))"], capture_output=True, text=True,
                     cwd=os.path.dirname(WORKER), env=dict(os.environ)).stdout
check("OFF survives a restart", json.loads(out)["enabled"] is False, out)
with open(gpus.policy_path(), "w") as fh:
    fh.write("{half a fi")
check("an unreadable setting counts as off", gpus.policy()["enabled"] is False)

# ---------------------------------------------------------------- one task off
vw.stereo_jobs()[KEY]["state"] = "held"         # a waiting 3D job would (rightly) send the sweep away
put(True, index="off")
check("one task off: the sweep is refused", analyze().get_json().get("gpu") == "task_off")
check("one task off: a person's picture still runs", analyze(urgent="1").status_code == 200)
check("one task off: gpu_task beats urgent", analyze(urgent="1", gpu_task="index").status_code == 503)
check("one task off: music still runs", audio().status_code == 200)

# ---------------------------------------------------------------- a missing card
put(True, index=B)
got = analyze()
check("MISSING: the task is refused, not moved to the other card", got.status_code == 503 and got.get_json()["gpu"] == "missing", got.get_data()[:200])
check("MISSING: tasks on 'auto' go on", audio().status_code == 200)
cards(fail="NVIDIA-SMI has failed because it could not communicate with the NVIDIA driver.")
put(True)
got = analyze()
check("NO GPU: refused with what nvidia-smi said", got.status_code == 503 and got.get_json()["gpu"] == "no_gpu"
      and "driver" in got.get_json()["error"], got.get_data()[:300])
cards(A)
check("the card is back: it runs again", analyze().status_code == 200)
gpus.listing(fresh=True)
with open(SMI, "w") as fh:
    fh.write("#!/bin/sh\nexit 9\n")
gpus._seen["at"] = 0.0
check("one failed nvidia-smi does not make a card vanish", analyze().status_code == 200)

# ---------------------------------------------------------------- two cards
cards(A, B)
put(True, index=B, search="auto", interp=B)
used.clear()
check("TWO: the sweep runs on the chosen card", analyze().status_code == 200 and used[-1] == ("tagger", 1), used)
check("TWO: a person's picture moves the model to the first card", analyze(urgent="1").status_code == 200 and used[-1] == ("tagger", 0), used)
d = client.get("/v1/gpu", headers=AUTH).get_json()
check("TWO: Smooth motion cannot use the second card, and says so", d["tasks"]["interp"]["state"] == "unsupported" and d["tasks"]["interp"]["first_only"], d["tasks"]["interp"])
job = subprocess.Popen(["sleep", "30"], start_new_session=True)
vw._stereo["active"] = {"key": KEY, "proc": job, "out": open(os.devnull, "w"), "started": time.time(), "gpu": A}
vw.stereo_jobs()[KEY]["state"] = "running"
check("TWO: the sweep goes on beside a 3D job on the other card", analyze().status_code == 200)
check("TWO: music on the 3D job's card waits", audio().status_code == 503)
job.kill()
job.wait()
vw._stereo["active"] = None
os.environ["CUDA_VISIBLE_DEVICES"] = "1"
gpus._seen["at"] = 0.0
check("CUDA_VISIBLE_DEVICES: only that card, as number 0", [(g["uuid"], g["ordinal"]) for g in gpus.listing()[0]] == [(B, 0)])
del os.environ["CUDA_VISIBLE_DEVICES"]

# ---------------------------------------------------------------- never the CPU by accident
gpus._seen["at"] = 0.0
put(True)
vw.unload_models("check")
PROVIDER["name"] = "CPUExecutionProvider"
got = audio()
check("CUDA does not load: refused, not run on the CPU", got.status_code == 503 and got.get_json()["gpu"] == "no_cuda" and "genre" not in vw.MODELS, got.get_data()[:200])

shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
