"""song_merge.run_plan (the owner's decided merges), set_video_id and
video_offsets.lag_of over a temp library of real audio made with ffmpeg. Nothing
of the real library is read.

  venv/bin/python song_merge_plan_check.py <staged server.py>
"""
import atexit
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

BASE = os.environ.get("ATRIHORD_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STAGE = os.path.dirname(os.path.abspath(sys.argv[1]))
sys.path.insert(0, BASE)
sys.path.insert(0, STAGE)
tmp = tempfile.mkdtemp(prefix="song_merge_plan_check_")
atexit.register(shutil.rmtree, tmp, True)
import numpy as np                      # noqa: E402
from PIL import Image                   # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import module_part  # noqa: E402

music = module_part.files_of(os.path.abspath(sys.argv[1]), "music")
ml, song_covers, sm, vo = (music(n) for n in ("music_library", "song_covers", "song_merge", "video_offsets"))

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail and not cond else ""), flush=True)


def jpeg(color, size):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


def tone(path, hz, seconds=6, ext=".opus", title=None, artist=None):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={hz}:duration={seconds}"]
    if title:
        cmd += ["-metadata", f"title={title}", "-metadata", f"artist={artist}"]
    subprocess.run(cmd + [path], check=True)


downloads = os.path.join(tmp, "downloads")
store = os.path.join(downloads, "youtube_music")
for a in ("Kept Artist", "MHM", "Other"):
    os.makedirs(os.path.join(store, a))
keep = os.path.join(store, "Kept Artist", "Song.opus")
drop = os.path.join(store, "MHM", "Real Artist - Song  Music Visualization.opus")
keep2 = os.path.join(store, "Other", "Two.m4a")
drop2 = os.path.join(store, "MHM", "Other - Two.opus")
tone(keep, 440, title="Song", artist="Kept Artist")
tone(drop, 440, title="Real Artist - Song | Music Visualization", artist="MHM")
tone(keep2, 330, ext=".m4a", title="Two", artist="Other")
tone(drop2, 330, title="Other - Two", artist="MHM")
song_covers.write_cover(keep, jpeg((200, 0, 0), (300, 300)))
song_covers.write_cover(drop, jpeg((0, 0, 200), (900, 900)))
os.utime(keep, (1700000000, 1700000000))
roots = {"downloads": downloads}
names = []
for dp, _d, fs in os.walk(downloads):
    for f in fs:
        full = os.path.join(dp, f)
        names.append(("downloads", os.path.relpath(full, downloads).replace(os.sep, "/"), full, os.stat(full)))
tags = ml.TagCache(os.path.join(tmp, "tags.json"))
songs = ml.build(names, tags, "downloads")["songs"]
check("the library has four songs", len(songs) == 4, len(songs))

recorded = []
merged = []
plan = {"entries": [
    {"keep": ["downloads", "youtube_music/Kept Artist/Song.opus"],
     "drops": [["downloads", "youtube_music/MHM/Real Artist - Song  Music Visualization.opus"]],
     "title": "Song", "artist": "Real Artist", "cover": ["downloads", "youtube_music/MHM/Real Artist - Song  Music Visualization.opus"],
     "video_id": "abcdefghijk"},
    {"keep": ["downloads", "youtube_music/Other/Two.m4a"],
     "drops": [["downloads", "youtube_music/MHM/Other - Two.opus"]],
     "title": "Two", "artist": "Other", "cover": None, "video_id": "lmnopqrstuv"},
    {"keep": ["downloads", "youtube_music/Gone/Nothing.opus"], "drops": [], "title": "x", "artist": "y"},
]}
store_path = os.path.join(tmp, "song_merges.json")
rep = sm.run_plan(plan, songs, roots, "downloads", downloads, store_path,
                  record_song=lambda d, vid, path: recorded.append((vid, os.path.relpath(path, d).replace(os.sep, "/"))),
                  on_merged=lambda res, entry: merged.append((res.get("retagged"), entry["keep"][1])))
check("two merged, the missing entry skipped, nothing failed", (rep["merged"], rep["skipped"], rep["failed"]) == (2, 1, 0), rep)
check("the dropped file's name is now the kept file (a hard link, kept extension)",
      os.path.samefile(keep, drop) and os.path.samefile(keep2, os.path.join(store, "MHM", "Other - Two.m4a")))
check("the dropped file is in the trash, not deleted",
      any(f.startswith("Real Artist - Song") for _d, _s, fs in os.walk(os.path.join(downloads, ".trash")) for f in fs))
info = ml.probe(keep)
check("the kept file took the artist and title", (info.get("title"), info.get("artist")) == ("Song", "Real Artist"), info)
check("the kept file carries the video id (purl)", info.get("video_id") == "abcdefghijk", info)
blob = song_covers.read_cover(keep)
check("the picked cover (the bigger, other file's) is on the kept file", Image.open(io.BytesIO(blob)).size == (900, 900))
check("its date is the one it had", int(os.stat(keep).st_mtime) == 1700000000, os.stat(keep).st_mtime)
check("an m4a keeper gets the id too", ml.probe(keep2).get("video_id") == "lmnopqrstuv", ml.probe(keep2))
check("the songs index got the id under the kept song's name",
      ("abcdefghijk", "youtube_music/Kept Artist/Song.opus") in recorded, recorded)
check("the server's hook ran for the retagged file", any(m[0] and m[1].endswith("Song.opus") for m in merged), merged)
rep2 = sm.run_plan(plan, ml.build([(r, p, f, os.stat(f)) for r, p, f, _s in names if os.path.exists(f)], tags, "downloads")["songs"],
                   roots, "downloads", downloads, store_path)
check("the same plan again changes nothing", rep2["merged"] == 0, rep2)

# ---- video offsets: the same attack pattern, 3.2 s later in the video


def clicks(shift):
    rate = 8000
    x = np.zeros(rate * 40, dtype=np.float32)
    rng = np.random.default_rng(3)
    for t in np.cumsum(rng.uniform(0.3, 1.1, 60)):
        i = int((t + shift) * rate)
        if 0 <= i < len(x) - 400:
            x[i:i + 400] += rng.normal(0, 0.5, 400)
    return x


def wav(path, x):
    import wave
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes((np.clip(x, -1, 1) * 32000).astype("<i2").tobytes())


song_wav, video_wav = os.path.join(tmp, "song.wav"), os.path.join(tmp, "video.wav")
wav(song_wav, clicks(0.0))
wav(video_wav, clicks(3.2))
off = vo.measure(song_wav, video_wav)
check("a video that starts its audio 3.2 s later has offset +3.2", off is not None and abs(off - 3.2) < 0.05, off)
off = vo.measure(video_wav, song_wav)
check("and the other way round -3.2", off is not None and abs(off + 3.2) < 0.05, off)
noise = os.path.join(tmp, "noise.wav")
wav(noise, np.random.default_rng(9).normal(0, 0.3, 8000 * 40).astype(np.float32))
check("unrelated audio gets no offset", vo.measure(song_wav, noise) is None)
known = {"downloads:v/a.webm": 1.0}
songs_v = [{"videos": [["downloads", "v/own.webm"], ["downloads", "v/a.webm"], ["downloads", "v/b.webm"]], "own_videos": 1}]
check("only the unmeasured extra videos are pending", [v for _s, v in vo.pending(songs_v, known)] == [("downloads", "v/b.webm")])

sys.exit(0 if ok else 1)
