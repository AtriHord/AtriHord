"""Pixel dimensions for every video and picture in the library, so they can be
filtered without touching the disk.

The library is ~39k videos on a spinning disk. ffprobe per file is fine once
and hopeless per request, so the answers live in one SQLite table keyed by
root + relative path. Readers that ask about the whole library (the filters)
use DimsMap, a compact copy in memory: a query per file would be too slow,
and a dict of 1.6 M lists took 600 MB.

Invalidated on SIZE, not mtime: this filesystem hands out the same
st_mtime_ns for consecutive writes (measured), so an mtime-keyed cache here
would silently serve stale data. Size changing means the file was replaced;
for downloaded media that is the only way it changes at all.

Written by two independent processes - the server and a backfill run. Every
write gives its rows a new, higher `seq`, so a reader picks up only what
changed since it last looked. Until 2026-12 the store was one JSON file that
was rewritten and re-read whole (143 MB) for every 100 new files; the first
access after an update converts it (ensure_store) and leaves it where it is.
"""
import contextlib
import fcntl
import itertools
import json
import mmap
import os
import re
import sqlite3
import subprocess
import tempfile
import urllib.parse
from array import array

STORE_NAME = "media_dimensions.sqlite3"
LEGACY_NAME = "media_dimensions.json"

# What is worth probing. Pictures were left out at first ("the filters this
# feeds are about video"); the user wants them in the resolution filter too
# (2026-09-11). A picture's size is a header read with PIL, ~11 ms each on this
# disk against a spawned ffprobe per video, so ~460k of them is a one-off pass
# of about an hour and a half on one thread.
VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov", ".m4v", ".avi", ".flv", ".ts", ".mpg", ".mpeg"}
IMAGE_EXTS = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".gif", ".bmp", ".avif",
              ".heic", ".tif", ".tiff"}


def store_path(base_dir):
    return os.path.join(base_dir, STORE_NAME)


def key_for(root_id, rel_path):
    return f"{root_id}|{rel_path}"


def is_video_name(name):
    return os.path.splitext(name)[1].lower() in VIDEO_EXTS


def is_image_name(name):
    return os.path.splitext(name)[1].lower() in IMAGE_EXTS


def probe_image(file_path):
    """(width, height) as a picture is SHOWN, from its header, or None.

    EXIF orientations 5-8 mean the stored pixels are turned a quarter, so the
    visible width is the stored height - without this the orientation filter
    would file phone photos under the wrong shape. (Twitter strips EXIF, so it
    is rare here: 0 of 1,805 sampled.) A 0-byte ban tombstone is not a picture
    and comes back None, like any file PIL cannot identify.
    """
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(file_path) as im:
            width, height = im.size
            try:
                if im.getexif().get(0x0112) in (5, 6, 7, 8):
                    width, height = height, width
            except Exception:
                pass
    except Exception:
        return None
    return (width, height) if width > 0 and height > 0 else None


SCHEMA = """CREATE TABLE IF NOT EXISTS dims(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    w INTEGER NOT NULL, h INTEGER NOT NULL, size INTEGER,
    fps REAL, dur REAL,
    n INTEGER NOT NULL)"""          # n: length of the entry; 0 = the file is gone
_LEGACY_ENTRY = re.compile(rb'("(?:[^"\\]|\\.)*")\s*:\s*(\[[^\]]*\])')


def _connect(path):
    conn = sqlite3.connect(path, timeout=60)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(SCHEMA)
    return conn


# Rows cross between Python and SQLite in blocks, as one JSON text each. Row by
# row, sqlite3 gives up the interpreter lock at every step and has to wait for it
# again: with other threads busy that made 12,000 rows take minutes.
BLOCK = 5000


def _blocks(items):
    items = iter(items)
    while block := list(itertools.islice(items, BLOCK)):
        yield block


def _storable(key):
    try:
        key.encode("utf-8")
    except UnicodeEncodeError:              # a file name that is not UTF-8
        return False
    return True


def _reader(path):
    """Read-only: looking never changes the store, whoever looks."""
    return sqlite3.connect("file:" + urllib.parse.quote(path) + "?mode=ro", uri=True, timeout=60)


def _put(conn, items):
    for block in _blocks((key, *e[:5]) for key, e in items if _storable(key)):
        conn.execute(
            "INSERT OR REPLACE INTO dims(key, w, h, size, fps, dur, n) SELECT"
            " json_extract(value, '$[0]'), json_extract(value, '$[1]'), json_extract(value, '$[2]'),"
            " json_extract(value, '$[3]'), json_extract(value, '$[4]'), json_extract(value, '$[5]'),"
            " json_array_length(value) - 1 FROM json_each(?)", (json.dumps(block),))


