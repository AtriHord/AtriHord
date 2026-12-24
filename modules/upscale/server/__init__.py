"""Live upscaling: a picture or a song's cover somebody keeps looking at, made larger on the vision worker.

/api/media/upscale* and /api/media/upscaled for the library, the same on share links. One job at a time goes to the
worker's /v1/upscale; the copies are kept in a cache of their own (live_upscale.cache_dir) and dropped when nobody
has looked at them for a while.

What the server and other modules get of it (core.provide; without this module they get nothing and go without):
    upscale.busy()                              somebody's own upscale is waiting or running, or the worker cannot
    upscale.artwork(src, kind, size, target)    one picture of the watch site made larger -> the path of the copy
    upscale.lacks()                             why the worker cannot do the watch site's artwork, or ""
    upscale.leaves()                            what stays when the module is removed (Settings, Modules)

Moved out of server.py as it was (SERVER_MODULES_PLAN.md, phase S6): the names of server.py it uses are NAMES below,
bound by register(); its routes are collected in `routes` and put on the module's blueprint there. The cache, the
"live_upscale" block of config.json and upscale_models.json, upscale_covers.json and upscale_cover_edges.json next to
server.py are where they were before.
"""
import hashlib
import io
import json
import math
import os
import re
import secrets
import threading
import time
import unicodedata
import urllib.error
import urllib.request

from flask import jsonify, request, send_file

import gpu_control
import media_ai
import media_dimensions
import module_host

from .settings import DEFAULTS, FIELDS, UPSCALE_PHOTO_MODELS

# What this file uses of server.py (the exports where MODULES is made).
NAMES = ("BASE_DIR", "CONFIG", "DEFAULT_ROOT_ID", "DOWNLOADS_DIR", "GPU", "cache_location",
         "classify_media_type", "find_share", "get_authenticated_user", "get_embedded_cover", "is_admin",
         "media_dimensions_map", "named_folder_rules", "path_allowed_by_share", "require_admin", "resolve_media_path",
         "root_visible_to", "share_root_of", "vision_worker_address", "worker_call")
require_admin = module_host.late_decorator(globals(), "require_admin")
routes = module_host.Routes()

HOLD = None                     # core.hold_while_draining; set by register()
FEATURE = None                  # core.get: what other modules offer; set by register()


# -------------------------------------------------------------------
# Live upscaling
# -------------------------------------------------------------------
# An image someone keeps looking at is upscaled on the vision worker
# (Real-ESRGAN, vision/upscaler.py) until a zoom of `zoom_factor` on their
# screen stays sharp, and the page swaps it in. One job at a time, newest
# first - the picture on screen now matters more than one flicked past a
# minute ago. Results are cached ON THE MEDIA DISK, not /data2: /data2 is a
# thin pool, and write-and-delete churn is exactly what filled it and froze
# this VM in August. Evicted `cache_days` after the last view.

UPSCALE_EXTS = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp"}
# What Florence's caption says about the MEDIUM. Measured 2026-09-14 on 32,755
# captioned files against photos WD14 calls realistic and pixiv/danbooru
# drawings. "anime" is in 19% of photo captions ("a cosplay
# costume, likely inspired by the popular anime series") against 11% of
# drawings', and "painting" (one hanging on the wall) in 0.6% of each - neither
# names a medium. Florence calls drawings "animated" (72%, photos 0.5%) and
# photos of cosplayers "cosplay" (35%, drawings 0.2%). Checked in this order: a
# photo word, an artwork word, then a costume or a photo mentioned in passing,
# which drawings have as well ("an animated woman in a pirate costume").
UPSCALE_CAPTION_PHOTO = re.compile(r"\b(cosplay\w*|selfie|photograph\w*|real[- ]life|wigs?|photo of)\b", re.I)
UPSCALE_CAPTION_ART = re.compile(
    r"\b(animated|animation|illustration\w*|drawing|drawn|artwork|digital art|digital painting|cartoon\w*"
    r"|manga|comic|sketch|chibi|pixel art)\b", re.I)
UPSCALE_CAPTION_COSTUME = re.compile(r"\b(costumes?|photos?)\b", re.I)
UPSCALE_QUEUE_MAX = 8
_upscale_cv = threading.Condition()
_upscale_index = {"loaded": False, "entries": {}, "dirty": False, "dir": None}
_upscale_jobs = {}          # key -> {"status", "error", "at", "spec"}
_upscale_queue = []         # keys waiting, newest last


def upscale_settings():
    merged = json.loads(json.dumps(DEFAULTS))
    merged.update(CONFIG.get("live_upscale") or {})
    return merged


def upscale_cache_dir():
    wanted = upscale_settings().get("cache_dir") or cache_location("upscale", os.path.join(
        os.path.dirname(os.path.realpath(DOWNLOADS_DIR)), "atrihord-upscale-cache"))
    cached = _upscale_index["dir"]
    # On the fallback the wanted place is tried again every ten minutes, so
    # creating it (on /mnt/media that needs root) takes effect without a restart.
    if cached and cached[0] == wanted and (cached[1] == wanted or time.time() - cached[2] < 600):
        return cached[1]
    path = wanted
    try:
        os.makedirs(path, exist_ok=True)
        if not os.access(path, os.W_OK):
            raise OSError("not writable")
    except OSError as exc:
        path = os.path.join(BASE_DIR, "media_upscale_cache")
        os.makedirs(path, exist_ok=True)
        if not cached or cached[1] != path:
            print(f"[Warning] live upscale cache {wanted} unusable ({exc}); using {path} until it is",
                  flush=True)
    if cached and cached[1] != path:
        _upscale_index["loaded"] = False        # another directory, another index
    _upscale_index["dir"] = (wanted, path, time.time())
    return path


def _upscale_entries():
    """The cache index. Caller holds _upscale_cv."""
    if not _upscale_index["loaded"]:
        try:
            with open(os.path.join(upscale_cache_dir(), "index.json"), encoding="utf-8") as fh:
                _upscale_index["entries"] = json.load(fh) or {}
        except (OSError, ValueError):
            _upscale_index["entries"] = {}
        _upscale_index["loaded"] = True
    return _upscale_index["entries"]


def _save_upscale_index():
    """Caller holds _upscale_cv."""
    path = os.path.join(upscale_cache_dir(), "index.json")
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(_upscale_index["entries"], fh, separators=(",", ":"))
    os.replace(path + ".tmp", path)
    _upscale_index["dirty"] = False


def _touch_upscale(key):
    """The cached entry, marked as looked at now - the eviction clock. None for
    a cover's copy over "Largest song cover": a plan at the box can have the
    old copy's key (2x of a 2560 x 1440 cover came back 4x), and it is made
    again under that key within the box."""
    cap = cover_size_cap(upscale_settings())
    with _upscale_cv:
        entry = _upscale_entries().get(key)
        if not entry or _over_cover_cap(entry, cap):
            return None
        entry["last_viewed"] = time.time()
        _upscale_index["dirty"] = True
        return dict(entry)


UPSCALE_MODEL_LABELS = {**UPSCALE_PHOTO_MODELS, "anime": "Real-ESRGAN anime 6B",
                        "general": "Real-ESRGAN x2plus"}


def photo_upscale_model(cfg):
    """The photo upscaler Settings names, or the default for a name the list
    does not offer."""
    model = cfg.get("photo_model")
    return model if model in UPSCALE_PHOTO_MODELS else DEFAULTS["photo_model"]


def upscale_model_from(tags, caption, face, cfg):
    """(model, why) from what the vision models saw - tags as {tag: p}, the
    caption, the best face score: "anime" for artwork, the photo upscaler
    Settings names for photos, cosplay and renders. why is None when nothing
    decided and default_model applied.

    In order: photo tags; the caption naming a photo, then artwork, then a
    costume or a photo in passing (UPSCALE_CAPTION_*); a face detected at least
    face_min_score surely; anime tags. Photo tags come first: WD14 tags a cosplay
    photo "1girl" just like a drawing, but only calls photographs and 3D renders
    "realistic". It leaves many cosplay photos without a photo tag, and for
    those "1girl" - or the word "anime" in the caption - used to pick the anime
    model.
    """
    photo = photo_upscale_model(cfg)
    min_p = float(cfg.get("tag_min_confidence") or 0.35)
    for tag in cfg.get("photo_tags") or []:
        if tags.get(tag, 0) >= min_p:
            return photo, f"tag {tag}"
    if UPSCALE_CAPTION_PHOTO.search(caption):
        return photo, "caption describes a photo"
    if UPSCALE_CAPTION_ART.search(caption):
        return "anime", "caption describes artwork"
    if UPSCALE_CAPTION_COSTUME.search(caption):
        return photo, "caption mentions a costume or a photo"
    min_face = float(cfg.get("face_min_score") or 0.8)
    if min_face < 1 and face >= min_face:
        return photo, f"face detected at {face:.2f}"
    for tag in cfg.get("anime_tags") or []:
        if tags.get(tag, 0) >= min_p:
            return "anime", f"tag {tag}"
    return ("anime" if cfg.get("default_model") == "anime" else photo), None


def film_grain_hint(root_id, rel_path, cfg=None):
    """True when the tagger called this picture film_grain. Only a hint for the
    vision worker, which still measures the grain itself: the tag lowers how
    much it needs to see (JPEG leaves little of subtle grain), and a tagged
    picture whose grain JPEG erased is still left alone."""
    cfg = cfg or upscale_settings()
    try:
        conn = media_ai.connect(BASE_DIR)
        row = conn.execute(
            "SELECT t.p FROM media m JOIN media_tags t ON t.media_id = m.id"
            " WHERE m.root = ? AND m.path = ? AND t.tag = 'film_grain'", (root_id, rel_path)).fetchone()
    except Exception:
        return False
    return bool(row) and (row["p"] or 0.0) >= float(cfg.get("tag_min_confidence") or 0.35)


