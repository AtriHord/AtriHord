"""Beat Saber levels for songs of the music page: one level zip per song, or a pack of up to
MAX_PACK songs.

The level itself is made by beatsaber_gen.py, run as a child process of the server (`python
beatsaber_gen.py song --out dir --name N ...`): librosa and numba stay out of the server's memory, a
crash or a stuck song costs one child, never the server. Niced, one song at a time by default (a
song takes 20-60 s of one core).

Levels are cached as `<cache dir>/<key>.zip`, the key made of the generator version, the song file's
version (device, inode, size, mtime) and the title/artist written into the level - a new generator
version, an edited file or a retitled song gets a new level, the old zip is swept after a while.
A level zip holds the level's files at its root (like a BeatSaver download); a pack holds one folder
per level, to be unpacked into Beat Saber_Data/CustomLevels/ (or CustomLevels/atrihord/).

HTTP (register(); a signed-in user, songs only from roots the caller may see):
  POST /api/music/beatsaber            {"refs": [song ref, ...]}   1..MAX_PACK songs -> {"job", "total", ...}
  GET  /api/music/beatsaber/<job>      {"state": "running|done|error", "done", "total", "failed": [...]}
  GET  /api/music/beatsaber/<job>/download   the zip (a level zip for one song, a pack for several)
A job belongs to the user who started it; one running job per user.
"""
import hashlib
import importlib.util
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import zipfile
from concurrent.futures import ThreadPoolExecutor

from . import beatsaber_gen

MAX_PACK = 30
BUILD_TIMEOUT_S = 600            # per song, then its child is killed
MAX_SONG_BYTES = 120 * 1024 * 1024
JOB_KEEP_S = 2 * 3600            # a finished job (and its pack zip) is kept this long
CACHE_KEEP_S = 90 * 86400        # a level nobody asked for in this long is swept
STORED = (".ogg", ".png", ".wav")


class BuildError(Exception):
    pass


def available():
    """True when this Python (and the machine) can run the generator."""
    return all(importlib.util.find_spec(m) is not None for m in ("librosa", "numpy", "soundfile")) \
        and shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def slugify(text, limit=40):
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit].strip("-") or "song"


def level_key(st, title, artist):
    raw = "%s|%d|%d|%d|%d|%s|%s" % (beatsaber_gen.GEN_VERSION, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns,
                                    title or "", artist or "")
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def folder_name(title, artist, key):
    """Name of a level's folder inside a pack: readable, unique per level."""
    return "%s-%s" % (slugify("%s %s" % (artist or "", title or "")), key[:6])


def safe_filename(text, fallback="Beat Saber level"):
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", text or "").strip(" .")
    return (re.sub(r"\s+", " ", text)[:120] or fallback)


