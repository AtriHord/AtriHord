"""Face previews are upright: media_face_thumb on photos with every EXIF orientation, with none,
and on a video frame that was turned. Needs ffmpeg, Flask and Pillow; everything in a temp folder.

    venv/bin/python face_thumb_check.py [<staged server.py>]
"""
import ast
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

import flask
from PIL import Image, ImageDraw, ImageOps

BASE = os.environ.get("ATRIHORD_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(BASE, "server.py")
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(SERVER))
tmp = tempfile.mkdtemp(prefix="face_thumb_check_")
os.environ["MEDIA_AI_DIR"] = os.path.join(tmp, "ai")
os.makedirs(os.environ["MEDIA_AI_DIR"])
import media_ai               # noqa: E402

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail != "" and not cond else ""))


app = flask.Flask("check")
ns = {"app": app, "os": os, "json": json, "subprocess": subprocess, "send_file": flask.send_file, "media_ai": media_ai,
      "BASE_DIR": tmp, "FACE_THUMB_DIR": os.path.join(tmp, "cache"), "FACE_THUMB_PX": 200,
      "get_authenticated_user": lambda: {"username": "ann"}, "root_visible_to": lambda user, root: root == "r",
      "resolve_media_path": lambda root, rel: os.path.join(tmp, rel)}
want = {"TURN_FILTERS", "EXIF_FILTERS", "exif_turn_filter", "media_face_thumb"}
nodes = [n for n in ast.parse(open(SERVER, encoding="utf-8").read()).body
         if (isinstance(n, ast.FunctionDef) and n.name in want)
         or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in want)]
exec(compile(ast.Module(body=nodes, type_ignores=[]), SERVER, "exec"), ns)
client = app.test_client()
conn = media_ai.connect(tmp)

# The "face": four corners of different colours around (400, 260), in a picture that is not square.
COLOURS = {"top left": (220, 30, 30), "top right": (30, 180, 30), "bottom left": (30, 30, 220), "bottom right": (230, 210, 30)}
upright = Image.new("RGB", (900, 600), (128, 128, 128))
draw = ImageDraw.Draw(upright)
for (x, y), c in zip(((340, 200), (400, 200), (340, 260), (400, 260)), COLOURS.values()):
    draw.rectangle((x, y, x + 59, y + 59), fill=c)
UNDO = {1: None, 2: "FLIP_LEFT_RIGHT", 3: "ROTATE_180", 4: "FLIP_TOP_BOTTOM", 5: "TRANSPOSE", 6: "ROTATE_90", 7: "TRANSVERSE", 8: "ROTATE_270"}


def face_box(img):
    """Where the coloured square is in the picture as stored: what the detector reports."""
    px = img.load()
    hits = [(x, y) for x in range(0, img.width, 4) for y in range(0, img.height, 4) if max(px[x, y]) - min(px[x, y]) > 60]
    xs, ys = [h[0] for h in hits], [h[1] for h in hits]
    return [min(xs), min(ys), max(xs) - min(xs) + 4, max(ys) - min(ys) + 4]


def add(name, box, kind="image", ts=None, turn=None):
    mid = conn.execute("INSERT INTO media(root,path,size,kind) VALUES('r',?,1,?)", (name, kind)).lastrowid
    fid = conn.execute("INSERT INTO faces(media_id,bbox,frame_ts,frame_turn) VALUES(?,?,?,?)", (mid, json.dumps(box), ts, turn)).lastrowid
    conn.commit()
    return fid


def shown(fid):
    """The colours of the four quarters of the preview, by name; None where it is something else."""
    r = client.get(f"/api/media/face/{fid}/thumb")
    if r.status_code != 200:
        return r.status_code
    img = Image.open(io.BytesIO(r.data)).convert("RGB")
    out = []
    for fx, fy in ((.4, .4), (.6, .4), (.4, .6), (.6, .6)):
        p = img.getpixel((int(img.width * fx), int(img.height * fy)))
        out.append(next((n for n, c in COLOURS.items() if all(abs(a - b) < 60 for a, b in zip(p, c))), None))
    return out


for value, undo in UNDO.items():
    stored = upright.transpose(getattr(Image.Transpose, undo)) if undo else upright
    exif = Image.Exif()
    exif[0x0112] = value
    name = f"exif{value}.jpg"
    stored.save(os.path.join(tmp, name), quality=95, exif=exif)
    with Image.open(os.path.join(tmp, name)) as im:
        assert ImageOps.exif_transpose(im).size == upright.size
    got = shown(add(name, face_box(stored)))
    check(f"photo with EXIF orientation {value}: the face is upright", got == list(COLOURS), got)
upright.save(os.path.join(tmp, "none.jpg"), quality=95)
check("photo without a note: as stored", shown(add("none.jpg", face_box(upright))) == list(COLOURS))
upright.save(os.path.join(tmp, "p.png"))
check("png: as stored", shown(add("p.png", face_box(upright))) == list(COLOURS))
side = upright.transpose(Image.Transpose.ROTATE_90)
side.save(os.path.join(tmp, "side.png"))
subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", os.path.join(tmp, "side.png"), "-t", "1", "-pix_fmt", "yuv420p",
                os.path.join(tmp, "v.mp4")], check=True, timeout=60)
got = shown(add("v.mp4", face_box(upright), "video", 0.2, 90))
check("a video filmed sideways is still turned before the crop", got == list(COLOURS), got)
with open(os.path.join(tmp, "broken.jpg"), "wb") as fh:
    fh.write(b"not a picture")
check("a broken photo is a plain 404", shown(add("broken.jpg", [1, 1, 50, 50])) == 404)

conn.close()
shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if ok else "SOME CHECKS FAILED")
sys.exit(0 if ok else 1)
