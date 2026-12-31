"""Reaction links: pictures and short clips of the library under public links that a chat shows as the picture itself,
for a companion picker app. The app holds the whole list in memory and searches it itself; this is where the list and
the links come from.

For the app (X-API-Key or a sign-in; each account sees and changes only its own entries, a read token only reads):
  GET    /api/emoji/index                      {rev, count, entries}, with an ETag (If-None-Match -> 304)
  POST   /api/emoji                            {root, path, name?, aliases?, source?}   a file of the library
  POST   /api/emoji/upload                     multipart, one "file" and name?, aliases?, source?, mtime? (admins, as
                                               every upload); it is kept in the folder "Reactions" of the main library
  POST   /api/emoji/import                     {root, folder, source?}: every picture and video below a folder, in the
  GET    /api/emoji/import                     background; how far that is
  PATCH  /api/emoji/<id>                       {name?, aliases?, source?}
  DELETE /api/emoji/<id>                       the entry and its renditions, never the file in the library
The same content added again by the same account is the entry it has: an interrupted bulk upload is just repeated.

For everybody (no sign-in: the id is the access control, 12 random characters):
  GET    /api/public/e/<id>[?s=48|96|160|320][&f=webp]     see render.py
Only finished renditions of this module's cache are served; no request makes one. They are made after adding, by a few
threads that each run render.py. "ready" in the list turns true then, or "error" says what is wrong with the file.

The words to search by (caption, ocr, tags, characters) are copied from the media AI index and looked up again every
few minutes, so they arrive when the indexer gets to the file.
"""
import gzip
import hashlib
import json
import os
import queue
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time

from flask import Response, jsonify, request, send_file
from werkzeug.exceptions import HTTPException
from werkzeug.formparser import FormDataParser

import media_ai
import module_host

from . import render
from .store import ID_ALPHABET, ID_LENGTH, Store

# What this file uses of server.py (the exports where MODULES is made).
NAMES = ("BASE_DIR", "DEFAULT_ROOT_ID", "UPLOAD_ALLOWED_EXTS", "UPLOAD_MIN_FREE_BYTES", "UPLOAD_TEMP_PREFIX",
         "UPLOAD_TEMP_SUFFIX", "_is_hidden_or_partial", "_upload_clean_name", "_upload_disk_free", "_upload_place",
         "get_authenticated_user", "get_root", "invalidate_media_caches", "is_admin", "load_users",
         "request_date_rescan", "resolve_media_path", "root_visible_to")
routes = module_host.Routes()

UPLOAD_FOLDER = "Reactions"                 # in the main library
MAX_FILE_BYTES = 256 * 1024 ** 2            # of one emoji
MAX_REQUEST_BYTES = MAX_FILE_BYTES + 1024 * 1024
MAX_FORM_BYTES = 1024 * 1024                # of the text fields; also has to hold Werkzeug's 64 KiB reads plus a rest
WORKERS = 2
RENDER_TIMEOUT = 900                        # of one entry, all its renditions
REFRESH_S = 300                             # how often the AI index is asked again
TICK_S = 5
NAME_RE = re.compile(r"[a-z0-9_]{2,32}")
ID_RE = re.compile(r"[%s]{%d}" % (ID_ALPHABET, ID_LENGTH))
MAX_ALIASES = 20
MAX_TAGS = 60
MAX_TEXT = 2000
MIME = {"webp": "image/webp", "mp4": "video/mp4"}
FOREVER = "public, max-age=31536000, immutable"
# .avif is not in the server's list of media, but it is a picture like the others.
EXTRA_EXTS = {".avif"}
NOT_EXTS = {".mp3", ".m4a", ".flac", ".ogg", ".opus", ".wav", ".mka"}

STORE = None
CACHE_DIR = None
CORE = None
_queue = queue.Queue()
_queued = set()
_running = {}                   # id -> the render process
_importing = []                 # what the import is at, for the safe restart
_stop = threading.Event()
_library_changed = threading.Event()
_import_wake = threading.Event()
_lock = threading.RLock()       # the queue's and the processes'
_upload_lock = threading.Lock()


