"""Where a song's other videos start, compared with the song (merge follow-up,
user 2026-11-28: "go with a shift").

A song that absorbed a duplicate in song_merge.py can have the duplicate's
VIDEO as well. That video is another upload: its cut may start a few seconds
earlier or later than the audio the song plays (a visualiser's intro, a trimmed
end). The music page's Song | Video switch keeps the place by time, so without
a correction the two would jump by that difference.

measure() lines the song's audio up with the video's audio track and returns
the offset in seconds: the video's time at a point is the song's time there
plus the offset. It is the lag of the best match of the two tracks' attack
patterns (the rise of the log loudness, 10 ms frames; the same view that
song_content_dedup.py takes, a loudness change moves it little), searched
within MAX_SHIFT seconds; None when the match is not clear, because a guessed
offset is worse than none.

video_offsets.json holds {"root:video path": seconds | null}. null: measured,
no clear match; the page does not offer that video. A video that is the song's
own (found by its id or its file name) has no entry and an offset of 0.
"""
from __future__ import annotations

import json
import os
import subprocess

import numpy as np

FILE_NAME = "video_offsets.json"
RATE = 8000
FRAME = 80                      # 10 ms
SECONDS = 240                   # enough to pin the shift down
MAX_SHIFT = 25.0                # seconds either way
MIN_PEAK = 0.45                 # normalised correlation of the best lag
MIN_LEAD = 1.25                 # ... over the best one more than 0.3 s away


def _attacks(path):
    """The track's attack pattern, or None when it will not decode."""
    try:
        out = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-t", str(SECONDS), "-i", path,
                              "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
                             capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0 or len(out.stdout) < RATE * 4:
        return None
    pcm = np.frombuffer(out.stdout, dtype="<i2").astype(np.float32)
    n = len(pcm) // FRAME
    env = np.abs(pcm[:n * FRAME].reshape(n, FRAME)).mean(axis=1)
    d = np.maximum(np.diff(np.log1p(env)), 0)
    return d - d.mean()


def lag_of(a, b, max_shift=MAX_SHIFT):
    """(seconds, peak, lead): the shift that carries `b` onto `a` (a's time =
    b's time + seconds), how well they match there (0..1) and by how much it
    beats the best match elsewhere."""
    dt = FRAME / RATE
    size = 1 << (len(a) + len(b)).bit_length()
    cc = np.fft.irfft(np.fft.rfft(a, size) * np.conj(np.fft.rfft(b, size)), size)
    norm = float(np.linalg.norm(a) * np.linalg.norm(b)) or 1.0
    reach = int(max_shift / dt)
    lags = np.arange(-reach, reach + 1)
    vals = cc[lags % size] / norm
    best = int(vals.argmax())
    peak = float(vals[best])
    far = np.abs(lags - lags[best]) > int(0.3 / dt)
    second = float(vals[far].max()) if far.any() else 0.0
    lead = peak / second if second > 1e-9 else 99.0
    return float(lags[best] * dt), peak, lead


def measure(song_path, video_path):
    """The video's offset against the song in seconds (video time = song time
    + offset), or None when the two cannot be lined up clearly."""
    a, b = _attacks(song_path), _attacks(video_path)
    if a is None or b is None:
        return None
    lag, peak, lead = lag_of(a, b)
    if peak < MIN_PEAK or lead < MIN_LEAD:
        return None
    return round(-lag, 2)           # a (song) at b (video) + lag  =>  video = song - lag


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, path)


def pending(songs, known):
    """[(song, (root, rel))] - the videos a song holds besides its own that
    have not been measured."""
    out = []
    for s in songs:
        videos = s.get("videos") or []
        for v in videos[s.get("own_videos", len(videos)):]:
            if "%s:%s" % (v[0], v[1]) not in known:
                out.append((s, (v[0], v[1])))
    return out


def update(songs, roots, path, busy=None, log=None):
    """Measures every unmeasured extra video and stores the results. Returns
    how many were added; stops early when busy() says a download started."""
    log = log or (lambda m: None)
    data = load(path)
    added = 0
    for s, (vr, vp) in pending(songs, data):
        if busy and busy():
            break
        if s["root"] not in roots or vr not in roots:
            continue
        off = measure(os.path.join(roots[s["root"]], s["path"]), os.path.join(roots[vr], vp))
        data["%s:%s" % (vr, vp)] = off
        added += 1
        log(f"video offset: {vp} against {s['path']}: {off}")
        if added % 10 == 0:
            _save(path, data)               # a restart must not lose the hour's work
    if added:
        _save(path, data)
    return added
