"""Browser harness for the music page's multi-criteria search.

  python music_search_harness.py [port]      -> http://127.0.0.1:<port>/music.html

Serves web_files/ with the music page of modules/music in it and fakes the few /api/music routes the page needs, with a
made-up library: 6 genre categories of 2 styles each, 3 clusters of songs per
style on a 3D "genre map", a tempo per style, some songs with no tempo / an
unclear beat / a changing tempo. POST /api/music/played behaves like the real
route (a ctx over 160 characters is a 400) and keeps what it was sent at
GET /__played, so a harness can read what a radio recorded.
"""
import json
import math
import os
import random
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import module_pages

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "web_files")
PLAYED = []
BEATSABER = []        # what POST /api/music/beatsaber was sent; the fake build finishes after two polls
RADIOS = {}
LISTENED = []         # what /api/music/listened was asked ({days, limit}), newest last

CATS = [("c1", "House / Deep House", [("House", 124), ("Deep House", 120)], (0, 0, 0)),
        ("c2", "Dubstep / Drum n Bass", [("Dubstep", 140), ("Drum n Bass", 174)], (6, 0, 0)),
        ("c3", "Ambient / Soundtrack", [("Ambient", 80), ("Soundtrack", 100)], (0, 6, 0)),
        ("c4", "Trap / Cloud Rap", [("Trap", 140), ("Cloud Rap", 70)], (0, 0, 6)),
        ("c5", "Tech Trance / Trance", [("Trance", 138), ("Tech Trance", 142)], (6, 6, 0)),
        ("c6", "Industrial / Rock", [("Industrial", 110), ("Rock", 128)], (6, 0, 6))]


def library():
    rnd = random.Random(7)
    rows = []
    n = 0
    for cid, _name, styles, centre in CATS:
        for style, tempo in styles:
            for k in range(40):
                n += 1
                p3 = [round(centre[0] + rnd.gauss(0, 0.6) + (styles[0][0] != style) * 0.8, 3),
                      round(centre[1] + rnd.gauss(0, 0.6), 3), round(centre[2] + rnd.gauss(0, 0.6), 3)]
                bpm = None
                if k % 10 != 9:                                  # one in ten never measured
                    conf = 0.9 if k % 10 != 8 else 0.2           # one in ten with no clear beat
                    shown = round(tempo + rnd.gauss(0, 3), 1)
                    changes = 1 if k % 20 == 7 else 0
                    bpm = [shown, conf, changes, shown - (15 if changes else 0), shown + (15 if changes else 0)]
                rows.append([f"{style} song {k}", f"Artist {n % 17}", "", 200 + k, "r", f"{cid}/{style}/{k}.opus",
                             f"vid{n:08d}x"[:11].ljust(11, "x"), style, 1700000000 + n, 0, p3, None, None, None, None, None,
                             bpm, cid])
    return {"fields": ["title", "artist", "album", "duration", "root", "path", "video_id", "genre", "added", "cover",
                       "p3", "video", "gain", "video_gain", "level", "video_level", "bpm", "cat"],
            "songs": rows, "playlists": [], "channels": [], "albums": [], "aliases": {}, "mine": [], "can_sync": False,
            "built": 1, "loudness": {"target": None, "unknown": 0.0},
            "categories": [{"id": c[0], "name": c[1], "count": 80} for c in CATS],
            "me": {"events": [], "radios": [], "autoplay": True}}


LIB = library()


def _fake_ref(row):
    return "v:" + row[LIB["fields"].index("video_id")]


def listened_summary(days):
    """The account's top songs for a range, shaped like music_listened.Listened.summary. Different numbers and order per range, so a check can tell
    which range the page actually asked for. One song has left the library: the
    store still names it, and the page must still list it."""
    def song(n, seconds):
        row = LIB["songs"][n]
        return {"ref": _fake_ref(row), "seconds": seconds, "title": row[0], "artist": row[1],
                "album": row[2] or None}
    gone = {"ref": "v:gone0000001", "seconds": 4000, "title": "Lost Song", "artist": "Nobody", "album": None}
    if days == 7:
        songs, total = [song(2, 600), song(3, 300)], 900
    elif days == 30:
        songs, total = [song(4, 900), song(0, 300), gone], 5200
    else:
        songs, total = [song(0, 5400), song(1, 2000), gone], 7400
    return {"seconds": total, "songs": songs, "days": []}