class Refused(Exception):
    def __init__(self, status, text, **extra):
        super().__init__(text)
        self.status, self.body = status, dict(extra, error=text)


def api(admin=False):
    """A view for a signed-in account: it gets the account, and Refused is its answer."""
    def wrap(fn):
        def view(*args, **kwargs):
            user = get_authenticated_user()
            if not user:
                return jsonify({"error": "Unauthorized"}), 401
            if admin and not is_admin(user):
                return jsonify({"error": "Forbidden"}), 403
            try:
                return fn(user, *args, **kwargs)
            except Refused as exc:
                return jsonify(exc.body), exc.status
        view.__name__ = fn.__name__
        return view
    return wrap


# ============================================================ what may be added
def extensions():
    return (set(UPLOAD_ALLOWED_EXTS) - NOT_EXTS) | EXTRA_EXTS


def _source_file(user, root_id, rel):
    """(root id, clean relative path, file) of a file the account may see; else Refused."""
    root_id = root_id or DEFAULT_ROOT_ID
    if not isinstance(root_id, str) or not isinstance(rel, str):
        raise Refused(400, "root and path must be text")
    if not root_visible_to(user, root_id):
        raise Refused(403, "Forbidden")
    parts = [p for p in rel.replace("\\", "/").split("/") if p]
    # No "..", nothing hidden (the trash is a dot folder).
    if not parts or any(p.startswith(".") or "\0" in p for p in parts):
        raise Refused(400, "Invalid path")
    rel = "/".join(parts)
    try:
        rel.encode("utf-8")             # a name of other bytes could not be written into the list
    except UnicodeEncodeError:
        raise Refused(400, "The file name is not valid UTF-8")
    full = resolve_media_path(root_id, rel)
    if not full:
        raise Refused(400, "Invalid path")
    if not os.path.isfile(full):
        raise Refused(404, "Not found")
    if _is_hidden_or_partial(parts[-1]) or os.path.splitext(parts[-1])[1].lower() not in extensions():
        raise Refused(400, "Not a picture or video")
    size = os.path.getsize(full)
    if not size:
        raise Refused(400, "The file is empty")
    if size > MAX_FILE_BYTES:
        raise Refused(413, "Too large: the limit is %d bytes" % MAX_FILE_BYTES)
    return root_id, rel, full


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _labels(data, have=None):
    """The checked name, aliases and source of a request; only the ones it has."""
    out = {}
    name = data.get("name")
    if name is not None:
        if not isinstance(name, str) or (name and not NAME_RE.fullmatch(name)):
            raise Refused(400, "A name is 2 to 32 of a-z, 0-9 and _")
        out["name"] = name
    aliases = data.get("aliases")
    if aliases is not None:
        if isinstance(aliases, str):                # a form field: "one,two"
            aliases = [a.strip() for a in aliases.split(",") if a.strip()]
        if (not isinstance(aliases, list) or len(aliases) > MAX_ALIASES
                or any(not isinstance(a, str) or not NAME_RE.fullmatch(a) for a in aliases)):
            raise Refused(400, "Aliases are up to %d names of 2 to 32 of a-z, 0-9 and _" % MAX_ALIASES)
        out["aliases"] = list(dict.fromkeys(aliases))
    source = data.get("source")
    if source is not None and source != "":
        folder = source[len("folder:"):] if isinstance(source, str) and source.startswith("folder:") else None
        if source not in ("curated", "favorites") and not (folder and len(folder) <= 80 and folder.isprintable()):
            raise Refused(400, "source is curated, favorites or folder:<name>")
        out["source"] = source
    return out


def _check_name(owner, name, but=None):
    other = STORE.holder_of(owner, name, but)
    if other:
        raise Refused(409, "The name %s is taken" % name, id=other)


