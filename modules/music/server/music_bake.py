"""Loudness baked into the music files themselves (songs only, never videos).

User, 2026-12-18: normalise on the server right after download and as a
backfill for the existing catalogue, keep copies of the originals - new and
old - where AtriHord does not show them, only so they can be restored "if
something goes wrong or it sounds wrong". Target: the library target that
music_loudness.choose_target already picks (most files reach it without
clipping), boosting where needed. Videos are left alone ("This is only about
audio").

Why baked and not only applied by the page: the page can only BOOST through
Web Audio (element.volume stops at 1), and inside the Android app the Web
Audio graph kept the Bluetooth stream open through a pause, so headsets never
sent Play. With the gain in the file the page applies ~0 dB and needs no
graph.

How, per container:
  .opus (Ogg) and .mka (Matroska) holding Opus - the Opus header has an
      "output gain" field that every decoder applies (RFC 7845 5.1). Setting
      it is lossless: two bytes in place (plus the Ogg page CRC / Matroska
      CRC-32), same size, same inode. The file's mtime is restored, so the tag
      and tempo caches stay valid; the loudness cache entry is rewritten to the
      exact new value (a gain is a scale: loudness and true peak move by it).
  .m4a (AAC) - no such field browsers honour, so the audio is re-encoded with
      the gain (AAC 256k), cover and tags copied, written back INTO the same
      inode. An .mka holding AAC (old downloads) gets the same, as Matroska.
Same inode matters: a song sits in several playlists as hard links; a new
file renamed over one path would leave the others on the old sound.

Originals: a full copy per inode under ORIGINALS_DIR (outside every root, so
nothing lists it), made before the first change. `restore` writes it back
into the inode. State lives in a small sqlite manifest.
"""
import filecmp
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import zlib

HEAD = b"OpusHead"
HEADER_EXTS = (".opus", ".mka")
REENCODE_EXTS = (".m4a",)
BAKE_EXTS = HEADER_EXTS + REENCODE_EXTS
MIN_GAIN_DB = 0.2          # below this a file is left as it is
RETARGET_DB = 0.5          # a baked file is baked again when the target moved this far
SCAN_BYTES = 1 << 16
REENCODE_TIMEOUT_S = 1800
AAC_BITRATE = "256k"


# ----------------------------------------------------------------- Opus header

def _ogg_table():
    t = []
    for i in range(256):
        r = i << 24
        for _ in range(8):
            r = ((r << 1) ^ 0x04C11DB7) if r & 0x80000000 else (r << 1)
        t.append(r & 0xFFFFFFFF)
    return t


_OGG_T = _ogg_table()


def ogg_crc(data):
    c = 0
    for b in data:
        c = ((c << 8) ^ _OGG_T[((c >> 24) & 0xFF) ^ b]) & 0xFFFFFFFF
    return c


def _vint(b, i, keep_marker=False):
    first = b[i]
    n = 1
    while n <= 8 and not first & (0x80 >> (n - 1)):
        n += 1
    if n > 8:
        raise ValueError("bad EBML vint")
    v = first if keep_marker else first & ((0x80 >> (n - 1)) - 1)
    for k in range(1, n):
        v = (v << 8) | b[i + k]
    return v, n


def _mkv_tracks(b):
    """(payload_start, payload_end) of the Tracks element inside the first
    Segment of a Matroska header buffer, or None."""
    i = 0
    id_, n = _vint(b, i, True)
    size, m = _vint(b, i + n)
    i += n + m + size                              # skip the EBML header
    id_, n = _vint(b, i, True)
    if id_ != 0x18538067:
        return None
    size, m = _vint(b, i + n)
    i += n + m
    while i < len(b) - 8:
        id_, n = _vint(b, i, True)
        size, m = _vint(b, i + n)
        start = i + n + m
        if id_ == 0x1654AE6B:
            return start, start + size
        if id_ == 0x1F43B675:                      # first Cluster: past the header
            return None
        i = start + size
    return None


