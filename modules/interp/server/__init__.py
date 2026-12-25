"""Smooth motion in the video player: /api/media/interp/* and the same on share links, and the redo after a cut.

The vision worker makes the in-between frames and keeps them as segments; this uploads a video to it once, passes
the segments on to the player and joins them into a download. Nothing is generated before a viewer turns Smooth motion
on; a share link only gets what is there already. After an intro or outro was cut, redo.py has the worker make again
what it held for the version before.

What the server gets of it (core.provide; without this module it gets nothing and goes without):
    interp.redo_after_cut(root, path, old)      a video was cut or uncut: make its segments again; True = there is a job
    interp.redo_status()                        ... and how far that is
    interp.leaves()                             what stays when the module is removed (Settings, Modules)

Moved out of server.py as it was (SERVER_MODULES_PLAN.md, phase S5): the names of server.py it uses are NAMES below,
bound by register(); its routes are collected in `routes` and put on the module's blueprint there. The redo queue
(interp_redo.json) and the "interpolation" block of config.json are where they were before.
"""
import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request

from flask import Response, jsonify, request

import module_host

from . import redo as interp_redo
from .settings import DEFAULTS, FIELDS

# What this file uses of server.py (the exports where MODULES is made).
NAMES = ("CONFIG", "DEFAULT_ROOT_ID", "GPU", "_share_cached_source", "classify_media_path", "content_disposition_header",
         "downloads_busy", "find_share", "get_authenticated_user", "probe_media_details", "resolve_media_path",
         "root_visible_to", "vision_worker_address")
routes = module_host.Routes()

_interp_redo = None             # the redo queue (interp_redo.json next to server.py); made by register()


# -------------------------------------------------------------------
# Frame interpolation in the video player
#
# The vision worker generates the in-between frames with Lossless Scaling
# frame generation (vision/vidinterp/vidinterp-gpu) and streams fragmented
# MP4. It cannot reach this host, so the video is uploaded to it once, keyed by
# root, path, size and mtime; every later stream (a seek is a new stream from
# that position) reuses the upload. The player asks for the screen's refresh
# rate as the output rate (?o=) and the bandwidth cap from its own setting.
# Output at exactly the screen's rate, not a whole multiple of the video's: a
# 25 fps video at 4x = 100 fps on a 120 Hz screen shows every fifth frame twice
# (judder), at 120 fps (4.8x) every frame equally long. Browsers composite at
# the screen's full rate, so a variable-refresh screen never comes down to the
# video's rate - the rate has to be matched here.
# -------------------------------------------------------------------

def interp_settings():
    merged = json.loads(json.dumps(DEFAULTS))
    merged.update(CONFIG.get("interpolation") or {})
    return merged


_interp_worker = {"at": 0.0, "status": None}
_interp_upload_locks = {}
_interp_upload_locks_guard = threading.Lock()


def _interp_worker_request(path, method="GET", data=None, headers=None):
    base, token = vision_worker_address()
    req = urllib.request.Request(base.rstrip("/") + path, data=data, method=method)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    for name, value in (headers or {}).items():
        req.add_header(name, value)
    return req


def interp_worker_status(key=None):
    """The worker's /v1/interp/status (cached a minute unless a key is asked
    about); None when the worker cannot be reached."""
    if key is None and _interp_worker["status"] is not None and time.time() - _interp_worker["at"] < 60:
        return _interp_worker["status"]
    try:
        with urllib.request.urlopen(_interp_worker_request(
                "/v1/interp/status" + (f"?key={key}" if key else "")), timeout=5) as r:
            status = json.load(r)
    except (OSError, ValueError):
        status = None
    if key is None:
        _interp_worker.update(at=time.time(), status=status)
    return status


def interp_ensure_uploaded(key, file_path):
    """Uploads the video to the worker unless it already has it. One upload per
    key at a time: a seek right after opening must not send the file twice."""
    with _interp_upload_locks_guard:
        lock = _interp_upload_locks.setdefault(key, threading.Lock())
    with lock:
        status = interp_worker_status(key)
        if status is None:
            raise RuntimeError("the vision worker could not be reached")
        if status.get("cached"):
            return
        size = os.path.getsize(file_path)
        with open(file_path, "rb") as fh:
            req = _interp_worker_request(f"/v1/interp/source/{key}", method="PUT", data=fh,
                                         headers={"Content-Length": str(size),
                                                  "Content-Type": "application/octet-stream"})
            with urllib.request.urlopen(req, timeout=900) as r:
                r.read()


