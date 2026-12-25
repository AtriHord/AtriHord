"""The watch site: movies and series out of the libraries' folders, at /watch and on a host of its own.

/api/watch/* and the page watch.html. Three parts, each with its logic in a file of its own:
    watch_library.py     which files are shows, seasons, episodes and movies; corrections; how far each viewer is
    watch_skip.py        intros and outros, found by comparing the sound of a season's episodes
    watch_metadata.py    artwork, cast and ratings from TMDb and IMDb

Moved out of server.py as it was (SERVER_MODULES_PLAN.md, phase S9): the names of server.py it uses are NAMES below,
bound by register(); its routes are collected in `routes` and put on the module's blueprint there. Its files are
where they were before: watch_config.json, watch_overrides.json, watch_progress.json, watch_metadata.json,
watch_tmdb.json (the TMDb key), watch_skip.json, watch_skip_manual.json, watch_skip_fp/ and watch_cache/, next to
server.py. They stay when the module is removed.

What it asks of other modules, and goes without when they are not there: "upscale.artwork", "upscale.busy" and
"upscale.lacks" (live upscaling), to make the artwork larger.
"""
import hashlib
import json
import os
import re
import threading
import time
from urllib.parse import quote

from flask import jsonify, request, send_from_directory

import module_host

from . import watch_library, watch_metadata, watch_skip

# What this file uses of server.py (the exports where MODULES is made).
NAMES = ("DEFAULT_ROOT_ID", "GPU", "_json_maybe_gzip", "get_all_roots", "get_authenticated_user", "get_media_index",
         "is_admin", "require_admin", "resolve_media_path", "root_visible_to", "roots_for_user")
require_admin = module_host.late_decorator(globals(), "require_admin")
routes = module_host.Routes()
_core = None                    # set by register()


def _feature(name):
    """What another module provides under this name (core.provide), or None."""
    return _core.get(name)


# -------------------------------------------------------------------
# The site: catalogue, progress, corrections. Logic: watch_library.py.
# -------------------------------------------------------------------
# Owner, 2026-11-29: a movies- and series-focused sub-site with its own URL,
# between the AtriHord main page and Jellyfin. watch.html answers /watch and
# /watch.html on every host, and "/" on the hosts named in Settings > Watch
# ("hosts" in module.json, core.site_addresses), so the page works before a
# hostname and its Caddy block exist.
#
# The catalogue is built from the folders chosen in Settings > Watch
# (watch_config.json), walked directly rather than taken from the path index:
# the index hides the .nfo files and posters detection reads. Manual
# corrections (watch_overrides.json) are applied on every build; where each
# account is in each item lives in watch_progress.json.

WATCH_REBUILD_MIN_S = 60          # at most one walk a minute ...
WATCH_MAX_AGE_S = 600             # ... and one every 10 minutes while the site is used
_watch_lock = threading.Lock()
_watch = {"catalog": None, "building": False, "last_start": 0.0, "error": None,
          "index": None, "dirty": False, "again": False}
_watch_stores = {}                # "config", "overrides", "progress"; filled by register()


def _build_watch_catalog():
    roots = {r["id"]: r for r in get_all_roots()}
    folders = [f for f in _watch_stores["config"].folders() if f["root"] in roots]
    scans = {(f["root"], f["path"]): watch_library.scan(f["root"], roots[f["root"]]["path"], f["path"])
             for f in folders}
    catalog = watch_library.build(folders, scans, _watch_stores["overrides"].all(),
                                  root_paths={rid: r["path"] for rid, r in roots.items()})
    catalog["root_names"] = {rid: r.get("name") or rid for rid, r in roots.items()}
    return catalog


def _watch_build_thread():
    try:
        t0 = time.time()
        catalog = _build_watch_catalog()
        with _watch_lock:
            _watch["catalog"], _watch["error"] = catalog, None
        print(f"[Info] watch: catalogue built - {len(catalog['shows'])} shows, "
              f"{len(catalog['movies'])} movies, {len(catalog['items'])} files in {time.time() - t0:.1f}s",
              flush=True)
    except Exception as exc:
        with _watch_lock:
            _watch["error"] = str(exc)[:300]
        print(f"[Warning] watch: catalogue build failed: {exc}", flush=True)
    finally:
        with _watch_lock:
            _watch["building"] = False
            again, _watch["again"] = _watch["again"], False
        if again:
            watch_catalog(force=True)


