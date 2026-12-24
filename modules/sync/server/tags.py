"""Reads the pixiv tags of the library's pixiv works, slowly, for the character search.

The offline tagger (WD14) can only name a character from its fixed danbooru
vocabulary, so a character it never heard of cannot be found. The artist's own
tags on pixiv name her (and are right 99.99 % of the time, owner 2026-11-12).
PixivUtil2 keeps no tags (its tag tables are empty), so they are read here.

RULE (owner): a work is NOT looked up when the tagger already recognised at
least one character in any of its files. Those works are skipped without a
request; if a work is tagged later it is skipped from then on.

HOW IT ASKS (owner 2026-11-12: a steady 24/7 stream would get the account banned;
the numbers are in limits.py):
  * ONE request returns up to TAGS_BATCH works of one artist, tags included
    (/ajax/user/<uid>/profile/illusts?ids[]=...), not one request per work.
  * Human pacing: a gap of 20-75 s between requests (now and then a longer one), a
    session of 6-13 requests, then a rest of 25-70 min; at most TAGS_DAILY_CAP requests
    per local day; nothing between TAGS_QUIET_HOURS. Everything is jittered. Where it is
    in all that is kept in the database, so a restart of the server is no fresh start.
  * Only while no pixiv download is queued or running - looked at before the pause and
    again after it - with PixivUtil2's own session cookie and the same client as the
    follow job (pixiv.py).
  * Any throttle answer: back off 15 min, doubling up to 4 h. A session error: 1 h.
  * Artists in pixiv_tag_priority.json ({"first": [ids], "skip": [ids]}) go first /
    not at all (the owner reviews the biggest AI artists by hand: no point fetching
    tags for a collection that may be deleted whole).
Resumable: everything it knows is in pixiv_tags.sqlite3. A file named
pixiv_tag_sync.pause next to it pauses the job.

Was a program of its own, pixiv_tag_sync.py; the files are where they were.

Tables (pixiv_tags.sqlite3):
  works      (image_id PK, member_id, fetched_at, status ok|gone, ai_type)
  work_tags  (image_id, tag, tr)      tr = English translation, '' (the batch answer has none)
  work_media (image_id, media_id)     the library files of a work (media_ai media.id)
  tag_fts    FTS5 over distinct tag + tr text, rowid = tag_rowid in `tags`
  tags       (rowid, tag, tr, works)  distinct tags with their work counts
  daily      (day PK, n)              requests made per local day
  pace       (key PK, value)          next_at: no request before; left: requests left in the
                                      session; throttle: how long the next back-off is
"""
import contextlib
import json
import os
import random
import re
import sqlite3
import time

from . import limits, settings
from .downloads import QueueError
from .pixiv import AJAX, PixivError

WORK_ID = re.compile(r"/(\d+)(?:-[0-9a-f]+)?_(?:p\d+|ugoira)")   # newer files: <id>-<hash>_p0
ARTIST_DIR = re.compile(r"^pixiv/.*? \((\d+)\)/")


SCHEMA = """
CREATE TABLE IF NOT EXISTS works (
  image_id   INTEGER PRIMARY KEY,
  member_id  INTEGER,
  fetched_at REAL,
  status     TEXT NOT NULL,
  ai_type    INTEGER
);
CREATE TABLE IF NOT EXISTS work_tags (
  image_id INTEGER NOT NULL,
  tag      TEXT NOT NULL,
  tr       TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (image_id, tag)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS work_tags_tag ON work_tags(tag);
CREATE TABLE IF NOT EXISTS work_media (
  image_id INTEGER NOT NULL,
  media_id INTEGER NOT NULL,
  PRIMARY KEY (image_id, media_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS work_media_media ON work_media(media_id);
CREATE TABLE IF NOT EXISTS tags (
  id    INTEGER PRIMARY KEY,
  tag   TEXT NOT NULL UNIQUE,
  tr    TEXT NOT NULL DEFAULT '',
  works INTEGER NOT NULL DEFAULT 0
);
CREATE VIRTUAL TABLE IF NOT EXISTS tag_fts USING fts5(
  tag, tr, content='tags', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS daily (
  day TEXT PRIMARY KEY,
  n   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pace (
  key   TEXT PRIMARY KEY,
  value REAL NOT NULL
);
"""


def connect(path):
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    return conn


def parse_work_tags(work):
    """[(tag, translation or '')] of one work of a profile/illusts answer (tags are plain strings there)
    or of an /ajax/illust/<id> body (tags are objects); pixiv's order, no duplicates."""
    out, seen = [], set()
    raw = work.get("tags")
    if isinstance(raw, dict):                       # /ajax/illust/<id>
        raw = raw.get("tags")
    for t in raw or []:
        if isinstance(t, dict):
            name = (t.get("tag") or "").strip()
            tr = ((t.get("translation") or {}).get("en") or "").strip()
        else:
            name, tr = str(t).strip(), ""
        if not name or name in seen:
            continue
        seen.add(name)
        out.append((name, tr))
    return out


