"""The files the rules are asked about, as columns: what rules.py reads.

    table.n                     how many files
    table.ids                   their ids in the AI index, rising
    table.tagged                bool: the tagger has looked at it
    table.tag(name)             (places, p): the files that carry it, places rising
    table.number(fact)          (numbers, known)
    table.choice(fact)          (code per file, names); code -1 = not known
    table.flag(fact, name)      (bool, known); known None = always known

Library is the real thing: the whole AI index, or the few files asked for. Each column is read when a rule asks for it
and kept, because the library has 1.3 million files and 21 million tag rows and a rule looks at a handful of tags: a tag
comes through the index on tags, not by reading every file's. Given is a table of what the caller already has: the
label statistics judge files by the tags they had when they were labelled.

Nothing here writes, and nothing here opens a media file.
"""
from __future__ import annotations

import os
import pathlib
import re
import sqlite3
import time

import numpy as np

import media_ai
import media_dates

PROFILE_PATH = re.compile(r"^(?P<source>[^/]+)/(?P<handle>@[^/]+)/")
DAY, MB = 86400.0, 1e6
MEASURED = ("width", "height", "short_side", "shape", "duration")
# What a label keeps of a file besides its tags (media_review.record_label).
KEPT = ("faces", "text_length", "width", "height", "duration", "size_mb", "age_days", "copies")
FEW = 900                       # sqlite takes at least 999 values in one question


def account_of(path):
    m = PROFILE_PATH.match(path or "")
    return m.group("source") + "/" + m.group("handle") if m else None


def measured(entry):
    """{fact: number} of one entry of the dimensions store, [width, height, size, fps?, seconds?]."""
    out = {}
    if entry and entry[0] and entry[1] and entry[0] > 0 and entry[1] > 0:
        w, h = float(entry[0]), float(entry[1])
        out.update(width=w, height=h, short_side=min(w, h), shape=w / h)
    if entry and len(entry) > 4 and entry[4] is not None:
        out["duration"] = float(entry[4])
    return out


class Words:
    """Names as numbers: a column of short texts at four bytes a file."""

    def __init__(self):
        self.names, self._codes = [], {}

    def code(self, name):
        if name is None:
            return -1
        got = self._codes.get(name)
        if got is None:
            got = self._codes[name] = len(self.names)
            self.names.append(name)
        return got


def _rating(table):
    """Content levels as the content filter has them (media_ai.content_levels), on this table's own tag columns."""
    level = np.full(table.n, -1, dtype=np.int8)
    for name, value in media_ai.RATING_LEVELS.items():
        at, _p = table.tag(name)
        level[at] = np.maximum(level[at], value)
    for names, value in ((media_ai.NUDITY_TAGS, 2), (media_ai.SEX_TAGS, 3)):
        for name in names:
            at, p = table.tag(name)
            at = at[p >= media_ai.CONTENT_MARKER_MIN_P]
            level[at] = np.maximum(level[at], value)
    return level


class World:
    """What the server knows besides the AI index. Filled by the module's register(); the checks fill in their own.

    base_dir; dimensions(): something with get("root|path"); favourites(): {(root, path), ...} of every account;
    share_test(): a function (root, path) -> bool for the links that work now."""

    def __init__(self, base_dir, dimensions, favourites, share_test):
        self.base_dir, self.dimensions = base_dir, dimensions
        self.favourites, self.share_test = favourites, share_test


