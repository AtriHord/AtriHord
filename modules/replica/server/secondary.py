"""The secondary's side: what is kept (Store), what has to happen (plan), the way to the primary (Client) and the
work itself (Engine).

Files of the library <id> go to <folder>/<id>/, a library of its own on this server ("replica-<id>"). Nothing outside
<folder> is ever written, and nothing is deleted that the Store does not name.
"""
import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass, field

import requests

from .common import KEY_HEADER, ORIGINAL, PROTOCOL, STEREO, Entry, ReplicaError, inside

GB = 1024 ** 3
KEEP_FREE = 2 * GB
ROOT_PREFIX = "replica-"


class Unreachable(Exception):
    """The primary does not answer: try again later, everything stays as it is."""


class Changed(Exception):
    """The file is not what the list said any more: the next list says it right."""


# ------------------------------------------------------------------ what has to happen
@dataclass
class Plan:
    fetch: list = field(default_factory=list)       # entries, in the order they are worth having
    delete: list = field(default_factory=list)      # keys
    no_room: list = field(default_factory=list)     # entries
    size: int = 0                                   # of everything kept once the plan is done


def rank(e):
    """Favourites before folders, each newest first; a 3D version right behind its file."""
    return (e.favorite_at is None, -(e.favorite_at if e.favorite_at is not None else e.mtime_ns / 1e9),
            e.root, e.path, e.variant != ORIGINAL)


def plan(wanted, have, limit, complete=True):
    """wanted: entries; have: {key: (version, size)}; limit: bytes. With an incomplete list nothing leaves for not
    being in it."""
    out = Plan()
    listed = {e.key for e in wanted}
    if not complete:
        out.size = sum(size for key, (_, size) in have.items() if key not in listed)
    kept, renewed = set(), set()
    for e in sorted(wanted, key=rank):
        source = (e.root, e.path, ORIGINAL)
        if e.variant != ORIGINAL and source not in kept:
            out.no_room.append(e)
            continue
        if out.size + e.size > limit:
            out.no_room.append(e)
            continue
        out.size += e.size
        kept.add(e.key)
        if have.get(e.key, (None,))[0] != e.version or source in renewed:
            out.fetch.append(e)
            renewed.add(e.key)
    out.delete = [key for key in have if key not in kept and (complete or key in listed)]
    return out


