#!/usr/bin/env python3
"""The installer of the GPU worker (vision/install.sh, installer.py, worker_wizard.py, fetch_models.py, selftest.py),
without a GPU.

    python3 tests/vision/install_check.py            everything (about half a minute; needs Linux or WSL)

The decisions are checked by calling them. Then whole installs run into a temp folder with stand-ins (fakes/) for
sudo, apt-get, nvidia-smi, systemctl, git, pip and the worker, and a small local "model store": nothing is installed,
no root, no network. On Windows the whole installs are skipped, and the last line says so.
NOT covered: whether the packages work together and on a real card. install.sh's own self-test is for that.
"""
import ast
import hashlib
import http.server
import io
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import zipfile

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VISION = os.path.join(REPO, "vision")
FAKES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fakes")
sys.path.insert(0, VISION)
import features as feat
import fetch_models as fm
import installer as ins
import selftest

FAILED = []
TMP = tempfile.mkdtemp(prefix="vision_install_check_")


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else "   -> %s" % (detail,)), flush=True)
    if not cond:
        FAILED.append(label)


def stops(fn, *args, has=""):
    try:
        got = fn(*args)
    except (ins.Stop, fm.FetchError) as exc:
        return has.lower() in str(exc).lower()
    return False if got is not None else False


def source(rel):
    with open(os.path.join(VISION, rel), encoding="utf-8") as fh:
        return fh.read()


def constant(rel, name):
    """A module-level constant, without importing numpy and the rest."""
    for node in ast.parse(source(rel)).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name:
            return eval(compile(ast.Expression(node.value), rel, "eval"), {"os": os, "BASE_DIR": ""})
    raise KeyError(name)


CAT = fm.catalogue()

# ------------------------------------------------------------------ the lists agree with the worker's code --
files = {f["to"]: f for m in CAT["models"] for f in m["files"]}
specs = constant("upscaler.py", "MODEL_SPECS")
up = {m["id"]: m["files"][0] for m in CAT["models"] if m["feature"] in ("upscale", "ultrasharp")}
check("models.json has every upscaler, under its file name", {k: "models/" + v["file"] for k, v in specs.items()} == {k: f["to"] for k, f in up.items()})
check("... with the SHA-256 upscaler.py documents", all(f["sha256"] in source("upscaler.py") for f in up.values()))
worker = source("vision_worker.py")
check("the tagger's and the names model's folders are the worker's",
      all('"%s"' % n in worker and any(("models/%s/" % n) in x for m in CAT["models"] for x in fm.result_files(m)) for n in ("wd-eva02-2026-canary", "haruka-tagger")))
rev = constant("vision_worker.py", "FLORENCE_REVISION")
check("Florence is fetched at the revision the worker asks for", any("/snapshots/%s/model.safetensors" % rev in t for t in files)
      and all(rev in f["url"] for t, f in files.items() if "Florence" in t))
genre = constant("genre.py", "MODEL_NAME")
check("the music model has the worker's file names", {"models/audio/%s.onnx" % genre, "models/audio/%s.json" % genre} <= set(files))
check("the face models are where the worker looks", 'FACE_MODEL = "buffalo_l"' in worker and any(m.get("unzip", {}).get("to") == "insightface/models/buffalo_l" for m in CAT["models"]))
check("nunif is fetched at the commit stereo_job.py wants", next(r["commit"] for r in CAT["repos"] if r["id"] == "nunif") == constant("stereo/stereo_job.py", "COMMIT_PINNED"))
prof = constant("stereo/stereo_job.py", "DEFAULT_PROFILE")
check("the depth models are the job's defaults", (prof["depth_model"], prof["picture_model"], prof["method"]) == ("Any_V2_S", "Distill_Any_L", "row_flow_v3"))
check("every model: https, a fixed revision on Hugging Face, size, hash, licence",
      all(f["url"].startswith("https://") and re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) and f["size"] > 0
          and ("huggingface.co" not in f["url"] or re.search(r"/resolve/[0-9a-f]{40}/", f["url"])) for f in files.values())
      and all(m["licence"] and m["feature"] in ins.FEATURES for m in CAT["models"]))
check("licences that say non-commercial are marked so", all(bool(re.search(r"\bNC\b|-NC-|non-commercial", m["licence"])) == bool(m.get("noncommercial")) for m in CAT["models"]))
check("every file the installer copies exists", all(os.path.isfile(os.path.join(VISION, s)) for s in ins.CODE))
own = {f[:-3] for f in os.listdir(VISION) if f.endswith(".py")}
wanted = {a.name for n in ast.walk(ast.parse(worker)) if isinstance(n, ast.Import) for a in n.names} & own
check("... and every module the worker imports is one of them", wanted <= {s[:-3] for s in ins.CODE}, wanted)
for kind in ("worker", "stereo"):
    for cuda in ("cu128", "cu126"):
        text = source("locks/%s-%s.txt" % (kind, cuda))
        pins = re.findall(r"^([\w.-]+)==(\S+)", text, re.M)
        blocks = re.split(r"\n(?=[a-z])", text.split("\n", 1)[1])
        check("locks/%s-%s: every package has hashes, torch is the %s one, no CPU onnxruntime" % (kind, cuda, cuda),
              all("--hash=sha256:" in b for b in blocks if b.strip()) and any(n == "torch" and v.endswith("+" + cuda) for n, v in pins)
              and not {"onnxruntime", "opencv-python"} & {n for n, _ in pins}, len(pins))
