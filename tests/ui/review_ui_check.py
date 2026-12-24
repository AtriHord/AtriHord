#!/usr/bin/env python3
"""Browser check of the review queue, the training queue and "Check my answers" on the media page (modules/review),
of the same page on a server without that module, and of how a module adds a view (registerPageView in media.js),
against a STUBBED API.

    python tests/ui/review_ui_check.py [--chrome PATH] [--tree DIR] [--looks FILE]

A small stub server serves the real web_files/ pages with their module slots filled and answers /api/* from a small
made-up queue. Headless Chrome loads review_harness.html, which drives the media page in iframes (a wide one, and a
narrow one where the queues become a deck of cards) and reports each check back (/__stub/result). Output follows the
server harnesses: PASS/FAIL lines and ALL PASS. Needs Python and Chrome. Nothing here touches a live server.

--tree DIR    another checkout to test. One from before the module, whose media.js still holds the queues, gets the
              checks of the views only.
--looks FILE  writes what the views look like at each step (text, attributes, place and computed style of every
              element), to compare two checkouts: moved styles and markup must give the same file."""
import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
WEB = None                      # web_files of the tree under test; set by main()
module_pages = None             # tests/ui/module_pages.py of that tree
MID = "review"
FEATURE = ("/api/media/review", "/api/media/training", "/api/media/labels", "/api/media/profiles")
PAGE = 4                        # suggestions per answer, whatever the page asks for: the deck has to load more
STATE = {"lock": threading.Lock(), "log": [], "results": [], "looks": [], "done": threading.Event(), "config": {}}
HOOK = ("<script>window.__errors=[];(function(){var ce=console.error;console.error=function(){"
        "window.__errors.push(Array.prototype.map.call(arguments,String).join(' '));ce.apply(console,arguments)};"
        "window.addEventListener('error',function(e){window.__errors.push('error: '+e.message)});"
        "window.addEventListener('unhandledrejection',function(e){window.__errors.push('rejection: '+"
        "(e.reason&&e.reason.message||e.reason))});"
        # The dialogs are answered by the harness: __answer, and what was asked in __asked.
        "window.__asked=[];window.__answer=true;"
        "window.confirm=function(t){window.__asked.push(t);return window.__answer};"
        "window.alert=function(t){window.__asked.push(t)}})();</script>")
# A module that adds a destination and a view of its own, the way modules/README.md says.
DEMO = """<script>
document.getElementById('nxMain').insertAdjacentHTML('beforeend',
  '<section id="demoPlace" style="display:none">Demo place</section><div id="demoCard" class="card media-browser-card" hidden>Demo card</div>');
document.head.insertAdjacentHTML('beforeend', '<style>body[data-dest="demo-place"] #demoPlace{display:block!important}</style>');
document.getElementById('navRecent').insertAdjacentHTML('afterend',
  '<button type="button" class="nx-row" data-nav="demo-place">Demo place</button><button type="button" class="nx-row" id="demoBtn" data-nav="demo-view">Demo view</button>');
window.__demo = [];
registerPageView('demo-place', { admin: true, open: () => __demo.push('place opened') });
registerPageView('demo-view', { card: 'demoCard', open: async () => __demo.push('view opened'), closed: () => __demo.push('closed'),
  init: () => { document.getElementById('demoBtn').addEventListener('click', () => setBrowseView('demo-view')); throw new Error('a hook that fails'); } });
try { registerPageView('people', { card: 'demoCard', open() {} }); } catch (e) { __demo.push(e.message); }
</script>"""


