"""The GPU setting: may AtriHord use a GPU at all, and which GPU does which job.

All GPU work runs on the vision worker, reached over HTTP; the worker cannot reach
this server. So the setting lives here (config.json, "gpu"), and is handed to the
worker, which keeps a copy and enforces it itself (vision/gpus.py). It is enforced
here as well - by the server before it sends anything, and by media_indexer.py, which
reads the same config.json - so the switch works at once when the worker is away, or
is too old to know the setting. Control.sync() compares the two copies about once a
minute and hands the setting over again when they differ: a worker that was off while
somebody changed it gets it when it is back.

    "gpu": {"enabled": true, "tasks": {"index": "auto", "upscale": "off", "genre": "GPU-..."},
            "names": {"GPU-...": "NVIDIA ..."}}

A choice is "auto" (the worker's first GPU), "off", or a GPU's UUID - which, unlike
its number, still means the same card after one was added or moved. `names` only
labels a chosen card that is not there any more.

Nothing falls back to another GPU or to the CPU: a job without its GPU waits or is
unavailable (WHEN_OFF says which), and says why.
"""
import json
import threading
import time

AUTO, OFF = "auto", "off"

# The jobs that really use the GPU, in the order the settings page lists them; the ids
# are vision/gpus.py's. "effect": waits = done later by itself, unavailable = the feature is
# missing until then, partly = it works with less. No job runs on the CPU instead. "module": the optional module
# (modules/<id>/) that brings the feature. The list and the stored choices do not depend on what is installed - the
# worker keeps the same ones - but the settings page leaves out a job whose module is not running (view).
TASKS = [
    {"id": "index", "label": "Tags, faces, captions and text",
     "what": "The indexer's passes over new pictures and videos, and the check for videos filmed sideways.",
     "effect": "waits",
     "when_off": "New files are stored and shown, but get no tags, faces, captions or text. The indexer catches up by "
                 "itself once this has a GPU again."},
    {"id": "genre", "label": "Music styles",
     "what": "The indexer's pass over new songs, for the genre map and genre search.",
     "effect": "waits",
     "when_off": "New songs get no styles and are missing from the genre map until this has a GPU again."},
    {"id": "search", "label": "Search by image and song cover check",
     "what": "Looks at one picture somebody asked about: the reference of a search by image, or a song's cover before it "
             "is upscaled.",
     "effect": "partly",
     "when_off": "Search by image finds only pictures that look alike, not the same characters, faces or descriptions. "
                 "Song covers are upscaled with the default model."},
    {"id": "upscale", "label": "Live upscaling", "module": "upscale",
     "what": "Pictures and covers you keep looking at, and the watch site's artwork.",
     "effect": "unavailable",
     "when_off": "The original is shown. Copies made earlier are still used; the watch site's artwork waits."},
    {"id": "interp", "label": "Smooth motion", "module": "interp",
     "what": "In-between frames for the video player, including the video encoding they need.",
     "effect": "unavailable",
     "when_off": "Videos play at their own frame rate, and the player says why."},
    {"id": "stereo", "label": "2D to 3D", "module": "stereo3d",
     "what": "Conversion of videos and pictures for VR, including the video encoding.",
     "effect": "waits",
     "when_off": "The queue is kept. A running conversion stops, keeps its finished parts and goes on later. "
                 "Finished conversions stay watchable."},
]
TASK_IDS = tuple(t["id"] for t in TASKS)
DEFAULTS = {"enabled": True, "tasks": {t: AUTO for t in TASK_IDS}, "names": {}}

SYNC_S = 60                 # how often the worker's copy is compared
SYNC_PENDING_S = 15         # ... while it is known to differ or the worker is away
FRESH_S = 150               # how long the worker's last word on its cards counts


class Refused(RuntimeError):
    """A job may not run on a GPU now; the text is for people."""