INTERP_MAX_RATIO = 16      # output / video frame rate
INTERP_MIN_RATIO = 1.1     # below this the original plays: in-between frames would barely move
INTERP_OUT_FPS = (10.0, 480.0)


def interp_output_rate(cfg, fps, args):
    """The output rate a player asked for: ?o=<frames a second> (the screen's
    rate), or the older ?m=<multiplier> of a player loaded before exact rates.
    -> (variant prefix, worker parameter, output fps). The variant is m<k> when
    the rate is a whole 2-8 times the video's - the name the segment cache had
    before, so what was made then still plays - else f<rate>. ValueError: a
    bad parameter; LookupError: no rate is left for this video."""
    max_out = float(cfg.get("max_output_fps") or 240)
    if args.get("o"):
        out = float(args.get("o"))
        if not math.isfinite(out):
            raise ValueError("bad o")
        # The server's frame-rate ceiling wins over what the screen asked for.
        out = round(min(out, max_out, INTERP_OUT_FPS[1], fps * INTERP_MAX_RATIO if fps else math.inf), 3)
        if out < INTERP_OUT_FPS[0] or (fps and out < fps * INTERP_MIN_RATIO):
            raise LookupError("this video is already at the highest frame rate allowed")
        k = round(out / fps) if fps else 0
        if fps and 2 <= k <= 8 and abs(out - fps * k) < 1e-6 * out:
            return f"m{k}", f"mult={k}", out
        return f"f{out:g}", f"fps={out:g}", out
    mult = int(args.get("m") or 2)
    if fps:
        mult = min(mult, int(max_out // fps))
    if mult < 2:
        raise LookupError("this video is already at the highest frame rate allowed")
    mult = min(mult, 8)
    return f"m{mult}", f"mult={mult}", (fps * mult if fps else 0)


@routes.route("/api/media/interp/config", methods=["GET"])
def media_interp_config():
    """What the player's settings menu offers, and whether it can work now."""
    if not get_authenticated_user():
        return jsonify({"error": "Unauthorized"}), 401
    cfg = interp_settings()
    gpu_off = GPU.refusal("interp")
    status = interp_worker_status() if cfg.get("enabled") and not gpu_off else None
    if not cfg.get("enabled"):
        reason = "turned off on the server"
    elif gpu_off:
        reason = gpu_off
    elif status is None:
        reason = "the vision worker cannot be reached"
    elif not status.get("available") and status.get("reason"):
        reason = status["reason"]
    elif not status.get("available"):
        reason = "not installed on the vision worker (" + ", ".join(status.get("missing") or []) + ")"
    else:
        reason = ""
    return jsonify({"enabled": bool(cfg.get("enabled")), "available": not reason, "reason": reason,
                    "bitrates_mbps": cfg.get("bitrates_mbps") or [0],
                    "default_mbps": cfg.get("default_mbps", 20),
                    "max_output_fps": cfg.get("max_output_fps") or 240,
                    "engine": "Lossless Scaling frame generation (LSFG 3.1)"})


@routes.route("/api/media/interp/stream", methods=["GET"])
def media_interp_stream():
    """?root=&path=&t=<start seconds>&o=<output fps>&mbps=<cap, 0 = none>&loop=1
    (or m=<multiplier> instead of o=).
    Fragmented MP4 from t on; the player makes a new request to seek. With
    loop=1 the stream never ends: it wraps to the start, as the player loops."""
    user = get_authenticated_user()
    if not user:
        return "401 Unauthorized", 401
    cfg = interp_settings()
    if not cfg.get("enabled"):
        return jsonify({"error": "frame interpolation is turned off on the server"}), 403
    if GPU.refusal("interp"):
        return jsonify({"error": GPU.refusal("interp")}), 403
    root_id = request.args.get("root", "").strip() or DEFAULT_ROOT_ID
    if not root_visible_to(user, root_id):
        return "403 Forbidden", 403
    rel_path = (request.args.get("path") or "").strip("/").replace("\\", "/")
    file_path = resolve_media_path(root_id, rel_path)
    if not file_path or not os.path.isfile(file_path):
        return "404 Not Found", 404
    if classify_media_path(file_path) != "video":
        return jsonify({"error": "not a video"}), 400
    fps = probe_media_details(file_path).get("fps") or 0
    try:
        start = max(0.0, float(request.args.get("t") or 0))
        mbps = max(0.0, min(1000.0, float(request.args.get("mbps") or 0)))
        _, rate_param, out_fps = interp_output_rate(cfg, fps, request.args)
    except ValueError:
        return jsonify({"error": "bad parameters"}), 400
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 400

    stat = os.stat(file_path)
    key = hashlib.sha256(f"{root_id}\n{rel_path}\n{stat.st_size}\n{int(stat.st_mtime)}".encode()).hexdigest()[:32]
    try:
        interp_ensure_uploaded(key, file_path)
        upstream = urllib.request.urlopen(_interp_worker_request(
            f"/v1/interp/stream/{key}?start={start:.3f}&{rate_param}&mbps={mbps:g}"
            f"&max_height={int(cfg.get('max_height') or 2160)}"
            f"&loop={'1' if request.args.get('loop') == '1' else '0'}"), timeout=60)
    except urllib.error.HTTPError as exc:
        body = exc.read()[:1000].decode("utf-8", "replace")
        try:
            detail = json.loads(body) or {}
        except ValueError:
            detail = {}
        return jsonify({"error": detail.get("error") or f"the vision worker refused (HTTP {exc.code})",
                        "busy": bool(detail.get("busy"))}), (503 if exc.code == 503 else 502)
    except (OSError, RuntimeError) as exc:
        return jsonify({"error": f"frame interpolation failed: {exc}"}), 502

    def relay():
        # Closing the upstream when the browser goes away (a seek, the next
        # file, a closed tab) is what stops the encoder on the worker.
        try:
            while True:
                chunk = upstream.read(1 << 16)
                if not chunk:
                    break
                yield chunk
        finally:
            upstream.close()

    return Response(relay(), mimetype="video/mp4",
                    headers={"Cache-Control": "no-store", "X-Interp-Fps": f"{out_fps:g}",
                             "X-Accel-Buffering": "no"})


# The player's segment requests come every second or two; probing the file's
# frame rate each time would cost an ffprobe per request. (path, mtime) -> fps.
_interp_fps_cache = {}
INTERP_SEG_NAME = re.compile(r"^(init\.mp4|meta\.json|end\.json|seg_\d{5}\.m4s)$")


@routes.route("/api/media/interp/seg", methods=["GET"])
def media_interp_segment():
    """?root=&path=&o=&mbps=&name=<init.mp4|meta.json|end.json|seg_NNNNN.m4s>[&from=<segment>]
    (o = output fps; or m = multiplier).
    One file of the vision worker's cache of interpolated segments (Smooth motion
    in the player, js/interp.js). Segments already made come at once; one being
    made is waited for by the worker, which answers 503 + Retry-After when it
    takes longer. The source is uploaded on first use, and again if the worker
    has evicted it."""
    user = get_authenticated_user()
    if not user:
        return "401 Unauthorized", 401
    cfg = interp_settings()
    if not cfg.get("enabled"):
        return jsonify({"error": "frame interpolation is turned off on the server"}), 403
    if GPU.refusal("interp"):
        return jsonify({"error": GPU.refusal("interp")}), 403
    root_id = request.args.get("root", "").strip() or DEFAULT_ROOT_ID
    if not root_visible_to(user, root_id):
        return "403 Forbidden", 403
    rel_path = (request.args.get("path") or "").strip("/").replace("\\", "/")
    file_path = resolve_media_path(root_id, rel_path)
    if not file_path or not os.path.isfile(file_path):
        return "404 Not Found", 404
    name = request.args.get("name") or ""
    if not INTERP_SEG_NAME.match(name):
        return jsonify({"error": "bad name"}), 400
    try:
        mbps = max(0.0, min(1000.0, float(request.args.get("mbps") or 0)))
        from_seg = max(0, int(request.args.get("from") or 0))
    except ValueError:
        return jsonify({"error": "bad parameters"}), 400
    stat = os.stat(file_path)
    cache_key = (file_path, stat.st_mtime)
    if cache_key not in _interp_fps_cache:
        if classify_media_path(file_path) != "video":
            return jsonify({"error": "not a video"}), 400
        _interp_fps_cache[cache_key] = probe_media_details(file_path).get("fps") or 0
    fps = _interp_fps_cache[cache_key]
    try:
        rate_variant, _, _ = interp_output_rate(cfg, fps, request.args)
    except ValueError:
        return jsonify({"error": "bad parameters"}), 400
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 400
    key = hashlib.sha256(f"{root_id}\n{rel_path}\n{stat.st_size}\n{int(stat.st_mtime)}".encode()).hexdigest()[:32]
    variant = f"{rate_variant}_h{int(cfg.get('max_height') or 2160)}_r{mbps:g}"
    path = f"/v1/interp/seg/{key}/{variant}/{name}" + (f"?from={from_seg}" if name == "meta.json" else "")

    try:
        if name == "meta.json":
            interp_ensure_uploaded(key, file_path)
        try:
            data, ctype = _interp_seg_fetch_raw(path)
        except urllib.error.HTTPError as exc:
            if exc.code != 404 or not exc.upload:
                raise
            interp_ensure_uploaded(key, file_path)      # evicted on the worker: send it again
            data, ctype = _interp_seg_fetch_raw(path)
    except urllib.error.HTTPError as exc:
        headers = {"Retry-After": "1"} if exc.code == 503 else {}
        return jsonify({"error": str(exc.reason), "pending": exc.code == 503}), exc.code, headers
    except (OSError, RuntimeError) as exc:
        return jsonify({"error": f"frame interpolation failed: {exc}"}), 502
    return Response(data, mimetype=ctype.split(";")[0], headers={
        # Segments never change once made; meta.json can still become end.json-exact.
        "Cache-Control": "no-store" if name.endswith(".json") else "private, max-age=86400",
    })


def _interp_seg_fetch_raw(path):
    """One raw request against the worker's segment cache (`path` = the
    /v1/interp/seg/... URL). -> (bytes, content-type). On an error response,
    raises urllib.error.HTTPError with .reason replaced by the worker's own
    JSON error message (when it sent one) and an .upload attribute mirroring
    its "upload": true (the source was evicted and has to be sent again)."""
    try:
        with urllib.request.urlopen(_interp_worker_request(path), timeout=45) as r:
            return r.read(), r.headers.get("Content-Type") or "application/octet-stream"
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read()[:1000].decode("utf-8", "replace")) or {}
        except ValueError:
            detail = {}
        wrapped = urllib.error.HTTPError(exc.url, exc.code, detail.get("error") or exc.reason,
                                         exc.headers, None)
        wrapped.upload = bool(detail.get("upload"))
        raise wrapped from None


def _interp_seg_fetch_wait(path, key, file_path, deadline):
    """Like _interp_seg_fetch_raw, but for a caller that (unlike the player)
    cannot itself retry: waits out a "still being made" 503 up to `deadline`
    (a time.time() value - the worker answers 503 only after its own
    SEG_WAIT_S, so this rarely loops more than once or twice), and re-uploads
    the source once if the worker answers 404 "upload": true (evicted).
    Raises urllib.error.HTTPError on a 503 past the deadline or any other
    error status."""
    uploaded = False
    while True:
        try:
            return _interp_seg_fetch_raw(path)
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and exc.upload and not uploaded:
                interp_ensure_uploaded(key, file_path)
                uploaded = True
                continue
            if exc.code == 503 and time.time() < deadline:
                time.sleep(0.5)
                continue
            raise


INTERP_DOWNLOAD_SEG_TIMEOUT_S = 120   # per segment, since the last one arrived


def interp_open_rendition(key, variant, file_path):
    """Uploads the source if the worker lacks it and asks for the rendition the way the player
    does (meta.json?from=0, then init.mp4), waiting out "still being made". -> (the segment count
    meta.json estimates, init.mp4's bytes). Raises what _interp_seg_fetch_wait raises."""
    interp_ensure_uploaded(key, file_path)
    meta_raw, _ = _interp_seg_fetch_wait(
        f"/v1/interp/seg/{key}/{variant}/meta.json?from=0", key, file_path,
        time.time() + INTERP_DOWNLOAD_SEG_TIMEOUT_S)
    total = int(json.loads(meta_raw)["segments"])   # an estimate until end.json exists
    init_data, _ = _interp_seg_fetch_wait(
        f"/v1/interp/seg/{key}/{variant}/init.mp4", key, file_path,
        time.time() + INTERP_DOWNLOAD_SEG_TIMEOUT_S)
    return total, init_data


def interp_segment_stream(key, variant, file_path, rel_path, total, limit=None, strict=False,
                          should_stop=None):
    """Yields the bytes of segment 0, 1, ... of a rendition, each generated the way the player
    would ask for it. `total` is meta.json's estimate, which can be one off EITHER way: ending at
    it would silently drop the last segment when it runs short, so where it runs out (or a segment
    is refused) the loop asks end.json.
    limit: stop after that many segments (a partial rendition made again after a cut).
    strict: where the download only prints and ends the stream, raise (the redo job then backs off).
    should_stop(): checked before each segment; ends the stream early."""
    def exact_total(i):
        """The real segment count from end.json, which the worker writes once a
        run reaches the end; None if it does not exist within the timeout.
        ?from=i: a request that finds nothing sets the worker's cursor, and
        without it that would be segment 0 - dragging the job back to the start."""
        deadline = time.time() + INTERP_DOWNLOAD_SEG_TIMEOUT_S
        while True:
            try:
                raw, _ = _interp_seg_fetch_raw(f"/v1/interp/seg/{key}/{variant}/end.json?from={i}")
                return int(json.loads(raw)["last_segment"]) + 1
            except urllib.error.HTTPError as exc:
                if exc.code != 404 or exc.upload or time.time() > deadline:
                    return None
            time.sleep(0.5)

    n, exact = total, False
    i = 0
    while True:
        if limit is not None and i >= limit:
            return
        if should_stop is not None and should_stop():
            return
        if i >= n:
            if exact:
                return
            found = exact_total(i)
            if found is None:
                print(f"[interp-download] {rel_path}: no end.json after segment {i}", flush=True)
                if strict:
                    raise RuntimeError(f"no end.json after segment {i}")
                return
            n, exact = found, True
            continue
        seg_path = f"/v1/interp/seg/{key}/{variant}/seg_{i:05d}.m4s"
        try:
            data, _ = _interp_seg_fetch_wait(seg_path, key, file_path,
                                             time.time() + INTERP_DOWNLOAD_SEG_TIMEOUT_S)
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and not exact:
                n = i          # past the estimate's real end: settle it with end.json
                continue
            print(f"[interp-download] {rel_path}: stopped at segment {i}/{n} ({exc.reason})",
                  flush=True)
            if strict:
                raise
            return
        except (OSError, RuntimeError) as exc:
            print(f"[interp-download] {rel_path}: stopped at segment {i}/{n} ({exc})", flush=True)
            if strict:
                raise
            return
        yield data
        i += 1


def interp_cached_total(key, variant):
    """The segment count of a rendition the vision worker holds in FULL, else
    None (also when it cannot be asked). end.json alone is not enough: a run
    that started after a seek writes it on reaching the end of the file, with
    everything before the seek still missing - so the finished segment files
    are counted against it. Read only: uploads nothing, wakes no GPU work."""
    try:
        with urllib.request.urlopen(_interp_worker_request(f"/v1/interp/variants/{key}"), timeout=5) as r:
            entry = next((v for v in json.load(r) if v.get("variant") == variant), None)
        if not entry or not entry.get("complete"):
            return None
        raw, _ = _interp_seg_fetch_raw(f"/v1/interp/cached/{key}/{variant}/end.json")
        total = int(json.loads(raw)["last_segment"]) + 1
        return total if int(entry.get("segments") or 0) >= total else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


_interp_details_cache = {}   # (path, mtime) -> probe_media_details


def _interp_rendition_request():
    """The rendition ?root=&path=&o=&mbps= names (as /api/media/interp/seg does),
    after the same checks. -> (rendition dict, None) or (None, error response)."""
    user = get_authenticated_user()
    if not user:
        return None, ("401 Unauthorized", 401)
    cfg = interp_settings()
    if not cfg.get("enabled"):
        return None, (jsonify({"error": "frame interpolation is turned off on the server"}), 403)
    if GPU.refusal("interp"):
        return None, (jsonify({"error": GPU.refusal("interp")}), 403)
    root_id = request.args.get("root", "").strip() or DEFAULT_ROOT_ID
    if not root_visible_to(user, root_id):
        return None, ("403 Forbidden", 403)
    rel_path = (request.args.get("path") or "").strip("/").replace("\\", "/")
    file_path = resolve_media_path(root_id, rel_path)
    if not file_path or not os.path.isfile(file_path):
        return None, ("404 Not Found", 404)
    if classify_media_path(file_path) != "video":
        return None, (jsonify({"error": "not a video"}), 400)
    # The player asks again while the rendition is still being made.
    stat = os.stat(file_path)
    cache_key = (file_path, stat.st_mtime)
    details = _interp_details_cache.get(cache_key)
    if details is None:
        details = probe_media_details(file_path)
        if details:
            _interp_details_cache[cache_key] = details
    try:
        mbps = max(0.0, min(1000.0, float(request.args.get("mbps") or 0)))
        rate_variant, _, out_fps = interp_output_rate(cfg, details.get("fps") or 0, request.args)
    except ValueError:
        return None, (jsonify({"error": "bad parameters"}), 400)
    except LookupError as exc:
        return None, (jsonify({"error": str(exc)}), 400)
    stem = os.path.splitext(os.path.basename(rel_path))[0]
    return {
        "key": hashlib.sha256(f"{root_id}\n{rel_path}\n{stat.st_size}\n{int(stat.st_mtime)}".encode()).hexdigest()[:32],
        "variant": f"{rate_variant}_h{int(cfg.get('max_height') or 2160)}_r{mbps:g}",
        "file_path": file_path, "rel_path": rel_path, "details": details, "fps": out_fps,
        "name": f"{stem}.smooth-{round(out_fps, 2):g}fps.mp4",
    }, None


@routes.route("/api/media/interp/complete", methods=["GET"])
def media_interp_complete():
    """?root=&path=&o=&mbps= - whether the whole video already exists as Smooth
    motion at that rate and cap: then "Download smooth motion" is offered even
    while Smooth motion is not playing."""
    rendition, error = _interp_rendition_request()
    if error:
        return error
    complete = interp_cached_total(rendition["key"], rendition["variant"]) is not None
    return jsonify({"complete": complete, "fps": round(rendition["fps"], 3),
                    "name": rendition["name"]}), 200, {"Cache-Control": "no-store"}


# Source audio codecs ffmpeg copies into MP4 as they are; anything else the
# segments left out is encoded to AAC.
INTERP_MP4_COPY_AUDIO = ("aac", "opus", "mp3", "flac", "vorbis", "ac3", "eac3", "dts", "alac", "mp2")


def interp_mux_audio(video_chunks, source_path, audio_codec):
    """Adds the source's first audio track to a stream of fragmented MP4 that has
    none (the segments carry only what a browser's Media Source takes in MP4).
    Yields fragmented MP4; raises when ffmpeg or the incoming stream fails."""
    encode = ["copy"] if audio_codec in INTERP_MP4_COPY_AUDIO else ["aac", "-b:a", "192k"]
    errors = tempfile.TemporaryFile()
    proc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", "pipe:0", "-i", source_path,
         "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", *encode,
         "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors)
    failed = []

    def feed():
        try:
            for chunk in video_chunks:
                proc.stdin.write(chunk)
        except BrokenPipeError:
            pass                              # ffmpeg ended; its exit code says why
        except Exception as exc:
            failed.append(exc)
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    feeder = threading.Thread(target=feed, daemon=True)
    feeder.start()
    try:
        while True:
            data = proc.stdout.read(1 << 20)
            if not data:
                break
            yield data
        feeder.join()
        if proc.wait() != 0 or failed:
            errors.seek(0)
            raise RuntimeError(f"audio mux failed: {failed[0] if failed else errors.read()[-300:]}")
    finally:
        if proc.poll() is None:               # the viewer cancelled the download
            proc.kill()
            proc.wait()
        proc.stdout.close()
        errors.close()


@routes.route("/api/media/interp/download", methods=["GET"])
def media_interp_download():
    """?root=&path=&o=&mbps=[&download=1] (o = output fps; or m = multiplier
    - same meaning as /api/media/interp/seg's).
    The whole Smooth motion rendition as one file: init.mp4 followed by every
    segment of the worker's segment cache, in order - concatenated that way
    they are one valid fragmented MP4 (contiguous timestamps, see "Frame
    interpolation in the video player" above). A rendition cached in full is
    read from the cache alone: nothing is uploaded or generated. Otherwise a
    segment not made yet is generated the way the player would (meta.json with
    ?from=0), waiting out a 503 instead of leaving that to the browser
    (js/interp.js's own fetchSegmentFile can't be reused here - this runs on
    the server). A source whose audio the segments could not carry gets it
    muxed back in.
    (Context menu "Download smooth motion", user request 2026-09-27: "Allow me
    to download the upscaled videos from the right-click menu" - there is no
    real video upscaling here, this is what the player calls Smooth motion.)
    """
    rendition, error = _interp_rendition_request()
    if error:
        return error
    key, variant, file_path = rendition["key"], rendition["variant"], rendition["file_path"]
    base = f"/v1/interp/cached/{key}/{variant}/"
    cached = interp_cached_total(key, variant)

    # Everything that can fail outright (the worker unreachable, no room to even
    # start) happens before the response starts, so it can still be a JSON error;
    # once streaming begins only the connection itself can say a segment failed.
    try:
        if cached is None:
            total, init_data = interp_open_rendition(key, variant, file_path)
        else:
            init_data, _ = _interp_seg_fetch_raw(base + "init.mp4")
        meta = json.loads(_interp_seg_fetch_raw(base + "meta.json")[0])
    except urllib.error.HTTPError as exc:
        headers = {"Retry-After": "1"} if exc.code == 503 else {}
        return jsonify({"error": str(exc.reason), "pending": exc.code == 503}), exc.code, headers
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        return jsonify({"error": f"frame interpolation failed: {exc}"}), 502

    def segments():
        yield init_data
        # A failure here (evicted meanwhile, worker gone) is left to raise: that
        # breaks the connection, so the browser reports a failed download
        # instead of keeping a file that silently ends early.
        if cached is None:
            yield from interp_segment_stream(key, variant, file_path, rendition["rel_path"], total,
                                             strict=True)
        else:
            for i in range(cached):
                yield _interp_seg_fetch_raw(base + f"seg_{i:05d}.m4s")[0]

    body = segments()
    audio_codec = rendition["details"].get("audio_codec")
    if audio_codec and not meta.get("audio_codec"):
        body = interp_mux_audio(body, file_path, audio_codec)
    as_attachment = request.args.get("download") in ("1", "true")
    return Response(body, mimetype="video/mp4", headers={
        "Cache-Control": "no-store", "X-Accel-Buffering": "no",
        "Content-Disposition": content_disposition_header(rendition["name"], as_attachment),
    })


# The same on a share link: what is cached already, nothing is made (cache_only).
@routes.route("/api/public/share/<token>/interp/config")
def public_share_interp_config(token):
    if not find_share(token):
        return jsonify({"error": "Not found"}), 404
    cfg = interp_settings()
    return jsonify({"enabled": True, "available": True, "cache_only": True,
                    "bitrates_mbps": cfg.get("bitrates_mbps") or [0],
                    "default_mbps": cfg.get("default_mbps", 20),
                    "max_output_fps": cfg.get("max_output_fps") or 240})


@routes.route("/api/public/share/<token>/interp/seg")
def public_share_interp_segment(token):
    root, path, source, error = _share_cached_source(token)
    if error is not None:
        return error
    name = request.args.get("name") or ""
    if not INTERP_SEG_NAME.fullmatch(name):
        return jsonify({"error": "bad name"}), 400
    if classify_media_path(source) != "video":
        return jsonify({"error": "not a video"}), 400
    cfg = interp_settings()
    try:
        mbps = float(request.args.get("mbps") or 0)
        if not math.isfinite(mbps) or not 0 <= mbps <= 1000:
            raise ValueError("bad mbps")
        rate, _, _ = interp_output_rate(cfg, probe_media_details(source).get("fps") or 0, request.args)
    except (ValueError, LookupError, OverflowError):
        return jsonify({"error": "bad parameters"}), 400
    stat = os.stat(source)
    key = hashlib.sha256(f"{root}\n{path}\n{stat.st_size}\n{int(stat.st_mtime)}".encode()).hexdigest()[:32]
    variant = f"{rate}_h{int(cfg.get('max_height') or 2160)}_r{mbps:g}"
    try:
        data, ctype = _interp_seg_fetch_raw(f"/v1/interp/cached/{key}/{variant}/{name}")
    except urllib.error.HTTPError as exc:
        return jsonify({"error": "Cached rendition unavailable"}), exc.code
    except (OSError, RuntimeError):
        return jsonify({"error": "Cached rendition unavailable"}), 502
    return Response(data, mimetype=ctype.split(";")[0], headers={"Cache-Control": "private, no-store"})


# ---- made again after a cut (redo.py; server.py video_trim_on_cut) ----

def interp_key_for(root_id, rel_path, size, mtime):
    return hashlib.sha256(f"{root_id}\n{rel_path}\n{size}\n{int(mtime)}".encode()).hexdigest()[:32]


def _interp_redo_variants(old_key):
    """What the vision worker's segment cache holds for one source key:
    [{variant, segments, complete}]. interp_redo.Backoff when it cannot say."""
    try:
        with urllib.request.urlopen(_interp_worker_request(f"/v1/interp/variants/{old_key}"), timeout=10) as r:
            data = json.load(r)
    except urllib.error.HTTPError as exc:
        raise interp_redo.Backoff(f"the vision worker answered {exc.code}") from None
    except (OSError, ValueError) as exc:
        raise interp_redo.Backoff(f"the vision worker could not be reached: {exc}") from None
    if not isinstance(data, list):
        raise interp_redo.Backoff("the vision worker sent no variant list")
    return [v for v in data if isinstance(v, dict) and v.get("variant")]


def _interp_redo_run(root_id, rel_path, spec, should_stop):
    """Makes one variant for the file as it is now: a complete one in full, a partial one the same
    number of leading segments. -> "done" | "skip" | "gone" | "stopped"; interp_redo.Backoff when
    the worker is away or busy (the GPU is shared with 3D, upscaling and the indexer)."""
    cfg = interp_settings()
    parsed = interp_redo.parse_variant(spec.get("variant"))
    if not cfg.get("enabled") or parsed is None:
        return "skip"
    if parsed["max_height"] != int(cfg.get("max_height") or 2160):
        return "skip"                       # made for a setting that is gone
    file_path = resolve_media_path(root_id, rel_path)
    if not file_path or not os.path.isfile(file_path):
        return "gone"
    if not spec.get("complete") and int(spec.get("segments") or 0) <= 0:
        return "skip"
    if GPU.refusal("interp"):
        raise interp_redo.Backoff(GPU.refusal("interp"))
    status = interp_worker_status()
    if status is None or not status.get("available"):
        raise interp_redo.Backoff("the vision worker cannot be reached or has no interpolation")
    fps = probe_media_details(file_path).get("fps") or 0
    try:
        prefix, _, _ = interp_output_rate(cfg, fps, parsed["args"])
    except (ValueError, LookupError):
        return "skip"
    if prefix != parsed["prefix"]:
        return "skip"                       # the rate ceiling changed: another rendition now
    stat = os.stat(file_path)
    key = interp_key_for(root_id, rel_path, stat.st_size, stat.st_mtime)
    variant = f"{prefix}_h{parsed['max_height']}_r{parsed['mbps']:g}"
    limit = None if spec.get("complete") else int(spec["segments"])
    try:
        total, _init = interp_open_rendition(key, variant, file_path)
        for _ in interp_segment_stream(key, variant, file_path, rel_path, total, limit=limit,
                                       strict=True, should_stop=should_stop):
            pass                            # generating is the point; the bytes are not wanted
    except urllib.error.HTTPError as exc:
        raise interp_redo.Backoff(f"the vision worker answered {exc.code} ({exc.reason})") from None
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        raise interp_redo.Backoff(f"{type(exc).__name__}: {exc}") from None
    return "stopped" if should_stop() else "done"


def interp_redo_after_cut(root_id, rel_path, old):
    """video_trim.py cut (or uncut) the video; `old` is the version before. True when something is to be made again."""
    if not interp_settings().get("enabled"):
        return False
    old_key = interp_key_for(root_id, rel_path, old["size"], old["mtime"])
    try:
        variants = _interp_redo_variants(old_key)
    except interp_redo.Backoff:
        variants = None                 # ask again from the job
    return bool(_interp_redo.schedule(root_id, rel_path, old_key, variants))


def interp_settings_check(clean):
    """Asked before the settings are saved: the cap a new viewer starts with is one of those on offer."""
    caps = clean.get("interpolation.bitrates_mbps", interp_settings().get("bitrates_mbps"))
    if clean.get("interpolation.default_mbps", interp_settings().get("default_mbps")) not in (caps or []):
        return {"interpolation.default_mbps": "must be one of the caps above"}
    return {}


def _interp_gpu_changed():
    """What the worker said under the old GPU setting (or the old worker) is asked again."""
    _interp_worker.update(at=0.0, status=None)


def interp_leaves():
    """Said before the module is removed: what stays, and where. What the worker holds is not asked for here (this is
    read for every look at Settings, Modules); the sentence is true of an empty cache too."""
    parts = []
    text = "Smooth versions made so far stay on the vision worker, which drops the oldest when its cache is full."
    if _interp_redo.jobs:
        text += " %d waiting to be made again after a cut stay in %s." % (len(_interp_redo.jobs), _interp_redo.path)
    return text


def register(core):
    global _interp_redo
    core.bind(globals(), NAMES)
    _interp_redo = interp_redo.InterpRedo(
        os.path.join(core.base_dir, "interp_redo.json"), lambda: downloads_busy(), _interp_redo_variants,
        _interp_redo_run, log=lambda text: print(text, flush=True))
    routes.attach(core.blueprint())
    core.settings({"id": "interpolation", "title": "Smooth motion"}, FIELDS, defaults={"interpolation": DEFAULTS},
                  after="vision_worker", check=interp_settings_check)
    core.provide("interp.redo_after_cut", interp_redo_after_cut)
    core.provide("interp.redo_status", lambda: _interp_redo.status())
    core.provide("interp.leaves", interp_leaves)
    core.on("gpu.changed", _interp_gpu_changed)
    core.on_start(lambda: _interp_redo.start())