class Builder:
    """Makes and caches level zips."""

    def __init__(self, cache_dir, python=None):
        self.cache_dir = cache_dir
        self.python = python or sys.executable
        self.generator = os.path.abspath(beatsaber_gen.__file__)
        self._locks = {}
        self._guard = threading.Lock()
        os.makedirs(cache_dir, exist_ok=True)

    def path_of(self, key):
        return os.path.join(self.cache_dir, key + ".zip")

    def _lock(self, key):
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def level(self, full, title, artist):
        """-> (zip path, key) of the level of that song file, built if it is not cached."""
        try:
            st = os.stat(full)
        except OSError:
            raise BuildError("the song file is gone")
        if st.st_size > MAX_SONG_BYTES:
            raise BuildError("the song file is too large")
        key = level_key(st, title, artist)
        zpath = self.path_of(key)
        with self._lock(key):
            if os.path.exists(zpath):
                os.utime(zpath, None)
                return zpath, key
            work = tempfile.mkdtemp(prefix="beatsaber_", dir=self.cache_dir)
            try:
                self._generate(full, work, folder_name(title, artist, key), title, artist)
                made = os.path.join(work, "atrihord", folder_name(title, artist, key))
                self._zip_folder(made, zpath)
            finally:
                shutil.rmtree(work, ignore_errors=True)
        return zpath, key

    def _generate(self, full, out, name, title, artist):
        cmd = [self.python, self.generator, full, "--out", out, "--name", name]
        if title:
            cmd += ["--title", title]
        if artist:
            cmd += ["--artist", artist]
        if shutil.which("nice"):
            cmd = ["nice", "-n", "15"] + cmd
        try:
            run = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, timeout=BUILD_TIMEOUT_S, cwd=os.path.dirname(self.generator))
        except subprocess.TimeoutExpired:
            raise BuildError("the song took too long to analyse")
        if run.returncode != 0:
            lines = [x for x in (run.stderr or "").strip().splitlines() if x.strip()]
            raise BuildError((lines[-1] if lines else "the generator failed")[:300])

    @staticmethod
    def _zip_folder(folder, zpath):
        if not os.path.isfile(os.path.join(folder, "Info.dat")):
            raise BuildError("the generator wrote no level")
        part = zpath + ".part"
        with zipfile.ZipFile(part, "w") as z:
            for name in sorted(os.listdir(folder)):
                z.write(os.path.join(folder, name), name,
                        compress_type=zipfile.ZIP_STORED if name.endswith(STORED) else zipfile.ZIP_DEFLATED)
        os.replace(part, zpath)

    def pack(self, levels, dest):
        """levels = [(folder name, level zip path)] -> one zip, a folder per level."""
        part = dest + ".part"
        with zipfile.ZipFile(part, "w") as out:
            for folder, zpath in levels:
                with zipfile.ZipFile(zpath) as src:
                    for info in src.infolist():
                        out.writestr(zipfile.ZipInfo("%s/%s" % (folder, info.filename), info.date_time),
                                     src.read(info), compress_type=info.compress_type)
        os.replace(part, dest)

    def sweep(self, now=None):
        """Removes levels not asked for in CACHE_KEEP_S and leftovers of a crashed build."""
        now = now or time.time()
        for name in os.listdir(self.cache_dir):
            path = os.path.join(self.cache_dir, name)
            try:
                if name.endswith(".zip") and now - os.path.getmtime(path) > CACHE_KEEP_S:
                    os.remove(path)
                elif name.endswith(".part") or name.startswith("beatsaber_"):
                    if now - os.path.getmtime(path) > BUILD_TIMEOUT_S * 2:
                        shutil.rmtree(path, ignore_errors=True) if os.path.isdir(path) else os.remove(path)
            except OSError:
                pass


class Jobs:
    """Level builds in the background, per user."""

    def __init__(self, builder, workers=1):
        self.builder = builder
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="beatsaber")
        self.jobs = {}
        self.lock = threading.Lock()
        self.packs = os.path.join(builder.cache_dir, "packs")
        os.makedirs(self.packs, exist_ok=True)

    def start(self, user, items):
        """items = [{"full", "title", "artist"}] -> job dict, or None when the user already has a job running."""
        self.expire()
        with self.lock:
            if any(j["user"] == user and j["state"] == "running" for j in self.jobs.values()):
                return None
            job = {"id": secrets.token_urlsafe(16), "user": user, "state": "running", "total": len(items), "done": 0,
                   "failed": [], "created": time.time(), "download": None, "name": None, "levels": []}
            self.jobs[job["id"]] = job
        self.pool.submit(self._run, job, items)
        return job

    def _run(self, job, items):
        levels = []
        for it in items:
            try:
                zpath, key = self.builder.level(it["full"], it["title"], it["artist"])
                levels.append((folder_name(it["title"], it["artist"], key), zpath, it))
            except BuildError as e:
                job["failed"].append({"title": it["title"] or os.path.basename(it["full"]), "error": str(e)})
            except Exception as e:                                   # a bug must not leave the job running forever
                job["failed"].append({"title": it["title"] or os.path.basename(it["full"]), "error": "%s: %s" % (type(e).__name__, e)})
            job["done"] += 1
        try:
            if len(levels) == 1:
                folder, zpath, it = levels[0]
                job["download"] = zpath
                job["name"] = safe_filename("%s - %s" % (it["artist"], it["title"]) if it["artist"] else it["title"]) + " (Beat Saber).zip"
            elif levels:
                dest = os.path.join(self.packs, job["id"] + ".zip")
                self.builder.pack([(f, z) for f, z, _ in levels], dest)
                job["download"] = dest
                job["name"] = "Beat Saber pack (%d songs).zip" % len(levels)
            job["levels"] = [f for f, _, _ in levels]
            job["state"] = "done" if levels else "error"
        except Exception as e:
            job["failed"].append({"title": "pack", "error": "%s: %s" % (type(e).__name__, e)})
            job["state"] = "error"
        job["finished"] = time.time()

    def get(self, job_id, user):
        self.expire()
        job = self.jobs.get(job_id)
        return job if job and job["user"] == user else None

    def expire(self):
        now = time.time()
        with self.lock:
            for jid in [k for k, j in self.jobs.items() if j.get("finished") and now - j["finished"] > JOB_KEEP_S]:
                job = self.jobs.pop(jid)
                if job["download"] and os.path.dirname(job["download"]) == self.packs:
                    try:
                        os.remove(job["download"])
                    except OSError:
                        pass