def choose_upscale_model(root_id, rel_path):
    """(model, why) for a picture, by upscale_model_from's rules on what the
    AI index holds for it."""
    cfg = upscale_settings()
    tags, caption, face = {}, "", 0.0
    try:
        conn = media_ai.connect(BASE_DIR)
        row = conn.execute("SELECT id, caption FROM media WHERE root=? AND path=?",
                           (root_id, rel_path)).fetchone()
        if row:
            caption = row["caption"] or ""
            tags = {r["tag"]: (r["p"] or 0.0) for r in conn.execute(
                "SELECT tag, p FROM media_tags WHERE media_id=?", (row["id"],))}
            face = conn.execute("SELECT MAX(det_score) AS s FROM faces WHERE media_id=?",
                                (row["id"],)).fetchone()["s"] or 0.0
    except Exception as exc:
        print(f"[Warning] upscale model choice: {exc}")
    model, reason = upscale_model_from(tags, caption, face, cfg)
    return model, reason or ("not indexed yet" if not tags and not caption and not face else "no deciding tag")


# THE MODEL FOR ONE FILE, SET BY HAND. The rules answer from what the vision
# models saw, and for some files there is nothing there to read differently:
# twitter/@_m_3030/2092241371868635209_1.jpg is a cosplay photograph that
# Florence captions "The image is animated, giving it a dynamic feel" (an
# artwork word), that WD14 gives no photo tag at all and tags "1girl" 0.99, and
# whose one face scores 0.67 against the 0.8 the face rule needs - three
# independent reasons for the anime model and not one signal for the right one
# This is the escape hatch for those: it wins
# over the whole chain, and the choices made here are the labelled data a real
# photo-vs-drawing classifier will be measured against.
#
# Kept beside the AI index, not in it: the index holds what the models really
# said, and a person disagreeing with the conclusion does not make the caption
# wrong. Same reasoning as upscale_covers.json above.
#
# The KIND is stored ("photo" or "anime"), not the model name, so a file set to
# "photo" follows live_upscale.photo_model when that is changed in Settings -
# the user picked "a photograph", not "4xNomosWebPhoto".
UPSCALE_MODEL_STORE = None      # upscale_models.json next to server.py; set by register()
UPSCALE_MODEL_STORE_MAX = 20000
UPSCALE_MODEL_KINDS = ("photo", "anime")
_model_lock = threading.Lock()
_model_overrides = {"loaded": False, "entries": {}}     # root -> path -> {kind, by, at}


def _model_store():
    """Caller holds _model_lock."""
    if not _model_overrides["loaded"]:
        try:
            with open(UPSCALE_MODEL_STORE, encoding="utf-8") as fh:
                loaded = json.load(fh)
            _model_overrides["entries"] = loaded if isinstance(loaded, dict) else {}
        except (OSError, ValueError):
            _model_overrides["entries"] = {}
        _model_overrides["loaded"] = True
    return _model_overrides["entries"]


def _save_model_store():
    """Caller holds _model_lock."""
    entries = _model_overrides["entries"]
    total = sum(len(paths) for paths in entries.values())
    if total > UPSCALE_MODEL_STORE_MAX:
        # Oldest first: what someone set today is what they still care about.
        flat = sorted((e.get("at") or 0, root, path)
                      for root, paths in entries.items() for path, e in paths.items())
        for _, root, path in flat[:total - UPSCALE_MODEL_STORE_MAX]:
            entries[root].pop(path, None)
    for root in [r for r, paths in entries.items() if not paths]:
        entries.pop(root, None)
    try:
        with open(UPSCALE_MODEL_STORE + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(entries, fh, separators=(",", ":"))
        os.replace(UPSCALE_MODEL_STORE + ".tmp", UPSCALE_MODEL_STORE)
    except OSError as exc:
        print(f"[Warning] live upscale: {UPSCALE_MODEL_STORE} not saved: {exc}", flush=True)


def upscale_model_override(root_id, rel_path):
    """{kind, by, at} for a file whose model was set by hand, or None."""
    with _model_lock:
        entry = (_model_store().get(root_id) or {}).get(rel_path)
        return dict(entry) if isinstance(entry, dict) else None


def set_upscale_model_override(root_id, rel_path, kind, by):
    """kind "photo" or "anime" to set, None to go back to the rules."""
    with _model_lock:
        entries = _model_store()
        if kind is None:
            (entries.get(root_id) or {}).pop(rel_path, None)
        else:
            entries.setdefault(root_id, {})[rel_path] = {"kind": kind, "by": by, "at": time.time()}
        _save_model_store()
    return upscale_model_override(root_id, rel_path)


# Music covers. An audio file's preview shows the cover embedded in it (the
# picture /api/media/thumbnail serves, get_embedded_cover), and that cover is
# upscaled by the same rules as a picture file: the same wait, zoom, limits,
# cache and model rules. The AI index holds no audio, so the question the model
# rules answer from it - photo or artwork? - is asked of the cover itself: the
# vision worker analyses it once (caption, tags, faces, as the indexer does for
# a picture) when the page first asks for the upscale, and the answer is kept
# in upscale_covers.json - not in the index, where it would make songs turn up
# in picture searches.
UPSCALE_COVER_STORE = None      # upscale_covers.json next to server.py; set by register()
UPSCALE_COVER_STORE_MAX = 5000
_cover_lock = threading.Lock()
_cover_sizes = {}          # (full path, size, mtime_ns) -> (w, h), or None for no readable cover
_cover_analysis = {"loaded": False, "entries": {}}
_cover_failures = {}       # store key -> (at, error); not asked again for ten minutes
_cover_busy = set()        # store keys being analysed right now


def upscale_cover_bytes(full):
    cover = get_embedded_cover(full)
    return cover[1] if cover and cover[1] else None


def upscale_cover_size(full, st):
    """(width, height) of the cover in an audio file, or None when it has none.
    Kept per version of the file: the page asks every two seconds while a job
    runs, and reading a cover out means parsing the file."""
    key = (full, st.st_size, st.st_mtime_ns)
    with _cover_lock:
        if key in _cover_sizes:
            return _cover_sizes[key]
    blob = upscale_cover_bytes(full)
    size = media_dimensions.probe_image(io.BytesIO(blob)) if blob else None
    with _cover_lock:
        if len(_cover_sizes) > 2000:
            _cover_sizes.clear()
        _cover_sizes[key] = size
    return size


def _cover_store():
    """What the worker saw in each cover analysed so far. Caller holds _cover_lock."""
    if not _cover_analysis["loaded"]:
        try:
            with open(UPSCALE_COVER_STORE, encoding="utf-8") as fh:
                _cover_analysis["entries"] = json.load(fh) or {}
        except (OSError, ValueError):
            _cover_analysis["entries"] = {}
        _cover_analysis["loaded"] = True
    return _cover_analysis["entries"]


def _cover_known(store_key, st, cfg):
    """(model, why) from a stored analysis of this version of the file, or from a
    failure less than ten minutes old (the default model, and why); None when
    the worker has yet to be asked. Caller holds _cover_lock."""
    entry = _cover_store().get(store_key)
    if entry and entry.get("size") == st.st_size and entry.get("mtime_ns") == st.st_mtime_ns:
        model, reason = upscale_model_from(entry.get("tags") or {}, entry.get("caption") or "",
                                           float(entry.get("face") or 0), cfg)
        return model, "cover: " + (reason or "nothing in it decides")
    failed = _cover_failures.get(store_key)
    if failed and time.time() - failed[0] < 600:
        return upscale_model_from({}, "", 0.0, cfg)[0], f"cover not analysed: {failed[1]}"
    return None


def analyse_cover(blob):
    """(caption, {tag: p}, best face score) for one picture from the vision
    worker's /v1/analyze - the passes the indexer asks for, less OCR. Sent as
    urgent: someone is looking at it, and allow_urgent_anytime in the worker's
    config lets that through outside its processing window."""
    GPU.check("search")
    base, token = vision_worker_address()
    boundary = secrets.token_hex(16).encode()
    body = (b"--" + boundary + b'\r\nContent-Disposition: form-data; name="file"; filename="cover"\r\n'
            b"Content-Type: application/octet-stream\r\n\r\n" + blob + b"\r\n")
    for name, value in (("tasks", "caption,tags,faces"), ("urgent", "1"), ("gpu_task", "search")):
        body += (b"--" + boundary + b'\r\nContent-Disposition: form-data; name="' + name.encode()
                 + b'"\r\n\r\n' + value.encode() + b"\r\n")
    body += b"--" + boundary + b"--\r\n"
    req = urllib.request.Request(base.rstrip("/") + "/v1/analyze", data=body, method="POST")
    req.add_header("Content-Type", "multipart/form-data; boundary=" + boundary.decode())
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        # Up to a minute when the worker has unloaded its models and loads them first.
        with urllib.request.urlopen(req, timeout=180) as r:
            data = json.loads(r.read()) or {}
    except urllib.error.HTTPError as exc:
        text = exc.read()[:1000].decode("utf-8", "replace")
        try:
            detail = json.loads(text) or {}
        except ValueError:
            detail = {}
        raise RuntimeError(f"the vision worker refused it (HTTP {exc.code}): "
                           f"{detail.get('error') or text[:200] or exc.reason}")
    except TimeoutError:
        raise RuntimeError("the vision worker did not answer within 3 minutes")
    except urllib.error.URLError as exc:
        raise RuntimeError(f"the vision worker could not be reached ({exc.reason})")
    if data.get("failed"):
        raise RuntimeError(f"the vision worker could not read the cover: {data['failed'][0].get('error')}")
    result = (data.get("results") or [{}])[0]
    tags = {}
    for entries in (result.get("tags") or {}).values():
        for e in entries or []:
            tags[e["tag"]] = max(tags.get(e["tag"], 0.0), float(e.get("p") or 0))
    face = max((float(f.get("det_score") or 0) for f in result.get("faces") or []), default=0.0)
    return (result.get("caption") or "").strip(), tags, face


def _analyse_cover_now(store_key, rel_path, full, st):
    try:
        blob = upscale_cover_bytes(full)
        if not blob:
            raise RuntimeError("the cover could not be read out of the file")
        caption, tags, face = analyse_cover(blob)
    except Exception as exc:
        print(f"[Warning] live upscale: cover of {rel_path} not analysed: {exc}", flush=True)
        with _cover_lock:
            _cover_failures[store_key] = (time.time(), str(exc)[:200])
        return
    with _cover_lock:
        store = _cover_store()
        store[store_key] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "caption": caption,
                            "tags": {t: round(p, 3) for t, p in tags.items()},
                            "face": round(face, 4), "at": round(time.time())}
        _cover_failures.pop(store_key, None)
        if len(store) > UPSCALE_COVER_STORE_MAX:
            for old in sorted(store, key=lambda k: store[k].get("at") or 0)[:len(store) - UPSCALE_COVER_STORE_MAX]:
                store.pop(old, None)
        try:
            with open(UPSCALE_COVER_STORE + ".tmp", "w", encoding="utf-8") as fh:
                json.dump(store, fh, separators=(",", ":"))
            os.replace(UPSCALE_COVER_STORE + ".tmp", UPSCALE_COVER_STORE)
        except OSError as exc:
            print(f"[Warning] live upscale: {UPSCALE_COVER_STORE} not saved: {exc}", flush=True)