def _ai_fields(root_id, rel):
    """What the media AI index says about the file, or None when it says nothing (yet)."""
    try:
        row = media_ai.connect(BASE_DIR).execute(
            "SELECT caption, ocr, tags FROM media WHERE root = ? AND path = ?", (root_id, rel)).fetchone()
    except Exception as exc:
        CORE.log("[Warning] the AI index was not read: %s" % exc)
        return None
    if row is None:
        return None
    try:
        tags = json.loads(row["tags"]) if row["tags"] else {}
    except ValueError:
        tags = {}

    def names(*categories):
        found = [t.get("tag") for c in categories for t in (tags.get(c) or []) if isinstance(t, dict)]
        return [t for t in dict.fromkeys(found) if t][:MAX_TAGS]
    return {"ocr": (row["ocr"] or "")[:MAX_TEXT], "caption": (row["caption"] or "")[:MAX_TEXT],
            "tags": names("series", "general"), "characters": names("character")}


def _register(owner, root_id, rel, full, labels, sha256=None):
    """(entry, is new). The content the owner has already is that entry, made again if it had failed."""
    sha256 = sha256 or _sha256(full)
    with STORE.lock:
        have = STORE.by_content(owner, sha256)
        if have is not None:
            if have["error"]:
                STORE.update(have["id"], {"error": "", "root": root_id, "path": rel})
                _enqueue(have["id"])
            return have, False
        _check_name(owner, labels.get("name"))
    try:
        kind, w, h, _ = render.probe(full)
    except ValueError:                  # the renderer will say what is wrong with it
        kind, w, h = "image", 0, 0
    entry = {"owner": owner, "name": "", "aliases": [], "root": root_id, "path": rel, "sha256": sha256, "kind": kind,
             "w": w, "h": h, "source": "curated", "ocr": "", "caption": "", "tags": [], "characters": [],
             "ready": False, "error": "", "_longest": max(w, h)}
    entry.update(labels)
    entry.update(_ai_fields(root_id, rel) or {})
    with STORE.lock:                    # again: another request may have added it meanwhile
        have = STORE.by_content(owner, sha256)
        if have is not None:
            return have, False
        _check_name(owner, entry["name"])
        STORE.add(entry)
    _enqueue(entry["id"])
    return entry, True


def _answer(entry, new):
    return jsonify(Store.public(entry)), 201 if new else 200


def _json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise Refused(400, "Expected a JSON object")
    return data


def _own(user, eid):
    entry = STORE.entries.get(eid)
    if entry is None or entry["owner"] != user["username"]:
        raise Refused(404, "Not found")
    return entry