def watch_catalog(force=False):
    """(catalogue or None, building). Built in the background; built again
    when a setting or correction changed (force), when the path index was
    rebuilt (a download finished, files moved) or when it is WATCH_MAX_AGE_S
    old - at most once every WATCH_REBUILD_MIN_S. The previous one is served
    while the next is made."""
    index = get_media_index()
    with _watch_lock:
        now = time.time()
        stale = (_watch["index"] is not index) or now - _watch["last_start"] >= WATCH_MAX_AGE_S
        start = not _watch["building"] and (
            _watch["catalog"] is None or force
            or (stale and now - _watch["last_start"] >= WATCH_REBUILD_MIN_S))
        if start:
            _watch["building"], _watch["last_start"], _watch["index"] = True, now, index
        elif force and _watch["building"]:
            _watch["again"] = True     # changed while a build runs: one more after it
        catalog, building = _watch["catalog"], _watch["building"]
    if start:
        threading.Thread(target=_watch_build_thread, daemon=True, name="watch-catalog").start()
    return catalog, building


@routes.route("/api/watch/library", methods=["GET"])
def watch_library_api():
    """Everything the watch page shows, for this viewer: shows, movies and
    files in the roots they may see, their progress and what to continue.
    202 while the first build runs."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    catalog, building = watch_catalog()
    if catalog is None:
        with _watch_lock:
            error = _watch["error"]
        return jsonify({"building": True, "error": error}), 202
    view = watch_library.for_viewer(catalog, {r["id"] for r in roots_for_user(user)},
                                    _watch_stores["progress"].of(user["username"]))
    view = _watch_meta_overlay(view)      # artwork, ratings, cast
    _watch_skip_queue(catalog)            # intros and outros
    view["building"] = building
    view["can_edit"] = is_admin(user)
    view["configured"] = bool(catalog["folders"])
    view["root_names"] = {k: v for k, v in catalog.get("root_names", {}).items()
                          if any(r["id"] == k for r in roots_for_user(user))}
    return _json_maybe_gzip(view)


@routes.route("/api/watch/progress", methods=["POST"])
def watch_progress_api():
    """Where the viewer is in an item: {id, pos, dur, done?}."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    catalog, _ = watch_catalog()
    iid = str(data.get("id") or "")
    it = (catalog or {}).get("items", {}).get(iid)
    if not it or not root_visible_to(user, it["root"]):
        return jsonify({"error": "Not found"}), 404
    try:
        rec = _watch_stores["progress"].set(user["username"], iid, data.get("pos"), data.get("dur"),
                                            data.get("done") if "done" in data else None)
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(rec)


@routes.route("/api/watch/config", methods=["GET"])
@require_admin
def watch_config_get():
    """The chosen folders and the libraries they can be chosen from."""
    with _watch_lock:
        cat = _watch["catalog"]
    counts = {}
    for it in (cat or {}).get("items", {}).values():
        for f in cat["folders"]:
            if it["root"] == f["root"] and (not f["path"] or it["path"].startswith(f["path"] + "/")):
                counts[f"{f['root']}:{f['path']}"] = counts.get(f"{f['root']}:{f['path']}", 0) + 1
                break
    return jsonify({
        "folders": [dict(f, files=counts.get(f"{f['root']}:{f['path']}", 0))
                    for f in _watch_stores["config"].folders()],
        "roots": [{"id": r["id"], "name": r.get("name") or r["id"]} for r in get_all_roots()],
        "hints": list(watch_library.HINTS),
        "built": (cat or {}).get("built"),
    })


@routes.route("/api/watch/config", methods=["PUT"])
@require_admin
def watch_config_put():
    data = request.get_json(silent=True) or {}

    def valid(root_id, path):
        full = resolve_media_path(root_id, path)
        return bool(full) and os.path.isdir(full)
    try:
        folders = _watch_stores["config"].set_folders(data.get("folders"), valid)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    watch_catalog(force=True)
    return jsonify({"folders": folders})


