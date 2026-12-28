"""2D -> 3D conversion: the queue, the 3D cache, /api/media/3d/* and the same on share links.

Nothing converts by itself: "Convert to 3D" (admins), an admin's favourites, the permanent folders and the VR app
put files in the queue; a dispatcher thread hands them to the vision worker's /v1/stereo/* routes one job at a time
and pulls the results into a cache of its own (stereo3d.cache_dir, evicted least recently watched first). The logic
lives in engine.py; this is its settings, routes and threads.

What the server and other modules get of it (core.provide; without this module they get nothing and go without):
    stereo3d.ready_paths()                        the finished conversions, for the 3D-only filter of the lists
    stereo3d.redo_after_cut(root, path, old)      a video was cut or uncut: convert it again if it had been
    stereo3d.redo_counts()                        ... and how far that is
    stereo3d.finished(), stereo3d.put_copy(...), stereo3d.drop_copy(...), stereo3d.has_copy(...)
                                                  3D versions that go from one server to another (module replica)
    stereo3d.worker_status()                      {"enabled", "queue"} for the vision worker's status page
    stereo3d.leaves()                             what stays on the disk when the module is removed (Settings, Modules)

Moved out of server.py as it was (SERVER_MODULES_PLAN.md, phase S4): the names of server.py it uses are NAMES below,
bound by register(); its routes are collected in `routes` and put on the module's blueprint there. The queue file
(stereo3d_queue.json), the cache and the "stereo3d" block of config.json are where they were before.
"""
import json
import math
import os
import threading
import time

from flask import jsonify, request, send_file

import module_host

from . import engine as stereo3d
from .settings import DEFAULTS, FIELDS

# What this file uses of server.py (the exports where MODULES is made).
NAMES = ("BASE_DIR", "CONFIG", "DEFAULT_ROOT_ID", "GPU", "_favorites_data", "_favorites_lock", "_share_cached_source",
         "content_disposition_header", "find_share", "get_all_roots", "get_authenticated_user", "is_admin", "load_users",
         "named_folder_rules", "path_allowed_by_share", "require_admin", "resolve_media_path", "root_visible_to", "turn_of",
         "user_favorites", "vision_worker_address")
require_admin = module_host.late_decorator(globals(), "require_admin")
routes = module_host.Routes()

STEREO3D_QUEUE_FILE = None      # stereo3d_queue.json next to server.py; set by register()
FEATURE = None                  # core.get: what other modules offer; set by register()
HOLD = None                     # core.hold_while_draining; set by register()
_stereo3d = {"svc": None, "admins": (0.0, frozenset())}
_stereo3d_lock = threading.Lock()


def stereo3d_settings():
    merged = json.loads(json.dumps(DEFAULTS))
    merged.update(CONFIG.get("stereo3d") or {})
    return merged


def _stereo3d_admin_names():
    """Names of the admin accounts, read at most once a minute."""
    at, names = _stereo3d["admins"]
    if time.time() - at > 60:
        names = frozenset(u["username"] for u in load_users() if is_admin(u))
        _stereo3d["admins"] = (time.time(), names)
    return names


def stereo3d_is_favourite(root_id, rel_path):
    """True when any admin has the file favourited - the favourites that count for the 3D cache."""
    admins = _stereo3d_admin_names()
    root_id = root_id or DEFAULT_ROOT_ID
    with _favorites_lock:
        for name, roots in _favorites_data().items():
            if name in admins and rel_path in (roots.get(root_id) or {}):
                return True
    return False


_stereo3d_pin = {"entries": None, "at": 0.0, "rules": []}


def stereo3d_permanent_rules():
    """named_folder_rules of stereo3d.permanent_folders, re-read at most once a minute
    (eviction asks once per cache entry)."""
    entries = tuple(stereo3d_settings().get("permanent_folders") or ())
    if entries != _stereo3d_pin["entries"] or time.time() - _stereo3d_pin["at"] > 60:
        _stereo3d_pin.update(entries=entries, at=time.time(), rules=named_folder_rules(entries))
    return _stereo3d_pin["rules"]


def stereo3d_in_permanent_folder(root_id, rel_path):
    root_id = root_id or DEFAULT_ROOT_ID
    rel_path = (rel_path or "").strip("/")
    for rid, folder in stereo3d_permanent_rules():
        if (rid is None or rid == root_id) and (rel_path == folder or rel_path.startswith(folder + "/")):
            return True
    return False