# ============================================================ for the app
@routes.route("/api/emoji/index", methods=["GET"])
@api()
def emoji_index(user):
    rev, entries, etag = STORE.listing(user["username"])
    headers = {"Cache-Control": "private, no-cache", "Vary": "X-API-Key, Cookie, Accept-Encoding"}
    if request.if_none_match.contains_weak(etag):
        resp = Response(status=304, headers=headers)
        resp.set_etag(etag, weak=True)
        return resp
    body = json.dumps({"rev": rev, "count": len(entries), "entries": entries}, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")
    if "gzip" in request.headers.get("Accept-Encoding", ""):
        body = gzip.compress(body, 5)
        headers["Content-Encoding"] = "gzip"
    resp = Response(body, mimetype="application/json", headers=headers)
    resp.set_etag(etag, weak=True)
    return resp


@routes.route("/api/emoji", methods=["POST"])
@api()
def emoji_add(user):
    data = _json_body()
    root_id, rel, full = _source_file(user, data.get("root"), data.get("path"))
    return _answer(*_register(user["username"], root_id, rel, full, _labels(data)))


@routes.route("/api/emoji/upload", methods=["POST"])
@api(admin=True)
def emoji_upload(user):
    """The body goes straight into a hidden file beside its final place, with the rules of the server's own upload."""
    if request.mimetype != "multipart/form-data":
        raise Refused(400, "Expected a multipart/form-data upload")
    if request.content_length is None:
        raise Refused(411, "Content-Length is required")
    if request.content_length > MAX_REQUEST_BYTES:
        raise Refused(413, "Too large: the limit is %d bytes" % MAX_FILE_BYTES)
    root = get_root(DEFAULT_ROOT_ID)
    folder = resolve_media_path(DEFAULT_ROOT_ID, UPLOAD_FOLDER)
    if not root or not os.path.isdir(root["path"]) or not folder or not root_visible_to(user, DEFAULT_ROOT_ID):
        raise Refused(500, "The library's folder does not exist on the server")
    free = _upload_disk_free(folder)
    if free is not None and free - request.content_length < UPLOAD_MIN_FREE_BYTES:
        raise Refused(507, "Not enough room: at least %d bytes must stay free" % UPLOAD_MIN_FREE_BYTES)
    os.makedirs(folder, exist_ok=True)
    temps = []

    def stream_factory(total_content_length, content_type, filename, content_length=None):
        path = os.path.join(folder, UPLOAD_TEMP_PREFIX + secrets.token_hex(8) + UPLOAD_TEMP_SUFFIX)
        fh = open(path, "w+b")
        temps.append((path, fh))
        return fh

    try:
        parser = FormDataParser(stream_factory=stream_factory, max_form_memory_size=MAX_FORM_BYTES,
                                max_form_parts=16, silent=False)
        try:
            _, form, files = parser.parse(request.stream, request.mimetype, request.content_length,
                                          request.mimetype_params)
        except (ValueError, HTTPException) as exc:
            raise Refused(400, "The upload was not readable (%s)" % type(exc).__name__)
        for _, fh in temps:
            fh.close()
        if len(temps) != 1 or "file" not in files:
            raise Refused(400, "Send one file, in the field \"file\"")
        tmp = temps[0][0]
        name = _upload_clean_name(files["file"].filename)
        if not name or os.path.splitext(name)[1].lower() not in extensions():
            raise Refused(400, "Not a picture or video that is accepted")
        size = os.path.getsize(tmp)
        if not size:
            raise Refused(400, "The file is empty")
        if size > MAX_FILE_BYTES:
            raise Refused(413, "Too large: the limit is %d bytes" % MAX_FILE_BYTES)
        labels, owner, sha256 = _labels(form.to_dict()), user["username"], _sha256(tmp)
        with _upload_lock:                      # the same file sent twice at once is saved once
            have = STORE.by_content(owner, sha256)
            if have is not None:
                old = resolve_media_path(have["root"], have["path"])
                if old and os.path.isfile(old):
                    if have["error"]:
                        STORE.update(have["id"], {"error": ""})
                        _enqueue(have["id"])
                    return _answer(have, False)
            _check_name(owner, labels.get("name"), but=have and have["id"])
            try:
                ms = float(form.get("mtime") or 0)
                if 315532800000 < ms < (time.time() + 86400) * 1000:        # 1980 .. tomorrow
                    os.utime(tmp, (time.time(), ms / 1000.0))
            except (ValueError, OSError):
                pass
            final, _ = _upload_place(tmp, folder, name)
            rel = UPLOAD_FOLDER + "/" + os.path.basename(final)
            _library_changed.set()
            if have is not None:                # its file was gone from the library: this is it again
                STORE.update(have["id"], {"root": DEFAULT_ROOT_ID, "path": rel})
                if not have["ready"]:
                    STORE.update(have["id"], {"error": ""})
                    _enqueue(have["id"])
                return _answer(have, False)
            return _answer(*_register(owner, DEFAULT_ROOT_ID, rel, final, labels, sha256))
    finally:
        for path, fh in temps:
            fh.close()
            try:
                os.unlink(path)
            except OSError:
                pass                            # placed, or gone


@routes.route("/api/emoji/<eid>", methods=["PATCH"])
@api()
def emoji_change(user, eid):
    data = _json_body()
    with STORE.lock:
        entry = _own(user, eid)
        if set(data) - {"name", "aliases", "source"}:
            raise Refused(400, "Only name, aliases and source can be changed")
        fields = _labels(data)
        if "name" in fields:
            _check_name(entry["owner"], fields["name"], but=eid)
        STORE.update(eid, fields)
        return jsonify(Store.public(entry))


@routes.route("/api/emoji/<eid>", methods=["DELETE"])
@api()
def emoji_delete(user, eid):
    with STORE.lock:
        _own(user, eid)
        STORE.remove(eid)
    with _lock:
        proc = _running.get(eid)
    if proc:
        _kill(proc)                             # its thread clears up what it had made
    shutil.rmtree(os.path.join(CACHE_DIR, eid), ignore_errors=True)
    return jsonify({"deleted": eid})


# ---- a folder at once ---------------------------------------------------------------------------------------------
def _job_status(job):
    return {k: v for k, v in job.items() if k != "username"}


@routes.route("/api/emoji/import", methods=["GET"])
@api()
def emoji_import_status(user):
    with STORE.lock:
        job = STORE.jobs.get(user["username"])
        return jsonify(_job_status(job) if job else {"state": "none"})


@routes.route("/api/emoji/import", methods=["POST"])
@api()
def emoji_import(user):
    data = _json_body()
    root_id, folder = data.get("root") or DEFAULT_ROOT_ID, data.get("folder")
    if not isinstance(root_id, str) or not isinstance(folder, str):
        raise Refused(400, "root and folder must be text")
    if not root_visible_to(user, root_id):
        raise Refused(403, "Forbidden")
    parts = [p for p in folder.replace("\\", "/").split("/") if p]
    if any(p.startswith(".") or "\0" in p for p in parts):
        raise Refused(400, "Invalid path")
    folder = "/".join(parts)
    full = resolve_media_path(root_id, folder)
    if not full or not os.path.isdir(full):
        raise Refused(404, "No such folder")
    root = get_root(root_id)
    source = _labels(data).get("source") or "folder:" + (parts[-1] if parts else root["name"])[:80]
    owner = user["username"]
    with STORE.lock:
        job = STORE.jobs.get(owner)
        if job and job["state"] == "running":
            raise Refused(409, "An import is running", **_job_status(job))
        job = STORE.jobs[owner] = {"state": "running", "username": owner, "root": root_id, "folder": folder,
                                   "source": source, "total": 0, "done": 0, "added": 0, "existing": 0, "failed": 0,
                                   "errors": [], "started": time.time(), "finished": None}
        STORE.save()
    _import_wake.set()
    return jsonify(_job_status(job)), 202


def _import_files(base):
    found = []
    for here, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(files):
            if not _is_hidden_or_partial(name) and os.path.splitext(name)[1].lower() in extensions():
                found.append(os.path.relpath(os.path.join(here, name), base).replace(os.sep, "/"))
    return found


def _run_import(job):
    """One folder. A job cut off by a restart begins again: what is in the list already is counted as existing."""
    owner = job["username"]
    user = next((u for u in load_users() if u["username"] == owner), None)
    base = resolve_media_path(job["root"], job["folder"])
    if not user or not root_visible_to(user, job["root"]) or not base or not os.path.isdir(base):
        with STORE.lock:
            job.update(state="failed", finished=time.time(), errors=[{"path": job["folder"], "error": "No such folder"}])
            STORE.save()
        return
    files = _import_files(base)
    with STORE.lock:
        job.update(total=len(files), done=0, added=0, existing=0, failed=0, errors=[])
    for name in files:
        CORE.hold_while_draining()
        if _stop.is_set():
            return
        rel = "/".join(p for p in (job["folder"], name) if p)
        _importing.append(rel)
        try:
            root_id, rel, full = _source_file(user, job["root"], rel)
            _, new = _register(owner, root_id, rel, full, {"source": job["source"]})
            job["added" if new else "existing"] += 1
        except (Refused, OSError) as exc:
            job["failed"] += 1
            if len(job["errors"]) < 50:
                job["errors"].append({"path": rel.encode("utf-8", "replace").decode("utf-8"),
                                      "error": str(exc) if isinstance(exc, Refused) else exc.strerror})
        finally:
            _importing.clear()
        job["done"] += 1
    with STORE.lock:
        job.update(state="done", finished=time.time())
        STORE.save()


def _import_loop():
    while not _stop.is_set():
        with STORE.lock:
            job = next((j for j in STORE.jobs.values() if j["state"] == "running"), None)
        if job is None:
            _import_wake.wait(TICK_S)
            _import_wake.clear()
            continue
        try:
            _run_import(job)
        except Exception as exc:
            CORE.log("[Warning] import of %s failed: %s: %s" % (job["folder"], type(exc).__name__, exc))
            with STORE.lock:
                job.update(state="failed", finished=time.time())
                job["errors"].append({"path": job["folder"], "error": type(exc).__name__})
                STORE.save()


# ============================================================ the renditions
def _enqueue(eid):
    with _lock:
        if eid not in _queued:
            _queued.add(eid)
            _queue.put(eid)


def _kill(proc):
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)         # render.py and its ffmpeg
        else:
            proc.kill()
    except OSError:
        pass


