#!/usr/bin/env python3
"""Beat Saber level generator for AtriHord: one audio file -> one level folder.

Rule-based, no model: librosa finds the tempo grid and the onsets, a pattern
engine places notes on that grid. Output matches the shipped 1.46 levels
(measured on the Steam Frame): Info.dat v2, difficulty files v3, BPMInfo.dat
1.0.0, cover.png, audio as .ogg or .wav.

  python beatsaber_gen.py song.opus --out levels/ [--audio-format ogg|wav]
         [--name NAME] [--title T] [--artist A] [--cover cover.jpg] [--seed N] [--flat]

Needs ffmpeg/ffprobe on PATH and, in the Python: librosa, numpy, soundfile.
Standalone: imports nothing from the server. Beats are in beats; the audio is
trimmed at the start so the first beat falls on sample 0 - the whole map then
needs no offset (Info _songTimeOffset stays 0).
"""
import argparse
import json
import math
import os
import random
import re
import struct
import subprocess
import sys
import zlib

SAMPLE_RATE = 44100
GEN_VERSION = 2          # part of every cached level's key (beatsaber_levels.py): raise it when the output changes
HAND_RED, HAND_BLUE = 0, 1

# name, rank, notes per beat (x beats/second x song and section factors = notes/second), grid steps per beat, min gap (beats), NJS, diagonal chance, double chance,
# walls per minute, bombs per minute (Easy has none of either), longest note-free gap (beats), fill spacing (beats)
DIFFICULTIES = [
    ("Easy",       1, 0.35, 1, 1.0,  10.0, 0.0, 0.0, 0.0, 0.0, 4.0, 3.0),
    ("Normal",     3, 0.60, 2, 1.0,  10.0, 0.0, 0.0, 0.6, 2.0, 3.0, 2.0),
    ("Hard",       5, 0.95, 2, 0.5,  12.0, 0.3, 0.10, 1.5, 4.0, 2.5, 1.0),
    ("Expert",     7, 1.35, 4, 0.5,  16.0, 0.4, 0.15, 2.5, 6.0, 2.0, 1.0),
    ("ExpertPlus", 9, 1.95, 4, 0.25, 18.0, 0.5, 0.20, 3.5, 8.0, 2.0, 1.0),
]
# Same-direction repeats of one hand ("down, down": the saber must reset in between). None on Easy and
# Normal. reset_s = least time between the two cuts, max_beats = "short time", accent / sync = the
# strength percentile of the selected onsets an accent (or a syncopated hit) must reach, motif = a rhythmic
# figure that has already been heard in each of the two bars before, run = most repeats of one hand in a row
# (a comfort guard, not a quota).
REPEATS = {
    "Hard":       {"reset_s": 0.45, "max_beats": 2.0, "run": 1, "accent": 0.70, "sync": 0.85, "motif": True},
    "Expert":     {"reset_s": 0.36, "max_beats": 2.0, "run": 2, "accent": 0.65, "sync": 0.80, "motif": True},
    "ExpertPlus": {"reset_s": 0.30, "max_beats": 2.0, "run": 3, "accent": 0.60, "sync": 0.75, "motif": True},
}
TIMBRE_SAME = 0.92      # cosine of the two onsets' spectral shapes: "the same drum hit / stab again"
V3_EMPTY = ("rotationEvents", "bombNotes", "obstacles", "sliders", "burstSliders", "waypoints",
            "basicBeatmapEvents", "colorBoostBeatmapEvents", "lightColorEventBoxGroups",
            "lightRotationEventBoxGroups", "lightTranslationEventBoxGroups", "vfxEventBoxGroups")


# ------------------------------------------------------------------ ffmpeg
def run(cmd):
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode:
        raise RuntimeError("%s failed: %s" % (cmd[0], p.stderr.decode("utf-8", "replace")[-400:]))
    return p.stdout


def probe_tags(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "format_tags=title,artist", "-of", "json", path])
    tags = {k.lower(): v for k, v in (json.loads(out).get("format", {}).get("tags") or {}).items()}
    return tags.get("title"), tags.get("artist")


def decode_mono(path, sr):
    import numpy as np
    raw = run(["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"])
    return np.frombuffer(raw, dtype="<f4")


def write_audio(src, dst, start, fmt):
    """Stereo 44.1 kHz, starting `start` seconds in, as ogg (vorbis) or wav."""
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", "%.6f" % start, "-i", src, "-vn", "-ac", "2",
           "-ar", str(SAMPLE_RATE)]
    cmd += ["-c:a", "libvorbis", "-q:a", "5"] if fmt == "ogg" else ["-c:a", "pcm_s16le"]
    run(cmd + [dst])


