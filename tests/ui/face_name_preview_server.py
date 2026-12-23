#!/usr/bin/env python3
"""Naming a face from the info panel (web_files/js/face-name.js), locally: the real media.html and its
scripts, the real people routes of server.py (names, name, merge) on a temporary AI index of made-up
people, everything else stubbed. Needs Flask, numpy and Pillow.

    python tests/ui/face_name_preview_server.py [port]        # default 8797
    http://localhost:<port>/media.html      admin       http://127.0.0.1:<port>/media.html      guest
"""
import ast
import io
import os
import sys
import tempfile
import time

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
STATE = tempfile.mkdtemp(prefix="face_name_preview_")
os.environ["MEDIA_AI_DIR"] = os.path.join(STATE, "ai")
os.makedirs(os.environ["MEDIA_AI_DIR"])
from flask import Flask, jsonify, request, send_file, send_from_directory  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

import media_ai  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8797
app = Flask("face_name_preview", static_folder=None)

# person id: (name, files)
PEOPLE = {1: (None, 3), 2: ("Anna Example", 12), 3: ("Zo\u00eb Sample", 5), 4: ("Annabel Test", 40), 5: (None, 1)}
FILES = ["one.png", "two.png", "three.png"]
conn = media_ai.connect(STATE)
now = time.time()
for person, (name, count) in PEOPLE.items():
    for n in range(count):
        rel = FILES[n] if person == 1 else (FILES[0] if person == 5 else f"p{person}_{n}.png")
        conn.execute("INSERT OR IGNORE INTO media (root, path, kind, size, indexed_at) VALUES ('downloads', ?, 'image', 1, ?)", (rel, now))
        media = conn.execute("SELECT id FROM media WHERE path = ?", (rel,)).fetchone()[0]
        face = conn.execute("INSERT INTO faces (media_id, bbox, det_score, cluster_id, embedding) VALUES (?, '[0,0,1,1]', 1, ?, x'00')", (media, person)).lastrowid
    conn.execute("INSERT INTO clusters (id, name, cover_face, face_count, updated_at) VALUES (?, ?, ?, ?, ?)", (person, name, face, count, now))
conn.commit()


def admin():
    return request.host.startswith("localhost")


def require_admin(fn):
    def inner(*a, **k):
        return fn(*a, **k) if admin() else (jsonify(error="forbidden"), 403)
    inner.__name__ = fn.__name__
    return inner


class Quiet:
    def __getattr__(self, name):
        return lambda *a, **k: None


SERVER = os.path.join(ROOT, "server.py")
ns = {"app": app, "require_admin": require_admin, "request": request, "jsonify": jsonify, "media_ai": media_ai, "time": time,
      "BASE_DIR": STATE, "discovery_service": Quiet, "face_suggest_index": Quiet}
exec(compile(ast.Module(body=[n for n in ast.parse(open(SERVER, encoding="utf-8").read()).body
                              if isinstance(n, ast.FunctionDef) and n.name in ("media_people_names", "media_person_update")],
                        type_ignores=[]), SERVER, "exec"), ns)


def picture(seed, size):
    colour = ((seed * 97) % 200 + 40, (seed * 53) % 200 + 40, (seed * 151) % 200 + 40)
    img = Image.new("RGB", size, colour)
    w, h = size
    ImageDraw.Draw(img).ellipse((w * .3, h * .2, w * .7, h * .8), fill=(240, 214, 190))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png")


@app.route("/api/me")
def me():
    return jsonify(username="ann" if admin() else "bob", role="admin" if admin() else "guest")


@app.route("/api/media/browse")
def browse():
    files = [{"name": n, "path": n, "type": "image", "url": f"/api/media/file?path={n}", "size": 1, "mtime": now, "added": now} for n in FILES]
    return jsonify(root="downloads", root_name="Downloads", path="", is_root_listing=False, multi_root=False, filtered=False,
                   total_files=len(files), dirs=[], files=files)


@app.route("/api/media/file")
@app.route("/api/media/thumbnail")
def media_file():
    return picture(FILES.index(request.args["path"]) + 1 if request.args.get("path") in FILES else 9, (1200, 800))


@app.route("/api/media/face/<int:face>/thumb")
def face_thumb(face):
    row = media_ai.connect(STATE).execute("SELECT cluster_id FROM faces WHERE id = ?", (face,)).fetchone()
    return picture(face, (160, 160)) if row else ("", 404)


@app.route("/api/media/info")
def info():
    rel = request.args.get("path")
    rows = media_ai.connect(STATE).execute(
        "SELECT f.id, f.cluster_id, c.name FROM faces f JOIN media m ON m.id = f.media_id LEFT JOIN clusters c ON c.id = f.cluster_id"
        " WHERE m.path = ?", (rel,)).fetchall()
    return jsonify(name=rel, path=rel, root="downloads", root_name="Downloads", folder="", type="image", size=1, width=1200, height=800,
                   ai={"indexed": True, "tagged": True, "faces_done": True, "characters": [], "tags": [["1girl", .9]],
                       "faces": [{"id": r[0], "cluster_id": r[1], "name": r[2]} for r in rows]
                       + [{"id": 1, "cluster_id": None, "name": None}]})


@app.route("/api/<path:rest>", methods=["GET", "POST", "PUT", "DELETE"])
def other_api(rest):
    return jsonify(error="not in the preview"), 404


@app.route("/<path:name>")
def static_files(name):
    resp = send_from_directory(os.path.join(ROOT, "web_files"), name)
    resp.headers["Cache-Control"] = "no-store"
    return resp


app.run(host="127.0.0.1", port=PORT, threaded=True)
