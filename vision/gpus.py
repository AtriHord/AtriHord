"""Which GPU does which job on this worker, and whether any job may use one.

AtriHord holds the setting (its config.json, Settings > GPU) and hands it to the
worker with PUT /v1/gpu, because this host cannot reach AtriHord. The worker
keeps its own copy (gpu_policy.json beside its config), so the switch holds
through a restart of either side, and enforces it itself: a request, a queued 3D
conversion or a segment job never reaches the card when the setting says no.

    {"enabled": true, "tasks": {"upscale": "auto" | "off" | "GPU-<uuid>", ...}}

"auto" is the machine's first GPU, which is what every job used before there was
a choice. A GPU that was chosen and is not there is REFUSED, never replaced by
another one or by the CPU: the models run some 20 times slower there, and it
would look like a slow disk.
"""
import csv
import json
import os
import subprocess
import threading
import time

# Before torch or onnxruntime load: CUDA counts the cards the way nvidia-smi
# does (by bus), not fastest first, so an ordinal means the same card to both.
os.environ["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"

TASKS = ("index", "search", "genre", "upscale", "interp", "stereo")
# vidinterp-gpu opens the first Vulkan device, and lsfg-vk finds that device by its
# NAME, which cannot tell two equal cards apart. So Smooth motion, and 3D (whose
# videos go through the same program), run on the first GPU only.
FIRST_ONLY = ("interp", "stereo")
AUTO, OFF = "auto", "off"
DEFAULT_POLICY = {"enabled": True, "tasks": {t: AUTO for t in TASKS}}

LIST_CACHE_S = 5.0          # how long one nvidia-smi answer is used
LIST_KEEP_S = 120.0         # a failed nvidia-smi run does not make a card seen this recently vanish
FIELDS = ("index", "uuid", "name", "memory.total", "memory.used", "memory.free", "utilization.gpu", "driver_version")

_lock = threading.Lock()
_seen = {"at": 0.0, "ok_at": 0.0, "gpus": [], "error": None}
_policy = {"path": None, "mtime": None, "value": None}


class GpuRefused(RuntimeError):
    """The setting, or a missing card, keeps this job off the GPU. `code`: off (the
    global switch), task_off, missing (the chosen GPU is not there), no_gpu,
    unsupported (this job cannot use that GPU), no_cuda (the card is there, CUDA is not)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


# ------------------------------------------------------------- the cards --

def _number(text):
    try:
        return int(float(text))
    except ValueError:              # "[N/A]", "[Not Supported]"
        return None


def query():
    """Asks nvidia-smi now: [{index, uuid, name, memory_*_mb, utilization, driver}].
    Raises RuntimeError with the reason when it cannot be asked."""
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=" + ",".join(FIELDS), "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=5)
    except FileNotFoundError:
        raise RuntimeError("nvidia-smi is not installed")
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("nvidia-smi did not answer (%s)" % type(exc).__name__)
    if r.returncode != 0:
        raise RuntimeError(((r.stdout or r.stderr).strip().split("\n")[0] or "nvidia-smi failed")[:200])
    out = []
    for row in csv.reader(r.stdout.splitlines(), skipinitialspace=True):
        if len(row) < len(FIELDS):
            continue
        out.append({"index": _number(row[0]), "uuid": row[1].strip(), "name": row[2].strip(),
                    "memory_total_mb": _number(row[3]), "memory_used_mb": _number(row[4]),
                    "memory_free_mb": _number(row[5]), "utilization": _number(row[6]), "driver": row[7].strip()})
    return _visible(out)


def _visible(gpus):
    """Only the cards CUDA_VISIBLE_DEVICES leaves this process, in its order; `ordinal`
    is the number torch and onnxruntime know each by."""
    chosen = os.environ.get("CUDA_VISIBLE_DEVICES")
    if chosen is not None:
        kept = []
        for ref in (p.strip() for p in chosen.split(",")):
            hit = next((g for g in gpus if ref and (ref == str(g["index"]) or g["uuid"].startswith(ref))), None)
            if hit is None:
                break               # CUDA stops at the first entry it does not know, too
            kept.append(hit)
        gpus = kept
    return [dict(g, ordinal=i) for i, g in enumerate(gpus)]


def listing(fresh=False):
    """(gpus, error). The last answer is used for LIST_CACHE_S; when nvidia-smi fails,
    the cards it last showed stand for LIST_KEEP_S."""
    with _lock:
        now = time.time()
        if fresh or not _seen["at"] or now - _seen["at"] >= LIST_CACHE_S:
            try:
                _seen.update(gpus=query(), error=None, ok_at=now)
            except RuntimeError as exc:
                _seen["error"] = str(exc)
                if now - _seen["ok_at"] > LIST_KEEP_S:
                    _seen["gpus"] = []
            _seen["at"] = now
        return list(_seen["gpus"]), _seen["error"]


# ------------------------------------------------------------ the setting --

def policy_path():
    base = os.environ.get("MEDIA_VISION_CONFIG") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "x")
    return os.path.join(os.path.dirname(os.path.abspath(base)), "gpu_policy.json")


def clean(raw):
    """The policy with every task filled in; ValueError names what is wrong."""
    if not isinstance(raw, dict) or not isinstance(raw.get("enabled"), bool):
        raise ValueError("enabled must be true or false")
    tasks = raw.get("tasks") or {}
    if not isinstance(tasks, dict):
        raise ValueError("tasks must be an object")
    out = dict(DEFAULT_POLICY["tasks"])
    for task, choice in tasks.items():
        if task not in TASKS:
            continue                # a newer AtriHord may know jobs this worker does not
        if not isinstance(choice, str) or not (choice in (AUTO, OFF) or choice.startswith("GPU-")) or len(choice) > 80:
            raise ValueError("%s: auto, off or the UUID of a GPU" % task)
        out[task] = choice
    return {"enabled": raw["enabled"], "tasks": out}


def policy():
    """The setting as last handed over; the default (on, all automatic) before that. A
    file that is there but unreadable counts as OFF: guessing "on" would undo somebody's
    switch, and AtriHord hands the setting over again within a minute."""
    path = policy_path()
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return json.loads(json.dumps(DEFAULT_POLICY))
    with _lock:
        if _policy["path"] != path or _policy["mtime"] != mtime:
            try:
                with open(path, encoding="utf-8") as fh:
                    value = clean(json.load(fh))
            except (OSError, ValueError) as exc:
                print("[vision] %s is unreadable (%s): the GPU counts as switched off" % (path, exc), flush=True)
                value = {"enabled": False, "tasks": dict(DEFAULT_POLICY["tasks"])}
            _policy.update(path=path, mtime=mtime, value=value)
        return json.loads(json.dumps(_policy["value"]))


def save_policy(raw):
    value = clean(raw)
    path = policy_path()
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(value, fh, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(path + ".tmp", path)
    with _lock:
        _policy.update(path=None, mtime=None)       # read again, whatever the clock's resolution
    return value


# --------------------------------------------------------------- who gets it --

def gpu_for(task):
    """The GPU `task` runs on now, or GpuRefused with a reason a person can read."""
    p = policy()
    if not p["enabled"]:
        raise GpuRefused("off", "GPU use is switched off in AtriHord's settings")
    choice = p["tasks"].get(task, AUTO)
    if choice == OFF:
        raise GpuRefused("task_off", "this task is kept off the GPU in AtriHord's settings")
    gpus, error = listing()
    if choice != AUTO:
        hit = next((g for g in gpus if g["uuid"] == choice), None)
        if hit is None:
            raise GpuRefused("missing", "the GPU chosen for this task is not there (%s)" % (error or choice))
        if task in FIRST_ONLY and hit["ordinal"] != 0:
            raise GpuRefused("unsupported", "this task can only use the machine's first GPU")
        return hit
    if not gpus:
        raise GpuRefused("no_gpu", "no GPU was found on the vision worker (%s)" % (error or "nvidia-smi lists none"))
    return gpus[0]


def shared(a, b):
    """Whether two tasks would meet on one card. A task that may not run meets nobody."""
    try:
        return gpu_for(a)["uuid"] == gpu_for(b)["uuid"]
    except GpuRefused:
        return False


def describe():
    """GET /v1/gpu: the setting, the cards, and what each task gets."""
    import socket
    gpus, error = listing()
    tasks = {}
    p = policy()
    for task in TASKS:
        row = {"choice": p["tasks"][task], "first_only": task in FIRST_ONLY, "gpu": None, "state": "ready", "reason": None}
        try:
            row["gpu"] = gpu_for(task)["uuid"]
        except GpuRefused as exc:
            row.update(state=exc.code, reason=str(exc))
        tasks[task] = row
    return {"host": socket.gethostname(), "policy": p, "gpus": gpus, "error": error, "tasks": tasks}