def write_cover(src_audio, cover, dst):
    """cover.png, 512x512 centre crop. From `cover`, else the audio's picture, else a flat colour."""
    crop = "crop='min(iw,ih)':'min(iw,ih)',scale=512:512"
    for source in (cover, src_audio):
        if source:
            try:
                run(["ffmpeg", "-v", "error", "-y", "-i", source, "-an", "-map", "0:v:0", "-frames:v", "1",
                     "-vf", crop, dst])
                if os.path.getsize(dst) > 0:
                    return "picture"
            except (RuntimeError, OSError):
                pass
    row = b"\x00" + bytes((28, 32, 48)) * 64
    raw = row * 64

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    with open(dst, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return "flat"


# ------------------------------------------------------------------ tempo map
class TempoMap:
    """Beat <-> time (seconds in the ORIGINAL file) as a polyline through (beat, time) anchors. One segment
    = constant tempo. Beat 0 is the first beat line at or after the start of the file (the audio is cut
    there). A constant-tempo song has two anchors; a song with tempo changes or drift has one per region."""

    def __init__(self, anchors):
        import numpy as np
        b = np.array([x[0] for x in anchors], dtype=float)
        t = np.array([x[1] for x in anchors], dtype=float)
        if len(b) < 2 or np.any(np.diff(b) <= 0) or np.any(np.diff(t) <= 0):
            raise ValueError("tempo anchors must increase")
        self.anchors = [(float(x), float(y)) for x, y in zip(b, t)]
        sl0, sl1 = (t[1] - t[0]) / (b[1] - b[0]), (t[-1] - t[-2]) / (b[-1] - b[-2])
        far = 1e5
        self._b = np.concatenate([[b[0] - far], b, [b[-1] + far]])
        self._t = np.concatenate([[t[0] - far * sl0], t, [t[-1] + far * sl1]])

    def time(self, beat):
        import numpy as np
        return np.interp(beat, self._b, self._t)

    def beat(self, t):
        import numpy as np
        return np.interp(t, self._t, self._b)

    def bpm_at(self, beat):
        i = max(min(int(self._b.searchsorted(beat, side="right")) - 1, len(self._b) - 2), 0)
        return 60.0 * (self._b[i + 1] - self._b[i]) / (self._t[i + 1] - self._t[i])

    def regions(self, end_beat):
        """[(start beat, end beat, bpm)] up to end_beat."""
        out = []
        for (b0, t0), (b1, t1) in zip(self.anchors, self.anchors[1:]):
            if b0 >= end_beat:
                break
            out.append((b0, min(b1, end_beat), 60.0 * (b1 - b0) / (t1 - t0)))
        b0, t0 = self.anchors[-1]
        if b0 < end_beat:
            out.append((b0, end_beat, self.bpm_at(b0 + 1e-6)))
        return out

    def secs(self, beat, seconds):
        """How many beats `seconds` seconds after `beat` are."""
        return float(self.beat(self.time(beat) + seconds) - beat)


def tempo_anchors(times, env_fit, env_t):
    """Tracked beat times -> anchors, or None when one constant tempo explains them (90th percentile of the
    deviation under 30 ms). Beats are snapped to the nearest low-band onset peak, smoothed with a local
    line, and anchors that lie within 12 ms of the chord between their neighbours are dropped."""
    import numpy as np
    n = len(times)
    k = np.arange(n)
    slope, icpt = np.polyfit(k, times, 1)
    if float(np.percentile(np.abs(times - (icpt + slope * k)), 90)) < 0.030:
        return None
    snapped = []
    for t in times:
        lo, hi = np.searchsorted(env_t, [t - 0.05, t + 0.05])
        seg = env_fit[lo:max(hi, lo + 1)]
        snapped.append(float(env_t[lo + int(np.argmax(seg))]) if len(seg) else float(t))
    snapped = np.array(snapped)
    pts = []
    for j in range(0, n, 4):
        lo, hi = max(0, j - 6), min(n, j + 7)
        m, c = np.polyfit(k[lo:hi], snapped[lo:hi], 1)
        pts.append((float(j), float(c + m * j)))
    pts.append((float(n - 1), float(np.polyfit(k[-13:], snapped[-13:], 1)[1] + np.polyfit(k[-13:], snapped[-13:], 1)[0] * (n - 1))))
    keep = [pts[0]]
    for i in range(1, len(pts) - 1):
        (b0, t0), (b2, t2) = keep[-1], pts[i + 1]
        ok = all(abs(pts[j][1] - (t0 + (t2 - t0) * (pts[j][0] - b0) / (b2 - b0))) < 0.012 for j in range(pts.index(keep[-1]) + 1, i + 1))
        if not ok:
            keep.append(pts[i])
    keep.append(pts[-1])
    out = [keep[0]]
    for b, t in keep[1:]:
        if b > out[-1][0] and t > out[-1][1]:
            out.append((b, t))
    return out if len(out) >= 2 else None


# ------------------------------------------------------------------ analysis
def analyse(path):
    """-> dict(bpm, phase, duration, env, env_t): constant-tempo grid fitted to the tracked beats.

    phase = seconds from the file start to the first beat grid line; the audio is cut there."""
    import librosa
    import numpy as np
    sr = 22050
    y = decode_mono(path, sr)
    best = None
    for hop in (512, 256):                                   # a tracker can lock onto 3:2 of the true
        for start in (100, 128, 150):                        # tempo: keep the steadiest grid
            _, frames = librosa.beat.beat_track(y=y, sr=sr, hop_length=hop, start_bpm=start)
            times = librosa.frames_to_time(frames, sr=sr, hop_length=hop)
            if len(times) < 8:
                continue
            iv = np.diff(times)
            rel = float(np.std(iv) / np.median(iv))
            if best is None or rel < best[0] - 1e-4:
                best = (rel, times)
    if best is None:
        raise RuntimeError("no steady beat found")
    times = best[1]
    period = float(np.median(np.diff(times)))
    k = np.round((times - times[0]) / period)
    slope, icpt = np.polyfit(k, times, 1)          # drift-free grid through all tracked beats
    bpm = 60.0 / slope
    while bpm < 90:
        bpm *= 2
    while bpm > 190:
        bpm /= 2
    hop = 128
    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    env_t = librosa.frames_to_time(np.arange(len(env)), sr=sr, hop_length=hop)
    # the grid should sit on the kick, not on hats: fit it mostly to the low band
    low = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop, fmax=250, n_mels=24)
    fit = low / (np.percentile(low, 98) or 1.0) + 0.3 * env / (np.percentile(env, 98) or 1.0)
    bpm, phase = refine_grid(fit, env_t, bpm, icpt % (60.0 / bpm), len(y) / sr)
    spread = float(np.std(np.diff(times)))
    # one tempo, or several? Does the constant grid sit on the onsets all song long?
    anchors = None
    if grid_error(fit, env_t, bpm, phase, len(y) / sr) > 0.05:
        _, fr = librosa.beat.beat_track(onset_envelope=fit, sr=sr, hop_length=hop, start_bpm=bpm, tightness=40, trim=False)
        tt = librosa.frames_to_time(fr, sr=sr, hop_length=hop)
        while len(tt) > 24 and 60.0 / float(np.median(np.diff(tt))) < 0.7 * bpm:
            tt = np.sort(np.concatenate([tt, (tt[:-1] + tt[1:]) / 2.0]))
        while len(tt) > 24 and 60.0 / float(np.median(np.diff(tt))) > 1.4 * bpm:
            tt = tt[::2]
        anchors = tempo_anchors(tt, fit, env_t) if len(tt) >= 24 else None
    if anchors:
        tm0 = TempoMap(anchors)                  # beat 0 = the first beat line at or after the start of the file
        n = int(np.ceil(float(tm0.beat(0.0)) - 1e-9))
        anchors = [(0.0, float(tm0.time(float(n))))] + [(b - n, t) for b, t in anchors if b - n > 0.5]
        tm = TempoMap(anchors)
        phase = float(tm.time(0.0))
    else:
        tm = TempoMap([(0.0, phase), (1.0, phase + 60.0 / bpm)])
    bpm = 60.0 * float(tm.beat(len(y) / sr)) / (len(y) / sr - phase)
    sections = energy_sections(y, sr, tm, len(y) / sr)
    mel = librosa.power_to_db(librosa.feature.melspectrogram(y=y, sr=sr, n_fft=1024, hop_length=256, n_mels=24) + 1e-10)
    mel_t = librosa.frames_to_time(np.arange(mel.shape[1]), sr=sr, hop_length=256)
    rms = librosa.feature.rms(y=y, hop_length=hop)[0]
    rms_t = librosa.frames_to_time(np.arange(len(rms)), sr=sr, hop_length=hop)
    return {"bpm": bpm, "phase": phase, "tm": tm, "duration": len(y) / sr, "env": env, "env_t": env_t,
            "rms": rms, "rms_t": rms_t, "rms_ref": float(np.percentile(rms, 98)) or 1.0,
            "mel": mel, "mel_t": mel_t, "sections": sections["sections"], "loud_db": float(20 * np.log10(np.percentile(rms, 90) + 1e-6)),
            "beat_spread": spread, "beats": int(len(times))}


def grid_error(fit, env_t, bpm, phase, duration):
    """How far the constant grid wanders off the onsets: the spread (seconds) of the best grid shift
    measured in 16 s windows (~10-20 ms for one steady tempo), and 0.1 when too many windows that have
    music in them find no onsets on the grid at all (a tempo the grid does not have)."""
    import numpy as np
    period = 60.0 / bpm
    lines = phase + period * np.arange(int((duration - phase) / period))
    shifts = np.arange(-0.08, 0.0801, 0.005)
    best, busy = [], 0
    for w0 in np.arange(0.0, max(duration - 16.0, 1.0), 8.0):
        sel = lines[(lines >= w0) & (lines < w0 + 16.0)]
        if len(sel) < 12:
            continue
        in_win = (env_t >= w0) & (env_t < w0 + 16.0)
        if float(fit[in_win].mean()) < 0.05:
            continue                                          # nothing happens there
        busy += 1
        sc = np.array([float(np.interp(sel + d, env_t, fit).mean()) for d in shifts])
        if sc.max() > 0.25 and (sc.max() - sc.mean()) > 2.0 * sc.std():     # a clear peak, not a flat window
            best.append(float(shifts[int(np.argmax(sc))]))
    if busy >= 3 and len(best) < 0.8 * busy:
        return 0.1
    return float(np.percentile(best, 90) - np.percentile(best, 10)) if len(best) >= 6 else 0.0


