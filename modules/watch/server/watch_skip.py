"""Intros and outros of series episodes, found per season, for the watch site's skip button.

Owner, 2026-11-29: the watch player's skip button shows only while an intro or an
outro plays - "Skip intro" jumps to the intro's end, "Skip outro" to the next
episode (or the end). The times come from here.

How:

  * The opening and the ending song repeat across the episodes of a season, at
    different offsets (a cold open before the opening is common). Every episode's
    first HEAD_S and last TAIL_S seconds are Chromaprinted (libchromaprint
    through chromaprint.py; 32 bits per 0.1238 s).
  * Every PAIR of episodes is slid against each other over all offsets; the
    longest run of items that agree (bit error rate, smoothed over ~1 s, below
    MAX_BER) is that pair's shared stretch, kept when at least MIN_S long.
  * The season votes: for every item of an episode, how many OTHER episodes
    share it. The intro is the longest run that at least a VOTE share of them
    share - not a match against one reference episode, which would miss the
    episodes whose copy differs (clustering found 7x what a single
    reference found). A recap ("previously on") matches only the episode before
    it, so it never wins the vote.
  * Boundaries are snapped to a chapter mark within SNAP_S when the file has one
    (Blu-ray rips put chapters exactly at the song's start and end), which
    corrects the half-second fuzz of the smoothing - and up to SNAP_IN_S inside
    the span, because a sting right after the song is shared by the season too
    (Dungeon People: the shared run ended 4.8 s after the opening's chapter). Chapters NAMED like an
    opening or ending (OP, ED, Opening, Credits ...) are taken as they are when
    the audio finds nothing - a season of one episode, say.
  * Results are cached per file version (size, mtime) together with the
    fingerprints, so a new episode costs one decode, not a season's. An admin's
    correction (per file, by "root:path") beats everything and survives rescans.

Pure module: no Flask. __init__.py hands in the catalogue's seasons and the paths.
"""
import hashlib
import json
import os
import re
import subprocess
import threading
import time

import numpy as np

HEAD_S = 420.0        # where an opening may be
TAIL_S = 360.0        # where an ending may be
ITEM_S = 0.1238       # one Chromaprint item
MIN_S = 15.0          # shorter shared stretches are not a song
MAX_S = 200.0         # nor longer ones (the run grew into a shared scene)
MAX_BER = 0.30        # smoothed bit error rate inside a shared stretch (same audio 0-0.15, other 0.5)
SMOOTH = 8            # items (~1 s)
VOTE = 0.4            # share of the other episodes that must share an item
SNAP_S = 3.0          # a chapter mark this near outside the span moves its edge ...
SNAP_IN_S = 8.0       # ... and this far inside (a sting after the song is shared too, Dungeon People)
NAMED_OP = re.compile(r"^\s*(op|opening|intro|vorspann)\b", re.I)
NAMED_ED = re.compile(r"^\s*(ed|ending|outro|credits|abspann|end credits)\b", re.I)
VERSION = 1
_POP = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)


