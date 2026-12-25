#!/usr/bin/env python3
"""GET /v1/features of the real vision_worker.py: token, configured folders, speed. No model, no GPU.
The rules themselves are checked in install_check.py. Needs the worker's packages (Flask, numpy, Pillow):

  <worker>/.venv/bin/python tests/vision/worker_features_check.py [vision_worker.py to test]
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
WORKER = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "../../vision/vision_worker.py"))
TMP = tempfile.mkdtemp(prefix="worker_features_check_")
os.environ.update(MEDIA_VISION_CONFIG=TMP + "/vision_config.json", HF_HOME=TMP + "/hf", INSIGHTFACE_HOME=TMP + "/faces", HOME=TMP, USERPROFILE=TMP)
os.environ.pop("HF_HUB_CACHE", None)
sys.path.insert(0, os.path.dirname(WORKER))
failed = []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else "   -> %s" % (detail,)), flush=True)
    if not cond:
        failed.append(label)


def config(**kw):
    with open(os.environ["MEDIA_VISION_CONFIG"], "w") as fh:
        json.dump(dict({"token": "tok", "interp_home": TMP + "/smooth", "stereo_home": TMP + "/three", "stereo_work_dir": TMP + "/work",
                        "upscale_model_dir": TMP + "/up", "genre_model_dir": TMP + "/music", "tagger": {"dir": TMP + "/tagger"},
                        "namer": {"dir": TMP + "/namer"}}, **kw), fh)
    now[0] += 5
    os.utime(os.environ["MEDIA_VISION_CONFIG"], (now[0], now[0]))


def put(*rels):
    for rel in rels:
        os.makedirs(os.path.dirname(TMP + "/" + rel), exist_ok=True)
        open(TMP + "/" + rel, "w").close()


now = [time.time()]
try:
    config()
    spec = importlib.util.spec_from_file_location("vision_worker_under_test", WORKER)
    vw = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vw)
    real, every = vw.features.report, lambda name: True      # what is installed here says nothing about the worker
    vw.features.report = lambda where: real(where, every)
    client, auth = vw.app.test_client(), {"Authorization": "Bearer tok"}
    ask = lambda: client.get("/v1/features", headers=auth).get_json()["features"]
    has = lambda: {k for k, v in ask().items() if v["ok"]}

    r = client.get("/v1/features")
    check("without the token: 401 and nothing said", r.status_code == 401 and set(r.get_json()) == {"error"}, r.data)
    check("... nor with a wrong one", client.get("/v1/features", headers={"Authorization": "Bearer no"}).status_code == 401)
    check("the open /v1/status does not carry it", "features" not in client.get("/v1/status").get_json())
    check("an empty worker has nothing, and says so for every feature", has() == set() and set(ask()) == {f["id"] for f in vw.features.catalogue()}, ask())
    check("no path of the machine in the answer", os.path.basename(TMP) not in json.dumps(ask()), ask())
    put("tagger/model.onnx", "tagger/selected_tags.csv", "up/RealESRGAN_x2plus.pth", "smooth/bin/vidinterp-gpu")
    check("the folders of vision_config.json count, not the usual ones", has() == {"tags", "upscale"} and ask()["upscale"]["models"] == ["general"], ask())
    check("Smooth motion without the DLL names it", ask()["interp"] == {"ok": False, "missing": ["lsfg-vk.dll"]}, ask()["interp"])
    put("smooth/lsfg-vk.dll", "three/.venv/bin/python", "three/job/stereo_job.py", *["three/nunif/" + f for f in vw.features.STEREO_FILES])
    check("Smooth motion and 3D for videos are there", {"interp", "stereo3d"} <= has() and "stereo3d-pictures" not in has(), ask())
    same = {what: client.get("/v1/%s/status" % what, headers=auth).get_json()["missing"] for what in ("interp", "stereo")}
    check("... and the features' own status answers agree", same == {"interp": [], "stereo": []}, same)
    snap = "hf/hub/models--microsoft--Florence-2-large/snapshots/"
    put(*[snap + "other/" + f for f in vw.features.FLORENCE_FILES + ("model.safetensors",)])
    check("captions: another revision than the worker loads does not count", "captions" not in has())
    put(*[snap + vw.FLORENCE_REVISION + "/" + f for f in vw.features.FLORENCE_FILES + ("model.safetensors",)])
    put("faces/models/buffalo_l/det_10g.onnx", "faces/models/buffalo_l/w600k_r50.onnx", "namer/model.onnx", "namer/metadata.json",
        "music/%s.onnx" % vw.genre.MODEL_NAME, "music/%s.json" % vw.genre.MODEL_NAME)
    check("captions, faces, names and music styles", {"captions", "faces", "names", "genre"} <= has(), ask())
    config(namer=False)
    check("the names model switched off: gone, the rest stays", "names" not in has() and "tags" in has(), ask()["names"])
    vw.features.report = real                                # with the look at the packages
    started = time.time()
    for _ in range(50):
        client.get("/v1/features", headers=auth)
    ms = (time.time() - started) * 20
    check("cheap: %.1f ms an answer" % ms, ms < 100)
finally:
    shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS" if not failed else "%d FAILED" % len(failed))
sys.exit(bool(failed))