def cover_upscale_model(root_id, rel_path, full, st, analyse):
    """(model, why) for an audio file's cover, by upscale_model_from's rules on
    what the vision worker saw in it. Before the cover is analysed: (None, a
    status for the page) - "none", as nothing can be cached under a model not
    chosen yet, or "working" while another request is asking. With analyse this
    call asks the worker itself, which takes seconds, up to a minute while the
    worker loads its models."""
    store_key = root_id + "\0" + rel_path
    cfg = upscale_settings()
    with _cover_lock:
        known = _cover_known(store_key, st, cfg)
        busy = store_key in _cover_busy
        mine = known is None and analyse and not busy
        if mine:
            _cover_busy.add(store_key)
    if mine:
        try:
            _analyse_cover_now(store_key, rel_path, full, st)
        finally:
            with _cover_lock:
                _cover_busy.discard(store_key)
                known = _cover_known(store_key, st, cfg)
    if known is None:
        return None, ("working" if busy else "none")
    return known


# Soft covers: covers larger than they are sharp. A visualiser channel's 4K
# upload is often a smaller render stretched to 4K, and its cover - a frame of
# it - holds no more than that: "not needed" by its size, soft on the screen
# (user, 2026-09-27: "All music visualizations by MHM and Spirit that are 4K
# are still not sharp. They should also be fed into the upscaler. Geoxor can be
# treated normally, though. There should be a list of folders where the song
# covers are treated as if they were not high enough resolution."). A cover in
# one of live_upscale.soft_cover_folders counts as at most soft_cover_height
# pixels on its short side: it is shrunk to that before the GPU pass and
# upscaled from there like any small cover. A model fed the
# 4K frame itself would see soft edges spread over several pixels and keep
# them; at the size the picture really has, they are one pixel wide and it
# draws them sharp.
#
# Soft covers, found by measuring (user, 2026-09-28: "You may also
# automatically detect when a cover is basically a 4K image that is at most as
# sharp as 1440p ... The info panel must list when this happened."). A cover
# of 4K or more outside the list is measured once per file version
# (cover_edge_steepness): on its strong edges, the share of the edge's
# contrast its steepest single pixel step holds, at 4K. A sharp 4K cover
# limited to 1080p measures about 0.40, to 1440p 0.47; real Geoxor covers
# 0.42-0.77 (median 0.59), MHM and Spirit 0.29-0.54 (median 0.40). At or below
# soft_cover_auto_edge (0.40: no Geoxor cover, 58% of MHM/Spirit, and on a
# contact sheet only visibly blurred covers from other channels) the cover is
# soft, and shrinking it to 1080p first loses nothing it had. What did NOT
# separate them: halving and restoring (PSNR 43 / 45 / 41 dB),
# the energy above 1440p, the spectrum's fall into the noise floor, and how
# much edge steepness a trip through 1440p costs - MHM covers keep fine
# texture above 1440p while their edges are soft, so the soft part is the
# drawing, not a stretch from a smaller size.
#
# Every cover since 2026-09-28 (user: "Ok, apply the measured upscaling
# approach to ALL covers for now."): soft_cover_auto_min_long, default 0,
# instead of 4K only (3800 brings that back). The measurement is in pixels of
# the size it is taken at - the cover fitted into 3840 x 2160, smaller ones as
# they are - so 0.40 means "no sharper than half that size" at every size.
# Half is only how far the measurement vouches for; how far a soft cover IS
# shrunk is soft_cover_height on its short side, like a listed cover (user,
# 2026-09-28, after 1080p covers went to 960 x 540: "Shrinking 1080p by half
# seems like it would loose most of the detail. If somehow possibly, don't
# shrink under 1440p, even if the result is way bigger than needed."). So
# with 1440: a soft 4K cover is taken as 2560 x 1440 and made 2x (5120 x
# 2880 for a 4K screen), a 1440p or 1080p cover is never shrunk, and never
# measured either. The half size still binds if soft_cover_height is set
# lower. Never smaller than max_factor can bring back to the screen, and not
# at all when that leaves more than SOFT_AUTO_MAX_SCALE of the file: a
# shrink that small is not worth the measurement.
_soft_names = {"pair": (None, {})}         # (the catalogue it was built from, {(root, path): all its names})
SOFT_AUTO_MAX_SCALE = 0.8
SOFT_EDGE_STORE = None                      # upscale_cover_edges.json next to server.py; set by register()
SOFT_EDGE_STORE_MAX = 20000
_soft_edge_lock = threading.Lock()         # one measurement at a time; guards the store
_soft_edges = {"loaded": False, "entries": {}}


def _soft_folder_rules(cfg):
    """[(root id or None, folder)] from soft_cover_folders. An entry is a folder
    as the details panel names it - "Downloads / youtube_music/MHM" - or a bare
    path, which counts in every root."""
    return named_folder_rules(cfg.get("soft_cover_folders"))


def _song_names(root_id, rel_path):
    """Every (root, path) the music catalogue knows this file by - its home
    under the channel and the hard links playlists hold of it - so a song
    played from a playlist is in its channel's folder too. Only the name
    asked for while there is no catalogue, or for a file that is not a song
    there. Never starts a catalogue build."""
    now = FEATURE("music.catalog_now")          # None without the music module
    catalog = now() if now is not None else None
    if catalog is None:
        return {(root_id, rel_path)}
    built_from, names = _soft_names["pair"]
    if built_from is not catalog:
        names = {}
        for s in catalog.get("songs") or []:
            group = {(s["root"], s["path"])} | {tuple(n) for n in s.get("names") or []}
            if len(group) > 1:
                for n in group:
                    names[n] = group
        _soft_names["pair"] = (catalog, names)     # one assignment: never a new catalogue with old names
    return names.get((root_id, rel_path)) or {(root_id, rel_path)}


def soft_cover_folder(root_id, rel_path, cfg):
    """The soft_cover_folders entry that holds this audio file under any of its
    names - its folder or one above it - or None."""
    rules = _soft_folder_rules(cfg)
    if not rules:
        return None
    for root, path in sorted(_song_names(root_id, rel_path)):
        path = unicodedata.normalize("NFC", path)
        for rule_root, folder in rules:
            if (rule_root is None or rule_root == root) and path.startswith(folder + "/"):
                return folder
    return None


def soft_cover_blob(blob, size):
    """The cover shrunk to `size` (Lanczos), as PNG so the shrinking is the only
    loss: what the GPU pass of a soft cover starts from."""
    from PIL import Image
    img = Image.open(io.BytesIO(blob))
    img.load()
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA" if "A" in img.getbands() or "transparency" in img.info else "RGB")
    out = io.BytesIO()
    img.resize((int(size[0]), int(size[1])), Image.LANCZOS).save(out, "PNG", compress_level=1)
    return out.getvalue()


def _max_filter(a, r):
    """The maximum over the (2r+1)-square around each pixel (separable)."""
    import numpy as np
    out = a.copy()
    for d in range(1, r + 1):
        np.maximum(out[:, d:], a[:, :-d], out=out[:, d:])
        np.maximum(out[:, :-d], a[:, d:], out=out[:, :-d])
    rows = out.copy()
    for d in range(1, r + 1):
        np.maximum(out[d:, :], rows[:-d, :], out=out[d:, :])
        np.maximum(out[:-d, :], rows[d:, :], out=out[:-d, :])
    return out


