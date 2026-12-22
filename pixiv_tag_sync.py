#!/usr/bin/env python3
"""Reads the pixiv tags of the library's pixiv works, slowly, for the character search.

The offline tagger (WD14) can only name a character from its fixed danbooru
vocabulary, so a character it never heard of cannot be found. The artist's own
tags on pixiv name her (and are right 99.99 % of the time, owner 2026-11-12).
PixivUtil2 keeps no tags (its tag tables are empty), so they are read here.

RULE (owner): a work is NOT looked up when the tagger already recognised at
least one character in any of its files. Those works are skipped without a
request; if a work is tagged later it is skipped from then on.

HOW IT ASKS (owner 2026-11-12: a steady 24/7 stream would get the account banned):
  * ONE request returns up to BATCH works of one artist, tags included
    (/ajax/user/<uid>/profile/illusts?ids[]=...), not one request per work.
  * Human pacing: a gap of 20-75 s between requests (now and then a longer one), a
    session of 6-14 requests, then a rest of 25-70 min; at most DAILY_CAP requests
    per local day; nothing between QUIET_HOURS. Everything is jittered.
  * Only while no pixiv download is queued or running, with PixivUtil2's own session
    cookie and the same client as pixiv_follow_sync (its Pixiv class is reused).
  * Any throttle answer: back off 15 min, doubling up to 4 h. A session error: 1 h.
  * Artists in pixiv_tag_priority.json ({"first": [ids], "skip": [ids]}) go first /
    not at all (the owner reviews the biggest AI artists by hand: no point fetching
    tags for a collection that may be deleted whole).
Resumable: everything it knows is in pixiv_tags.sqlite3.

    pixiv_venv/bin/python pixiv_tag_sync.py run       # the daemon (user unit atrihord-pixiv-tags)
    pixiv_venv/bin/python pixiv_tag_sync.py status    # counts
    pixiv_venv/bin/python pixiv_tag_sync.py pause|resume

Tables (pixiv_tags.sqlite3):
  works      (image_id PK, member_id, fetched_at, status ok|gone, ai_type)
  work_tags  (image_id, tag, tr)      tr = English translation, '' (the batch answer has none)
  work_media (image_id, media_id)     the library files of a work (media_ai media.id)
  tag_fts    FTS5 over distinct tag + tr text, rowid = tag_rowid in `tags`
  tags       (rowid, tag, tr, works)  distinct tags with their work counts
  daily      (day PK, n)              requests made per local day
"""
import json
import os
import random
import re
import sqlite3
import sys
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

TAGS_DB = os.path.join(BASE_DIR, "pixiv_tags.sqlite3")
PAUSE_FILE = os.path.join(BASE_DIR, "pixiv_tag_sync.pause")
PRIORITY_FILE = os.path.join(BASE_DIR, "pixiv_tag_priority.json")
WORK_ID = re.compile(r"/(\d+)(?:-[0-9a-f]+)?_(?:p\d+|ugoira)")   # newer files: <id>-<hash>_p0
ARTIST_DIR = re.compile(r"^pixiv/.*? \((\d+)\)/")
BATCH = 30
BUSY_WAIT_S = 300
THROTTLE_START_S, THROTTLE_MAX_S = 900, 4 * 3600
REINDEX_EVERY_S = 3600


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + msg, flush=True)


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
"""


def connect(path=TAGS_DB):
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
    return ("https://www.pixiv.net/ajax/user/%d/profile/illusts?%s&work_category=illustManga&is_first_page=0&lang=en"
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


def load_priority(path=PRIORITY_FILE):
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


def pending_batches(tags_conn, library, first=(), skip=(), size=BATCH):
    """[(member_id, [image_id...])]: artists in `first` (in that order) then the rest by pending count,
    each cut into batches of `size` (newest works first). Works without a known artist are left out."""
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
    """Decides when the next request may go out. All numbers are the owner's 'do not look like a bot' rule."""

    def __init__(self, conn, rng=random, gap=(20, 75), long_gap_chance=0.1, long_gap=(60, 240),
                 session=(6, 14), rest=(25 * 60, 70 * 60), daily_cap=150, quiet_hours=(2, 8)):
        self.conn, self.rng = conn, rng
        self.gap, self.long_gap_chance, self.long_gap = gap, long_gap_chance, long_gap
        self.session, self.rest, self.daily_cap, self.quiet_hours = session, rest, daily_cap, quiet_hours
        self.left = int(rng.uniform(*session))
        self.first = True

    def _day(self, now):
        return time.strftime("%Y-%m-%d", time.localtime(now()))

    def used_today(self, now):
        row = self.conn.execute("SELECT n FROM daily WHERE day = ?", (self._day(now),)).fetchone()
        return row[0] if row else 0

    def wait(self, sleep, now):
        """Block until a request is allowed, then count it."""
        while self.quiet_hours and self.quiet_hours[0] <= time.localtime(now()).tm_hour < self.quiet_hours[1]:
            sleep(900)
        while self.used_today(now) >= self.daily_cap:
            sleep(1800)
        if self.left <= 0:
            sleep(self.rng.uniform(*self.rest))
            self.left, self.first = int(self.rng.uniform(*self.session)), True
        if not self.first:
            g = self.rng.uniform(*self.gap)
            if self.rng.random() < self.long_gap_chance:
                g += self.rng.uniform(*self.long_gap)
            sleep(g)
        self.first = False
        self.left -= 1
        with self.conn:
            self.conn.execute("INSERT INTO daily (day, n) VALUES (?, 1) ON CONFLICT(day) DO UPDATE SET n = n + 1",
                              (self._day(now),))


