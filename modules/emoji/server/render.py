"""The renditions of one emoji: what there is of it under /api/public/e/<id>.

Run as a program of its own (python render.py <source> <folder> <sha256>), so that a file that makes a decoder hang,
grow or crash costs one process with a time limit and not the server. It prints one line of JSON: {"kind", "w", "h",
"longest"} or {"error"}. probe() and variants() are also used by the server side.

  still picture     WebP with alpha, one per size
  animated picture  animated WebP, one per size (GIF, WebP, AVIF, PNG)
  video             H.264 mp4 one per size, and an animated WebP one per size (?f=webp)

A file is named <longest side>.<webp|mp4|anim.webp>; sizes a small source cannot fill are the same file. Nothing is
enlarged, and no metadata (EXIF, GPS, comments, colour profile) is carried over.
"""
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile

SIZES = (48, 96, 160, 320)
CAPS = {"image": 2048, "animated": 640, "video": 1280, "clip": 480}     # longest side without ?s=
CLIP_SECONDS, CLIP_FPS = 10, 15             # the animated WebP of a video
VIDEO_SECONDS = 300                         # the mp4
ANIM_PIXELS = 120_000_000                   # frames x width x height held at once; longer ones lose frames
ANIM_FRAMES = 3000
MAX_PIXELS = 100_000_000                    # of one source picture
PROBE_TIMEOUT = 30
# What Pillow may take a file for, whatever its name says. Its EPS reader, for one, starts Ghostscript.
PICTURES = ("PNG", "JPEG", "GIF", "WEBP", "AVIF", "BMP", "TIFF")
MOVING = ("GIF", "WEBP", "AVIF", "PNG")     # the further pictures in a phone's JPEG or a TIFF are not frames
# What ffmpeg may open a file of the library as: video containers only, and nothing but the file itself. A download
# that is really a playlist must not make it read other files.
INPUT = ["-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,webm,avi,flv,mpegts,mpeg,asf"]


def pil():
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS // 2        # Pillow refuses above twice this
    return Image


def _ffprobe(path):
    """The first real video stream, or None. A cover picture inside an audio file is not one."""
    out = subprocess.run(["ffprobe", "-v", "error"] + INPUT + ["-select_streams", "v", "-show_streams", "-of", "json", path],
                         capture_output=True, timeout=PROBE_TIMEOUT)
    if out.returncode:
        return None
    for s in json.loads(out.stdout or b"{}").get("streams") or []:
        if not (s.get("disposition") or {}).get("attached_pic") and s.get("width") and s.get("height"):
            return s
    return None


def _video_size(stream):
    """Width and height as a player shows them: square pixels, turned as the file says."""
    w, h = int(stream["width"]), int(stream["height"])
    try:
        num, den = (int(x) for x in str(stream.get("sample_aspect_ratio") or "1:1").split(":"))
        if num > 0 and den > 0:
            w = max(1, round(w * num / den))
    except ValueError:
        pass
    turn = (stream.get("tags") or {}).get("rotate")
    for side in stream.get("side_data_list") or []:
        turn = side.get("rotation", turn)
    try:
        if int(float(turn or 0)) % 180:
            w, h = h, w
    except ValueError:
        pass
    return w, h


def probe(path):
    """(kind, w, h, video stream or None). ValueError when it is neither a picture nor a video."""
    Image = pil()
    try:
        with Image.open(path, formats=PICTURES) as im:
            w, h = im.size
            if im.getexif().get(274) in (5, 6, 7, 8):       # EXIF orientation: on its side
                w, h = h, w
            return ("animated" if im.format in MOVING and getattr(im, "is_animated", False) else "image"), w, h, None
    except Image.DecompressionBombError:
        raise ValueError("the picture has too many pixels")
    except Exception:
        pass
    try:
        stream = _ffprobe(path)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise ValueError("could not be read (%s)" % type(exc).__name__)
    if stream is None:
        raise ValueError("not a picture or video that can be read")
    return ("video",) + _video_size(stream) + (stream,)


def variant(kind, longest, size, clip):
    """(file name, longest side) that answers ?s=size (None: none given) and, for a video, ?f=webp (clip)."""
    clip = clip and kind == "video"
    side = min(size or CAPS["clip" if clip else kind], CAPS["clip" if clip else kind], longest)
    ext = "anim.webp" if clip else "mp4" if kind == "video" else "webp"
    return "%d.%s" % (side, ext), side


def variants(kind, longest):
    """{file name: (longest side, clip)} of everything an entry of this kind has."""
    out = {}
    for clip in ((False, True) if kind == "video" else (False,)):
        for size in SIZES + (None,):
            name, side = variant(kind, longest, size, clip)
            out[name] = (side, clip)
    return out


def fit(w, h, side):
    f = min(1.0, side / max(w, h))
    return max(1, round(w * f)), max(1, round(h * f))


# ---- pictures ---------------------------------------------------------------------------------------------------
def _upright_rgba(im):
    """The frame as it is meant to be seen: turned by its EXIF note, in sRGB, RGBA and with no metadata left."""
    from PIL import ImageCms, ImageOps
    icc = im.info.get("icc_profile")
    im = ImageOps.exif_transpose(im)
    if im.mode.startswith("I;16") or im.mode in ("I", "F"):
        im = im.point(lambda v: v / 256).convert("L")
    if icc:
        try:
            alpha = im.getchannel("A") if "A" in im.getbands() else None
            base = im.convert("RGB") if alpha or im.mode == "P" else im
            base = ImageCms.profileToProfile(base, ImageCms.ImageCmsProfile(io.BytesIO(icc)),
                                             ImageCms.createProfile("sRGB"), outputMode="RGB")
            if alpha:
                base.putalpha(alpha)
            im = base
        except Exception:                   # a profile littlecms cannot use: the colours as they are
            pass
    out = im.convert("RGBA")
    out.info = {}
    return out