parse_tags = parse_work_tags


def batch_url(member_id, image_ids):
    return (AJAX + "user/%d/profile/illusts?%s&work_category=illustManga&is_first_page=0&lang=en"
            % (member_id, "&".join("ids[]=%d" % i for i in image_ids)))


def save_work(conn, image_id, member_id, tags, media_ids, now=None, ai_type=None):
    """Store one fetched work. `tags` [(tag, tr)], `media_ids` the library files of the work."""
    now = time.time() if now is None else now
    with conn:
        conn.execute("INSERT OR REPLACE INTO works (image_id, member_id, fetched_at, status, ai_type)"
                     " VALUES (?, ?, ?, 'ok', ?)", (image_id, member_id, now, ai_type))
        for tag, tr in tags:
            conn.execute("INSERT OR REPLACE INTO work_tags (image_id, tag, tr) VALUES (?, ?, ?)",
                         (image_id, tag, tr))
            row = conn.execute("SELECT id, tr FROM tags WHERE tag = ?", (tag,)).fetchone()
            if row is None:
                cur = conn.execute("INSERT INTO tags (tag, tr, works) VALUES (?, ?, 1)", (tag, tr))
                conn.execute("INSERT INTO tag_fts (rowid, tag, tr) VALUES (?, ?, ?)", (cur.lastrowid, tag, tr))
            else:
                conn.execute("UPDATE tags SET works = works + 1 WHERE id = ?", (row["id"],))
                if tr and not row["tr"]:
                    conn.execute("INSERT INTO tag_fts (tag_fts, rowid, tag, tr) VALUES ('delete', ?, ?, '')",
                                 (row["id"], tag))
                    conn.execute("INSERT INTO tag_fts (rowid, tag, tr) VALUES (?, ?, ?)", (row["id"], tag, tr))
                    conn.execute("UPDATE tags SET tr = ? WHERE id = ?", (tr, row["id"]))
        for mid in media_ids:
            conn.execute("INSERT OR IGNORE INTO work_media (image_id, media_id) VALUES (?, ?)", (image_id, mid))


def save_gone(conn, image_id, member_id=None, now=None):
    with conn:
        conn.execute("INSERT OR REPLACE INTO works (image_id, member_id, fetched_at, status) VALUES (?, ?, ?, 'gone')",
                     (image_id, member_id, time.time() if now is None else now))


class Library:
    """The pixiv files of the media index, and which of them the tagger gave a character."""

    def __init__(self, media_db_path):
        self.path = media_db_path
        self.works = {}        # image_id -> [media_id]
        self.member = {}       # image_id -> artist id (from the "Name (id)" folder)
        self.tagged = set()    # media ids with at least one character tag

    def load(self):
        conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=60)
        try:
            works, member = {}, {}
            for mid, path in conn.execute(
                    "SELECT id, path FROM media WHERE root = 'downloads' AND path >= 'pixiv/' AND path < 'pixiv0'"
                    " AND trashed IS NULL"):
                m = WORK_ID.search(path)
                if m:
                    works.setdefault(int(m.group(1)), []).append(mid)
                    a = ARTIST_DIR.match(path)
                    if a:
                        member[int(m.group(1))] = int(a.group(1))
            self.works, self.member = works, member
            self.tagged = {r[0] for r in conn.execute(
                "SELECT DISTINCT media_id FROM media_tags WHERE category = 'character'")}
        finally:
            conn.close()

    def has_character(self, image_id):
        return any(m in self.tagged for m in self.works.get(image_id, ()))

    def recheck(self, image_id):
        """Fresh answer for one work (the tagger may have worked since load())."""
        ids = self.works.get(image_id, ())
        if not ids:
            return False
        conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=60)
        try:
            for mid in ids:
                if conn.execute("SELECT 1 FROM media_tags WHERE media_id = ? AND category = 'character' LIMIT 1",
                                (mid,)).fetchone():
                    return True
            return False
        finally:
            conn.close()