@routes.route("/api/watch/browse", methods=["GET"])
@require_admin
def watch_browse():
    """The subfolders of one folder of a library, for the folder picker."""
    root_id = request.args.get("root", "").strip() or DEFAULT_ROOT_ID
    rel = (request.args.get("path") or "").strip("/")
    full = resolve_media_path(root_id, rel)
    if not full or not os.path.isdir(full):
        return jsonify({"error": "Not found"}), 404
    try:
        names = sorted((e.name for e in os.scandir(full)
                        if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")), key=str.lower)
    except OSError as exc:
        return jsonify({"error": str(exc)}), 500
    return jsonify({"root": root_id, "path": rel, "folders": names[:2000]})


@routes.route("/api/watch/overrides", methods=["GET"])
@require_admin
def watch_overrides_get():
    return jsonify({"overrides": _watch_stores["overrides"].all()})


@routes.route("/api/watch/override", methods=["POST"])
@require_admin
def watch_override_set():
    """A manual correction: {root, path, fields: {kind, show, title, season,
    episode}} - a field set to null is cleared. The catalogue is rebuilt."""
    data = request.get_json(silent=True) or {}
    root_id = str(data.get("root") or "")
    rel = str(data.get("path") or "").strip("/")
    full = resolve_media_path(root_id, rel)
    if not full or not os.path.exists(full):
        return jsonify({"error": "Not found"}), 404
    try:
        rec = _watch_stores["overrides"].set(root_id, rel, data.get("fields") or {},
                                             by=get_authenticated_user()["username"])
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    watch_catalog(force=True)
    return jsonify({"override": rec})


@routes.route("/api/watch/rescan", methods=["POST"])
@require_admin
def watch_rescan():
    watch_catalog(force=True)
    return jsonify({"ok": True})


# -------------------------------------------------------------------
# Skip: intro and outro of episodes, for the player's skip button.
# Detection in watch_skip.py, one season at a time in the background.
# -------------------------------------------------------------------
_watch_skip = None                # the SkipStore; made by register()
_watch_skip_seen = {"built": None}


def _watch_skip_queue(catalog):
    """Hand every season of a newly built catalogue to the detector (it skips what it has done)."""
    if not catalog or catalog.get("built") == _watch_skip_seen["built"]:
        return
    _watch_skip_seen["built"] = catalog.get("built")
    roots = {r["id"]: r["path"] for r in get_all_roots()}
    _watch_skip.queue(watch_skip.seasons_of(catalog, roots))


def _watch_skip_item(user):
    catalog, _ = watch_catalog()
    iid = str(request.values.get("id") or (request.get_json(silent=True) or {}).get("id") or "")
    it = (catalog or {}).get("items", {}).get(iid)
    if not it or not root_visible_to(user, it["root"]):
        return None, None
    _watch_skip_queue(catalog)
    return it, f"{it['root']}:{it['path']}"


@routes.route("/api/watch/skip", methods=["GET"])
def watch_skip_get():
    """{intro: [start, end] | null, outro, source: audio|chapters|manual, state: ready|pending|none,
    detected, manual} of one item (?id=)."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    it, key = _watch_skip_item(user)
    if not it:
        return jsonify({"error": "Not found"}), 404
    return jsonify(_watch_skip.get(key))


@routes.route("/api/watch/skip", methods=["POST"])
@require_admin
def watch_skip_set():
    """An admin's correction: {id, intro?: [start, end] | null | "auto", outro?: ...}."""
    user = get_authenticated_user()
    it, key = _watch_skip_item(user)
    if not it:
        return jsonify({"error": "Not found"}), 404
    data = request.get_json(silent=True) or {}
    try:
        out = _watch_skip.correct(key, {k: data[k] for k in ("intro", "outro") if k in data},
                                  by=user["username"], duration=data.get("duration"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(out)


# -------------------------------------------------------------------
# Artwork and metadata. Logic: watch_metadata.py.
# -------------------------------------------------------------------
# Owner, 2026-11-29: TMDb is the main source (owner's own key and read-only
# token, entered in Settings > Watch, kept in watch_tmdb.json next to the app,
# mode 600, never sent back to a browser), IMDb's free ratings dataset gives
# the IMDb rating. No Jellyfin. Records and cached images are keyed by show id /
# movie item id (watch_metadata.json, watch_cache/art/<id>/), merged over the
# catalogue per request (watch_library_api calls _watch_meta_overlay).

# Set by register(), next to server.py; WATCH_TMDB_FILE in the environment names another place for the key.
WATCH_TMDB_FILE = WATCH_CACHE_DIR = None
WATCH_META_LOOP_S = 600           # look for new titles every 10 minutes
_meta_store = _meta_cache = _meta_imdb = None      # made by register()
_meta_lock = threading.Lock()
_meta_job = {"running": False, "started": None, "done": None, "progress": None, "stats": None, "error": None}
_META_CRED_FIELDS = ("api_key", "access_token", "language")


def _meta_creds():
    try:
        with open(WATCH_TMDB_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _meta_client():
    c = _meta_creds()
    return watch_metadata.TmdbClient(api_key=c.get("api_key", ""), access_token=c.get("access_token", ""),
                                     language=c.get("language") or "en-US")


def _meta_catalog():
    with _watch_lock:
        return _watch["catalog"]


def _meta_run_job(only=None, force=False):
    """The background pass: match and fetch what is new or stale, then IMDb."""
    client = _meta_client()
    catalog = _meta_catalog()
    if not client.configured or catalog is None:
        return False
    with _meta_lock:
        if _meta_job["running"]:
            return False
        _meta_job.update(running=True, started=time.time(), error=None, progress=None)

    def work():
        try:
            def prog(i, n, title):
                _meta_job["progress"] = {"done": i, "total": n, "title": title}
            stats = watch_metadata.run(catalog, _meta_store, client, _meta_cache, imdb=_meta_imdb,
                                       only=only, force=force, progress=prog)
            _meta_job["stats"], _meta_job["error"] = stats, stats.get("error")
            if stats["fetched"]:
                print(f"[Info] watch metadata: {stats['fetched']} fetched, {stats['unmatched']} unmatched", flush=True)
        except Exception as exc:
            _meta_job["error"] = str(exc)[:300]
            print(f"[Warning] watch metadata failed: {exc}", flush=True)
        finally:
            _meta_job.update(running=False, done=time.time(), progress=None)
    threading.Thread(target=work, daemon=True, name="watch-metadata").start()
    return True


def _meta_loop():
    time.sleep(90)
    while True:
        try:
            if _meta_client().configured and _meta_catalog() is not None:
                _meta_run_job()
                _meta_upscale_job()
        except Exception as exc:
            print(f"[Warning] watch metadata loop: {exc}", flush=True)
        time.sleep(WATCH_META_LOOP_S)


# 4K upscaling of the artwork (owner, 2026-11-29): every cached poster / backdrop / still
# whose longer side is under 3840 px goes once through the vision worker's Real-ESRGAN
# (the pipeline the media library uses; anime model for animation, the photo model of
# Settings otherwise), one image at a time, anime first so the worker does not swap
# models, and only while no interactive upscale is waiting. The master stays; its
# upscaled copy (stem.up.ext) is what the art route serves. The upscaling itself is the
# module "upscale": without it nothing is started, and the copies there are stay in use.
_meta_up = {"running": False, "total": 0, "done": 0, "failed": 0, "waiting": False, "current": None, "error": None}
_meta_up_lock = threading.Lock()


def _meta_upscale_there():
    return _feature("upscale.artwork") is not None


def _meta_upscale_enabled():
    return _meta_upscale_there() and bool(_meta_creds().get("upscale", True))


def _meta_upscale_off():
    """Why no artwork can be upscaled now - the GPU setting, or the worker has no upscaling - or None."""
    lacks = _feature("upscale.lacks")
    return GPU.refusal("upscale") or (lacks() if lacks is not None else None) or None


def _meta_upscale_job():
    if not _meta_upscale_enabled():
        return False
    with _meta_up_lock:
        if _meta_up["running"]:
            return False
        _meta_up.update(running=True, error=None)

    def work():
        try:
            while _meta_upscale_enabled():
                watch_metadata.run_upscales(_meta_store, _meta_cache, _feature("upscale.artwork"),
                                            _feature("upscale.busy"), _meta_up, stop=lambda: not _meta_upscale_enabled())
                todo, _ = watch_metadata.pending_upscales(_meta_store, _meta_cache)
                if _meta_up.get("waiting") or not todo:
                    break
                time.sleep(30)            # a pause between batches of 40
        except Exception as exc:
            _meta_up["error"] = str(exc)[:300]
            print(f"[Warning] watch artwork upscale failed: {exc}", flush=True)
        finally:
            _meta_up.update(running=False, current=None)
    threading.Thread(target=work, daemon=True, name="watch-art-upscale").start()
    return True


def _watch_meta_overlay(view):
    view = watch_metadata.overlay(view, _meta_store)
    view = dict(view)
    view["meta"] = {"configured": _meta_client().configured}
    return view


@routes.route("/api/watch/meta/settings", methods=["GET"])
@require_admin
def watch_meta_settings_get():
    c = _meta_creds()
    cat = _meta_catalog()
    upscale = None                                   # no upscaling on this server: the page leaves the switch out
    if _meta_upscale_there():
        up_todo, up_done = watch_metadata.pending_upscales(_meta_store, _meta_cache)
        upscale = dict({k: _meta_up.get(k) for k in ("running", "waiting", "current", "failed", "error")},
                       gpu_off=_meta_upscale_off(),
                       enabled=_meta_upscale_enabled(), target=watch_metadata.UPSCALE_TARGET,
                       pending=len(up_todo), done=up_done)
    return jsonify({
        "configured": bool(c.get("api_key") or c.get("access_token")),
        "api_key": watch_metadata.mask(c.get("api_key")),
        "access_token": watch_metadata.mask(c.get("access_token")),
        "language": c.get("language") or "en-US",
        "summary": watch_metadata.summary(_meta_store, cat),
        "imdb_updated": _meta_imdb.updated(),
        "job": {k: _meta_job[k] for k in ("running", "started", "done", "progress", "stats", "error")},
        "upscale": upscale,
    })


@routes.route("/api/watch/meta/settings", methods=["PUT"])
@require_admin
def watch_meta_settings_put():
    """{api_key?, access_token?, language?}: a missing field stays as it is, ""
    removes it. The values are checked against TMDb; they are never returned."""
    data = request.get_json(silent=True) or {}
    c = _meta_creds()
    if "upscale" in data:
        c["upscale"] = bool(data["upscale"])
    for k in _META_CRED_FIELDS:
        if k not in data:
            continue
        v = str(data[k] or "").strip()
        if v and not re.fullmatch(r"[A-Za-z0-9._\-]{2,1200}" if k != "language" else r"[a-z]{2}-[A-Z]{2}", v):
            return jsonify({"error": f"{k} has characters it should not have"}), 400
        if v:
            c[k] = v
        else:
            c.pop(k, None)
    tmp = WATCH_TMDB_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(c, f)
    os.replace(tmp, WATCH_TMDB_FILE)
    try:
        os.chmod(WATCH_TMDB_FILE, 0o600)
    except OSError:
        pass
    client = _meta_client()
    valid, message = None, None
    if client.configured:
        try:
            valid = client.get("/configuration") is not None
        except watch_metadata.TmdbError as exc:
            valid, message = False, str(exc)
        if valid:
            _meta_run_job()
    if c.get("upscale", True):
        _meta_upscale_job()
    return jsonify({"configured": client.configured, "valid": valid, "message": message})


@routes.route("/api/watch/meta/upscale", methods=["POST"])
@require_admin
def watch_meta_upscale():
    """Start the 4K upscaling of the artwork now (it also runs by itself)."""
    if not _meta_upscale_there():
        return jsonify({"error": "Not found"}), 404
    return jsonify({"started": _meta_upscale_job(), "running": _meta_up["running"]})


@routes.route("/api/watch/meta/refresh", methods=["POST"])
@require_admin
def watch_meta_refresh():
    """Look for new titles now ({force: true} fetches everything again)."""
    data = request.get_json(silent=True) or {}
    if not _meta_client().configured:
        return jsonify({"error": "Enter the TMDb key or token first"}), 400
    started = _meta_run_job(force=bool(data.get("force")))
    return jsonify({"started": started, "running": _meta_job["running"]})


def _meta_owner_kind(owner):
    cat = _meta_catalog() or {}
    if owner in cat.get("shows", {}):
        return "tv", cat["shows"][owner]
    it = cat.get("items", {}).get(owner)
    if it and it.get("kind") == "movie":
        return "movie", it
    return None, None


@routes.route("/api/watch/meta/search", methods=["GET"])
@require_admin
def watch_meta_search():
    """TMDb results for the Fix dialog: ?type=tv|movie&q=&year="""
    kind = "movie" if request.args.get("type") == "movie" else "tv"
    q = (request.args.get("q") or "").strip()
    year = (request.args.get("year") or "").strip()
    if not q:
        return jsonify({"results": []})
    client = _meta_client()
    if not client.configured:
        return jsonify({"error": "Enter the TMDb key or token in Settings > Watch first"}), 400
    try:
        found = watch_metadata.search(client, kind, q, int(year) if year.isdigit() else None)
    except watch_metadata.TmdbError as exc:
        return jsonify({"error": str(exc)}), 502
    out = []
    for r in found[:12]:
        out.append({
            "id": r.get("id"), "type": kind, "title": r.get("name") or r.get("title"),
            "original_title": r.get("original_name") or r.get("original_title"),
            "year": watch_metadata._year_of(r), "overview": (r.get("overview") or "")[:260],
            "poster": ("/api/watch/meta/preview?path=" + quote(r["poster_path"], safe="")) if r.get("poster_path") else None})
    return jsonify({"results": out})


@routes.route("/api/watch/meta/preview", methods=["GET"])
@require_admin
def watch_meta_preview():
    """A small TMDb poster for the match picker, fetched by the server (the
    browser never talks to TMDb) and kept in the cache."""
    p = request.args.get("path") or ""
    if not watch_metadata.TMDB_PATH_RE.match(p):
        return jsonify({"error": "Bad path"}), 400
    d = os.path.join(WATCH_CACHE_DIR, "preview")
    name = hashlib.sha1(p.encode()).hexdigest()[:16] + ("." + p.rsplit(".", 1)[1].lower())
    if not os.path.isfile(os.path.join(d, name)):
        data = _meta_client().image(watch_metadata.SIZES["preview"], p)
        if not data:
            return jsonify({"error": "Not found"}), 404
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name), "wb") as f:
            f.write(data)
    resp = send_from_directory(d, name)
    resp.headers["Cache-Control"] = "private, max-age=2592000"
    return resp


@routes.route("/api/watch/meta/match", methods=["POST"])
@require_admin
def watch_meta_match():
    """Fix dialog: {id, input} sets the match of a show or movie to a TMDb or
    IMDb id ("tt0903747", "tv/1396", "603", a TMDb URL) or {id, tmdb_id, type}
    to a search result; {id, clear: true} goes back to automatic matching. The
    match is kept through rescans (it is keyed by the show / movie id)."""
    data = request.get_json(silent=True) or {}
    owner = str(data.get("id") or "")
    kind, obj = _meta_owner_kind(owner)
    if not kind:
        return jsonify({"error": "Not a show or movie"}), 404
    user = get_authenticated_user()["username"]
    client = _meta_client()
    if not client.configured:
        return jsonify({"error": "Enter the TMDb key or token in Settings > Watch first"}), 400
    if data.get("clear"):
        _meta_store.set_manual(owner, None)
        _meta_store.drop(owner)
        _meta_cache.clear(owner)
        _meta_run_job_sync({owner})
        return jsonify({"ok": True, "matched": bool(_meta_store.record(owner))})
    if data.get("tmdb_id"):
        spec = {"type": data.get("type") or kind, "tmdb_id": data["tmdb_id"]}
    else:
        spec = watch_metadata.parse_match_input(str(data.get("input") or ""))
    if not spec:
        return jsonify({"error": "Enter an IMDb id (tt1234567), a TMDb id or a themoviedb.org address"}), 400
    try:
        if "imdb" in spec:
            found = watch_metadata.find_by_external(client, spec["imdb"])
            if not found:
                return jsonify({"error": f"TMDb does not know {spec['imdb']}"}), 404
            spec = {"type": found[0], "tmdb_id": found[1]}
        t = spec.get("type") or kind
        if t != kind:
            return jsonify({"error": f"That is a {'series' if t == 'tv' else 'movie'}, this is a {'series' if kind == 'tv' else 'movie'}"}), 400
        tmdb_id = int(spec["tmdb_id"])
        if client.get(f"/{kind}/{tmdb_id}") is None:
            return jsonify({"error": f"TMDb has no {kind} {tmdb_id}"}), 404
    except (ValueError, TypeError):
        return jsonify({"error": "Not a TMDb id"}), 400
    except watch_metadata.TmdbError as exc:
        return jsonify({"error": str(exc)}), 502
    _meta_store.set_manual(owner, {"type": kind, "tmdb_id": tmdb_id}, by=user)
    stats = _meta_run_job_sync({owner})
    rec = _meta_store.record(owner)
    return jsonify({"ok": bool(rec), "tmdb": rec and {"id": rec["tmdb_id"], "title": rec["title"], "year": rec["year"]},
                    "error": stats.get("error")})


def _meta_run_job_sync(only):
    """One title now, in the request (about ten API calls plus its images)."""
    cat = _meta_catalog()
    if cat is None:
        return {}
    return watch_metadata.run(cat, _meta_store, _meta_client(), _meta_cache, imdb=None, only=only)


@routes.route("/api/watch/art/<owner>/<name>", methods=["GET"])
def watch_art(owner, name):
    """A cached image of a show or movie (content-named, so cached for good).
    Visible to whoever may see the show's or movie's library."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    cat = _meta_catalog() or {}
    obj = cat.get("shows", {}).get(owner) or cat.get("items", {}).get(owner)
    if not obj or not root_visible_to(user, obj["root"]):
        return jsonify({"error": "Not found"}), 404
    if not _meta_cache.path(owner, name):
        return jsonify({"error": "Not found"}), 404
    width = request.args.get("w", type=int)
    # ?w= asks for a display size (a poster card does not need the 4K master);
    # without it the best file is sent: the upscaled copy when there is one.
    path = (_meta_cache.variant(owner, name, width) if width else None) or _meta_cache.best(owner, name)
    resp = send_from_directory(os.path.dirname(path), os.path.basename(path))
    resp.headers["Cache-Control"] = "private, max-age=3600"      # an upscaled copy may replace it
    return resp


# -------------------------------------------------------------------
# The module
# -------------------------------------------------------------------
_RESTART_WAITS_FOR = {"watch-metadata": "watch metadata", "watch-art-upscale": "watch art upscale"}


def _restart_probe():
    """What a safe restart waits for: a round of lookups, a picture on the GPU. The detection of intros is not on
    the list: it takes hours, keeps what it has and goes on where it was."""
    return [_RESTART_WAITS_FOR[t.name] for t in threading.enumerate() if t.name in _RESTART_WAITS_FOR]


def _leaves():
    return ("Your corrections, how far everyone has watched, the artwork and the TMDb key stay on the server and are "
            "used again when the module comes back. The films and series stay in the library.")


def watch_start():
    threading.Thread(target=_meta_loop, daemon=True, name="watch-metadata-loop").start()


def register(core):
    global _core, _watch_skip, WATCH_TMDB_FILE, WATCH_CACHE_DIR, _meta_store, _meta_cache, _meta_imdb
    _core = core
    core.bind(globals(), NAMES)
    base = core.base_dir
    _watch_stores.update(
        config=watch_library.WatchConfig(os.path.join(base, "watch_config.json")),
        overrides=watch_library.Overrides(os.path.join(base, "watch_overrides.json")),
        progress=watch_library.Progress(os.path.join(base, "watch_progress.json")))
    _watch_skip = watch_skip.SkipStore(base, log=lambda m: print(f"[Info] {m}", flush=True))
    WATCH_TMDB_FILE = os.environ.get("WATCH_TMDB_FILE") or os.path.join(base, "watch_tmdb.json")
    WATCH_CACHE_DIR = os.path.join(base, "watch_cache")
    _meta_store = watch_metadata.MetaStore(os.path.join(base, "watch_metadata.json"))
    _meta_cache = watch_metadata.ImageCache(WATCH_CACHE_DIR)
    _meta_imdb = watch_metadata.ImdbRatings(WATCH_CACHE_DIR)
    routes.attach(core.blueprint())
    core.site_addresses({"id": "watch", "title": "Watch"}, after="shares")
    core.provide("watch.leaves", _leaves)
    core.restart_probe("watch site", _restart_probe)
    core.on_start(watch_start)
