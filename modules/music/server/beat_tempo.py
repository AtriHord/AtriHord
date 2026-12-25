"""Tempo of a song: the beat tracking and grid fit that beatsaber_gen.py uses,
in one place, for the music library's BPM pass (music_tempo.py) as well.

The steps are beatsaber_gen.analyse() cut out as functions, with the same
numbers (22.05 kHz mono, librosa beat_track over hop 512/256 x start 100/128/150
keeping the steadiest run, a least-squares grid through the tracked beats, the
grid then refined on the onset envelope's low band): Boundless fits 170.006 bpm
with 3 ms drift. beatsaber_gen.analyse() can call these functions instead of
its own copy; the results are identical.

Needs librosa + numpy, and ffmpeg for decoding. No import from the server.
"""
import json
import subprocess
import sys

SAMPLE_RATE = 22050
FOLD_LOW, FOLD_HIGH = 90.0, 190.0      # tempo is reported inside this octave pair
# A song counts as changing tempo when its fastest and slowest 20 s windows
# differ by more than TEMPO_CHANGE (a share of the tempo), over at least
# CHANGE_MIN_WINDOWS windows.
WINDOW_SECONDS = 20.0
TEMPO_CHANGE = 0.06
CHANGE_MIN_WINDOWS = 4


def decode_mono(path, sr=SAMPLE_RATE, max_seconds=None, nice=False):
    """float32 mono samples of the file's first audio stream."""
    import numpy as np
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(sr)]
    if max_seconds:
        cmd += ["-t", str(max_seconds)]
    cmd += ["-f", "f32le", "-"]
    if nice:
        cmd = ["nice", "-n", "15"] + cmd
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode:
        raise RuntimeError("ffmpeg failed: %s" % p.stderr.decode("utf-8", "replace")[-300:])
    return np.frombuffer(p.stdout, dtype="<f4")


def track_beats(y, sr=SAMPLE_RATE, hops=(512, 256), starts=(100, 128, 150)):
    """Beat times (seconds) of the steadiest of several beat_track runs - a
    tracker can lock onto 3:2 of the true tempo - or None when none finds 8."""
    import librosa
    import numpy as np
    best = None
    for hop in hops:
        for start in starts:
            _, frames = librosa.beat.beat_track(y=y, sr=sr, hop_length=hop, start_bpm=start)
            times = librosa.frames_to_time(frames, sr=sr, hop_length=hop)
            if len(times) < 8:
                continue
            iv = np.diff(times)
            rel = float(np.std(iv) / np.median(iv))
            if best is None or rel < best[0] - 1e-4:
                best = (rel, times)
    return None if best is None else best[1]


def fold_bpm(bpm):
    while bpm < FOLD_LOW:
        bpm *= 2
    while bpm > FOLD_HIGH:
        bpm /= 2
    return bpm


def fit_grid(times):
    """(bpm, intercept, residual seconds): the drift-free grid through all
    tracked beats - bpm folded into 90..190, the first grid line's time, and
    the rms distance of the beats from the grid."""
    import numpy as np
    period = float(np.median(np.diff(times)))
    k = np.round((times - times[0]) / period)
    slope, icpt = np.polyfit(k, times, 1)
    resid = float(np.sqrt(np.mean((times - (icpt + slope * k)) ** 2)))
    return fold_bpm(60.0 / slope), float(icpt), resid


def refine_grid(env, env_t, bpm, phase, duration):
    """The beat tracker's tempo is only good to ~1-2 %, which drifts seconds
    over a song: search the tempo (+-3 %) and phase that put the most onset
    energy on the grid lines. -> (bpm, phase)."""
    import numpy as np

    def score(b, ph):
        period = 60.0 / b
        t = ph + period * np.arange(int((duration - ph) / period))
        return float(np.interp(t, env_t, env).sum())

    def search(centre, width, n_bpm, n_ph):
        best = (-1.0, centre, 0.0)
        for b in np.linspace(centre - width, centre + width, n_bpm):
            for ph in np.linspace(0, 60.0 / b, n_ph, endpoint=False):
                sc = score(b, ph)
                if sc > best[0]:
                    best = (sc, b, ph)
        return best
    _, b1, p1 = search(bpm, bpm * 0.03, 121, 48)
    _, b2, p2 = search(b1, 0.12, 49, 96)
    return b2, float(p2 % (60.0 / b2))


def onset_fit_envelope(y, sr=SAMPLE_RATE, hop=128):
    """(fit, env_t): what the grid is fitted to - mostly the kick (low band),
    a little of the full onset strength."""
    import librosa
    import numpy as np
    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    env_t = librosa.frames_to_time(np.arange(len(env)), sr=sr, hop_length=hop)
    low = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop, fmax=250, n_mels=24)
    fit = low / (np.percentile(low, 98) or 1.0) + 0.3 * env / (np.percentile(env, 98) or 1.0)
    return fit, env, env_t