def refine_grid(env, env_t, bpm, phase, duration):
    """The beat tracker's tempo is only good to ~1-2 %, which drifts seconds over a song: search the
    tempo (+-3 %) and phase that put the most onset energy on the grid lines."""
    import numpy as np

    def score(b, ph):
        period = 60.0 / b
        t = ph + period * np.arange(int((duration - ph) / period))
        return float(np.interp(t, env_t, env).sum())

    def search(centre, width, n_bpm, n_ph, period_for_phase):
        best = (-1.0, centre, 0.0)
        for b in np.linspace(centre - width, centre + width, n_bpm):
            for ph in np.linspace(0, 60.0 / b, n_ph, endpoint=False):
                sc = score(b, ph)
                if sc > best[0]:
                    best = (sc, b, ph)
        return best
    _, b1, p1 = search(bpm, bpm * 0.03, 121, 48, None)
    _, b2, p2 = search(b1, 0.12, 49, 96, None)
    period = 60.0 / b2
    return b2, float(p2 % period)


# ------------------------------------------------------------------ pattern engine
def energy_sections(y, sr, tm, duration):
    """Bars (4 beats) -> energy 0..1 -> sections. Energy is half loudness, half bass (<200 Hz): a build-up
    is loud and busy but has little bass, the drop has both. Both are scaled against the song's own
    range, but never tighter than 8 dB, so a steady track does not turn half of itself 'quiet'.
    Sections are contiguous runs of similar bars (agglomerative clustering along time)."""
    import librosa
    import numpy as np
    hop = 512
    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=hop))
    freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)
    full = np.sqrt((S ** 2).sum(0))
    low = np.sqrt((S[freqs < 200] ** 2).sum(0))
    cent = librosa.feature.spectral_centroid(S=S, sr=sr)[0]
    t = librosa.frames_to_time(np.arange(S.shape[1]), sr=sr, hop_length=hop)
    nbars = max(int(float(tm.beat(duration)) / 4), 1)
    edges = np.searchsorted(t, tm.time(4.0 * np.arange(nbars + 1)))

    def per_bar(x):
        return np.array([x[a:max(b, a + 1)].mean() if a < len(x) else 0.0 for a, b in zip(edges, edges[1:])])

    def scaled(x):
        db = 20 * np.log10(per_bar(x) + 1e-6)
        hi, lo = np.percentile(db, 95), np.percentile(db, 10)
        span = max(hi - lo, 8.0)
        return np.clip((db - (hi - span)) / span, 0, 1)
    kernel = np.array([0.25, 0.5, 0.25])

    def smooth(v):
        return np.convolve(np.pad(v, 1, mode="edge"), kernel, mode="valid")
    e_loud, e_low = smooth(scaled(full)), smooth(scaled(low))
    energy = 0.5 * e_loud + 0.5 * e_low
    bright = per_bar(cent)
    bright = smooth((bright - bright.min()) / ((bright.max() - bright.min()) or 1.0))
    k = int(min(max(round(nbars / 8), 3), 14, nbars))
    starts = [0]
    if nbars >= 6:
        bounds = librosa.segment.agglomerative(np.vstack([e_loud, e_low, bright]), k)
        starts = sorted(set(int(b) for b in bounds) | {0})
    ends = starts[1:] + [nbars]
    secs = [{"b0": 4.0 * a, "b1": 4.0 * b, "t0": float(tm.time(4.0 * a)), "t1": float(tm.time(4.0 * b)),
             "e": float(energy[a:b].mean())} for a, b in zip(starts, ends) if b > a]
    for x in secs:
        x["bpm"] = 60.0 * (x["b1"] - x["b0"]) / (x["t1"] - x["t0"])
    rms_bar = per_bar(full) / 32.0                  # |STFT| of a full-scale sine is n_fft/4; this is a rough dBFS
    return {"sections": secs, "loud_db": float(20 * np.log10(np.percentile(rms_bar, 90) + 1e-6))}


def song_factor(loud_db):
    """Quiet recordings get a little less, loud ones the full density."""
    return min(max(0.85 + 0.15 * ((loud_db + 16.0) / 12.0), 0.8), 1.05)


# (floor, amplitude, exponent) of the density curve f(e) = floor + amp * e^exp: the beginner levels swing
# wider between a quiet and a loud part (about 1:9) than the others (about 1:5)
CONTRAST = {"Easy": (0.06, 1.6, 1.8), "Normal": (0.08, 1.5, 1.7)}


def section_targets(sections, npb, loud_db, name=None):
    """Notes per second for each section: npb x beats/second x song factor x a rising function of the
    section's energy, normalised so the song averages the nominal density. A build-up (lower energy than
    the drop after it) can never be denser than that drop: the function is monotone."""
    import numpy as np
    dur = np.array([x["b1"] - x["b0"] for x in sections])
    fl, am, ex = CONTRAST.get(name, (0.2, 1.3, 1.5))
    f = np.array([fl + am * x["e"] ** ex for x in sections])
    norm = float((f * dur).sum() / dur.sum()) or 1.0
    base = np.array([npb * x["bpm"] / 60.0 for x in sections]) * song_factor(loud_db)
    return [float(b * min(v / norm, 2.0 if name in CONTRAST else 1.6)) for b, v in zip(base, f)]


def section_index(sections):
    """Function: beat -> index of its section."""
    import bisect
    starts = [x["b0"] for x in sections]
    return lambda b: max(bisect.bisect_right(starts, b) - 1, 0)


def gap_cap(sections, base_cap):
    """Longest allowed note-free stretch at a beat: quiet sections are allowed to breathe."""
    at = section_index(sections)

    def cap(b):
        e = sections[at(b)]["e"]
        return base_cap * (2.0 if e < 0.25 else 1.5 if e < 0.45 else 1.0)
    return cap


def pick_onsets(env, env_t, tm, duration, steps, sections, targets, gap, rng, min_s=0.0):
    """Grid positions (in beats, 0 = first beat after the trim) chosen by onset strength, each section
    with its own note quota (targets = notes/second per section): the strongest onsets win inside a
    section, but a busy section with little energy cannot take more than its quota."""
    import bisect
    import numpy as np
    total_beats = float(tm.beat(duration))
    n_grid = int((total_beats - 2) * steps)
    ref = float(np.percentile(env, 98)) or 1.0
    at = section_index(sections)
    quota = [int(round(tg * (x["t1"] - x["t0"]))) for tg, x in zip(targets, sections)]
    cand = []
    for g in range(4 * steps, n_grid):                       # four beats of lead-in
        t = float(tm.time(g / steps))
        step = float(tm.time((g + 1) / steps)) - t
        lo, hi = np.searchsorted(env_t, [t - 0.4 * step, t + 0.4 * step])
        v = float(env[lo:max(hi, lo + 1)].max()) / ref if lo < len(env) else 0.0
        beat_pos = g / steps
        weight = 1.3 if beat_pos == int(beat_pos) else (1.15 if beat_pos * 2 == int(beat_pos * 2) else 1.0)
        cand.append((v * weight + rng.random() * 0.01, g / steps))
    cand.sort(reverse=True)
    taken, out, used = [], [], [0] * len(sections)
    for score, b in cand:
        if score < 0.15:
            break
        si = at(b)
        if used[si] >= quota[si]:
            continue
        i = bisect.bisect_left(taken, b)
        need = max(gap, tm.secs(b, min_s)) if min_s else gap          # also a least time between notes, in seconds
        if (i > 0 and b - taken[i - 1] < need - 1e-9) or (i < len(taken) and taken[i] - b < need - 1e-9):
            continue
        taken.insert(i, b)
        out.append((b, score))
        used[si] += 1
    out.sort()
    return out


