#!/usr/bin/env python3
"""Browser check of the rule designer on the media page (modules/review, rules.js) against the module's REAL server part
over a made-up library.

    python tests/ui/rules_ui_check.py [--chrome PATH] [--tree DIR] [--timeout S]
    python tests/ui/rules_ui_check.py --serve [PORT]       only the server, to look at the page by hand:
                                                           http://127.0.0.1:<port>/media.html?view=rules

A Flask app serves the real web_files/ pages with the module in their slots, and the module's own routes: its rule
file, its reading of the index and its dry runs are the ones a server has. Made up are the 1,000 files (a database in a
temp folder, a coloured picture for each), who is signed in, the favourites, the share links and the trash (a list).
Headless Chrome loads rules_harness.html, which drives the page in iframes and reports each check back
(/__stub/result). Output follows the server harnesses: PASS/FAIL lines and ALL PASS. Needs Chrome, and a Python with
Flask and numpy. Nothing here touches a live server."""
import argparse
import colorsys
import json
import os
import random
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="rules_ui_"))
os.environ["MEDIA_AI_DIR"] = os.path.join(TMP, "ai")        # before media_ai is imported: never the live index
os.makedirs(os.environ["MEDIA_AI_DIR"])
try:
    import fcntl  # noqa: F401
except ImportError:
    sys.modules["fcntl"] = type(sys)("fcntl")

STATE = {"trashed": [], "config": {}, "log": [], "results": [], "done": threading.Event(), "lock": threading.Lock()}
HOOK = ("<script>window.__errors=[];(function(){var ce=console.error;console.error=function(){"
        "window.__errors.push(Array.prototype.map.call(arguments,String).join(' '));ce.apply(console,arguments)};"
        "window.addEventListener('error',function(e){window.__errors.push('error: '+e.message)});"
        "window.addEventListener('unhandledrejection',function(e){window.__errors.push('rejection: '+"
        "(e.reason&&e.reason.message||e.reason))});"
        "window.__asked=[];window.confirm=function(t){window.__asked.push(t);return true}})();</script>")


