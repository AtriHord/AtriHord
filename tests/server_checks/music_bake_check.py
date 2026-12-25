"""music_bake.py on real files: Opus header gain (Ogg and Matroska), AAC
re-encode, hard links, originals, re-target, restore.

usage: python music_bake_check.py <app dir> <file.opus> <file.mka> [<file.m4a>]
(copies are made in a temp dir; the given files are never written)."""
import os
import shutil
import subprocess
import sys
import tempfile

APP = sys.argv[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import module_part  # noqa: E402

music = module_part.files_of(os.path.join(APP, "server.py"), "music")
music_bake, music_loudness = music("music_bake"), music("music_loudness")

fails = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


def lufs(path):
    return music_loudness.measure(path)


tmp = tempfile.mkdtemp(prefix="bakecheck-")
try:
    lib = os.path.join(tmp, "lib")
    pl = os.path.join(tmp, "lib", "playlist")
    os.makedirs(pl)
    names = {"a.opus": sys.argv[2], "b.mka": sys.argv[3]}
    if len(sys.argv) > 4:
        names["c.m4a"] = sys.argv[4]
    for n, src in names.items():
        shutil.copy2(src, os.path.join(lib, n))
        os.link(os.path.join(lib, n), os.path.join(pl, n))      # a playlist's hard link

    manifest = music_bake.Manifest(os.path.join(tmp, "bake.sqlite"))
    done = []
    baker = music_bake.Baker(manifest, os.path.join(tmp, "originals"), music_loudness.gain_db,
                             on_done=lambda *a: done.append(a))
    target = -14.0
    for n in names:
        full = os.path.join(lib, n)
        st0 = os.stat(full)
        before = lufs(full)
        g = baker.bake(full, before, target, [full, os.path.join(pl, n)])
        expect = music_loudness.gain_db(before, target)
        check(g == expect, "%s: baked gain %s == planned %s" % (n, g, expect))
        st1 = os.stat(full)
        after = lufs(full)
        check(st1.st_ino == st0.st_ino, "%s: same inode" % n)
        check(st1.st_mtime_ns == st0.st_mtime_ns + 1_000_000_000, "%s: mtime +1 s" % n)
        check(abs(after[0] - (before[0] + g)) <= 0.3, "%s: measured %s ~ %s + %s" % (n, after[0], before[0], g))
        check(lufs(os.path.join(pl, n))[0] == after[0], "%s: hard link plays the same" % n)
        orig = baker.original_path(full)
        check(os.path.exists(orig) and lufs(orig)[0] == before[0], "%s: original kept untouched" % n)
        if n.endswith((".opus", ".mka")):
            check(st1.st_size == st0.st_size, "%s: lossless, same size" % n)
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", full, "-f", "null", "-"], capture_output=True, text=True)
        check(r.returncode == 0 and not r.stderr.strip(), "%s: decodes cleanly" % n)
        # Same target again: nothing to do. A re-measure must not stack.
        check(baker.bake(full, after, target) is None, "%s: second pass with same target is a no-op" % n)
        # Target moved: baked again from the ORIGINAL numbers.
        g2 = baker.bake(full, after, target - 2.0)
        check(g2 is not None and abs(g2 - (g - 2.0)) <= 0.1, "%s: re-target -2 dB -> %s" % (n, g2))
        after2 = lufs(full)
        check(abs(after2[0] - (before[0] + g2)) <= 0.3, "%s: re-targeted level %s" % (n, after2[0]))

    check(len(done) == 2 * len(names), "on_done called per bake (%d)" % len(done))
    # Restore everything.
    n = music_bake.restore(manifest, everything=True)
    check(n == len(names), "restored %d" % n)
    for nm in names:
        full = os.path.join(lib, nm)
        check(lufs(full)[0] == lufs(baker.original_path(full))[0], "%s: restored level" % nm)
        check(baker.bake(full, lufs(full), target) is None, "%s: restored file is left alone" % nm)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n%d failure(s)" % len(fails))
sys.exit(1 if fails else 0)