def run(pixiv, server, library, tags_conn, sleep=time.sleep, now=time.time, stop=lambda: False,
        pacer=None, priority=None):
    """The daemon loop. `pixiv`, `server`, `sleep`, `now`, `stop` and `pacer` are injectable for the check."""
    from pixiv_follow_sync import PixivError, ServerError
    pacer = pacer or Pacer(tags_conn)
    queue, loaded_at, throttle = [], 0.0, THROTTLE_START_S
    while not stop():
        if os.path.exists(PAUSE_FILE):
            sleep(60)
            continue
        if not queue or now() - loaded_at > REINDEX_EVERY_S:
            try:
                library.load()
            except sqlite3.Error as exc:
                log(f"media index not readable: {exc}")
                sleep(300)
                continue
            first, skip = priority if priority is not None else load_priority()
            queue, loaded_at = pending_batches(tags_conn, library, first, skip), now()
            log(f"{len(queue)} requests queued ({counts(tags_conn, library, skip)})")
            if not queue:
                sleep(1800)
                loaded_at = 0.0
                continue
        try:
            others = [t for t in server.tasks()
                      if t.get("category") == "pixiv" and t.get("status") in ("Queued", "Running")]
        except ServerError as exc:
            log(f"AtriHord not answering ({exc})")
            sleep(BUSY_WAIT_S)
            continue
        if others:
            sleep(BUSY_WAIT_S)
            continue
        member, ids = queue.pop(0)
        ids = [i for i in ids if not library.recheck(i)]   # the tagger may have named a character since load
        if not ids:
            continue
        pacer.wait(sleep, now)
        try:
            body = pixiv._get(batch_url(member, ids))
        except PixivError as exc:
            if exc.kind == "gone":      # the artist's page is gone: every work of the batch
                for i in ids:
                    save_gone(tags_conn, i, member)
                continue
            queue.insert(0, (member, ids))
            if exc.kind == "session":
                log(f"pixiv session: {exc} - waiting an hour")
                sleep(3600)
            else:
                log(f"pixiv {exc.kind}: {exc} - waiting {throttle // 60} min")
                sleep(throttle)
                throttle = min(throttle * 2, THROTTLE_MAX_S)
            continue
        throttle = THROTTLE_START_S
        works = body.get("works") or {}
        for i in ids:
            w = works.get(str(i))
            if not w:               # deleted, hidden or private work
                save_gone(tags_conn, i, member)
                continue
            ai = w.get("aiType")
            save_work(tags_conn, i, member, parse_work_tags(w), library.works.get(i, ()),
                      ai_type=ai if isinstance(ai, int) else None)


def main(argv):
    import media_ai
    cmd = argv[1] if len(argv) > 1 else "run"
    library = Library(media_ai.store_path(BASE_DIR))
    tags_conn = connect()
    if cmd == "pause":
        open(PAUSE_FILE, "w").close()
        print("paused")
    elif cmd == "resume":
        try:
            os.unlink(PAUSE_FILE)
        except FileNotFoundError:
            pass
        print("resumed")
    elif cmd == "status":
        library.load()
        first, skip = load_priority()
        print(counts(tags_conn, library, skip))
        print("requests today:", Pacer(tags_conn).used_today(time.time))
    elif cmd == "run":
        from pixiv_follow_sync import DEFAULTS, Pixiv, Server
        run(Pixiv(), Server(DEFAULTS["server_url"], DEFAULTS["api_user"]), library, tags_conn)
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