def png(rgb, w=96, h=96):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    dark = bytes(int(c * 0.72) for c in rgb)
    rows = b"".join(b"\0" + b"".join(bytes(rgb) if (x + y) % 48 < 24 else dark for x in range(w)) for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def library():
    """[(path, kind, {tag: p}, [w, h, size, fps, seconds] or None, hue)], always the same thousand."""
    rnd = random.Random(8)
    out = []
    for i in range(420):                    # an account of photos: mostly people, some food, some screenshots
        tags = {"realistic": round(rnd.uniform(0.62, 0.99), 3), "1girl": round(rnd.uniform(0.8, 0.99), 3)}
        hue = 0.08
        if i % 9 == 0:
            tags = {"no_humans": round(rnd.uniform(0.35, 0.99), 3), "food": round(rnd.uniform(0.4, 0.95), 3), "realistic": 0.8}
            hue = 0.3
        elif i % 40 == 1:
            tags = {"gameplay_mechanics": round(rnd.uniform(0.62, 0.95), 3)}
            hue = 0.6
        out.append(("twitter/@cos/%03d.jpg" % i, "image", tags, [rnd.choice((800, 1200, 3000)), rnd.choice((900, 1600, 4000)), 1], hue))
    for i in range(300):                    # an account of drawings
        tags = {"blush": round(rnd.uniform(0.5, 0.99), 3), "1girl": 0.95}
        hue = 0.85
        if i % 12 == 0:
            tags = {"sketch": round(rnd.uniform(0.4, 0.98), 3), "monochrome": round(rnd.uniform(0.3, 0.98), 3)}
            hue = 0.75
        out.append(("twitter/@art/%03d.jpg" % i, "image", tags, [1400, 2000, 1], hue))
    for i in range(280):                    # clips, long and short; of some nobody knows how long
        seconds = round(1.2 * 600 ** rnd.random(), 1)
        tags = {"1girl": round(rnd.uniform(0.1, 0.98), 3), "dancing": round(rnd.uniform(0.2, 0.9), 3)}
        out.append(("clips/%03d.mp4" % i, "video", tags, None if i % 14 == 0 else [1920, 1080, 1, 30, seconds], 0.5))
    return out


def fill(media_ai, dims):
    conn = media_ai.connect(TMP)
    for mid, (path, kind, tags, size, _hue) in enumerate(library(), 1):
        conn.execute("INSERT INTO media (id, root, path, kind, tags, size) VALUES (?, 'downloads', ?, ?, '{}', ?)", (mid, path, kind, 1000000 + mid * 1000))
        conn.executemany("INSERT INTO media_tags (media_id, tag, category, p) VALUES (?, ?, 'general', ?)", [(mid, t, p) for t, p in tags.items()])
        if size:
            dims["downloads|" + path] = size
    conn.commit()


def serve(tree, port=0, by_hand=False):
    """The app and the module on it; -> the werkzeug server. by_hand: the module's browser files straight from the
    checkout, so that an edit shows on reload."""
    sys.path[:0] = [tree, os.path.join(tree, "tests", "server_checks"), os.path.join(tree, "tests", "ui")]
    import flask
    from flask import Flask, jsonify, request
    from werkzeug.serving import WSGIRequestHandler, make_server
    import media_ai
    import module_manager
    import module_part
    import module_pages

    web, dims = os.path.join(tree, "web_files"), {}
    pictures = {path: hue for path, _k, _t, _d, hue in library()}
    app = Flask("rules_ui_check", static_folder=None)
    user = {"username": "tester", "role": "admin"}

    def require_admin(view):
        import functools

        @functools.wraps(view)
        def guarded(*a, **k):
            if STATE["config"].get("guest"):
                return jsonify({"error": "Forbidden"}), 403
            return view(*a, **k)
        return guarded

    def entry(path):
        video = path.endswith(".mp4")
        return {"root": "downloads", "path": path, "name": path.rsplit("/", 1)[-1], "is_dir": False, "type": "video" if video else "image",
                "size": 1000, "mtime": 1.7e9, "added": 1.7e9, "favorite": False, "width": 96, "height": 96,
                "url": "/api/media/file?root=downloads&path=" + path}

    def trash(resolved, mode, who, reason=None):
        STATE["trashed"] += [p for _r, p, _f in resolved]
        media_ai.set_trashed(media_ai.connect(TMP), [(r, p) for r, p, _f in resolved], True)
        return "batch", [{"root": r, "path": p} for r, p, _f in resolved], [], []

    favourites = {"ann": {"downloads": {}}}
    links, config = [], {}
    part = module_part.load(os.path.join(tree, "server.py"), "review", {
        "BASE_DIR": TMP, "CONFIG": config, "DELETE_BAN": "ban", "DELETE_RELEASE": "release", "_favorites_data": lambda: favourites,
        "_favorites_lock": threading.Lock(), "_read_shares_unlocked": lambda: links, "build_entries_for": lambda rows: [entry(r[1]) for r in rows],
        "get_authenticated_user": lambda: user, "media_dimensions_map": lambda: dims, "path_allowed_by_share": lambda *a: False,
        "require_admin": require_admin, "resolve_media_path": lambda root, path: __file__, "root_visible_to": lambda *a: True,
        "roots_for_user": lambda who: [{"id": "downloads"}], "share_root_of": lambda item: "downloads", "trash_resolved": trash,
    }, base_dir=TMP, app=app, config=config, schema=[{"id": "image_processing", "title": "Image processing", "fields": []}], log=print)
    designer = part.names["DESIGNER"]
    real_read, gate = designer._read, threading.Event()
    gate.set()

    def read():
        gate.wait(30)
        real_read()
    designer._read = read

    def reset(asked):
        """The same library, no rules of one's own, nothing read."""
        for _ in range(500):
            if not designer.reading and not part.names["_review_auto"]["running"]:
                break
            time.sleep(0.02)
        conn = media_ai.connect(TMP)
        for table in ("media", "media_tags", "suggestions", "labels", "profiles"):
            conn.execute("DELETE FROM " + table)
        conn.commit()
        fill(media_ai, dims)
        for name in ("rules.json", "rules_good.json"):
            if os.path.exists(os.path.join(TMP, "module_review_" + name)):
                os.remove(os.path.join(TMP, "module_review_" + name))
        designer.forget()
        STATE.update(config=asked, trashed=[])
        STATE["log"].clear()
        favourites["ann"]["downloads"] = {p: 1.0 for p in asked.get("favourites", ())}
        links[:] = [{"id": "s", "kind": "file", "path": p} for p in asked.get("shared", ())]
        config["auto_trash_reasons"] = asked.get("trusted", [])
        (gate.clear if asked.get("hold") else gate.set)()

    @app.before_request
    def note():
        if request.path.startswith("/api/media/r"):
            with STATE["lock"]:
                STATE["log"].append({"method": request.method, "path": request.full_path.rstrip("?"), "body": request.get_json(silent=True)})

    @app.route("/__stub/<name>", methods=["POST"])
    def stub(name):
        body = request.get_json(force=True, silent=True) or {}
        if name == "config":
            reset(body)
        elif name == "release":
            gate.set()
        elif name == "library":             # what the harness works its numbers out from
            return jsonify([{"path": p, "kind": k, "tags": t, "size": s} for p, k, t, s, _hue in library()])
        elif name == "log":
            return jsonify(STATE["log"])
        elif name == "trashed":
            return jsonify(STATE["trashed"])
        elif name == "write":               # somebody else changed the rule file
            with open(os.path.join(TMP, "module_review_rules.json"), "w", encoding="utf-8") as fh:
                fh.write(body["text"])
        elif name == "file":
            path = os.path.join(TMP, "module_review_rules.json")
            return jsonify(json.load(open(path, encoding="utf-8")) if os.path.exists(path) else None)
        elif name == "result":
            STATE["results"].append(body)
        elif name == "done":
            STATE["done"].set()
        return jsonify({})

    @app.route("/__harness/<name>")
    def harness(name):
        return flask.send_file(os.path.join(HERE, os.path.basename(name)))

    @app.route("/api/<path:path>", methods=["GET", "POST", "PUT"])
    def api(path):
        if path == "me":
            return jsonify({"role": "guest" if STATE["config"].get("guest") else "admin", "username": "tester"})
        if path == "media/browse":
            return jsonify({"root": "downloads", "root_name": "Downloads", "path": "", "is_root_listing": False, "multi_root": False,
                            "filtered": False, "total_files": 1, "dirs": [], "dir_info": [], "files": [entry("twitter/@cos/001.jpg")]})
        if path in ("media/thumbnail", "media/file"):
            rgb = [int(255 * c) for c in colorsys.hsv_to_rgb(pictures.get(request.args.get("path"), 0), 0.45, 0.8)]
            return flask.Response(png(rgb), mimetype="image/png")
        if path == "settings":
            return jsonify({"schema": [], "values": {}, "server_time": "12:00 UTC"})
        if path in ("roots", "share"):
            return jsonify([])
        if path == "share/manage":
            return jsonify({"shares": [], "categories": []})
        return jsonify({"items": [], "total": 0, "has_more": False})

    @app.route("/js/modules/<mid>/<path:name>")
    def module_file(mid, name):
        full = os.path.join(os.path.join(tree, "modules") if by_hand else module_manager.INSTALL_DIR, mid, *name.split("/"))
        return flask.send_file(full) if os.path.isfile(full) else ("not found", 404)

    @app.route("/<path:name>")
    def page(name):
        full = os.path.normpath(os.path.join(web, name))
        if not full.startswith(web) or not os.path.isfile(full):
            return "not found", 404
        if name.endswith(".html"):
            with open(full, encoding="utf-8") as fh:
                html = part.host.page_html(name, fh.read())
            html = re.sub(r"<script[^>]*src=\"https?://[^>]*></script>|<link[^>]*href=\"https?://[^>]*>", "", html)
            return html.replace("<head>", "<head>" + HOOK, 1)
        return flask.send_file(full, mimetype=module_pages.content_type(full))

    @app.after_request
    def fresh(resp):
        resp.headers["Cache-Control"] = "no-store"
        return resp

    class Quiet(WSGIRequestHandler):
        def log(self, *a):
            pass

    reset({})
    server = make_server("127.0.0.1", port, app, threaded=True, request_handler=Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def find_chrome(explicit):
    cands = [explicit, os.environ.get("CHROME"), r"C:\Program Files\Google\Chrome\Application\chrome.exe",
             r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"]
    cands += [shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser", "chrome")]
    return next((c for c in cands if c and os.path.isfile(c)), None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome")
    ap.add_argument("--tree", default=ROOT)
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--serve", nargs="?", type=int, const=8899)
    args = ap.parse_args()
    if args.serve is not None:
        server = serve(os.path.abspath(args.tree), args.serve, by_hand=True)
        print("http://127.0.0.1:%d/media.html?view=rules" % server.server_port, flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            return 0
    chrome = find_chrome(args.chrome)
    if not chrome:
        print("FAIL Chrome is needed (--chrome PATH)")
        return 1
    server = serve(os.path.abspath(args.tree))
    proc = subprocess.Popen(
        [chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--mute-audio",
         "--window-size=1500,950", "--user-data-dir=" + os.path.join(TMP, "chrome"),
         "http://127.0.0.1:%d/__harness/rules_harness.html" % server.server_port],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finished = STATE["done"].wait(args.timeout)
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
    server.shutdown()
    failed = [r for r in STATE["results"] if not r["ok"]]
    for r in STATE["results"]:
        print("PASS" if r["ok"] else "FAIL", r["name"] + ("" if r["ok"] else " - " + str(r["detail"])[:700]))
    if not finished:
        print("FAIL the harness did not finish within %d s" % args.timeout)
    print("%d pass, %d fail" % (len(STATE["results"]) - len(failed), len(failed) + (not finished)))
    if not failed and finished:
        print("ALL PASS")
    return 1 if failed or not finished else 0


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    finally:
        try:
            import media_ai
            media_ai.connect(TMP).close()
        except (ImportError, sqlite3.Error):
            pass
        shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(code)