class Library:
    def __init__(self, conn, world, shapes, ids=None):
        """shapes: media_review.profile_shapes(conn). ids: only these files (at most FEW); None = the whole index."""
        self.conn, self.world, self.shapes = conn, world, shapes
        self.few = None if ids is None else sorted({int(i) for i in ids})
        if self.few is not None and len(self.few) > FEW:
            raise ValueError("at most %d files by id" % FEW)
        self.at = time.time()
        self._tags, self._numbers, self._choices, self._flags = {}, {}, {}, {}
        self._all_tags = self._kinds = None
        self.answered = {}              # rules.applies(): which files each rule applies to, by the rule's fingerprint
        self._categories = media_ai.tag_categories(conn)
        roots, sources, accounts = Words(), Words(), Words()
        cols = [[] for _ in range(7)]
        self.names = [] if self.few is not None else None       # the paths themselves only for a few files
        self.music = 0                                          # tagged music, which no rule is about
        for mid, root, path, kind, tagged, size in self._rows(
                "SELECT m.id, m.root, m.path, m.kind, m.tags IS NOT NULL AND m.tags != '', m.size FROM media m"
                " WHERE m.trashed IS NULL%s ORDER BY m.id"):
            if kind == "audio":
                self.music += bool(tagged)
                continue
            head, slash, _rest = path.partition("/")
            for col, value in zip(cols, (mid, roots.code(root), sources.code(head if slash else None),
                                         accounts.code(account_of(path)), 1 if kind == "video" else 0,
                                         bool(tagged), -1 if size is None else size)):
                col.append(value)
            if self.names is not None:
                self.names.append((root, path))
        self.ids = np.array(cols[0], dtype=np.int64)
        self.n = len(self.ids)
        self.tagged = np.array(cols[5], dtype=bool)
        self.roots, self.sources, self.accounts = roots.names, sources.names, accounts.names
        self._choices["library"] = (np.array(cols[1], dtype=np.int32), roots.names)
        # A file that lies in no folder has no source, which is an answer: the name "" stands for it.
        source = np.array(cols[2], dtype=np.int32)
        self._choices["source"] = (np.where(source < 0, len(sources.names), source), sources.names + [""])
        self.account = np.array(cols[3], dtype=np.int32)
        self._choices["media"] = (np.array(cols[4], dtype=np.int8), ["image", "video"])
        size = np.array(cols[6], dtype=np.float64)
        self._numbers["size_mb"] = (size / MB, size >= 0)
        self.alive = np.ones(self.n, dtype=bool)
        self.decided = np.zeros(self.n, dtype=bool)
        self.refresh()

    # ---- reading
    def _rows(self, sql, args=(), column="m.id", conn=None):
        """Rows of a question about files; its %s takes the condition for the few, if this is a table of few."""
        few = "" if self.few is None else " AND %s IN (%s)" % (column, ",".join("?" * len(self.few)))
        cur = (conn or self.conn).cursor()
        cur.row_factory = None                  # millions of Row objects would be most of the work
        return cur.execute(sql % few, tuple(args) + tuple(self.few or ()))

    def places(self, ids):
        """(places, which of the ids they are) of the ids that are in this table."""
        ids = np.asarray(ids, dtype=np.int64)
        if not self.n or not len(ids):
            return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
        at = np.searchsorted(self.ids, ids)
        here = np.flatnonzero((at < self.n) & (self.ids[np.minimum(at, self.n - 1)] == ids))
        return at[here], here

    def _where(self, ids):
        out = np.zeros(self.n, dtype=bool)
        out[self.places(list(ids))[0]] = True
        return out

    def _column(self, pairs):
        """(numbers, known) from (id, number) pairs."""
        pairs = [(i, v) for i, v in pairs if v is not None]
        out, known = np.zeros(self.n), np.zeros(self.n, dtype=bool)
        if pairs:
            at, here = self.places([i for i, _ in pairs])
            out[at] = np.array([v for _, v in pairs], dtype=np.float64)[here]
            known[at] = True
        return out, known

    def each_name(self):
        """(id, root, path) of every file. The path index answers it, the media table is not read."""
        if self.names is not None:
            return [(i, root, path) for i, (root, path) in zip(self.ids.tolist(), self.names)]
        return self._rows("SELECT m.id, m.root, m.path FROM media m WHERE 1%s")

    def refresh(self, records=True):
        """What changes under a table that is kept: the trash, a person's decisions, and (records) favourites and
        shares."""
        # The other way round for the whole library: far fewer files are in the trash than not.
        self.alive = ~self._where(r[0] for r in self._rows("SELECT m.id FROM media m WHERE m.trashed IS NOT NULL%s"))
        self.decided = self._where(r[0] for r in self._rows(
            "SELECT s.media_id FROM suggestions s WHERE s.state != 'pending'%s", column="s.media_id"))
        if records:
            self._forget("favourite", "shared")

    def _forget(self, *facts):
        for key in [k for k in self._flags if k[0] in facts]:
            del self._flags[key]
        self.answered.clear()

    def reshape(self, shapes):
        """Accounts were marked or excused differently."""
        self.shapes, self._kinds = shapes, None
        self._forget("excused")

    # ---- columns
    def tag(self, name):
        got = self._tags.get(name)
        if got is None:
            if self.few is not None:
                got = self._few_tags().get(name) or ([], [])
                got = (np.array(got[0], dtype=np.int64), np.array(got[1], dtype=np.float64))
            else:
                holes = ",".join("?" * len(self._categories))
                cur = self.conn.cursor()
                cur.row_factory = None
                rows = cur.execute("SELECT media_id, p FROM media_tags WHERE category IN (%s) AND tag = ?"
                                   " ORDER BY media_id" % holes, (*self._categories, name)).fetchall()
                at, here = self.places([r[0] for r in rows])
                got = (at.astype(np.int32), np.array([r[1] or 0.0 for r in rows], dtype=np.float64)[here])
            self._tags[name] = got
        return got

    def _few_tags(self):
        if self._all_tags is None:
            self._all_tags = {}
            place = {mid: i for i, mid in enumerate(self.ids.tolist())}
            for mid, tag, p in self._rows("SELECT t.media_id, t.tag, t.p FROM media_tags t WHERE 1%s"
                                          " ORDER BY t.media_id", column="t.media_id"):
                if mid in place:
                    at, ps = self._all_tags.setdefault(tag, ([], []))
                    at.append(place[mid])
                    ps.append(p or 0.0)
        return self._all_tags

    def number(self, fact):
        if fact not in self._numbers:
            if fact in MEASURED:
                self._measure()
            else:
                self._numbers[fact] = getattr(self, "_read_" + fact)()
        return self._numbers[fact]

    def _measure(self):
        store = self.world.dimensions()
        columns = {fact: ([], []) for fact in MEASURED}
        for mid, root, path in self.each_name():
            for fact, value in measured(store.get(root + "|" + path)).items():
                columns[fact][0].append(mid)
                columns[fact][1].append(value)
        for fact, (ids, numbers) in columns.items():
            self._numbers[fact] = self._column(zip(ids, numbers))

    def _read_faces(self):
        count, _ = self._column(self._rows(
            "SELECT f.media_id, COUNT(*) FROM faces f WHERE 1%s GROUP BY f.media_id", column="f.media_id"))
        return count, self._looked_at("face_model")

    def _looked_at(self, model):
        return self._where(r[0] for r in self._rows("SELECT m.id FROM media m WHERE m." + model + " IS NOT NULL%s"))

    def _read_text_length(self):
        return self._column(self._rows(
            "SELECT m.id, LENGTH(TRIM(COALESCE(m.ocr, ''))) FROM media m WHERE m.ocr_model IS NOT NULL%s"))

    def _read_copies(self):
        own = list(self._rows("SELECT m.id, m.ino FROM media m WHERE m.ino IS NOT NULL AND m.trashed IS NULL%s"))
        if self.few is None:
            count = {}
            for _mid, ino in own:
                count[ino] = count.get(ino, 0) + 1
        else:
            count = {ino: self.conn.execute("SELECT COUNT(*) FROM media WHERE ino = ? AND trashed IS NULL",
                                            (ino,)).fetchone()[0] for _mid, ino in own}
        return self._column((mid, count[ino] - 1) for mid, ino in own)

    def _read_age_days(self):
        dates = os.path.join(self.world.base_dir, media_dates.DB_NAME)
        if not os.path.isfile(dates):
            return np.zeros(self.n), np.zeros(self.n, dtype=bool)
        # A connection of its own, both files read-only: the join walks two indexes that are sorted alike.
        both = sqlite3.connect("file::memory:", uri=True)
        try:
            for name, path in (("ai", media_ai.store_path(self.world.base_dir)), ("dates", dates)):
                both.execute("ATTACH DATABASE ? AS " + name, (pathlib.Path(path).resolve().as_uri() + "?mode=ro",))
            ts, known = self._column(self._rows(
                "SELECT m.id, d.ts FROM ai.media m JOIN dates.dates d ON d.root = m.root AND d.path = m.path WHERE 1%s",
                conn=both))
        finally:
            both.close()
        return np.maximum(0.0, (self.at - ts) / DAY) * known, known

    def choice(self, fact):
        if fact == "account_kind":
            if self._kinds is None:
                names = ["cosplayer", "anime", "mixed", "none"]
                of = [self._shape(a).get("kind") for a in self.accounts] + [None]
                codes = np.array([names.index(k) if k in names else 3 for k in of], dtype=np.int8)
                self._kinds = (codes[self.account], names)     # -1, no account, is the last one: none
            return self._kinds
        if fact == "rating" and fact not in self._choices:
            self._choices[fact] = (_rating(self), ["general", "sensitive", "nudity", "sex"])
        return self._choices[fact]

    def _shape(self, account):
        source, _, handle = account.partition("/")
        return self.shapes.get((source, handle)) or {}

    def flag(self, fact, name):
        key = (fact, name)
        if key not in self._flags:
            self._flags[key] = getattr(self, "_flag_" + fact)(name)
        return self._flags[key]

    def _flag_account(self, name):
        """ "twitter/@name", or "@name" at any source."""
        hit = [i for i, a in enumerate(self.accounts) if a.casefold() == name.casefold()
               or a.partition("/")[2].casefold() == name.casefold()]
        return np.isin(self.account, hit), None

    def _flag_excused(self, name):
        hit = [i for i, a in enumerate(self.accounts) if name in (self._shape(a).get("exempt") or ())]
        return np.isin(self.account, hit), None

    def _flag_folder(self, name):
        below = name + "/"
        if self.names is not None:
            return np.array([p.startswith(below) for _r, p in self.names], dtype=bool), None
        ids = []
        for root in self.roots:                 # each a range of the path index; "0" is what follows "/"
            ids += [r[0] for r in self._rows("SELECT m.id FROM media m WHERE m.root = ? AND m.path >= ? AND m.path < ?%s",
                                             (root, below, name + "0"))]
        return self._where(ids), None

    def _flag_name(self, name):
        name = name.casefold()
        return self._where(i for i, _r, p in self.each_name() if name in p.rsplit("/", 1)[-1].casefold()), None

    def _flag_person(self, name):
        return self._where(r[0] for r in self._rows(
            "SELECT DISTINCT f.media_id FROM faces f WHERE f.cluster_id IN (SELECT id FROM clusters"
            " WHERE merged_into IS NULL AND TRIM(COALESCE(name, '')) = ?)%s", (name,), column="f.media_id")), \
            self._looked_at("face_model")

    def _flag_text(self, name):
        return self._where(media_ai.search_ranked_ids(self.conn, name, "ocr")), self._looked_at("ocr_model")

    def _flag_favourite(self, _name):
        mine = self.world.favourites()
        if self.names is not None:
            return np.array([pair in mine for pair in self.names], dtype=bool), None
        return self._where(media_ai.ids_for_paths(self.conn, mine)), None

    def _flag_shared(self, _name):
        test = self.world.share_test()
        if test is None:
            return np.zeros(self.n, dtype=bool), None
        return self._where(i for i, root, path in self.each_name() if test(root, path)), None

    def paths(self, places):
        """[(root, path)] of the files at these places."""
        if self.names is not None:
            return [self.names[i] for i in places]
        out = {}
        ids = [int(self.ids[i]) for i in places]
        for k in range(0, len(ids), FEW):
            part = ids[k:k + FEW]
            out.update((r[0], (r[1], r[2])) for r in self.conn.execute(
                "SELECT id, root, path FROM media WHERE id IN (%s)" % ",".join("?" * len(part)), part))
        return [out.get(i) for i in ids]

    def facts(self):
        """{id: {fact: value}}: what a label keeps, for a table of few files. Only what is known."""
        out = {mid: {"media": "video" if v else "image"} for mid, v in
               zip(self.ids.tolist(), self._choices["media"][0].tolist())}
        for fact in KEPT:
            numbers, known = self.number(fact)
            for i in np.flatnonzero(known).tolist():
                out[int(self.ids[i])][fact] = round(float(numbers[i]), 3)
        for fact in ("favourite", "shared"):
            for i, yes in enumerate(self.flag(fact, None)[0].tolist()):
                out[int(self.ids[i])][fact] = yes
        return out