def edge_steepness(blob):
    """How steep a picture's edges are as a 3840 x 2160 screen shows it: over
    the pixels near a strong edge (a 7 x 7 window spanning more than 80 grey
    levels), the median of the window's steepest single pixel step over its
    span. 1.0 is a hard one-pixel step. None when there are too few strong
    edges to tell (dark or flat covers) - never taken as soft."""
    import numpy as np
    from PIL import Image
    grey = Image.open(io.BytesIO(blob)).convert("L")
    s = min(3840 / grey.size[0], 2160 / grey.size[1], 1.0)
    if s < 0.999:
        grey = grey.resize((max(1, round(grey.size[0] * s)), max(1, round(grey.size[1] * s))), Image.LANCZOS)
    a = np.asarray(grey, dtype=np.float32)
    span = _max_filter(a, 3) + _max_filter(-a, 3)
    strong = span > 80
    if int(strong.sum()) < 2000:
        return None
    step = np.zeros_like(a)
    step[:, :-1] = np.abs(np.diff(a, axis=1))
    step[:-1, :] = np.maximum(step[:-1, :], np.abs(np.diff(a, axis=0)))
    return float(np.median(_max_filter(step, 3)[strong] / span[strong]))


_UNMEASURED = object()


def _soft_edge_store():
    """Caller holds _soft_edge_lock."""
    if not _soft_edges["loaded"]:
        try:
            with open(SOFT_EDGE_STORE, encoding="utf-8") as fh:
                _soft_edges["entries"] = json.load(fh) or {}
        except (OSError, ValueError):
            _soft_edges["entries"] = {}
        _soft_edges["loaded"] = True
    return _soft_edges["entries"]


def cover_edge_steepness(root_id, rel_path, full, st, measure):
    """edge_steepness of this version of an audio file's cover, measured once
    and kept in upscale_cover_edges.json (None: too few edges to tell). Not
    measured yet and `measure` off - the page's check on opening, which has to
    answer at once - gives _UNMEASURED."""
    store_key = root_id + "\0" + rel_path

    def known():
        entry = _soft_edge_store().get(store_key)
        if entry and entry.get("size") == st.st_size and entry.get("mtime_ns") == st.st_mtime_ns:
            return entry.get("edge")
        return _UNMEASURED

    with _soft_edge_lock:
        value = known()
    if value is not _UNMEASURED or not measure:
        return value
    # Under the lock: two asks for one cover measure it once. Half a second of
    # CPU on a 4K cover, then never again for this version of the file.
    with _soft_edge_lock:
        value = known()
        if value is not _UNMEASURED:
            return value
        try:
            blob = upscale_cover_bytes(full)
            value = edge_steepness(blob) if blob else None
        except Exception as exc:
            # Not stored: the next ask tries again. None is "not soft".
            print(f"[Warning] live upscale: cover of {rel_path} not measured: {exc}", flush=True)
            return None
        store = _soft_edge_store()
        store[store_key] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns,
                            "edge": None if value is None else round(value, 4), "at": round(time.time())}
        if len(store) > SOFT_EDGE_STORE_MAX:
            for old in sorted(store, key=lambda k: store[k].get("at") or 0)[:len(store) - SOFT_EDGE_STORE_MAX]:
                store.pop(old, None)
        try:
            with open(SOFT_EDGE_STORE + ".tmp", "w", encoding="utf-8") as fh:
                json.dump(store, fh, separators=(",", ":"))
            os.replace(SOFT_EDGE_STORE + ".tmp", SOFT_EDGE_STORE)
        except OSError as exc:
            print(f"[Warning] live upscale: {SOFT_EDGE_STORE} not saved: {exc}", flush=True)
    return value


_worker_upscale_limit = {"px": None, "at": 0.0}
_worker_upscale_limit_lock = threading.Lock()


def worker_upscale_limit_px(refresh=False):
    """The vision worker's own ceiling on an upscale's output (upscale_max_output_px
    in its /v1/status), cached five minutes; None when it cannot be asked. Plans
    stay within the lower of this and the "Largest result" setting - the two used
    to be independent, so a 256 MP setting planned jobs a 64 MP worker refused
    with HTTP 413. The lock is held across the request: one call at a time."""
    with _worker_upscale_limit_lock:
        cached = _worker_upscale_limit
        if not refresh and cached["at"] and time.time() - cached["at"] < 300:
            return cached["px"]
        base, token = vision_worker_address()
        req = urllib.request.Request(base.rstrip("/") + "/v1/status")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                px = int((json.loads(r.read()) or {}).get("upscale_max_output_px") or 0) or None
        except (OSError, ValueError):
            px = cached["px"]              # keep what was known; the worker may be restarting
        cached.update(px=px, at=time.time())
        return px


def note_worker_upscale_limit(px):
    with _worker_upscale_limit_lock:
        _worker_upscale_limit.update(px=px, at=time.time())


# Under this much room a megapixel limit leaves nothing worth a GPU pass, and the
# file is shown as it is.
UPSCALE_MIN_SCALE = 1.1


def cover_size_cap(cfg):
    """(width, height) no song cover's upscaled copy may exceed, or None.
    User, 2026-09-28: "cap the size of song cover upscale files that are cached
    to 8K (7680 x 4320) after the removal of the black bars. Downscaling after
    upscaling is allowed." - "the cap should be a setting". A box, not
    megapixels: a square or portrait cover stops at its height, as it would on
    that screen. Black bars are to be cut out of the cover file itself (the
    border cropping), so once that has run the size planned from is the
    picture without them."""
    raw = str(cfg.get("cover_max_size", "7680x4320") or "").lower().replace("×", "x").replace(" ", "")
    w, _, h = raw.partition("x")
    try:
        w, h = int(w), int(h)
    except ValueError:
        return None
    return (w, h) if w > 0 and h > 0 else None


def _over_cover_cap(entry, cap):
    out = entry.get("out") or [0, 0]
    return bool(cap and entry.get("cover") and (out[0] > cap[0] or out[1] > cap[1]))


