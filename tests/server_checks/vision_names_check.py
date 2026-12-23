"""The second tagger on the worker (vision/names.py and what vision_worker.py does with it).

Runs on the vision host in the worker's venv with a fake model: no GPU, no running worker.
genre, grain and upscaler come from $VISION_DIR like in vision_lock_check.py.

  .venv/bin/python vision_names_check.py <vision_worker.py to test>
"""
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile

import numpy as np
from PIL import Image

WORKER = os.path.abspath(sys.argv[1])
if "def load_namer(" not in open(WORKER, encoding="utf-8").read():
    sys.exit(f"{WORKER} has no names pass (load_namer) - not imported")
TMP = tempfile.mkdtemp(prefix="vision_names_check_")
os.environ["MEDIA_VISION_CONFIG"] = os.path.join(TMP, "vision_config.json")
sys.path.insert(0, os.environ.get("VISION_DIR", "/opt/atrihord-vision"))
sys.path.insert(0, os.path.dirname(WORKER))
spec = importlib.util.spec_from_file_location("vision_worker_under_test", WORKER)
vw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vw)
vw.gpus.policy = lambda: {"enabled": True, "tasks": {}}
vw.gpus.listing = lambda fresh=False: ([{"uuid": "GPU-test", "ordinal": 0, "index": 0, "name": "Test"}], None)
names = vw.names

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail and not cond else ""), flush=True)


TAGS = ["1girl", "tirpitz_(azur_lane)", "winter_(aespa)", "winter_schnee", "elon_musk", "rappa"]
META = {"idx_to_tag": {str(i): t for i, t in enumerate(TAGS)}, "img_size": 64,
        "tag_to_category": {t: "general" if t == "1girl" else "character" for t in TAGS}}
columns, kept = names.character_columns(META, names.read_blocked())
check("real people are dropped, look-alike names stay", kept == ["tirpitz_(azur_lane)", "winter_schnee", "rappa"], kept)
logit = lambda p: np.log(p / (1 - p))
said = names.pick(np.array([logit(p) for p in (.99, .91, .99, .89, .99, .95)]), columns, kept, 0.9)
check("at the threshold, surest first", said == [{"tag": "rappa", "p": .95}, {"tag": "tirpitz_(azur_lane)", "p": .91}], said)

clear = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
check("transparency becomes white", names.flatten(clear).getpixel((0, 0)) == (255, 255, 255))
x = names.prep(Image.new("RGB", (100, 50), (0, 0, 0)), 64) * names.STD[:, None, None] + names.MEAN[:, None, None]
check("wide picture: white bars above and below, not stretched",
      x.shape == (3, 64, 64) and np.allclose(x[:, 0], 1) and np.allclose(x[:, 32], 0, atol=1e-6))


class Session:
    def run(self, _out, feed):
        batch, = feed.values()
        batches.append(batch.shape)
        # The first pixel decides: a white picture is named, any other is not.
        return [np.array([[0, 5.0 if b[0, 0, 0] > 2 else -5.0, 9, 0, 9, 0] for b in batch], np.float32)]


batches, unloaded = [], []
CFG = {"token": "", "windows": [], "allow_urgent_anytime": True, "reserve_mb": 1000, "batch_size": 8,
       "tagger_vram_mb": 1000, "tagger_batch": 2, "upscale_max_output_px": 0}
vw.config = lambda: dict(CFG)
vw.load_tagger = lambda: vw.MODELS.update(tagger=1, tag_names=1, tag_cats=1, tag_input=1)
vw.tag = lambda images: [{}] * len(images)
real_load = names.load
names.load = lambda directory, providers: {"session": Session(), "input": "x", "columns": columns, "names": kept,
                                           "size": 64, "provider": "CUDAExecutionProvider"}
client = vw.app.test_client()


def png(colour):
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), colour).save(buf, "PNG")
    return io.BytesIO(buf.getvalue())


def analyze(tasks, *colours):
    return client.post("/v1/analyze", content_type="multipart/form-data",
                       data={"file": [(png(c), f"{i}.png") for i, c in enumerate(colours)], "tasks": tasks})


vw.DEFAULT_NAMER["dir"] = os.path.join(TMP, "model")
check("not installed: status says so, the pass is refused",
      client.get("/v1/status").json["namer"] is None and analyze("names", "white").status_code == 400)
check("not installed: tagging works as before", analyze("tags", "white").status_code == 200)
os.makedirs(vw.DEFAULT_NAMER["dir"])
for f in ("model.onnx", "metadata.json"):
    open(os.path.join(vw.DEFAULT_NAMER["dir"], f), "w").close()
status = client.get("/v1/status").json
check("installed: status names it", status["namer"] == {"id": "haruka-tagger-p90", "source": "KaraKaraWitch/haruka-tagger",
                                                        "threshold": 0.9}, status["namer"])
r = analyze("names", "white", "black", "white").json
check("each picture gets its own answer", [bool(x["names"]) for x in r["results"]] == [True, False, True]
      and r["results"][0]["names"][0]["tag"] == "tirpitz_(azur_lane)" and "tags" not in r["results"][0], r["results"])
check("the reply says which model", r["models"]["names"] == "haruka-tagger-p90")
check("small batches", [b[0] for b in batches] == [2, 1], batches)
check("one model at a time", "namer" in vw.MODELS and "tagger" not in vw.MODELS)
analyze("tags", "white")
check("the tagger takes its place again", "tagger" in vw.MODELS and "namer" not in vw.MODELS)
analyze("names", "white")
check("unloaded with the rest", vw.unload_models("test") and "namer" not in vw.MODELS)
CFG["namer"] = False
check("switched off in the config", client.get("/v1/status").json["namer"] is None)

shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS" if ok else "FAILED")
sys.exit(0 if ok else 1)
