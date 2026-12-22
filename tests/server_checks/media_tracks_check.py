"""media_tracks.py and the /api/media/tracks* routes out of a STAGED server.py's AST.

The test video is made with ffmpeg: 12 s, two audio tracks (AAC English 440 Hz, AC-3 Japanese 880 Hz with
a title), three embedded subtitle tracks (SRT English with an {\\an8} line, ASS German with \\pos and
italics, PGS Japanese - written by this file, since ffmpeg has no PGS encoder) and sidecar files beside it.

  venv/bin/python media_tracks_check.py <staged server.py>
  python media_tracks_check.py --make <dir> [seconds]   only write the test files (for the browser and VR tests)
"""
import ast
import atexit
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time

FFMPEG = os.environ.get("FFMPEG", "ffmpeg")

SRT_EN = """1
00:00:01,000 --> 00:00:03,000
Hello <i>there</i>

2
00:00:04,000 --> 00:00:06,500
{\\an8}A line at the top

3
00:00:07,000 --> 00:00:09,000
Two lines,
second one
"""

ASS_DE = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,48,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1
Style: Thoughts,Arial,48,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,-1,0,0,100,100,0,0,1,2,0,8,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,Hallo {\\i1}Welt{\\i0}
Dialogue: 0,0:00:04.00,0:00:06.00,Thoughts,,0,0,0,,Gedanken oben
Dialogue: 0,0:00:07.00,0:00:09.00,Default,,0,0,0,,{\\pos(960,540)\\an5}Schild in der Mitte
Dialogue: 0,0:00:07.00,0:00:09.00,Default,,0,0,0,,{\\p1}m 0 0 l 100 0 100 100 0 100{\\p0}
Comment: 0,0:00:07.00,0:00:09.00,Default,,0,0,0,,nicht zeigen
"""

# The PGS test picture: 64 x 16 at (100, 200) on a 320 x 240 screen, top half white, bottom half red.
PGS_W, PGS_H, PGS_X, PGS_Y, SCREEN_W, SCREEN_H = 64, 16, 100, 200, 320, 240


def _pgs_segment(kind, payload, pts):
    return b"PG" + struct.pack(">IIBH", int(pts * 90000), 0, kind, len(payload)) + payload


def _rle(rows):
    out = bytearray()
    for row in rows:
        i = 0
        while i < len(row):
            c = row[i]
            n = 1
            while i + n < len(row) and row[i + n] == c and n < 16383:
                n += 1
            if c == 0:
                out += bytes([0, n]) if n < 64 else bytes([0, 0x40 | (n >> 8), n & 0xFF])
            elif n == 1:
                out += bytes([c])
            elif n < 64:
                out += bytes([0, 0x80 | n, c])
            else:
                out += bytes([0, 0xC0 | (n >> 8), n & 0xFF, c])
            i += n
        out += b"\x00\x00"
    return bytes(out)


def pgs_bytes(events):
    """events: [(start, end)] -> a .sup with the test picture shown from start to end each time."""
    rows = [[1] * PGS_W for _ in range(PGS_H // 2)] + [[2] * PGS_W for _ in range(PGS_H // 2)]
    rle = _rle(rows)
    out = bytearray()
    for k, (start, end) in enumerate(events):
        pcs = struct.pack(">HHBHBBBB", SCREEN_W, SCREEN_H, 0x10, 2 * k, 0x80, 0, 0, 1)
        pcs += struct.pack(">HBBHH", 0, 0, 0, PGS_X, PGS_Y)
        wds = struct.pack(">BBHHHH", 1, 0, PGS_X, PGS_Y, PGS_W, PGS_H)
        pds = struct.pack(">BB", 0, 0) + bytes([0, 16, 128, 128, 0, 1, 235, 128, 128, 255, 2, 81, 240, 90, 255])
        ods = struct.pack(">HBB", 0, 0, 0xC0) + (len(rle) + 4).to_bytes(3, "big") + struct.pack(">HH", PGS_W, PGS_H) + rle
        for kind, payload in ((0x16, pcs), (0x17, wds), (0x14, pds), (0x15, ods), (0x80, b"")):
            out += _pgs_segment(kind, payload, start)
        clear = struct.pack(">HHBHBBBB", SCREEN_W, SCREEN_H, 0x10, 2 * k + 1, 0x00, 0, 0, 0)
        for kind, payload in ((0x16, clear), (0x17, wds), (0x80, b"")):
            out += _pgs_segment(kind, payload, end)
    return bytes(out)


PGS_EVENTS = [(2.0, 4.0), (8.0, 10.5)]


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(" ".join(cmd) + "\n" + r.stderr[-800:])


def make_fixture(d, seconds=12):
    """Writes d/Movie.mkv (+ sidecars) and d/plain.mp4 (one AAC track, no subtitles). -> path of Movie.mkv."""
    os.makedirs(d, exist_ok=True)
    w = lambda name, text: open(os.path.join(d, name), "w", encoding="utf-8").write(text)
    w("src_en.srt", SRT_EN)
    w("src_de.ass", ASS_DE)
    with open(os.path.join(d, "src_ja.sup"), "wb") as f:
        f.write(pgs_bytes(PGS_EVENTS))
    movie = os.path.join(d, "Movie.mkv")
    # -copyts: ffmpeg would otherwise move each input to start at 0, the subtitle files' first cue included.
    run([FFMPEG, "-v", "error", "-y", "-copyts",
         "-f", "lavfi", "-i", f"testsrc=size={SCREEN_W}x{SCREEN_H}:rate=25:duration={seconds}",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
         "-f", "lavfi", "-i", f"sine=frequency=880:duration={seconds}",
         "-i", os.path.join(d, "src_en.srt"), "-i", os.path.join(d, "src_de.ass"), "-i", os.path.join(d, "src_ja.sup"),
         "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:s", "-map", "4:s", "-map", "5:s",
         "-c:v", "libx264", "-preset", "ultrafast", "-g", "25", "-pix_fmt", "yuv420p",
         "-c:a:0", "aac", "-c:a:1", "ac3", "-c:s:0", "srt", "-c:s:1", "ass", "-c:s:2", "copy",
         "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=jpn", "-metadata:s:a:1", "title=Commentary",
         "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=ger", "-metadata:s:s:2", "language=jpn",
         "-disposition:a:0", "default", "-disposition:a:1", "0", "-disposition:s:2", "forced",
         movie])
    w("Movie.en.forced.srt", "1\n00:00:00,500 --> 00:00:02,000\nForced sidecar\n")
    w("Movie.fr.ass", ASS_DE.replace("Hallo", "Bonjour"))
    os.makedirs(os.path.join(d, "Subs", "Movie"), exist_ok=True)
    w(os.path.join("Subs", "Movie", "2_Spanish.srt"), "1\n00:00:01,000 --> 00:00:02,000\nHola\n")
    w("Other.en.srt", "1\n00:00:01,000 --> 00:00:02,000\nnot this movie's\n")
    for name in ("src_en.srt", "src_de.ass", "src_ja.sup"):
        os.remove(os.path.join(d, name))
    run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size=160x120:rate=25:duration=4",
         "-f", "lavfi", "-i", "sine=frequency=300:duration=4", "-c:v", "libx264", "-preset", "ultrafast",
         "-pix_fmt", "yuv420p", "-c:a", "aac", os.path.join(d, "plain.mp4")])
    return movie


if len(sys.argv) in (3, 4) and sys.argv[1] == "--make":
    print(make_fixture(os.path.abspath(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) == 4 else 12))
    sys.exit(0)

BASE = os.environ.get("ATRIHORD_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER = os.path.abspath(sys.argv[1])
STAGE = os.path.dirname(SERVER)
sys.path.insert(0, BASE)
sys.path.insert(0, STAGE)
tmp = tempfile.mkdtemp(prefix="media_tracks_check_")
atexit.register(shutil.rmtree, tmp, True)
import media_tracks as mt  # noqa: E402

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail and not cond else ""), flush=True)


lib = os.path.join(tmp, "downloads")
movie = make_fixture(os.path.join(lib, "Series", "Show"))
plain = os.path.join(lib, "Series", "Show", "plain.mp4")

# ---- probing --------------------------------------------------------------------------------
tr = mt.probe(movie)
au = tr["audio"]
check("two audio tracks, in file order", [a["n"] for a in au] == [0, 1], au)
check("... with their languages", [a["lang"] for a in au] == ["eng", "jpn"], au)
check("... the title of the second", au[1]["title"] == "Commentary" and "Commentary" in au[1]["label"], au[1])
check("AAC plays in the browser, AC-3 does not", au[0]["native"] is True and au[1]["native"] is False, au)
check("the default flag is read", au[0]["default"] is True and au[1]["default"] is False, au)
emb = [s for s in tr["subtitles"] if s["source"] == "embedded"]
check("three embedded subtitle tracks", len(emb) == 3, emb)
check("... SRT and ASS are text, PGS a picture", [s["kind"] for s in emb] == ["text", "text", "picture"], emb)
check("... languages", [s["lang"] for s in emb] == ["eng", "ger", "jpn"], emb)
check("... the PGS one is forced", emb[2]["forced"] is True and emb[0]["forced"] is False, emb)
side = {s["id"]: s for s in tr["subtitles"] if s["source"] == "sidecar"}
check("sidecars of this video are found, another video's are not",
      set(side) == {"f:Movie.en.forced.srt", "f:Movie.fr.ass", "f:Subs/Movie/2_Spanish.srt"}, sorted(side))
check("a sidecar's name gives language and flags",
      side["f:Movie.en.forced.srt"]["lang"] == "eng" and side["f:Movie.en.forced.srt"]["forced"]
      and side["f:Movie.fr.ass"]["lang"] == "fre", side)
check("... a word it does not know becomes the title", side["f:Subs/Movie/2_Spanish.srt"]["lang"] == "spa", side)
check("duration is read", 11.5 < tr["duration"] < 12.5, tr["duration"])
tp = mt.probe(plain)
check("a plain video: one native track and no subtitles", len(tp["audio"]) == 1 and tp["audio"][0]["native"]
      and tp["subtitles"] == [], tp)


# Same-language tracks without titles (Blu-ray remuxes: full dialogue + signs/songs, told apart by mkvmerge's
# NUMBER_OF_FRAMES statistics tag).
def _rsub(i, events, title="", forced=False):
    return {"id": i, "lang": "ger", "title": title, "kind": "picture", "forced": forced, "events": events,
            "role": mt._title_role(title), "label": mt._label("ger", title, ["Forced" if forced else "", "picture"])}


r = mt.mark_roles([_rsub("a", 145), _rsub("b", 487)])
check("same language: few events = signs, most = full", [(x["role"], x["label"]) for x in r]
      == [("signs", "German · signs · picture"), ("full", "German · full · picture")], r)
r = mt.mark_roles([_rsub("a", 300), _rsub("b", 320)])
check("... similar counts are numbered", [x["label"] for x in r] == ["German 1 · picture", "German 2 · picture"], r)
r = mt.mark_roles([_rsub("a", None), _rsub("b", None)])
check("... no counts are numbered", [x["label"] for x in r] == ["German 1 · picture", "German 2 · picture"], r)
r = mt.mark_roles([_rsub("a", 3, "Signs & Songs"), _rsub("b", 400)])
check("... a title decides the role and keeps its label", r[0]["role"] == "signs" and r[0]["label"]
      == "German · Signs & Songs · picture" and r[1]["role"] == "full", r)
check("the statistics tag is read in either spelling", mt._event_count({"number_of_frames-eng": "487"}) == 487
      and mt._event_count({"number_of_frames": "x"}) is None and mt._event_count({}) is None)
pc = mt.ProbeCache()
check("the probe cache answers the same", pc.get(movie) == tr and pc.get(movie) is pc.get(movie))

# ---- text conversion ------------------------------------------------------------------------
vtt = mt.srt_to_vtt(SRT_EN)
check("SRT -> WebVTT", vtt.startswith("WEBVTT") and "00:00:01.000 --> 00:00:03.000" in vtt, vtt)
check("... italics kept", "Hello <i>there</i>" in vtt, vtt)
check("... {\\an8} becomes a top line", "00:00:04.000 --> 00:00:06.500 line:5%,start\nA line at the top" in vtt, vtt)
check("... two lines stay two lines", "Two lines,\nsecond one" in vtt, vtt)
avtt = mt.ass_to_vtt(ASS_DE)
check("ASS -> WebVTT: italic override", "Hallo <i>Welt</i>" in avtt, avtt)
check("... a top-aligned style is a top line", "line:5%,start\n<i>Gedanken oben</i>" in avtt, avtt)
check("... \\pos is a position on the screen",
      "line:50.0%,center position:50.0% align:center\nSchild in der Mitte" in avtt, avtt)
check("... drawings and comments are left out", "m 0 0" not in avtt and "nicht zeigen" not in avtt, avtt)
check("an ASS cue of tags only is dropped", mt.ass_to_vtt(ASS_DE.replace("Hallo {\\i1}Welt{\\i0}", "{\\i1}{\\i0}"))
      .count("-->") == 2)
check("text is escaped for WebVTT", "a &lt;b&gt; &amp; c" in mt.srt_to_vtt("1\n00:00:01,000 --> 00:00:02,000\na <b> & c\n")
      or "a <b> &amp; c" in mt.srt_to_vtt("1\n00:00:01,000 --> 00:00:02,000\na <b> & c\n"))

# ---- extraction -----------------------------------------------------------------------------
ex = mt.Extractor(os.path.join(tmp, "cache"))
check("nothing extracted at first", ex.state(movie, tr) == "idle")
ex.start(movie, tr)
for _ in range(200):
    if ex.state(movie, tr) != "running":
        break
    time.sleep(0.05)
check("extraction finishes", ex.state(movie, tr) == "done", ex.state(movie, tr))
st, data, mime = mt.subtitle_payload(movie, tr, emb[0]["id"], ex)
check("the embedded SRT comes back as WebVTT with its top line",
      st == "ready" and mime.startswith("text/vtt") and b"line:5%" in data and b"Hello <i>there</i>" in data, data[:300])
st, data, _ = mt.subtitle_payload(movie, tr, emb[1]["id"], ex)
check("the embedded ASS keeps its \\pos sign", st == "ready" and b"Schild in der Mitte" in data
      and b"position:50.0%" in data, data[:400])
st, data, mime = mt.subtitle_payload(movie, tr, emb[2]["id"], ex)
check("the PGS track comes back as raw PGS", st == "ready" and mime == "application/octet-stream" and data[:2] == b"PG",
      data[:20])
segs = []
i = 0
while i + 13 <= len(data):
    pts, _, kind, size = struct.unpack(">IIBH", data[i + 2:i + 13])
    segs.append((pts / 90000, kind))
    i += 13 + size
# (+23 ms at most: the muxer moved the file so the AAC priming does not start before 0)
check("... with its display sets at their times",
      [round(t, 1) for t, k in segs if k == 0x16] == [2.0, 4.0, 8.0, 10.5],
      segs)
pgs_file = os.path.join(tmp, "extracted.sup")
open(pgs_file, "wb").write(data)
st, data, _ = mt.subtitle_payload(movie, tr, "f:Movie.fr.ass", ex)
check("a sidecar ASS is converted on request", st == "ready" and b"Bonjour" in data)
st, data, _ = mt.subtitle_payload(movie, tr, "f:../../etc/passwd", ex)
check("a sidecar id that is not one of the video's is refused", st == "missing", (st, data))
check("a second extractor over the same cache finds it done", mt.Extractor(os.path.join(tmp, "cache")).state(movie, tr) == "done")
os.utime(movie, (time.time() + 5, time.time() + 5))
tr2 = mt.probe(movie)
check("a changed file is extracted again (the cache is per file version)", ex.state(movie, tr2) == "idle")
bad = os.path.join(tmp, "broken.mkv")
open(bad, "wb").write(b"not a video")
ex.start(bad, {"subtitles": [{"source": "embedded", "kind": "text", "index": 2, "id": "s2"}]})
for _ in range(100):
    if ex.state(bad, {"subtitles": [{"source": "embedded", "kind": "text", "index": 2, "id": "s2"}]}) != "running":
        break
    time.sleep(0.05)
check("a failed extraction says why and is not retried in a loop",
      ex.state(bad, {"subtitles": [{"source": "embedded", "kind": "text", "index": 2, "id": "s2"}]}).startswith("failed"))

# ---- the PGS decoder in the browser (web_files/js/tracks-core.js) ----------------------------
core = os.path.join(BASE, "web_files", "js", "tracks-core.js")
node = shutil.which("node")
if node and os.path.exists(core):
    script = f"""
      globalThis.window = globalThis;
      require({json.dumps(core)});
      const MT = globalThis.MediaTracks;
      const buf = require('fs').readFileSync({json.dumps(pgs_file)});
      const cues = MT.parsePgs(new Uint8Array(buf));
      const out = cues.map((c) => {{
        const o = c.objects[0];
        const img = MT.decodePgsObject(o);
        const px = (x, y) => Array.from(img.data.slice((y * o.w + x) * 4, (y * o.w + x) * 4 + 4));
        return {{ start: c.start, end: c.end, sw: c.screenW, sh: c.screenH, x: o.x, y: o.y, w: o.w, h: o.h,
                 top: px(5, 2), bottom: px(5, 12) }};
      }});
      const vt = MT.parseVtt("WEBVTT\\n\\n00:00:04.000 --> 00:00:06.500 line:5%,start\\nA <i>top</i>\\n\\n00:01:00.000 --> 00:01:02.000\\nB\\n");
      const gate = [{{ id: "s3", lang: "ger", kind: "picture", default: true, forced: false, role: "signs" }},
                    {{ id: "s4", lang: "ger", kind: "picture", default: true, forced: false, role: "full" }}];
      const pick = [MT.pickSub(gate, {{ subs_on: true, sub_lang: "ger" }}, "jpn"), MT.pickSub(gate, {{ subs_on: true }}, "jpn"),
                    MT.pickSub(gate, {{ subs_on: false }}, "ger")];
      console.log(JSON.stringify({{ out, vt, pick, active: MT.activeCues(vt, 5).length, none: MT.activeCues(vt, 7).length }}));
    """
    r = subprocess.run([node, "-e", script], capture_output=True, text=True)
    try:
        res = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        res = None
    check("node runs the decoder", res is not None, r.stderr[-500:])
    if res:
        out = res["out"]
        check("PGS: two pictures with their times",
              [(round(c["start"], 1), round(c["end"], 1)) for c in out] == [(2, 4), (8, 10.5)], out)
        c0 = out[0] if out else {}
        check("... placed where the stream says", (c0.get("x"), c0.get("y"), c0.get("w"), c0.get("h"), c0.get("sw"))
              == (PGS_X, PGS_Y, PGS_W, PGS_H, SCREEN_W), c0)
        check("... white on top", all(v > 240 for v in c0.get("top", [0])[:3]) and c0["top"][3] == 255, c0.get("top"))
        b = c0.get("bottom", [0, 0, 0, 0])
        check("... red at the bottom (BT.601 for a small screen)", b[0] > 200 and b[1] < 60 and b[2] < 60 and b[3] == 255, b)
        vt = res["vt"]
        check("WebVTT parser: times, placement, text", vt[0]["start"] == 4 and vt[0]["end"] == 6.5
              and vt[0]["line"] == 5 and vt[0]["lineAlign"] == "start" and vt[0]["text"] == "A <i>top</i>", vt)
        check("... minutes are read", vt[1]["start"] == 60, vt)
        check("activeCues picks what is on screen", res["active"] == 1 and res["none"] == 0, res)
        check("pickSub: the full track before signs, also when both are default; off shows neither",
              res["pick"] == ["s4", "s4", None], res["pick"])
else:
    print("skip the browser decoder: no node or no tracks-core.js")

# ---- the server -----------------------------------------------------------------------------
tree = ast.parse(open(SERVER, encoding="utf-8").read())
defs = {}
ns = {"__name__": "harness", "__file__": os.path.join(BASE, "server.py")}
for node_ in tree.body:
    if isinstance(node_, (ast.Import, ast.ImportFrom)):
        try:
            exec(compile(ast.Module(body=[node_], type_ignores=[]), SERVER, "exec"), ns)
        except Exception:
            pass
    elif isinstance(node_, (ast.FunctionDef, ast.ClassDef)):
        defs[node_.name] = node_
    elif isinstance(node_, ast.Assign):
        for t in node_.targets:
            if isinstance(t, ast.Name):
                defs.setdefault(t.id, node_)


def resolve(thunk):
    for _ in range(300):
        try:
            return thunk()
        except NameError as exc:
            missing = getattr(exc, "name", None) or str(exc).split("'")[1]
            if missing in ns or missing not in defs:
                raise
            load(missing)
    raise RuntimeError("names did not resolve")


def load(name):
    code = compile(ast.Module(body=[defs[name]], type_ignores=[]), SERVER, "exec")
    resolve(lambda: exec(code, ns))


check("the server imports media_tracks from its own directory", ns.get("media_tracks") is mt)
ns["BASE_DIR"] = tmp
ns["DEFAULT_ROOT_ID"] = "downloads"
load("app")
ns["_tracks_probe"] = mt.ProbeCache()
ns["_tracks_extractor"] = mt.Extractor(os.path.join(tmp, "srvcache"))
USER = {"username": "alice", "role": "admin", "prefs": {}}
who = {"user": USER}
saved = {}
ns["get_authenticated_user"] = lambda: who["user"]
ns["root_visible_to"] = lambda user, rid: rid in ("downloads",)
ns["resolve_media_path"] = lambda rid, rel: (os.path.join(lib, rel) if ".." not in rel else None)
ns["classify_media_path"] = lambda p: "video" if p.endswith((".mkv", ".mp4")) else "other"


def fake_update(username, updates):
    saved.setdefault(username, {}).update(updates)
    USER["prefs"].update(updates)
    return USER


ns["update_user_prefs"] = fake_update
app = ns["app"]


def call(fn, path, method="GET", body=None):
    ctx = {"json": body} if body is not None else {}
    if fn not in ns:
        load(fn)
    with app.test_request_context(path, method=method, **ctx):
        rv = resolve(lambda: ns[fn]())
        if isinstance(rv, tuple):
            code, resp = rv[1], rv[0]
        else:
            code, resp = rv.status_code, rv
        if hasattr(resp, "get_data"):
            if resp.is_streamed:
                data = b"".join(resp.response)
            else:
                data = resp.get_data()
        else:
            data = str(resp).encode()
    return code, data


q = "root=downloads&path=Series/Show/Movie.mkv"
code, data = call("media_tracks_list", "/api/media/tracks?" + q)
body = json.loads(data) if code == 200 else {}
check("GET /api/media/tracks lists both kinds", code == 200 and len(body.get("audio", [])) == 2
      and len(body.get("subtitles", [])) == 6, (code, data[:300]))
check("... and starts extracting", body.get("extraction") in ("running", "done"), body.get("extraction"))
code, data = call("media_tracks_sub", f"/api/media/tracks/sub?{q}&id=s4")
for _ in range(200):
    if code != 202:
        break
    time.sleep(0.05)
    code, data = call("media_tracks_sub", f"/api/media/tracks/sub?{q}&id=s4")
check("the subtitle route answers 202 while extracting, then the WebVTT", code == 200 and b"Hallo" in data, (code, data[:200]))
code, _ = call("media_tracks_sub", f"/api/media/tracks/sub?{q}&id=s99")
check("an unknown subtitle id is 404", code == 404)
code, data = call("media_tracks_audio", f"/api/media/tracks/audio?{q}&n=1&t=6")
check("the audio route streams AAC (ADTS) of the AC-3 track", code == 200 and len(data) > 10000
      and data[0] == 0xFF and (data[1] & 0xF6) == 0xF0, (code, len(data), data[:4]))
aac = os.path.join(tmp, "from6.aac")
open(aac, "wb").write(data)
r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", aac],
                   capture_output=True, text=True)
try:
    dur = float(r.stdout.strip())
except ValueError:
    dur = 0
check("... starting at t: what is left of 12 s from 6 s", 5.5 < dur < 6.6, dur)
code, _ = call("media_tracks_audio", f"/api/media/tracks/audio?{q}&n=5")
check("an audio track the file lacks is 404", code == 404)
code, _ = call("media_tracks_audio", f"/api/media/tracks/audio?{q}&n=x")
check("bad parameters are 400", code == 400)
code, _ = call("media_tracks_list", "/api/media/tracks?root=secret&path=Series/Show/Movie.mkv")
check("a root the viewer may not see is 403", code == 403)
code, _ = call("media_tracks_list", "/api/media/tracks?root=downloads&path=../x.mkv")
check("a path outside the root is 404", code == 404)
who["user"] = None
check("signed out: 401", call("media_tracks_list", "/api/media/tracks?" + q)[0] == 401
      and call("media_tracks_prefs", "/api/media/tracks/prefs")[0] == 401)
who["user"] = USER
code, data = call("media_tracks_prefs", "/api/media/tracks/prefs")
check("prefs default to no preference, subtitles off",
      code == 200 and json.loads(data) == {"audio_lang": None, "sub_lang": None, "subs_on": False, "stored": True},
      data)
code, data = call("media_tracks_prefs", "/api/media/tracks/prefs", "PUT", {"audio_lang": "ja", "subs_on": True})
check("PUT stores them, a 2-letter code made the 3-letter one", code == 200
      and saved["alice"]["tracks"] == {"audio_lang": "jpn", "sub_lang": None, "subs_on": True}, (code, data, saved))
code, data = call("media_tracks_prefs", "/api/media/tracks/prefs", "PUT", {"sub_lang": "de"})
check("... a later PUT keeps the rest", saved["alice"]["tracks"] == {"audio_lang": "jpn", "sub_lang": "ger", "subs_on": True},
      saved)
check("bad values are refused", call("media_tracks_prefs", "/api/media/tracks/prefs", "PUT", {"subs_on": "yes"})[0] == 400
      and call("media_tracks_prefs", "/api/media/tracks/prefs", "PUT", {"sub_lang": "<script>"})[0] == 400
      and call("media_tracks_prefs", "/api/media/tracks/prefs", "PUT", {})[0] == 400)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