if os.environ.get("MUSIC_HARNESS_LIB"):           # a library exported from the real server (same shape), to run the page on real numbers
    with open(os.environ["MUSIC_HARNESS_LIB"], encoding="utf-8") as fh:
        LIB = json.load(fh)
if os.environ.get("MUSIC_HARNESS_LEGACY"):        # a server from before the categories: no bpm / cat columns, no category list
    keep = [i for i, f in enumerate(LIB["fields"]) if f not in ("bpm", "cat")]
    LIB["fields"] = [LIB["fields"][i] for i in keep]
    LIB["songs"] = [[r[i] for i in keep] for r in LIB["songs"]]
    del LIB["categories"]


module_pages.install(stubbed=("music",))


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=WEB, **kw)

    def log_message(self, *a):
        pass

    def send_json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, body, path):
        self.send_response(200)
        self.send_header("Content-Type", module_pages.content_type(path))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        page = module_pages.root_page(u.path.lstrip("/"))
        if page:
            with open(page, encoding="utf-8") as fh:
                return self.send_file(module_pages.page_html(os.path.basename(page), fh.read()).encode(), page)
        if u.path.startswith("/js/modules/"):
            path = module_pages.file(*u.path[len("/js/modules/"):].split("/", 1))
            if not path:
                return self.send_json({}, 404)
            with open(path, "rb") as fh:
                return self.send_file(fh.read(), path)
        if u.path == "/api/music/library":
            return self.send_json(LIB)
        if u.path == "/api/music/radio":
            rid = parse_qs(u.query).get("id", [""])[0]
            return self.send_json(RADIOS[rid], 200) if rid in RADIOS else self.send_json({"error": "Not found"}, 404)
        if u.path == "/api/music/listened":
            q = parse_qs(u.query)
            days = int(q.get("days", ["0"])[0] or 0)
            LISTENED.append({"days": days, "limit": q.get("limit", [""])[0]})
            return self.send_json(listened_summary(days))
        if u.path == "/api/music/history":
            rows = [[_fake_ref(row), "user", 1790240000 + n] for n, row in enumerate(LIB["songs"][:3])]
            return self.send_json({"events": list(reversed(rows)), "more": False})
        if u.path == "/__played":
            return self.send_json(PLAYED)
        if u.path == "/__listened":
            return self.send_json(LISTENED)
        if u.path == "/__beatsaber":
            return self.send_json(BEATSABER)
        if u.path.startswith("/api/music/beatsaber/") and u.path.endswith("/download"):
            body = b"PK\x05\x06" + bytes(18)          # an empty zip
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", 'attachment; filename="Beat Saber pack (3 songs).zip"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path.startswith("/api/music/beatsaber/"):
            job = BEATSABER[-1]
            job["polls"] += 1
            done = min(job["polls"], job["total"])
            return self.send_json({"state": "done" if done >= job["total"] else "running", "done": done, "total": job["total"],
                                   "failed": [], "name": "Beat Saber pack (%d songs).zip" % job["total"], "levels": job["total"]})
        if u.path.startswith("/api/"):
            return self.send_json({}, 404)
        return super().do_GET()

    def do_POST(self):
        u = urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        data = json.loads(self.rfile.read(n) or b"{}")
        if u.path == "/api/music/beatsaber":
            BEATSABER.append({"refs": data.get("refs"), "total": len(data.get("refs") or []), "polls": 0})
            return self.send_json({"job": "j%d" % len(BEATSABER), "total": len(data.get("refs") or []), "skipped": 0})
        if u.path == "/api/music/played":
            if len(data.get("ctx") or "") > 160:
                return self.send_json({"error": "ctx too long"}, 400)
            PLAYED.append(data)
            r = data.get("radio")
            if r:
                RADIOS.setdefault(r["id"], {"id": r["id"], "kind": r["kind"], "key": r["key"], "title": r["title"], "played": []})
                RADIOS[r["id"]]["played"].append(data["ref"])
            return self.send_json({"success": True})
        return self.send_json({}, 404)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8791
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
