"""Character names from a second tagger, for the pictures the main tagger names nobody on.

The model is Haruka-Tagger (KaraKaraWitch/haruka-tagger, Apache-2.0): 31,471 characters against
the main tagger's 4,868, popular original characters among them. It ADDS to the main tagger and
does not replace it: it misses characters that one knows, newer ones above all, so the indexer
asks it only about files that show a person and have no character yet (media_indexer "names").

THRESHOLD 0.9, measured on 751 library pictures (2026-12-23): of 108 names at 0.9 or more, 3 were
wrong and about 10 could not be judged; between 0.5 and 0.9 most names on drawings and cosplay
photos were wrong.

REAL PEOPLE are never named. The model's character list holds singers, voice actors and
politicians, and it put a singer's name on photos of cosplayers. names_blocked.txt lists the tags
that are dropped: exact tags, and "(group)" for every tag that ends that way.

The model directory holds model.onnx (haruka-tagger.onnx) and metadata.json
(haruka-tagger_metadata.json). Without them the worker has no names pass and says so in
/v1/status. Runbook: vision/tagger/TAGGER_UPGRADE.md.
"""
from __future__ import annotations

import json
import os

import numpy as np
from PIL import Image

BLOCKED_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "names_blocked.txt")
# What the model was trained with: white padding, RGB, ImageNet normalisation.
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


def available(directory) -> bool:
    return all(os.path.isfile(os.path.join(directory, f)) for f in ("model.onnx", "metadata.json"))


def read_blocked(path=BLOCKED_FILE):
    """(exact tags, endings) of the tags that name a real person. A missing file is an error:
    without it the model would name people."""
    tags, endings = set(), []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip()
            if line.startswith("("):
                endings.append("_" + line)
            elif line:
                tags.add(line)
    return tags, tuple(endings)


def character_columns(metadata, blocked):
    """(output columns, tags) of the characters that may be named."""
    tags, endings = blocked
    category = metadata["tag_to_category"]
    columns, names = [], []
    for i in range(len(metadata["idx_to_tag"])):
        tag = metadata["idx_to_tag"][str(i)]
        if category.get(tag) == "character" and tag not in tags and not tag.endswith(endings or ("\0",)):
            columns.append(i)
            names.append(tag)
    return np.array(columns), names


def load(directory, providers):
    import onnxruntime as ort
    with open(os.path.join(directory, "metadata.json"), encoding="utf-8") as fh:
        metadata = json.load(fh)
    columns, names = character_columns(metadata, read_blocked())
    session = ort.InferenceSession(os.path.join(directory, "model.onnx"), providers=providers)
    return {"session": session, "input": session.get_inputs()[0].name, "columns": columns, "names": names,
            "size": int(metadata.get("img_size") or 448), "provider": session.get_providers()[0]}


def flatten(img):
    """RGB, transparency on white - convert("RGB") alone shows whatever colour hides under it."""
    if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
        img = img.convert("RGBA")
        flat = Image.new("RGBA", img.size, (255, 255, 255, 255))
        flat.alpha_composite(img)
        img = flat
    return img.convert("RGB")


def prep(img, size):
    w, h = img.size
    scale = min(size / w, size / h)
    nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
    canvas = Image.new("RGB", (size, size), (255, 255, 255))
    canvas.paste(img.resize((nw, nh), Image.BICUBIC), ((size - nw) // 2, (size - nh) // 2))
    return ((np.asarray(canvas, np.float32) / 255.0 - MEAN) / STD).transpose(2, 0, 1)


def pick(logits, columns, names, threshold):
    """[{"tag", "p"}] for one picture, surest first."""
    p = 1.0 / (1.0 + np.exp(-logits[columns].astype(np.float64)))
    hits = np.where(p >= threshold)[0]
    return [{"tag": names[i], "p": round(float(p[i]), 3)} for i in hits[np.argsort(-p[hits])]]


def analyse(model, images, threshold, step=4):
    out = []
    for i in range(0, len(images), step):
        batch = np.stack([prep(im, model["size"]) for im in images[i:i + step]]).astype(np.float32)
        for row in model["session"].run(None, {model["input"]: batch})[0]:
            out.append(pick(row, model["columns"], model["names"], threshold))
    return out
