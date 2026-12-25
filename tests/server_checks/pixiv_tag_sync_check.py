#!/usr/bin/env python3
"""modules/sync, server/tags.py: the rule (no request for a work the tagger already named a character in),
parsing, storage and the loop, against a fake pixiv and a fake media index. (The thread around it, the
helper process and restarts: sync_module_check.py.)

  venv/bin/python pixiv_tag_sync_check.py /tmp/<stage>/server.py
"""
import os
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import module_part  # noqa: E402

SERVER = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.dirname(HERE)), "server.py")
pts, pfs, limits = module_part.files(SERVER, "sync", "tags", "pixiv", "limits")

FAILED = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {detail}"))
    if not cond:
        FAILED.append(name)


tmp = tempfile.mkdtemp()
media_db = os.path.join(tmp, "media.sqlite3")
m = sqlite3.connect(media_db)
m.executescript("""
CREATE TABLE media (id INTEGER PRIMARY KEY, root TEXT, path TEXT, trashed REAL);
CREATE TABLE media_tags (media_id INTEGER, tag TEXT, category TEXT, p REAL, PRIMARY KEY (media_id, tag));
""")
files = [
    (1, "downloads", "pixiv/Artist (10)/1001_p0 - a.png"),
    (2, "downloads", "pixiv/Artist (10)/1001_p1 - a.png"),
    (3, "downloads", "pixiv/Artist (10)/1002_p0 - b.png"),      # the tagger named a character
    (4, "downloads", "pixiv/Artist (10)/1003_p0 - c.png"),
    (5, "downloads", "pixiv/Artist (10)/1004_ugoira1920x1080 - d.zip"),
    (6, "downloads", "twitter/@x/1005_1.png"),                    # not pixiv
    (7, "downloads", "pixiv/Artist (10)/1006_p0 - e.png"),        # only the second page has the character
    (8, "downloads", "pixiv/Artist (10)/1006_p1 - e.png"),
]
m.executemany("INSERT INTO media VALUES (?, ?, ?, NULL)", files)
m.execute("INSERT INTO media (id, root, path, trashed) VALUES (9, 'downloads', 'pixiv/Artist (10)/1007_p0 - f.png', 1.0)")
m.executemany("INSERT INTO media_tags VALUES (?, ?, ?, 0.9)",
              [(3, "hoshino_(blue_archive)", "character"), (3, "1girl", "general"),
               (4, "1girl", "general"), (8, "yae_miko", "character")])
m.commit()
m.close()

lib = pts.Library(media_db)
lib.load()
check("library: works by id", sorted(lib.works) == [1001, 1002, 1003, 1004, 1006], str(sorted(lib.works)))
check("library: trashed and non-pixiv left out", 1005 not in lib.works and 1007 not in lib.works)
check("rule: a character on ANY file skips the whole work", lib.has_character(1002) and lib.has_character(1006))
check("rule: general tags do not skip", not lib.has_character(1003) and not lib.has_character(1001))

tags = pts.connect(os.path.join(tmp, "tags.sqlite3"))
check("pending: newest first, skipped works left out", pts.pending(tags, lib) == [1004, 1003, 1001],
      str(pts.pending(tags, lib)))

body = {"userId": "10", "tags": {"tags": [
    {"tag": "ホシノ", "translation": {"en": "Hoshino"}},
    {"tag": "ブルーアーカイブ"},
    {"tag": "ホシノ"},                     # duplicate
    {"tag": ""},
]}}
check("parse_tags", pts.parse_tags(body) == [("ホシノ", "Hoshino"), ("ブルーアーカイブ", "")], str(pts.parse_tags(body)))


class FakePixiv:
    def __init__(self):
        self.asked = []          # [(member, [ids])]
        self.fail = None         # error kind raised for every request

    def _get(self, url):
        member = int(url.split("/ajax/user/")[1].split("/")[0])
        ids = [int(x.split("&")[0]) for x in url.split("ids[]=")[1:]]
        self.asked.append((member, ids))
        if self.fail:
            raise pfs.PixivError(self.fail, "fake")
        return {"works": {str(i): {"id": str(i), "aiType": 2, "tags": [f"tag{i}", "ブルーアーカイブ"]}
                          for i in ids if i != 1003}}      # 1003 was deleted on pixiv


class FakeServer:
    def __init__(self):
        self.busy = []

    def tasks(self):
        return self.busy


def easy_pacer(conn, **kw):
    args = dict(quiet_hours=None, gap=(0, 0), long_gap_chance=0, session=(10**9, 10**9), rest=(0, 0),
                daily_cap=10**9)
    args.update(kw)
    return pts.Pacer(conn, **args)


pix, srv = FakePixiv(), FakeServer()
sleeps = []
ticks = {"n": 0}


def fake_sleep(s):
    sleeps.append(s)
    ticks["n"] += 1


# tagger names a character on work 1001 between load and fetch: recheck() must skip it
m = sqlite3.connect(media_db)
m.execute("INSERT INTO media_tags VALUES (1, 'raiden_shogun', 'character', 0.9)")
m.commit()
m.close()
lib.load = lambda: None      # keep the stale view: the run must still notice the new tag itself
pts.run(pix, srv, lib, tags, sleep=fake_sleep, now=lambda: 0.0, stop=lambda: ticks["n"] >= 3 or len(pix.asked) >= 1,
        pacer=easy_pacer(tags), priority=([], set()))
check("loop: ONE request for the artist's works, 1001 left out (got a character after the load)",
      pix.asked == [(10, [1004, 1003])], str(pix.asked))
check("loop: 1003 missing from the answer recorded gone",
      tags.execute("SELECT status FROM works WHERE image_id=1003").fetchone()[0] == "gone")
