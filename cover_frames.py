"""Which moment of a video makes a good cover: how bright and how contrasted a frame is, where the video fades, which
shot is its picture.

Used by youtube_music_extractor.py for every new song, and by the music module's repair of old covers
(modules/music/server/song_covers.py), so both look at a video the same way.
"""
import os
import subprocess

# ---- measuring a picture ---------------------------------------------------

# Below this mean brightness (0-255) a cover is dark enough to be suspect...
BLACK_MEAN = 20
# ... but only a dark picture with no contrast left in it is the fade the frame
# grab landed on. A dark ARTWORK still has edges: the first song the job looked
# at was a 1080x1080 cover at mean 17 with std 32.7, and re-fetching it could
# only find the same picture again.
BLACK_STD = 12
# Or this much of it is nearly black even if a bright corner lifts the mean.
BLACK_DARK_SHARE = 0.9
# A frame this close to the one before it is the same shot (a slow pan over a
# still picture stays under it; a cut does not).
SAME_SHOT_BITS = 12
# A frame whose brightness is below this share of what the video normally shows
# is a fade (in or out) or a dimmed intro, not the artwork as it is meant to be
# seen (user, 2026-11-14: "covers are picked where the video has not reached
# normal brightness"). "Normally" is the 80th percentile of the frames' mean
# brightness, so a few blown-out flashes do not move it and a long dark passage
# does not drag it down.
DIM_SHARE = 0.85
# A cover this dark is worth a look at its video (the look decides, not this number: a dark artwork is kept).
DIM_COVER_MEAN = 75
PLATEAU_PERCENTILE = 0.8


def measure(blob_or_image):
    """{w, h, mean, std, dark, dhash} of a picture, brightness on 0-255.

    dark is the share of nearly black pixels, dhash a 64-bit difference hash
    (each pixel against its right neighbour) - two frames of the same shot
    differ in only a few of its bits.
    """
    from PIL import Image
    import io as _io
    img = blob_or_image if hasattr(blob_or_image, "convert") else Image.open(_io.BytesIO(blob_or_image))
    w, h = img.size
    grey = img.convert("L")
    small = grey.resize((32, 32), Image.BOX)
    px = list(small.getdata())
    n = len(px)
    mean = sum(px) / n
    var = sum((p - mean) ** 2 for p in px) / n
    dark = sum(1 for p in px if p < 24) / n
    d = grey.resize((9, 8), Image.BOX)
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (1 if d.getpixel((x, y)) > d.getpixel((x + 1, y)) else 0)
    return {"w": w, "h": h, "mean": round(mean, 1), "std": round(var ** 0.5, 1),
            "dark": round(dark, 3), "dhash": f"{bits:016x}"}


def hamming(a, b):
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def is_black(m):
    """A fade, not a dark picture: dark AND flat, or nearly all of it black."""
    return (m["mean"] < BLACK_MEAN and m["std"] < BLACK_STD) or m["dark"] > BLACK_DARK_SHARE


def plateau_mean(frames):
    """The brightness the video normally has: the 80th percentile of the mean
    brightness of its lit frames (None when there are none)."""
    means = sorted(f["mean"] for f in frames if not is_black(f))
    if not means:
        return None
    return means[min(len(means) - 1, int(PLATEAU_PERCENTILE * len(means)))]


def is_dim(m, ref_mean):
    """Below its video's normal brightness - a fade or a dimmed stretch."""
    return ref_mean is not None and m["mean"] < DIM_SHARE * ref_mean


def picture_score(m):
    """How good a cover a picture makes: contrast first, then brightness in a
    middle band (a blown-out white frame is as useless as a black one), with
    nearly black pixels pulling it down."""
    contrast = min(m["std"], 70) / 70
    mean = m["mean"]
    light = max(0.0, 1 - abs(mean - 128) / 128)
    return round(contrast * (0.35 + 0.65 * light) * (1 - m["dark"]), 4)


def timeline_of(video_path, step, work_dir, height=180):
    """Frames across the whole video, measured: [{t, w, h, mean, std, dark, dhash}].

    A module function (the extractor uses it for new downloads, the repair job
    for old ones), so both look at a video the same way."""
    from PIL import Image
    out = os.path.join(work_dir, "frames")
    os.makedirs(out, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", video_path,
                    "-vf", f"fps=1/{step},scale=-1:{height}", os.path.join(out, "f%04d.jpg")],
                   capture_output=True, timeout=900)
    frames = []
    for i, name in enumerate(sorted(os.listdir(out))):
        try:
            m = measure(Image.open(os.path.join(out, name)))
        except Exception:
            continue
        m["t"] = i * step
        frames.append(m)
    return frames


# ---- choosing the moment ---------------------------------------------------

def shot_runs(frames, step):
    """The frames grouped into shots: consecutive frames that look alike.

    A slow pan or zoom over one picture - which is what these videos are -
    stays inside one run; an intro, a cut or a fade ends it.
    """
    if not frames:
        return []
    runs = []
    start = 0
    for i in range(1, len(frames)):
        if hamming(frames[i]["dhash"], frames[i - 1]["dhash"]) > SAME_SHOT_BITS:
            runs.append((start, i - 1))
            start = i
    runs.append((start, len(frames) - 1))
    return runs


def choose_time(frames, step, min_start=12.0):
    """(seconds, why) - the moment to take the cover from.

    The longest shot is the song's own picture: an intro is short by nature,
    and everything after it is one long stretch of artwork. Inside that shot
    the best-looking frame wins (contrast, brightness, not black), with its
    first and last frame left out because those are the transition. When there
    is no long shot - a real music video, cut every few seconds - the best
    frame from the middle of the song is taken instead.
    """
    usable = [f for f in frames if f["t"] >= min_start] or frames
    if not usable:
        return None, "nothing to look at"
    # A video that goes black for a stretch has its longest "shot" there - all
    # black frames look alike. Only frames with a picture in them are candidates.
    lit = [f for f in usable if not is_black(f)]
    if not lit:
        return None, "every frame of the video is black"
    runs = shot_runs(frames, step)
    best_run = max(runs, key=lambda r: r[1] - r[0])
    run_len = (best_run[1] - best_run[0] + 1) * step
    if run_len >= max(20.0, 4 * step):
        lo, hi = best_run
        if hi - lo >= 2:              # drop the transition at either end
            lo, hi = lo + 1, hi - 1
        window = [f for f in frames[lo:hi + 1] if f["t"] >= min_start and not is_black(f)]
        # Inside the shot, only frames at the brightness the shot normally has:
        # a long slow fade-in is one "shot" to the hash, and its first half is dim.
        ref = plateau_mean(window)
        bright = [f for f in window if not is_dim(f, ref)]
        window = bright or window
        if window:
            pick = max(window, key=lambda f: (picture_score(f), -abs(f["t"] - (window[0]["t"] + window[-1]["t"]) / 2)))
            return pick["t"], f"the longest shot runs {run_len:.0f}s from {frames[best_run[0]]['t']:.0f}s"
        # The long shot is the dark stretch: take the best picture elsewhere.
        pick = max(lit, key=picture_score)
        return pick["t"], f"the longest shot is black - the best frame of the rest, at {pick['t']:.0f}s"
    # Cut about: stay in the middle of the song, where a title card is over
    # and the credits have not started.
    end = frames[-1]["t"]
    middle = [f for f in lit if 0.2 * end <= f["t"] <= 0.8 * end] or lit
    ref = plateau_mean(middle)
    middle = [f for f in middle if not is_dim(f, ref)] or middle
    pick = max(middle, key=picture_score)
    return pick["t"], f"no long shot - best frame in the middle of {end:.0f}s"
