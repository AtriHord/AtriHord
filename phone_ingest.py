"""Receive the phone's photo and video backup: the app's replacement for
Immich's phone sync.

Files land in <dest>/<phone folder>/<original name>, the same shape the Immich
export has, so a new Camera photo sits next to the old ones. The
transfer is resumable because phones drop off Wi-Fi in the middle of a
gigabyte of video, and every route answers to the same credentials as
/api/media/ingest (admin session or X-API-Key; 401 without, 403 for guests).

    POST /api/phone/have    {"files": [{"folder", "name", "size"}, ...]}
                            -> {"have": [true, false, ...]}
    POST /api/phone/begin   {"folder", "name", "size", "sha256", "mtime"}
                            -> {"status": "duplicate"}
                             | {"status": "ready", "id", "offset"}
    PUT  /api/phone/chunk/<id>?offset=N        raw bytes, Content-Length set
                            -> {"offset": N'}    409 {"offset": real} if N is stale
    POST /api/phone/finish/<id>
                            -> 201 {"status": "stored", "name"}
    POST /api/phone/verify  {"files": [{"folder", "name", "size", "sha256"}, ...]}  (max 50)
                            -> {"verified": [bool]}   same folder+name+size AND same content
    POST /api/phone/remove  {"files": [{"folder", "name", "size", "sha256"}, ...]}  (max 50)
                            -> {"results": ["removed" | "absent" | "mismatch" | "ambiguous" | "failed" | "bad"]}

verify is what lets the phone free its own storage: it only deletes a file the
library provably holds. remove is the reverse, a deletion the user made on the
phone mirrored here: the file goes to the trash, never to /dev/null. Both rest
on content: without a sha256 verify says no and remove says "ambiguous" - the
same name and size is not evidence that it is the same file.

Invariant that makes resuming trivial: the part file only ever grows by a whole
chunk that arrived complete. A chunk whose body is cut short is dropped without
touching the file, so the offset the server reports is always one the client
can continue from.
"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import unicodedata

from flask import jsonify, request

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif",
                    ".avif", ".bmp", ".tif", ".tiff", ".dng"}
VIDEO_EXTENSIONS = {".mp4", ".m4v", ".mov", ".3gp", ".3g2", ".webm", ".mkv",
                    ".avi", ".mts", ".m2ts"}
# An allowlist, not a courtesy: this is a directory a web server can see.
ALLOWED_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS

FOLDER_FALLBACK = "Unsorted"
MAX_BYTES = 32 * 1024 ** 3
MAX_CHUNK = 32 * 1024 ** 2
FREE_RESERVE = 20 * 1024 ** 3        # never fill the volume with a backup
MAX_CHECKS = 50                      # files per verify / remove request
PART_TTL = 7 * 24 * 3600
INCOMING = ".incoming"               # dot-names are skipped by every walker
LOG_MAX_LINES = 200                  # per /api/phone/log call
LOG_MAX_LINE = 2000                  # characters kept of one log line
LOG_MAX_FILE = 5 * 1024 ** 2         # a day's log rolls over past this
LOG_KEEP_DAYS = 14
INVALIDATE_AFTER = 20                # seconds: one cache reset per burst, not per file
HASH_DB = "phone_uploads.sqlite3"

_CTRL = re.compile(r"[\x00-\x1f\x7f/\\]")
_CLASH = re.compile(r" \((\d+)\)$")
_SID = re.compile(r"^[0-9a-f]{32}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")


def clean(raw, fallback, limit=200):
    """One path component. Unicode and '@' survive (the exported folders are
    full of both); separators and control characters do not, and a leading dot
    goes because the walkers hide dot-names and '..' is not a name."""
    s = unicodedata.normalize("NFC", raw if isinstance(raw, str) else "")
    s = _CTRL.sub("_", s)
    # Until nothing changes: ". .." is ".." after one round of strip/lstrip/strip,
    # and a single pass would hand a parent-directory name to os.path.join.
    while True:
        t = s.strip().lstrip(".").strip()
        if t == s:
            break
        s = t
    if not s:
        return fallback
    if len(s.encode("utf-8")) > limit:
        stem, ext = os.path.splitext(s)
        ext = ext[:16]
        while stem and len((stem + ext).encode("utf-8")) > limit:
            stem = stem[:-1]
        s = (stem + ext) or fallback
    return s


def base_key(name):
    """Name without a trailing ' (2)' clash counter and with a lower-case
    extension: the Immich export added the counter when two assets shared a
    name, and so does finish() below, so they compare equal here."""
    stem, ext = os.path.splitext(name)
    return _CLASH.sub("", stem) + ext.lower()


class FolderIndex:
    """(base name, size) of every file in a folder, rebuilt when the folder's
    own mtime moves. 'Do you already have these 200 files' is then one
    directory listing, not 200 stats."""

    LIMIT = 512

    def __init__(self):
        self._lock = threading.Lock()
        self._cache = {}

    def _keys(self, path):
        """{(base name, size): [the real names]} of the folder."""
        try:
            mtime = os.stat(path).st_mtime_ns
        except OSError:
            return {}
        with self._lock:
            hit = self._cache.get(path)
        if hit and hit[0] == mtime:
            return hit[1]
        keys = {}
        try:
            with os.scandir(path) as it:
                for e in it:
                    if e.name.startswith(".") or not e.is_file(follow_symlinks=False):
                        continue
                    try:
                        key = (base_key(e.name), e.stat(follow_symlinks=False).st_size)
                    except OSError:
                        continue
                    keys.setdefault(key, []).append(e.name)
        except OSError:
            return {}
        with self._lock:
            if len(self._cache) >= self.LIMIT:
                self._cache.clear()
            self._cache[path] = (mtime, keys)
        return keys

    def has(self, folder_path, name, size):
        return (base_key(name), size) in self._keys(folder_path)

    def stamp(self, folder_path):
        """The folder's modification time right now (None if it is not there)."""
        try:
            return os.stat(folder_path).st_mtime_ns
        except OSError:
            return None

    def added(self, folder_path, name, size, before):
        """This module has just stored `name` in the folder; `before` is stamp() from right
        before it did. If the cached listing was current as of `before`, it is brought up to
        date in place instead of being thrown away. Without this every stored file changes
        the folder's mtime, so the next lookup lists and stats the whole folder again: in a
        folder of 78,000 files that was ~340 ms per upload (against 1 ms in an empty one),
        which capped a phone on a gigabit LAN at about 3 files a second. If anything else
        touched the folder meanwhile the stamps differ and the next lookup rescans, exactly
        as before. The listing is only ever a hint (begin confirms a candidate by content),
        so the tiny window between the two stats cannot lose a file."""
        try:
            after = os.stat(folder_path).st_mtime_ns
        except OSError:
            return
        with self._lock:
            hit = self._cache.get(folder_path)
            if hit is None or before is None or hit[0] != before:
                return
            hit[1].setdefault((base_key(name), size), []).append(name)
            self._cache[folder_path] = (after, hit[1])

    def names(self, folder_path, name, size):
        """The files of this folder that count as the same file: same base
        name, same size. Usually one; two when a clash copy sits beside it."""
        return sorted(self._keys(folder_path).get((base_key(name), size), ()))


