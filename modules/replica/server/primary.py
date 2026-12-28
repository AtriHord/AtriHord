"""The primary's side: what a selection holds, the wake-up, and the devices that may ask.

A new kind of selection is one class with `kind` and entries(), added to SELECTORS.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

from .common import ORIGINAL, STEREO, Entry, ReplicaError, safe_path


class Library:
    """What the selectors need of the server, as functions: roots(user) -> {id: folder}, favorites(user) ->
    {root: {path: at}}, hidden(name), stereo() -> {(root, path): {"folder", "names", "created", "source": (size, mtime_ns), "info"}}."""

    def __init__(self, roots, favorites, hidden, stereo=lambda: {}):
        self.roots, self.favorites, self.hidden, self.stereo = roots, favorites, hidden, stereo


class Listing:
    """One run over a user's library. `problems` not empty = the list is incomplete, and nobody may take "not in
    the list" for "gone"."""

    def __init__(self, library, user, with_3d=False):
        self.library = library
        self.roots = library.roots(user)
        self.favorites = library.favorites(user)
        self.stereo = library.stereo() if with_3d else {}
        self.problems = []
        self._base_ok = {}

    def problem(self, text):
        if text not in self.problems and len(self.problems) < 50:
            self.problems.append(text)

    def base(self, root):
        """The library's folder, or None (and a problem) while it is not there. An empty one counts as not there: that
        is what the folder of a drive that is not mounted looks like."""
        if root not in self._base_ok:
            path = self.roots.get(root)
            try:
                with os.scandir(path) as it:
                    self._base_ok[root] = path if next(it, None) else None
            except (OSError, TypeError):
                self._base_ok[root] = None
        if self._base_ok[root] is None:
            self.problem("the library %s cannot be read on the primary" % root)
        return self._base_ok[root]

    def file(self, root, base, rel):
        """The entries of one file: itself, and its 3D version."""
        try:
            st = os.stat(os.path.join(base, *rel.split("/")))
        except FileNotFoundError:
            return
        except OSError as exc:
            self.problem("%s cannot be read on the primary (%s)" % (rel, exc.strerror))
            return
        if not st.st_size:              # an empty file marks a deleted download
            return
        at = (self.favorites.get(root) or {}).get(rel)
        version = "%d-%d" % (st.st_size, st.st_mtime_ns)
        yield Entry(root, rel, st.st_size, st.st_mtime_ns, version, favorite_at=at)
        made = self.stereo.get((root, rel))
        if made and tuple(made["source"]) == (st.st_size, st.st_mtime_ns):      # else made of an older file
            try:
                parts = [[n, os.path.getsize(os.path.join(made["folder"], n))] for n in made["names"]]
            except OSError:
                return
            yield Entry(root, rel, sum(s for _, s in parts), st.st_mtime_ns, "%s|%s" % (made["created"], version),
                        variant=STEREO, favorite_at=at, parts=parts, info=made["info"])


def companions(rel):
    """Files a listing hides that belong to another one: the frame times beside an animation archive."""
    return [rel[:-4] + ".js"] if rel.lower().endswith(".zip") else []


class Favorites:
    kind = "favorites"

    @staticmethod
    def entries(listing, args):
        for root, paths in listing.favorites.items():
            if root not in listing.roots or not paths:
                continue
            base = listing.base(root)
            if base is None:
                continue
            for rel in list(paths):
                if safe_path(rel) and os.path.isfile(os.path.join(base, *rel.split("/"))):
                    for one in [rel] + companions(rel):
                        yield from listing.file(root, base, one)


class Folder:
    kind = "folder"

    @staticmethod
    def entries(listing, args):
        root, top = str(args.get("root") or ""), str(args.get("path") or "").strip("/")
        if root not in listing.roots or (top and not safe_path(top)):
            listing.problem("the library %s is not there on the primary" % root)
            return
        base = listing.base(root)
        if base is None:
            return
        start = os.path.join(base, *top.split("/")) if top else base
        if not os.path.isdir(start):
            listing.problem("the folder %s is not there on the primary" % top)
            return

        def unreadable(exc):
            listing.problem("%s cannot be read on the primary" % (exc.filename or top))
        for folder, dirs, files in os.walk(start, onerror=unreadable):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            rel_dir = os.path.relpath(folder, base).replace(os.sep, "/")
            prefix = "" if rel_dir == "." else rel_dir + "/"
            shown = {one for name in files for one in companions(name)}
            for name in sorted(files):
                if listing.library.hidden(name) and name not in shown:
                    continue
                if safe_path(prefix + name):
                    yield from listing.file(root, base, prefix + name)