ignored = subprocess.run(["git", "-C", REPO, "check-ignore"] + ["vision/" + f for f in ("models.json", "locks/worker-cu128.txt", "install.sh", "installer.py")],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
check("git does not ignore any of it", not ignored.stdout.strip(), ignored.stdout)
sh = [os.path.join(d, f) for d, _, fs in os.walk(VISION) for f in fs if f.endswith((".sh", ".in", ".json", ".py", ".txt"))] + [os.path.join(FAKES, f) for f in os.listdir(FAKES)]
check("LF line ends", not [p for p in sh if b"\r" in open(p, "rb").read()])

# ------------------------------------------------------------------ what the worker says it has --
FEATS = feat.catalogue()
check("features.json: ids a manifest can carry, needs that come before, texts",
      all(re.fullmatch(r"[a-z][a-z0-9-]{0,31}", f["id"]) and set(f["needs"]) <= {g["id"] for g in FEATS[:i]} and f["name"] and f["question"]
          and isinstance(f["default"], bool) and isinstance(f["core"], bool) for i, f in enumerate(FEATS)) and len({f["id"] for f in FEATS}) == len(FEATS))
check("the installer, its self-test and features.py know the same ones", list(ins.FEATURES) == list(selftest.TESTS) == [f["id"] for f in FEATS])
P = TMP + "/have"
WHERE = {"tagger": P + "/models/wd-eva02-2026-canary", "namer": P + "/models/haruka-tagger", "faces": P + "/insightface/models/buffalo_l",
         "florence": P + "/hf/hub/models--microsoft--Florence-2-large/snapshots/" + rev, "genre": P + "/models/audio", "genre_model": genre,
         "upscale": P + "/models", "upscalers": {k: v["file"] for k, v in specs.items()}, "interp_missing": [], "stereo_missing": [], "nunif": P + "/stereo/nunif"}
for rel in [r for m in CAT["models"] for r in fm.result_files(m)] + ["stereo/nunif/iw3/utils.py"]:
    os.makedirs(os.path.dirname(P + "/" + rel), exist_ok=True)
    open(P + "/" + rel, "w").close()
have = lambda **kw: feat.report(dict(WHERE, **kw), lambda p: True)
lost = lambda r: {f for f, v in r.items() if not v["ok"]}
check("with every file models.json installs, every feature is there and nothing is missing", not lost(have()) and not [v for v in have().values() if v["missing"]], have())
wrong = []
SMALL = ("generation_config.json", "tokenizer_config.json", "vocab.json")
for m in CAT["models"]:
    for rel in fm.result_files(m):
        os.rename(P + "/" + rel, P + "/gone")
        r = have()
        want = set() if m["feature"] == "upscale" or rel.endswith(SMALL) else {m["feature"]} | ({"stereo3d-pictures"} if m["feature"] == "stereo3d" else set())
        if lost(r) != want or (not rel.endswith(SMALL) and os.path.basename(rel) not in " ".join(r[m["feature"]]["missing"])):
            wrong.append((rel, lost(r)))
        os.rename(P + "/gone", P + "/" + rel)
check("each file that is gone takes away its own feature, is named, and nothing else changes", not wrong, wrong)
os.rename(P + "/models/RealESRGAN_x2plus.pth", P + "/gone")
r = have()
check("upscaling with one model less: there, with the models it has and the one it lacks",
      r["upscale"]["ok"] and "general" not in r["upscale"]["models"] and "anime" in r["upscale"]["models"] and r["upscale"]["missing"] == ["models/RealESRGAN_x2plus.pth"], r["upscale"])
os.rename(P + "/gone", P + "/models/RealESRGAN_x2plus.pth")
r = feat.report(WHERE, lambda p: p not in ("insightface", "timm"))
check("models without their Python package do not count", lost(r) == {"faces", "captions"} and r["faces"]["missing"] == ["Python package insightface"], r)
check("no DLL: neither Smooth motion nor 3D, videos or pictures", lost(have(interp_missing=["lsfg-vk.dll"], stereo_missing=["lsfg-vk.dll"])) == {"interp", "stereo3d", "stereo3d-pictures"})
check("the names model switched off counts as not there", have(namer=None)["names"] == {"ok": False, "missing": ["switched off in vision_config.json"]})
nothing = feat.report(dict(WHERE, **{k: v.replace(P, P + "/no") for k, v in WHERE.items() if isinstance(v, str) and v.startswith(P)}))
check("the answer holds no path of the machine", len(lost(nothing)) >= 8 and P not in json.dumps(nothing) and "/hf/" not in json.dumps(nothing) and TMP not in json.dumps(nothing), nothing)

# ------------------------------------------------------------------ cards and drivers --
gpu = lambda cc, name="Card", driver="595.71.05", mb=8151: {"name": name, "driver": driver, "mb": mb, "cc": cc}
for label, caps, want in (("RTX 5060", [12.0], "cu128"), ("RTX 2060", [7.5], "cu128"), ("GTX 1080", [6.1], "cu126"), ("Titan V", [7.0], "cu126"),
                          ("GTX 1080 and RTX 3090", [6.1, 8.6], "cu126"), ("two RTX", [8.6, 12.0], "cu128")):
    check("%s gets %s" % (label, want), ins.choose_cuda([gpu(c) for c in caps]) == (want, []))
check("an RTX 50 with a GTX 10: the first one counts, with a warning", ins.choose_cuda([gpu(12.0), gpu(6.1)])[0] == "cu128" and ins.choose_cuda([gpu(12.0), gpu(6.1)])[1])
check("a driver that does not tell the generation is a warning", ins.choose_cuda([gpu(None)])[0] == "cu128" and ins.choose_cuda([gpu(None)])[1])
check("a Kepler card is refused", stops(ins.choose_cuda, [gpu(3.5)], has="too old"))
check("driver too old for the card, or for Smooth motion", ins.driver_problem("550.1", "cu128", [gpu(12.0)], []) and ins.driver_problem("550.1", "cu128", [gpu(8.6)], ["interp"])
      and not ins.driver_problem("550.1", "cu128", [gpu(8.6)], ["tags"]) and ins.driver_problem("470.2", "cu128", [gpu(8.6)], []))

# ------------------------------------------------------------------ addresses, hours, features --
check("0.0.0.0 and :: are refused", stops(ins.check_listen, "0.0.0.0", has="every network") and stops(ins.check_listen, "::", has="every network"))
# The first address of a home network, of the range VPNs use, and one on the internet.
HOME_NET, VPN, PUBLIC = (str(ipaddress.ip_address(bytes(a))) for a in ((192, 168, 0, 1), (100, 64, 0, 1), (8, 8, 8, 8)))
check("a name or a range is refused", stops(ins.check_listen, "gpu-host") and stops(ins.check_listen, "192.0.2.0/24"))
check("private and VPN addresses are not public, others are", [ins.check_listen(a)[1] for a in ("127.0.0.1", HOME_NET, VPN, PUBLIC)] == [False, False, False, True])
check("hours", ins.parse_hours("any") == [] and ins.parse_hours("22:00-06:30") == [{"start": "22:00", "end": "06:30"}] and stops(ins.parse_hours, "25:00-06:00"))
check("a feature brings what it needs, in order", ins.with_needs(["stereo3d-pictures"]) == ["interp", "stereo3d", "stereo3d-pictures"])
INFO = {"existing": None, "wsl": False}
A = lambda *a: ins.parse(["--prefix", "/x"] + list(a))
check("the default has nothing non-commercial", not [f for f in ins.choose_features(A("--yes"), INFO, CAT, False) if ins.noncommercial(f, CAT)])
check("--yes does not accept a non-commercial licence", stops(ins.choose_features, A("--yes", "--features", "faces"), INFO, CAT, False, has="--accept-noncommercial faces"))
check("... naming it does", ins.choose_features(A("--yes", "--features", "faces", "--accept-noncommercial", "faces"), INFO, CAT, False) == ["faces"])
check("accepting one is not accepting another", stops(ins.choose_features, A("--yes", "--features", "faces,genre", "--accept-noncommercial", "faces"), INFO, CAT, False, has="genre"))
check("an unknown feature is named", stops(ins.choose_features, A("--features", "tag"), INFO, CAT, False, has="tag"))
HAS = {"existing": {"settings": {"features": ["tags", "faces"]}}, "wsl": False}
check("+name adds to what is there, a plain name replaces it", ins.choose_features(A("--yes", "--features", "+interp"), HAS, CAT, False) == ["tags", "faces", "interp"]
      and ins.choose_features(A("--yes", "--features", "interp"), HAS, CAT, False) == ["interp"] and stops(ins.choose_features, A("--yes", "--features", "+genre"), HAS, CAT, False, has="genre"))
sys.path.insert(1, REPO)
import worker_features                      # the server's side: Settings > Modules shows a command for this installer


def shown_command(answer):
    row = {"id": "m", "installed": "1", "pending": None, "worker": {"needs": ["interp", "stereo3d"], "extra": []}}
    line = worker_features.add({"modules": [row]}, lambda: answer)["worker"]["command"]
    return line.startswith("bash vision/install.sh ") and A(*line.split()[2:])


adds = shown_command({"state": "ok", "data": {"features": {"interp": {"ok": False, "missing": ["lsfg-vk.dll"]}, "stereo3d": {"ok": False, "missing": []}}}})
new = shown_command({"state": "not_configured"})
check("the commands the server shows are understood: one adds, one is for a new machine and has no upscaling",
      ins.choose_features(adds, HAS, CAT, False) == ["tags", "faces", "interp", "stereo3d"] and adds.dll
      and ins.choose_features(new, INFO, CAT, False) == ["tags", "names", "captions", "interp", "stereo3d"] and new.dll)
check("no Smooth motion under WSL", stops(ins.choose_features, A("--features", "interp"), dict(INFO, wsl=True), CAT, False, has="WSL"))
check("an update keeps the features of before, accepted ones too",
      ins.choose_features(A("--yes"), {"existing": {"settings": {"features": ["faces"]}}, "wsl": False}, CAT, False) == ["faces"])
check("a public address needs a person", stops(ins.choose_listen, A("--yes", "--listen", PUBLIC), INFO, False, has="public"))

# ------------------------------------------------------------------ the unit --
os.makedirs(TMP + "/sys/etc")
with open(TMP + "/sys/etc/group", "w") as fh:
    fh.write("root:x:0:\nvideo:x:44:\nrender:x:993:\n")
ins.SYS = TMP + "/sys"
PLAN = {"prefix": "/opt/atrihord-vision", "service": "system", "user": "atrihord-vision", "port": 8410}
LD = ["/opt/atrihord-vision/.venv/lib/python3.12/site-packages/nvidia/%s/lib" % n for n in ("cublas", "cudnn")]
unit = ins.unit_text(PLAN, LD)
check("the unit: user, groups, restart always, CUDA libraries, nothing left open",
      all(x in unit for x in ("\nUser=atrihord-vision\n", "SupplementaryGroups=video render\n", "\nRestart=always\n", "LD_LIBRARY_PATH=" + ":".join(LD), "UMask=0077"))
      and not re.search(r"@\w+@|#system", unit) and "token" not in unit.lower(), unit)
mine = ins.unit_text(dict(PLAN, service="user"), [])
check("the user unit has no User=, sandbox or empty lines", not re.search(r"^(User|Protect\w+|ExecStartPre|LD_LIBRARY_PATH)=", mine, re.M) and "WantedBy=default.target" in mine)
check("a library folder from outside never reaches the unit", stops(ins.unit_text, PLAN, LD + ["/tmp/evil"]) and stops(ins.unit_text, PLAN, [LD[0] + "\nUser=root"]))
if shutil.which("systemd-analyze"):
    os.makedirs(TMP + "/verify/.venv/bin", exist_ok=True)
    shutil.copy("/bin/true", TMP + "/verify/.venv/bin/python")
    path = TMP + "/atrihord-vision.service"
    with open(path, "w") as fh:
        fh.write(ins.unit_text(dict(PLAN, prefix=TMP + "/verify", user="root"), []))
    r = subprocess.run(["systemd-analyze", "verify", path], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    said = [l for l in r.stdout.decode().splitlines() if "atrihord-vision" in l]
    check("systemd accepts it", r.returncode == 0 and not said, said)
ins.SYS = "/"

# ------------------------------------------------------------------ the 3D job finds its parts --
job = TMP + "/w/stereo/job/stereo_job.py"
for d in ("stereo/job", "stereo/nunif", "vidinterp/bin", "vidinterp/ffmpeg/bin", "other"):
    os.makedirs("%s/w/%s" % (TMP, d))
shutil.copy(os.path.join(VISION, "stereo/stereo_job.py"), job)
shutil.copy(job, TMP + "/w/other/stereo_job.py")
for f in ("vidinterp/bin/vidinterp-gpu", "vidinterp/lsfg-vk.dll", "other/v", "other/d"):
    open("%s/w/%s" % (TMP, f), "w").close()


def job_paths(path, **env):
    code = "import sys, json; sys.path.insert(0, %r); import stereo_job as j; print(json.dumps([j.ROOT, j.FFBIN, j.VIDINTERP, j.LSFG_DLL]))" % os.path.dirname(path)
    r = subprocess.run([sys.executable, "-B", "-c", code], env=dict({k: v for k, v in os.environ.items() if not k.startswith("ATRI_")}, **env), stdout=subprocess.PIPE)
    return [os.path.normpath(p) for p in json.loads(r.stdout)]


W = TMP + "/w"
parts = lambda *p: [os.path.normpath(x) for x in p]
check("installed anywhere, it uses the parts beside it", job_paths(job) == parts(W + "/stereo", W + "/vidinterp/ffmpeg/bin", W + "/vidinterp/bin/vidinterp-gpu", W + "/vidinterp/lsfg-vk.dll"))
check("... or those the worker names", job_paths(W + "/other/stereo_job.py", ATRI_STEREO_HOME=W + "/stereo", ATRI_VIDINTERP=W + "/other/v", ATRI_LSFG_DLL=W + "/other/d")
      == parts(W + "/stereo", W + "/vidinterp/ffmpeg/bin", W + "/other/v", W + "/other/d"))
os.makedirs(W + "/ffmpeg/ffmpeg-master-latest-linux64-gpl/bin")
check("an FFmpeg of its own, as older installs have, comes first", job_paths(job)[1] == parts(W + "/ffmpeg/ffmpeg-master-latest-linux64-gpl/bin")[0])
if not os.path.isdir("/opt/atrihord-vision"):
    check("a copy with nothing beside it falls back to the standard place", job_paths(W + "/other/stereo_job.py")[0] == parts("/opt/atrihord-vision/stereo")[0])

# ------------------------------------------------------------------ downloads --
STORE = {}


class Store(http.server.BaseHTTPRequestHandler):
    """The model store. A path with "cut" breaks off half way, once."""
    cut = set()

    def log_message(self, *a):
        pass

    def do_GET(self):
        data = STORE.get(self.path)
        if data is None:
            return self.send_error(404)
        start = int((re.match(r"bytes=(\d+)-", self.headers.get("Range", "")) or [0, 0])[1])
        self.send_response(206 if start else 200)
        self.send_header("Content-Length", str(len(data) - start))
        self.end_headers()
        if "cut" in self.path and self.path not in self.cut:
            self.cut.add(self.path)
            self.wfile.write(data[:len(data) // 2])
            return self.connection.close()
        STORE.setdefault("ranges", []).append((self.path, start))
        self.wfile.write(data[start:])


httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Store)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % httpd.server_port


def entry(path, data, to, **over):
    STORE[path] = data
    return dict({"url": BASE + path, "to": to, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}, **over)


quiet = lambda *_: None
DL = TMP + "/dl"
data = os.urandom(300000)
check("a download that breaks off is continued", fm.fetch(entry("/cut", data, "a/x.bin"), DL, quiet, 0) and open(DL + "/a/x.bin", "rb").read() == data
      and STORE["ranges"][-1][1] == 150000, STORE.get("ranges"))
check("a file that is there is not fetched again", not fm.fetch(entry("/cut", data, "a/x.bin"), DL, quiet, 0))
check("a wrong file is refused and leaves nothing", stops(fm.fetch, entry("/bad", data, "b.bin", sha256="0" * 64), DL, quiet, 0, has="not the expected") and not [f for f in os.listdir(DL) if f.startswith("b")])
check("more bytes than expected: refused", stops(fm.fetch, entry("/big", data, "c.bin", size=1000), DL, quiet, 0, has="more than"))
check("a file that is gone is said so at once", stops(fm.fetch, {"url": BASE + "/none", "to": "d", "size": 1, "sha256": ""}, DL, quiet, 0, has="not there any more"))
check("no path leaves the folder", stops(fm.inside, DL, "../x") and stops(fm.inside, DL, "/etc/passwd"))
z = io.BytesIO()
with zipfile.ZipFile(z, "w") as zf:
    zf.writestr("det_10g.onnx", "1"); zf.writestr("../../w600k_r50.onnx", "2")
FACES = {"name": "faces", "licence": "x", "done": ["m/f/det_10g.onnx", "m/f/w600k_r50.onnx"], "unzip": {"file": "m/f.zip", "to": "m/f"}, "files": [entry("/f.zip", z.getvalue(), "m/f.zip")]}
check("an archive is unpacked flat and removed", fm.fetch_model(FACES, DL, quiet) and sorted(os.listdir(DL + "/m")) == ["f"] and sorted(os.listdir(DL + "/m/f")) == ["det_10g.onnx", "w600k_r50.onnx"])

# ------------------------------------------------------------------ whole installs --
if os.name == "nt" or not shutil.which("bash"):
    print("SKIP whole installs: they need Linux (WSL will do)")
    shutil.rmtree(TMP, ignore_errors=True)
    print("ALL PASS (without the whole installs)" if not FAILED else "%d FAILED" % len(FAILED))
    sys.exit(bool(FAILED))


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# A copy of vision/ whose model list points at the local store and whose vidinterp build is a stub.
SRC = TMP + "/src/vision"
shutil.copytree(VISION, SRC, ignore=shutil.ignore_patterns("__pycache__"))
cat = json.loads(json.dumps(CAT))
for m in cat["models"]:
    for i, f in enumerate(m["files"]):
        body = z.getvalue() if f["to"].endswith(".zip") else ("%s %d" % (m["id"], i)).encode() * 50
        f.update(entry("/%s/%d" % (m["id"], i), body, f["to"]))
with open(SRC + "/models.json", "w") as fh:
    json.dump(cat, fh)
with open(SRC + "/vidinterp/install.sh", "w") as fh:
    fh.write('echo "vidinterp $*" >> "$FAKE/calls"; mkdir -p "$2/bin" "$2/ffmpeg/bin"; echo new > "$2/bin/vidinterp-gpu"\n'
             'printf \'#!/bin/bash\\necho clip > "${@: -1}"\\n\' > "$2/ffmpeg/bin/ffmpeg"; chmod +x "$2/ffmpeg/bin/ffmpeg"\n'
             '[ "$4" = --dll ] && cp "$5" "$2/lsfg-vk.dll"; exit 0\n')
with open(TMP + "/lossless one.dll", "w") as fh:
    fh.write("dll")
# i.PYTHON_NAMES: only the stand-in python3. A real python3.12 with its venv module (the machine this runs on may
# have one) would be picked instead, and its real pip would download the real packages.
START = "import sys; sys.path.insert(0, %r); import installer as i; i.SYS = %r; i.ENV_GB = {'worker': 0, 'stereo': 0}\n" \
        "i.PYTHON_NAMES = ['python3']\n" \
        "try: sys.exit(i.main(sys.argv[1:]))\nexcept (i.Stop, i.fetch_models.FetchError) as e: sys.exit('error: %%s' %% e)"
# The full-screen installer on the stand-in terminal (console_ui.Scripted). argv: the script as JSON, where the screens
# it saw go, then the installer's options. In the script a list is keys for a screen, a string is typed to the command.
SCREENS = """import sys, json
sys.path.insert(0, %r)
import installer as i, worker_wizard as w, console_ui as ui
i.SYS = %r
i.ENV_GB = {'worker': 0, 'stereo': 0}
i.PYTHON_NAMES = ['python3']
term = ui.Scripted(json.loads(sys.argv[1]), cols=120, rows=60, patience=150)
try:
    wizard = w.Wizard(i, i.parse(sys.argv[3:]), term)
    wizard.base = [sys.executable, '-B', '-c', %r]
    code = wizard.go()
except (i.Stop, i.fetch_models.FetchError) as e:
    print('error: %%s' %% e)
    code = 1
finally:
    with open(sys.argv[2], 'w') as fh:
        json.dump([[text, rows] for text, rows in term.seen], fh)
sys.exit(code)
"""


class Machine:
    """One pretend computer: its programs, its /etc, its install folder."""

    def __init__(self, name, gpus="NVIDIA GeForce RTX 5060, 595.71.05, 8151, 12.0\n", libs="libvulkan.so.1 libEGL.so.1 libnvidia-encode.so.1 libnvcuvid.so.1", wsl=False):
        self.dir = "%s/%s" % (TMP, name)
        self.prefix = self.dir + "/opt/worker"
        self.port = port()
        for d in ("bin", "sys/etc", "sys/proc", "sys/run/systemd/system", "opt", "home"):
            os.makedirs("%s/%s" % (self.dir, d))
        for n in ("sudo", "nvidia-smi", "apt-get", "dpkg-query", "ldconfig", "ip", "useradd", "id", "install", "git", "systemctl", "loginctl", "python3", "g++", "curl"):
            os.symlink(FAKES + "/bin.sh", "%s/bin/%s" % (self.dir, n))
        self.put("gpus", gpus); self.put("libs", libs); self.put("dpkg", "libnvidia-compute-595-server\n")
        self.put("sys/etc/os-release", 'PRETTY_NAME="Ubuntu 24.04 LTS"\n'); self.put("sys/etc/group", "video:x:44:\n")
        self.put("sys/proc/version", "Linux 6.8 microsoft-standard-WSL2" if wsl else "Linux 6.8")

    def put(self, rel, text):
        os.makedirs(os.path.dirname("%s/%s" % (self.dir, rel)), exist_ok=True)
        with open("%s/%s" % (self.dir, rel), "w") as fh:
            fh.write(text)

    def get(self, rel):
        try:
            with open("%s/%s" % (self.dir, rel)) as fh:
                return fh.read()
        except OSError:
            return ""

    def run(self, *args, port=True):
        env = {"PATH": self.dir + "/bin:/usr/sbin:/usr/bin:/sbin:/bin", "HOME": self.dir + "/home", "FAKE": self.dir, "FAKES": FAKES,
               "REAL_PYTHON": os.path.realpath(sys.executable), "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8"}
        r = subprocess.run([sys.executable, "-B", "-c", START % (SRC, self.dir + "/sys"), "--prefix", self.prefix] + (["--port", str(self.port)] if port else []) + list(args),
                           env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, timeout=120)
        self.text = r.stdout.decode()
        return r.returncode

    def screens(self, script, *args):
        """The full-screen installer, on the stand-in terminal: script is [[text on the screen, keys], ...].
        -> the exit code. self.text is what it printed once the screens were gone, self.seen the screens the
        script waited for, as text."""
        env = {"PATH": self.dir + "/bin:/usr/sbin:/usr/bin:/sbin:/bin", "HOME": self.dir + "/home", "FAKE": self.dir, "FAKES": FAKES,
               "REAL_PYTHON": os.path.realpath(sys.executable), "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8"}
        start = START % (SRC, self.dir + "/sys")
        r = subprocess.run([sys.executable, "-B", "-c", SCREENS % (SRC, self.dir + "/sys", start), json.dumps(script), self.dir + "/seen.json",
                            "--prefix", self.prefix, "--port", str(self.port)] + list(args),
                           env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=200)
        self.text = r.stdout.decode()
        self.seen = ["\n".join(rows) for _, rows in json.loads(self.get("seen.json") or "[]")]
        return r.returncode

    def typed(self, steps, *args, term="xterm-256color"):
        """The installer in a real terminal, 100 x 30: steps is [(text to wait for, bytes to type)]. self.text is
        everything it wrote, escape codes and all."""
        import fcntl, pty, select, struct, termios, time
        pid, fd = pty.fork()
        if not pid:
            os.environ.update(PATH=self.dir + "/bin:/usr/sbin:/usr/bin:/sbin:/bin", HOME=self.dir + "/home", FAKE=self.dir, FAKES=FAKES,
                              REAL_PYTHON=os.path.realpath(sys.executable), PYTHONDONTWRITEBYTECODE="1", LANG="C.UTF-8", TERM=term)
            cmd = [sys.executable, "-B", "-c", "import time; time.sleep(0.3)\n" + START % (SRC, self.dir + "/sys"),
                   "--prefix", self.prefix, "--port", str(self.port)] + list(args)
            os.execv(cmd[0], cmd)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
        self.text, steps, until = "", list(steps), time.time() + 60
        while time.time() < until:
            if select.select([fd], [], [], 0.2)[0]:
                try:
                    got = os.read(fd, 65536)
                except OSError:
                    break
                if not got:
                    break
                self.text += got.decode("utf-8", "replace")
            if steps and steps[0][0] in self.text:
                os.write(fd, steps.pop(0)[1])
        else:
            os.kill(pid, 9)                                             # it still waits for something nobody types
            self.text += "\n(stopped by the check: it did not end)"
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])

    def talk(self, answers, *args):
        """The same at a terminal, asked line by line: each [question] gets the first answer whose text it holds,
        else Enter."""
        import pty
        pid, fd = pty.fork()
        if not pid:
            os.environ.update(PATH=self.dir + "/bin:/usr/sbin:/usr/bin:/sbin:/bin", HOME=self.dir + "/home", FAKE=self.dir, FAKES=FAKES,
                              REAL_PYTHON=os.path.realpath(sys.executable), PYTHONDONTWRITEBYTECODE="1", LANG="C.UTF-8")
            out = os.open(self.dir + "/tee", os.O_WRONLY | os.O_CREAT, 0o600) if "tee" in answers else None
            cmd = [sys.executable, "-B", "-c", START % (SRC, self.dir + "/sys"), "--prefix", self.prefix, "--port", str(self.port), "--plain"] + list(args)
            if out is not None:                             # as with `install.sh --show-token | tee log`
                os.dup2(out, 1)
            os.execv(cmd[0], cmd)
        self.text, at = "", 0
        while True:
            try:
                got = os.read(fd, 65536).decode("utf-8", "replace")
            except OSError:
                break
            if not got:
                break
            self.text += got
            if self.text.endswith("] "):
                asked = self.text[at:].rsplit("\n", 1)[-1]
                os.write(fd, (next((v for k, v in answers.items() if k in asked), "") + "\n").encode())
                at = len(self.text)
        self.text = self.text.replace("\r\n", "\n")
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])

    def config(self):
        return json.loads(self.get("opt/worker/vision_config.json") or "{}")

    def tree(self):
        got = {}
        for d, _, fs in os.walk(self.dir + "/opt"):
            for f in fs:
                p = os.path.join(d, f)
                if not os.path.islink(p):
                    with open(p, "rb") as fh:
                        got[os.path.relpath(p, self.dir)] = fh.read()
        return got

    def off(self):
        pid = self.get("pid").strip()
        if pid:
            subprocess.run(["kill", pid], stderr=subprocess.DEVNULL)


