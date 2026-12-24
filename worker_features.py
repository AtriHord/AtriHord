"""What the installed modules need from the GPU worker, what the worker says it has, and the command that adds the
rest (plans in SERVER_MODULES_PLAN.md, "What a module needs from the GPU worker").

In module.json:

    "worker": ["stereo3d"]                  features of the worker the module cannot work without
    "worker_extra": ["stereo3d-pictures"]   works without them, does more with them

The ids are those of vision/features.json, the one list the installer, the worker and this file read. The worker
answers GET /v1/features with what is really installed there. Settings -> Modules shows the command for the GPU
machine; the server never runs it. Only what the worker itself reports as missing counts as missing: a worker that is
away, refuses the token or is too old to answer is "not known", and nothing is refused because of that.
"""
import json
import os
import re

VISION_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vision")
KEYS = ("worker", "worker_extra")
ID_RE = re.compile(r"[a-z][a-z0-9-]{0,31}")
MAX_IDS = 16
INSTALL = "bash vision/install.sh"
DLL = "lsfg-vk.dll"


def problem(m):
    """What is wrong with the two keys of a module.json, or "". Their shape only: an id this server does not know
    is no error. module_manager.check_manifest reads the online index with this, and one refused entry refuses the
    whole list - a module that needs a newer feature would take the list away from every older server. The author
    is told by tools/publish_modules.py (unknown_ids)."""
    seen = []
    for key in KEYS:
        ids = m.get(key, [])
        if not isinstance(ids, list) or len(ids) > MAX_IDS or any(not isinstance(i, str) or not ID_RE.fullmatch(i) for i in ids):
            return "bad %s list" % key
        seen += ids
    return "a worker feature is named twice" if len(set(seen)) != len(seen) else ""


def catalogue():
    """{id: {"name", "needs", "default", "core", "noncommercial"}} in order; {} where vision/ is not there."""
    try:
        with open(os.path.join(VISION_DIR, "features.json"), encoding="utf-8") as f:
            feats = json.load(f)["features"]
        with open(os.path.join(VISION_DIR, "models.json"), encoding="utf-8") as f:
            nc = {m["feature"] for m in json.load(f)["models"] if m.get("noncommercial")}
        return {f["id"]: dict(f, noncommercial=f["id"] in nc) for f in feats}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def unknown_ids(m, cat):
    """The ids of a manifest that are not in vision/features.json."""
    return sorted(i for key in KEYS for i in m.get(key, []) if i not in cat)


def _with_needs(ids, cat):
    todo, got = list(ids), set()
    while todo:
        i = todo.pop()
        if i not in got:
            got.add(i)
            todo += (cat.get(i) or {}).get("needs", [])
    return got


def _command(features, dll):
    return INSTALL + (" --features " + ",".join(features) if features else "") + (" --dll /path/to/" + DLL if dll else "")


def add(ov, ask):
    """Fill in module_manager.overview(): each row's "worker" gets the state of every feature it names, and
    ov["worker"] is {"text", "command", "note"} for the person, or None when there is nothing to do. ask() returns
    server.py's worker_call("/v1/features") and is called only when an installed module needs something."""
    ov["worker"] = None
    rows = [r for r in ov["modules"] if r.get("worker")]
    cat = catalogue()
    mine = [r for r in rows if (r.get("installed") or r.get("server_installed") or (r.get("pending") or {}).get("action") == "install")
            and (r.get("pending") or {}).get("action") != "remove"]
    got = ask() if mine else {"state": "unasked"}
    data = got.get("data") if isinstance(got.get("data"), dict) else {}
    have = data.get("features") if got["state"] == "ok" else None
    state = got["state"] if got["state"] != "ok" or isinstance(have, dict) else "unavailable"      # answers, but not this

    def look(fid, asked):
        f, there = cat.get(fid) or {}, have.get(fid) if asked and isinstance(have, dict) else None
        out = {"id": fid, "name": f.get("name", fid), "noncommercial": bool(f.get("noncommercial")), "state": "unknown", "missing": []}
        if isinstance(there, dict):
            out["state"] = "there" if there.get("ok") else "missing"
            if not there.get("ok"):
                out["missing"] = [str(x)[:120] for x in (there.get("missing") or []) if isinstance(x, str)][:12]
        elif asked and isinstance(have, dict):
            # An older worker does not list a feature that came later: installing it there also updates the worker. An
            # id that this checkout does not know either is not something its installer could add.
            out["state"] = "missing" if fid in cat else "unknown"
        return out

    for r in rows:
        r["worker"] = {k: [look(i, r in mine) for i in r["worker"][k]] for k in ("needs", "extra")}
    needs = {f["id"]: f for r in mine for f in r["worker"]["needs"]}
    if not needs:
        return ov
    order = [i for i in cat if i in needs] + [i for i in needs if i not in cat]
    text = command = None
    dll = False
    if state == "ok":
        lacks = [needs[i] for i in order if needs[i]["state"] == "missing"]
        if lacks:
            dll = any(DLL in f["missing"] for f in lacks)
            text = "The GPU worker lacks what installed modules need: %s. To add it, on the GPU machine:" % ", ".join(f["name"] for f in lacks)
            command = _command(["+" + f["id"] for f in lacks], dll)
    elif state == "not_configured":
        # A full list, not "+": that would add the usual choice too, upscaling without its module among it.
        text = "Installed modules need a GPU worker, and none is set up. For a new one that fits them, on the machine with the GPU:"
        full = [i for i in cat if (cat[i]["core"] and cat[i]["default"]) or i in needs]
        dll = "interp" in _with_needs(full, cat)
        command = _command(full, dll)
    elif state == "unavailable":
        text = "The GPU worker is an older version that cannot say what it has. To update it, on the GPU machine:"
        command = INSTALL
    elif state == "refused":
        text = "The GPU worker refuses the token, so it is not known whether it has what the modules need. See the section Vision worker."
    else:
        text = "The GPU worker does not answer, so it is not known whether it has what the modules need."
    if text:
        note = None
        if command:
            note = ("Run it in a copy of AtriHord there; for a worker that is not in /opt/atrihord-vision add --prefix FOLDER."
                    + (" %s is a file of the paid app Lossless Scaling: THIRD_PARTY.md says how to get it." % DLL if dll else ""))
        ov["worker"] = {"text": text, "command": command, "note": note}
    return ov