SELECTORS = {s.kind: s for s in (Favorites, Folder)}


def select(listing, selections):
    """Every entry of the selections, each once."""
    seen = set()
    for sel in selections:
        kind = SELECTORS.get(sel.get("kind") if isinstance(sel, dict) else None)
        if kind is None:
            listing.problem("this primary does not know the selection %r" % (sel,))
            continue
        for entry in kind.entries(listing, sel):
            if entry.key not in seen:
                seen.add(entry.key)
                yield entry


def manifest_lines(listing, selections, header):
    """The list as lines of JSON. The last line says that it is the last: a list that was cut off has none."""
    yield json.dumps(dict(header, roots={r: header["names"].get(r, r) for r in listing.roots}, names=None)) + "\n"
    count = 0
    try:
        for entry in select(listing, selections):
            count += 1
            yield json.dumps(entry.as_json(), ensure_ascii=False) + "\n"
    except Exception as exc:                    # the answer has begun: it can only say so at its end
        listing.problem("the primary could not finish the list: %s" % exc)
    yield json.dumps({"end": True, "count": count, "complete": not listing.problems,
                      "problems": listing.problems}) + "\n"


class Changes:
    """A number that goes up whenever the library or a favourite changes. The mark names this process too, so that a
    secondary asks again after a restart."""

    def __init__(self):
        self._boot = secrets.token_hex(4)
        self._n = 0
        self._cond = threading.Condition()

    def mark(self):
        return "%s:%d" % (self._boot, self._n)

    def bump(self, *_ignored):
        with self._cond:
            self._n += 1
            self._cond.notify_all()

    def wait(self, since, timeout):
        with self._cond:
            self._cond.wait_for(lambda: self.mark() != since, timeout)
            return self.mark()


class Devices:
    """module_replica_devices.json: {"version": 1, "devices": {id: {label, user, key_sha256, created, seen, status}}}.
    The keys are this module's own and open its routes only; of a key only the hash is kept."""
    SEEN_EVERY_S = 60

    def __init__(self, path, clock=time.time):
        self.path, self.clock = path, clock
        self._lock = threading.Lock()
        self._devices = {}
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return
        if data.get("version") != 1:
            raise ReplicaError("%s was written by a newer version of this module" % os.path.basename(path))
        self._devices = data["devices"]

    def _save(self):
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "devices": self._devices}, fh, indent=1, ensure_ascii=False)
        os.replace(tmp, self.path)

    def add(self, label, user):
        label = str(label or "").strip()
        if not label or len(label) > 40:
            raise ReplicaError("Give the secondary a name of 1-40 characters")
        with self._lock:
            if any(d["label"].casefold() == label.casefold() for d in self._devices.values()):
                raise ReplicaError("There is a secondary called %s already" % label)
            key, did = secrets.token_urlsafe(32), secrets.token_hex(6)
            self._devices[did] = {"label": label, "user": user, "key_sha256": hashlib.sha256(key.encode()).hexdigest(),
                                  "created": self.clock(), "seen": None, "status": None}
            self._save()
        return did, key

    def remove(self, did):
        with self._lock:
            gone = self._devices.pop(did, None)
            if gone:
                self._save()
        return bool(gone)

    def by_key(self, key):
        """(id, device) of a key, or None."""
        digest = hashlib.sha256((key or "").encode("utf-8", "replace")).hexdigest()
        with self._lock:
            hit = None
            for did, d in self._devices.items():
                if hmac.compare_digest(d["key_sha256"], digest):
                    hit = (did, d)
            if hit and self.clock() - (hit[1]["seen"] or 0) > self.SEEN_EVERY_S:
                hit[1]["seen"] = self.clock()
                self._save()
            return (hit[0], dict(hit[1])) if hit else None

    def report(self, did, status):
        with self._lock:
            if did in self._devices:
                self._devices[did].update(status=status, seen=self.clock())
                self._save()

    def listing(self):
        with self._lock:
            return [{"id": did, "label": d["label"], "user": d["user"], "created": d["created"], "seen": d["seen"],
                     "status": d["status"]} for did, d in self._devices.items()]