class Hashes:
    """Content hashes of everything this module stored. Deliberately remembers
    a hash after the file is deleted: a photo removed from the library on
    purpose must not come back because the phone was reinstalled."""

    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        with self._lock:
            db = self._conn()
            try:
                with db:
                    db.execute("CREATE TABLE IF NOT EXISTS uploads ("
                               "sha256 TEXT PRIMARY KEY, rel TEXT NOT NULL, "
                               "size INTEGER NOT NULL, stored INTEGER NOT NULL, "
                               "mtime_ns INTEGER NOT NULL DEFAULT 0)")
                    if "mtime_ns" not in [c[1] for c in db.execute("PRAGMA table_info(uploads)")]:
                        db.execute("ALTER TABLE uploads ADD COLUMN mtime_ns INTEGER NOT NULL DEFAULT 0")
            finally:
                db.close()

    def _conn(self):
        return sqlite3.connect(self.path, timeout=15)

    def known(self, sha):
        with self._lock:
            db = self._conn()
            try:
                return db.execute("SELECT 1 FROM uploads WHERE sha256=?", (sha,)).fetchone() is not None
            finally:
                db.close()

    def add(self, sha, rel, size, mtime_ns=0):
        """mtime_ns is the file's modification time at this moment: it is what
        lets a later lookup tell "still the file I hashed" from "something else
        now sits at that path" without reading it again."""
        with self._lock:
            db = self._conn()
            try:
                with db:
                    db.execute("INSERT OR REPLACE INTO uploads (sha256, rel, size, stored, mtime_ns) "
                               "VALUES (?,?,?,?,?)", (sha, rel, size, int(time.time()), mtime_ns))
            finally:
                db.close()

    def entry(self, sha):
        """(rel, size, mtime_ns) recorded for this hash, or None."""
        with self._lock:
            db = self._conn()
            try:
                return db.execute("SELECT rel, size, mtime_ns FROM uploads WHERE sha256=?", (sha,)).fetchone()
            finally:
                db.close()

    def rel_for(self, sha):
        row = self.entry(sha)
        return row[0] if row else None

    def forget(self, sha=None, rel=None):
        """A deletion the PHONE asked for forgets the hash, unlike the web UI's
        trash: the photo was deliberately removed at its source, and if it comes
        back (restored from the phone's recycle bin) it must be accepted again."""
        with self._lock:
            db = self._conn()
            try:
                with db:
                    if sha:
                        db.execute("DELETE FROM uploads WHERE sha256=?", (sha,))
                    if rel:
                        db.execute("DELETE FROM uploads WHERE rel=?", (rel,))
            finally:
                db.close()


