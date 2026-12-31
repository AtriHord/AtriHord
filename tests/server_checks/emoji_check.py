"""Harness: the emoji module (modules/emoji) over HTTP.

    python tests/server_checks/emoji_check.py <staged server.py> [--measure]

The module is installed and loaded the way the server does it (module_part), with the server's own access, API token
and upload functions cut out of the staged file, two libraries in a temp folder and an AI index of its own. The files
are made here (Pillow and ffmpeg). Nothing outside the temp folder is touched; no network.

--measure prints the time and the size of the renditions of a few generated files and checks nothing.
"""
import ast
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata

from flask import Flask, jsonify, request
from PIL import Image, ImageDraw, features

SERVER = os.path.abspath(sys.argv[1])
MEASURE = "--measure" in sys.argv
sys.path.insert(0, os.path.dirname(SERVER))
sys.path.insert(1, os.path.dirname(os.path.abspath(__file__)))
import media_ai  # noqa: E402
import module_part  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  (%s)" % (detail,)), flush=True)
    if not cond:
        FAILS.append(name)


tmp = tempfile.mkdtemp(prefix="emoji_check_")
base = os.path.join(tmp, "app")
downloads = os.path.join(tmp, "downloads")
private = os.path.join(tmp, "private")
for folder in (base, downloads, private):
    os.makedirs(folder)

# ---- the server, as far as the module sees it --------------------------------------------------------------------
TOKENS = {"ann-full": ("ann", "full"), "ann-read": ("ann", "read"), "bob-full": ("bob", "full"),
          "gus-full": ("gus", "full")}
USERS = [{"username": name, "role": "guest" if name == "gus" else "admin",
          "api_tokens": [{"id": t, "token": t, "scope": scope, "label": t}
                         for t, (owner, scope) in TOKENS.items() if owner == name]} for name in ("ann", "bob", "gus")]
ROOTS = [{"id": "downloads", "name": "Downloads", "path": downloads, "guest_visible": True},
         {"id": "private", "name": "Private", "path": private, "guest_visible": False}]
CHANGED = []

WANTED = {"resolve_media_path", "root_visible_to", "roots_for_user", "is_admin", "get_api_token_user",
          "user_api_tokens", "_is_hidden_or_partial", "add_security_headers", "reject_cross_site_writes",
          "_upload_clean_name", "_upload_disk_free", "_upload_place",
          "DEFAULT_ROOT_ID", "MEDIA_EXTENSIONS", "_YTDLP_FRAGMENT_NAME", "POSTER_STEM_SUFFIX",
          "UPLOAD_MIN_FREE_BYTES", "UPLOAD_NAME_BYTES", "UPLOAD_REFUSED_EXTS", "UPLOAD_ALLOWED_EXTS",
          "UPLOAD_TEMP_PREFIX", "UPLOAD_TEMP_SUFFIX", "_UPLOAD_BAD_CHARS", "_UPLOAD_RESERVED", "_upload_place_lock"}
app = Flask("emoji_check")
ns = {"os": os, "re": re, "time": time, "secrets": secrets, "threading": threading, "shutil": shutil,
      "unicodedata": unicodedata, "request": request, "jsonify": jsonify, "app": app,
      "get_all_roots": lambda: ROOTS, "load_users": lambda: USERS, "_touch_api_token": lambda *a: None,
      "PUBLIC_URL": ""}