def stereo3d_permanent_files():
    """(mtime, root, path) of every video and picture in the permanent folders; dot folders
    (the trash) are skipped."""
    out, seen = [], set()
    roots = {r["id"]: r["path"] for r in get_all_roots()}
    for rid, folder in stereo3d_permanent_rules():
        for root_id in ([rid] if rid else list(roots)):
            base = roots.get(root_id)
            start = resolve_media_path(root_id, folder) if base else None
            if not start or not os.path.isdir(start):
                continue
            for dirpath, dirs, files in os.walk(start):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for name in files:
                    if name.startswith(".") or stereo3d.kind_of(name) is None:
                        continue
                    full = os.path.join(dirpath, name)
                    rel = os.path.relpath(full, base).replace(os.sep, "/")
                    if (root_id, rel) in seen:
                        continue
                    seen.add((root_id, rel))
                    try:
                        if os.path.getsize(full) > 0:      # not a ban tombstone
                            out.append((os.path.getmtime(full), root_id, rel))
                    except OSError:
                        pass
    return out


def stereo3d_service():
    with _stereo3d_lock:
        if _stereo3d["svc"] is None:
            # Never the app's own disk: /data2 is a thin pool that filled up once.
            # A permanent folder counts as a favourite (queued in that lane, never pulled out by an
            # unfavourite) and is pinned: eviction never touches it.
            _stereo3d["svc"] = stereo3d.Service(
                STEREO3D_QUEUE_FILE, stereo3d_settings, resolve_media_path, vision_worker_address,
                lambda r, p: stereo3d_in_permanent_folder(r, p) or stereo3d_is_favourite(r, p),
                forbidden_dirs=(BASE_DIR, "/data2"), pinned_fn=stereo3d_in_permanent_folder,
                turn_fn=lambda r, p: turn_of(r, p)[0],
                gpu_off_fn=lambda: GPU.refusal("stereo"), worker_holds_fn=GPU.supported,
                is_copy_fn=lambda root: bool((FEATURE and FEATURE("replica.is_copy") or (lambda _: False))(root)))
        return _stereo3d["svc"]


# --- Favourites -> 3D --------------------------------------------------------
# An ADMIN's favourite video or picture is queued in the favourites lane (behind
# every "Convert to 3D" request, newest first); removing it takes a still-waiting
# item back out unless another admin keeps it. Audio, folders and everybody else's
# favourites are ignored. Favourites that already exist are queued by a backfill
# (stereo3d.favorites_backfill_days, 7 by default, 0 = off) at start-up and when
# one of its settings changes; it is idempotent, and a file the cache evicted for
# space stays out until the cache grows (engine.py, Service.backfill).

def stereo3d_favorite_changed(username, root_id, rel_path, on, favourited_at=None):
    """The server's "favorite.changed" (set_favorite, after its lock is released). Never raises: favouriting must
    work whatever the 3D side is doing."""
    try:
        if stereo3d.kind_of(rel_path) is None:
            return
        if username not in _stereo3d_admin_names():
            return
        svc = stereo3d_service()
        if on:
            svc.favourite_added(root_id, rel_path, username, favourited_at)
        else:
            svc.favourite_removed(root_id, rel_path)
    except Exception as exc:
        print(f"[Warning] 3D favourites hook: {exc}", flush=True)


def stereo3d_admin_favourites():
    """(favourited at, root, path) of every favourite of every admin account."""
    admins = frozenset(u["username"] for u in load_users() if is_admin(u))
    with _favorites_lock:
        return [(ts, root, path) for name, roots in _favorites_data().items() if name in admins
                for root, paths in roots.items() for path, ts in paths.items()]


def _stereo3d_backfill_signature():
    cfg = stereo3d_settings()
    return (bool(cfg.get("enabled")), bool(cfg.get("favorites_auto")), cfg.get("favorites_backfill_days"),
            cfg.get("cache_max_gb"))


_stereo3d_backfill_wake = threading.Event()


