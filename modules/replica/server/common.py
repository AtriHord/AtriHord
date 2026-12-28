"""What the two sides of the module say to each other: the entry of the list, and the names in it."""
import os
import re
from dataclasses import asdict, dataclass, field

PROTOCOL = 1                    # of the list and the routes; a server that speaks another one is refused with a message
ORIGINAL, STEREO = "original", "3d"
KEY_HEADER = "X-Replica-Key"
ROOT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
PART_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}\.[a-z0-9]{1,5}$")


class ReplicaError(Exception):
    """Something to show the owner, in words."""


@dataclass(slots=True)
class Entry:
    """One thing a secondary may keep. `version` says whether a copy is still the same: it is compared, never read.
    A variant that is several files (3D: picture, depth, facts) lists them in `parts` as [name, size]."""
    root: str
    path: str
    size: int
    mtime_ns: int
    version: str
    variant: str = ORIGINAL
    favorite_at: float | None = None
    parts: list = field(default_factory=list)
    info: dict = field(default_factory=dict)

    @property
    def key(self):
        return (self.root, self.path, self.variant)

    def as_json(self):
        return {k: v for k, v in asdict(self).items() if v not in (None, [], {})}

    @classmethod
    def from_json(cls, data):
        """Checked: a path of the list becomes a path on this disk."""
        try:
            e = cls(root=str(data["root"]), path=str(data["path"]), size=int(data["size"]),
                    mtime_ns=int(data["mtime_ns"]), version=str(data["version"]),
                    variant=str(data.get("variant") or ORIGINAL),
                    favorite_at=None if data.get("favorite_at") is None else float(data["favorite_at"]),
                    parts=[[str(n), int(s)] for n, s in data.get("parts") or []], info=dict(data.get("info") or {}))
        except (KeyError, TypeError, ValueError) as exc:
            raise ReplicaError("an entry of the list cannot be read: %s" % exc)
        if (not ROOT_ID_RE.match(e.root) or not safe_path(e.path) or e.size < 0
                or any(not PART_RE.match(n) or s < 0 for n, s in e.parts)):
            raise ReplicaError("the list holds a name that is not allowed: %r" % e.path[:200])
        return e


def safe_path(rel):
    """A relative path that stays inside its library and names nothing hidden (the trash is a dot folder)."""
    if not rel or len(rel) > 4000 or "\\" in rel or any(ord(c) < 32 for c in rel):
        return False
    return all(part and not part.startswith(".") for part in rel.split("/"))


def inside(base, rel):
    """base/rel, or None when a link on the way leads out of base."""
    if not safe_path(rel):
        return None
    full = os.path.join(base, *rel.split("/"))
    real, top = os.path.realpath(os.path.dirname(full)), os.path.realpath(base)
    return full if real == top or real.startswith(top + os.sep) else None