def is_silent(a, b0, b1):
    """True when the audio between two beats (of the trimmed track) is near silence."""
    import numpy as np
    t0, t1 = float(a["tm"].time(b0)), float(a["tm"].time(b1))
    lo, hi = np.searchsorted(a["rms_t"], [t0, t1])
    seg = a["rms"][lo:max(hi, lo + 1)]
    return len(seg) > 0 and float(seg.mean()) < SILENCE * a["rms_ref"]


def snap(t, step):
    """Nearest 1/2 beat (whole beats when the difficulty places on beats only)."""
    q = 1.0 if step >= 2.0 else 0.5
    return round(t / q) * q


def fill_gaps(times, zones, end_beat, cap, step, min_gap, silent):
    """Light notes (every `step` beats) in the passages the onset pick left empty, so no stretch
    longer than cap(beat) stays note-free. Not inside a wall zone, not in a real silence."""
    edges = [4.0] + sorted(times) + [end_beat - 1.0]
    extra = []
    for a, b in zip(edges, edges[1:]):
        t = a
        while True:
            c = max(cap(t), cap(b - 0.01))      # a stretch that touches a quiet section may breathe like it
            if b - t <= c:
                break
            t = t + min(step, c)
            pos = snap(t, step)
            if (pos - a >= min_gap and b - pos >= min_gap and pos > 4.0
                    and not any(z0 <= pos <= z1 for z0, z1 in zones)
                    and not silent(pos - 1.0, pos + 1.0)):
                extra.append(pos)
                t = pos
    return extra


def gap_report(notes, walls, end_beat, cap, silent):
    """Note-free stretches longer than max_gap, each explained by a wall, a real silence or nothing
    ('unexplained' is what the check forbids). The intro before the first note and the outro are not gaps."""
    times = sorted({n["b"] for n in notes})
    longest, long_ = 0.0, []
    for a, b in zip(times, times[1:]):
        longest = max(longest, b - a)
        if b - a > max(cap(a), cap(b - 0.01)) + 1e-9:
            why = ("wall" if any(a - 1e-9 <= w["b"] <= b + 1e-9 for w in walls)
                   else "silence" if silent(a + 1.0, b - 1.0) else "unexplained")   # a note's ring-out is not music
            long_.append((a, b, why))
    return {"longest": longest, "long": long_, "unexplained": sum(1 for g in long_ if g[2] == "unexplained")}


def timbre_sim(a):
    """sim(b1, b2) -> cosine of the spectral shape just after two beats (level-independent): the same drum
    hit or stab again scores near 1, a different sound well below."""
    import numpy as np

    def vec(beat):
        t = float(a["tm"].time(beat))
        lo, hi = np.searchsorted(a["mel_t"], [t, t + 0.06])
        v = a["mel"][:, lo:max(hi, lo + 1)].mean(axis=1)
        v = v - v.mean()
        n = float(np.linalg.norm(v))
        return v / n if n else v
    return lambda b1, b2: float(np.dot(vec(b1), vec(b2)))


# Pattern variety from Hard up (Easy and Normal keep the plain alternating flow). jump = chance that a strong
# accent sends a hand to the far lane; cross = chance of a crossed double on the strongest accents;
# stream_min = notes in an evenly spaced run no slower than stream_s seconds per note before it is played as
# a stream; dot_s = streams faster than this
# (seconds between notes) use dot notes; double_e = lowest section energy where doubles may appear.
MIN_GAP_S = {"Easy": 0.45, "Normal": 0.30, "Hard": 0.21, "Expert": 0.15, "ExpertPlus": 0.125}   # least seconds between notes
STREAM_MAX = 10                                                   # notes in one stream at most
PATTERNS = {
    "Hard":       {"jump": 0.15, "cross": 0.00, "stream_min": 6, "stream_s": 0.22, "dot_s": None, "double_e": 0.60},
    "Expert":     {"jump": 0.25, "cross": 0.10, "stream_min": 5, "stream_s": 0.17, "dot_s": 0.12, "double_e": 0.55},
    "ExpertPlus": {"jump": 0.30, "cross": 0.15, "stream_min": 4, "stream_s": 0.16, "dot_s": 0.13, "double_e": 0.50},
}
GATE = {"repeat": 0.40, "jump": 0.45, "stream": 0.50, "cross": 0.60}      # section energy needed: calm stays calm