def load_priority(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return [int(x) for x in d.get("first", [])], {int(x) for x in d.get("skip", [])}
    except (OSError, ValueError):
        return [], set()


def pending(tags_conn, library, skip=()):
    """Work ids still to look up, newest first: in the library, not fetched, no character from the tagger."""
    done = {r[0] for r in tags_conn.execute("SELECT image_id FROM works")}
    skip = set(skip)
    return sorted((i for i in library.works if i not in done and not library.has_character(i)
                   and library.member.get(i) not in skip), reverse=True)


def pending_batches(tags_conn, library, first=(), skip=(), size=None):
    """[(member_id, [image_id...])]: artists in `first` (in that order) then the rest by pending count,
    each cut into batches of `size` (limits.TAGS_BATCH), newest works first. Works without a known artist are left out."""
    size = size or limits.TAGS_BATCH
    by_member = {}
    for i in pending(tags_conn, library, skip):
        m = library.member.get(i)
        if m is not None:
            by_member.setdefault(m, []).append(i)
    order = [m for m in first if m in by_member]
    order += sorted((m for m in by_member if m not in set(first)), key=lambda m: -len(by_member[m]))
    out = []
    for m in order:
        ids = by_member[m]
        out += [(m, ids[k:k + size]) for k in range(0, len(ids), size)]
    return out


def counts(tags_conn, library, skip=()):
    ok = tags_conn.execute("SELECT COUNT(*) FROM works WHERE status = 'ok'").fetchone()[0]
    gone = tags_conn.execute("SELECT COUNT(*) FROM works WHERE status = 'gone'").fetchone()[0]
    skipped = sum(1 for i in library.works if library.has_character(i))
    todo = pending(tags_conn, library, skip)
    batches = pending_batches(tags_conn, library, skip=skip)
    return {"library_works": len(library.works), "tagger_has_character": skipped,
            "fetched": ok, "gone": gone, "pending": len(todo), "requests_needed": len(batches)}

class Pacer:
    """Decides when the next request may go out. All numbers are the owner's 'do not look like a bot' rule: they are
    limits.TAGS_*, read at each use; page() is what the settings page changes of them (settings.py), and a check may fix
    one by its name (`gap=(0, 0)`).

    pause() waits, open() says whether a request may go out now, count() counts it and draws the pause that follows it.
    That pause is in the database before the request goes out, so a restart waits out what is left of it."""

    def __init__(self, conn, rng=random, tell=lambda text: None, page=dict, **fixed):
        self.page = page
        self.conn, self.rng, self.tell, self.fixed = conn, rng, tell, fixed
        self.after = None           # the pause this process drew and has not begun to wait out yet
        left = self._saved("left")
        self.left = self._session() if left is None else int(left)

    def limit(self, name):
        if name in self.fixed:
            return self.fixed[name]
        page = settings.for_tags(self.page())
        return page[name] if name in page else getattr(limits, "TAGS_" + name.upper())

    def _session(self):
        return int(self.rng.uniform(*self.limit("session")))

    def _saved(self, key):
        row = self.conn.execute("SELECT value FROM pace WHERE key = ?", (key,)).fetchone()
        return None if row is None else row[0]

    def _save(self, **values):
        """Inside a transaction of the caller's."""
        for key, value in values.items():
            self.conn.execute("INSERT OR REPLACE INTO pace (key, value) VALUES (?, ?)", (key, value))

    def _day(self, now):
        return time.strftime("%Y-%m-%d", time.localtime(now()))

    def used_today(self, now):
        row = self.conn.execute("SELECT n FROM daily WHERE day = ?", (self._day(now),)).fetchone()
        return row[0] if row else 0

    def quiet(self, now):
        return settings.within(self.limit("quiet_hours"), now())

    def open(self, now):
        return not self.quiet(now) and self.used_today(now) < self.limit("daily_cap")

    def _wait_open(self, sleep, now):
        while not self.open(now):
            if self.quiet(now):
                self.tell("quiet hours, no request before %s" % settings.clock(self.limit("quiet_hours")[1]))
                sleep(limits.TAGS_QUIET_LOOK_S)
            else:
                self.tell("the requests of today are used up")
                sleep(limits.TAGS_CAP_LOOK_S)

    def pause(self, sleep, now):
        """Block until a request is allowed."""
        self._wait_open(sleep, now)
        if self.after is not None:
            seconds, self.after = self.after, None
            with self.conn:
                self._save(next_at=now() + seconds)
        else:
            # Drawn by the process before this one, or a back-off it was in. Never longer than any pause is, whatever
            # happened to the clock.
            longest = max(self.limit("rest")[1], limits.TAGS_THROTTLE_MAX_S)
            seconds = min(longest, (self._saved("next_at") or 0) - now())
        if seconds > 0:
            self.tell("a pause of %d min" % round(seconds / 60) if seconds >= 90 else "working, at a human pace")
            sleep(seconds)
        # The night, or the end of the day's requests, may have come during the pause.
        self._wait_open(sleep, now)

    def count(self, now):
        """A request goes out now."""
        self.left -= 1
        if self.left <= 0:
            self.after, self.left = self.rng.uniform(*self.limit("rest")), self._session()
        else:
            self.after = self.rng.uniform(*self.limit("gap"))
            if self.rng.random() < self.limit("long_gap_chance"):
                self.after += self.rng.uniform(*self.limit("long_gap"))
        with self.conn:
            self._save(next_at=now() + self.after, left=self.left)
            self.conn.execute("INSERT INTO daily (day, n) VALUES (?, 1) ON CONFLICT(day) DO UPDATE SET n = n + 1",
                              (self._day(now),))

    def wait(self, sleep, now):
        self.pause(sleep, now)
        self.count(now)

    def refused(self, now, seconds=None):
        """pixiv did not answer as it should -> how long to stay away: `seconds`, or the back-off, which doubles."""
        throttle = self._saved("throttle") or limits.TAGS_THROTTLE_START_S
        with self.conn:
            if seconds is None:
                seconds = throttle
                self._save(throttle=min(throttle * 2, limits.TAGS_THROTTLE_MAX_S))
            self._save(next_at=max(now() + seconds, self._saved("next_at") or 0))
        return seconds

    def answered(self):
        with self.conn:
            self.conn.execute("DELETE FROM pace WHERE key = 'throttle'")


def pixiv_download(server):
    """A pixiv download is queued or running, whoever asked for it."""
    return any(t.get("category") == "pixiv" and t.get("status") in ("Queued", "Running") for t in server.tasks())


def run(pixiv, server, library, tags_conn, sleep=time.sleep, now=time.time, stop=lambda: False, pacer=None,
        priority=None, priority_file=None, pause_file=None, turn=contextlib.nullcontext, step=contextlib.nullcontext,
        tell=lambda text: None, report=lambda counts: None, log=print):
    """The job. It ends by an exception out of sleep(), turn() or step() (runner.py), or when stop() says so (a check).

    turn()      entered around a request: waits until it may go out, and holds back a safe restart until it is stored
    step()      entered around writing an answer down: the server does not stop in between
    tell(text), report(counts)   what it is doing and how far it is, for the settings page
    """
    pacer = pacer or Pacer(tags_conn, tell=tell)
    queue, loaded_at = [], 0.0

    def free():
        """No pixiv download is in the way. Else this has waited a while."""
        try:
            if not pixiv_download(server):
                return True
            tell("a pixiv download is queued or running")
        except QueueError as exc:
            tell(f"the download queue is not answering ({exc})")
        sleep(limits.TAGS_BUSY_WAIT_S)
        return False

    while not stop():
        if pause_file and os.path.exists(pause_file):
            tell(f"paused by the file {os.path.basename(pause_file)}")
            sleep(limits.TAGS_PAUSED_LOOK_S)
            continue
        if not queue or now() - loaded_at > limits.TAGS_REINDEX_EVERY_S:
            try:
                library.load()
            except sqlite3.Error as exc:
                log(f"media index not readable: {exc}")
                tell(f"the media index cannot be read ({exc})")
                sleep(limits.TAGS_UNREADABLE_WAIT_S)
                continue
            first, skip = priority if priority is not None else load_priority(priority_file)
            queue, loaded_at = pending_batches(tags_conn, library, first, skip), now()
            so_far = counts(tags_conn, library, skip)
            log(f"{len(queue)} requests queued ({so_far})")
            report(so_far)
            if not queue:
                tell("every work has been looked up")
                sleep(limits.TAGS_NOTHING_WAIT_S)
                loaded_at = 0.0
                continue
        # Looked at twice: a pause can be an hour long, and a night longer still.
        if not free():
            continue
        pacer.pause(sleep, now)
        if not free():
            continue
        member, ids = queue[0]
        ids = [i for i in ids if not library.recheck(i)]   # the tagger may have named a character since load
        if not ids:
            queue.pop(0)
            continue
        with turn():
            if not pacer.open(now) or (pause_file and os.path.exists(pause_file)):
                continue                    # it had to wait for its turn, and things have changed
            pacer.count(now)
            try:
                body = pixiv._get(batch_url(member, ids))
            except PixivError as exc:
                if exc.kind == "gone":      # the artist's page is gone: every work of the batch
                    queue.pop(0)
                    with step():
                        for i in ids:
                            save_gone(tags_conn, i, member)
                    continue
                wait = pacer.refused(now, limits.TAGS_SESSION_WAIT_S if exc.kind == "session" else None)
                log(f"pixiv {exc.kind}: {exc} - waiting {wait // 60:.0f} min")
                tell(f"pixiv refused ({exc.kind}: {exc}); no request for {wait // 60:.0f} min")
            else:
                wait = 0
                queue.pop(0)
                with step():
                    pacer.answered()
                    works = body.get("works") or {}
                    for i in ids:
                        w = works.get(str(i))
                        if not w:               # deleted, hidden or private work
                            save_gone(tags_conn, i, member)
                            continue
                        ai = w.get("aiType")
                        save_work(tags_conn, i, member, parse_work_tags(w), library.works.get(i, ()),
                                  ai_type=ai if isinstance(ai, int) else None)
        if wait:
            sleep(wait)