def _stereo3d_backfill_loop():
    """Runs the backfill once after start-up and again whenever its settings change (the
    settings page wakes it; otherwise it looks every 30 seconds) - never as a tight loop."""
    time.sleep(45)
    last = None
    pin_last, pin_at = None, 0.0
    while True:
        try:
            pin_sig = (tuple(stereo3d_settings().get("permanent_folders") or ()),
                       bool(stereo3d_settings().get("enabled")))
            changed = pin_sig != pin_last
            if not pin_sig[0] and changed:
                # The last permanent folder came off the list: no scan runs, so prune the queue here
                # (user 2026-10-30: the removed Series folder's episodes still sat in the queue).
                pin_last = pin_sig
                n = stereo3d_service().drop_unpinned()
                if n:
                    print(f"[Info] stereo3d: permanent folders emptied: {n} waiting item(s) left the queue", flush=True)
            if pin_sig[0] and (changed or time.time() - pin_at > 3600):
                pin_last, pin_at = pin_sig, time.time()
                res = stereo3d_service().pin_scan(stereo3d_permanent_files())
                if res.get("status") == "ok" and (res["queued"] or changed):
                    print(f"[Info] stereo3d: permanent folders: {res['files']} files, {res['queued']} queued, "
                          f"{res['cached']} cached, {res['duplicate']} already waiting", flush=True)
        except Exception as exc:
            print(f"[Warning] 3D permanent folders: {exc}", flush=True)
        try:
            sig = _stereo3d_backfill_signature()
            if sig != last:
                res = stereo3d_service().backfill(stereo3d_admin_favourites())
                last = sig
                if res.get("status") == "ok":
                    print(f"[Info] stereo3d: favourites backfill, last {res['days']:g} days: {res['window']} files, "
                          f"{res['queued']} queued, {res['cached']} cached, {res['duplicate']} already waiting, "
                          f"{res['evicted']} evicted for space", flush=True)
        except Exception as exc:
            print(f"[Warning] 3D favourites backfill: {exc}", flush=True)
        _stereo3d_backfill_wake.wait(30)
        _stereo3d_backfill_wake.clear()


_stereo3d_stepping = threading.Event()   # set while a dispatcher step (maybe an upload) runs


def _stereo3d_loop():
    """Ten seconds a tick while something is queued or running, a minute otherwise."""
    while True:
        delay = 60
        # Between two steps nothing is in transfer: a job on the worker carries
        # on there and the next process polls it (the queue file has it).
        HOLD()
        try:
            svc = stereo3d_service()
            _stereo3d_stepping.set()
            try:
                svc.step()
            finally:
                _stereo3d_stepping.clear()
            svc.redo_spool(os.path.join(BASE_DIR, "stereo3d_redo_spool.json"))
            delay = 10 if svc.busy() else 60
        except Exception as exc:
            print(f"[Warning] 3D conversion dispatcher: {exc}", flush=True)
            delay = 30
        time.sleep(delay)


def _stereo3d_maintenance_loop():
    """Saves the watched clock every five minutes, runs the cache upkeep hourly."""
    ticks = 0
    while True:
        try:
            svc = stereo3d_service()
            if ticks % 12 == 0:
                svc.maintenance()
            else:
                svc.flush()
        except Exception as exc:
            print(f"[Warning] 3D cache maintenance: {exc}", flush=True)
        ticks += 1
        time.sleep(300)


def _stereo3d_clean_path(root_id, rel_path):
    if not isinstance(root_id, str) or not isinstance(rel_path, str):
        return None, None
    rel_path = rel_path.strip("/").replace("\\", "/")
    return (root_id.strip() or DEFAULT_ROOT_ID), (rel_path or None)


@routes.route("/api/media/3d/list", methods=["GET"])
def media_3d_list():
    """Every finished conversion in a library the viewer may see, newest first - what a
    3D player needs: stream URLs for the side-by-side and the depth map (range requests)."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    mine = user_favorites(user["username"])
    rows = stereo3d_service().list_entries(
        lambda root: root_visible_to(user, root),
        lambda root, path: path in mine.get(root or DEFAULT_ROOT_ID, {}))
    return jsonify({"enabled": bool(stereo3d_settings().get("enabled")), "items": rows})


@routes.route("/api/media/3d/status", methods=["GET"])
def media_3d_status():
    """?root=&path= : none | queued (position) | converting (phase, progress, eta) | held | failed | done."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    root_id, rel_path = _stereo3d_clean_path(request.args.get("root", ""), request.args.get("path", ""))
    if not rel_path:
        return jsonify({"error": "path is required"}), 400
    if not root_visible_to(user, root_id):
        return jsonify({"error": "Forbidden"}), 403
    return jsonify(stereo3d_service().status_for(root_id, rel_path))