ns["get_root"] = lambda rid: next((r for r in ROOTS if r["id"] == (rid or "downloads")), None)
with open(SERVER, encoding="utf-8") as fh:
    for node in ast.parse(fh.read()).body:
        named = ({node.name} if isinstance(node, ast.FunctionDef)
                 else {t.id for t in getattr(node, "targets", []) if isinstance(t, ast.Name)})
        if named & WANTED:
            exec(compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec"), ns)
check("the server has what the module asks for", not (WANTED - set(ns)), WANTED - set(ns))
# (the two hooks registered themselves on `app` when they were executed)
ns["get_authenticated_user"] = ns["get_api_token_user"]
ns.update(BASE_DIR=base, invalidate_media_caches=lambda: CHANGED.append("caches"),
          request_date_rescan=lambda: CHANGED.append("dates"))


class Restart:
    """graceful_restart, as far as a module's jobs see it."""

    def __init__(self):
        self.open = threading.Event()
        self.open.set()
        self.probes = {}

    def add_probe(self, name, fn):
        self.probes[name] = fn

    def on_exit(self, name, fn):
        pass

    def hold_while_draining(self):
        self.open.wait()


restart = Restart()
PART = None
client = None


def boot():
    """A server start on the same folder: the module loaded anew and its threads running."""
    global PART, client, app
    for key in [k for k in sys.modules if k.startswith("atri_module_emoji")]:
        del sys.modules[key]
    app = Flask("emoji_check")
    app.after_request(ns["add_security_headers"])
    app.before_request(ns["reject_cross_site_writes"])
    ns["app"] = app
    PART = module_part.load(SERVER, "emoji", lambda name: ns[name], base, app=app, restart=restart)
    PART.names["TICK_S"] = 0.2
    client = app.test_client()
    PART.host.start()


def names():
    return PART.names


def key(token):
    return {"X-API-Key": token} if token else {}


def index(token="ann-full", **headers):
    return client.get("/api/emoji/index", headers=dict(key(token), **headers))


def entries(token="ann-full"):
    return {e["id"]: e for e in index(token).get_json()["entries"]}


def add(path, token="ann-full", root="downloads", **more):
    return client.post("/api/emoji", json=dict(root=root, path=path, **more), headers=key(token))


def upload(data, filename, token="ann-full", **form):
    return client.post("/api/emoji/upload", data=dict(form, file=(io.BytesIO(data), filename)),
                       content_type="multipart/form-data", headers=key(token))


def wait(*ids, timeout=120):
    """Until each of these is ready or has an error."""
    end = time.time() + timeout
    while time.time() < end:
        all_ = names()["STORE"].entries
        if all(all_[i]["ready"] or all_[i]["error"] for i in ids):
            return {i: all_[i] for i in ids}
        time.sleep(0.1)
    raise SystemExit("FAIL renditions not finished in %d s: %s" % (timeout, [names()["STORE"].entries[i] for i in ids]))


def until(cond, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def public(eid, query="", **headers):
    return client.get("/api/public/e/%s%s" % (eid, query), headers=headers)


def picture(data):
    return Image.open(io.BytesIO(data))


# ---- the files ----------------------------------------------------------------------------------------------------
def make(rel, root=downloads):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def disc(size, colour, x=0):
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    r = min(size) // 3
    ImageDraw.Draw(im).ellipse((x, size[1] // 2 - r, x + 2 * r, size[1] // 2 + r), fill=colour)
    return im


def make_png(rel, size=(400, 300), colour=(255, 0, 0, 255), root=downloads):
    disc(size, colour).save(make(rel, root))


def make_jpeg_exif(rel):
    exif = Image.Exif()
    exif[274] = 6                           # turned a quarter
    exif[270] = "SECRETPLACE"
    exif[34853] = {1: "N", 2: (52.0, 31.0, 0.0)}        # GPS
    Image.new("RGB", (400, 200), (10, 120, 200)).save(make(rel), exif=exif, comment=b"SECRETPLACE")


def make_animation(rel, size=(400, 300), count=6):
    frames = [disc(size, (0, 200, 0, 255), x=i * 20) for i in range(count)]
    fmt = os.path.splitext(rel)[1][1:].upper()
    more = {"disposal": 2} if fmt == "GIF" else {"lossless": True} if fmt == "WEBP" else {}
    frames[0].save(make(rel), save_all=True, append_images=frames[1:], duration=120, loop=0, **more)


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y"] + list(args), check=True)


def make_mp4(rel, seconds=2, size="400x300"):
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=%s:rate=30:duration=%s" % (size, seconds),
           "-f", "lavfi", "-i", "sine=duration=%s" % seconds, "-pix_fmt", "yuv420p", "-metadata", "title=SECRETPLACE",
           "-metadata", "location=+52.5+013.4/", "-shortest", make(rel))


def make_webm(rel):
    """VP9 with alpha: a red bar that moves over nothing."""
    ffmpeg("-f", "lavfi", "-i", "color=c=black:size=320x240:rate=20:duration=1,format=rgba,"
           "geq=r=255:g=0:b=0:a='if(between(X,80+N*4,200+N*4)*between(Y,60,180),255,0)',format=yuva420p",
           "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-metadata", "title=SECRETPLACE", make(rel))


def probe(data, *fields):
    with tempfile.NamedTemporaryFile(dir=tmp, delete=False) as fh:
        fh.write(data)
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", fh.name],
                         capture_output=True)
    os.unlink(fh.name)
    return json.loads(out.stdout)


# ---- --measure ----------------------------------------------------------------------------------------------------
def measure():
    def noisy(size, seed):
        return Image.effect_mandelbrot(size, (-2 + seed * .02, -1.5, 1 + seed * .02, 1.5), 60).convert("RGB")

    noisy((1024, 1024), 0).save(make("m/still.png"))
    noisy((2000, 3000), 0).save(make("m/photo.jpg"), quality=90)
    frames = [noisy((480, 360), i) for i in range(48)]
    frames[0].save(make("m/anim.gif"), save_all=True, append_images=frames[1:], duration=60, loop=0)
    make_mp4("m/clip.mp4", seconds=5, size="720x720")
    make_mp4("m/long.mp4", seconds=30, size="1280x720")
    boot()
    print("cores: %d" % os.cpu_count())
    for name in ("still.png", "photo.jpg", "anim.gif", "clip.mp4", "long.mp4"):
        began = time.time()
        eid = add("m/" + name).get_json()["id"]
        entry = wait(eid, timeout=900)[eid]
        folder = os.path.join(names()["CACHE_DIR"], eid)
        made = os.listdir(folder) if not entry["error"] else []
        print("%-10s source %8d B  %6.1f s  %2d files %9d B  %s %s" % (
            name, os.path.getsize(make("m/" + name)), time.time() - began, len(made),
            sum(os.path.getsize(os.path.join(folder, f)) for f in made), entry["error"],
            {f: os.path.getsize(os.path.join(folder, f)) for f in sorted(made)}), flush=True)
    PART.host.shutdown()


if MEASURE:
    measure()
    shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(0)

# ---- the checks ---------------------------------------------------------------------------------------------------
make_png("pics/red.png")
make_png("pics/blue.png", colour=(0, 0, 255, 255))
make_png("pics/small.png", size=(60, 40))
make_png("pics/.hidden/secret.png")
make_png("secret.png", colour=(1, 1, 1, 255), root=private)
make_jpeg_exif("pics/turned.jpg")
make_animation("pics/anim.gif")
make_animation("pics/anim.webp")
AVIF = bool(features.check("avif"))
if AVIF:
    make_animation("pics/anim.avif")
make_mp4("pics/clip.mp4")
make_webm("pics/alpha.webm")
with open(make("pics/broken.png"), "wb") as fh:
    fh.write(b"this is not a picture" * 20)
with open(make("pics/broken.mp4"), "wb") as fh:
    fh.write(b"\0\0\0\x18ftypisom" + os.urandom(500))
with open(make("pics/playlist.mp4"), "w") as fh:
    fh.write("#EXTM3U\n#EXT-X-TARGETDURATION:5\n#EXTINF:5,\n%s\n#EXT-X-ENDLIST\n" % make("secret.ts", private))
with open(make("pics/notes.txt"), "w") as fh:
    fh.write("text")
# A phone's photo with a second picture in it, and an EPS that says it is a photo
disc((300, 200), (9, 9, 9, 255)).convert("RGB").save(make("pics/two.jpg"), "MPO", save_all=True,
                                                     append_images=[Image.new("RGB", (300, 200), (200, 0, 0))])
Image.new("RGB", (20, 20), (9, 9, 9)).save(make("pics/eps.jpg"), "EPS")
open(os.path.join(tmp, "outside.png"), "wb").write(open(make("pics/red.png"), "rb").read())

conn = media_ai.connect(base)
media_ai.upsert(conn, "downloads", "pics/red.png", 1, "image", {
    "caption": "a red disc", "ocr": "HELLO",
    "tags": json.dumps({"character": [{"tag": "hatsune_miku", "p": .9}], "series": [{"tag": "vocaloid", "p": .8}],
                        "general": [{"tag": "circle", "p": .7}], "rating": [{"tag": "general", "p": 1}]})})
conn.commit()

boot()

# ---- signing in and the list --------------------------------------------------------------------------------------
check("no key: 401", index(None).status_code == 401 and add("pics/red.png", None).status_code == 401)
empty = index("ann-read")
check("a read key reads the empty list", empty.status_code == 200 and empty.get_json() == {
    "rev": 0, "count": 0, "entries": []}, empty.data)
for what, resp in (("add", add("pics/red.png", "ann-read")),
                   ("upload", upload(b"x", "a.png", "ann-read")),
                   ("import", client.post("/api/emoji/import", json={"folder": "pics"}, headers=key("ann-read"))),
                   ("patch", client.patch("/api/emoji/aaaaaaaaaaaa", json={}, headers=key("ann-read"))),
                   ("delete", client.delete("/api/emoji/aaaaaaaaaaaa", headers=key("ann-read")))):
    check("a read key cannot %s" % what, resp.status_code == 401, resp.status_code)
resp = client.post("/api/emoji", json={"path": "pics/red.png"},
                   headers=dict(key("ann-full"), Origin="https://elsewhere.example"))
check("a cross-site write is refused", resp.status_code == 403, resp.status_code)

# ---- adding, names, ids -------------------------------------------------------------------------------------------
resp = add("pics/red.png", name="red_disc", aliases=["rot", "rot", "disc"])
red = resp.get_json()
check("add: 201 with the entry", resp.status_code == 201 and re.fullmatch(r"[a-z2-7]{12}", red["id"])
      and red["name"] == "red_disc" and red["aliases"] == ["rot", "disc"] and red["owner"] == "ann"
      and red["source"] == "curated" and red["kind"] == "image" and (red["w"], red["h"]) == (400, 300)
      and not any(k.startswith("_") for k in red), red)
check("the words come from the AI index", red["caption"] == "a red disc" and red["ocr"] == "HELLO"
      and red["characters"] == ["hatsune_miku"] and red["tags"] == ["vocaloid", "circle"], red)
wait(red["id"])
resp = add("pics/red.png", name="other_name")
check("the same content again is the same entry", resp.status_code == 200 and resp.get_json()["id"] == red["id"]
      and resp.get_json()["name"] == "red_disc", resp.data)
for bad in ("A", "x", "has space", "ümlaut", "x" * 33, 5, "tail\n"):
    check("bad name %r" % bad, add("pics/blue.png", name=bad).status_code == 400)
check("bad aliases", add("pics/blue.png", aliases=["ok", "No"]).status_code == 400
      and add("pics/blue.png", aliases={}).status_code == 400)
check("bad source", add("pics/blue.png", source="stolen").status_code == 400)
resp = add("pics/blue.png", name="red_disc")
check("a taken name is 409 and names the other", resp.status_code == 409 and resp.get_json()["id"] == red["id"],
      resp.data)
blue = add("pics/blue.png", source="favorites").get_json()
check("no name, a source of its own", blue["name"] == "" and blue["source"] == "favorites", blue)
resp = client.patch("/api/emoji/" + blue["id"], json={"name": "red_disc"}, headers=key("ann-full"))
check("patch to a taken name is 409", resp.status_code == 409, resp.data)
resp = client.patch("/api/emoji/" + blue["id"], json={"name": "blue", "aliases": ["b2"], "source": "folder:My pics"},
                    headers=key("ann-full"))
check("patch", resp.status_code == 200 and resp.get_json()["name"] == "blue" and resp.get_json()["aliases"] == ["b2"]
      and resp.get_json()["source"] == "folder:My pics", resp.data)
resp = client.patch("/api/emoji/" + blue["id"], json={"path": "pics/red.png"}, headers=key("ann-full"))
check("the file of an entry cannot be changed", resp.status_code == 400, resp.data)

# ---- ownership ----------------------------------------------------------------------------------------------------
bobs = add("pics/red.png", "bob-full", name="red_disc")
check("another account has its own entry and names", bobs.status_code == 201 and bobs.get_json()["id"] != red["id"],
      bobs.data)
check("each sees its own", set(entries("bob-full")) == {bobs.get_json()["id"]}
      and set(entries()) == {red["id"], blue["id"]})
check("another account's entry cannot be changed or deleted",
      client.patch("/api/emoji/" + red["id"], json={"name": "mine"}, headers=key("bob-full")).status_code == 404
      and client.delete("/api/emoji/" + red["id"], headers=key("bob-full")).status_code == 404
      and entries()[red["id"]]["name"] == "red_disc")

# ---- what may be read ---------------------------------------------------------------------------------------------
check("an admin adds from a private library", add("secret.png", "bob-full", root="private").status_code == 201)
check("a guest does not", add("secret.png", "gus-full", root="private").status_code == 403)
check("a guest adds from a visible one", add("pics/blue.png", "gus-full").status_code == 201)
check("a guest does not upload", upload(b"x", "a.png", "gus-full").status_code == 403)
check("a guest does not import a private library", client.post(
    "/api/emoji/import", json={"root": "private", "folder": ""}, headers=key("gus-full")).status_code == 403)
check("an unknown library", add("pics/red.png", root="nowhere").status_code == 403)
for bad in ("../outside.png", "pics/../../outside.png", "..\\outside.png", "pics/.hidden/secret.png",
            "pics/red.png\0", "", "."):
    resp = add(bad)
    check("path %r refused" % bad, resp.status_code == 400, resp.status_code)
resp = add(os.path.join(tmp, "outside.png"))
check("an absolute path stays in the library", resp.status_code == 404, resp.status_code)
check("a file that is not there", add("pics/nothing.png").status_code == 404)
check("a text file is no emoji", add("pics/notes.txt").status_code == 400)
check("import cannot leave the library", client.post(
    "/api/emoji/import", json={"folder": "../private"}, headers=key("ann-full")).status_code == 400)

# ---- the list's ETag ----------------------------------------------------------------------------------------------
first = index()
etag = first.headers.get("ETag")
body = first.get_json()
check("count and rev", body["count"] == 2 and body["rev"] > 0, body["rev"])
again = index(**{"If-None-Match": etag})
check("If-None-Match: 304", etag and again.status_code == 304 and not again.data, again.status_code)
check("another account's ETag is not this one's", index("bob-full", **{"If-None-Match": etag}).status_code == 200)
zipped = index(**{"Accept-Encoding": "gzip"})
check("the list goes gzipped", zipped.headers.get("Content-Encoding") == "gzip"
      and json.loads(__import__("gzip").decompress(zipped.data)) == body)
client.patch("/api/emoji/" + red["id"], json={"aliases": ["new"]}, headers=key("ann-full"))
after = index(**{"If-None-Match": etag})
check("a change: new rev and ETag", after.status_code == 200 and after.get_json()["rev"] > body["rev"]
      and after.headers.get("ETag") != etag, after.status_code)

# ---- the public links ---------------------------------------------------------------------------------------------
resp = public(red["id"])
im = picture(resp.data)
check("still: WebP with alpha, original size", resp.status_code == 200 and resp.mimetype == "image/webp"
      and im.size == (400, 300) and im.convert("RGBA").getpixel((399, 0))[3] == 0, (resp.status_code, im.size))
check("cache for a year, nosniff", resp.headers["Cache-Control"] == "public, max-age=31536000, immutable"
      and resp.headers["X-Content-Type-Options"] == "nosniff" and "Content-Disposition" not in resp.headers,
      dict(resp.headers))
sizes = {s: picture(public(red["id"], "?s=%d" % s).data).size for s in (48, 96, 160, 320)}
check("every size, longest side", sizes == {48: (48, 36), 96: (96, 72), 160: (160, 120), 320: (320, 240)}, sizes)
small = add("pics/small.png").get_json()
wait(small["id"])
check("never enlarged", picture(public(small["id"], "?s=320").data).size == (60, 40)
      and picture(public(small["id"], "?s=48").data).size == (48, 32))
check("f=webp of a picture is the picture", public(red["id"], "?f=webp&s=48").data == public(red["id"], "?s=48").data)
head = client.head("/api/public/e/" + red["id"])
check("HEAD", head.status_code == 200 and not head.data and int(head.headers["Content-Length"]) == len(resp.data))
resp = public(red["id"], **{"If-None-Match": resp.headers["ETag"]})
check("304 for the public link", resp.status_code == 304, resp.status_code)
for query in ("?s=47", "?s=", "?s=4096", "?s=048", "?s=48&s=96", "?f=mp4", "?f=", "?f=webp&f=webp"):
    resp = public(red["id"], query)
    check("%s is 400 and not cached" % query, resp.status_code == 400 and resp.headers["Cache-Control"] == "no-store",
          resp.status_code)
for bad in ("aaaaaaaaaaaa", "AAAA", red["id"].upper(), "..", "x" * 12):
    resp = public(bad)
    check("unknown id %s is 404" % bad, resp.status_code == 404
          and "immutable" not in resp.headers.get("Cache-Control", ""), resp.status_code)

turned = add("pics/turned.jpg").get_json()
wait(turned["id"])
resp = public(turned["id"])
im = picture(resp.data)
check("EXIF turn applied", (turned["w"], turned["h"]) == (200, 400) and im.size == (200, 400),
      (turned["w"], turned["h"], im.size))
check("no metadata in a picture", b"SECRETPLACE" not in resp.data and b"EXIF" not in resp.data
      and not dict(im.getexif()), im.info.keys())


def frames_of(data):
    im = picture(data)
    n = getattr(im, "n_frames", 1)
    total = 0
    for i in range(n):
        im.seek(i)
        im.load()
        total += im.info.get("duration", 0)
    im.seek(0)
    return im, n, total, im.convert("RGBA")


for name in ["anim.gif", "anim.webp"] + (["anim.avif"] if AVIF else []):
    entry = add("pics/" + name).get_json()
    done = wait(entry["id"])[entry["id"]]
    resp = public(entry["id"], "?s=160")
    check("%s: kind animated, made" % name, done["kind"] == "animated" and not done["error"]
          and resp.mimetype == "image/webp", (done["kind"], done["error"]))
    if resp.status_code == 200:
        im, n, total, first_frame = frames_of(resp.data)
        check("%s: animation kept (frames, time, alpha)" % name, n == 6 and abs(total - 720) <= 20
              and im.size == (160, 120) and first_frame.getpixel((159, 0))[3] == 0, (n, total, im.size))
if not AVIF:
    print("NOTE Pillow has no AVIF here: not checked")

clip = add("pics/clip.mp4").get_json()
webm = add("pics/alpha.webm").get_json()
done = wait(clip["id"], webm["id"])
for label, entry, size in (("mp4", clip, (400, 300)), ("webm", webm, (320, 240))):
    check("%s: a video, made" % label, done[entry["id"]]["kind"] == "video" and not done[entry["id"]]["error"]
          and (entry["w"], entry["h"]) == size, done[entry["id"]])
    resp = public(entry["id"], "?s=160")
    info = probe(resp.data)
    video = [s for s in info["streams"] if s["codec_type"] == "video"]
    check("%s: served as H.264 mp4" % label, resp.mimetype == "video/mp4" and video[0]["codec_name"] == "h264"
          and (video[0]["width"], video[0]["height"]) == (160, 120), video)
    check("%s: no metadata in the mp4" % label, b"SECRETPLACE" not in resp.data and b"+52.5" not in resp.data,
          info["format"].get("tags"))
    resp = public(entry["id"], "?f=webp")
    im, n, total, _ = frames_of(resp.data)
    check("%s: ?f=webp is an animated WebP, capped" % label, resp.mimetype == "image/webp" and n > 1
          and total <= 10_100 and max(im.size) <= 480 and b"SECRETPLACE" not in resp.data, (n, total, im.size))
check("webm: the WebP keeps alpha", frames_of(public(webm["id"], "?f=webp").data)[3].getpixel((0, 0))[3] == 0)
whole = public(clip["id"]).data
resp = public(clip["id"], **{"Range": "bytes=10-19"})
check("Range", resp.status_code == 206 and resp.data == whole[10:20]
      and resp.headers["Content-Range"] == "bytes 10-19/%d" % len(whole), (resp.status_code, resp.headers))
resp = public(clip["id"], **{"Range": "bytes=999999999-"})
check("a Range outside the file: 416, not cached", resp.status_code == 416
      and resp.headers["Cache-Control"] == "no-store", (resp.status_code, resp.headers.get("Cache-Control")))

# ---- what a file really is ----------------------------------------------------------------------------------------
two, eps = add("pics/two.jpg").get_json(), add("pics/eps.jpg").get_json()
done = wait(two["id"], eps["id"])
check("a photo with a second picture in it is a still", done[two["id"]]["ready"] and done[two["id"]]["kind"] == "image"
      and not getattr(Image.open(io.BytesIO(public(two["id"]).data)), "is_animated", False), done[two["id"]])
check("an EPS under another name is refused", done[eps["id"]]["error"] and not done[eps["id"]]["ready"], done[eps["id"]])

# ---- broken files -------------------------------------------------------------------------------------------------
bad = [add("pics/" + n).get_json() for n in ("broken.png", "broken.mp4", "playlist.mp4")]
done = wait(*[b["id"] for b in bad])
for b in bad:
    e = done[b["id"]]
    check("%s: marked with an error" % e["path"], e["error"] and not e["ready"] and tmp not in e["error"], e)
    check("%s: not served" % e["path"], public(e["id"]).status_code == 404)
good = add("pics/anim.gif", "bob-full").get_json()
check("the queue goes on after them", wait(good["id"])[good["id"]]["ready"])
check("no half-made folders", not [n for n in os.listdir(names()["CACHE_DIR"]) if n.endswith(".tmp")])
check("a failed one is tried again when added again", add("pics/broken.png").status_code == 200
      and wait(bad[0]["id"])[bad[0]["id"]]["error"])

# ---- upload -------------------------------------------------------------------------------------------------------
buf = io.BytesIO()
disc((200, 200), (1, 2, 3, 255)).save(buf, "PNG")
data = buf.getvalue()
resp = upload(data, "My Emoji.png", name="mine", aliases="one,two", source="favorites", mtime="1600000000000")
up = resp.get_json()
saved = os.path.join(downloads, "Reactions", "My Emoji.png")
check("upload: saved in its folder and added", resp.status_code == 201 and up["path"] == "Reactions/My Emoji.png"
      and up["root"] == "downloads" and up["aliases"] == ["one", "two"] and os.path.getsize(saved) == len(data)
      and abs(os.path.getmtime(saved) - 1600000000) < 2, (resp.status_code, up))
resp = upload(data, "My Emoji.png", name="mine")
check("the same upload again: the same entry, no second file", resp.status_code == 200
      and resp.get_json()["id"] == up["id"] and os.listdir(os.path.join(downloads, "Reactions")) == ["My Emoji.png"],
      (resp.data, os.listdir(os.path.join(downloads, "Reactions"))))
check("uploaded: made", wait(up["id"])[up["id"]]["ready"])
check("the listings are told", until(lambda: "caches" in CHANGED, 30), CHANGED)
os.remove(saved)
resp = upload(data, "again.png")
check("its file gone: the upload brings it back under the same id", resp.status_code == 200
      and resp.get_json()["id"] == up["id"] and resp.get_json()["path"] == "Reactions/again.png", resp.data)
other = io.BytesIO()
disc((200, 200), (4, 5, 6, 255)).save(other, "PNG")
resp = upload(other.getvalue(), "My Emoji.png", name="mine")
check("upload with a taken name: 409, nothing saved", resp.status_code == 409
      and os.listdir(os.path.join(downloads, "Reactions")) == ["again.png"], os.listdir(os.path.join(downloads, "Reactions")))
resp = upload(other.getvalue(), "../../..\\escape.png")
check("an upload's name is one name", resp.status_code == 201 and resp.get_json()["path"] == "Reactions/escape.png",
      resp.data)
for filename in ("x.svg", "x.html", "x.mp3", "...", "noext"):
    resp = upload(b"<svg/>", filename)
    check("upload of %s refused" % filename, resp.status_code == 400, resp.status_code)
for size in (60_000, 65_536, 131_072, 580_000, 1_300_000, 6_000_000):
    pixels = os.urandom(3 * 64 * 64)
    raw = io.BytesIO()
    Image.frombytes("RGB", (64, 64), pixels).save(raw, "PNG")
    big = raw.getvalue() + os.urandom(size - len(raw.getvalue()))       # a picture with a tail: the size counts here
    resp = upload(big, "size%d.png" % size, name="size_%d" % size, aliases="one,two")
    saved = os.path.join(downloads, "Reactions", "size%d.png" % size)
    check("upload of %d bytes: saved unchanged" % size, resp.status_code == 201 and os.path.isfile(saved)
          and open(saved, "rb").read() == big, (resp.status_code, resp.get_json()))
    if resp.status_code == 201:
        client.delete("/api/emoji/" + resp.get_json()["id"], headers=key("ann-full"))
        os.remove(saved)
resp = upload(data, "fields.png", name="fields", tags="x" * 2_000_000)
check("text fields of 2 MB: refused", resp.status_code == 400, resp.status_code)
check("an empty file is refused", upload(b"", "e.png").status_code == 400)
resp = client.post("/api/emoji/upload", data={"file": (io.BytesIO(b"a"), "a.png"), "second": (io.BytesIO(b"b"), "b.png")},
                   content_type="multipart/form-data", headers=key("ann-full"))
check("two files in one request are refused", resp.status_code == 400, resp.status_code)
check("not multipart", client.post("/api/emoji/upload", data=b"x", headers=key("ann-full")).status_code == 400)
names()["MAX_REQUEST_BYTES"] = 100
check("too large: 413", upload(data, "big.png").status_code == 413)
names()["MAX_REQUEST_BYTES"] = 10 ** 9
check("no temp files are left", sorted(os.listdir(os.path.join(downloads, "Reactions"))) == ["again.png", "escape.png"],
      os.listdir(os.path.join(downloads, "Reactions")))

# ---- delete -------------------------------------------------------------------------------------------------------
resp = client.delete("/api/emoji/" + red["id"], headers=key("ann-full"))
check("delete", resp.status_code == 200 and red["id"] not in entries(), resp.data)
resp = public(red["id"])
check("a deleted id is 404 and not cached", resp.status_code == 404 and resp.headers["Cache-Control"] == "no-store")
check("its renditions are gone, the library file is not",
      not os.path.exists(os.path.join(names()["CACHE_DIR"], red["id"])) and os.path.isfile(make("pics/red.png")))
check("delete again: 404", client.delete("/api/emoji/" + red["id"], headers=key("ann-full")).status_code == 404)
new_red = add("pics/red.png").get_json()
check("added again: a new id", new_red["id"] != red["id"] and red["id"] in names()["STORE"].gone)
wait(new_red["id"])

# ---- the words arrive later ---------------------------------------------------------------------------------------
rev = index().get_json()["rev"]
media_ai.upsert(conn, "downloads", "pics/blue.png", 1, "image", {"caption": "a blue disc"})
conn.commit()
names()["refresh_words"]()
check("the words are looked up again", entries()[blue["id"]]["caption"] == "a blue disc"
      and index().get_json()["rev"] > rev, entries()[blue["id"]])
rev = index().get_json()["rev"]
names()["refresh_words"]()
check("nothing new: no new rev", index().get_json()["rev"] == rev)

# ---- import -------------------------------------------------------------------------------------------------------
for i in range(4):
    make_png("folder/sub/%d.png" % i, size=(50, 50), colour=(i * 40, 9, 9, 255))
make_png("folder/.trash/x.png", colour=(9, 9, 99, 255))
shutil.copy(make("folder/sub/0.png"), make("folder/copy-of-0.png"))
with open(make("folder/broken.gif"), "wb") as fh:
    fh.write(b"GIF89a broken")


def job():
    return client.get("/api/emoji/import", headers=key("ann-full")).get_json()


check("no import yet", job() == {"state": "none"}, job())
resp = client.post("/api/emoji/import", json={"folder": "folder"}, headers=key("ann-full"))
check("import: 202", resp.status_code == 202 and resp.get_json()["state"] == "running", resp.data)
check("import: done with counts", until(lambda: job()["state"] == "done", 60)
      and (job()["total"], job()["added"], job()["existing"], job()["failed"]) == (6, 5, 1, 0), job())
imported = [e for e in entries().values() if e["source"] == "folder:folder"]
check("imported entries", len(imported) == 5, len(imported))
wait(*[e["id"] for e in imported])
client.post("/api/emoji/import", json={"folder": "folder"}, headers=key("ann-full"))
check("import again: nothing new", until(lambda: job()["state"] == "done", 60) and job()["added"] == 0
      and job()["existing"] == 6, job())
check("another account sees no job of this one",
      client.get("/api/emoji/import", headers=key("bob-full")).get_json() == {"state": "none"})

# ---- safe restart -------------------------------------------------------------------------------------------------
probe_fn = restart.probes["emoji"]
check("idle: the safe restart has nothing to wait for", until(lambda: probe_fn() == [], 60), probe_fn())
restart.open.clear()
held = []
for i in range(5):
    make_png("queue/%d.png" % i, size=(80, 80), colour=(7, i * 40, 7, 255))
    held.append(add("queue/%d.png" % i).get_json()["id"])
for i in range(3):
    make_png("later/%d.png" % i, size=(80, 80), colour=(8, i * 40, 8, 255))
client.post("/api/emoji/import", json={"folder": "later", "source": "curated"}, headers=key("ann-full"))
time.sleep(1.5)
check("while draining nothing starts and nothing is waited for",
      probe_fn() == [] and not any(entries()[i]["ready"] for i in held) and job()["done"] == 0, (probe_fn(), job()))

# the process ends with the queue full: the next one finds it on disk
PART.host.shutdown()
old = names()
restart.open.set()
time.sleep(1)
check("nothing was made after the shutdown", not any(old["STORE"].entries[i]["ready"] for i in held))
boot()
done = wait(*held)
check("after the restart the queue goes on", all(e["ready"] for e in done.values()), done)
check("and so does the import", until(lambda: job()["state"] == "done", 60) and job()["added"] == 3, job())
check("deleted ids are remembered", red["id"] in names()["STORE"].gone and public(red["id"]).status_code == 404)
check("ready entries are served after a restart", public(new_red["id"]).status_code == 200)

# cut off in the middle of one
make_mp4("queue/long.mp4", seconds=40, size="1280x720")
long_ = add("queue/long.mp4").get_json()["id"]
probe_fn = restart.probes["emoji"]
check("a render under way is what a safe restart waits for", until(lambda: probe_fn() == ["emoji " + long_], 30), probe_fn())
time.sleep(0.5)
old = names()
PART.host.shutdown()
check("shutdown stops it", until(lambda: not old["_running"], 15), old["_running"])
time.sleep(0.5)
e = old["STORE"].entries[long_]
check("cut off is not broken", not e["ready"] and not e["error"], e)
boot()
e = wait(long_, timeout=300)[long_]
check("made after the restart", e["ready"] and not e["error"], e)

# a renderer that takes too long
names()["RENDER_TIMEOUT"] = 0.2
make_mp4("queue/slow.mp4", seconds=20, size="1280x720")
slow = add("queue/slow.mp4").get_json()["id"]
e = wait(slow)[slow]
check("a time limit", "longer than" in e["error"] and not e["ready"], e)

# the cache deleted by hand is made again
PART.host.shutdown()
time.sleep(1)
shutil.rmtree(os.path.join(names()["CACHE_DIR"], new_red["id"]))
boot()
check("a lost rendition folder is made again", wait(new_red["id"])[new_red["id"]]["ready"]
      and public(new_red["id"]).status_code == 200)
PART.host.shutdown()

shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if not FAILS else "%d FAILED" % len(FAILS))
sys.exit(1 if FAILS else 0)