def make_notes(onsets, diag_chance, double_chance, rng, repeat=None, real=(), sim=None, tm=None, pat=None,
               energy_at=None):
    """Notes from the picked onsets: alternating hands, each hand swinging down/up in turn, plus (from Hard up,
    never in calm sections) same-direction repeats where the music repeats an accent, streams where the onsets
    form an evenly spaced run, jumps to the far lane on strong accents, doubles and crossed doubles.

    repeat (one REPEATS entry) lets a hand cut the SAME direction twice in a row (a reset swing between)
    but only where the music asks for it: log is a list of (previous beat, beat, trigger) for each one.
      accent  both cuts are strong onsets with the same sound (the same drum hit / stab again)
      motif   a pair of accents at an off-pulse distance that repeats a figure heard in both of the two bars before
      sync    a strong syncopated (off-beat) hit right after an on-beat note of that hand
    The two cuts must be at least reset_s seconds apart and at most max_beats beats.
    Returns (notes, repeat log, pattern counts)."""
    notes, log = [], []
    plog = {"streams": 0, "stream_notes": 0, "dots": 0, "doubles": 0, "crossed": 0, "jumps": 0}
    last = [-99.0, -99.0]                                    # last beat each hand played
    last_s = [0.0, 0.0]
    last_d = [1, 1]
    down = [True, True]                                      # that hand's next swing is a down swing
    run = [0, 0]                                             # repeats in a row, per hand
    lane_x = [1, 2]
    lo_x, hi_x = ((0, 2), (1, 3)) if pat else ((0, 1), (2, 3))
    strengths = sorted(s for _, s in onsets if s > 0.2)
    pct = lambda q: strengths[min(int(len(strengths) * q), len(strengths) - 1)] if strengths else 9.0
    strong = pct(0.75)
    top = pct(0.90)
    thr = None
    if repeat:
        thr = (pct(repeat["accent"]), pct(repeat["sync"]), repeat["reset_s"], repeat["max_beats"])
    realset = {round(b * 4) for b in real}
    energy = energy_at or (lambda b: 1.0)
    beats = [b for b, _ in onsets]

    # streams: runs of >= stream_min real onsets at an even spacing of at most half a beat, in energetic sections
    stream_at = {}
    if pat and pat.get("stream_min"):
        i = 0
        while i < len(onsets) - 1:
            j = i
            while (j - i < STREAM_MAX - 1 and j + 1 < len(onsets) and onsets[j + 1][1] > 0.2 and onsets[j][1] > 0.2
                   and 0.0 < float(tm.time(beats[j + 1])) - float(tm.time(beats[j])) <= pat["stream_s"]
                   and energy(beats[j]) >= GATE["stream"]
                   and (j == i or abs((beats[j + 1] - beats[j]) - (beats[j] - beats[j - 1])) <= 0.02)):
                j += 1
            if j - i + 1 >= pat["stream_min"]:
                for k in range(i, j + 1):
                    stream_at[k] = (i, k - i)
                plog["streams"] += 1
                plog["stream_notes"] += j - i + 1
            i = j + 2 if j - i + 1 >= pat["stream_min"] else max(j, i + 1)     # a note of rest between two streams

    def order(hand, x, b):
        """Red stays left of blue while the other hand has just played (no accidental crossing)."""
        o = 1 - hand
        if b - last[o] <= 1.0:
            if hand == HAND_RED and x >= lane_x[o]:
                x = max(lane_x[o] - 1, 0)
            elif hand == HAND_BLUE and x <= lane_x[o]:
                x = min(lane_x[o] + 1, 3)
        return x

    def trigger(hand, b, s):
        if not thr or s <= 0.2 or last[hand] < 0 or run[hand] >= repeat["run"] or energy(b) < GATE["repeat"]:
            return None
        pb, dt = last[hand], b - last[hand]
        acc, syn, reset_s, longest = thr
        reset = tm.secs(pb, reset_s) if tm is not None else reset_s * 2.0
        if not reset - 1e-9 <= dt <= longest + 1e-9 or round(pb * 4) not in realset:
            return None
        if s >= acc and last_s[hand] >= acc and sim and sim(pb, b) >= TIMBRE_SAME:
            return "accent"
        if (repeat["motif"] and s >= acc and last_s[hand] >= acc and abs(dt - round(dt)) > 1e-9   # an accented off-pulse figure ...
                and all(round((x - k) * 4) in realset for x in (pb, b) for k in (4.0, 8.0))):   # ... heard twice already
            return "motif"
        if s >= syn and abs(pb - round(pb)) < 1e-9 and abs(b * 2 - round(b * 2)) < 1e-9 and abs(b - round(b)) > 0.1:
            return "sync"
        return None

    def add(hand, b, s, d, x, y):
        notes.append({"b": round(b, 4), "x": x, "y": y, "a": 0, "c": hand, "d": d})
        lane_x[hand] = x
        last[hand], last_s[hand], last_d[hand] = b, s, d
        down[hand] = not down[hand]

    def place(hand, b, s, stream=None):
        if b - last[hand] > 4.0:
            down[hand] = True
        if stream is not None:
            run[hand] = 0
            d = 1 if down[hand] else 0
            dot = (pat.get("dot_s") and tm is not None and
                   float(tm.time(b)) - float(tm.time(max(last[1 - hand], last[hand]))) < pat["dot_s"])
            if dot:
                d = 8
                plog["dots"] += 1
            add(hand, b, s, d, 1 if hand == HAND_RED else 2, 0)
            return
        why = trigger(hand, b, s)
        if why:
            d = last_d[hand]                                 # same cut again
            log.append((last[hand], b, why))
            run[hand] += 1
            down[hand] = not down[hand]                      # ... so the swing after it flips back
        else:
            run[hand] = 0
            diag = rng.random() < diag_chance
            if down[hand]:
                d = (6, 7)[hand] if diag else 1
            else:
                d = (4, 5)[hand] if diag else 0
        x = min(max(lane_x[hand] + rng.choice((-1, 0, 0, 1)), lo_x[hand]), hi_x[hand])
        if (pat and s >= strong and b - last[hand] >= 1.0 and energy(b) >= GATE["jump"]
                and rng.random() < pat["jump"]):
            far = (0 if lane_x[hand] >= 1 else 2) if hand == HAND_RED else (3 if lane_x[hand] <= 2 else 1)
            if far != x:
                x = far
                plog["jumps"] += 1
        x = order(hand, x, b)
        add(hand, b, s, d, x, rng.choice((0, 0, 1)))

    prev_cross = -99.0
    for k, (b, s) in enumerate(onsets):
        hand = HAND_RED if last[HAND_RED] <= last[HAND_BLUE] else HAND_BLUE
        if k in stream_at:
            place(hand, b, s, stream=stream_at[k])
            continue
        e = energy(b)
        nxt = beats[k + 1] if k + 1 < len(beats) else 1e9
        if (pat and pat.get("cross") and s >= top and e >= GATE["cross"] and b - prev_cross >= 8.0 and nxt - b >= 1.0
                and b - max(last) >= 1.0 and rng.random() < pat["cross"]):
            for hand_, x_ in ((HAND_RED, 2), (HAND_BLUE, 1)):         # arms crossed: red on the right, blue on the left
                if b - last[hand_] > 4.0:
                    down[hand_] = True
                add(hand_, b, s, 1 if down[hand_] else 0, x_, 0)
                run[hand_] = 0
            prev_cross = b
            plog["crossed"] += 1
            continue
        dbl_ok = pat is None or e >= pat["double_e"]
        if s >= strong and dbl_ok and rng.random() < double_chance:
            place(HAND_RED, b, s)
            place(HAND_BLUE, b, s)
            if notes[-2]["x"] >= notes[-1]["x"]:                  # a double never crosses by accident
                notes[-2]["x"], notes[-1]["x"] = min(notes[-2]["x"], 1), max(notes[-1]["x"], 2)
                lane_x[HAND_RED], lane_x[HAND_BLUE] = notes[-2]["x"], notes[-1]["x"]
            plog["doubles"] += 1
        else:
            place(hand, b, s)
    return notes, log, plog


WALL_MARGIN = 0.5       # beats with no note before and after a wall
WALL_MIN, WALL_MAX = 1.5, 3.0
SILENCE = 0.06          # a beat is silent when its loudness is below this share of the loud passages
BOMB_LANE_GAP = 0.5     # beats: no note in the bomb's own lane this close
BOMB_NEAR_GAP = 0.25    # beats: nor in the lanes next to it


def make_walls(notes, end_beat, want, rng):
    """Walls only in the quiet stretches (no note for >= 2 margins + WALL_MIN beats): that is where the
    music breaks or builds. A wall never touches a note's time, so it can never block a lane or
    force a move while swinging. One at a time. Duck walls (head height, full width) or lean walls
    (two lanes wide, one side, so the other side stays free)."""
    if want <= 0 or len(notes) < 2:
        return []
    times = sorted({n["b"] for n in notes})
    gaps = []                                          # (gap length, start beat of the stretch)
    edges = [4.0] + times + [end_beat]
    for a, b in zip(edges, edges[1:]):
        room = b - a - 2 * WALL_MARGIN
        if a >= 8.0 and room >= WALL_MIN and b <= end_beat:
            gaps.append((room, a))
    gaps.sort(reverse=True)
    walls, used = [], []
    for room, a in gaps:
        if len(walls) >= want:
            break
        dur = min(room, WALL_MAX)
        dur = math.floor(dur * 4) / 4.0
        start = a + WALL_MARGIN
        if any(abs(start - u) < dur + 2.0 for u in used):
            continue
        used.append(start)
        if rng.random() < 0.5:
            wall = {"b": round(start, 4), "x": 0, "y": 2, "d": dur, "w": 4, "h": 3}      # duck
        else:
            wall = {"b": round(start, 4), "x": rng.choice((0, 2)), "y": 0, "d": dur, "w": 2, "h": 5}  # lean
        walls.append(wall)
    walls.sort(key=lambda w: w["b"])
    return walls


BOMB_CELLS = ((0, 1), (0, 2), (3, 1), (3, 2), (1, 0), (2, 0))      # outer lanes, or the floor row: never eye level in the middle


def on_swing_path(notes, b, x, y, reach=0.75):
    """True when a hand travels past cell (x, y) at beat b: the straight line between its notes before and after."""
    for hand in (0, 1):
        before = [n for n in notes if n["c"] == hand and n["b"] <= b]
        after = [n for n in notes if n["c"] == hand and n["b"] > b]
        if not before or not after:
            continue
        p, q = before[-1], after[0]
        vx, vy = q["x"] - p["x"], q["y"] - p["y"]
        L = vx * vx + vy * vy
        t = 0.0 if not L else max(0.0, min(1.0, ((x - p["x"]) * vx + (y - p["y"]) * vy) / L))
        if ((p["x"] + t * vx - x) ** 2 + (p["y"] + t * vy - y) ** 2) ** 0.5 < reach:
            return True
    return False