# ------------------------------------------------------------------ what is kept
class Store:
    """module_replica_state.sqlite: one row per copy this module made. Lost, it is rebuilt by the next comparison
    from the files that are there (Engine._adopt)."""
    VERSION = 1

    def __init__(self, path):
        self.lock = threading.RLock()
        self.note = None
        try:
            self._open(path)
        except sqlite3.DatabaseError:
            aside = "%s.broken-%d" % (path, time.time())
            self.db.close()
            os.replace(path, aside)
            self.note = "the list of copies was damaged and is being rebuilt"
            self._open(path)

    def _open(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        found = self.db.execute("PRAGMA user_version").fetchone()[0]
        if found > self.VERSION:
            raise ReplicaError("the list of copies was written by a newer version of this module")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS copies (root TEXT, path TEXT, variant TEXT, version TEXT NOT NULL,"
                        " size INTEGER NOT NULL, favorite_at REAL, PRIMARY KEY (root, path, variant)) WITHOUT ROWID")
        self.db.execute("PRAGMA user_version=%d" % self.VERSION)

    def rows(self):
        with self.lock:
            return {(r, p, v): (ver, size) for r, p, v, ver, size in
                    self.db.execute("SELECT root, path, variant, version, size FROM copies")}

    def put(self, e):
        with self.lock:
            self.db.execute("INSERT INTO copies (root, path, variant, version, size) VALUES (?,?,?,?,?) ON CONFLICT DO"
                            " UPDATE SET version=excluded.version, size=excluded.size",
                            (e.root, e.path, e.variant, e.version, e.size))

    def has(self, key):
        with self.lock:
            return self.db.execute("SELECT 1 FROM copies WHERE root=? AND path=? AND variant=?", key).fetchone() is not None

    def remove(self, key):
        with self.lock:
            self.db.execute("DELETE FROM copies WHERE root=? AND path=? AND variant=?", key)

    def favorites(self):
        """{(root, path): at} of the favourites this module set."""
        with self.lock:
            return {(r, p): at for r, p, at in self.db.execute(
                "SELECT root, path, favorite_at FROM copies WHERE variant=? AND favorite_at IS NOT NULL", (ORIGINAL,))}

    def mark_favorites(self, changes):
        with self.lock:
            self.db.execute("BEGIN")
            self.db.executemany("UPDATE copies SET favorite_at=? WHERE root=? AND path=? AND variant=?",
                                [(at, r, p, ORIGINAL) for r, p, at in changes])
            self.db.execute("COMMIT")

    def totals(self):
        with self.lock:
            n, size = self.db.execute("SELECT COUNT(CASE WHEN variant=? THEN 1 END), COALESCE(SUM(size), 0) FROM copies",
                                      (ORIGINAL,)).fetchone()
        return {"files": n, "bytes": size}


class Connection:
    """module_replica_primary.json: {"version": 1, "address", "key", "name", "folders": [{"root", "path", "name"}]}."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.data = {}
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return
        if data.get("version") != 1:
            raise ReplicaError("%s was written by a newer version of this module" % os.path.basename(path))
        self.data = data

    def save(self, **fields):
        with self.lock:
            self.data = dict(self.data, version=1, **fields)
            fd = os.open(self.path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, indent=1, ensure_ascii=False)
            os.replace(self.path + ".tmp", self.path)

    @property
    def connected(self):
        return bool(self.data.get("address") and self.data.get("key"))

    @property
    def folders(self):
        return list(self.data.get("folders") or [])


# ------------------------------------------------------------------ the way to the primary
class Client:
    def __init__(self, address, key):
        self.address = address.rstrip("/")
        self.http = requests.Session()
        self.http.headers[KEY_HEADER] = key

    def _ask(self, method, route, timeout=(10, 60), **kwargs):
        try:
            # No redirects: the key goes to this address and nowhere else.
            r = self.http.request(method, self.address + "/api/replica/" + route, timeout=timeout,
                                  allow_redirects=False, **kwargs)
        except requests.RequestException as exc:
            raise Unreachable("the primary does not answer (%s)" % type(exc).__name__)
        if r.status_code < 300:
            return r
        r.close()
        if r.status_code in (301, 302, 303, 307, 308):
            raise ReplicaError("A sign-in page or another address answers there: the proxy has to let /api/replica/ through")
        if r.status_code in (401, 403):
            raise ReplicaError("The primary does not accept this server's key")
        if r.status_code in (404, 409, 416):
            raise Changed(route)
        raise Unreachable("the primary answers with error %d" % r.status_code)

    def _json(self, method, route, **kwargs):
        try:
            with self._ask(method, route, **kwargs) as r:
                return r.json()
        except (ValueError, requests.RequestException) as exc:
            raise Unreachable("the primary's answer cannot be read (%s)" % type(exc).__name__)

    def hello(self):
        try:
            data = self._json("GET", "hello")
        except Changed:
            raise ReplicaError("There is no AtriHord with this module at that address")
        if data.get("protocol") != PROTOCOL:
            raise ReplicaError("The two servers have versions of this module that do not fit together: update both")
        return data

    def folders(self, root, path):
        return self._json("GET", "folders", params={"root": root, "path": path})

    def wait(self, since, seconds):
        return self._json("GET", "wait", params={"since": since, "seconds": int(seconds)},
                          timeout=(10, seconds + 20))["mark"]

    def report(self, status):
        self._json("PUT", "status", json=status)

    def manifest(self, selections, stereo):
        """(header, entries, end). A list without its last line was cut off and is no list."""
        header, entries, end = None, [], None
        try:
            with self._ask("POST", "manifest", json={"protocol": PROTOCOL, "selections": selections, "stereo": stereo},
                           stream=True, timeout=(10, 600)) as r:
                for line in r.iter_lines(chunk_size=1 << 16):
                    if not line:
                        continue
                    data = json.loads(line)
                    if header is None:
                        header = data
                    elif data.get("end"):
                        end = data
                    else:
                        entries.append(Entry.from_json(data))
        except (ValueError, requests.RequestException) as exc:
            raise Unreachable("the list did not arrive whole (%s)" % type(exc).__name__)
        if not header or not end or end.get("count") != len(entries):
            raise Unreachable("the list did not arrive whole")
        return header, entries, end

    def fetch(self, entry, part, dest, size, stop, progress):
        """The bytes of one file into `dest`, going on where an earlier try stopped."""
        have = os.path.getsize(dest) if os.path.exists(dest) else 0
        if have > size:
            os.remove(dest)
            have = 0
        if have < size:
            params = {"root": entry.root, "path": entry.path, "variant": entry.variant, "version": entry.version}
            if part:
                params["part"] = part
            headers = {"Accept-Encoding": "identity"}
            if have:
                headers["Range"] = "bytes=%d-" % have
            try:
                with self._ask("GET", "file", params=params, headers=headers, stream=True) as r:
                    if have and not (r.status_code == 206
                                     and r.headers.get("Content-Range", "").startswith("bytes %d-" % have)):
                        have = 0
                    progress(have)
                    with open(dest, "ab" if have else "wb") as out:
                        for block in r.iter_content(1 << 20):
                            if stop():
                                raise Unreachable("stopped")
                            out.write(block)
                            progress(len(block))
            except requests.RequestException as exc:
                raise Unreachable("the transfer broke off (%s)" % type(exc).__name__)
        else:
            progress(have)
        got = os.path.getsize(dest)
        if got > size:
            os.remove(dest)
            raise Changed(entry.path)
        if got < size:
            raise Unreachable("the transfer broke off")


# ------------------------------------------------------------------ the work
class Server:
    """What the engine needs of the server it runs in, as functions (register() fills it in; a test puts fakes here).
    stereo_put(root, path, entry, files), stereo_drop(root, path) and stereo_has(root, path) are None without the
    module 2D to 3D."""
    settings = staticmethod(dict)
    folder = staticmethod(str)
    ensure_root = staticmethod(lambda root_id, name, path: None)
    set_favorites = staticmethod(lambda account, changes: None)     # [(root, path, at or None)]
    account = staticmethod(lambda: None)
    library_changed = staticmethod(lambda: None)
    date_rescan = staticmethod(lambda: None)                        # the timeline looks for new files every few hours only
    hold = staticmethod(lambda: None)                               # a safe restart waits: start nothing new
    log = staticmethod(print)
    stereo_put = stereo_drop = stereo_has = None


class Engine:
    MIN_GAP_S = 60                  # between two comparisons that a change on the primary asked for
    SETTLE_S = 5                    # a change rarely comes alone
    WAIT_S = 50                     # one long poll; under the minute after which many proxies hang up
    BACKOFF_S = (30, 600)
    SHOW_EVERY_S = 60               # new copies appear in the lists of this server at least this often

    def __init__(self, store, connection, server, client_factory=Client):
        self.store, self.connection, self.server = store, connection, server
        self.client_factory = client_factory
        self.running = threading.Lock()
        self.stopping = threading.Event()
        self.wake = threading.Event()       # ends a pause of run()
        self.again = threading.Event()      # the selection changed: leave the rest of this copy run, compare afresh
        self.waiter = threading.Lock()
        self.mark = None                    # the primary's change mark as of the last list
        self.status = {"state": "idle", "last_ok": None, "error": None, "problems": [], "no_room": 0, "skipped": 0}
        self.progress = None

    # ---- paths
    def base(self):
        return os.path.abspath(self.server.folder())

    def target(self, root, path):
        return inside(os.path.join(self.base(), root), path)

    def _partial(self, e, part=""):
        name = hashlib.sha256("\n".join((e.root, e.path, e.variant, e.version, part)).encode()).hexdigest()[:40]
        return os.path.join(self.base(), ".partial", name)

    def _ready_base(self):
        """The folder for copies. One that was in use and is empty now is a drive that is not mounted: filling the
        disk under it would be wrong, and so would forgetting every copy."""
        base = self.base()
        if self.connection.data.get("base") == base and not os.path.isdir(os.path.join(base, ".partial")):
            raise ReplicaError("The folder for copies %s is empty or not there: is its drive connected?" % base)
        os.makedirs(os.path.join(base, ".partial"), exist_ok=True)
        if self.connection.data.get("base") != base:
            self.connection.save(base=base)
        return base

    # ---- one comparison
    def compare_now(self):
        """Something about the selection changed, or somebody asked. One that is running stops after its file; of
        several calls while it does, one comparison follows."""
        self.again.set()
        self.wake.set()

        def once():
            if not self.waiter.acquire(blocking=False):
                return
            try:
                self.running.acquire()
            finally:
                self.waiter.release()
            self.running.release()
            try:
                if self.server.settings()["enabled"] and self.connection.connected:
                    self.sync()
            except Exception as exc:
                self.server.log("comparison failed: %s" % exc)      # and in self.status, which the page shows
        threading.Thread(target=once, daemon=True, name="replica-now").start()

    def sync(self):
        """Compare and catch up once. False when one is running already."""
        if not self.running.acquire(blocking=False):
            return False
        try:
            self.again.clear()
            self.status.update(state="comparing", error=None)
            self._sync()
            self.status.update(state="idle", last_ok=time.time())
        except (Unreachable, ReplicaError) as exc:
            self.status.update(state="idle", error=str(exc))
            raise
        except OSError as exc:
            self.status.update(state="idle", error="%s: %s" % (exc.strerror or "error", exc.filename or ""))
            raise
        finally:
            self.progress = None
            self.running.release()
        return True

    def selections(self, cfg):
        if cfg["only_favorites"]:
            return [{"kind": "favorites"}]
        out = [{"kind": "favorites"}] if cfg["favorites"] else []
        return out + [{"kind": "folder", "root": f["root"], "path": f["path"]} for f in self.connection.folders]

    def _sync(self):
        cfg = self.server.settings()
        client = self.client_factory(self.connection.data["address"], self.connection.data["key"])
        stereo = bool(cfg["stereo"] and self.server.stereo_put)
        header, wanted, end = client.manifest(self.selections(cfg), stereo)
        if header.get("protocol") != PROTOCOL:
            raise ReplicaError("The two servers have versions of this module that do not fit together: update both")
        self.mark = header.get("mark")
        base = self._ready_base()

        have = self._verified()
        kept = sum(size for _, size in have.values())
        limit = min(int(cfg["max_gb"]) * GB, kept + shutil.disk_usage(base).free - KEEP_FREE)
        todo = plan(wanted, have, limit, complete=bool(end.get("complete")))
        problems = list(end.get("problems") or [])
        if self.store.note:
            problems.append(self.store.note)
            self.store.note = None

        account, ours = self.server.account(), self.store.favorites()
        marks = [(ROOT_PREFIX + r, p, None) for r, p, v in todo.delete if v == ORIGINAL and (r, p) in ours]
        if marks and account:
            self.server.set_favorites(account, marks)
        for key in todo.delete:
            self._delete(key)
        if todo.delete:
            self.server.library_changed()

        names = header.get("roots") or {}
        for root in sorted({e.root for e in todo.fetch}):
            os.makedirs(os.path.join(base, root), exist_ok=True)
            self.server.ensure_root(ROOT_PREFIX + root, "%s (copy)" % names.get(root, root), os.path.join(base, root))
        skipped = self._fetch_all(client, todo.fetch, wanted, problems)
        if todo.fetch or todo.delete:
            self.server.date_rescan()
        self._favorites(wanted, bool(end.get("complete")))
        self._tidy({self._partial(e, p) for e in todo.fetch for p in [""] + [n for n, _ in e.parts]} if skipped else set())
        self.status.update(problems=problems[:50], no_room=sum(e.variant == ORIGINAL for e in todo.no_room), skipped=skipped)
        try:
            client.report(dict(self.store.totals(), no_room=self.status["no_room"], problems=len(problems)))
        except (Unreachable, ReplicaError, Changed):
            pass

    def _verified(self):
        """The copies that are really there: one that somebody deleted here is fetched again."""
        out = {}
        for (root, path, variant), (version, size) in self.store.rows().items():
            if variant == STEREO:
                there = bool(self.server.stereo_has and self.server.stereo_has(ROOT_PREFIX + root, path))
            else:
                full = self.target(root, path)
                try:
                    there = bool(full) and os.path.getsize(full) == size
                except OSError:
                    there = False
            if there:
                out[(root, path, variant)] = (version, size)
            elif variant == STEREO or not (full and os.path.lexists(full)):
                self.store.remove((root, path, variant))
            else:                               # there, but another size: ours all the same, to be replaced
                out[(root, path, variant)] = ("changed here", size)
        return out

    def _delete(self, key):
        root, path, variant = key
        if variant == STEREO:
            if self.server.stereo_drop:
                self.server.stereo_drop(ROOT_PREFIX + root, path)
        else:
            full = self.target(root, path)
            if full:
                try:
                    os.remove(full)
                except FileNotFoundError:
                    pass
                self._remove_empty(os.path.dirname(full), os.path.join(self.base(), root))
        self.store.remove(key)

    @staticmethod
    def _remove_empty(folder, top):
        while folder.startswith(top + os.sep):
            try:
                os.rmdir(folder)
            except OSError:
                return
            folder = os.path.dirname(folder)

    def _fetch_all(self, client, entries, wanted, problems):
        """-> how many were left for the next time."""
        self.progress = p = {"files": len(entries), "done": 0, "bytes": sum(e.size for e in entries), "got": 0, "now": ""}
        if entries:
            self.status["state"] = "copying"
        skipped, shown, new = 0, time.monotonic(), False
        failed = set()

        def add(n):
            p["got"] += n
        for e in entries:
            self.server.hold()
            if self.stopping.is_set():
                raise Unreachable("stopped")
            if self.again.is_set():
                skipped += len(entries) - p["done"]
                break
            p["now"], before = e.path, p["got"]
            try:
                if e.variant != ORIGINAL and (e.root, e.path) in failed:
                    raise Changed(e.path)
                self._fetch(client, e, add)
                self.store.put(e)
                new = True
            except Changed:
                skipped += 1
                failed.add((e.root, e.path))
            except ReplicaError as exc:
                skipped += 1
                failed.add((e.root, e.path))
                problems.append(str(exc))
            p["done"] += 1
            p["got"] = before + e.size
            if new and time.monotonic() - shown > self.SHOW_EVERY_S:
                shown, new = time.monotonic(), False
                self.server.library_changed()
                self._favorites(wanted, False)
        if new:
            self.server.library_changed()
        return skipped

    def _fetch(self, client, e, progress):
        if e.variant == STEREO:
            files = {}
            for name, size in e.parts:
                files[name] = self._partial(e, name)
                client.fetch(e, name, files[name], size, self.stopping.is_set, progress)
            if not self.server.stereo_put(ROOT_PREFIX + e.root, e.path, e.info, files):
                raise ReplicaError("The 3D version of %s could not be put in place" % e.path)
            return
        full = self.target(e.root, e.path)
        if not full:
            raise ReplicaError("%s would leave the folder for copies" % e.path)
        if not self.store.has(e.key) and os.path.lexists(full):
            self._adopt(e, full)
            return
        part = self._partial(e)
        client.fetch(e, None, part, e.size, self.stopping.is_set, progress)
        try:
            os.makedirs(os.path.dirname(full), exist_ok=True)
        except (FileExistsError, NotADirectoryError):
            raise ReplicaError("%s: a file is where its folder should be" % e.path)
        os.utime(part, ns=(e.mtime_ns, e.mtime_ns))
        os.replace(part, full)

    @staticmethod
    def _adopt(e, full):
        """A file nobody noted is there already. The same one is taken over, another one is not touched."""
        st = os.lstat(full)
        if not os.path.isfile(full) or os.path.islink(full) or st.st_size != e.size \
                or abs(st.st_mtime_ns - e.mtime_ns) > 2_000_000_000:
            raise ReplicaError("%s is there already and is not a copy of the primary's file: left alone" % e.path)

    def _favorites(self, wanted, complete):
        """The primary's favourites on the copies. Only those set here are taken back: one the owner set on this
        server stays."""
        account = self.server.account()
        if not account:
            return
        rows = self.store.rows()
        ours = self.store.favorites()
        want = {(e.root, e.path): e.favorite_at for e in wanted if e.variant == ORIGINAL and e.key in rows}
        changes = [(r, p, at) for (r, p), at in want.items() if at is not None and ours.get((r, p)) != at]
        changes += [(r, p, None) for (r, p) in ours if want.get((r, p), 0 if not complete else None) is None]
        if changes:
            self.server.set_favorites(account, [(ROOT_PREFIX + r, p, at) for r, p, at in changes])
            self.store.mark_favorites(changes)

    def _tidy(self, keep):
        folder = os.path.join(self.base(), ".partial")
        for name in os.listdir(folder):
            full = os.path.join(folder, name)
            if full not in keep:
                os.remove(full)

    # ---- all the time
    def run(self):
        """The module's thread: compare when it is time, else listen for the primary."""
        due, last, wait = 0.0, 0.0, self.BACKOFF_S[0]
        while not self.stopping.is_set():
            cfg = self.server.settings()
            if self.wake.is_set():
                self.wake.clear()
                due = 0.0
            if not cfg["enabled"] or not self.connection.connected:
                self.status["state"] = "off"
                self.wake.wait(30)
                continue
            now = time.monotonic()
            try:
                if now >= due:
                    self.server.hold()
                    self.sync()
                    last = time.monotonic()
                    due = last + (self.MIN_GAP_S if self.status["skipped"] else int(cfg["every_min"]) * 60)
                else:
                    client = self.client_factory(self.connection.data["address"], self.connection.data["key"])
                    mark = client.wait(self.mark or "", max(1, min(self.WAIT_S, due - now)))
                    if mark != self.mark:
                        self.mark = mark
                        self.wake.wait(self.SETTLE_S)
                        due = min(due, max(time.monotonic(), last + self.MIN_GAP_S))
                        if due > time.monotonic():      # nothing to listen for until then
                            self.wake.wait(due - time.monotonic())
                wait = self.BACKOFF_S[0]
                self.status["error"] = None
            except Exception as exc:
                if not isinstance(exc, (Unreachable, ReplicaError)):
                    self.server.log("comparison failed: %s: %s" % (type(exc).__name__, exc))
                self.status["error"] = str(exc)
                if self.wake.wait(wait):
                    continue
                # Reachable again after a while away: the marks of before say nothing about what was missed.
                due, wait = 0.0, min(wait * 2, self.BACKOFF_S[1])

    def stop(self):
        self.stopping.set()
        self.wake.set()