def policy_of(cfg):
    """The setting out of config.json's content, every task filled in."""
    raw = cfg.get("gpu") if isinstance(cfg, dict) else None
    raw = raw if isinstance(raw, dict) else {}
    chosen = raw.get("tasks") if isinstance(raw.get("tasks"), dict) else {}
    return {"enabled": raw.get("enabled", True) is not False,
            "tasks": {t: (chosen[t] if isinstance(chosen.get(t), str) and chosen[t] else AUTO) for t in TASK_IDS}}


def policy_refusal(policy, task):
    """Why the setting keeps `task` off the GPU, or None. Knows nothing about the cards."""
    if not policy["enabled"]:
        return "GPU use is switched off in Settings"
    if policy["tasks"].get(task) == OFF:
        return "this task is kept off the GPU in Settings"
    return None


class Control:
    """config_fn() -> the live CONFIG; save_fn(gpu dict) stores a new setting; call_fn(method, body)
    asks the worker's /v1/gpu -> {"state": ok | unreachable | not_configured | refused | unavailable,
    "data", "error"}; on_change() runs after a setting was stored; module_on(id) says whether the
    optional module that brings a job is running."""

    def __init__(self, config_fn, save_fn, call_fn, on_change=lambda: None, clock=time.time, module_on=lambda mid: True):
        self.config_fn, self.save_fn, self.call_fn, self.on_change, self.clock = config_fn, save_fn, call_fn, on_change, clock
        self.module_on = module_on
        self.lock = threading.Lock()            # one conversation with the worker at a time
        self.write_lock = threading.RLock()     # read, change, save: the loop must not write an old switch back
        self.last = {"state": "unasked", "data": None, "error": "", "at": 0.0}
        self.wake = threading.Event()

    # ------------------------------------------------------------ enforcement
    def policy(self):
        return policy_of(self.config_fn())

    def refusal(self, task):
        """Why `task` may not use a GPU now, or None. The setting first; then what the worker last
        said about its cards (a chosen GPU that is missing) - never a call, this runs per request."""
        policy = self.policy()
        why = policy_refusal(policy, task)
        if why:
            return why
        last = self.last
        if last["state"] == "ok" and self.clock() - last["at"] < FRESH_S and last["data"].get("policy") == policy:
            row = (last["data"].get("tasks") or {}).get(task) or {}
            if row.get("state") not in (None, "ready"):
                return str(row.get("reason") or "no GPU for this task")[:300]
        return None

    def check(self, task):
        why = self.refusal(task)
        if why:
            raise Refused(why)

    # --------------------------------------------------------------- the worker
    def sync(self):
        """Asks the worker for its cards and its copy of the setting; hands ours over when they
        differ. -> the state word."""
        with self.lock:
            got = self.call_fn("GET", None)
            if got["state"] == "ok" and got["data"].get("policy") != self.policy():
                got = self.call_fn("PUT", self.policy())
            self.last = {"state": got["state"], "data": got.get("data") or {}, "error": got.get("error") or "",
                         "at": self.clock()}
            return got["state"]

    def supported(self):
        """False when the worker answered that it does not know the setting."""
        return self.last["state"] != "unavailable"

    def in_step(self):
        return self.last["state"] == "ok" and self.last["data"].get("policy") == self.policy()

    def loop(self):
        while True:
            try:
                self.sync()
                self._remember_names()
            except Exception as exc:                    # must not die: the worker's copy would go stale
                print(f"[Warning] GPU setting not compared with the worker: {exc}", flush=True)
            self.wake.wait(SYNC_S if self.in_step() or self.last["state"] in ("not_configured", "unavailable")
                           else SYNC_PENDING_S)
            self.wake.clear()

    def _remember_names(self):
        """Keeps the name of every chosen card, for the day it is missing."""
        with self.write_lock:
            self._remember_names_locked()

    def _remember_names_locked(self):
        cfg = self.config_fn().get("gpu") or {}
        names = dict(cfg.get("names") or {})
        chosen = {c for c in self.policy()["tasks"].values() if c not in (AUTO, OFF)}
        want = {u: names.get(u) for u in chosen}
        for g in (self.last["data"] or {}).get("gpus") or []:
            if g.get("uuid") in want:
                want[g["uuid"]] = g.get("name")
        want = {u: n for u, n in want.items() if n}
        if want != names:
            self.save_fn(dict(self.policy(), names=want))

    # ----------------------------------------------------------- the settings page
    def change(self, body):
        """Stores {"enabled"?, "tasks"?: {id: choice}} and hands it over. ValueError({field: text})."""
        with self.write_lock:
            policy = self._store(body)
        self.sync()
        self.on_change()
        return policy

    def _store(self, body):
        policy = self.policy()
        errors = {}
        if "enabled" in body:
            if isinstance(body["enabled"], bool):
                policy["enabled"] = body["enabled"]
            else:
                errors["enabled"] = "on or off"
        tasks = body.get("tasks", {})
        if not isinstance(tasks, dict):
            errors["tasks"] = "a choice per task"
            tasks = {}
        seen = {g.get("uuid"): g for g in (self.last["data"] or {}).get("gpus") or []}
        limits = (self.last["data"] or {}).get("tasks") or {}
        for task, choice in tasks.items():
            if task not in TASK_IDS:
                errors[str(task)] = "not a GPU task"
            elif choice in (AUTO, OFF) or choice == policy["tasks"][task]:
                policy["tasks"][task] = choice
            elif choice not in seen:
                errors[task] = "that GPU is not there"
            elif (limits.get(task) or {}).get("first_only") and seen[choice].get("ordinal") != 0:
                errors[task] = "this task can only use the machine's first GPU"
            else:
                policy["tasks"][task] = choice
        unknown = [k for k in body if k not in ("enabled", "tasks")]
        if unknown or (not errors and not ({"enabled", "tasks"} & set(body))):
            errors[unknown[0] if unknown else "enabled"] = "not a setting" if unknown else "nothing to change"
        if errors:
            raise ValueError(errors)
        names = dict((self.config_fn().get("gpu") or {}).get("names") or {})
        names.update({u: g.get("name") for u, g in seen.items() if u in policy["tasks"].values()})
        names = {u: n for u, n in names.items() if u in policy["tasks"].values()}
        self.save_fn(dict(policy, names=names))
        return policy

    def view(self):
        """GET /api/settings/gpu. One machine today - the vision worker - but a list, so that a
        second one is an entry and not a new shape."""
        policy, last = self.policy(), self.last
        data = last["data"] or {}
        names = (self.config_fn().get("gpu") or {}).get("names") or {}
        reached = last["state"] == "ok"
        gpus = data.get("gpus") or [] if reached else []
        in_step = self.in_step()
        rows = []
        for task in TASKS:
            task = dict(task)
            module = task.pop("module", None)
            if module and not self.module_on(module):
                continue
            choice = policy["tasks"][task["id"]]
            theirs = (data.get("tasks") or {}).get(task["id"]) or {}
            why = self.refusal(task["id"])
            if why:
                state = "off" if policy_refusal(policy, task["id"]) else "missing"
            elif not reached:
                state = {"unavailable": "unknown", "not_configured": "no_worker", "unasked": "unknown"}.get(last["state"], "unreachable")
            else:
                state = "ready"
            rows.append(dict(task, choice=choice, state=state, reason=why, gpu=theirs.get("gpu") if in_step else None,
                             first_only=bool(theirs.get("first_only")),
                             choice_name=names.get(choice) if choice not in (AUTO, OFF) else None))
        sync = ("applied" if in_step else "unsupported" if last["state"] == "unavailable"
                else "none" if last["state"] == "not_configured" else "pending")
        return {"enabled": policy["enabled"], "tasks": rows,
                "machines": [{"id": "worker", "label": "Vision worker", "host": data.get("host") if reached else None,
                              "state": last["state"], "error": last["error"], "gpus": gpus, "gpu_error": data.get("error"),
                              "sync": sync, "asked_at": last["at"] or None}]}


def file_refusal(config_path, task):
    """policy_refusal for a process without a Control (media_indexer.py), read from config.json
    now. An unreadable file refuses nothing: the server rewrites it atomically, and the worker
    holds the setting too."""
    try:
        with open(config_path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        return None
    return policy_refusal(policy_of(cfg), task)
