"""The installer's last check: the new worker, started on a port of its own, does one real job per feature.

/v1/features only looks whether the files are there, and a package that does not fit shows only when a model
is loaded. Nothing here touches the running worker or its settings; the caller
pauses it (installer.QuietCard), because the two would not fit on one card. Standard library only.
"""
import glob
import json
import math
import os
import secrets
import shutil
import struct
import subprocess
import time
import urllib.error
import urllib.request
import zlib

HOST, PORT = "127.0.0.1", 8499
KEY = "5e1f7e57" * 4                     # hex, as the worker wants its keys
SLOW = 900                               # seconds: loading a model for the first time, a 3D job


def png(width=640, height=448):
    """A small colour picture, without Pillow."""
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            inside = (x - width // 2) ** 2 + (y - height // 2) ** 2 < (height // 3) ** 2
            rows += bytes((230, 90, 40) if inside else (x * 255 // width, y * 255 // height, 150))
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))


def tone(seconds=6, rate=16000):
    return b"".join(struct.pack("<h", int(9000 * math.sin(2 * math.pi * 440 * (1 + (i // rate) % 3) * i / rate)))
                    for i in range(seconds * rate))


def form(fields, files):
    """multipart/form-data: (body, content type)."""
    edge, body = "----" + secrets.token_hex(12), b""
    for name, value in fields.items():
        body += ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (edge, name, value)).encode()
    for name, filename, data in files:
        body += ('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\nContent-Type: application/octet-stream'
                 "\r\n\r\n" % (edge, name, filename)).encode() + data + b"\r\n"
    return body + ("--%s--\r\n" % edge).encode(), "multipart/form-data; boundary=" + edge


class Failed(Exception):
    pass


class SwitchedOff(Exception):
    pass


class Incomplete(Exception):
    """Installed, but a part only the person can supply is not there yet."""


class Worker:
    """The new worker as a process, with settings of its own in <prefix>/.install/selftest."""

    def __init__(self, plan, source, env_dir, stereo_env, port=PORT):
        self.prefix, self.source, self.port = plan["prefix"], source, port
        self.home = plan["prefix"] + "/.install/selftest"
        self.token = secrets.token_urlsafe(24)
        shutil.rmtree(self.home, ignore_errors=True)
        os.makedirs(self.home)
        config = {}
        try:                                 # the person's own tagger, folders, limits
            with open(self.prefix + "/vision_config.json", encoding="utf-8") as fh:
                config = json.load(fh)
        except (OSError, ValueError):
            pass
        for name, rel in (("tagger", "models/wd-eva02-2026-canary"), ("namer", "models/haruka-tagger")):
            block = config.get(name)
            if block is not False:
                block = dict(block or {})
                block["dir"] = os.path.join(self.prefix, block.get("dir") or rel)
                config[name] = block
        for key, rel in (("upscale_model_dir", "models"), ("genre_model_dir", "models/audio"), ("interp_home", "vidinterp"),
                         ("stereo_home", "stereo")):
            config[key] = os.path.join(self.prefix, config.get(key) or rel)
        config.update(token=self.token, host=HOST, windows=[], stereo_windows=[], interp_cache_dir=self.home + "/interp",
                      stereo_work_dir=self.home + "/stereo", stereo_min_free_gb=3, stereo_abort_free_gb=1, stereo_idle_s=0,
                      stereo_interp_idle_s=0, reserve_mb=min(512, int(config.get("reserve_mb") or 512)))
        config.setdefault("stereo_python", stereo_env + "/bin/python")
        config["stereo_driver"] = source + "/stereo/stereo_job.py"
        with os.fdopen(os.open(self.home + "/vision_config.json", os.O_WRONLY | os.O_CREAT, 0o600), "w") as fh:
            json.dump(config, fh)
        if os.path.isfile(self.prefix + "/gpu_policy.json"):       # a GPU switched off in Settings stays off
            shutil.copyfile(self.prefix + "/gpu_policy.json", self.home + "/gpu_policy.json")
        env = dict(os.environ, MEDIA_VISION_CONFIG=self.home + "/vision_config.json", MEDIA_VISION_PORT=str(port),
                   HF_HOME=self.prefix + "/hf", INSIGHTFACE_HOME=self.prefix + "/insightface", PYTHONDONTWRITEBYTECODE="1",
                   LD_LIBRARY_PATH=":".join(sorted(glob.glob(env_dir + "/lib/python3*/site-packages/nvidia/*/lib"))))
        env.pop("MEDIA_VISION_HOST", None)
        if plan["envs"].get("worker"):       # an install that is kept may still load its models by name
            env["HF_HUB_OFFLINE"] = "1"
        self.log = open(self.home + "/worker.log", "wb")
        self.proc = subprocess.Popen([env_dir + "/bin/python", "-u", source + "/vision_worker.py"], env=env, cwd=self.home,
                                     stdout=self.log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)

    def ask(self, path, data=None, kind="application/json", method=None, token=None, timeout=SLOW):
        """(status, body bytes)."""
        headers = {"Authorization": "Bearer " + (self.token if token is None else token), "Content-Type": kind}
        req = urllib.request.Request("http://%s:%d%s" % (HOST, self.port, path), data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
        except OSError as exc:
            return 0, str(exc).encode()

    def good(self, *args, **kw):
        code, body = self.ask(*args, **kw)
        if code in (200, 201):
            return body
        try:
            answer = json.loads(body)
        except ValueError:
            answer = {}
        if answer.get("gpu") in ("off", "task_off"):
            raise SwitchedOff()
        raise Failed(answer.get("error") or "answer %d %s" % (code, body[:150].decode("utf-8", "replace")))

    def wait_until_up(self, seconds=60):
        end = time.time() + seconds
        while time.time() < end:
            if self.proc.poll() is not None:
                raise Failed("it stopped at once")
            if self.ask("/v1/status", timeout=3)[0] == 200:
                if self.ask("/v1/gpu", token="")[0] != 401:
                    raise Failed("it answers without the token")
                return
            time.sleep(0.5)
        raise Failed("it does not answer within %d seconds" % seconds)

    def features(self):
        """What it tells the server about itself."""
        code, body = self.ask("/v1/features", timeout=20)
        return json.loads(body)["features"] if code == 200 else {}

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.log.close()

    def last_lines(self, n=12):
        with open(self.home + "/worker.log", encoding="utf-8", errors="replace") as fh:
            return fh.read().splitlines()[-n:]


# ------------------------------------------------------------------ one real job per feature --

def analyze(w, task, key):
    body, kind = form({"tasks": task, "urgent": "1"}, [("file", "test.png", png())])
    got = json.loads(w.good("/v1/analyze", body, kind))["results"][0]
    if key not in got:
        raise Failed(got.get("error") or "no %s in the answer" % key)
    return got[key]


def test_tags(w, _):
    if not analyze(w, "tags", "tags"):
        raise Failed("the tagger found nothing at all in a picture")


def test_captions(w, _):
    if not analyze(w, "caption", "caption"):
        raise Failed("an empty caption")
    analyze(w, "ocr", "ocr")


def test_genre(w, _):
    w.good("/v1/audio?urgent=1", tone(), "application/octet-stream")


def upscale(w, model):
    body, kind = form({"model": model, "factor": "2"}, [("file", "test.png", png(160, 112))])
    if len(w.good("/v1/upscale", body, kind)) < 500:
        raise Failed("%s gave no picture" % model)


def test_upscale(w, plan):
    for model in ("anime", "general", "nomoswebphoto-realplksr", "nomos2-otf-esrgan", "nmkd-siax"):
        if model in plan["models"]:
            try:
                upscale(w, model)
            except Failed as exc:
                raise Failed("%s: %s" % (model, exc))


def clip(w, seconds=2):
    path = w.home + "/clip.mp4"
    if not os.path.isfile(path):
        r = subprocess.run([w.prefix + "/vidinterp/ffmpeg/bin/ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                            "testsrc2=s=640x360:r=24:d=%d" % seconds, "-pix_fmt", "yuv420p", "-c:v", "libx264", path],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if r.returncode:
            raise Failed("could not make a test clip: " + r.stdout.decode("utf-8", "replace")[-200:])
    with open(path, "rb") as fh:
        return fh.read()


def ready(w, what):
    st = json.loads(w.good("/v1/%s/status" % what))
    if st.get("missing") == ["lsfg-vk.dll"]:
        raise Incomplete("waits for lsfg-vk.dll (run install.sh again with --dll PATH)")
    if not st["available"]:
        raise Failed("missing: %s" % ", ".join(st["missing"]) if st.get("missing") else st.get("reason") or "not available")


def test_interp(w, _):
    ready(w, "interp")
    w.good("/v1/interp/source/" + KEY, clip(w), "application/octet-stream", "PUT")
    body = w.good("/v1/interp/stream/%s?fps=60" % KEY)
    if b"ftyp" not in body[:64] or len(body) < 5000:
        raise Failed("the stream holds no video (%d bytes)" % len(body))


def stereo(w, kind, ext, data, key, seconds=SLOW):
    ready(w, "stereo")
    w.good("/v1/stereo/source/%s?ext=%s" % (key, ext), data, "application/octet-stream", "PUT")
    w.good("/v1/stereo/jobs", json.dumps({"key": key, "kind": kind}).encode())
    end = time.time() + seconds
    while time.time() < end:
        job = json.loads(w.good("/v1/stereo/jobs/" + key))
        if job["state"] == "done":
            return
        if job["state"] == "failed":
            raise Failed(job.get("error") or "the job failed")
        time.sleep(2)
    gate = json.loads(w.good("/v1/stereo/status"))["gate"]
    raise Failed("not done after %d minutes (state %s; %s)" % (seconds // 60, job["state"], gate.get("reason")))


TESTS = {
    "tags": test_tags,
    "names": lambda w, _: analyze(w, "names", "names"),
    "captions": test_captions,
    "faces": lambda w, _: analyze(w, "faces", "faces"),
    "genre": test_genre,
    "upscale": test_upscale,
    "ultrasharp": lambda w, _: upscale(w, "ultrasharp"),
    "interp": test_interp,
    "stereo3d": lambda w, _: stereo(w, "video", "mp4", clip(w), KEY),
    "stereo3d-pictures": lambda w, _: stereo(w, "picture", "png", png(), KEY[::-1]),
}


def run(plan, source, env_dir, stereo_env, say=print, port=PORT):
    """[{feature, ok, why}]; "worker" alone when it does not even start."""
    results = []
    w = Worker(plan, source, env_dir, stereo_env, port)
    try:
        try:
            w.wait_until_up()
        except Failed as exc:
            say("  worker: FAILED - %s" % exc)
            for line in w.last_lines():
                say("      " + line)
            return [{"feature": "worker", "ok": False, "why": str(exc)}]
        for feature in plan["features"]:
            started = time.time()
            why, ok, waits = "", True, False
            try:
                TESTS[feature](w, plan)
                said = w.features().get(feature, {})
                if not said.get("ok"):       # it works, yet the server would be told that it is not there
                    why = "ok, but the worker reports it as missing: %s. Please report this." % ", ".join(said.get("missing") or ["no answer"])
            except SwitchedOff:
                why = "not tested: switched off in Settings > GPU"
            except Incomplete as exc:
                why, ok, waits = str(exc), False, True
            except Exception as exc:         # an odd answer is a failed feature, not a failed install
                why, ok = str(exc) or type(exc).__name__, False
            say("  %-18s %s%s" % (feature, "ok" if ok and not why else "FAILED - " if not ok and not waits else "", why or " (%d s)" % (time.time() - started)))
            results.append({"feature": feature, "ok": ok, "why": why, "waits": waits})
        if not all(r["ok"] for r in results):
            say("  The test worker's log: " + w.home + "/worker.log")
    finally:
        w.close()
        for left in ("interp", "stereo"):
            shutil.rmtree(os.path.join(w.home, left), ignore_errors=True)
    return results