def _read(conn, after=0):
    """Rows [seq, key, w, h, size, fps, dur, n] with a higher seq than `after`, in order."""
    while True:
        text, = conn.execute(
            "SELECT json_group_array(json_array(seq, key, w, h, size, fps, dur, n)) FROM"
            " (SELECT * FROM dims WHERE seq > ? ORDER BY seq LIMIT ?)", (after, BLOCK)).fetchone()
        rows = json.loads(text)
        if not rows:
            return
        yield from rows
        after = rows[-1][0]


def _legacy_entries(path):
    """(key, entry) pairs of the old JSON store, without building it in memory."""
    with open(path, "rb") as fh:
        fcntl.flock(fh, fcntl.LOCK_SH)
        if not os.fstat(fh.fileno()).st_size:
            return
        with mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as text:
            for m in _LEGACY_ENTRY.finditer(text):
                entry = json.loads(m.group(2))
                if len(entry) >= 2:
                    yield json.loads(m.group(1)), entry


def ensure_store(base_dir):
    """The store's path; creates it on first use, from the old JSON file if there
    is one. Built under a temporary name, so a conversion cut off half-way is
    started over instead of being taken for the whole list."""
    path = store_path(base_dir)
    if os.path.exists(path):
        return path
    with open(path + ".lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if os.path.exists(path):
            return path
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", suffix=".tmp")
        os.close(fd)
        try:
            with contextlib.closing(sqlite3.connect(tmp)) as conn, conn:
                conn.execute(SCHEMA)
                legacy = os.path.join(base_dir, LEGACY_NAME)
                if os.path.exists(legacy):
                    _put(conn, _legacy_entries(legacy))
            os.replace(tmp, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
    return path


@contextlib.contextmanager
def _store(base_dir):
    conn = _connect(ensure_store(base_dir))
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def load(base_dir):
    """The whole store as a plain dict. About 400 bytes per file: for tests and
    small stores - anything that runs on the library uses DimsMap."""
    with contextlib.closing(_reader(ensure_store(base_dir))) as conn:
        return {key: e[:n] for _seq, key, *e, n in _read(conn) if n}


def save(base_dir, data):
    """Makes the store hold exactly `data`."""
    with _store(base_dir) as conn:
        gone = [key for _seq, key, *_, n in _read(conn) if n and key not in data]
        _forget(conn, gone)
        _put(conn, data.items())


def merge(base_dir, updates):
    """Adds or replaces these entries. Returns how many were written."""
    if not updates:
        return 0
    with _store(base_dir) as conn:
        _put(conn, updates.items())
    return len(updates)


def _forget(conn, keys):
    # Kept as an empty row with a new seq: that is how a reader in another
    # process learns that the entry is gone.
    return sum(conn.execute(
        "INSERT OR REPLACE INTO dims(key, w, h, n) SELECT key, 0, 0, 0 FROM dims"
        " WHERE n > 0 AND key IN (SELECT value FROM json_each(?))", (json.dumps(block),)).rowcount
        for block in _blocks(k for k in keys if _storable(k)))


def prune(base_dir, keys):
    """Drops entries for files that are no longer media - gone from disk, or
    replaced by a 0-byte ban tombstone. Returns how many were removed.

    Left in, they count as "videos still to measure" in the filter panel for
    ever (1,740 tombstones and 214 deleted files on 2026-09-13), and a
    tombstone's old dimensions still pass the resolution filters. A file that
    comes back - a restore - has a size again and is measured on the next run.
    """
    keys = set(keys)
    if not keys:
        return 0
    with _store(base_dir) as conn:
        return _forget(conn, keys)


def iter_keys(base_dir):
    """Every measured file's key, read as it goes."""
    with contextlib.closing(_reader(ensure_store(base_dir))) as conn:
        for _seq, key, *_, n in _read(conn):
            if n:
                yield key


class DimsMap:
    """The store in memory at about 60 bytes per file: key -> entry, read-only
    for its users. refresh() reads what changed since the last one.

    Keys are not kept, only their 64-bit hash (two of 1.6 M files sharing one:
    about one in ten million). An entry is a slot in a hash table pointing at a
    row of number columns. One thread refreshes at a time; readers need no lock:
    a row is complete before its slot points at it, and a changed entry gets a
    new row instead of being written over.
    """

    def __init__(self):
        self._reset()

    def _reset(self):
        self._store_id = None
        self._seq = 0
        self._count = self._used = 0
        self.videos = self.videos_with_rate = 0
        # w, h, size, fps * 100, seconds * 100, length of the entry
        self._table = self._new_table(1 << 10, tuple(array(t) for t in "iiqiib"))

    @staticmethod
    def _new_table(slots, columns):
        # One tuple, replaced in one step: a reader never pairs an old table with new columns.
        return array("q", bytes(8 * slots)), array("i", bytes(4 * slots)), slots - 1, columns

    def __len__(self):
        return self._count

    def get(self, key, default=None):
        h = hash(key) or 1
        hashes, rows, mask, (widths, heights, sizes, rates, durations, lengths) = self._table
        i = h & mask
        while (found := hashes[i]) != h:
            if not found:
                return default
            i = (i + 1) & mask
        row = rows[i]
        n = lengths[row]
        if not n:
            return default
        size = sizes[row]
        entry = [widths[row], heights[row], size if size >= 0 else None]
        if n > 3:
            fps, dur = rates[row], durations[row]
            entry += [fps / 100 if fps >= 0 else None, dur / 100 if dur >= 0 else None]
        return entry if n == 3 or n == 5 else entry[:n]

    def __contains__(self, key):
        return self.get(key) is not None

    def _grow(self, slots):
        new = self._new_table(slots, self._table[3])
        hashes, rows, mask, _ = new
        for h, row in zip(self._table[0], self._table[1]):
            if h:
                i = h & mask
                while hashes[i]:
                    i = (i + 1) & mask
                rows[i], hashes[i] = row, h
        self._table = new

    def _tally(self, sign, n, is_video):
        if n:
            self._count += sign
            if is_video:
                self.videos += sign
                self.videos_with_rate += sign * (n > 3)

    def _set(self, key, w, h, size, fps, dur, n):
        hashes, rows, mask, columns = self._table
        row = len(columns[5])
        for column, value in zip(columns, (
                w, h, -1 if size is None else size,
                -1 if fps is None else min(round(fps * 100), 2 ** 31 - 1),
                -1 if dur is None else min(round(dur * 100), 2 ** 31 - 1), n)):
            column.append(value)
        code = hash(key) or 1
        i = code & mask
        while hashes[i] and hashes[i] != code:
            i = (i + 1) & mask
        is_video = is_video_name(key)
        if hashes[i]:
            self._tally(-1, columns[5][rows[i]], is_video)
            rows[i] = row
        else:
            rows[i] = row
            hashes[i] = code
            self._used += 1
            if self._used * 3 > mask * 2:
                self._grow((mask + 1) * 2)
        self._tally(1, n, is_video)

    def refresh(self, base_dir):
        """Reads what is new in the store. Returns how many rows that was."""
        path = ensure_store(base_dir)
        with contextlib.closing(_reader(path)) as conn:
            store_id = os.stat(path).st_ino
            newest = conn.execute("SELECT MAX(seq) FROM dims").fetchone()[0] or 0
            if self._store_id != store_id or newest < self._seq:
                self._reset()                       # another store under the same name
                self._store_id = store_id
            if newest == self._seq:
                return 0
            read = 0
            for seq, key, w, h, size, fps, dur, n in _read(conn, self._seq):
                self._set(key, w, h, size, fps, dur, n)
                self._seq = seq
                read += 1
            return read


def parse_frame_rate(value):
    """ffprobe's rational frame rate ("30000/1001") as fps, or None.

    "0/0" is how ffprobe says it has no figure; that is None, not a crash.
    """
    try:
        num, _, den = (value or "").partition("/")
        fps = float(num) / float(den or 1)
        return round(fps, 2) if fps > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def stream_frame_rate(stream):
    """The rate a video stream is SEEN at: its average, and the nominal rate
    only when there is no average.

    The two disagree on variable-frame-rate files (12 of 400 sampled): a phone
    clip averaging 29.98 can claim a nominal 120, one averaging 20.5 a nominal
    29.97. The average is what a viewer gets. The details box and the frame
    rate filter both read this, so they cannot disagree about a file.
    """
    return (parse_frame_rate(stream.get("avg_frame_rate"))
            or parse_frame_rate(stream.get("r_frame_rate")))


def parse_duration(value):
    """ffprobe's format duration ("12.345000", or "N/A") in seconds, or None."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return round(seconds, 2) if seconds > 0 else None


def probe(file_path):
    """(width, height, fps, duration) of a video, or None. fps and duration may
    be None.

    Reads the FIRST video stream only. A file whose video stream is cover art
    (an audio file with an embedded picture) would otherwise report the
    artwork's size as the video's - which is exactly the mistake
    probe_media_details already guards against elsewhere.
    """
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries",
             "stream=width,height,avg_frame_rate,r_frame_rate:stream_disposition=attached_pic"
             ":format=duration",
             "-of", "json", file_path],
            capture_output=True, text=True, timeout=60)
        data = json.loads(out.stdout or "{}")
        streams = data.get("streams") or []
        if not streams:
            return None
        stream = streams[0]
        if (stream.get("disposition") or {}).get("attached_pic"):
            return None
        width = int(stream.get("width") or 0)
        height = int(stream.get("height") or 0)
        if width > 0 and height > 0:
            return (width, height, stream_frame_rate(stream),
                    parse_duration((data.get("format") or {}).get("duration")))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def entry_for(file_path):
    """The stored shape: [width, height, size] for a picture and
    [width, height, size, fps, duration] for a video.

    Size stays third because it is the invalidator and every reader looks for
    it there. A video's fps or duration is null when ffprobe has no figure for
    it - still a five-element entry, so the backfill does not ask again.
    """
    if is_image_name(file_path):
        dims = probe_image(file_path)
    else:
        dims = probe(file_path)
    if not dims:
        return None
    try:
        size = os.path.getsize(file_path)
    except OSError:
        return None
    return [dims[0], dims[1], size, *dims[2:]]


def needs_video_fields(name, entry):
    """A video measured before its frame rate and then its duration were
    recorded (both 2026-09-13): [w, h, size] or [w, h, size, fps]."""
    return is_video_name(name) and len(entry) < 5


# ---------------------------------------------------------------- filters --

# The 16:9 standards, by their long edge. One set of numbers serves both
# filters: the general one applies it to the longest side, the vertical one
# applies it to the height (what a portrait screen actually fills).
STANDARDS = {
    "720p": 1280,
    "fhd": 1920,
    "wqhd": 2560,
    "4k": 3840,
    "8k": 7680,
}

STANDARD_LABELS = {
    "720p": "720p", "fhd": "FHD", "wqhd": "WQHD", "4k": "4K", "8k": "8K",
}


# Frame rates, picked from 400 library videos sampled 2026-09-13: 30 and 60 fps
# are 70% of them, then 24/25 (film), 10-15 (GIFs Twitter turned into MP4) and
# a few 50 and 120. Two families on the same principle as resolution - a floor
# and a ceiling - so they combine into a band: at least 30 and at most 30 is
# "30 fps". Half a frame of slack lets the NTSC rates count as what they are
# called: 23.976 is 24, 29.97 is 30, 59.94 is 60.
FPS_SLACK = 0.5
MIN_FRAME_RATES = {"24": 24, "30": 30, "50": 50, "60": 60, "120": 120, "240": 240}
MAX_FRAME_RATES = {"15": 15, "25": 25, "30": 30, "60": 60}


def duration_of(dims):
    """A video's stored duration in seconds, or None."""
    return dims[4] if dims and len(dims) > 4 else None


def frame_rate_of(dims):
    """The stored frame rate, or None. Pictures have none; a video measured
    before rates were recorded has none yet."""
    return dims[3] if dims and len(dims) > 3 else None


def orientation_of(width, height):
    if width > height:
        return "horizontal"
    if height > width:
        return "vertical"
    return "square"


def matches(dims, orientation=None, min_width=None, min_height=None, min_any=None,
            min_fps=None, max_fps=None):
    """Does one [w, h, size(, fps)] entry pass the active filters?

    Three resolution families, all using the SAME numbers from STANDARDS and
    differing only in which edge they measure:

      · horizontal - width  >= N. Fills a landscape screen edge to edge, so
        the bars (if any) are top and bottom.
      · vertical   - height >= N. Fills a portrait screen top to bottom, so
        the bars are at the sides. This is the one that makes a phone show
        every pixel at native resolution or better.
      · combined   - max(width, height) >= N, which is precisely the union of
        the two above: it passes if EITHER edge meets the standard.

    A file with no known dimensions never matches - it is not "probably
    fine", it is unknown, and quietly including it would make the filter
    untrustworthy in the one direction that matters. The same goes for a
    frame rate filter and a file with no known rate, which is every picture.
    """
    if not dims:
        return False
    width, height = dims[0], dims[1]
    if orientation and orientation_of(width, height) != orientation:
        return False
    if min_width and width < min_width:
        return False
    if min_height and height < min_height:
        return False
    if min_any and max(width, height) < min_any:
        return False
    if min_fps or max_fps:
        fps = frame_rate_of(dims)
        if not fps:
            return False
        if min_fps and fps < min_fps - FPS_SLACK:
            return False
        if max_fps and fps > max_fps + FPS_SLACK:
            return False
    return True