def make_bombs(notes, walls, end_beat, want, rng):
    """Sparse bombs in lanes the hands are not using: nothing within BOMB_NOTE_GAP beats in the bomb's
    lane (and the lanes next to it, closer in time), not inside a wall, at least 2 beats from the previous bomb."""
    if want <= 0 or not notes:
        return []
    cells = []
    for _ in range(want * 400):
        b = round(rng.uniform(8.0, end_beat - 2.0) * 4) / 4.0
        x, y = rng.choice(BOMB_CELLS)
        if any(abs(n["b"] - b) < (BOMB_LANE_GAP if n["x"] == x else BOMB_NEAR_GAP) + 1e-9 and abs(n["x"] - x) <= 1
               for n in notes):
            continue
        if any(w["b"] - 0.5 <= b <= w["b"] + w["d"] + 0.5 for w in walls):
            continue
        if on_swing_path(notes, b, x, y):
            continue
        if any(abs(b - c[0]) < 2.0 for c in cells):
            continue
        cells.append((b, x, y))
        if len(cells) >= want:
            break
    return [{"b": b, "x": x, "y": y} for b, x, y in sorted(cells)]


def difficulty_file(notes, regions, walls=(), bombs=()):
    d = {"version": "3.0.0", "bpmEvents": [{"b": round(b0, 4), "m": round(m, 5)} for b0, _, m in regions],
         "colorNotes": notes}
    for key in V3_EMPTY:
        d[key] = []
    d["obstacles"] = list(walls)
    d["bombNotes"] = list(bombs)
    d["basicEventTypesWithKeywords"] = {"d": []}
    d["useNormalEventsAsCompatibleEvents"] = False
    return d


# ------------------------------------------------------------------ level folder
def build_info(title, artist, bpm, duration, audio_name):
    maps = [{"_difficulty": n, "_difficultyRank": r, "_beatmapFilename": n + ".dat",
             "_noteJumpMovementSpeed": njs, "_noteJumpStartBeatOffset": 0.0}
            for n, r, _, _, _, njs, _, _, _, _, _, _ in DIFFICULTIES]
    return {"_version": "2.0.0", "_songName": title, "_songSubName": "", "_songAuthorName": artist,
            "_levelAuthorName": "AtriHord", "_beatsPerMinute": round(bpm, 5), "_songTimeOffset": 0.0,
            "_shuffle": 0.0, "_shufflePeriod": 0.0, "_previewStartTime": round(duration * 0.3, 2),
            "_previewDuration": 10.0, "_songFilename": audio_name, "_coverImageFilename": "cover.png",
            "_environmentName": "WeaveEnvironment", "_allDirectionsEnvironmentName": "GlassDesertEnvironment",
            "_difficultyBeatmapSets": [{"_beatmapCharacteristicName": "Standard", "_difficultyBeatmaps": maps}]}


def tempo_regions(tm, phase, samples, min_beats=2.0):
    """Regions of the TRIMMED audio: [(start beat, end beat, bpm)]. The last one ends where the audio does;
    stubs shorter than min_beats are merged into their neighbour."""
    end_beat = float(tm.beat(phase + samples / SAMPLE_RATE))
    regs = [list(r) for r in tm.regions(end_beat)]
    out = []
    for r in regs:
        if out and r[1] - r[0] < min_beats:
            out[-1][1] = r[1]
        else:
            out.append(r)
    if len(out) > 1 and out[0][1] - out[0][0] < min_beats:
        out[1][0] = out[0][0]
        out.pop(0)
    for r in out:
        r[2] = 60.0 * (r[1] - r[0]) / float(tm.time(r[1]) - tm.time(r[0]))
    merged = [out[0]]
    for r in out[1:]:
        if abs(r[2] - merged[-1][2]) < 0.002 * merged[-1][2]:            # the same tempo: one region
            merged[-1][1] = r[1]
        else:
            merged.append(r)
    for r in merged:
        r[2] = 60.0 * (r[1] - r[0]) / float(tm.time(r[1]) - tm.time(r[0]))
    return [tuple(r) for r in merged]


def build_bpminfo(samples, tm, phase):
    regions = tempo_regions(tm, phase, samples)
    out = []
    for i, (b0, b1, _) in enumerate(regions):
        s0 = 0 if i == 0 else int(round((float(tm.time(b0)) - phase) * SAMPLE_RATE))
        s1 = samples if i == len(regions) - 1 else int(round((float(tm.time(b1)) - phase) * SAMPLE_RATE))
        out.append({"_index": i, "_startSampleIndex": s0, "_endSampleIndex": s1,
                    "_startBeat": round(b0, 3), "_endBeat": round(b1, 3)})
    return {"_version": "1.0.0", "_songSampleCount": samples, "_songFrequency": SAMPLE_RATE, "_regions": out}


def safe_name(s):
    return re.sub(r'[\\/:*?"<>|]+', "_", s).strip(" .") or "level"


def generate(src, out_dir, audio_format="ogg", name=None, title=None, artist=None, cover=None, seed=1, flat=False):
    """Write one level folder; returns (folder, stats). Nested (default): out_dir/atrihord/<name>/, which
    the game shows as its own folder and which one rsync --delete-after can own. flat: out_dir/atrihord-<name>/."""
    import soundfile
    t_tag, a_tag = probe_tags(src)
    base = os.path.splitext(os.path.basename(src))[0]
    title, artist = title or t_tag or base, artist or a_tag or "Unknown"
    slug = safe_name(name or "%s-%s" % (artist, title)).lower().replace(" ", "-")
    folder = os.path.join(out_dir, "atrihord-" + slug) if flat else os.path.join(out_dir, "atrihord", slug)
    os.makedirs(folder, exist_ok=True)
    a = analyse(src)
    audio_name = "song." + audio_format
    write_audio(src, os.path.join(folder, audio_name), a["phase"], audio_format)
    info = soundfile.info(os.path.join(folder, audio_name))
    if info.samplerate != SAMPLE_RATE:
        raise RuntimeError("audio came out at %d Hz" % info.samplerate)
    samples, duration = info.frames, info.frames / info.samplerate
    cover_kind = write_cover(src, cover, os.path.join(folder, "cover.png"))
    tm = a["tm"]
    regions = tempo_regions(tm, a["phase"], samples)
    stats = {"sections": a["sections"], "loud_db": a["loud_db"], "bpm": a["bpm"], "phase": a["phase"], "duration": duration, "beats_tracked": a["beats"],
             "tempo_regions": regions,
             "beat_spread_ms": a["beat_spread"] * 1000, "cover": cover_kind, "notes": {}}
    sim = timbre_sim(a)
    for name_, rank, nps, steps, gap, njs, diag, dbl, walls_pm, bombs_pm, max_gap, fill_step in DIFFICULTIES:
        rng = random.Random("%s|%s|%d" % (base, name_, seed))
        env_phase = a["phase"]
        targets = section_targets(a["sections"], nps, a["loud_db"], name_)
        onsets = pick_onsets(a["env"], a["env_t"], tm, a["duration"], steps, a["sections"], targets, gap, rng,
                             MIN_GAP_S[name_])
        end_beat = regions[-1][1]
        onsets = [(b, s) for b, s in onsets if 4 <= b <= end_beat - 1]
        minutes = duration / 60.0
        silent = lambda b0, b1: is_silent(a, b0, b1)
        walls = make_walls([{"b": b} for b, _ in onsets], end_beat, int(round(walls_pm * minutes)), rng)
        zones = [(w["b"] - WALL_MARGIN, w["b"] + w["d"] + WALL_MARGIN) for w in walls]
        cap = gap_cap(a["sections"], max_gap)
        extra = fill_gaps([b for b, _ in onsets], zones, end_beat, cap, fill_step, gap, silent)
        real = [b for b, _ in onsets]
        onsets = sorted(onsets + [(b, 0.2) for b in extra])
        at_sec = section_index(a["sections"])
        notes, rlog, plog = make_notes(onsets, diag, dbl, rng, REPEATS.get(name_), real, sim, tm, PATTERNS.get(name_),
                                       lambda b: a["sections"][at_sec(b)]["e"])
        stats.setdefault("patterns", {})[name_] = plog
        stats.setdefault("repeat_log", {})[name_] = rlog
        stats.setdefault("repeats", {})[name_] = {k: sum(1 for x in rlog if x[2] == k) for k in ("accent", "motif", "sync")}
        bombs = make_bombs(notes, walls, end_beat, int(round(bombs_pm * minutes)), rng)
        stats.setdefault("gaps", {})[name_] = gap_report(notes, walls, end_beat, cap, silent)
        stats.setdefault("filled", {})[name_] = len(extra)
        stats["notes"][name_] = len(notes)
        at = section_index(a["sections"])
        per = [0] * len(a["sections"])
        for n in notes:
            per[at(n["b"])] += 1
        stats.setdefault("section_nps", {})[name_] = [
            c / max(x["t1"] - x["t0"], 1e-6) for c, x in zip(per, a["sections"])]
        stats.setdefault("section_targets", {})[name_] = targets
        stats.setdefault("walls", {})[name_] = len(walls)
        stats.setdefault("bombs", {})[name_] = len(bombs)
        with open(os.path.join(folder, name_ + ".dat"), "w", encoding="utf-8") as f:
            json.dump(difficulty_file(notes, regions, walls, bombs), f, separators=(",", ":"))
    with open(os.path.join(folder, "Info.dat"), "w", encoding="utf-8") as f:
        json.dump(build_info(title, artist, regions[0][2], duration, audio_name), f, indent=2)
    with open(os.path.join(folder, "BPMInfo.dat"), "w", encoding="utf-8") as f:
        json.dump(build_bpminfo(samples, tm, a["phase"]), f, indent=2)
    problems = validate_level(folder)
    if problems:
        raise RuntimeError("generated level is invalid: " + "; ".join(problems))
    return folder, stats