def plan_upscale(root_id, rel_path, need_w, need_h, analyse=False):
    """(job spec, None), or (None, a status for the page). An audio file is
    planned for its cover ("Music covers" above). analyse lets this call have
    the worker analyse a cover the model choice has not seen yet: the page's
    ask after view_seconds does, its check on opening does not."""
    cfg = upscale_settings()
    if not cfg.get("enabled"):
        return None, {"status": "disabled"}
    full = resolve_media_path(root_id, rel_path)
    if not full or not os.path.isfile(full):
        return None, {"status": "missing"}
    cover = classify_media_type(full) == "audio"
    if not cover and os.path.splitext(full)[1].lower() not in UPSCALE_EXTS:
        return None, {"status": "unsupported"}
    st = os.stat(full)
    dims = None if cover else media_dimensions_map().get(media_dimensions.key_for(root_id, rel_path))
    if cover:
        width, height = upscale_cover_size(full, st) or (0, 0)
    elif dims and len(dims) > 2 and dims[2] == st.st_size:
        width, height = dims[0], dims[1]
    else:
        width, height = media_dimensions.probe_image(full) or (0, 0)
    if not width or not height:
        return None, {"status": "unsupported"}
    # A soft cover is planned as the smaller picture it really is: `width` and
    # `height` are that size from here on, and _run_upscale sends it shrunk.
    soft = None
    if cover:
        short = int(cfg.get("soft_cover_height") or 0)
        folder = soft_cover_folder(root_id, rel_path, cfg) if short else None
        if folder:
            # Shrunk to soft_cover_height when larger. A listed cover at or
            # under it is soft at its own size, and upscaled all the same: the
            # folder says its covers are never sharp enough (user, 2026-09-28,
            # of a 2560 x 1440 MHM cover "not needed" on a 1440p screen: "This
            # should not have happened").
            s = min(1.0, short / min(width, height))
            soft = {"height": min(short, min(width, height)), "folder": folder, "file": [width, height],
                    "size": [max(1, round(width * s)), max(1, round(height * s))]}
        elif cfg.get("soft_cover_auto", True) and max(width, height) >= int(cfg.get("soft_cover_auto_min_long") or 0):
            # soft_cover_height on the short side, like a listed cover; never
            # below half the size edge_steepness measures at (fitted into 3840
            # x 2160), nor smaller than max_factor brings back to the screen.
            fit = min(3840 / width, 2160 / height, 1.0)
            s = max(fit / 2, short / min(width, height),
                    max(need_w / width, need_h / height) / max(2, int(cfg.get("max_factor") or 4)))
            size = [max(1, round(width * s)), max(1, round(height * s))]
            # On every screen: a soft cover is upscaled even where its soft
            # size already fills it (below), so the answer depends on it.
            if s <= SOFT_AUTO_MAX_SCALE:
                edge = cover_edge_steepness(root_id, rel_path, full, st, measure=analyse)
                if edge is _UNMEASURED:
                    return None, {"status": "none", "unmeasured": True}
                limit = float(cfg.get("soft_cover_auto_edge") or 0)
                if edge is not None and edge <= limit:
                    soft = {"height": min(size), "folder": None, "file": [width, height], "size": size,
                            "auto": {"edge": round(edge, 3), "limit": round(limit, 3)}}
        if soft:
            width, height = soft["size"]
    # A soft cover is never "not needed": it goes through the upscaler on
    # every screen, 2x at least from its soft size, however much bigger than
    # the screen that is (user, 2026-09-28, after a listed 4K cover taken as
    # 2560 x 1440 came out "not needed" on a 1440p screen: "don't shrink under
    # 1440p, even if the result is way bigger than needed" / "This should not
    # have happened").
    if not soft and width >= need_w and height >= need_h:
        return None, {"status": "not_needed", "width": width, "height": height, **({"soft": soft} if soft else {})}
    ratio = max(need_w / width, need_h / height)
    # The smallest whole factor that reaches the zoom - never below 2, since a
    # result barely larger than the original is not worth a GPU pass - up to
    # max_factor. Whole factors keep one cached copy good for many screens.
    # 1e-9: a ratio of 2.0000000001 out of float division is still 2x.
    needed = max(2, math.ceil(ratio - 1e-9))
    wanted = min(needed, max(2, int(cfg.get("max_factor") or 4)))
    # The lower of the "Largest result" setting and the vision worker's own
    # ceiling - and which one it was, because the details panel names it.
    setting_px = float(cfg.get("max_output_megapixels") or 64) * 1e6
    worker_px = worker_upscale_limit_px()
    max_px, limit_by = setting_px, "setting"
    if worker_px and worker_px < setting_px:
        max_px, limit_by = float(worker_px), "worker"
    area = width * height
    limited = None
    if area * wanted * wanted <= max_px:
        factor, target = wanted, (width * wanted, height * wanted)
        if wanted < needed:
            limited = {"needed": needed, "by": "max_factor"}
    else:
        # Bound by megapixels: the LARGEST picture within the limit, at whatever
        # scale that is. The limit caps what is served; it is never a reason to
        # serve less (a whole factor below it) or nothing. Only a file already
        # about as large as the limit is left as it is.
        scale = math.sqrt(max_px / area)
        if scale < UPSCALE_MIN_SCALE:
            return None, {"status": "too_large", "width": width, "height": height,
                          "original_mp": round(area / 1e6, 1),
                          "limit_mp": round(max_px / 1e6, 1), "limit_by": limit_by}
        target = (int(width * scale), int(height * scale))
        factor = math.ceil(scale)
        limited = {"needed": needed, "by": limit_by, "limit_mp": round(max_px / 1e6, 1)}
    max_scale = max(2, int(cfg.get("max_factor") or 4))
    # A song cover's copy fits "Largest song cover": the model still runs its
    # whole factor, the worker shrinks the pass into the box - this target, and
    # max_scale for a pass that overshoots it (a 4x model on a 2560 x 1440
    # cover came back 10240 x 5760: 68 such copies in the cache on 2026-09-28).
    cap = cover_size_cap(cfg) if cover else None
    if cap:
        cap_scale = min(cap[0] / width, cap[1] / height)
        max_scale = min(max_scale, cap_scale)
        if target[0] > cap[0] or target[1] > cap[1]:
            if cap_scale < UPSCALE_MIN_SCALE:
                return None, {"status": "too_large", "width": width, "height": height,
                              "original_mp": round(area / 1e6, 1), "limit_by": "cover_size",
                              "limit_size": list(cap)}
            target = (min(cap[0], int(width * cap_scale)), min(cap[1], int(height * cap_scale)))
            factor = math.ceil(cap_scale - 1e-9)
            limited = {"needed": needed, "by": "cover_size", "size": list(cap)}
    if cover:
        model, reason = cover_upscale_model(root_id, rel_path, full, st, analyse)
        if not model:
            return None, {"status": reason}
    else:
        model, reason = choose_upscale_model(root_id, rel_path)
    # Set by hand for this one file: it wins over every rule, covers included.
    # The model is in the cache key, so flipping back and forth costs one GPU
    # pass each way and then never again - the other copy is still cached.
    override = upscale_model_override(root_id, rel_path)
    if override:
        model = "anime" if override.get("kind") == "anime" else photo_upscale_model(cfg)
        reason = f"set by hand ({override.get('by') or 'unknown'})"
    # Film grain is put back on artwork only: the photo models were chosen for
    # how they handle a photo's own noise, and a camera's noise is not a texture
    # someone laid there on purpose.
    grain = model == "anime" and bool(cfg.get("restore_grain", True))
    # A whole factor keys as it always did ("3"); a size at a limit keys by that
    # size, so the two can never be mistaken for each other. Grain is part of
    # the key: a copy made without it is made again, once, when next viewed -
    # and so is one made with an older way of drawing it (GRAIN_VERSION).
    size_key = str(factor) if target == (width * factor, height * factor) else f"{target[0]}x{target[1]}"
    # A soft cover's copy is another picture than one upscaled from the whole
    # cover: its own key, and the lookups keep the two apart (cached_upscale_of).
    raw = "\0".join((root_id, rel_path, str(st.st_size), str(st.st_mtime_ns), size_key,
                     model + (f"+grain{GRAIN_VERSION}" if grain else "") + (f"+soft{soft['height']}" if soft else "")))
    return {"key": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40], "root": root_id,
            "path": rel_path, "full": full, "factor": factor, "model": model,
            "grain": grain, "grain_hint": grain and film_grain_hint(root_id, rel_path, cfg),
            "grain_version": GRAIN_VERSION if grain else None,
            "reason": reason, "src": [width, height], "limited": limited,
            "override": override.get("kind") if override else None,
            "target": list(target), "scale": round(target[0] / width, 2), "cover": cover,
            "soft": soft, "version": upscale_version(st),
            # The bounds a pass that overshoots the target may be served within.
            "max_px": int(max_px), "max_scale": max_scale}, None


GRAIN_INFO_KEYS = ("added", "why", "sigma", "kept", "added_sigma", "mono", "size", "fine", "hinted", "seconds")

# How the vision worker draws film grain (vision/grain.py). Bump it with every
# change to what grain.py draws: a copy made with grain under an older version
# is then made again when next viewed, instead of waiting for Settings > Clear
# cache. 2: grain drawn twice as fine as the original's pixels (user,
# 2026-09-22: "The grain should be higher frequency" - "2x finer A looks good").
GRAIN_VERSION = 2


def parse_grain_header(raw):
    """What the vision worker did about film grain (its X-Upscale-Grain
    header), reduced to the fields the details panel shows - or None when it
    was not asked or sent nothing readable. A worker from before grain.py
    sends no header at all."""
    if not raw:
        return None
    try:
        info = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(info, dict):
        return None
    out = {}
    for key in GRAIN_INFO_KEYS:
        value = info.get(key)
        if isinstance(value, bool) or (key in ("added", "hinted") and value is not None):
            out[key] = bool(value)
        elif isinstance(value, (int, float)):
            out[key] = round(float(value), 3)
        elif isinstance(value, str):
            out[key] = value[:200]
    return out if "added" in out else None


WORKER_FEATURES_S = 60
_worker_features = {"at": 0.0, "have": None}


def worker_lacks(model):
    """Why the vision worker cannot upscale with `model`: that it is not installed there. "" when it is, or when the
    worker does not say (away, wrong token, older than /v1/features): only its own "missing" may refuse work. The
    texts name no file and no address: visitors of a share see them too."""
    if time.time() - _worker_features["at"] > WORKER_FEATURES_S:
        got = worker_call("/v1/features")
        have = got["data"].get("features") if got["state"] == "ok" else None
        _worker_features.update(at=time.time(), have=have if isinstance(have, dict) else None)
    entry = (_worker_features["have"] or {}).get("ultrasharp" if model == "ultrasharp" else "upscale")
    if not isinstance(entry, dict):
        return ""
    models = entry.get("models")
    if entry.get("ok") and (not isinstance(models, list) or model in models):
        return ""
    if model != "ultrasharp" and not entry.get("ok"):
        return "upscaling is not installed on the GPU worker"
    return "the GPU worker does not have the model %s" % UPSCALE_MODEL_LABELS.get(model, model)


class UpscaleLimitError(RuntimeError):
    """The worker refused an output over its own ceiling (HTTP 413)."""

    def __init__(self, message, max_output_px):
        super().__init__(message)
        self.max_output_px = max_output_px