def local_tempos(env, env_t, sr, hop, bpm):
    """Tempo (bpm, folded into the octave next to `bpm`) in each 20 s window
    of the onset envelope, 10 s apart: what shows a song whose tempo moves. The
    beat tracker cannot: it holds one tempo through the song (that is what
    makes its grid usable for a level). [] for a short track."""
    import librosa
    import numpy as np
    win = int(WINDOW_SECONDS * sr / hop)
    step = win // 2
    out = []
    for a in range(0, len(env) - win + 1, step):
        t = float(librosa.feature.rhythm.tempo(onset_envelope=env[a:a + win], sr=sr, hop_length=hop,
                                               start_bpm=bpm, max_tempo=300)[0])
        while t < bpm * 0.75:
            t *= 2
        while t > bpm * 1.5:
            t /= 2
        out.append(t)
    return out


def grid_contrast(fit, env_t, bpm, phase, duration):
    """How much stronger the onset envelope is on the grid lines than on
    average: ~1 for noise, 2-4 for music with a beat."""
    import numpy as np
    period = 60.0 / bpm
    t = phase + period * np.arange(int((duration - phase) / period))
    return float(np.interp(t, env_t, fit).mean() / (fit.mean() or 1.0))


def tempo_of_samples(y, sr=SAMPLE_RATE):
    """{bpm, conf, changes, lo, hi, beats} for mono samples `y`, or None when
    no steady beat is found.

    conf (0..1): how sure the beat is. Two things must hold: the tracked
    beats sit on ONE grid (the length of the mean of their phases against the
    final grid, 1 = every beat on a grid line) and the music is stronger on
    that grid than elsewhere (contrast 1 = no better than chance, 2.5+ =
    clearly a beat). conf = phases x min(1, (contrast - 1) / 1.5). Measured on
    eight library songs: 0.98 for a steady 150 bpm track, 0.17 for an
    orchestral theme, noise ~0.1.
    changes: the tempo moves by more than TEMPO_CHANGE between 20 s windows
    (the outer fifth of the windows ignored: an estimate that lands on 4:3 of the tempo is noise); then lo..hi is the range, else both are the bpm."""
    import numpy as np
    times = track_beats(y, sr)
    if times is None:
        return None
    bpm, icpt, _resid = fit_grid(times)
    fit, env, env_t = onset_fit_envelope(y, sr)
    bpm, phase = refine_grid(fit, env_t, bpm, icpt % (60.0 / bpm), len(y) / sr)
    local = sorted(local_tempos(env, env_t, sr, 128, bpm))
    lo, hi = bpm, bpm
    changes = False
    if len(local) >= CHANGE_MIN_WINDOWS:
        trim = len(local) // 5
        core = local[trim:len(local) - trim] or local
        lo, hi = core[0], core[-1]
        changes = (hi - lo) / bpm > TEMPO_CHANGE
    r = float(abs(np.mean(np.exp(2j * np.pi * (times - phase) / (60.0 / bpm)))))
    contrast = grid_contrast(fit, env_t, bpm, phase, len(y) / sr)
    conf = r * max(0.0, min(1.0, (contrast - 1.0) / 1.5))
    return {"bpm": round(float(bpm), 2), "conf": round(conf, 2), "changes": bool(changes),
            "lo": round(float(min(lo, bpm)), 1), "hi": round(float(max(hi, bpm)), 1),
            "beats": int(len(times))}


def tempo_of(path, max_seconds=None, nice=False):
    """tempo_of_samples() of a file; None for a silent or beatless one."""
    y = decode_mono(path, SAMPLE_RATE, max_seconds, nice)
    if len(y) < SAMPLE_RATE * 20:
        return None
    return tempo_of_samples(y, SAMPLE_RATE)


def _serve(max_seconds):
    """What music_tempo.py's child processes run: one line in per file, one JSON line out."""
    for line in sys.stdin:
        try:
            path = json.loads(line)["path"]
            print(json.dumps({"tempo": tempo_of(path, max_seconds=max_seconds)}), flush=True)
        except Exception as exc:
            print(json.dumps({"error": str(exc)[:200]}), flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "serve":
        _serve(int(sys.argv[2]))
    elif len(sys.argv) == 3 and sys.argv[1] == "one":
        print(json.dumps(tempo_of(sys.argv[2], max_seconds=300)))
    else:
        sys.exit("usage: beat_tempo.py serve <seconds of a song at most> | one <file>")