# --------------------------------------------------------------- probing --
def probe(path):
    """{"duration", "chapters": [{"start", "end", "title"}]} or None."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_chapters", "-show_entries", "format=duration",
                              "-of", "json", path], capture_output=True, timeout=60).stdout
        d = json.loads(out or b"{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    try:
        dur = float(d.get("format", {}).get("duration"))
    except (TypeError, ValueError):
        return None
    chapters = []
    for c in d.get("chapters") or []:
        try:
            chapters.append({"start": float(c["start_time"]), "end": float(c["end_time"]),
                             "title": str((c.get("tags") or {}).get("title") or "")})
        except (KeyError, TypeError, ValueError):
            pass
    return {"duration": dur, "chapters": chapters}


def fingerprint(path, start, length):
    """Raw Chromaprint (uint32 array) of [start, start + length) of the first audio track, or None."""
    import chromaprint
    lib = chromaprint.library()
    if not lib:
        return None
    import ctypes
    cmd = ["nice", "-n", "15", "ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, start):.3f}", "-t",
           f"{length:.3f}", "-i", path, "-map", "0:a:0", "-ac", "1", "-ar", "11025", "-f", "s16le", "-"]
    try:
        pcm = subprocess.run(cmd, capture_output=True, timeout=600).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    if len(pcm) < 11025 * 2 * 4:
        return None
    ctx = lib.chromaprint_new(1)
    lib.chromaprint_start(ctx, 11025, 1)
    lib.chromaprint_feed(ctx, pcm, len(pcm) // 2)
    lib.chromaprint_finish(ctx)
    ptr = ctypes.POINTER(ctypes.c_uint32)()
    n = ctypes.c_int()
    lib.chromaprint_get_raw_fingerprint(ctx, ctypes.byref(ptr), ctypes.byref(n))
    out = np.ctypeslib.as_array(ptr, shape=(n.value,)).copy() if n.value else np.zeros(0, np.uint32)
    lib.chromaprint_dealloc(ptr)
    lib.chromaprint_free(ctx)
    return out


# -------------------------------------------------------------- matching --
def shared_run(a, b, min_items=int(MIN_S / ITEM_S), max_ber=MAX_BER, smooth=SMOOTH):
    """The longest stretch a and b share at any offset: (a0, a1, b0, b1) in items (end exclusive), or None."""
    a = np.asarray(a, dtype=np.uint32)
    b = np.asarray(b, dtype=np.uint32)
    if len(a) < min_items or len(b) < min_items:
        return None
    kern = np.ones(smooth) / smooth
    best = None
    for d in range(-(len(b) - min_items), len(a) - min_items + 1):
        a0, b0 = max(0, d), max(0, -d)
        k = min(len(a) - a0, len(b) - b0)
        if k < min_items:
            continue
        z = np.bitwise_xor(a[a0:a0 + k], b[b0:b0 + k]).view(np.uint8).reshape(-1, 4)
        ber = _POP[z].sum(axis=1) / 32.0
        sm = np.convolve(ber, kern, mode="same")
        good = sm < max_ber
        if good.sum() < min_items:
            continue
        # longest True run
        edges = np.diff(np.concatenate(([0], good.astype(np.int8), [0])))
        starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
        i = int((ends - starts).argmax())
        n = int(ends[i] - starts[i])
        if n >= min_items and (best is None or n > best[0]):
            best = (n, a0 + int(starts[i]), b0 + int(starts[i]))
    if best is None:
        return None
    n, sa, sb = best
    return sa, sa + n, sb, sb + n


def season_segments(prints, vote=VOTE, min_s=MIN_S, max_s=MAX_S):
    """For fingerprints of one region (head or tail) of a season's episodes, each episode's
    shared segment in seconds relative to the region's start: list of (start, end) or None."""
    n = len(prints)
    votes = [np.zeros(len(p) if p is not None else 0, dtype=np.int32) for p in prints]
    for i in range(n):
        for j in range(i + 1, n):
            if prints[i] is None or prints[j] is None:
                continue
            r = shared_run(prints[i], prints[j])
            if not r:
                continue
            a0, a1, b0, b1 = r
            votes[i][a0:a1] += 1
            votes[j][b0:b1] += 1
    others = sum(1 for p in prints if p is not None) - 1
    need = max(1, int(np.ceil(vote * others))) if others >= 1 else 1
    out = []
    for v in votes:
        if others < 1 or not len(v):
            out.append(None)
            continue
        good = v >= need
        edges = np.diff(np.concatenate(([0], good.astype(np.int8), [0])))
        starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
        if not len(starts):
            out.append(None)
            continue
        i = int((ends - starts).argmax())
        s, e = float(starts[i] * ITEM_S), float(ends[i] * ITEM_S)
        out.append((round(s, 2), round(e, 2)) if min_s <= e - s <= max_s else None)
    return out


def snap(t, marks, tol=SNAP_S, inward=0.0):
    """The chapter mark nearest t within tol - or within `inward` on the span's inner side
    (positive: later marks, for a start; negative: earlier ones, for an end)."""
    lo, hi = t - tol, t + tol
    if inward > 0:
        hi = t + inward
    elif inward < 0:
        lo = t + inward
    near = [m for m in marks if lo <= m <= hi]
    return min(near, key=lambda m: abs(m - t)) if near else t


def snap_span(s, e, marks):
    s2, e2 = snap(s, marks, inward=SNAP_IN_S), snap(e, marks, inward=-SNAP_IN_S)
    return (round(s2, 2), round(e2, 2)) if e2 - s2 >= MIN_S else (round(s, 2), round(e, 2))


def named_chapter(chapters, rx):
    for c in chapters:
        if rx.match(c["title"]) and MIN_S <= c["end"] - c["start"] <= MAX_S:
            return round(c["start"], 2), round(c["end"], 2)
    return None


