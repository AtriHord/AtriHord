"""Which features (features.json) this worker really has: the models, programs and Python packages of each are
looked for where the worker would load them from. The answer behind GET /v1/features.

Only looks (some file names, no model is opened, nothing imported), so it is cheap enough to ask at any time. It does
not say that a feature works - install.sh's self-test does that, with a real job - nor whether the GPU setting allows
it now (/v1/gpu). Standard library only.
"""
import importlib.util
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGES = {
    "tags": ("onnxruntime",), "names": ("onnxruntime",), "genre": ("onnxruntime",), "faces": ("onnxruntime", "insightface"),
    "captions": ("torch", "transformers", "timm", "einops"), "upscale": ("torch", "spandrel"), "ultrasharp": ("torch", "spandrel"),
}
# Its other small files have defaults: an older download without one of them still works.
FLORENCE_FILES = ("config.json", "configuration_florence2.py", "modeling_florence2.py", "preprocessor_config.json",
                  "processing_florence2.py", "tokenizer.json")
FLORENCE_WEIGHTS = ("model.safetensors", "pytorch_model.bin")            # either will do
FACE_FILES = ("det_10g.onnx", "w600k_r50.onnx")
# What iw3 loads for the profile stereo_job.py runs, below stereo/nunif/. It would fetch a missing one by itself.
IW3 = "iw3/pretrained_models/hub/checkpoints/"
STEREO_FILES = ("iw3/utils.py", IW3 + "depth_anything_v2_vits.pth", IW3 + "iw3_row_flow_v3_20250627.pth", IW3 + "iw3_depth_aa_20250530.pth")
PICTURE_FILES = (IW3 + "distill_any_depth_vitl.safetensors",)


def catalogue():
    """[{id, name, needs, ...}] in order."""
    with open(os.path.join(HERE, "features.json"), encoding="utf-8") as fh:
        return json.load(fh)["features"]


def hub_dir():
    """Where transformers keeps what it downloaded."""
    home = os.environ.get("HF_HOME") or os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "huggingface")
    return os.environ.get("HF_HUB_CACHE") or os.path.join(home, "hub")


def has_package(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):        # ValueError: imported already, by a loader that left no spec
        return True


def lacking(folder, names):
    """The files that are not there, as "folder/file": enough to know what is meant, and no path of this machine."""
    return ["%s/%s" % (os.path.basename(os.path.normpath(folder)), os.path.basename(n)) for n in names
            if not os.path.isfile(os.path.join(folder, n))]


def report(where, package=has_package):
    """{id: {"ok": bool, "missing": [what], ...}}. ok = everything it cannot do without is there. `where` is made by
    vision_worker.feature_paths()."""
    got = {}
    found = {}                               # package -> bool, each asked once
    for f in catalogue():
        fid, more, rest = f["id"], {}, []
        if fid == "tags":
            missing = lacking(where["tagger"], ("model.onnx", "selected_tags.csv"))
        elif fid == "names":
            missing = (["switched off in vision_config.json"] if where["namer"] is None
                       else lacking(where["namer"], ("model.onnx", "metadata.json")))
        elif fid == "captions":
            missing = lacking(where["florence"], FLORENCE_FILES)
            if len(lacking(where["florence"], FLORENCE_WEIGHTS)) == len(FLORENCE_WEIGHTS):
                missing += lacking(where["florence"], FLORENCE_WEIGHTS[:1])
            missing = [m.replace(os.path.basename(where["florence"]), "Florence-2-large") for m in missing]
        elif fid == "faces":
            missing = lacking(where["faces"], FACE_FILES)
        elif fid == "genre":
            missing = lacking(where["genre"], [where["genre_model"] + e for e in (".onnx", ".json")])
        elif fid in ("upscale", "ultrasharp"):
            files = {m: n for m, n in where["upscalers"].items() if (m == "ultrasharp") == (fid == "ultrasharp")}
            there = [m for m in files if os.path.isfile(os.path.join(where["upscale"], files[m]))]
            missing, rest = lacking(where["upscale"], [files[m] for m in sorted(files)]), []
            more["models"] = sorted(there)
            if there:                        # works with those it has
                missing, rest = [], missing
        elif fid == "interp":
            missing = list(where["interp_missing"])
        elif fid == "stereo3d":
            missing = list(where["stereo_missing"]) + lacking(where["nunif"], STEREO_FILES)
        elif fid == "stereo3d-pictures":
            missing = lacking(where["nunif"], PICTURE_FILES)
        else:
            missing = ["this worker does not know it"]
        for p in PACKAGES.get(fid, ()):
            if p not in found:
                found[p] = package(p)
            if not found[p]:
                missing.append("Python package " + p)
        # "needs" is what the installer adds; only here is it a need while running: the picture job uses the same programs.
        if fid == "stereo3d-pictures" and not got["stereo3d"]["ok"]:
            missing = got["stereo3d"]["missing"] + missing
        got[fid] = {"ok": not missing, "missing": missing + rest, **more}
    return got