_STEREO3D_VIEW_RATE_PER_MIN = 30
_stereo3d_view_hits = {}
_stereo3d_view_lock = threading.Lock()


def _stereo3d_view_retry_after(username, now=None):
    """Per-user limit of view requests per minute: 0 = allowed (and counted), else seconds to wait."""
    now = time.time() if now is None else now
    with _stereo3d_view_lock:
        hits = [t for t in _stereo3d_view_hits.get(username, ()) if now - t < 60]
        if len(hits) >= _STEREO3D_VIEW_RATE_PER_MIN:
            _stereo3d_view_hits[username] = hits
            return max(1, int(math.ceil(60 - (now - hits[0]))))
        hits.append(now)
        _stereo3d_view_hits[username] = hits
        if len(_stereo3d_view_hits) > 500:
            for name in [n for n, h in _stereo3d_view_hits.items() if not h or now - h[-1] >= 60]:
                del _stereo3d_view_hits[name]
        return 0


@routes.route("/api/media/3d/view", methods=["POST"])
def media_3d_view():
    """Body {root, path, leave?}: the VR app opened (or left) a picture/video. Any signed-in role that can
    see the root. Opening one without a finished 3D version queues it in the viewing lane (ahead of manual
    and favourites); leave:true demotes it to the end of the manual lane unless it already started.
    -> the same answer as /api/media/3d/status."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    cfg = stereo3d_settings()
    if not cfg.get("enabled", True):
        return jsonify({"error": "3D conversion is turned off"}), 409
    if not cfg.get("view_auto", True):
        return jsonify({"error": "Automatic 3D conversion on view is turned off"}), 403
    if cfg.get("view_auto_admin_only", False) and not is_admin(user):
        return jsonify({"error": "Forbidden"}), 403
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    root_id, rel_path = _stereo3d_clean_path(data.get("root") or DEFAULT_ROOT_ID, data.get("path"))
    if not rel_path:
        return jsonify({"error": "path is required"}), 400
    if not root_visible_to(user, root_id):
        return jsonify({"error": "Forbidden"}), 403
    if stereo3d.kind_of(rel_path) is None:
        return jsonify({"error": "only videos and pictures can be made 3D"}), 400
    if stereo3d.is_native_3d(rel_path):
        # Already stereo: a 2D -> 3D conversion would only cost GPU hours on both eyes as one picture.
        status = stereo3d_service().status_for(root_id, rel_path)
        return jsonify(status if status.get("state") == "done" else {"state": "unsupported"})
    wait = _stereo3d_view_retry_after(user["username"])
    if wait:
        resp = jsonify({"error": "Too many requests", "retry_after_s": wait})
        resp.status_code = 429
        resp.headers["Retry-After"] = str(wait)
        return resp
    svc = stereo3d_service()
    if data.get("leave"):
        svc.leave(root_id, rel_path, user["username"])
    else:
        svc.view(root_id, rel_path, user["username"])
    return jsonify(svc.status_for(root_id, rel_path))


@routes.route("/api/media/3d/convert", methods=["POST"])
@require_admin
def media_3d_convert():
    """Body {items: [{root, path}, ...]}: queues them in the manual lane, in the order given.
    A favourite already waiting moves up to the manual lane."""
    data = request.get_json(silent=True) or {}
    items = data.get("items")
    if not isinstance(items, list) or not items or len(items) > 500:
        return jsonify({"error": "items: 1 to 500 of {root, path}"}), 400
    clean = []
    for it in items:
        root_id, rel_path = (None, None)
        if isinstance(it, dict):
            root_id, rel_path = _stereo3d_clean_path(it.get("root") or DEFAULT_ROOT_ID, it.get("path"))
        if not rel_path:
            return jsonify({"error": "every item needs a root and a path"}), 400
        clean.append({"root": root_id, "path": rel_path})
    user = get_authenticated_user()
    results = stereo3d_service().request_many(clean, stereo3d.LANE_MANUAL, user["username"])
    counts = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return jsonify({"results": results, "counts": counts})


@routes.route("/api/media/3d/queue", methods=["DELETE"])
@require_admin
def media_3d_queue_delete():
    """?key=<key> (or body {key}) drops one item, a running job included; ?all=1 empties the queue."""
    data = request.get_json(silent=True) or {}
    key = request.args.get("key") or data.get("key")
    svc = stereo3d_service()
    if request.args.get("all") in ("1", "true") or data.get("all") is True:
        return jsonify({"removed": svc.clear_queue()})
    if not isinstance(key, str) or not key:
        return jsonify({"error": "key or all=1 is required"}), 400
    return jsonify({"removed": 1 if svc.cancel(key) else 0})


@routes.route("/api/media/3d/retry", methods=["POST"])
@require_admin
def media_3d_retry():
    """Body {key} puts one failed item back in the queue, {all: true} every failed one."""
    data = request.get_json(silent=True) or {}
    key = data.get("key")
    if not data.get("all") and not isinstance(key, str):
        return jsonify({"error": "key or all is required"}), 400
    return jsonify({"retried": stereo3d_service().retry(None if data.get("all") else key)})


@routes.route("/api/media/3d/file", methods=["GET"])
def media_3d_file():
    """?key=&name=sbs.mp4|depth.mp4|sbs.jpg|depth.png|meta.json - range requests work. A play
    start (no Range, or from byte 0) is what the cache's watched clock counts."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    name = request.args.get("name", "")
    if name not in stereo3d.FILE_NAMES:
        return jsonify({"error": "unknown file"}), 400
    svc = stereo3d_service()
    folder, entry = svc.entry_files(request.args.get("key", ""))
    if not entry or name not in stereo3d.RESULT_NAMES[entry["kind"]]:
        return jsonify({"error": "Not found"}), 404
    if not root_visible_to(user, entry.get("root")):
        return jsonify({"error": "Forbidden"}), 403
    if name.startswith("sbs."):
        svc.note_play(request.args["key"], request.headers.get("Range"))
    mime = {"mp4": "video/mp4", "jpg": "image/jpeg", "png": "image/png", "json": "application/json"}[name.rsplit(".", 1)[1]]
    resp = send_file(os.path.join(folder, name), mimetype=mime, conditional=True, max_age=0)
    if request.args.get("download") in ("1", "true"):
        resp.headers["Content-Disposition"] = content_disposition_header(stereo3d.download_name(entry, name), True)
    return resp