# ------------------------------------------------------------------ validation
def validate_level(folder):
    """Schema and timing checks of a level folder; returns a list of problems (empty = fine)."""
    bad = []

    def load(name):
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError) as e:
            bad.append("%s unreadable: %s" % (name, e))
            return None
    info = load("Info.dat")
    bpmi = load("BPMInfo.dat")
    if not info or not bpmi:
        return bad
    if info.get("_version") != "2.0.0":
        bad.append("Info _version %r" % info.get("_version"))
    for key in ("_songName", "_songAuthorName", "_beatsPerMinute", "_songFilename", "_coverImageFilename",
                "_environmentName", "_difficultyBeatmapSets"):
        if key not in info:
            bad.append("Info missing " + key)
    bpm = info.get("_beatsPerMinute") or 0
    if not 40 <= bpm <= 400:
        bad.append("bpm %r out of range" % bpm)
    for f in (info.get("_songFilename"), info.get("_coverImageFilename")):
        if f and not os.path.isfile(os.path.join(folder, f)):
            bad.append("missing file " + str(f))
    samples = bpmi.get("_songSampleCount", 0)
    if bpmi.get("_songFrequency") != SAMPLE_RATE or samples <= 0:
        bad.append("BPMInfo frequency/sample count")
    regions = bpmi.get("_regions") or []
    if not regions or regions[0].get("_startSampleIndex") != 0 or regions[-1].get("_endSampleIndex") != samples:
        bad.append("BPMInfo regions do not cover 0..%s" % samples)
    for r in regions:
        if not r.get("_endBeat", 0) > r.get("_startBeat", 0):
            bad.append("BPMInfo region beats")
    song_beats = float(regions[-1].get("_endBeat", 0)) if regions else 0.0
    for r0, r1 in zip(regions, regions[1:]):
        if r0.get("_endSampleIndex") != r1.get("_startSampleIndex") or abs(r0.get("_endBeat", 0) - r1.get("_startBeat", 0)) > 1e-6:
            bad.append("BPMInfo regions %s/%s are not contiguous" % (r0.get("_index"), r1.get("_index")))
    region_bpm = []
    for r in regions:
        secs = (r.get("_endSampleIndex", 0) - r.get("_startSampleIndex", 0)) / SAMPLE_RATE
        region_bpm.append((r.get("_startBeat", 0), 60.0 * (r.get("_endBeat", 0) - r.get("_startBeat", 0)) / secs if secs > 0 else 0))
    if region_bpm and abs(region_bpm[0][1] - bpm) > 0.01 * max(bpm, 1):
        bad.append("Info bpm %.3f != first BPMInfo region %.3f" % (bpm, region_bpm[0][1]))
    sets = info.get("_difficultyBeatmapSets") or []
    for s in sets:
        for dm in s.get("_difficultyBeatmaps", []):
            fn = dm.get("_beatmapFilename")
            d = load(fn) if fn else None
            if d is None:
                continue
            tag = fn + ": "
            if d.get("version") != "3.0.0":
                bad.append(tag + "version %r" % d.get("version"))
            ev = d.get("bpmEvents") or []
            if len(ev) != len(region_bpm) or any(abs(e.get("b", -1) - rb) > 1e-3 or abs(e.get("m", 0) - rm) > 0.01 * max(rm, 1)
                                                for e, (rb, rm) in zip(ev, region_bpm)):
                bad.append(tag + "bpmEvents do not match the BPMInfo regions")
            for key in ("bpmEvents", "colorNotes", "bombNotes", "obstacles"):
                if not isinstance(d.get(key), list):
                    bad.append(tag + "missing list " + key)
            last = -1.0
            for n in d.get("colorNotes", []):
                if set(n) != {"b", "x", "y", "a", "c", "d"}:
                    bad.append(tag + "note keys %s" % sorted(n))
                    break
                if not (0 <= n["x"] <= 3 and 0 <= n["y"] <= 2 and n["c"] in (0, 1) and 0 <= n["d"] <= 8):
                    bad.append(tag + "note out of range %s" % n)
                    break
                if n["b"] < last:
                    bad.append(tag + "notes not sorted at beat %s" % n["b"])
                    break
                last = n["b"]
                if not 0 <= n["b"] <= song_beats:
                    bad.append(tag + "note at beat %s outside the song (%.1f beats)" % (n["b"], song_beats))
                    break
            if not d.get("colorNotes"):
                bad.append(tag + "no notes")
            bad.extend(tag + m for m in validate_hazards(d, song_beats))
            if ev:
                def to_s(beat, ev=ev):
                    t, lb, lm = 0.0, 0.0, ev[0]["m"]
                    for e_ in ev[1:]:
                        if e_["b"] >= beat:
                            break
                        t += (e_["b"] - lb) * 60.0 / lm
                        lb, lm = e_["b"], e_["m"]
                    return t + (beat - lb) * 60.0 / lm
                bad.extend(tag + m for m in validate_playability(d, fn[:-4], to_s))
    return bad


SWING = {0: (0, 1), 1: (0, -1), 2: (-1, 0), 3: (1, 0), 4: (-1, 1), 5: (1, 1), 6: (-1, -1), 7: (1, -1)}
MIN_RESET_S = {"Hard": 0.45, "Expert": 0.36, "ExpertPlus": 0.30}      # same swing direction again: least time between


