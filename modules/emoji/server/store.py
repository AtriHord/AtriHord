"""The list of emojis: in memory, written whole after every change (to a second file that then takes its place)."""
import json
import os
import secrets
import threading
import time

ID_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"
ID_LENGTH = 12


class Store:
    """Entries by id. Keys that begin with "_" are the server's own and never leave it. Everything that reads or
    changes more than one field does it under `lock`."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.entries, self.gone, self.revs, self.jobs = {}, set(), {}, {}
        # Part of the ETag: a list that was lost and begun again must not look like the one a client holds.
        self.epoch = secrets.token_hex(4)
        self._by_content = {}
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return
        # A list that cannot be read stops the module: starting empty would write over it.
        self.entries, self.gone = data["entries"], set(data["gone"])
        self.revs, self.jobs, self.epoch = data["revs"], data["jobs"], data["epoch"]
        self._by_content = {(e["owner"], e["sha256"]): i for i, e in self.entries.items()}

    def save(self):
        with self.lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"epoch": self.epoch, "revs": self.revs, "entries": self.entries,
                           "gone": sorted(self.gone), "jobs": self.jobs}, fh, ensure_ascii=False, separators=(",", ":"))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)

    def new_id(self):
        while True:
            new = "".join(secrets.choice(ID_ALPHABET) for _ in range(ID_LENGTH))
            if new not in self.entries and new not in self.gone:
                return new

    def by_content(self, owner, sha256):
        with self.lock:
            return self.entries.get(self._by_content.get((owner, sha256)))

    def holder_of(self, owner, name, but=None):
        """The id of the owner's other entry of this name, or None."""
        if not name:
            return None
        with self.lock:
            return next((i for i, e in self.entries.items() if i != but and e["owner"] == owner and e["name"] == name), None)

    def _changed(self, owner):
        self.revs[owner] = self.revs.get(owner, 0) + 1

    def add(self, entry):
        with self.lock:
            entry["id"] = self.new_id()
            entry["added"] = entry["updated"] = time.time()
            self.entries[entry["id"]] = entry
            self._by_content[(entry["owner"], entry["sha256"])] = entry["id"]
            self._changed(entry["owner"])
            self.save()
            return entry

    def update(self, eid, fields, save=True):
        """True when something was different. "updated" is for what a client sees."""
        with self.lock:
            entry = self.entries.get(eid)
            if entry is None:
                return False
            new = {k: v for k, v in fields.items() if k not in entry or entry[k] != v}
            if not new:
                return False
            entry.update(new)
            if any(not k.startswith("_") for k in new):
                entry["updated"] = time.time()
                self._changed(entry["owner"])
            if save:
                self.save()
            return True

    def remove(self, eid):
        with self.lock:
            entry = self.entries.pop(eid)
            self._by_content.pop((entry["owner"], entry["sha256"]), None)
            self.gone.add(eid)
            self._changed(entry["owner"])
            self.save()

    @staticmethod
    def public(entry):
        return {k: v for k, v in entry.items() if not k.startswith("_")}

    def listing(self, owner):
        """(rev, entries, etag) of one account."""
        with self.lock:
            rev = self.revs.get(owner, 0)
            entries = [self.public(e) for e in self.entries.values() if e["owner"] == owner]
        entries.sort(key=lambda e: (e["added"], e["id"]))
        return rev, entries, "%s-%d-%s" % (self.epoch, rev, owner.encode("utf-8").hex())