@routes.route("/api/settings/3d", methods=["GET"])
@require_admin
def settings_3d():
    """The 3D card on the settings page: queue with progress, the worker's answer, cache size."""
    return jsonify(stereo3d_service().overview())


@routes.route("/api/settings/3d/cache", methods=["DELETE"])
@require_admin
def settings_3d_cache_clear():
    return jsonify({"removed": stereo3d_service().clear_cache()})


# --- On share links ----------------------------------------------------------

@routes.route("/api/public/share/<token>/3d/list")
def public_share_3d_list(token):
    share = find_share(token)
    if not share:
        return jsonify({"error": "Not found"}), 404
    rows = stereo3d_service().list_entries(lambda root: True)
    rows = [row for row in rows if path_allowed_by_share(share, row["path"], row["root"])]
    for row in rows:
        for field in ("sbs_url", "depth_url"):
            row[field] = row[field].replace("/api/media/3d/file", f"/api/public/share/{token}/3d/file")
    return jsonify({"enabled": True, "items": rows})


@routes.route("/api/public/share/<token>/3d/status")
def public_share_3d_status(token):
    root, path, source, error = _share_cached_source(token)
    if error is not None:
        return error
    result = stereo3d_service().status_for(root, path)
    if result.get("state") != "done":
        return jsonify({"state": "none"})
    for field in ("sbs_url", "depth_url"):
        result[field] = result[field].replace("/api/media/3d/file", f"/api/public/share/{token}/3d/file")
    return jsonify(result)