def _resize(im, side):
    size = fit(im.width, im.height, side)
    return im if size == im.size else im.resize(size, pil().LANCZOS)


def render_image(source, folder, names):
    with pil().open(source, formats=PICTURES) as im:
        frame = _upright_rgba(im)
    for name, (side, _) in sorted(names.items(), key=lambda kv: -kv[1][0]):
        _resize(frame, side).save(os.path.join(folder, name), "WEBP", quality=90, method=4, exif=b"")


def render_animation(source, folder, names, w, h):
    """The frames are read once per size: holding the large ones to make the small ones would cost more memory."""
    for name, (side, _) in names.items():
        tw, th = fit(w, h, side)
        with pil().open(source, formats=PICTURES) as im:
            count = min(getattr(im, "n_frames", 1), ANIM_FRAMES)
            step = max(1, -(-count * tw * th // ANIM_PIXELS))
            frames, times = [], []
            for i in range(count):
                im.seek(i)
                im.load()
                ms = im.info.get("duration") or 0
                ms = 100 if ms < 20 else int(ms)        # what browsers do with 0 and 10 ms
                if i % step:
                    times[-1] += ms
                    continue
                frames.append(_resize(_upright_rgba(im), side))
                times.append(ms)
        frames[0].save(os.path.join(folder, name), "WEBP", save_all=True, append_images=frames[1:], duration=times,
                       loop=0, quality=80, method=3, background=(0, 0, 0, 0), exif=b"")


# ---- videos -----------------------------------------------------------------------------------------------------
def _ffmpeg(args):
    out = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y"] + args, capture_output=True)
    if out.returncode:
        lines = out.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ValueError("ffmpeg: %s" % (lines[-1][-200:] if lines else "exit %d" % out.returncode))


def _even(value):
    return max(2, value // 2 * 2)


def _alpha_clip(source, out, tw, th, decoder):
    """A video with transparency as an animated WebP. ffmpeg 4.4's animated WebP encoder loses the alpha, so it only
    decodes here and Pillow puts the frames together."""
    with tempfile.TemporaryDirectory(dir=os.path.dirname(out)) as frames_dir:
        _ffmpeg(decoder + INPUT + ["-t", str(CLIP_SECONDS), "-i", source, "-map", "0:v:0", "-vf",
                                   "fps=%d,scale=%d:%d" % (CLIP_FPS, tw, th), "-pix_fmt", "rgba", "-threads", "2",
                                   os.path.join(frames_dir, "%05d.png")])
        frames = []
        for name in sorted(os.listdir(frames_dir)):
            with pil().open(os.path.join(frames_dir, name)) as im:
                frames.append(_upright_rgba(im))
        frames[0].save(out, "WEBP", save_all=True, append_images=frames[1:], duration=round(1000 / CLIP_FPS), loop=0,
                       quality=80, method=3, background=(0, 0, 0, 0), exif=b"")


def render_video(source, folder, names, w, h, stream):
    # FFmpeg's own VP8/VP9 decoders drop the alpha plane; libvpx keeps it.
    decoder = []
    if (stream.get("tags") or {}).get("alpha_mode") == "1" and stream.get("codec_name") in ("vp8", "vp9"):
        decoder = ["-c:v", "libvpx" if stream["codec_name"] == "vp8" else "libvpx-vp9"]
    strip = ["-map_metadata", "-1", "-map_chapters", "-1", "-fflags", "+bitexact", "-threads", "2"]
    for name, (side, clip) in names.items():
        tw, th = fit(w, h, side)
        out = os.path.join(folder, name)
        if clip and decoder:
            _alpha_clip(source, out, tw, th, decoder)
        elif clip:
            _ffmpeg(INPUT + ["-t", str(CLIP_SECONDS), "-i", source, "-map", "0:v:0", "-an", "-sn", "-dn",
                               "-vf", "fps=%d,scale=%d:%d,setsar=1" % (CLIP_FPS, tw, th), "-c:v", "libwebp_anim",
                               "-quality", "70", "-compression_level", "3", "-loop", "0"] + strip + ["-f", "webp", out])
        else:
            _ffmpeg(INPUT + ["-i", source, "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn", "-t", str(VIDEO_SECONDS),
                     "-vf", "scale=%d:%d,setsar=1" % (_even(tw), _even(th)), "-c:v", "libx264", "-preset", "veryfast",
                     "-crf", "26", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-ac", "2",
                     "-movflags", "+faststart"] + strip + ["-f", "mp4", out])


def render(source, folder, sha256):
    digest = hashlib.sha256()
    with open(source, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    if digest.hexdigest() != sha256:
        raise ValueError("the file has changed since it was added")
    kind, w, h, stream = probe(source)
    names = variants(kind, max(w, h))
    os.makedirs(folder, exist_ok=True)
    if kind == "video":
        render_video(source, folder, names, w, h, stream)
    elif kind == "animated":
        render_animation(source, folder, names, w, h)
    else:
        render_image(source, folder, names)
    empty = [n for n in names if not os.path.getsize(os.path.join(folder, n))]
    if empty:
        raise ValueError("nothing could be made of it")
    return {"kind": kind, "w": w, "h": h, "longest": max(w, h)}


def main(argv):
    try:
        out = render(*argv)
    except Exception as exc:
        text = str(exc) if isinstance(exc, ValueError) else "%s: %s" % (type(exc).__name__, exc)
        # The paths are the server's own business: the message goes into the index.
        for path in (argv[0], argv[1]):
            text = text.replace(path, "the file")
        out = {"error": text[:300]}
    print(json.dumps(out))
    return 1 if "error" in out else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