def _run_upscale(spec):
    GPU.check("upscale")
    lacks = worker_lacks(spec["model"])
    if lacks:
        raise gpu_control.Refused(lacks)
    cfg = upscale_settings()
    base, token = vision_worker_address()
    if spec.get("cover"):
        blob = upscale_cover_bytes(spec["full"])
        if not blob:
            raise RuntimeError("the cover could not be read out of the file")
        # A listed cover no larger than soft_cover_height goes as it is.
        if spec.get("soft") and list(spec["soft"].get("file") or []) != list(spec["src"]):
            blob = soft_cover_blob(blob, spec["src"])
    else:
        with open(spec["full"], "rb") as fh:
            blob = fh.read()
    boundary = secrets.token_hex(16).encode()
    body = (b"--" + boundary + b'\r\nContent-Disposition: form-data; name="file"; filename="image"\r\n'
            b"Content-Type: application/octet-stream\r\n\r\n" + blob + b"\r\n")
    target = spec.get("target") or [spec["src"][0] * spec["factor"], spec["src"][1] * spec["factor"]]
    # keep_larger: when the model passes overshoot the target, the worker hands
    # the larger picture back instead of shrinking it (within max_px / max_scale).
    for name, value in (("model", spec["model"]), ("factor", str(spec["factor"])),
                        ("width", str(target[0])), ("height", str(target[1])),
                        ("quality", str(cfg.get("quality") or 92)), ("keep_larger", "1"),
                        ("max_px", str(spec.get("max_px") or 0)), ("max_scale", str(spec.get("max_scale") or 0)),
                        ("grain", "1" if spec.get("grain") else "0"),
                        ("grain_hint", "1" if spec.get("grain_hint") else "0")):
        body += (b"--" + boundary + b'\r\nContent-Disposition: form-data; name="' + name.encode()
                 + b'"\r\n\r\n' + value.encode() + b"\r\n")
    body += b"--" + boundary + b"--\r\n"
    req = urllib.request.Request(base.rstrip("/") + "/v1/upscale", data=body, method="POST")
    req.add_header("Content-Type", "multipart/form-data; boundary=" + boundary.decode())
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            data = r.read()
            ctype = (r.headers.get("Content-Type") or "image/webp").split(";")[0]
            size = r.headers.get("X-Upscale-Size") or "0x0"
            seconds = float(r.headers.get("X-Upscale-Seconds") or 0)
            grain_info = parse_grain_header(r.headers.get("X-Upscale-Grain"))
    except urllib.error.HTTPError as exc:
        # What the worker said, as words for the details panel - not its JSON.
        body = exc.read()[:1000].decode("utf-8", "replace")
        try:
            detail = json.loads(body) or {}
        except ValueError:
            detail = {}
        if detail.get("gpu"):                    # the worker's GPU setting, or the card is missing
            GPU.wake.set()
            raise gpu_control.Refused(detail.get("error") or "no GPU for upscaling")
        if exc.code == 413 and detail.get("max_output_px"):
            raise UpscaleLimitError(detail.get("error") or "over the worker's limit", int(detail["max_output_px"]))
        raise RuntimeError(f"the vision worker refused it (HTTP {exc.code}): "
                           f"{detail.get('error') or body[:200] or exc.reason}")
    except TimeoutError:
        raise RuntimeError("the vision worker did not answer within 10 minutes")
    except urllib.error.URLError as exc:
        raise RuntimeError(f"the vision worker could not be reached ({exc.reason})")
    ext = {"image/webp": ".webp", "image/png": ".png", "image/jpeg": ".jpg"}.get(ctype, ".webp")
    name = spec["key"] + ext
    target = os.path.join(upscale_cache_dir(), name)
    with open(target + ".part", "wb") as fh:
        fh.write(data)
    os.replace(target + ".part", target)
    out_w, _, out_h = size.partition("x")
    now = time.time()
    return {"root": spec["root"], "path": spec["path"], "factor": spec["factor"],
            "model": spec["model"], "reason": spec["reason"], "file": name, "bytes": len(data),
            "src": spec["src"], "out": [int(out_w or 0), int(out_h or 0)], "limited": spec.get("limited"),
            # The scale actually served, which is more than planned when a pass overshot.
            "scale": (round(int(out_w) / spec["src"][0], 2) if out_w and spec["src"][0] else spec.get("scale")),
            "seconds": round(seconds, 2), "created": now, "last_viewed": now,
            # Asked, whatever the worker answered: that is what the cache
            # lookup matches on (a worker without grain.py sends no answer).
            **({"grain_asked": True, "grain_version": spec.get("grain_version") or 1} if spec.get("grain") else {}),
            **({"grain": grain_info} if grain_info else {}),
            **({"version": spec["version"]} if spec.get("version") else {}),
            **({"cover": True} if spec.get("cover") else {}),
            **({"soft": spec["soft"]} if spec.get("soft") else {})}


def _upscale_worker_loop():
    while True:
        HOLD()                                      # no new upscale while a restart waits
        with _upscale_cv:
            while not _upscale_queue:
                _upscale_cv.wait()
            key = _upscale_queue.pop()               # newest first
            job = _upscale_jobs.get(key)
            if not job or job["status"] != "queued":
                continue
            job["status"], job["at"] = "working", time.time()
            spec = job["spec"]
        try:
            entry = _run_upscale(spec)
            with _upscale_cv:
                _upscale_entries()[key] = entry
                _save_upscale_index()
                _upscale_jobs.pop(key, None)
        except UpscaleLimitError as exc:
            # The worker's ceiling is lower than what was planned with (it changed
            # since it was read): remember it and drop the job, so the next poll
            # plans within it at once instead of showing a failure for ten minutes.
            print(f"[Info] live upscale of {spec['path']} re-planned: {exc}", flush=True)
            note_worker_upscale_limit(exc.max_output_px)
            with _upscale_cv:
                _upscale_jobs.pop(key, None)
        except gpu_control.Refused as exc:
            # Switched off while it waited: not a failure of this picture. The page's next
            # ask gets the reason (upscale_answer).
            print(f"[Info] live upscale of {spec['path']} dropped: {exc}", flush=True)
            with _upscale_cv:
                _upscale_jobs.pop(key, None)
        except Exception as exc:
            print(f"[Warning] live upscale failed for {spec['path']}: {exc}", flush=True)
            with _upscale_cv:
                _upscale_jobs[key] = {"status": "failed", "error": str(exc)[:300],
                                      "at": time.time(), "spec": spec}


def upscale_evict_once():
    """Drops what nobody has looked at for cache_days, then the least recently
    viewed until the cache fits cache_max_gb. Returns how many went."""
    cfg = upscale_settings()
    cache = upscale_cache_dir()
    now = time.time()
    max_age = float(cfg.get("cache_days") or 7) * 86400
    max_bytes = float(cfg.get("cache_max_gb") or 20) * 1024 ** 3
    cap = cover_size_cap(cfg)
    removed = 0
    with _upscale_cv:
        entries = _upscale_entries()
        for key, entry in list(entries.items()):
            path = os.path.join(cache, entry.get("file") or "")
            # A cover's copy over "Largest song cover" is never shown again
            # (cached_upscale_of), so it only takes room.
            if (now - float(entry.get("last_viewed") or 0) > max_age or not os.path.isfile(path)
                    or _over_cover_cap(entry, cap)):
                try:
                    os.remove(path)
                except OSError:
                    pass
                entries.pop(key, None)
                removed += 1
        total = sum(int(e.get("bytes") or 0) for e in entries.values())
        for key, entry in sorted(entries.items(), key=lambda kv: kv[1].get("last_viewed") or 0):
            if total <= max_bytes:
                break
            try:
                os.remove(os.path.join(cache, entry["file"]))
            except OSError:
                pass
            total -= int(entry.get("bytes") or 0)
            entries.pop(key, None)
            removed += 1
        if removed or _upscale_index["dirty"]:
            _save_upscale_index()
        known = {e.get("file") for e in entries.values()}
    # A file with no index entry: a crash between writing it and the index.
    for name in os.listdir(cache):
        full = os.path.join(cache, name)
        if name.startswith("index.json") or name in known:
            continue
        try:
            if now - os.path.getmtime(full) > 86400:
                os.remove(full)
                removed += 1
        except OSError:
            pass
    return removed


def _upscale_maintenance_loop():
    """Saves the last-viewed clock every five minutes, evicts hourly."""
    ticks = 0
    while True:
        try:
            if ticks % 12 == 0:
                gone = upscale_evict_once()
                if gone:
                    print(f"[Info] live upscale cache: evicted {gone}", flush=True)
            elif _upscale_index["dirty"]:
                with _upscale_cv:
                    _save_upscale_index()
        except Exception as exc:
            print(f"[Warning] live upscale maintenance: {exc}", flush=True)
        ticks += 1
        time.sleep(300)


@routes.route("/api/media/upscale/config", methods=["GET"])
def media_upscale_config():
    """What the preview needs to decide when to ask."""
    if not get_authenticated_user():
        return jsonify({"error": "Unauthorized"}), 401
    cfg = upscale_settings()
    # The labels name the model in the details panel and on the chip.
    return jsonify({**{k: cfg.get(k) for k in ("enabled", "view_seconds", "zoom_factor")},
                    # Which of the photo models "set to photograph" means today.
                    "photo_model": photo_upscale_model(cfg),
                    "model_labels": UPSCALE_MODEL_LABELS})


@routes.route("/api/media/upscale/model", methods=["POST"])
def media_upscale_model():
    """Body {root, path, model: "photo" | "anime" | null}: the model for ONE
    file when the rules got it wrong, null to go back to the rules. The page
    then asks for the upscale again; the copy made under the old model stays
    cached, so going back is instant.

    Anyone who may see the library may set it - the same reach as the rest of
    the upscale API - and who set it is kept, because it is one shared answer
    for everybody rather than a per-account preference like a favourite."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    root_id = (data.get("root") or DEFAULT_ROOT_ID).strip()
    rel_path = (data.get("path") or "").strip("/").replace("\\", "/")
    kind = data.get("model")
    if kind is not None and kind not in UPSCALE_MODEL_KINDS:
        return jsonify({"error": 'model must be "photo", "anime" or null'}), 400
    if not rel_path or not root_visible_to(user, root_id):
        return jsonify({"error": "Forbidden"}), 403
    set_upscale_model_override(root_id, rel_path, kind, user["username"])
    model = None if kind is None else ("anime" if kind == "anime" else photo_upscale_model(upscale_settings()))
    print(f"upscale model for {root_id}/{rel_path} set to {kind or 'automatic'} by {user['username']}",
          flush=True)
    return jsonify({"override": kind, "model": model,
                    "label": UPSCALE_MODEL_LABELS.get(model) if model else None})


@routes.route("/api/media/upscale", methods=["POST"])
def media_upscale():
    """Body: {root, path, need_w, need_h, check_only}. need_* is the pixel size
    the image must reach to stay sharp at the zoom factor on the viewer's
    screen. check_only answers from the cache without starting a job - the
    page asks that the moment an image opens, so something upscaled on an
    earlier visit is swapped in without waiting again."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    root_id = (data.get("root") or DEFAULT_ROOT_ID).strip()
    rel_path = (data.get("path") or "").strip("/").replace("\\", "/")
    if not rel_path or not root_visible_to(user, root_id):
        return jsonify({"error": "Forbidden"}), 403
    answer, code = upscale_answer(root_id, rel_path, data, lambda key: f"/api/media/upscaled?key={key}")
    return jsonify(answer), code