def png(w, h):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    rows = b"".join(b"\0" + bytes([90, 140, 200]) * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


PICTURE = png(120, 90)


def entry(path):
    return {"root": "downloads", "path": path, "name": path.rsplit("/", 1)[-1], "is_dir": False, "type": "image",
            "size": 1000, "mtime": 1.7e9, "added": 1.7e9, "favorite": False, "width": 120, "height": 90,
            "url": "/api/media/file?root=downloads&path=" + path}


class Library:
    """The made-up queue. One per /__stub/config, so every part of the harness starts from the same one."""

    def __init__(self):
        rules = ["no subject", "sketch in an art profile", "no subject", "photo on pixiv", "reaction meme",
                 "no subject", "reaction meme"]
        self.queue = [dict(entry("twitter/@acc%d/file%d.jpg" % (i % 3, i)), media_id=i, reason=rule,
                           detail="" if i == 2 else "detail of file %d" % i, score=round(1 - i / 20, 2),
                           profile=None if i == 4 else "@acc%d" % (i % 3)) for i, rule in enumerate(rules, 1)]
        self.counts = {"pending": len(rules), "kept": 1204, "deleted": 31}
        self.trained = {"belongs": 5, "not_belongs": 2}
        strip = [entry("twitter/@cos/other%d.jpg" % i) for i in range(4)]
        self.sample = [dict(entry("twitter/@cos/train%d.jpg" % i), media_id=100 + i, profile="@cos" if i < 4 else None,
                            siblings=strip[:{1: 4, 2: 2}.get(i, 0)]) for i in range(1, 6)]
        self.mine = [dict(entry("twitter/@cos/said%d.jpg" % i), label_id=200 + i, profile="@cos", verdict=verdict,
                          siblings=strip[:i], rule_said=rule, disagreement=why, suspect=suspect)
                     for i, (verdict, rule, why, suspect) in enumerate((
                         ("belongs", "no subject", "flagged, kept", None), ("not_belongs", None, "missed", None),
                         ("not_belongs", None, None, "another file of this post was answered the other way"),
                         ("unsure", None, None, None)), 1)]
        self.accounts = [
            {"source": "twitter", "handle": "@cos", "files": 420, "photo_share": 0.814, "measured": "cosplayer",
             "mark": None, "exempt": []},
            {"source": "twitter", "handle": "@art", "files": 77, "photo_share": 0.02, "measured": None,
             "mark": "anime", "exempt": ["sketch"]}]

    def stats(self):
        return {"review_precision": 0.941, "review_precision_n": 1235, "kept_anyway": 12, "training": self.trained,
                "precision": 0.5, "precision_n": 4, "recall": None, "recall_n": 0,
                "confusion": {"flagged_and_wrong": 2, "flagged_but_fine": 2, "missed": 1, "correctly_left_alone": 9}}

    def answer(self, method, path, q, body):
        """(status, JSON) of one of the feature's requests."""
        parts = unquote(path).split("/")[3:]
        if parts == ["review"]:
            rows = [i for i in self.queue if q.get("reason") in (None, "", i["reason"])]
            in_view, first = len(rows), "after_id" not in q
            if not first:
                rows = [i for i in rows if (-i["score"], i["media_id"]) > (-float(q["after_score"]), int(q["after_id"]))]
            size = min(PAGE, int(q["limit"]))
            page = rows[:size]
            names = sorted({i["reason"] for i in self.queue}, key=lambda r: (-sum(i["reason"] == r for i in self.queue), r))
            return 200, {"items": page, "counts": self.counts, "state": "pending", "stats": self.stats(),
                         "reasons": [{"reason": r, "n": sum(i["reason"] == r for i in self.queue)} for r in names] if first else None,
                         "pending_in_view": in_view if first else None, "has_more": len(rows) > size,
                         "next_score": page[-1]["score"] if page else 0, "next_id": page[-1]["media_id"] if page else None}
        if parts == ["review", "decide"]:
            done = [i for i in self.queue if i["media_id"] in body["media_ids"]]
            self.queue = [i for i in self.queue if i not in done]
            self.counts["pending"] -= len(done)
            self.counts["deleted" if body["decision"] == "delete" else "kept"] += len(done)
            return 200, {"ok": True}
        if parts == ["review", "scan"]:
            return 200, {"suggested": len(self.queue), "auto_trash_started": False}
        if parts == ["profiles"]:
            return 200, {"items": self.accounts, "total": len(self.accounts)}
        if parts[0] == "profiles":
            row = next(a for a in self.accounts if a["handle"] == parts[2])
            row["mark"] = body.get("kind") or row["mark"]
            row["exempt"] = sorted(body.get("exempt", row["exempt"]))
            return 200, {"ok": True, "source": parts[1], "handle": parts[2], "kind": row["mark"], "exempt": row["exempt"]}
        if parts == ["training"]:
            return 200, {"items": self.sample, "stats": self.stats()}
        if parts == ["training", "decide"]:
            for d in body["decisions"]:
                self.trained[d["verdict"]] = self.trained.get(d["verdict"], 0) + 1
            ids = [d["media_id"] for d in body["decisions"]]
            self.sample = [i for i in self.sample if i["media_id"] not in ids]
            return 200, {"ok": True, "stats": self.stats()}
        if parts == ["labels", "mine"]:
            want = q.get("verdict")
            rows = [i for i in self.mine if want == "all" or (i["disagreement"] if want == "disagree" else i["verdict"] == want)]
            if want != "disagree":
                rows = [dict(i, disagreement=None) for i in rows]
            return 200, {"items": rows, "counts": {"belongs": 1, "not_belongs": 2, "unsure": 1}, "missed": 1,
                         "kept_over_rule": 1, "suspect_total": 1}
        if parts[0] == "labels" and parts[1].isdigit() and method == "POST":
            next(i for i in self.mine if i["label_id"] == int(parts[1]))["verdict"] = body["verdict"]
            return 200, {"ok": True, "stats": self.stats()}
        return 404, {"error": "Not found"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            pass                                         # a page was closed in the middle of an answer

    def send(self, code, body=b"", ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(code)
        for name, value in (("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", "no-store")):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.do_GET()

    def do_GET(self):
        size = int(self.headers.get("Content-Length") or 0)
        body = json.loads((self.rfile.read(size) if size else b"") or b"{}")
        url = urlparse(self.path)
        path, q = url.path, {k: v[0] for k, v in parse_qs(url.query).items()}
        if path.startswith("/__stub/"):
            return self.stub(path[len("/__stub/"):], body)
        if path.startswith("/__harness/"):
            with open(os.path.join(HERE, os.path.basename(path)), "rb") as fh:
                return self.send(200, fh.read(), "text/html; charset=utf-8")
        if path.startswith("/api/"):
            return self.api(path, q, body)
        rel = path.lstrip("/")
        if rel.endswith(".html") and "/" not in rel:
            return self.page(rel)
        m = re.match(r"js/modules/(\w+)/(.+)$", rel)
        full = os.path.normpath(os.path.join(WEB, rel))
        if m:
            full = None if STATE["config"].get("without") else module_pages.file(m.group(1), m.group(2))
        if not full or not os.path.isfile(full) or not (m or full.startswith(WEB)):
            return self.send(404, b"not found", "text/plain")
        with open(full, "rb") as fh:
            return self.send(200, fh.read(), module_pages.content_type(full))

    def page(self, name):
        with open(os.path.join(WEB, name), encoding="utf-8") as fh:
            html = module_pages.page_html(name, fh.read(), without=(MID,) if STATE["config"].get("without") else ())
        html = re.sub(r"<script[^>]*src=\"https?://[^>]*></script>|<link[^>]*href=\"https?://[^>]*>", "", html)
        if STATE["config"].get("demo"):
            tag = '<script src="/js/media.js"></script>'
            html = html.replace(tag, tag + DEMO, 1)
        self.send(200, html.replace("<head>", "<head>" + HOOK, 1).encode(), "text/html; charset=utf-8")

    def stub(self, name, body):
        with STATE["lock"]:
            if name == "config":
                STATE["config"], STATE["library"] = body, Library()
                STATE["log"].clear()
            elif name == "log":
                return self.send(200, list(STATE["log"]))
            elif name == "about":
                return self.send(200, {"module": STATE["module"], "looks": STATE["want_looks"]})
            elif name in ("result", "looks"):
                STATE["results" if name == "result" else name].append(body)
            elif name == "done":
                STATE["done"].set()
        return self.send(200, {})

    def api(self, path, q, body):
        with STATE["lock"]:
            STATE["log"].append({"method": self.command, "path": self.path, "body": body})
            guest = bool(STATE["config"].get("guest"))
            if path.startswith(FEATURE):
                if STATE["config"].get("without"):
                    return self.send(404, {"error": "Not found"})
                if guest:
                    return self.send(403, {"error": "Forbidden"})
                return self.send(*STATE["library"].answer(self.command, path, q, body))
        if path == "/api/me":
            return self.send(200, {"role": "guest" if guest else "admin", "username": "tester"})
        if path == "/api/media/browse":
            files = [entry("plain.jpg")]
            return self.send(200, {"root": "downloads", "root_name": "Downloads", "path": q.get("path", ""),
                                   "is_root_listing": False, "multi_root": False, "filtered": False, "total_files": 1,
                                   "dirs": [], "dir_info": [], "files": files})
        if path in ("/api/media/thumbnail", "/api/media/file"):
            return self.send(200, PICTURE, "image/png")
        if path == "/api/settings":
            return self.send(200, {"schema": [], "values": {}, "server_time": "12:00 UTC"})
        if path in ("/api/roots", "/api/share"):
            return self.send(200, [])
        if path == "/api/share/manage":
            return self.send(200, {"shares": [], "categories": []})
        if path in ("/api/media/search", "/api/media/recent") or path.startswith("/api/media/discovery/"):
            return self.send(200, {"items": [], "total": 0, "has_more": False})
        return self.send(200, {})


def find_chrome(explicit):
    cands = [explicit, os.environ.get("CHROME"), r"C:\Program Files\Google\Chrome\Application\chrome.exe",
             r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"]
    cands += [shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser", "chrome")]
    return next((c for c in cands if c and os.path.isfile(c)), None)


def main():
    global WEB, module_pages
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome")
    ap.add_argument("--tree", default=ROOT)
    ap.add_argument("--looks")
    ap.add_argument("--timeout", type=int, default=240)
    args = ap.parse_args()
    chrome = find_chrome(args.chrome)
    if not chrome:
        print("FAIL Chrome is needed (--chrome PATH)")
        return 1
    tree = os.path.abspath(args.tree)
    WEB = os.path.join(tree, "web_files")
    sys.path.insert(0, os.path.join(tree, "tests", "ui"))
    import module_pages as pages
    module_pages = pages
    STATE["module"] = os.path.isfile(os.path.join(tree, "modules", MID, "module.json"))
    STATE["want_looks"] = bool(args.looks)
    module_pages.install(stubbed=(MID,) if STATE["module"] else ())
    tmp = tempfile.mkdtemp(prefix="review_ui_")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    proc = subprocess.Popen(
        [chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--mute-audio",
         "--window-size=1300,900", "--user-data-dir=" + os.path.join(tmp, "chrome"),
         "http://127.0.0.1:%d/__harness/review_harness.html" % server.server_address[1]],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finished = STATE["done"].wait(args.timeout)
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
    server.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
    if args.looks:
        with open(args.looks, "w", encoding="utf-8", newline="\n") as fh:
            for look in STATE["looks"]:
                fh.write("== %s\n%s\n" % (look["name"], "\n".join(look["lines"])))
    failed = [r for r in STATE["results"] if not r["ok"]]
    print("     the feature is in: " + ("modules/" + MID if STATE["module"] else "media.js"))
    for r in STATE["results"]:
        print("PASS" if r["ok"] else "FAIL", r["name"] + ("" if r["ok"] else " - " + str(r["detail"])[:500]))
    if not finished:
        print("FAIL the harness did not finish within %d s" % args.timeout)
    print("%d pass, %d fail" % (len(STATE["results"]) - len(failed), len(failed) + (not finished)))
    if not failed and finished:
        print("ALL PASS")
    return 1 if failed or not finished else 0


if __name__ == "__main__":
    sys.exit(main())