machines = []


def machine(*a, **kw):
    machines.append(Machine(*a, **kw))
    return machines[-1]


try:
    # --- only looking
    m = machine("dry", libs="")
    rc = m.run("--dry-run", "--features", "interp,tags", "--listen", "192.0.2.20")
    calls = m.get("calls")
    check("a dry run shows the plan and changes nothing", rc == 0 and "nothing was changed" in m.text and not os.listdir(m.dir + "/opt")
          and not re.search(r"^(sudo|apt-get|useradd|install|pip|venv|git)", calls, re.M), m.text + calls)
    check("... with every root command, the driver's own video libraries, and the missing DLL",
          "--no-remove" in m.text and "libnvidia-encode-595-server" in m.text and "useradd" in m.text and "lsfg-vk.dll" in m.text and "oken  " not in m.text, m.text)
    rc = m.run("--dry-run", "--features", "+interp")
    check("--features +interp on a new machine: the usual ones too, and the plan tells them apart",
          rc == 0 and "asked for: interp; not asked for, the usual choice: tags, names, captions, upscale\n" in m.text, m.text)
    m = machine("nodriver", gpus="")
    check("no driver: says so, and stops", m.run("--yes") == 1 and "never installs drivers" in m.text and not os.listdir(m.dir + "/opt"), m.text)
    m = machine("noask")
    check("no terminal and no --yes: only the plan", m.run() == 1 and "--yes" in m.text and "sudo" not in m.get("calls"), m.text)
    check("--no-apt names what is missing and stops", m.run("--yes", "--no-apt") == 1 and "missing here" in m.text and "python3.12-venv" in m.text and "sudo" not in m.get("calls"), m.text)
    m.put("no-sudo", "")
    check("sudo refused: stops before anything", m.run("--yes") == 1 and not os.listdir(m.dir + "/opt"), m.text)
    m = machine("foreign")
    m.put("opt/worker/photos/a.jpg", "x")
    check("a folder with something else in it is left alone", m.run("--yes") == 1 and "something else" in m.text and len(m.tree()) == 1, m.text)

    # --- a new install, everything
    m = machine("full")
    every = [f for f in ins.FEATURES if ins.noncommercial(f, CAT)]
    rc = m.run("--yes", "--features", "all", "--accept-noncommercial", ",".join(every), "--listen", "127.0.0.1", "--hours", "01:00-05:00", "--dll", TMP + "/lossless one.dll")
    cfg = m.config()
    check("a full install succeeds", rc == 0 and "== Done" in m.text, m.text)
    check("every feature was really tried", all(re.search(r"^  %s +ok" % re.escape(f), m.text, re.M) for f in ins.FEATURES), m.text)
    check("every model is there and the sources of the export are gone", all(fm.installed(m.prefix, x) for x in cat["models"]) and not os.path.exists(m.prefix + "/models/.source/wd-eva02-2026-canary"))
    check("the DLL arrived, although its name has a space", m.get("opt/worker/vidinterp/lsfg-vk.dll") == "dll")
    check("the settings: address, hours, a long token, mode 0600", cfg["host"] == "127.0.0.1" and cfg["windows"] == [{"start": "01:00", "end": "05:00"}]
          and len(cfg["token"]) >= 40 and os.stat(m.prefix + "/vision_config.json").st_mode & 0o777 == 0o600, cfg)
    others = "".join(v.decode("utf-8", "replace") for k, v in m.tree().items() if not k.endswith("vision_config.json"))
    check("the token is in no output, command line or other file", cfg["token"] not in m.text + m.get("calls") + others and "--show-token" in m.text)
    unit = m.get("etc/systemd/system/atrihord-vision.service")
    check("the service: installed, enabled, restarted, with the CUDA folders by the link", "/.venv/lib/python3.12/site-packages/nvidia/cublas/lib" in unit
          and re.search(r"systemctl enable .*\n.*\n?.*systemctl restart", m.get("calls")), unit + m.get("calls"))
    check("pip takes only hashed, ready packages, without dependencies of its own", all(x in m.get("calls") for x in ("--require-hashes", "--no-deps", "whl/cu128", "worker-cu128.txt", "stereo-cu128.txt")))
    check("the build runs as the worker's user, never as root", all("-u atrihord-vision" in l for l in m.get("calls").splitlines() if l.startswith("sudo") and "installer.py" in l) and "installer.py" in m.get("calls"))
    check("nunif and its depth code are at their commits", m.get("opt/worker/stereo/nunif/COMMIT_PINNED").strip() == cat["repos"][0]["commit"]
          and os.path.isfile(m.prefix + "/" + cat["repos"][1]["to"] + "/COMMIT_PINNED"))

    # --- again
    m.put("calls", ""); m.put("worker_calls", "")
    rc = m.run("--yes", port=False)
    check("a second run: nothing fetched or built, same settings and token", rc == 0 and m.config() == cfg and not re.search(r"^(pip|venv|vidinterp|git .*fetch|apt-get|useradd)", m.get("calls"), re.M), m.text + m.get("calls"))
    talk = [l for l in m.get("worker_calls").splitlines() if l.startswith("%d " % m.port)]
    check("the running worker was paused for the self-test and let go again", '%d POST /v1/pause {"paused": true}' % m.port in talk and '%d POST /v1/pause {"paused": false}' % m.port in talk, talk)

    # --- an update that fails its self-test
    with open(SRC + "/grain.py", "a") as fh:
        fh.write("# newer\n")
    before = m.tree()
    m.put("broken", "tags"); m.put("calls", ""); m.put("worker_calls", "")
    rc = m.run("--yes", port=False)
    now = m.tree()
    same = {k: v for k, v in before.items() if "/.install/" not in k}
    check("a failed self-test on an update switches nothing and restarts nothing", rc == 1 and "nothing was switched" in m.text and "restart" not in m.get("calls")
          and same == {k: v for k, v in now.items() if "/.install/" not in k}, m.text)
    check("... and the running worker is not left paused", '"paused": false' in m.get("worker_calls"))
    m.put("broken", "genre-unreported")
    check("a feature that works but that the worker reports as missing is said, and holds nothing up",
          m.run("--yes", "--features", "+stereo3d", port=False) == 0 and re.search(r"genre +ok, but the worker reports it as missing", m.text)
          and "asked for: interp, stereo3d; not asked for, here already: tags" in m.text, m.text)
    m.run("--rollback", port=False)
    os.remove(m.dir + "/broken")
    check("the same update without the fault goes in", m.run("--yes", port=False) == 0 and "# newer" in m.get("opt/worker/grain.py"), m.text)
    check("--rollback brings the old code back, and keeps the settings", m.run("--rollback", port=False) == 0 and "# newer" not in m.get("opt/worker/grain.py") and m.config() == cfg, m.text)

    # --- things that go wrong the first time
    m = machine("faults")
    m.put("pip-fails", "")
    check("pip fails: stops, no service", m.run("--yes", "--features", "tags") == 1 and not m.get("etc/systemd/system/atrihord-vision.service"), m.text)
    os.remove(m.dir + "/pip-fails")
    check("... and the next run goes on with it, asking for the same", m.run("--dry-run") == 0 and "going on with" in m.text and re.search(r"Features +tags\n", m.text) and "at any time" in m.text, m.text)
    m.put("broken", "does-not-start")
    check("a worker that does not start: shown with its log, no service", m.run("--yes", "--features", "tags") == 1 and "no module named flask" in m.text and not m.get("etc/systemd/system/atrihord-vision.service"), m.text)
    m.put("broken", "caption")
    check("one broken feature on a new install: installed, said, exit code 3", m.run("--yes", "--features", "tags,captions") == 3 and m.config()["windows"] == [] and "FAILED - the caption model does not load" in m.text and "not everything works" in m.text, m.text)
    m.put("broken", "no-auth")
    check("a worker that answers without the token is never accepted", m.run("--yes") == 1 and "it answers without the token" in m.text and "nothing was switched" in m.text, m.text)
    m = machine("nodll")
    check("Smooth motion without the DLL: installed, and said that it waits", m.run("--yes", "--features", "interp") == 3 and "waits for lsfg-vk.dll" in m.text, m.text)
    check("... an update is not held up by it", m.run("--yes", port=False) == 3 and "nothing was switched" not in m.text, m.text)
    check("... and --dll completes it", m.run("--yes", "--dll", TMP + "/lossless one.dll", port=False) == 0, m.text)

    # --- at a terminal
    m = machine("asked")
    rc = m.talk({"Go ahead": "n"})
    check("asked, and told no: nothing was changed", rc == 1 and "Nothing was changed" in m.text and "sudo" not in m.get("calls"), m.text)
    rc = m.talk({"Music styles": "y", "Faces": "y", "non-commercial": "y", "On this same machine": "n", "address in your network": "127.0.0.1", "hours like": "23:00-07:00"})
    cfg = m.config()
    check("asked and answered: the ticked defaults and the two extra ones, with their licences accepted",
          rc == 0 and re.search(r"Features +tags, names, captions, faces, genre, upscale\n", m.text) and m.text.count("NON-COMMERCIAL") == 2, m.text)
    check("... this machine's own address is suggested, not the container bridge's", "[192.0.2.20]" in m.text and "198.51.100" not in m.text, m.text)
    check("... the hours are kept, and the token is shown once", cfg["windows"] == [{"start": "23:00", "end": "07:00"}] and m.text.count(cfg["token"]) == 1, m.text)
    rc = m.talk({"tee": ""}, "--show-token")
    check("--show-token writes it to the terminal and not into a pipe or file", rc == 0 and cfg["token"] in m.text and "Address" in m.get("tee") and cfg["token"] not in m.get("tee"), m.text + m.get("tee"))
    m = machine("declined")
    rc = m.talk({"Faces": "y", "non-commercial": "n", "Go ahead": "n"})
    check("a licence that is declined leaves the feature out", "left out: Faces" in m.text and re.search(r"Features +tags, names, captions, upscale\n", m.text), m.text)

    # --- at a terminal, on the full screen (worker_wizard.py)
    NO_CALLS = r"^(sudo|apt-get|useradd|install|pip|venv|git)"
    QUIT = ["right", "right", "enter"]                                  # the plan's third button
    m = machine("screen")
    rc = m.screens([["a new install", ["enter"]], ["What should this machine do", ["enter"]], ["Where does the AtriHord server run", ["enter"]],
                    ["When may it work", ["enter"]], ["Nothing is changed before", QUIT]])
    plan = m.seen[-1] if m.seen else ""
    check("full screen: the machine, the questions and the plan are shown; leaving at the plan changes nothing",
          rc == 1 and "Nothing was changed" in m.text and not os.listdir(m.dir + "/opt") and not re.search(NO_CALLS, m.get("calls"), re.M)
          and "NVIDIA GeForce RTX 5060, 8151 MB, driver 595.71.05" in m.seen[0], m.text + m.get("calls"))
    check("... the plan is the installer's own, with every root command",
          re.search(r"Features +tags, names, captions, upscale\n", plan) and "sudo useradd --system" in plan and "Listens on   127.0.0.1" in plan
          and "at any time" in plan and "sudo asks for your password on the next screen" in plan, plan)
    rc = m.screens([["a new install", ["enter"]],
                    ["What should this machine do", ["down", "down", "down", "space", "enter"]],          # Faces as well
                    ["A licence to accept", ["right", "enter"]],
                    ["Where does the AtriHord server run", ["down", "enter"]],
                    ["This machine's address", ["ctrl-u"] + list("127.0.0.1") + ["enter"]],
                    ["When may it work", ["down", "enter"]],
                    ["From when to when", ["ctrl-u"] + list("23:00-07:00") + ["enter"]],
                    ["Nothing is changed before", ["enter"]],
                    ["Finished.", "\r"]])
    cfg, settings = m.config(), json.loads(m.get("opt/worker/.install/settings.json") or "{}")
    check("full screen: a whole install, with what was ticked and typed", rc == 0 and settings.get("features") == ["tags", "names", "captions", "faces", "upscale"]
          and cfg.get("windows") == [{"start": "23:00", "end": "07:00"}] and cfg.get("host") == "127.0.0.1", m.text + "\n".join(m.seen[-1:]))
    check("... the licence was shown and accepted, and this machine's address suggested",
          "InsightFace buffalo_l is for NON-COMMERCIAL use only" in m.seen[2] and "> 192.0.2.20" in m.seen[4] and "198.51.100" not in m.seen[4], m.seen[2:5])
    check("... the plan listed the feature, the address, the hours and the root commands",
          re.search(r"Features +tags, names, captions, faces, upscale\n", m.seen[7]) and "Library work 23:00-07:00" in m.seen[7] and "sudo useradd" in m.seen[7], m.seen[7])
    check("... the steps ticked off in the pane, and it ended there", "ok  Done" in m.seen[8] and "Finished." in m.seen[8], m.seen[8])
    check("... the address and the token are printed once the screens are gone, as plain text",
          m.text.startswith("== Done") and "Address  http://127.0.0.1:%d" % m.port in m.text and m.text.count(cfg["token"]) == 1 and "\x1b" not in m.text, m.text)
    rc = m.screens([["an update of what is there", ["enter"]], ["What should this machine do", ["enter"]],
                    ["Nothing is changed before", ["enter"]], ["Finished.", "\r"]])
    check("full screen: an update asks neither for the address, the hours nor the licence again",
          rc == 0 and len(m.seen) == 4 and "[x] Faces" in m.seen[1] and m.config()["token"] == cfg["token"], m.text)
    m = machine("screen-declined")
    rc = m.screens([["a new install", ["enter"]], ["What should this machine do", ["down", "down", "down", "space", "enter"]],
                    ["A licence to accept", ["enter"]], ["Where does the AtriHord server run", ["enter"]], ["When may it work", ["enter"]],
                    ["Nothing is changed before", QUIT]])
    check("full screen: a licence that is not accepted leaves the feature out, and the plan says so",
          rc == 1 and re.search(r"Features +tags, names, captions, upscale\n", m.seen[-1]) and "Left out, because the licence was not accepted: Faces" in m.seen[-1], m.seen[-1:])
    m = machine("screen-given")
    rc = m.screens([["a new install", ["enter"]], ["Where does the AtriHord server run", ["enter"]], ["When may it work", ["enter"]],
                    ["Nothing is changed before", QUIT]], "--features", "tags")
    check("full screen: what an option already says is not asked", rc == 1 and len(m.seen) == 4 and re.search(r"Features +tags\n", m.seen[-1]), m.seen[-1:])
    m = machine("screen-needs")
    rc = m.screens([["a new install", ["enter"]], ["What should this machine do", ["end", "space"]], ["Ticked as well, because it is needed: Smooth motion, 2D to 3D", ["up", "up", "space"]],
                    ["Unticked as well, because it needs this: 2D to 3D, 2D to 3D for pictures", ["q"]], ["Leave the installer?", ["l"]]])
    check("full screen: a feature takes what it needs with it, and what needs it goes with it", rc == 1 and len(m.seen) == 5, m.text)
    m = machine("screen-wsl", wsl=True)
    rc = m.screens([["a new install", ["enter"]], ["What should this machine do", ["end", "space"]], ["Does not work under WSL", ["q"]], ["Leave the installer?", ["l"]]])
    check("full screen: under WSL Smooth motion and 2D to 3D cannot be ticked", rc == 1 and "(WSL)" in m.seen[0] and "[-] 2D to 3D for pictures" in m.seen[2], m.seen[2:3])
    m = machine("screen-olddriver", gpus="NVIDIA GeForce RTX 3060, 540.10, 12288, 8.6\n")
    rc = m.screens([["a new install", ["enter"]], ["What should this machine do", ["down"] * 7 + ["space", "enter"]], ["Where is lsfg-vk.dll", ["enter"]],
                    ["Where does the AtriHord server run", ["enter"]], ["When may it work", ["enter"]],
                    ["This cannot be installed as chosen", ["enter"]], ["When may it work", ["q"]], ["Leave the installer?", ["l"]]])
    check("full screen: what the installer refuses is shown in its words, with the way back",
          rc == 1 and "driver 540.10 is too old, this needs 570 or newer" in m.seen[5] and "Without it Smooth motion is installed but does not work" in m.seen[2], m.seen[5:6])
    m = machine("screen-nodriver", gpus="")
    check("full screen: no driver stops before any screen", m.screens([]) == 1 and "never installs drivers" in m.text and m.seen == [], m.text)
    m = machine("typed")
    rc = m.typed([("a new install", b"q"), ("Leave the installer?", b"l")])
    check("a terminal gets the full screen, and gets itself back", rc == 1 and "\x1b[?1049h" in m.text and "Nothing was changed." in m.text.split("\x1b[?1049l")[-1], m.text[-300:])
    ONLY_GO = ("--features", "tags", "--listen", "127.0.0.1", "--hours", "any")
    rc = m.typed([("Go ahead?", b"n\n")], *ONLY_GO, term="dumb")
    check("... one that cannot place text is asked line by line", rc == 1 and "\x1b[" not in m.text and "Nothing was changed" in m.text, m.text[-300:])
    rc = m.typed([("Go ahead?", b"n\n")], "--plain", *ONLY_GO)
    check("... and so is --plain", rc == 1 and "\x1b[" not in m.text and "Nothing was changed" in m.text, m.text[-300:])
    rc = m.typed([("Listen there all the same?", b"n\n")], "--features", "tags", "--listen", PUBLIC)
    check("... and a public address, which has a question the screens do not ask", rc == 1 and "\x1b[?1049h" not in m.text and "PUBLIC address" in m.text, m.text[-300:])

    m = machine("screen-nodll")
    rc = m.screens([["a new install", ["enter"]], ["What should this machine do", ["down"] * 7 + ["space", "enter"]], ["Where is lsfg-vk.dll", ["enter"]],
                    ["Where does the AtriHord server run", ["enter"]], ["When may it work", ["enter"]], ["Nothing is changed before", ["enter"]],
                    ["Installed, but not everything works yet", "\r"]])
    check("full screen: installed with a feature that waits is not called an error, and the address and token still follow",
          rc == 3 and "error" not in m.seen[-1] and "waits for lsfg-vk.dll" in m.seen[-1] and m.text.count(m.config()["token"]) == 1, m.text + "\n".join(m.seen[-1:]))

    # --- an install made by hand, like the owner's: user unit, own .venv, own settings
    m = machine("byhand")
    own_cfg = {"token": "the-old-token", "windows": [{"start": "02:30", "end": "08:00"}], "reserve_mb": 1100, "florence_batch": 2}
    m.put("opt/worker/vision_config.json", json.dumps(own_cfg))
    m.put("opt/worker/vision_worker.py", "# old\n")
    m.put("opt/worker/models/wd-eva02-2026-canary/model.onnx", "mine"); m.put("opt/worker/models/wd-eva02-2026-canary/selected_tags.csv", "mine")
    m.put("opt/worker/vidinterp/bin/vidinterp-gpu", "mine"); m.put("opt/worker/vidinterp/lsfg-vk.dll", "mine")
    m.put("opt/worker/vidinterp/ffmpeg/bin/ffmpeg", '#!/bin/bash\necho clip > "${@: -1}"\n'); os.chmod(m.prefix + "/vidinterp/ffmpeg/bin/ffmpeg", 0o755)
    os.makedirs(m.prefix + "/.venv/bin"); os.symlink(FAKES + "/venv_python.sh", m.prefix + "/.venv/bin/python")
    text = "[Service]\nExecStart=%s/.venv/bin/python %s/vision_worker.py\nEnvironment=MEDIA_VISION_PORT=%d\nEnvironment=MEDIA_VISION_CONFIG=%s/vision_config.json\n" % (m.prefix, m.prefix, m.port, m.prefix)
    m.put("user-units/atri-vision.service", text)
    for turn in ("the first run", "a second run"):
        m.put("calls", "")
        rc = m.run("--yes", port=False)
        calls = m.get("calls")
        check("an install by hand, %s: only the code is new" % turn, rc == 0 and "import gpus" in m.get("opt/worker/vision_worker.py") and m.config() == own_cfg
              and m.get("opt/worker/vidinterp/bin/vidinterp-gpu") == "mine" and not os.path.islink(m.prefix + "/.venv")
              and not re.search(r"^(sudo|pip|venv|vidinterp|apt-get)", calls, re.M), m.text + calls)
        check("... its own user unit is restarted, not replaced", "systemctl --user restart atri-vision.service" in calls and m.get("user-units/atri-vision.service") == text
              and not os.path.exists(m.dir + "/etc") and not os.path.exists(os.path.join(m.dir, "home", ".config")), calls)
    check("... --rollback works there too", m.run("--rollback", port=False) == 0 and "import gpus" in m.get("opt/worker/vision_worker.py"), m.text)
finally:
    for m in machines:
        m.off()
    httpd.shutdown()
    shutil.rmtree(TMP, ignore_errors=True)

print("ALL PASS" if not FAILED else "%d FAILED: %s" % (len(FAILED), "; ".join(FAILED)))
sys.exit(bool(FAILED))