def locate(buf):
    """Where the Opus header of a file starts and what has to be fixed after
    changing it: ("ogg", head, page_len) or ("mkv", head, (crc_at, end) | None).
    None when the file has no single Opus header in its first bytes."""
    i = buf.find(HEAD)
    if i < 0 or buf.find(HEAD, i + 1) >= 0:
        return None
    if buf[:4] == b"OggS":
        nseg = buf[26]
        hlen = 27 + nseg
        plen = hlen + sum(buf[27:27 + nseg])
        if not hlen <= i < plen or plen > len(buf):
            return None
        return ("ogg", i, plen)
    if buf[:4] == b"\x1a\x45\xdf\xa3":
        tracks = _mkv_tracks(buf)
        if not tracks or not tracks[0] <= i < tracks[1] or tracks[1] > len(buf):
            return None
        start, end = tracks
        crc = (start, end) if buf[start] == 0xBF and buf[start + 1] == 0x84 else None
        return ("mkv", i, crc)
    return None


def read_header_gain(path):
    """The Opus output gain (dB) in the file's header, or None."""
    with open(path, "rb") as fh:
        buf = fh.read(SCAN_BYTES)
    loc = locate(buf)
    if not loc:
        return None
    return struct.unpack_from("<h", buf, loc[1] + 16)[0] / 256.0


def write_header_gain(path, db):
    """Set the Opus output gain in place (same size, same inode, mtime kept).
    Returns the gain actually stored (Q7.8)."""
    q = max(-32768, min(32767, int(round(db * 256))))
    st = os.stat(path)
    with open(path, "r+b") as fh:
        buf = bytearray(fh.read(SCAN_BYTES))
        loc = locate(bytes(buf))
        if not loc:
            raise ValueError("no single Opus header")
        kind, head, extra = loc
        struct.pack_into("<h", buf, head + 16, q)
        if kind == "ogg":
            page = buf[:extra]
            page[22:26] = b"\0\0\0\0"
            struct.pack_into("<I", page, 22, ogg_crc(bytes(page)))
            fh.seek(0)
            fh.write(page)
        else:
            if extra:
                start, end = extra
                struct.pack_into("<I", buf, start + 2, zlib.crc32(bytes(buf[start + 6:end])) & 0xFFFFFFFF)
                fh.seek(start)
                fh.write(buf[start:end])
            else:
                fh.seek(head + 16)
                fh.write(buf[head + 16:head + 18])
        fh.flush()
        os.fsync(fh.fileno())
    _set_mtime(path, st.st_atime_ns, st.st_mtime_ns)
    return q / 256.0


def _set_mtime(path, atime_ns, mtime_ns):
    """Set the times if allowed. Only a file's owner may set them; a file of
    another user that we may write (jellyfin's, mode 777) keeps the write's
    "now" instead - still a new mtime, so every cache sees new bytes."""
    try:
        os.utime(path, ns=(atime_ns, mtime_ns))
    except PermissionError:
        pass


# -------------------------------------------------------------------- re-encode

def audio_seconds(path):
    """How long the sound of a file is, or None when it has none that reads."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                              "stream=codec_name:format=duration", "-of", "csv=p=0", path],
                             capture_output=True, text=True, errors="replace", timeout=120).stdout.split()
        return float(out[1]) if len(out) == 2 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def reencode_with_gain(src, path, db, ffmpeg="ffmpeg", tmp_dir=None):
    """The sound of `src` (the untouched original) re-encoded to AAC with `db`
    applied, written into `path`'s inode. Tags and cover are the ones `path`
    has now: a song may have been renamed or given another cover since its
    original was put aside. Raises on failure (`path` is untouched then)."""
    tmp_dir = tmp_dir or os.path.dirname(path)
    tmp = os.path.join(tmp_dir, ".bake-%d-%s" % (os.getpid(), os.path.basename(path)))
    head = ["nice", "-n", "15", "ionice", "-c", "3",
            ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", src]
    # An .mka stays Matroska (its AAC was there before; the server remuxes
    # .mka for playback as it always did); everything else is MP4.
    fmt = (["-f", "matroska"] if path.lower().endswith(".mka")
           else ["-movflags", "+faststart", "-f", "mp4"])
    audio = ["-c:a", "aac", "-b:a", AAC_BITRATE, "-af", "volume=%.2fdB" % db] + fmt + [tmp]
    # With the cover first; a cover ffmpeg cannot carry (an empty or broken
    # picture stream: "No JPEG data found") was unusable anyway, so then without.
    # The original's own tags only when the file as it is now cannot be read.
    now = head + ["-i", path, "-map", "0:a:0", "-map_metadata", "1"]
    then = head + ["-map", "0:a:0", "-map_metadata", "0"]
    cover = ["-c:v", "copy", "-disposition:v", "attached_pic"]
    tries = [then + ["-map", "0:v?"] + cover + audio, then + ["-vn"] + audio]
    if audio_seconds(path):
        tries = [now + ["-map", "1:v?"] + cover + audio, now + ["-vn"] + audio] + tries
    try:
        for cmd in tries:
            p = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                               timeout=REENCODE_TIMEOUT_S)
            if p.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp):
                break
        else:
            raise RuntimeError("ffmpeg: " + (p.stderr.strip()[-300:] or "failed"))
        _copy_into(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _copy_into(src, dst):
    """Replace dst's bytes with src's while keeping dst's inode (hard links)."""
    with open(src, "rb") as fi, open(dst, "r+b") as fo:
        fo.truncate(0)
        shutil.copyfileobj(fi, fo, 1 << 20)
        fo.flush()
        os.fsync(fo.fileno())