check("store: tags", [tuple(r) for r in tags.execute(
    "SELECT tag, tr FROM work_tags WHERE image_id=1004 ORDER BY tag")] == [("tag1004", ""), ("ブルーアーカイブ", "")])
check("store: pixiv's AI flag kept", tags.execute("SELECT ai_type FROM works WHERE image_id=1004").fetchone()[0] == 2)
check("store: work_media", [r[0] for r in tags.execute("SELECT media_id FROM work_media WHERE image_id=1004")] == [5])
check("store: distinct tag counted once per work", tags.execute(
    "SELECT works FROM tags WHERE tag='ブルーアーカイブ'").fetchone()[0] == 1)
hits = [r[0] for r in tags.execute("SELECT tag FROM tags WHERE id IN (SELECT rowid FROM tag_fts WHERE tag_fts MATCH 'tag1004')")]
check("fts: the tag text is found", hits == ["tag1004"], str(hits))
pts.save_work(tags, 2000, 10, [("ホシノ", "Hoshino")], [])
hits = [r[0] for r in tags.execute("SELECT tag FROM tags WHERE id IN (SELECT rowid FROM tag_fts WHERE tag_fts MATCH 'hoshino')")]
check("fts: an English translation finds the tag", hits == ["ホシノ"], str(hits))

# batches: priority first, skip left out, cut at the batch size
lib_b = pts.Library(media_db)
lib_b.works = {i: [i] for i in range(1, 76)}
lib_b.member = {i: (20 if i <= 70 else 30) for i in range(1, 76)}
tb = pts.connect(os.path.join(tmp, "tagsb.sqlite3"))
bt = pts.pending_batches(tb, lib_b, first=[30])
check("batches: priority artist first, newest works first, cut at 30",
      [(m_, len(ids)) for m_, ids in bt] == [(30, 5), (20, 30), (20, 30), (20, 10)] and bt[1][1][0] == 70, str(bt[:2]))
check("batches: skipped artist not asked", pts.pending_batches(tb, lib_b, skip={20}) == [(30, [75, 74, 73, 72, 71])])

# a download running: no request
pix2, srv2 = FakePixiv(), FakeServer()
srv2.busy = [{"category": "pixiv", "status": "Running"}]
ticks["n"] = 0
tags2 = pts.connect(os.path.join(tmp, "tags2.sqlite3"))
pts.run(pix2, srv2, pts.Library(media_db), tags2, sleep=fake_sleep, now=lambda: 0.0, stop=lambda: ticks["n"] >= 2,
        pacer=easy_pacer(tags2), priority=([], set()))
check("loop: waits while a pixiv download runs", pix2.asked == [])

# throttled: the batch stays queued, backs off
pix3, srv3 = FakePixiv(), FakeServer()
pix3.fail = "throttled"
sleeps.clear()
ticks["n"] = 0
tags3 = pts.connect(os.path.join(tmp, "tags3.sqlite3"))
pts.run(pix3, srv3, pts.Library(media_db), tags3, sleep=fake_sleep, now=lambda: 0.0, stop=lambda: ticks["n"] >= 2,
        pacer=easy_pacer(tags3), priority=([], set()))
check("loop: throttled -> backs off, nothing stored", len(pix3.asked) >= 1 and sleeps and sleeps[0] >= limits.TAGS_THROTTLE_START_S
      and tags3.execute("SELECT COUNT(*) FROM works").fetchone()[0] == 0, f"{pix3.asked} {sleeps}")

# the pacer: gaps, sessions with rests, the daily cap, quiet hours
import random as _r  # noqa: E402
import time as _t    # noqa: E402
tp = pts.connect(os.path.join(tmp, "tagsp.sqlite3"))
slept = []
pc = pts.Pacer(tp, rng=_r.Random(1), quiet_hours=None, daily_cap=10**9)
for _ in range(60):
    pc.wait(slept.append, lambda: 86400.0 * 3)
gaps = [s for s in slept if s < 1500]
rests = [s for s in slept if s >= 1500]
check("pacer: gaps 20 s and more, never a steady stream", gaps and min(gaps) >= 20 and len(set(round(g) for g in gaps)) > 20,
      f"{min(gaps) if gaps else None}")
check("pacer: sessions of 6-14 requests then a 25-70 min rest", 3 <= len(rests) <= 12 and all(1500 <= r <= 4200 for r in rests),
      str(len(rests)))
check("pacer: 60 requests = 60 counted", pc.used_today(lambda: 86400.0 * 3) == 60)
slept.clear()
pc2 = pts.Pacer(tp, rng=_r.Random(2), quiet_hours=None, daily_cap=60)
day_now = {"t": 86400.0 * 3}


def sl(s):
    slept.append(s)
    day_now["t"] += 86400.0 if s == 1800 else 0     # the cap wait ends when a new day has begun


pc2.wait(sl, lambda: day_now["t"])
check("pacer: the daily cap makes it wait for the next day", 1800 in slept, str(slept[:3]))
cur_h = _t.localtime(86400.0 * 3 + 3 * 3600).tm_hour
slept.clear()
pc3 = pts.Pacer(tp, rng=_r.Random(3), quiet_hours=(cur_h, cur_h + 1 if cur_h < 23 else 24), daily_cap=10**9)
clock = {"t": 86400.0 * 3 + 3 * 3600}


def sl3(s):
    slept.append(s)
    clock["t"] += 3600


pc3.wait(sl3, lambda: clock["t"])
check("pacer: quiet hours are slept through", slept and slept[0] == 900, str(slept[:2]))

print(("\n%d failed" % len(FAILED)) if FAILED else "ALL PASS")
sys.exit(1 if FAILED else 0)