class Debounce:
    def __init__(self, fn, delay):
        self._fn, self._delay = fn, delay
        self._lock = threading.Lock()
        self._timer = None

    def poke(self):
        with self._lock:
            if self._timer is not None:
                return
            self._timer = threading.Timer(self._delay, self._fire)
            self._timer.daemon = True
            self._timer.start()

    def _fire(self):
        with self._lock:
            self._timer = None
        try:
            self._fn()
        except Exception:
            pass


class PhoneIngest:
    def __init__(self, dest_dir, state_dir, invalidate_caches, invalidate_after=INVALIDATE_AFTER,
                 trash=None):
        self.root = os.path.abspath(dest_dir)
        self.incoming = os.path.join(self.root, INCOMING)
        self.folders = FolderIndex()
        self.hashes = Hashes(os.path.join(state_dir, HASH_DB))
        self.invalidate = Debounce(invalidate_caches, invalidate_after)
        self.trash = trash or self.fallback_trash
        self._locks = {}
        self._locks_guard = threading.Lock()
        self._name_lock = threading.Lock()

    @staticmethod
    def sha_of(path):
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        return h.hexdigest()

    def locate(self, folder, name, size, sha):
        """Which file of the library is this phone file?
        Returns (status, rel): 'found' with the path relative to the root,
        'absent' (nothing like it here), 'mismatch' (same name and size, other
        content: NOT this file) or 'ambiguous' (several candidates and no hash
        to tell them apart).

        With a hash the answer rests on content, never on the name: this is
        what lets the phone delete its only copy, or the server delete a
        backup, without taking the wrong file for the right one. Without a hash
        there is no verdict at all ('ambiguous' whenever something by that name
        and size exists): one file of the same name and size is not evidence
        that it is THIS file, and the callers act by deleting.

        The hash table is believed only while the file at the recorded path is
        still the one that was hashed (same size, same mtime_ns); anything else
        is read again. The web UI's trash keeps hashes on purpose, so an entry
        can outlive its file, and another file may since have taken its path."""
        fpath = os.path.join(self.root, folder)
        names = self.folders.names(fpath, name, size)
        if not names:
            return "absent", None
        if not sha:
            return "ambiguous", None
        entry = self.hashes.entry(sha)
        for n in names:
            path = os.path.join(fpath, n)
            if entry and entry[0] == folder + "/" + n and entry[2] and self._same_file(path, entry[1], entry[2]):
                return "found", entry[0]
        for n in names:
            path = os.path.join(fpath, n)
            try:
                if self.sha_of(path) == sha:
                    rel = folder + "/" + n
                    self.hashes.add(sha, rel, size, os.stat(path).st_mtime_ns)   # next time: a table lookup
                    return "found", rel
            except OSError:
                continue
        return "mismatch", None

    @staticmethod
    def _same_file(path, size, mtime_ns):
        try:
            st = os.stat(path)
        except OSError:
            return False
        return st.st_size == size and st.st_mtime_ns == mtime_ns

    def fallback_trash(self, rels, reason):
        """Used only when the host application gives no trash of its own:
        <root>/.trash/<batch>/<rel>, the layout AtriHord's trash uses, so the
        files stay recoverable by hand. Returns the rels that moved."""
        batch = time.strftime("%Y%m%d-%H%M%S") + "-" + hashlib.sha256(os.urandom(8)).hexdigest()[:6]
        moved = []
        for rel in rels:
            src = os.path.join(self.root, *rel.split("/"))
            dst = os.path.join(self.root, ".trash", batch, *rel.split("/"))
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                os.replace(src, dst)
                moved.append(rel)
            except OSError:
                pass
        if moved:
            try:
                with open(os.path.join(self.root, ".trash", batch, "_manifest.json"), "w", encoding="utf-8") as fh:
                    json.dump({"batch": batch, "mode": "release", "deleted_at": time.time(),
                               "deleted_by": "phone app", "reason": reason, "items": moved}, fh)
            except OSError:
                pass
        return moved

    def lock_for(self, sid):
        with self._locks_guard:
            return self._locks.setdefault(sid, threading.Lock())

    def part(self, sid):
        return os.path.join(self.incoming, sid + ".part")

    def meta(self, sid):
        return os.path.join(self.incoming, sid + ".json")

    def read_meta(self, sid):
        try:
            with open(self.meta(sid), encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    def drop(self, sid):
        for p in (self.part(sid), self.meta(sid)):
            try:
                os.unlink(p)
            except OSError:
                pass

    def sweep(self):
        cutoff = time.time() - PART_TTL
        try:
            for e in os.scandir(self.incoming):
                try:
                    if e.stat().st_mtime < cutoff:
                        os.unlink(e.path)
                except OSError:
                    pass
        except OSError:
            pass

    def unique(self, dest, name):
        stem, ext = os.path.splitext(name)
        candidate, n = name, 1
        while os.path.exists(os.path.join(dest, candidate)):
            n += 1
            candidate = clean(f"{stem} ({n}){ext}", name)
        return candidate


def register(app, get_user, is_admin, dest_dir, state_dir, invalidate_caches,
             invalidate_after=INVALIDATE_AFTER, trash=None):
    """`trash(rels, reason)` moves library files (paths relative to dest_dir)
    to the host application's trash and returns the rels that moved; without
    it a simple <root>/.trash/<batch> fallback is used."""
    ing = (PhoneIngest(dest_dir, state_dir, invalidate_caches, invalidate_after, trash)
           if dest_dir else None)

    def gate():
        """None when the caller may proceed, else the response to send."""
        user = get_user()
        if not user:
            return jsonify({"error": "Unauthorized"}), 401
        if not is_admin(user):
            return jsonify({"error": "Forbidden"}), 403
        if ing is None or not os.path.isdir(ing.root):
            return jsonify({"error": "phone upload is not configured"}), 503
        return None

    log_lock = threading.Lock()

    @app.route("/api/phone/log", methods=["POST"])
    def phone_log():
        """The app's live diagnostic log: appended to
        <state_dir>/phone_logs/<user>/<yyyy-mm-dd>.log. Plain text, never
        near the photo library; size-capped and pruned after LOG_KEEP_DAYS."""
        user = get_user()
        if not user:
            return jsonify({"error": "Unauthorized"}), 401
        if not is_admin(user):
            return jsonify({"error": "Forbidden"}), 403
        body = request.get_json(silent=True) or {}
        lines = body.get("lines")
        if not isinstance(lines, list) or len(lines) > LOG_MAX_LINES:
            return jsonify({"error": f"lines: a list of at most {LOG_MAX_LINES}"}), 400
        device = clean(body.get("device"), "phone", 60)
        app_ver = clean(body.get("app"), "?", 30)
        who = clean(str(user.get("username") or "user"), "user", 60)
        folder = os.path.join(state_dir, "phone_logs", who)
        day = time.strftime("%Y-%m-%d")
        text = "".join(
            f"[{device} {app_ver}] "
            + re.sub(r"[\r\n]+", " ", str(l))[:LOG_MAX_LINE] + "\n"
            for l in lines)
        with log_lock:
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, f"{day}.log")
            try:
                if os.path.getsize(path) >= LOG_MAX_FILE:
                    os.replace(path, os.path.join(folder, f"{day}.{int(time.time())}.log"))
            except OSError:
                pass
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(text)
            cutoff = time.time() - LOG_KEEP_DAYS * 86400
            for name in os.listdir(folder):
                p = os.path.join(folder, name)
                try:
                    if name.endswith(".log") and os.path.getmtime(p) < cutoff:
                        os.remove(p)
                except OSError:
                    pass
        return jsonify({"ok": True, "written": len(lines)})

    @app.route("/api/phone/have", methods=["POST"])
    def phone_have():
        denied = gate()
        if denied:
            return denied
        files = (request.get_json(silent=True) or {}).get("files")
        if not isinstance(files, list) or len(files) > 1000:
            return jsonify({"error": "files: a list of at most 1000"}), 400
        out = []
        for f in files:
            f = f if isinstance(f, dict) else {}
            folder = clean(f.get("folder"), FOLDER_FALLBACK, 120)
            name = clean(f.get("name"), "")
            size = f.get("size")
            out.append(bool(name) and isinstance(size, int)
                       and ing.folders.has(os.path.join(ing.root, folder), name, size))
        return jsonify({"have": out})

    @app.route("/api/phone/begin", methods=["POST"])
    def phone_begin():
        denied = gate()
        if denied:
            return denied
        b = request.get_json(silent=True) or {}
        folder = clean(b.get("folder"), FOLDER_FALLBACK, 120)
        name = clean(b.get("name"), "")
        size, sha, mtime = b.get("size"), str(b.get("sha256") or "").lower(), b.get("mtime") or 0
        if not name or not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            return jsonify({"error": "bad-name-or-size"}), 400
        if os.path.splitext(name)[1].lower() not in ALLOWED_EXTENSIONS:
            return jsonify({"error": "bad-type"}), 400
        if not _SHA.match(sha):
            return jsonify({"error": "bad-sha256"}), 400
        if size > MAX_BYTES:
            return jsonify({"error": "too-large"}), 413
        # "Duplicate" means the same CONTENT is here: a hash the library has stored, or a file of this
        # name and size that hashes the same. The same name and size alone is not enough: two different
        # photos can share both (a rotation changes metadata, not the size), and answering duplicate
        # would leave one of them with no backup anywhere. The clash copy ' (2)' takes care of the name.
        if ing.hashes.known(sha):
            return jsonify({"status": "duplicate"})
        if ing.folders.has(os.path.join(ing.root, folder), name, size) \
                and ing.locate(folder, name, size, sha)[0] == "found":
            return jsonify({"status": "duplicate"})
        if shutil.disk_usage(ing.root).free - size < FREE_RESERVE:
            return jsonify({"error": "no-space"}), 507
        os.makedirs(ing.incoming, exist_ok=True)
        ing.sweep()
        sid = hashlib.sha256(f"{folder}\0{name}\0{size}\0{sha}".encode("utf-8")).hexdigest()[:32]
        with ing.lock_for(sid):
            part = ing.part(sid)
            if not os.path.exists(part):
                open(part, "wb").close()
            with open(ing.meta(sid), "w", encoding="utf-8") as fh:
                json.dump({"folder": folder, "name": name, "size": size, "sha256": sha,
                           "mtime": mtime if isinstance(mtime, int) else 0}, fh)
            have = os.path.getsize(part)
            if have > size:                      # cannot happen unless something else wrote here
                os.truncate(part, 0)
                have = 0
        return jsonify({"status": "ready", "id": sid, "offset": have})

    @app.route("/api/phone/chunk/<sid>", methods=["PUT"])
    def phone_chunk(sid):
        denied = gate()
        if denied:
            return denied
        meta = ing.read_meta(sid) if _SID.match(sid) else None
        if meta is None or not os.path.exists(ing.part(sid)):
            return jsonify({"error": "unknown-upload"}), 404
        try:
            offset = int(request.args.get("offset", ""))
        except ValueError:
            return jsonify({"error": "offset"}), 400
        length = request.content_length
        if length is None or length <= 0:
            return jsonify({"error": "content-length"}), 411
        if length > MAX_CHUNK:
            return jsonify({"error": "chunk-too-large"}), 413
        # The body is read BEFORE the lock is taken. A phone that falls off the
        # network leaves this thread waiting on a half-open connection for as
        # long as the TCP stack likes; if it held the upload's lock meanwhile,
        # the client's retry (begin, then this route again) would queue behind
        # a request nobody is sending to any more.
        body = bytearray()
        try:
            while len(body) < length:
                piece = request.stream.read(min(1 << 20, length - len(body)))
                if not piece:
                    break
                body += piece
        except Exception:
            # Werkzeug's ClientDisconnected, or a reset socket, depending on the
            # server in front of it: either way the chunk is short.
            pass
        with ing.lock_for(sid):
            part = ing.part(sid)
            try:
                have = os.path.getsize(part)
            except OSError:
                return jsonify({"error": "unknown-upload"}), 404
            if len(body) < length:               # the client went away mid-chunk: keep none of it
                return jsonify({"error": "short-body", "offset": have}), 400
            if offset != have:
                return jsonify({"error": "offset", "offset": have}), 409
            if have + length > meta["size"]:
                return jsonify({"error": "overrun", "offset": have}), 400
            with open(part, "ab") as fh:
                fh.write(body)
        return jsonify({"offset": have + length})

    @app.route("/api/phone/finish/<sid>", methods=["POST"])
    def phone_finish(sid):
        denied = gate()
        if denied:
            return denied
        meta = ing.read_meta(sid) if _SID.match(sid) else None
        if meta is None or not os.path.exists(ing.part(sid)):
            return jsonify({"error": "unknown-upload"}), 404
        with ing.lock_for(sid):
            part = ing.part(sid)
            have = os.path.getsize(part)
            if have != meta["size"]:
                return jsonify({"error": "incomplete", "offset": have}), 409
            h = hashlib.sha256()
            with open(part, "rb") as fh:
                for block in iter(lambda: fh.read(1 << 20), b""):
                    h.update(block)
            if h.hexdigest() != meta["sha256"]:
                ing.drop(sid)
                return jsonify({"error": "checksum"}), 422
            dest = os.path.join(ing.root, meta["folder"])
            os.makedirs(dest, exist_ok=True)
            with ing._name_lock:
                before = ing.folders.stamp(dest)
                name = ing.unique(dest, meta["name"])
                final = os.path.join(dest, name)
                os.replace(part, final)
                ing.folders.added(dest, name, meta["size"], before)
            stamp = meta.get("mtime") or 0
            if 0 < stamp / 1000.0 <= time.time() + 86400:
                os.utime(final, (stamp / 1000.0, stamp / 1000.0))
            ing.hashes.add(meta["sha256"], meta["folder"] + "/" + name, meta["size"], os.stat(final).st_mtime_ns)
            try:
                os.unlink(ing.meta(sid))
            except OSError:
                pass
        ing.invalidate.poke()
        return jsonify({"status": "stored", "name": name}), 201

    def parse_checks(body):
        """[(valid, folder, name, size, sha)] for a {"files": [...]} body, or None if malformed."""
        files = body.get("files")
        if not isinstance(files, list) or len(files) > MAX_CHECKS:
            return None
        out = []
        for f in files:
            f = f if isinstance(f, dict) else {}
            folder = clean(f.get("folder"), FOLDER_FALLBACK, 120)
            name = clean(f.get("name"), "")
            size = f.get("size")
            sha = str(f.get("sha256") or "").lower()
            valid = (bool(name) and isinstance(size, int) and not isinstance(size, bool)
                     and size > 0 and (not sha or bool(_SHA.match(sha))))
            out.append((valid, folder, name, size, sha))
        return out

    @app.route("/api/phone/verify", methods=["POST"])
    def phone_verify():
        """Does the library hold a file with exactly this content, in this folder
        under this name? The phone asks before it deletes ITS copy."""
        denied = gate()
        if denied:
            return denied
        checks = parse_checks(request.get_json(silent=True) or {})
        if checks is None:
            return jsonify({"error": "files: a list of at most %d" % MAX_CHECKS}), 400
        out = []
        for valid, folder, name, size, sha in checks:
            if not (valid and sha):
                out.append(False)
                continue
            status, _rel = ing.locate(folder, name, size, sha)
            out.append(status == "found")
        return jsonify({"verified": out})

    @app.route("/api/phone/remove", methods=["POST"])
    def phone_remove():
        """The user deleted these on the phone; take the library copy to the
        trash (recoverable there). Per file: removed | absent (nothing here, so
        nothing to do) | mismatch (same name and size, other content: left
        alone) | ambiguous | failed | bad."""
        denied = gate()
        if denied:
            return denied
        checks = parse_checks(request.get_json(silent=True) or {})
        if checks is None:
            return jsonify({"error": "files: a list of at most %d" % MAX_CHECKS}), 400
        results = ["bad"] * len(checks)
        plan = []
        for i, (valid, folder, name, size, sha) in enumerate(checks):
            if not valid:
                continue
            status, rel = ing.locate(folder, name, size, sha)
            if status == "found":
                plan.append((i, rel, sha))
            else:
                results[i] = status
        if plan:
            try:
                moved = set(ing.trash([rel for _i, rel, _s in plan], "deleted on the phone"))
            except Exception as exc:
                return jsonify({"error": "trash-failed", "detail": str(exc)[:200]}), 500
            for i, rel, sha in plan:
                if rel in moved:
                    results[i] = "removed"
                    ing.hashes.forget(sha or None, rel)
                else:
                    results[i] = "failed"
            ing.invalidate.poke()
        return jsonify({"results": results})

    return ing