# --------------------------------------------------------------------- manifest

SCHEMA = """
CREATE TABLE IF NOT EXISTS baked (
  inode     TEXT PRIMARY KEY,   -- "dev:ino"
  path      TEXT NOT NULL,      -- one of its paths (full), for restore and reports
  original  TEXT NOT NULL,      -- the copy under ORIGINALS_DIR
  method    TEXT NOT NULL,      -- header | reencode
  orig_lufs REAL, orig_peak REAL,
  orig_head REAL,               -- the Opus header gain before (header method)
  target    REAL, gain REAL,    -- what was baked
  at        REAL,
  state     TEXT NOT NULL       -- baked | restored | failed
  , error   TEXT
);
"""


class Manifest:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        with self._db() as db:
            db.executescript(SCHEMA)

    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def get(self, inode):
        with self.lock, self._db() as db:
            r = db.execute("SELECT * FROM baked WHERE inode=?", (inode,)).fetchone()
            return dict(r) if r else None

    def put(self, row):
        cols = ",".join(row)
        marks = ",".join("?" for _ in row)
        with self.lock, self._db() as db:
            db.execute("INSERT OR REPLACE INTO baked (%s) VALUES (%s)" % (cols, marks), tuple(row.values()))

    def move(self, old_inode, new_inode, path):
        """A song's file was replaced by a copy of itself (another inode, the
        same sound): what is known about it follows. True when there was a row."""
        row = self.get(old_inode)
        if not row or old_inode == new_inode:
            return False
        self.put({**row, "inode": new_inode, "path": path})
        self.drop(old_inode)
        return True

    def drop(self, inode):
        with self.lock, self._db() as db:
            db.execute("DELETE FROM baked WHERE inode=?", (inode,))

    def all(self, state=None):
        with self.lock, self._db() as db:
            q = "SELECT * FROM baked" + (" WHERE state=?" if state else "")
            return [dict(r) for r in db.execute(q, (state,) if state else ())]

    def counts(self):
        with self.lock, self._db() as db:
            return {r[0]: r[1] for r in db.execute("SELECT state, COUNT(*) FROM baked GROUP BY state")}


def inode_key(st):
    return "%d:%d" % (st.st_dev, st.st_ino)


# ------------------------------------------------------------------------ baker