def validate_playability(d, name, secs):
    """Things that look fine in a file but are not playable. secs(beat) -> seconds. Per difficulty:
      reset      a hand cuts in the SAME direction twice (swing vectors continue) closer than the reset time
                 of that difficulty (Easy/Normal never; a dot note is exempt)
      travel     a hand jumps two lanes or more in under 0.18 s
      vision     a bomb at eye level in a middle lane within a beat before a note
      bomb path  a bomb sits on the straight line a hand travels between two of its notes, while it travels
    Walls over notes are checked in validate_hazards."""
    bad = []
    notes = sorted(d.get("colorNotes", []), key=lambda n: n["b"])
    bombs = d.get("bombNotes", [])
    need = MIN_RESET_S.get(name, 0.6)
    for hand in (0, 1):
        mine = [n for n in notes if n["c"] == hand]
        for a, b in zip(mine, mine[1:]):
            dt = secs(b["b"]) - secs(a["b"])
            if dt <= 1e-9:
                bad.append("hand %d: two notes at beat %s" % (hand, b["b"]))
                continue
            if a["d"] in SWING and b["d"] in SWING and dt < need - 1e-9 and                     SWING[a["d"]][0] * SWING[b["d"]][0] + SWING[a["d"]][1] * SWING[b["d"]][1] > 0:
                bad.append("hand %d cuts the same way twice within %.2f s at beat %s (needs %.2f)" % (hand, dt, b["b"], need))
            if abs(a["x"] - b["x"]) >= 2 and dt < 0.18:
                bad.append("hand %d travels %d lanes in %.2f s at beat %s" % (hand, abs(a["x"] - b["x"]), dt, b["b"]))
            for bm in bombs:
                if a["b"] < bm["b"] < b["b"]:
                    px, py, qx, qy, rx, ry = a["x"], a["y"], b["x"], b["y"], bm["x"], bm["y"]
                    vx, vy = qx - px, qy - py
                    L = vx * vx + vy * vy
                    t = 0.0 if not L else max(0.0, min(1.0, ((rx - px) * vx + (ry - py) * vy) / L))
                    if ((px + t * vx - rx) ** 2 + (py + t * vy - ry) ** 2) ** 0.5 < 0.75:
                        bad.append("bomb %s lies on the path of hand %d from beat %s to %s" % (bm["b"], hand, a["b"], b["b"]))
    for bm in bombs:
        if bm["x"] in (1, 2) and bm["y"] >= 1 and any(0 < n["b"] - bm["b"] <= 1.0 for n in notes):
            bad.append("bomb %s blocks the view in a middle lane at eye level" % bm["b"])
    return bad



def validate_hazards(d, song_beats):
    """Walls and bombs of one difficulty: shapes, sane durations, one wall at a time, dodgeable, and
    clear of every note (see make_walls / make_bombs for the rules they are built under)."""
    bad = []
    notes, walls, bombs = d.get("colorNotes", []), d.get("obstacles", []), d.get("bombNotes", [])
    for w in walls:
        if set(w) != {"b", "x", "y", "d", "w", "h"}:
            bad.append("wall keys %s" % sorted(w))
            continue
        if not (0 <= w["x"] <= 3 and w["w"] >= 1 and w["x"] + w["w"] <= 4 and 0 <= w["y"] <= 2 and 1 <= w["h"] <= 5):
            bad.append("wall shape %s" % w)
        if not WALL_MIN <= w["d"] <= 6.0:
            bad.append("wall duration %s" % w["d"])
        if not 0 <= w["b"] and w["b"] + w["d"] <= song_beats:
            bad.append("wall outside the song %s" % w)
        duck = w["y"] == 2 and w["x"] == 0 and w["w"] == 4
        lean = w["y"] == 0 and w["h"] == 5 and w["w"] == 2 and w["x"] in (0, 2)
        if not (duck or lean):
            bad.append("wall is not a duck or lean wall (not dodgeable): %s" % w)
        for n in notes:
            if w["b"] - WALL_MARGIN + 1e-9 < n["b"] < w["b"] + w["d"] + WALL_MARGIN - 1e-9:
                bad.append("note at beat %s inside wall %s (+ margin)" % (n["b"], w["b"]))
                break
    ws = sorted(walls, key=lambda w: w.get("b", 0))
    for a, b in zip(ws, ws[1:]):
        if b["b"] < a["b"] + a["d"] + 1.0:
            bad.append("walls %s and %s overlap or leave no room" % (a["b"], b["b"]))
    seen = set()
    last = -99.0
    for bm in sorted(bombs, key=lambda x: x.get("b", 0)):
        if set(bm) != {"b", "x", "y"}:
            bad.append("bomb keys %s" % sorted(bm))
            continue
        if not (0 <= bm["x"] <= 3 and 0 <= bm["y"] <= 2 and 0 <= bm["b"] <= song_beats):
            bad.append("bomb out of range %s" % bm)
        if (bm["b"], bm["x"], bm["y"]) in seen or any(n["b"] == bm["b"] and n["x"] == bm["x"] and n["y"] == bm["y"] for n in notes):
            bad.append("bomb on top of a note or a bomb %s" % bm)
        seen.add((bm["b"], bm["x"], bm["y"]))
        if any(abs(n["b"] - bm["b"]) < (BOMB_LANE_GAP if n["x"] == bm["x"] else BOMB_NEAR_GAP) - 1e-9
               and abs(n["x"] - bm["x"]) <= 1 for n in notes):
            bad.append("bomb %s too close to a note" % bm)
        if any(w["b"] - 0.5 <= bm["b"] <= w["b"] + w["d"] + 0.5 for w in walls):
            bad.append("bomb %s inside a wall" % bm)
        if bm["b"] - last < 2.0 - 1e-9:
            bad.append("bombs %s and %s closer than 2 beats" % (last, bm["b"]))
        last = bm["b"]
    return bad[:6]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("audio")
    ap.add_argument("--out", required=True)
    ap.add_argument("--audio-format", choices=("ogg", "wav"), default="ogg")
    ap.add_argument("--name")
    ap.add_argument("--title")
    ap.add_argument("--artist")
    ap.add_argument("--cover")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--flat", action="store_true", help="out/atrihord-<name>/ instead of out/atrihord/<name>/")
    a = ap.parse_args(argv)
    folder, st = generate(a.audio, a.out, a.audio_format, a.name, a.title, a.artist, a.cover, a.seed, a.flat)
    print("level:", folder)
    print("bpm %.3f  first beat at %.3fs (trimmed)  %.1fs  %d beats tracked, spread %.1f ms  cover: %s"
          % (st["bpm"], st["phase"], st["duration"], st["beats_tracked"], st["beat_spread_ms"], st["cover"]))
    if len(st["tempo_regions"]) > 1:
        print("tempo regions:", ", ".join("%.0f-%.0f @%.1f" % r for r in st["tempo_regions"][:12]))
    print("notes:", ", ".join("%s %d (%.1f/s)" % (k, v, v / st["duration"]) for k, v in st["notes"].items()))
    print("same-direction repeats (accent/motif/sync):", {k: tuple(v.values()) for k, v in st["repeats"].items()})
    print("walls:", st["walls"], " bombs:", st["bombs"], " filled:", st["filled"])
    for k, g in st["gaps"].items():
        print("  gaps %-10s longest %.2f beats, %d over the cap: %s" % (
            k, g["longest"], len(g["long"]), ", ".join("%.0f-%.0f %s" % x for x in g["long"][:6]) or "-"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