def _ready_answer(key, entry, url_for):
    # The override is read fresh rather than taken from the entry: a copy made
    # before the model was set by hand is still the right copy whenever the
    # hand-picked model is the one the rules chose anyway, and the panel must
    # still show that it is set.
    #
    # The url names the copy's making, not only its key: the key stays the same
    # when a copy is made again (Clear cache, or a worker change such as film
    # grain), and the browser keeps a fetched copy for a day - it showed the
    # old grainless picture under a panel describing the new one (2026-09-22).
    return {"status": "ready", "url": f"{url_for(key)}&v={int(entry.get('created') or 0)}",
            # .get: an entry written before those keys existed still answers,
            # with no override rather than a 500 for the picture on screen.
            "override": (upscale_model_override(entry.get("root"), entry.get("path")) or {}).get("kind"),
            "factor": entry["factor"], "model": entry["model"],
            "reason": entry.get("reason"), "width": entry["out"][0],
            "height": entry["out"][1], "seconds": entry.get("seconds"),
            "created": entry.get("created"), "limited": entry.get("limited"),
            "ext": os.path.splitext(entry.get("file") or "")[1],
            "scale": entry.get("scale") or entry["factor"], "cover": bool(entry.get("cover")),
            # What the worker did about film grain, when it was asked (artwork).
            "grain": entry.get("grain"),
            # A soft cover: the size it was taken as, and why ("Soft covers").
            "soft": entry.get("soft")}


def upscale_version(st):
    """The source file as it is now: a cached copy of any other version is
    of another picture."""
    return f"{st.st_size}:{st.st_mtime_ns}"


def cached_upscale_of(root_id, rel_path, want=None, model=None, grain=None, soft=None):
    """(key, entry) of the best cached copy of this file as it is now, or None.

    A copy is looked up by the exact plan - factor and model - so the same
    picture opened at another window size, on a phone or on a screen with
    another pixel density, found nothing and waited out view_seconds while a
    copy sat in the cache (user, 2026-09-18: "Upscaled media should always be
    fetched instantly if it is already in cache"). Any copy of the same file
    version will do, whatever its factor: the smallest that covers `want`
    (the planned output size), else the largest there is.

    With a `model` - the plan named one - only copies made with that model
    count. A different model means Settings (or new tags) now want another
    picture, and serving the old one instantly would mean the new one is
    never made. Without a plan (not needed at this size, a cover not analysed
    yet) any copy counts. `grain` the same way: a plan that puts film grain back
    takes only copies made that way (and one without, only copies made
    without), or a copy from before grain.py would be served forever. A copy
    with grain also has to be of the current GRAIN_VERSION; one without the
    mark is from version 1. `soft` too (the soft_cover_height a plan shrinks
    the cover to, 0 for none): a copy upscaled from the whole cover is not the
    one a soft cover's plan wants, however large - or the 2560 x 1440 covers
    upscaled before their folder was listed would be served forever.

    A copy made since 2026-09-18 carries the version it was made from. An
    older one is accepted only if its key, recomputed with the file's CURRENT
    size and mtime and its own factor (or size, if made at a limit) and model,
    is its key - which rejects a copy of a file replaced since.
    """
    full = resolve_media_path(root_id, rel_path)
    try:
        st = os.stat(full) if full else None
    except OSError:
        st = None
    if st is None:
        return None
    version = upscale_version(st)
    # Without a plan any copy may be shown - but one made the way the settings
    # make copies now comes first. Otherwise an old copy without film grain
    # and the new one with it tie on size, the older wins, and a cover looked
    # at from the cache kept showing the grainless one (user, 2026-09-22: "at
    # least for song covers, the upscale is not re-done").
    cfg = upscale_settings()
    prefer_grain = bool(cfg.get("restore_grain", True)) if grain is None else None
    # A cover's copy larger than "Largest song cover" is never shown: it is made
    # again within it (and the cache sweep drops it, upscale_evict_once).
    cap = cover_size_cap(cfg)
    best = None
    with _upscale_cv:
        for key, e in _upscale_entries().items():
            if e.get("root") != root_id or e.get("path") != rel_path:
                continue
            if _over_cover_cap(e, cap):
                continue
            if model and e.get("model") != model:
                continue
            with_grain = bool(e.get("grain_asked"))
            grain_now = with_grain and int(e.get("grain_version") or 1) == GRAIN_VERSION
            if grain is not None and (with_grain != bool(grain) or (grain and not grain_now)):
                continue
            if soft is not None and int((e.get("soft") or {}).get("height") or 0) != soft:
                continue
            if e.get("version"):
                if e["version"] != version:
                    continue
            else:
                out = e.get("out") or [0, 0]
                # Keyed by its whole factor, or by its size when made at a limit
                # (plan_upscale) - which the copy came out at: all 58 copies in
                # the cache on 2026-09-18 matched one or the other.
                if not any(hashlib.sha256("\0".join((root_id, rel_path, str(st.st_size), str(st.st_mtime_ns),
                                                     size_key, str(e.get("model")))).encode("utf-8"))
                           .hexdigest()[:40] == key
                           for size_key in (str(e.get("factor")), f"{out[0]}x{out[1]}")):
                    continue
            out = e.get("out") or [0, 0]
            area = out[0] * out[1]
            covers = bool(want) and out[0] >= want[0] and out[1] >= want[1]
            current_way = prefer_grain is None or (grain_now if prefer_grain else not with_grain)
            rank = (covers, current_way, -area if covers else area)
            if best is None or rank > best[0]:
                best = (rank, key)
    if best is None:
        return None
    entry = _touch_upscale(best[1])
    return (best[1], entry) if entry else None


def upscale_answer(root_id, rel_path, data, url_for):
    """(answer, HTTP status) to one ask for an upscale, from the library
    (media_upscale) or a share page (public_share_upscale), once the caller has
    checked the file is theirs to see: plan it, answer from the cache, or queue
    it. url_for(key) is where that page fetches a finished copy."""
    try:
        need_w = max(1, int(data.get("need_w") or 0))
        need_h = max(1, int(data.get("need_h") or 0))
    except (TypeError, ValueError):
        return {"error": "need_w and need_h must be numbers"}, 400

    gpu_off = GPU.refusal("upscale")
    spec, status = plan_upscale(root_id, rel_path, need_w, need_h, analyse=not data.get("check_only") and not gpu_off)
    if status:
        # Not planned this time - no need at this size, over a limit, a cover
        # not analysed yet - but a copy already made is still shown at once.
        # Off, missing and unsupported mean no copy at all. So is a cover not
        # measured yet ("Soft covers, found by measuring"): a copy made before
        # every cover was measured may be one upscaled from the soft full size,
        # and once shown the page never asks - the cover would never be
        # measured. The page asks at once for a song; that ask measures, and a
        # cover found sharp gets its old copy back from the cache.
        if status.pop("unmeasured", False):
            return ({"status": "disabled", "reason": gpu_off} if gpu_off else status), 200
        if status.get("status") not in ("disabled", "missing", "unsupported"):
            hit = cached_upscale_of(root_id, rel_path)
            if hit:
                return _ready_answer(hit[0], hit[1], url_for), 200
        if gpu_off and status.get("status") in ("none", "working"):
            return {"status": "disabled", "reason": gpu_off}, 200
        return status, 200
    key = spec["key"]
    entry = _touch_upscale(key)
    if entry:
        return _ready_answer(key, entry, url_for), 200
    hit = cached_upscale_of(root_id, rel_path, want=spec.get("target"), model=spec.get("model"),
                            grain=spec.get("grain"), soft=(spec.get("soft") or {}).get("height") or 0)
    if hit:
        return _ready_answer(hit[0], hit[1], url_for), 200
    if gpu_off:                      # the copies already made (above) are still shown; no new one is
        return {"status": "disabled", "reason": gpu_off}, 200
    # Not on check_only: it runs as a picture opens and must not wait for a worker that is away.
    lacks = "" if data.get("check_only") else worker_lacks(spec["model"])
    if lacks:
        return {"status": "disabled", "reason": lacks}, 200
    with _upscale_cv:
        job = _upscale_jobs.get(key)
        if job and job["status"] == "failed" and time.time() - job["at"] < 600:
            return {"status": "failed", "error": job["error"]}, 200
        if data.get("check_only"):
            return {"status": job["status"] if job else "none", "override": spec.get("override"),
                    "factor": spec["factor"], "model": spec["model"]}, 200
        if not job or job["status"] == "failed":
            job = {"status": "queued", "error": None, "at": time.time(), "spec": spec}
            _upscale_jobs[key] = job
            _upscale_queue.append(key)
            while len(_upscale_queue) > UPSCALE_QUEUE_MAX:
                dropped = _upscale_queue.pop(0)
                if (_upscale_jobs.get(dropped) or {}).get("status") == "queued":
                    _upscale_jobs.pop(dropped, None)
            _upscale_cv.notify()
        elif job["status"] == "queued" and key in _upscale_queue:
            _upscale_queue.remove(key)             # asked again: to the front
            _upscale_queue.append(key)
    return {"status": job["status"], "factor": spec["factor"], "scale": spec.get("scale"),
            "override": spec.get("override"),
            "model": spec["model"], "reason": spec["reason"]}, 200