def detect_season(files, cached=None, log=None):
    """files: [{"key", "path"}] of one season (each file once). cached: {key: {"version", "head", "tail",
    "meta"}} of earlier fingerprints. Returns ({key: {"intro", "outro", "source"}}, new_cache)."""
    cached = cached or {}
    cache = {}
    metas, heads, tails = [], [], []
    for f in files:
        try:
            st = os.stat(f["path"])
        except OSError:
            metas.append(None)
            heads.append(None)
            tails.append(None)
            continue
        ver = f"{st.st_size}:{st.st_mtime_ns}:{VERSION}"
        c = cached.get(f["key"])
        if c and c.get("version") == ver:
            meta, head, tail = c["meta"], _arr(c.get("head")), _arr(c.get("tail"))
        else:
            t0 = time.time()
            meta = probe(f["path"])
            head = tail = None
            if meta:
                dur = meta["duration"]
                hl = min(HEAD_S, dur * 0.45)
                tl = min(TAIL_S, dur * 0.4)
                head = fingerprint(f["path"], 0.0, hl)
                tail = fingerprint(f["path"], max(0.0, dur - tl), tl)
                meta["tail_start"] = round(max(0.0, dur - tl), 3)
            if log:
                log(f"watch skip: fingerprinted {f['path']} in {time.time() - t0:.1f}s")
        cache[f["key"]] = {"version": ver, "meta": meta, "head": _lst(head), "tail": _lst(tail)}
        metas.append(meta)
        heads.append(head)
        tails.append(tail)
    intros = season_segments(heads)
    outros = season_segments(tails)
    result = {}
    for f, meta, ins, outs in zip(files, metas, intros, outros):
        if not meta:
            continue
        marks = [c["start"] for c in meta["chapters"]] + [c["end"] for c in meta["chapters"]]
        src = "audio"
        intro = outro = None
        if ins:
            intro = snap_span(ins[0], ins[1], marks)
        if outs:
            t0 = meta.get("tail_start", 0.0)
            outro = snap_span(t0 + outs[0], t0 + outs[1], marks)
        if not intro:
            intro = named_chapter(meta["chapters"], NAMED_OP)
            src = "chapters" if intro else src
        if not outro:
            outro = named_chapter(meta["chapters"], NAMED_ED)
            src = "chapters" if outro and not intro else src
        result[f["key"]] = {"intro": list(intro) if intro else None, "outro": list(outro) if outro else None,
                            "source": src, "duration": round(meta["duration"], 2)}
    return result, cache


def _lst(a):
    return None if a is None else [int(x) for x in a]


def _arr(v):
    return None if v is None else np.array(v, dtype=np.uint32)


# ----------------------------------------------------------------- store --
def _valid_span(v, dur=None):
    if v is None:
        return None
    try:
        s, e = float(v[0]), float(v[1])
    except (TypeError, ValueError, IndexError, KeyError):
        raise ValueError("A time span is [start, end] in seconds")
    if not (0 <= s < e) or (dur and e > dur + 1):
        raise ValueError("The span must start before it ends, inside the video")
    return [round(s, 2), round(e, 2)]