class Given:
    """Files that are not looked up: [{"path", "tags": {name: p}, "kind", "exempt", "facts": {...}}, ...].
    What is not given is not known."""

    def __init__(self, files):
        self.files, self.n, self.answered = files, len(files), {}
        self.ids = np.arange(self.n, dtype=np.int64)
        self.tagged = np.ones(self.n, dtype=bool)
        self._by_tag = {}
        for i, f in enumerate(files):
            for name, p in (f.get("tags") or {}).items():
                at, ps = self._by_tag.setdefault(name, ([], []))
                at.append(i)
                ps.append(p or 0.0)

    def tag(self, name):
        at, p = self._by_tag.get(name) or ([], [])
        return np.array(at, dtype=np.int64), np.array(p, dtype=np.float64)

    def _fact(self, fact):
        """One recorded fact of every file, None where there is none."""
        out = []
        for f in self.files:
            facts = f.get("facts") or {}
            if fact in ("short_side", "shape"):
                w, h = facts.get("width"), facts.get("height")
                out.append(None if not w or not h else min(w, h) if fact == "short_side" else w / h)
            else:
                out.append(facts.get(fact))
        return out

    def number(self, fact):
        got = self._fact(fact)
        return np.array([0.0 if v is None else v for v in got], dtype=np.float64), np.array([v is not None for v in got], dtype=bool)

    def choice(self, fact):
        words = Words()
        if fact == "rating":
            return _rating(self), ["general", "sensitive", "nudity", "sex"]
        if fact == "account_kind":
            values = [f.get("kind") or "none" for f in self.files]
        elif fact == "source":
            values = [f["path"].partition("/")[0] if "/" in f["path"] else "" for f in self.files]
        elif fact == "library":
            values = [f.get("root") for f in self.files]
        else:
            values = self._fact(fact)
        return np.array([words.code(v) for v in values], dtype=np.int32), words.names

    def flag(self, fact, name):
        always = None
        if fact == "excused":
            hits = [name in (f.get("exempt") or ()) for f in self.files]
        elif fact == "account":
            of = [(account_of(f["path"]) or "").casefold() for f in self.files]
            hits = [bool(a) and name.casefold() in (a, a.partition("/")[2]) for a in of]
        elif fact == "folder":
            hits = [f["path"].startswith(name + "/") for f in self.files]
        elif fact == "name":
            hits = [name.casefold() in f["path"].rsplit("/", 1)[-1].casefold() for f in self.files]
        else:                                   # favourite, shared: recorded or not; person, text: never recorded
            got = self._fact(fact)
            hits, always = [bool(v) for v in got], np.array([v is not None for v in got], dtype=bool)
        return np.array(hits, dtype=bool), always