@routes.route("/api/media/upscaled", methods=["GET"])
def media_upscaled_file():
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    key = (request.args.get("key") or "").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", key):
        return jsonify({"error": "bad key"}), 400
    entry = _touch_upscale(key)
    if not entry:
        return jsonify({"error": "Not found"}), 404
    if not root_visible_to(user, entry["root"]):
        return jsonify({"error": "Forbidden"}), 403
    path = os.path.join(upscale_cache_dir(), entry["file"])
    if not os.path.isfile(path):
        return jsonify({"error": "Not found"}), 404
    # ?download=1 is the menu's "Download upscaled", named after the original.
    as_attachment = request.args.get("download") in ("1", "true")
    name = None
    if as_attachment:
        base = os.path.splitext(os.path.basename(entry["path"]))[0] + (".cover" if entry.get("cover") else "")
        label = f"{float(entry.get('scale') or entry['factor']):.2f}".rstrip("0").rstrip(".")
        name = f"{base}.upscaled-{label}x{os.path.splitext(entry['file'])[1]}"
    resp = send_file(path, conditional=True, as_attachment=as_attachment, download_name=name)
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


@routes.route("/api/media/upscale/stats", methods=["GET"])
def media_upscale_stats():
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    if not is_admin(user):
        return jsonify({"error": "Forbidden"}), 403
    with _upscale_cv:
        entries = list(_upscale_entries().values())
        jobs = [{"path": j["spec"]["path"], "status": j["status"], "model": j["spec"]["model"],
                 "factor": j["spec"]["factor"], "error": j.get("error")} for j in _upscale_jobs.values()]
    models = {}
    for e in entries:
        models[e.get("model")] = models.get(e.get("model"), 0) + 1
    seconds = [e.get("seconds") or 0 for e in entries]
    return jsonify({
        "cache_dir": upscale_cache_dir(), "entries": len(entries),
        "bytes": sum(int(e.get("bytes") or 0) for e in entries), "models": models,
        "avg_seconds": round(sum(seconds) / len(seconds), 2) if seconds else None,
        "jobs": jobs, "settings": upscale_settings(),
        "worker_max_output_mp": round((worker_upscale_limit_px() or 0) / 1e6) or None,
    })


@routes.route("/api/media/upscale/clear", methods=["POST"])
@require_admin
def media_upscale_clear():
    """Empties the live-upscale cache (settings page)."""
    cache = upscale_cache_dir()
    removed = 0
    with _upscale_cv:
        entries = _upscale_entries()
        for entry in entries.values():
            try:
                os.remove(os.path.join(cache, entry.get("file") or ""))
                removed += 1
            except OSError:
                pass
        entries.clear()
        _save_upscale_index()
    return jsonify({"removed": removed})


# -------------------------------------------------------------------
# Share links
# -------------------------------------------------------------------

def share_upscale_enabled():
    """Live upscaling on share pages: both "Upscale images you keep looking at"
    and "Also on shared links" in Settings."""
    cfg = upscale_settings()
    return bool(cfg.get("enabled")) and bool(cfg.get("shares"))


@routes.route("/api/public/share/<token>/upscale/config", methods=["GET"])
def public_share_upscale_config(token):
    """media_upscale_config for a share page."""
    if not find_share(token):
        return jsonify({"error": "Not found"}), 404
    cfg = upscale_settings()
    return jsonify({"enabled": share_upscale_enabled(), "view_seconds": cfg.get("view_seconds"),
                    "zoom_factor": cfg.get("zoom_factor"), "model_labels": UPSCALE_MODEL_LABELS})


@routes.route("/api/public/share/<token>/upscale", methods=["POST"])
def public_share_upscale(token):
    """media_upscale for whoever holds a share link: only a file the share
    covers, and only while share_upscale_enabled(). The job goes on the
    library's own queue - one at a time, newest first, UPSCALE_QUEUE_MAX - so a
    visitor's picture waits its turn like anyone's, and a copy made for either
    serves both."""
    share = find_share(token)
    if not share:
        return jsonify({"error": "Not found"}), 404
    data = request.get_json(silent=True) or {}
    rel_path = (data.get("path") or "").strip("/").replace("\\", "/")
    root_id = (data.get("root") or "").strip() or share_root_of(share)
    if not rel_path or not path_allowed_by_share(share, rel_path, root_id):
        return jsonify({"error": "Forbidden"}), 403
    if not share_upscale_enabled():
        return jsonify({"status": "disabled"})
    answer, code = upscale_answer(root_id, rel_path, data,
                                  lambda key: f"/api/public/share/{token}/upscaled?key={key}")
    return jsonify(answer), code


@routes.route("/api/public/share/<token>/upscaled", methods=["GET"])
def public_share_upscaled(token):
    """An upscaled copy, for a share page: only of a file the share covers.
    A key for anything else is "not found", not "forbidden" - a link holder
    learns nothing about what else has been upscaled."""
    share = find_share(token)
    if not share or not share_upscale_enabled():
        return jsonify({"error": "Not found"}), 404
    key = (request.args.get("key") or "").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", key):
        return jsonify({"error": "bad key"}), 400
    entry = _touch_upscale(key)
    if not entry or not path_allowed_by_share(share, entry["path"], entry["root"]):
        return jsonify({"error": "Not found"}), 404
    path = os.path.join(upscale_cache_dir(), entry["file"])
    if not os.path.isfile(path):
        return jsonify({"error": "Not found"}), 404
    resp = send_file(path, conditional=True)
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


# -------------------------------------------------------------------
# What the watch site gets: its posters, backdrops and stills at 4K. The job and the pictures are the watch site's own
# (_meta_upscale_job in server.py): this is the picture that goes through the worker, and whether now is a good time.
# -------------------------------------------------------------------

def _artwork_model(kind, cfg):
    return "anime" if kind == "anime" else photo_upscale_model(cfg)


def artwork_lacks():
    """Why the worker cannot make the watch site's artwork larger: one of the two models it takes is not there."""
    cfg = upscale_settings()
    return worker_lacks(_artwork_model("anime", cfg)) or worker_lacks(_artwork_model("photo", cfg))


def artwork_busy():
    if GPU.refusal("upscale"):       # "waiting": tried again by the hourly round, nothing is marked failed
        return True
    if artwork_lacks():              # the same: the job marks a picture as failed on any exception
        return True
    with _upscale_cv:
        return bool(_upscale_queue) or any(j.get("status") in ("queued", "working") for j in _upscale_jobs.values())


def upscale_artwork(src, kind, size, target):
    cfg = upscale_settings()
    model = _artwork_model(kind, cfg)
    max_scale = max(2, int(cfg.get("max_factor") or 4))
    limit = float(cfg.get("max_output_megapixels") or 64) * 1e6
    worker_px = worker_upscale_limit_px()
    if worker_px:
        limit = min(limit, float(worker_px))
    spec = {"root": "watch", "path": os.path.basename(src), "full": src, "src": list(size),
            "factor": max(2, min(max_scale, math.ceil(target[0] / size[0] - 1e-9))), "model": model,
            "reason": "watch artwork", "key": "watchart-" + hashlib.sha1(src.encode()).hexdigest()[:16],
            "target": list(target), "max_px": int(limit), "max_scale": max_scale,
            "scale": round(target[0] / size[0], 2)}
    entry = _run_upscale(spec)
    return os.path.join(upscale_cache_dir(), entry["file"])


def _restart_probe_upscales():
    with _upscale_cv:
        return [job["spec"].get("path") or key for key, job in _upscale_jobs.items()
                if job.get("status") == "working"]


def _restart_flush_upscale_index():
    with _upscale_cv:
        if _upscale_index["loaded"]:
            _save_upscale_index()


def upscale_leaves():
    """Said before the module is removed: what stays on the disk, where, and how much."""
    folder = upscale_cache_dir()
    with _upscale_cv:
        sizes = [int(e.get("bytes") or 0) for e in _upscale_entries().values()]
    if not sizes:
        return ""
    gb = sum(sizes) / 1024 ** 3
    return (f"The cache of upscaled pictures is kept: {len(sizes)} copies, "
            f"{f'{gb:.1f} GB' if gb >= 0.1 else 'less than 0.1 GB'} in {folder}. "
            "To free the space, clear it under Live upscaling first.")


def _upscale_gpu_changed():
    """What the worker said it has under the old GPU setting (or the old worker) is asked again."""
    _worker_features["at"] = 0.0


def upscale_start():
    threading.Thread(target=_upscale_worker_loop, daemon=True, name="upscale").start()
    threading.Thread(target=_upscale_maintenance_loop, daemon=True, name="upscale-upkeep").start()


def register(core):
    global FEATURE, HOLD, UPSCALE_MODEL_STORE, UPSCALE_COVER_STORE, SOFT_EDGE_STORE
    core.bind(globals(), NAMES)
    HOLD = core.hold_while_draining
    FEATURE = core.get
    UPSCALE_MODEL_STORE = os.path.join(core.base_dir, "upscale_models.json")
    UPSCALE_COVER_STORE = os.path.join(core.base_dir, "upscale_covers.json")
    SOFT_EDGE_STORE = os.path.join(core.base_dir, "upscale_cover_edges.json")
    routes.attach(core.blueprint())
    core.settings({"id": "live_upscale", "title": "Live upscaling"}, FIELDS, defaults={"live_upscale": DEFAULTS},
                  after=("song_covers", "video_trim"))
    core.provide("upscale.busy", artwork_busy)
    core.provide("upscale.artwork", upscale_artwork)
    core.provide("upscale.lacks", artwork_lacks)
    core.provide("upscale.leaves", upscale_leaves)
    core.on("gpu.changed", _upscale_gpu_changed)
    core.restart_probe("live upscales", _restart_probe_upscales)
    core.on_restart_exit("upscale index", _restart_flush_upscale_index)
    core.on_start(upscale_start)