class SkipStore:
    """Detected spans per file key ("root:path"), the fingerprint cache, and admin corrections.

    queue(seasons) hands in [[{"key", "path"}, ...], ...]; a background thread works through them one
    season at a time. get(key) answers {"intro", "outro", "source", "state"}."""

    def __init__(self, base_dir, log=print):
        self.dir = base_dir
        os.makedirs(base_dir, exist_ok=True)
        self.log = log
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.pending = []           # seasons, each a list of files
        self.running = None
        self.spans = self._load("watch_skip.json", {})
        self.manual = self._load("watch_skip_manual.json", {})
        self.thread = None

    def _load(self, name, default):
        try:
            with open(os.path.join(self.dir, name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return default

    def _save(self, name, data):
        p = os.path.join(self.dir, name)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, p)

    def _fp_path(self, season_files):
        h = hashlib.sha1("\0".join(sorted(os.path.dirname(f["key"]) for f in season_files)).encode()).hexdigest()[:16]
        os.makedirs(os.path.join(self.dir, "watch_skip_fp"), exist_ok=True)
        return os.path.join(self.dir, "watch_skip_fp", h + ".json")

    def _season_done(self, files):
        for f in files:
            s = self.spans.get(f["key"])
            try:
                st = os.stat(f["path"])
            except OSError:
                continue
            if not s or s.get("version") != f"{st.st_size}:{st.st_mtime_ns}:{VERSION}":
                return False
        return True

    def queue(self, seasons):
        with self.lock:
            known = {tuple(sorted(f["key"] for f in s)) for s in self.pending}
            for s in seasons:
                s = [f for f in s if f.get("path")]
                if len(s) < 1 or self._season_done(s) or tuple(sorted(f["key"] for f in s)) in known:
                    continue
                self.pending.append(s)
        if self.pending:
            self.start()
            self.wake.set()

    def get(self, key):
        with self.lock:
            s = dict(self.spans.get(key) or {})
            m = self.manual.get(key)
            busy = any(f["key"] == key for season in self.pending + ([self.running] if self.running else [])
                       for f in season)
        out = {"intro": s.get("intro"), "outro": s.get("outro"), "source": s.get("source"),
               "detected": {"intro": s.get("intro"), "outro": s.get("outro")} if s else None,
               "state": "ready" if s else ("pending" if busy else "none")}
        if m:
            for k in ("intro", "outro"):
                if k in m:
                    out[k] = m[k]
            out["source"] = "manual"
            out["manual"] = m
        return out

    def correct(self, key, fields, by="", duration=None):
        """fields: {"intro": [s, e] | None, "outro": ...}; a field set to "auto" drops the correction."""
        with self.lock:
            m = dict(self.manual.get(key) or {})
            for k in ("intro", "outro"):
                if k not in fields:
                    continue
                v = fields[k]
                if v == "auto":
                    m.pop(k, None)
                else:
                    m[k] = _valid_span(v, duration)
            m = {k: v for k, v in m.items() if k in ("intro", "outro")}
            if m:
                m.update(by=by, at=int(time.time()))
                self.manual[key] = m
            else:
                self.manual.pop(key, None)
            self._save("watch_skip_manual.json", self.manual)
        return self.get(key)

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._run, name="watch-skip", daemon=True)
        self.thread.start()

    def _run(self):
        while True:
            with self.lock:
                season = self.pending.pop(0) if self.pending else None
                self.running = season
            if season is None:
                self.wake.clear()
                self.wake.wait(600)
                continue
            try:
                fp_path = self._fp_path(season)
                try:
                    with open(fp_path, encoding="utf-8") as f:
                        cached = json.load(f)
                except (OSError, ValueError):
                    cached = {}
                t0 = time.time()
                result, cache = detect_season(season, cached, log=self.log)
                with open(fp_path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(cache, f)
                os.replace(fp_path + ".tmp", fp_path)
                with self.lock:
                    for f in season:
                        r = result.get(f["key"])
                        if r is not None:
                            r["version"] = cache[f["key"]]["version"]
                            self.spans[f["key"]] = r
                    self._save("watch_skip.json", self.spans)
                found = sum(1 for r in result.values() if r.get("intro") or r.get("outro"))
                self.log(f"watch skip: season of {len(season)} done in {time.time() - t0:.0f}s, {found} with spans")
            except Exception as exc:  # noqa: BLE001 - a broken file must not stop the worker
                self.log(f"watch skip: season failed: {exc!r}")
            finally:
                with self.lock:
                    self.running = None


def seasons_of(catalog, root_paths):
    """Group a watch catalogue's episodes into seasons: [[{"key", "path"}], ...]."""
    groups = {}
    for it in (catalog or {}).get("items", {}).values() if isinstance((catalog or {}).get("items"), dict) \
            else (catalog or {}).get("items", []):
        if it.get("kind") != "episode" or it.get("season") is None:
            continue
        base = root_paths.get(it.get("root"))
        if not base:
            continue
        groups.setdefault((it.get("show_id"), it.get("season")), {})[f"{it['root']}:{it['path']}"] = \
            os.path.join(base, it["path"])
    return [[{"key": k, "path": p} for k, p in sorted(g.items())] for g in groups.values()]


if __name__ == "__main__":
    import sys
    paths = sorted(p for p in sys.argv[1:] if os.path.isfile(p))
    res, _ = detect_season([{"key": p, "path": p} for p in paths], log=lambda m: print(m, file=sys.stderr))
    fmt = lambda v: "-" if not v else f"{v[0] // 60:.0f}:{v[0] % 60:05.2f}-{v[1] // 60:.0f}:{v[1] % 60:05.2f} ({v[1] - v[0]:.1f}s)"
    for p in paths:
        r = res.get(p) or {}
        print(f"{os.path.basename(p):24} intro {fmt(r.get('intro')):28} outro {fmt(r.get('outro')):28} {r.get('source')}")