class Baker:
    """Bakes songs one at a time in a background thread.

    want([(full, st, [lufs, peak], paths)], target) queues every song whose
    baked gain differs from what `target` asks for. `value` is the file's
    measurement as it is now; for a file already baked the stored ORIGINAL
    measurement is used, so a re-measure never stacks gains. `paths` are all
    the file's paths (hard links), for the callbacks.

    on_done(paths, old_st, new_st, new_value, method) after each bake: the
    caller moves its caches to the new stat and drops renditions of the old
    bytes. on_batch() every `batch` bakes and when the queue runs dry.
    """

    def __init__(self, manifest, originals_dir, gain_fn, on_done=None, on_batch=None, batch=200,
                 ffmpeg="ffmpeg", hold=None, enabled=lambda: True):
        self.manifest = manifest
        self.originals_dir = originals_dir
        self.gain_fn = gain_fn          # (value, target) -> dB or None (music_loudness.gain_db)
        self.on_done = on_done
        self.on_batch = on_batch
        self.batch = batch
        self.ffmpeg = ffmpeg
        self.hold = hold or (lambda: None)
        self.enabled = enabled
        self.lock = threading.Lock()
        self.queue = []
        self.queued = set()
        self.running = False
        self.busy = False
        self.done = 0
        self.failed = 0
        self.since_batch = 0

    # What would be baked ------------------------------------------------------
    def plan_one(self, full, st, value, target):
        """(gain_db, original_value, row) or None when there is nothing to do."""
        ext = os.path.splitext(full)[1].lower()
        if ext not in BAKE_EXTS or target is None:
            return None
        row = self.manifest.get(inode_key(st))
        if row:
            if row["state"] in ("failed", "restored"):
                return None                 # restored by hand, or cannot be baked: leave it
            orig = [row["orig_lufs"], row["orig_peak"]]
            if (row["state"] == "baked" and row["target"] is not None
                    and abs(row["target"] - target) < RETARGET_DB):
                return None
        else:
            orig = value
        if not orig or orig[0] is None:
            return None
        g = self.gain_fn(orig, target)
        if g is None:
            return None
        if not row and abs(g) < MIN_GAIN_DB:
            return None
        return g, orig, row

    def want(self, items, target):
        if not self.enabled():
            return 0
        added = 0
        with self.lock:
            for full, st, value, paths in items:
                k = inode_key(st)
                if k in self.queued or self.plan_one(full, st, value, target) is None:
                    continue
                self.queued.add(k)
                self.queue.append((full, k, value, target, paths))
                added += 1
            if self.queue and not self.running:
                self.running = True
                threading.Thread(target=self._run, daemon=True, name="music-bake").start()
        return added

    def status(self):
        with self.lock:
            out = {"queued": len(self.queue), "baking": self.busy, "baked_now": self.done,
                   "failed_now": self.failed}
        out["manifest"] = self.manifest.counts()
        return out

    def _run(self):
        while True:
            self.hold()
            with self.lock:
                if not self.queue or not self.enabled():
                    self.running = False
                    self.queue, self.queued = ([], set()) if not self.enabled() else (self.queue, self.queued)
                    report, self.since_batch = self.since_batch > 0, 0
                    break
                full, k, value, target, paths = self.queue.pop(0)
                self.busy = True
            report = False
            try:
                if self.bake(full, value, target, paths) is not None:
                    with self.lock:
                        self.done += 1
                        self.since_batch += 1
                        if self.since_batch >= self.batch:
                            report, self.since_batch = True, 0
            except Exception as exc:          # one bad file must not stop the rest
                with self.lock:
                    self.failed += 1
                print("[Warning] music bake: %s: %s" % (full, exc), flush=True)
            finally:
                with self.lock:
                    self.busy = False
                    self.queued.discard(k)
            if report and self.on_batch:
                self.on_batch()
        if report and self.on_batch:
            self.on_batch()

    # One file -----------------------------------------------------------------
    def original_path(self, full):
        rel = os.path.splitdrive(os.path.abspath(full))[1].lstrip("/\\")
        return os.path.join(self.originals_dir, rel)

    @staticmethod
    def _of_this_file(row, full):
        """Whether a record is about the file that has its inode now: a deleted
        song's number goes to a new file sooner or later, and baking that one
        from the deleted song's original would turn it into the other song."""
        if row["state"] != "baked":
            return True                     # cut off half way: the original is what counts
        if row["method"] == "header":
            head = read_header_gain(full)
            return head is not None and abs(head - (row["orig_head"] or 0.0) - (row["gain"] or 0.0)) < 0.02
        now, then = audio_seconds(full), audio_seconds(row["original"])
        return now is None or then is None or abs(now - then) < 0.5

    def bake(self, full, value, target, paths=None):
        """Bake one file; returns the gain baked, or None when nothing was done."""
        st = os.stat(full)
        plan = self.plan_one(full, st, value, target)
        if plan is None:
            return None
        g, orig, row = plan
        k = inode_key(st)
        if row and not self._of_this_file(row, full):
            self.manifest.drop(k)
            plan = self.plan_one(full, st, value, target)
            if plan is None:
                return None
            g, orig, row = plan
        if row is None:
            ext = os.path.splitext(full)[1].lower()
            method = "reencode" if ext in REENCODE_EXTS else "header"
            orig_head = read_header_gain(full) if method == "header" else None
            if method == "header" and orig_head is None and ext == ".mka":
                method = "reencode"        # Matroska holding AAC (old downloads): no Opus header
            if method == "header" and orig_head is None:
                self.manifest.put({"inode": k, "path": full, "original": "", "method": "none",
                                   "orig_lufs": orig[0], "orig_peak": orig[1], "orig_head": None,
                                   "target": target, "gain": 0.0, "at": time.time(),
                                   "state": "failed", "error": "no Opus header found"})
                return None
            backup = self.original_path(full)
            os.makedirs(os.path.dirname(backup), exist_ok=True)
            # An original already there belongs to another file that had this
            # name: `orig` was measured on THIS one, so this one is the source.
            stem, ext = os.path.splitext(backup)
            n = 2
            while os.path.exists(backup) and not filecmp.cmp(backup, full, shallow=False):
                backup, n = "%s (%d)%s" % (stem, n, ext), n + 1
            if not os.path.exists(backup):
                tmp = backup + ".part"
                shutil.copy2(full, tmp)
                os.replace(tmp, backup)
            row = {"inode": k, "path": full, "original": backup, "method": method,
                   "orig_lufs": orig[0], "orig_peak": orig[1], "orig_head": orig_head,
                   "target": None, "gain": 0.0, "at": time.time(), "state": "baking", "error": None}
            self.manifest.put(row)
        elif row["state"] == "baking" and row["method"] == "reencode":
            # Cut off mid-write last time: whatever is in the file now is not trusted.
            _copy_into(row["original"], full)
        if row["method"] == "header":
            write_header_gain(full, (row["orig_head"] or 0.0) + g)
        else:
            row["state"] = "baking"
            self.manifest.put(row)
            # Always from the original: a second lossy pass on top of the first never happens.
            reencode_with_gain(row["original"], full, g, self.ffmpeg)
        # One second later than before: the bytes changed, so HTTP validators and
        # renditions built from the old bytes must see a new version - but the
        # file keeps its place in every date-sorted list.
        _set_mtime(full, st.st_atime_ns, st.st_mtime_ns + 1_000_000_000)
        row.update({"target": target, "gain": g, "at": time.time(), "state": "baked", "error": None})
        self.manifest.put(row)
        new = [round(orig[0] + g, 1), None if orig[1] is None else round(orig[1] + g, 1)]
        if self.on_done:
            self.on_done(paths or [full], st, os.stat(full), new, row["method"])
        return g