@routes.route("/api/public/share/<token>/3d/file")
def public_share_3d_file(token):
    share = find_share(token)
    if not share:
        return jsonify({"error": "Not found"}), 404
    svc = stereo3d_service()
    key = request.args.get("key", "")
    folder, entry = svc.entry_files(key)
    name = request.args.get("name", "")
    if (not entry or not path_allowed_by_share(share, entry["path"], entry["root"])
            or name not in stereo3d.RESULT_NAMES[entry["kind"]]):
        return jsonify({"error": "Not found"}), 404
    if name.startswith("sbs."):
        svc.note_play(key, request.headers.get("Range"))
    response = send_file(os.path.join(folder, name), conditional=True, max_age=0)
    response.headers["Cache-Control"] = "private, no-store"
    return response


def stereo_queue_counts():
    """The server's own 3D queue (stereo3d_queue.json) by state, read from the
    file. Never through the service: that would start its dispatcher on a host
    that does not use 3D. {"state": "none"} when there is no queue file."""
    try:
        with open(STEREO3D_QUEUE_FILE, encoding="utf-8") as fh:
            data = json.load(fh) or {}
    except FileNotFoundError:
        return {"state": "none", "counts": {}, "total": 0}
    except (OSError, ValueError) as exc:
        return {"state": "unreadable", "error": str(exc)[:200], "counts": {}, "total": 0}
    counts = {}
    for item in (data.get("items") or []) if isinstance(data, dict) else []:
        if isinstance(item, dict):
            key = str(item.get("state") or "unknown")
            counts[key] = counts.get(key, 0) + 1
    return {"state": "ok", "counts": counts, "total": sum(counts.values())}


# --- What the rest of the server asks ----------------------------------------

def stereo3d_worker_status():
    return {"enabled": bool(stereo3d_settings().get("enabled")), "queue": stereo_queue_counts()}


def stereo3d_leaves():
    """Said before the module is removed: what stays on the disk, where, and how much."""
    cache = stereo3d_service().overview()["cache"]
    if not cache["dir"] or not cache["entries"]:
        return ""
    return (f"The 3D cache is kept: {cache['entries']} conversions, {cache['gb']:g} GB in {cache['dir']}. "
            "To free the space, clear it under 2D to 3D first.")


def _stereo3d_settings_saved(saved):
    if any(k.startswith("stereo3d.") for k in saved):
        _stereo3d_backfill_wake.set()       # the favourites backfill follows the window at once


def _stereo3d_restart_probe():
    return ["3D dispatcher step (upload or collect)"] if _stereo3d_stepping.is_set() else []


def stereo3d_start():
    threading.Thread(target=_stereo3d_loop, daemon=True, name="stereo3d").start()
    threading.Thread(target=_stereo3d_maintenance_loop, daemon=True, name="stereo3d-upkeep").start()
    threading.Thread(target=_stereo3d_backfill_loop, daemon=True, name="stereo3d-backfill").start()


def register(core):
    global STEREO3D_QUEUE_FILE, HOLD, FEATURE
    core.bind(globals(), NAMES)
    STEREO3D_QUEUE_FILE = os.path.join(core.base_dir, "stereo3d_queue.json")
    HOLD = core.hold_while_draining
    FEATURE = core.get
    routes.attach(core.blueprint())
    core.settings({"id": "stereo3d", "title": "2D to 3D"}, FIELDS, defaults={"stereo3d": DEFAULTS})
    core.provide("stereo3d.ready_paths", lambda: stereo3d_service().ready_paths())
    core.provide("stereo3d.redo_after_cut", lambda root, path, old: stereo3d_service().redo_after_cut(root, path, old))
    core.provide("stereo3d.redo_counts", lambda: stereo3d_service().redo_counts())
    core.provide("stereo3d.worker_status", stereo3d_worker_status)
    core.provide("stereo3d.leaves", stereo3d_leaves)
    core.provide("stereo3d.finished", lambda: stereo3d_service().finished())
    core.provide("stereo3d.put_copy", lambda root, path, info, files: stereo3d_service().put_copy(root, path, info, files))
    core.provide("stereo3d.drop_copy", lambda root, path: stereo3d_service().drop_copy(root, path))
    core.provide("stereo3d.has_copy", lambda root, path: stereo3d_service().has_copy(root, path))
    core.on("favorite.changed", stereo3d_favorite_changed)
    core.on("settings.changed", _stereo3d_settings_saved)
    core.restart_probe("3D conversion", _stereo3d_restart_probe)
    core.on_restart_exit("3D queue", lambda: stereo3d_service().flush())
    core.on_start(stereo3d_start)