def register(app, get_user, resolve, cache_dir, python=None, workers=1):
    """Adds the routes to a Flask app. get_user() -> {"username": ...} or None; resolve(user, refs) ->
    {ref: {"full", "title", "artist"}} for the songs that user may see. Returns the Jobs object."""
    from flask import jsonify, request, send_file
    builder = Builder(cache_dir, python)
    builder.sweep()
    jobs = Jobs(builder, workers)

    @app.route("/api/music/beatsaber", methods=["POST"])
    def beatsaber_start():
        user = get_user()
        if not user:
            return jsonify({"error": "Unauthorized"}), 401
        if not available():
            return jsonify({"error": "Beat Saber levels need librosa and ffmpeg on the server"}), 503
        refs = (request.get_json(silent=True) or {}).get("refs")
        if not isinstance(refs, list) or not refs or not all(isinstance(r, str) for r in refs):
            return jsonify({"error": "refs is required"}), 400
        refs = list(dict.fromkeys(refs))
        if len(refs) > MAX_PACK:
            return jsonify({"error": "At most %d songs per pack" % MAX_PACK}), 400
        found = resolve(user, refs)
        items, seen = [], set()
        for ref in refs:
            song = found.get(ref)
            if song and song["full"] not in seen:
                seen.add(song["full"])
                items.append({"full": song["full"], "title": song.get("title") or "", "artist": song.get("artist") or ""})
        if not items:
            return jsonify({"error": "None of those songs could be found"}), 404
        job = jobs.start(user["username"], items)
        if job is None:
            return jsonify({"error": "A Beat Saber build is already running for you"}), 429
        return jsonify({"job": job["id"], "total": job["total"], "skipped": len(refs) - len(items)})

    @app.route("/api/music/beatsaber/<job_id>", methods=["GET"])
    def beatsaber_status(job_id):
        user = get_user()
        if not user:
            return jsonify({"error": "Unauthorized"}), 401
        job = jobs.get(job_id, user["username"])
        if not job:
            return jsonify({"error": "Not found"}), 404
        return jsonify({"state": job["state"], "done": job["done"], "total": job["total"], "failed": job["failed"],
                        "name": job["name"], "levels": len(job["levels"])})

    @app.route("/api/music/beatsaber/<job_id>/download", methods=["GET"])
    def beatsaber_download(job_id):
        user = get_user()
        if not user:
            return jsonify({"error": "Unauthorized"}), 401
        job = jobs.get(job_id, user["username"])
        if not job or job["state"] != "done" or not job["download"] or not os.path.exists(job["download"]):
            return jsonify({"error": "Not found"}), 404
        return send_file(job["download"], mimetype="application/zip", as_attachment=True, download_name=job["name"])

    return jobs