# ---------------------------------------------------------------------- restore

def restore(manifest, inode_or_path=None, everything=False):
    """Write originals back into their inodes. Returns the number restored."""
    rows = manifest.all("baked")
    if not everything:
        rows = [r for r in rows if inode_or_path in (r["inode"], r["path"])]
    n = 0
    for r in rows:
        if not os.path.exists(r["original"]) or not os.path.exists(r["path"]):
            print("skip (missing): %s" % r["path"])
            continue
        # mtime becomes "now" on purpose: the loudness cache key changes, so the
        # restored file is measured again instead of keeping its baked numbers.
        _copy_into(r["original"], r["path"])
        r.update({"state": "restored", "at": time.time()})
        manifest.put(r)
        n += 1
    return n


if __name__ == "__main__":
    usage = ("usage: music_bake.py get <file> | set <file> <dB> | "
             "status <manifest> | restore <manifest> (<path>|<dev:ino>|--all)")
    if len(sys.argv) < 3:
        sys.exit(usage)
    cmd = sys.argv[1]
    if cmd == "get":
        print(read_header_gain(sys.argv[2]))
    elif cmd == "set":
        print(write_header_gain(sys.argv[2], float(sys.argv[3])))
    elif cmd == "status":
        print(Manifest(sys.argv[2]).counts())
    elif cmd == "restore" and len(sys.argv) == 4:
        m = Manifest(sys.argv[2])
        if sys.argv[3] == "--all":
            print("restored", restore(m, everything=True))
        else:
            print("restored", restore(m, sys.argv[3]))
        print("Restart the server (safe_restart.py) or wait for the next catalogue build "
              "so the page measures the restored files again.")
    else:
        sys.exit(usage)
