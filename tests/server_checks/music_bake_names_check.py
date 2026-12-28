"""A song renamed after its loudness was baked keeps its name, its cover and its level.

usage: python music_bake_names_check.py <server.py>     (needs ffmpeg; works on made-up songs in a temp dir)

An .m4a is re-encoded from the original put aside before the first bake, and that one knows nothing of a later
name or cover. A merge may also replace a file by a copy of ours (song_merge._adopt): another inode, the same song."""
import io
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import module_part  # noqa: E402
from mutagen.mp4 import MP4, MP4Cover  # noqa: E402
from PIL import Image  # noqa: E402

music = module_part.files_of(sys.argv[1], "music")
music_bake, music_loudness, song_merge = music("music_bake"), music("music_loudness"), music("song_merge")
fails = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


def jpeg(color):
    out = io.BytesIO()
    Image.new("RGB", (320, 180), color).save(out, "JPEG")
    return out.getvalue()


def song(path, volume, name, hz=440):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=%d:duration=8" % hz, "-af",
                    "volume=%ddB" % volume, "-ac", "2", "-c:a", "aac", "-b:a", "192k", path], check=True)
    tag(path, name, "Old Artist", "red")


def tag(path, title, artist, color):
    a = MP4(path)
    a["\xa9nam"], a["\xa9ART"] = [title], [artist]
    a["\xa9cmt"] = ["https://www.youtube.com/watch?v=abcdefghijk"]
    a["covr"] = [MP4Cover(jpeg(color), imageformat=MP4Cover.FORMAT_JPEG)]
    a.save()


def seen(path):
    a = MP4(path)
    r, _g, b = Image.open(io.BytesIO(bytes(a["covr"][0]))).convert("RGB").getpixel((100, 100)) if a.get("covr") else (0, 0, 0)
    return (a.get("\xa9nam") or [None])[0], (a.get("\xa9ART") or [None])[0], "blue" if b > r else "red", bool(a.get("\xa9cmt"))


tmp = tempfile.mkdtemp(prefix="bakenames-")
try:
    lib = os.path.join(tmp, "lib")
    os.makedirs(lib)
    manifest = music_bake.Manifest(os.path.join(tmp, "bake.sqlite"))
    baker = music_bake.Baker(manifest, os.path.join(tmp, "originals"), lambda v, t: round(t - v[0], 1))
    level = lambda p: music_loudness.measure(p)[0]
    new = ("New Name", "New Artist", "blue", True)

    gone = os.path.join(tmp, "gone.m4a")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=200:duration=20", "-c:a", "aac",
                    gone], check=True)

    one = os.path.join(lib, "one.m4a")
    song(one, -10, "Old Name")
    start = level(one)
    baker.bake(one, [start, None], start + 3)
    check(seen(one) == ("Old Name", "Old Artist", "red", True), "baked: name, cover and link kept %s" % (seen(one),))
    tag(one, *new[:3])
    baker.bake(one, [level(one), None], start + 5)
    check(seen(one) == new, "renamed, then baked for another target: the new name and cover stay %s" % (seen(one),))
    check(abs(level(one) - (start + 5)) <= 0.3, "... at the right level: %s, wanted %s" % (level(one), start + 5))

    two = os.path.join(lib, "two.m4a")
    song(two, -16, "Old Name")
    start = level(two)
    baker.bake(two, [start, None], start + 6)
    before = os.stat(two)
    err = song_merge._adopt(two, [two], before, ("Merged Name", "Merged Artist"))
    after = os.stat(two)
    check(err is None and after.st_ino != before.st_ino, "a merge replaced the file by a copy (%s)" % err)
    move = getattr(manifest, "move", None)
    check(bool(move and move(music_bake.inode_key(before), music_bake.inode_key(after), two)), "its record follows")
    check(manifest.get(music_bake.inode_key(before)) is None, "... and the old one is gone")
    now = level(two)
    check(baker.bake(two, [now, None], start + 6.3) is None, "a target a little off: left alone")
    check(seen(two)[:2] == ("Merged Name", "Merged Artist") and level(two) == now, "... name and level as they were")
    baker.bake(two, [now, None], start + 8)
    check(seen(two)[:2] == ("Merged Name", "Merged Artist"), "baked for another target: the merged name stays")
    check(abs(level(two) - (start + 8)) <= 0.3, "... at the right level: %s, wanted %s" % (level(two), start + 8))

    # Another song under a name that was used before: the original put aside is not its own.
    song(os.path.join(lib, "three.tmp.m4a"), -20, "Another Song", hz=880)
    os.replace(os.path.join(lib, "three.tmp.m4a"), one)
    start = level(one)
    baker.bake(one, [start, None], start + 2)
    row = manifest.get(music_bake.inode_key(os.stat(one)))
    check(abs(level(one) - (start + 2)) <= 0.3, "another song under an old name: its own sound, %s, wanted %s" % (level(one), start + 2))
    check(abs(level(row["original"]) - start) <= 0.1 and seen(row["original"])[0] == "Another Song", "... and its own original")
    check(abs(level(baker.original_path(one)) - start) > 3, "... beside the first one's, which is untouched")

    # A new song that got the inode number of a deleted one, whose record is still there.
    for name, codec in (("four.m4a", None), ("four.opus", "libopus")):
        four = os.path.join(lib, name)
        if codec:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=660:duration=8", "-af",
                            "volume=-12dB", "-c:a", codec, four], check=True)
        else:
            song(four, -12, "Fourth", hz=660)
        start = level(four)
        manifest.put({"inode": music_bake.inode_key(os.stat(four)), "path": "gone", "original": gone, "method":
                      "header" if codec else "reencode", "orig_lufs": -40.0, "orig_peak": None, "orig_head": 3.0,
                      "target": start - 9, "gain": 5.0, "at": 0, "state": "baked", "error": None})
        baker.bake(four, [start, None], start + 2)
        check(abs(level(four) - (start + 2)) <= 0.3, "%s with a deleted song's number: right level %s, wanted %s" % (
            name, level(four), start + 2))
        check(abs(music_bake.audio_seconds(four) - 8) < 0.5, "... and still its own sound")

    # A file that cannot be read any more: the original's tags are better than none.
    with open(two, "r+b") as fh:
        fh.truncate(100)
    music_bake.reencode_with_gain(baker.original_path(two), two, 1.0)
    check(seen(two)[0] == "Old Name", "a broken file comes back from its original")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if not fails else "%d FAILED" % len(fails))
sys.exit(1 if fails else 0)