def _run_render(eid, source, folder, sha256):
    """render.py's answer, or None when it was cut off by a shutdown (or the entry's deletion)."""
    cmd = [sys.executable, "-u", render.__file__, source, folder, sha256]
    if os.name == "posix":
        cmd = ["nice", "-n", "15"] + cmd
    with _lock:
        if _stop.is_set():
            return None
        proc = _running[eid] = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                                start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=RENDER_TIMEOUT)
    except subprocess.TimeoutExpired:
        _kill(proc)
        proc.communicate()
        return {"error": "took longer than %d seconds" % RENDER_TIMEOUT}
    finally:
        with _lock:
            _running.pop(eid, None)
    if _stop.is_set() or eid not in STORE.entries or proc.returncode in (-signal.SIGTERM, -signal.SIGINT):
        return None
    try:
        return json.loads(out.decode("utf-8").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": "the renderer stopped (exit %s)" % proc.returncode}


def _build(eid):
    entry = STORE.entries.get(eid)
    if entry is None or entry["ready"] or entry["error"]:
        return
    source = resolve_media_path(entry["root"], entry["path"])
    if not source or not os.path.isfile(source):
        STORE.update(eid, {"error": "the file is not in the library any more"})
        return
    final, tmp = os.path.join(CACHE_DIR, eid), os.path.join(CACHE_DIR, eid + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    result = _run_render(eid, source, tmp, entry["sha256"])
    if result is None or "error" in result:
        shutil.rmtree(tmp, ignore_errors=True)
        if result:
            CORE.log("[Warning] %s: %s" % (entry["path"], result["error"]))
            STORE.update(eid, {"error": result["error"]})
        return
    with STORE.lock:
        if eid not in STORE.entries:
            shutil.rmtree(tmp, ignore_errors=True)
            return
        shutil.rmtree(final, ignore_errors=True)
        os.replace(tmp, final)
        fields = {"ready": True, "kind": result["kind"], "w": result["w"], "h": result["h"], "_longest": result["longest"]}
        fields.update(_ai_fields(entry["root"], entry["path"]) or {})
        STORE.update(eid, fields)


def _render_loop():
    while not _stop.is_set():
        try:
            eid = _queue.get(timeout=TICK_S)
        except queue.Empty:
            continue
        try:
            CORE.hold_while_draining()
            free = _upload_disk_free(CACHE_DIR)
            while free is not None and free < UPLOAD_MIN_FREE_BYTES and not _stop.wait(60):
                free = _upload_disk_free(CACHE_DIR)
            if not _stop.is_set():
                _build(eid)
        except Exception as exc:
            CORE.log("[Warning] %s not made: %s: %s" % (eid, type(exc).__name__, exc))
            STORE.update(eid, {"error": "not made: %s" % type(exc).__name__})
        finally:
            with _lock:
                _queued.discard(eid)


def refresh_words():
    """The AI index asked again for every entry; only what differs is written."""
    with STORE.lock:
        entries = [(e["id"], e["root"], e["path"]) for e in STORE.entries.values()]
    changed = False
    for eid, root_id, rel in entries:
        fields = _ai_fields(root_id, rel)
        if fields:
            changed = STORE.update(eid, fields, save=False) or changed
    if changed:
        STORE.save()


def _upkeep_loop():
    last = time.monotonic()
    while not _stop.wait(TICK_S):
        try:
            # Once for a whole series of uploads, when it pauses or a minute on: the listings are built anew.
            if _library_changed.is_set():
                _library_changed.clear()
                if _stop.wait(10):
                    return
                invalidate_media_caches()
                request_date_rescan()
            if time.monotonic() - last >= REFRESH_S:
                last = time.monotonic()
                refresh_words()
        except Exception as exc:
            CORE.log("[Warning] upkeep failed: %s: %s" % (type(exc).__name__, exc))


def busy():
    """For the safe restart: what is being worked on now. What only waits is not."""
    with _lock:
        out = ["emoji %s" % eid for eid in _running]
    return out + ["emoji import: %s" % p for p in list(_importing)]


def start():
    """What a start finds unfinished goes into the queue again, and half-made and ownerless folders go."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    with STORE.lock:
        entries = list(STORE.entries.values())
    for name in os.listdir(CACHE_DIR):
        if name not in STORE.entries:
            shutil.rmtree(os.path.join(CACHE_DIR, name), ignore_errors=True)
    for entry in sorted(entries, key=lambda e: e["added"]):
        if entry["ready"] and not os.path.isdir(os.path.join(CACHE_DIR, entry["id"])):
            STORE.update(entry["id"], {"ready": False})         # the cache was deleted: make it again
        if not entry["ready"] and not entry["error"]:
            _enqueue(entry["id"])
    for n in range(WORKERS):
        threading.Thread(target=_render_loop, daemon=True, name="emoji-render-%d" % n).start()
    threading.Thread(target=_import_loop, daemon=True, name="emoji-import").start()
    threading.Thread(target=_upkeep_loop, daemon=True, name="emoji-upkeep").start()


def stop():
    _stop.set()
    _import_wake.set()
    with _lock:
        running = list(_running.values())
    for proc in running:
        _kill(proc)


# ============================================================ for everybody
def _no(status):
    resp = Response("%d\n" % status, status=status, mimetype="text/plain")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@routes.route("/api/public/e/<eid>", methods=["GET"])
def emoji_public(eid):
    size, form = request.args.getlist("s"), request.args.getlist("f")
    if len(size) > 1 or (size and size[0] not in [str(s) for s in render.SIZES]) or (form and form != ["webp"]):
        return _no(400)
    entry = STORE.entries.get(eid) if ID_RE.fullmatch(eid) else None
    if entry is None or not entry["ready"]:
        return _no(404)
    name, _ = render.variant(entry["kind"], entry["_longest"], int(size[0]) if size else None, bool(form))
    path = os.path.join(CACHE_DIR, eid, name)
    try:
        resp = send_file(path, mimetype=MIME[name.rsplit(".", 1)[1]], conditional=True,
                         etag="%s-%s" % (eid, name), max_age=31536000)
    except OSError:
        return _no(404)
    except HTTPException as exc:                # a Range outside the file
        return _no(exc.code)
    resp.headers["Cache-Control"] = FOREVER
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    resp.headers.pop("Content-Disposition", None)
    resp.headers.pop("Expires", None)
    return resp


def register(core):
    global STORE, CACHE_DIR, CORE
    core.bind(globals(), NAMES)
    CORE = core
    CACHE_DIR = core.data_path("cache")
    STORE = Store(core.data_path("store.json"))
    routes.attach(core.blueprint())
    core.restart_probe("emoji", busy)
    core.on_start(start)
    core.on_shutdown(stop)
