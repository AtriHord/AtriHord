"""The music site: the library's songs as a music page, at /music and on a host of its own.

/api/music/*, the genre map, shared music links, and the pages music.html, genres.html, merges.html and music_share.html.
What does the work lies in files of their own beside this one:
    music_library.py     the catalogue: songs, albums, artists, playlists out of the files' tags; own playlists; radios
    music_listened.py    seconds listened, for the charts
    music_loudness.py    how loud each song is; music_bake.py writes the gain into the files
    music_tempo.py       BPM of each song, through beat_tempo.py in child processes
    song_merge.py        one recording held twice becomes one song (song_merge_report.py: a dry run by hand)
    video_offsets.py     where a merged-in video starts
    song_covers.py       covers that show the wrong frame, made again
    genre_map.py         songs that sound alike placed side by side; genre_categories.py names the groups
    beatsaber_levels.py  Beat Saber levels, made by beatsaber_gen.py in a child process
    companion.py         download and self-update of the companion app
    settings.py          the fields on the settings page

Moved out of server.py as it was (SERVER_MODULES_PLAN.md, phase S10): the names of server.py it uses are NAMES below,
bound by register(); its routes are collected in `routes` and put on the module's blueprint there. Its files are where
they were before: music_*.json, music_listened.sqlite, music_bake.sqlite, music_cover_cache/, song_merge*.json,
video_offsets.json, song_covers.json, genre_categories.json and cache/beatsaber/, next to server.py. They stay when the
module is removed.

What it offers the server and other modules (module_feature, core.get):
    music.catalog()            (catalogue or None, being built); starts a build when one is due
    music.catalog_now()        the catalogue as it stands, or None; never starts anything
    music.sources()            which link each playlist folder was downloaded from (music_library.SourceRegistry)
    music.cover_response(root, path, size)     a song's cover as an answer, for whoever may see the file
    music.share_preview(share, token)          (description, og:type) for the link preview of a music link
"""
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
from urllib.parse import quote

from flask import jsonify, redirect, request, send_file

import media_ai
import media_dimensions
import module_host
import youtube_music_extractor as music_store

from . import (beatsaber_levels, companion, genre_categories, genre_map, music_bake, music_library, music_listened,
               music_loudness, music_tempo, song_covers, song_merge, video_offsets)
from .settings import SITE_FIELDS, SONG_COVER_FIELDS

# What this file uses of server.py (the exports where MODULES is made).
NAMES = ("ai_index_trashed", "CONFIG", "DEFAULT_ROOT_ID", "default_share_expiry", "DELETE_BAN", "DELETE_RELEASE",
         "downloads_busy", "DOWNLOADS_DIR", "_favorites_data", "_favorites_lock", "find_share",
         "find_share_including_expired", "get_all_roots", "get_authenticated_user", "get_embedded_cover",
         "get_media_index", "get_root", "invalidate_media_caches", "is_admin", "_json_maybe_gzip",
         "login_redirect_for", "media_dimensions_map", "MKA_CACHE_DIR", "MKA_COPY_TARGETS", "path_allowed_by_share",
         "_read_shares_unlocked", "require_admin", "resolve_media_path", "root_visible_to", "roots_for_user",
         "set_favorite", "share_expired", "share_label", "share_root_of", "share_summary", "shares_lock",
         "TRASH_DIR_NAME", "trash_resolved", "_write_shares_unlocked")
require_admin = module_host.late_decorator(globals(), "require_admin")
routes = module_host.Routes()
BASE_DIR = None                 # the server's folder; set by register()
HOLD = None                     # core.hold_while_draining; set by register()
# The names below that stand for a file or folder in BASE_DIR: register() makes paths of them.
PLACES = ("MUSIC_TAGS_FILE", "MUSIC_SOURCES_FILE", "MUSIC_PLAYLISTS_FILE", "MUSIC_LISTENING_FILE", "MUSIC_LISTENED_FILE",
         "MUSIC_LOUDNESS_FILE", "MUSIC_TEMPO_FILE", "MUSIC_COVER_DIR", "MUSIC_BAKE_FILE", "SONG_MERGE_FILE",
         "SONG_MERGE_PLAN_FILE", "SONG_MERGE_PROPOSALS_FILE", "VIDEO_OFFSETS_FILE")

# -------------------------------------------------------------------
# music.example.org: the music library, YouTube Music style
# -------------------------------------------------------------------
# User, 2026-09-22: "a new web page, music.example.org, that is served by the
# AtriHord server and works mostly like Youtube Music's interface does" -
# playlists, search over playlists/albums/artists/titles, re-downloading a
# playlist, channel view. The catalogue itself is music_library.py's; this part
# feeds it the library's audio files (from the path index, so trash, sidecars
# and hidden files never get in) and serves it per viewer.
#
# music.html answers /music and /music.html on every host, and "/" on the hosts
# named in Settings > Music ("hosts" in module.json, core.site_addresses), so
# the page works before a hostname and its Caddy block exist.
MUSIC_TAGS_FILE = "music_tags.json"
MUSIC_SOURCES_FILE = "music_sources.json"
MUSIC_PLAYLISTS_FILE = "music_playlists.json"
MUSIC_LISTENING_FILE = "music_listening.json"
# Seconds listened per account, song and hour, for charts (music_listened.py).
MUSIC_LISTENED_FILE = "music_listened.sqlite"
# How loud every song and song video is, so the page plays them all at one
# loudness (music_loudness.py).
MUSIC_LOUDNESS_FILE = "music_loudness.json"
# ffmpeg processes measuring at once: each is one core at nice 15, beside downloads.
MUSIC_LOUDNESS_WORKERS = 2
# The BPM of every song (music_tempo.py, beat_tempo.py): the
# analysis children run at nice 15, one core each, and only when librosa is
# installed in the server's Python (music_tempo.available()).
MUSIC_TEMPO_FILE = "music_tempo.json"
MUSIC_TEMPO_WORKERS = 2
# The most songs one report may carry: the pages report every minute, so a
# report holds the few songs of that minute.
MUSIC_LISTENED_MAX_ITEMS = 50
# The longest "where it was played from" the page may send with a play. Long
# enough for a playlist id or an artist's name, short enough that the store
# stays a store of plays.
MUSIC_CTX_MAX = 160
MUSIC_COVER_DIR = "music_cover_cache"
# Renditions, made once and kept: a row's thumbnail, the bar, the artwork
# Android's lock screen shows. They are a LADDER, not a limit - a request for
# more than the largest of them is served the cover inside the file itself
# (_music_cover_response), which is what the now-playing screen asks for.
MUSIC_COVER_SIZES = (96, 300, 600)
# The types a cover may be kept and served as, and the extension each is kept
# under: a cache hit for the file's own picture is one of these four names.
MUSIC_COVER_TYPES = (("jpg", "image/jpeg"), ("png", "image/png"),
                     ("webp", "image/webp"), ("gif", "image/gif"))
# Above this a cover is sent as a rendition after all. Nothing in the library
# comes close (the largest of forty sampled: 285 KB); it is here so that one
# lossless PNG cannot turn every play into a 40 MB download.
MUSIC_COVER_FULL_MAX = 12 * 1024 * 1024
# A rebuild after the path index changed waits at least this long after the
# last one started: a playlist download finishing song by song would otherwise
# rebuild it after every song.
MUSIC_REBUILD_MIN_S = 60
MUSIC_REF_RE = re.compile(r"^(v:[A-Za-z0-9_-]{11}|p:[^:\x00]{1,64}:[^\x00]{1,1000})$")
USER_PLAYLIST_ID_RE = re.compile(r"^u[0-9a-f]{11}$")

_music_lock = threading.Lock()
# again: a rebuild was asked for (force) while one was running - start it when that one ends.
_music = {"catalog": None, "index": None, "building": False, "last_start": 0.0, "error": None,
          "again": False}
_music_stores = {}


def _music_store(name, factory):
    with _music_lock:
        if name not in _music_stores:
            _music_stores[name] = factory()
        return _music_stores[name]


def music_sources():
    return _music_store("sources", lambda: music_library.SourceRegistry(MUSIC_SOURCES_FILE))


def music_playlists_store():
    return _music_store("playlists", lambda: music_library.UserPlaylists(MUSIC_PLAYLISTS_FILE))


def music_listening_store():
    return _music_store("listening", lambda: music_library.Listening(MUSIC_LISTENING_FILE))


def music_listened_store():
    return _music_store("listened", lambda: music_listened.Listened(MUSIC_LISTENED_FILE))


_music_map = {"checked": 0.0, "mtime": None, "positions": {}}


def music_positions():
    """{(root, path): [x, y, z]}: every analysed song's place on the genre
    map's 3D layout, which the radios walk (read once per map write). At most
    every GENRE_MAP_REBUILD_S this also starts a map rebuild when the map is
    behind the AI index, as the map page does: new songs must join the radios
    without anyone opening genres.html."""
    data = genre_map_loaded()
    now = time.time()
    if now - _music_map["checked"] >= GENRE_MAP_REBUILD_S:
        _music_map["checked"] = now
        try:
            if genre_map_behind(data, *genre_map_counts(media_ai.connect(BASE_DIR))):
                start_genre_map_build()
        except Exception as exc:
            print(f"[Warning] music: genre map check failed: {exc}", flush=True)
    if _music_map["mtime"] != _genre_map["mtime"]:
        _music_map["positions"] = {(t["root"], t["path"]): t["p3"]
                                   for t in (data or {}).get("tracks", []) if t.get("p3")}
        _music_map["mtime"] = _genre_map["mtime"]
    return _music_map["positions"]


def music_tag_cache():
    return _music_store("tags", lambda: music_library.TagCache(MUSIC_TAGS_FILE))


def music_loudness_cache():
    return _music_store("loudness", lambda: music_loudness.LoudnessCache(MUSIC_LOUDNESS_FILE))


def music_loudness_measurer():
    """Measures what the loudness cache is missing, in the background; every
    few hundred results (and at the end) the catalogue is built again, which
    is what hands the new gains to the page. The cache is fetched first:
    _music_store holds _music_lock (not reentrant) while it makes a store, so
    asking for another store inside the factory would deadlock."""
    cache = music_loudness_cache()
    return _music_store("loudness_measurer", lambda: music_loudness.Measurer(
        cache, workers=MUSIC_LOUDNESS_WORKERS, batch=200,
        on_batch=lambda: music_catalog(force=True)))


def _music_loudness_plan(catalog, names, roots):
    """The page's gains for every song and song video of `catalog`
    (music_loudness.plan). What is not measured yet is queued for the
    measurer and gets the typical gain meanwhile. names: the build's
    (root, path, full, stat) of every audio file."""
    stat_of = {(r, rel): (full, st) for r, rel, full, st in names}
    files = {}
    for s in catalog["songs"]:
        key = (s["root"], s["path"])
        if key in stat_of:
            files[key] = stat_of[key]
        for v in s.get("videos") or [s.get("video")]:
            if not v or (v[0], v[1]) in files or v[0] not in roots:
                continue
            full = os.path.join(roots[v[0]]["path"], v[1])
            try:
                files[(v[0], v[1])] = (full, os.stat(full))
            except OSError:
                pass
    cache = music_loudness_cache()
    measured, missing, live = {}, [], set()
    for key, (full, st) in files.items():
        live.add(cache.key(st))
        value = cache.get(st)
        if value is None:
            missing.append((full, st))
        else:
            measured[key] = value
    cache.prune(live)
    cache.save()
    if missing:
        music_loudness_measurer().want(missing)
    out = music_loudness.plan(measured)
    out["measured"], out["missing"] = len(measured), len(missing)
    _music_bake_want(catalog, names, measured, out.get("target"))
    return out


# Loudness baked into the song files themselves (music_bake.py): the page then
# plays every song at ~0 dB and needs no Web Audio boost. Songs only, never
# videos (user, 2026-12-18). Originals are copied, before the first change,
# under MUSIC_ORIGINALS_DIR - outside every root, so nothing lists them.
MUSIC_BAKE_ENABLED = True
MUSIC_BAKE_FILE = "music_bake.sqlite"
# Next to the server folder (/data2): the server's user can create it there,
# unlike under the root-owned /mnt/media, and no media root lists it.
MUSIC_ORIGINALS_DIR = os.environ.get("MEDIA_MUSIC_ORIGINALS_DIR") or ""      # set by register()


def _music_bake_moved(paths, old_st, new_st, new_value, method):
    """A song's bytes changed in place (music_bake). Its tags and tempo are the
    same, so their cache entries move to the new version instead of being
    worked out again; the loudness is known exactly for a header gain (a
    re-encode is measured again); renditions of the old bytes go."""
    moves = [music_tag_cache(), music_tempo_cache()]
    for cache in moves:
        with cache.lock:
            old = cache.data.get(cache.key(old_st))
            if old is not None:
                cache.data[cache.key(new_st)] = old
                cache.dirty = True
    lcache = music_loudness_cache()
    if method == "header":
        lcache.put(new_st, new_value)
    for full in paths:
        if full.lower().endswith(".mka"):
            stem = hashlib.sha256(full.encode("utf-8")).hexdigest()
            for ext in {e for e, _m, _f in MKA_COPY_TARGETS.values()} | {".ogg"}:
                try:
                    os.unlink(os.path.join(MKA_CACHE_DIR, stem + ext))
                except OSError:
                    pass


def music_baker():
    manifest = _music_store("bake_manifest", lambda: music_bake.Manifest(MUSIC_BAKE_FILE))

    def batch():
        for c in (music_loudness_cache(), music_tag_cache(), music_tempo_cache()):
            try:
                c.save()
            except OSError:
                pass
        music_catalog(force=True)

    return _music_store("baker", lambda: music_bake.Baker(
        manifest, MUSIC_ORIGINALS_DIR, music_loudness.gain_db,
        on_done=_music_bake_moved, on_batch=batch, batch=200,
        hold=HOLD, enabled=lambda: MUSIC_BAKE_ENABLED))


def _music_bake_want(catalog, names, measured, target):
    """Queue every measured SONG (not video) for baking at the library target;
    the baker skips what is already baked at that target."""
    try:
        if not MUSIC_BAKE_ENABLED or target is None:
            return
        by_inode = {}
        for _r, _rel, full, st in names:
            by_inode.setdefault((st.st_dev, st.st_ino), []).append(full)
        stat_of = {(r, rel): (full, st) for r, rel, full, st in names}
        items, seen = [], set()
        for s in catalog["songs"]:
            key = (s["root"], s["path"])
            if key not in stat_of or key not in measured:
                continue
            full, st = stat_of[key]
            ino = (st.st_dev, st.st_ino)
            if ino in seen:
                continue
            seen.add(ino)
            items.append((full, st, measured[key], by_inode.get(ino, [full])))
        added = music_baker().want(items, target)
        if added:
            print(f"[Info] music: {added} song(s) queued to have their loudness baked in "
                  f"(target {target} LUFS)", flush=True)
    except Exception as exc:
        print(f"[Warning] music: bake queue failed: {exc}", flush=True)


def music_tempo_cache():
    return _music_store("tempo", lambda: music_tempo.TempoCache(MUSIC_TEMPO_FILE))


def music_tempo_measurer():
    """The BPM analysis, in the background; like the loudness measurer, every
    hundred results (and at the end) the catalogue is built again, which hands
    the new numbers to the page. Cache fetched first (see music_loudness_measurer)."""
    cache = music_tempo_cache()
    return _music_store("tempo_measurer", lambda: music_tempo.make_measurer(
        cache, workers=MUSIC_TEMPO_WORKERS, on_batch=lambda: music_catalog(force=True)))


def _music_tempo_plan(catalog, names):
    """{root: {path: [bpm, confidence, changes, lowest, highest]}} for the
    songs measured so far; what is not measured yet is queued. Without
    librosa nothing is queued and nothing is known (the page then shows no
    BPM chip)."""
    cache = music_tempo_cache()
    measured, missing, live = {}, [], set()
    for root, rel, full, st in names:
        key = cache.key(st)
        live.add(key)
        value = cache.get(st)
        if value is None:
            missing.append((full, st))
        else:
            measured[(root, rel)] = value
    cache.prune(live)
    cache.save()
    if missing and music_tempo.available():
        music_tempo_measurer().want(missing)
    return music_tempo.plan(measured)


# The genre categories (genre_categories.py), derived from the genre map and
# kept in genre_categories.json so ids and names survive a rebuild.
_music_cats = {"mtime": None, "data": None}
_music_cats_lock = threading.Lock()


def music_categories():
    """genre_categories.build() of the current genre map, rebuilt once per map
    write (the clustering takes about a second)."""
    music_positions()
    data = genre_map_loaded()
    with _music_cats_lock:
        if _music_cats["mtime"] != _genre_map["mtime"] or _music_cats["data"] is None:
            previous = _music_cats["data"] or genre_categories.load(BASE_DIR)
            if data and data.get("tracks"):
                try:
                    built = genre_categories.build(data, previous)
                    genre_categories.save(BASE_DIR, built)
                    _music_cats.update(data=built, mtime=_genre_map["mtime"])
                except Exception as exc:
                    print(f"[Warning] music: genre categories failed: {exc}", flush=True)
                    _music_cats.update(data=previous, mtime=_genre_map["mtime"])
            else:
                _music_cats.update(data=previous, mtime=_genre_map["mtime"])
        return _music_cats["data"]


def _music_genres():
    """{(root, path): style} - each audio file's strongest style from the AI
    index (Discogs "Electronic---Phonk" shown as "Phonk")."""
    best = {}
    try:
        conn = media_ai.connect(BASE_DIR)
        for r in conn.execute("SELECT m.root AS root, m.path AS path, t.tag AS tag, t.p AS p FROM media m"
                              " JOIN media_tags t ON t.media_id = m.id"
                              " WHERE t.category = 'genre' AND m.kind = 'audio' AND m.trashed IS NULL"):
            key = (r["root"], r["path"])
            if key not in best or (r["p"] or 0) > best[key][1]:
                best[key] = (r["tag"], r["p"] or 0)
    except Exception as exc:
        print(f"[Warning] music: styles not read: {exc}", flush=True)
        return {}
    return {k: v[0].split("---")[-1] for k, v in best.items()}


def _build_music_catalog(index):
    roots = {r["id"]: r for r in get_all_roots()}
    names = []
    videos = []
    for row in index:
        if row[2] or row[0] not in roots:
            continue
        if music_library.is_video(row[1]):
            videos.append((row[0], row[1]))
            continue
        if not music_library.is_audio(row[1]):
            continue
        root = roots[row[0]]
        full = os.path.join(root["path"], row[1])
        try:
            st = os.stat(full)
        except OSError:
            continue
        names.append((row[0], row[1], full, st))
    tags = music_tag_cache()
    # What each copy of a music video measures, so the Video pill can play the
    # best of several copies of the same cut (music_library._rank_videos).
    dims = media_dimensions_map()

    def video_dims(root_id, rel):
        d = dims.get(media_dimensions.key_for(root_id, rel))
        if not d or len(d) < 2:
            return None
        return {"width": d[0], "height": d[1], "fps": media_dimensions.frame_rate_of(d),
                "duration": media_dimensions.duration_of(d)}
    catalog = music_library.build(names, tags, DEFAULT_ROOT_ID,
                                  songs_index=music_store.read_songs_index(DOWNLOADS_DIR),
                                  registry=music_sources().all(), genres=_music_genres(),
                                  root_names={rid: r.get("name") or rid for rid, r in roots.items()},
                                  videos=music_library.video_index(videos), video_dims=video_dims,
                                  renamed=song_merge.load_renamed(SONG_MERGE_FILE))
    tags.save()
    catalog["loudness"] = _music_loudness_plan(catalog, names, roots)
    catalog["tempo"] = _music_tempo_plan(catalog, names)
    catalog["video_offsets"] = video_offsets.load(VIDEO_OFFSETS_FILE)
    return catalog


def _music_build_thread(index):
    try:
        t0 = time.time()
        catalog = _build_music_catalog(index)
        with _music_lock:
            _music["catalog"], _music["index"], _music["error"] = catalog, index, None
        maybe_merge_songs(catalog)
        maybe_measure_video_offsets(catalog)
        loud = catalog.get("loudness") or {}
        print(f"[Info] music: catalogue built - {len(catalog['songs'])} songs, "
              f"{len(catalog['playlists'])} playlists in {time.time() - t0:.1f}s; loudness target "
              f"{loud.get('target')} LUFS, {loud.get('measured', 0)} files measured, "
              f"{loud.get('missing', 0)} waiting", flush=True)
    except Exception as exc:
        with _music_lock:
            _music["error"] = str(exc)[:300]
        print(f"[Warning] music: catalogue build failed: {exc}", flush=True)
    finally:
        with _music_lock:
            _music["building"] = False
            again, _music["again"] = _music["again"], False
        if again:
            music_catalog(force=True)


def music_catalog(force=False):
    """(catalogue or None, building). Built in the background from the path
    index, and built again when the index has been rebuilt since - a download
    finished, files moved - at most once a minute. The previous catalogue is
    served while the next is made; the first build reads every file's tags
    (~2 minutes for this library) and later ones only what is new."""
    index = get_media_index()
    with _music_lock:
        stale = _music["index"] is not index
        start = not _music["building"] and (
            _music["catalog"] is None or force
            or (stale and time.time() - _music["last_start"] >= MUSIC_REBUILD_MIN_S))
        if start:
            _music["building"], _music["last_start"] = True, time.time()
        elif force and _music["building"]:
            _music["again"] = True     # what this build has not seen yet (new loudness) needs one more
        catalog, building = _music["catalog"], _music["building"]
    if start:
        threading.Thread(target=_music_build_thread, args=(index,), daemon=True).start()
    return catalog, building


# --- One song, one title (song_merge.py) ---------------------------------------
# After each catalogue build, the pairs of songs that may be one recording held
# twice - "Geoxor & Canonblade - Sakura" by Geoxor beside "Sakura" by Geoxor &
# Canonblade - are listened to, and each that is one recording keeps its better
# file under the clean title (user, 2026-09-28: "This happens often. When such
# cases occur, keep the title that does not contain the artist name again.").
# One round at a time and never while a download runs, since the song store is
# being written then. A round that merged something builds the catalogue again,
# which starts the next round, until a round has nothing left to merge.
SONG_MERGE_FILE = "song_merges.json"
SONG_MERGE_PLAN_FILE = "song_merge_plan.json"
_song_merge_lock = threading.Lock()
_song_merge = {"running": False, "started": 0.0, "finished": 0.0, "last": None, "error": None}


def song_merge_enabled():
    return bool((CONFIG.get("song_merge") or {}).get("enabled", True))


def maybe_merge_songs(catalog):
    """Starts a round over `catalog` unless one runs, a download does, or the
    setting is off. True when it started one."""
    if not catalog or not song_merge_enabled() or downloads_busy():
        return False
    with _song_merge_lock:
        if _song_merge["running"]:
            return False
        _song_merge["running"], _song_merge["started"] = True, time.time()
    threading.Thread(target=_song_merge_round, args=(catalog,), daemon=True, name="song-merge").start()
    return True


def _shared_names():
    """{(root, path)} of every file a share link names: a merge leaves those
    names exactly as they are, because a link someone holds cannot follow."""
    out = set()
    with shares_lock:
        shares = _read_shares_unlocked()
    for share in shares if isinstance(shares, list) else []:
        if share.get("kind") == "file" and share.get("path"):
            out.add((share_root_of(share), share["path"]))
        for item in share.get("items", []) or []:
            if isinstance(item, dict) and item.get("path"):
                out.add((share_root_of(item), item["path"]))
    return out


def _song_merged(res, entry):
    """What the server keeps about files, after one merge: the trashed name
    leaves the AI index's search, a name that took the kept file's extension
    keeps its favourites, the retitled file's cached covers go, and a kept
    file that became a copy of ours keeps its record of the baked loudness."""
    if res.get("trashed"):
        ai_index_trashed([(res["trashed"][0], res["trashed"][1])], True)
    moves = res.get("moves") or {}
    if moves:
        with _favorites_lock:
            fans = [(user, {r: set(paths) for r, paths in roots.items()})
                    for user, roots in _favorites_data().items()]
        for user, by_root in fans:
            for (r, old), (_r, new) in moves.items():
                if old in by_root.get(r, ()):
                    set_favorite(user, r, new, True)
                    set_favorite(user, r, old, False)
    if res.get("before"):
        try:
            full = resolve_media_path(*entry["keep"])
            music_baker().manifest.move(music_bake.inode_key(res["before"]), music_bake.inode_key(os.stat(full)), full)
        except (OSError, sqlite3.Error) as exc:
            print(f"[Warning] music: the loudness record of {entry['keep'][1]} did not follow: {exc}", flush=True)
    if res.get("retagged") and res.get("before"):
        try:
            music_forget_cover(resolve_media_path(*entry["keep"]), res["before"])
        except OSError:
            pass


SONG_MERGE_PROPOSALS_FILE = "song_merge_proposals.json"
_proposals_lock = threading.Lock()


def _proposal_id(entry):
    raw = "|".join(sorted(["%s:%s" % tuple(entry["keep"]), "%s:%s" % tuple(entry["drop"])]))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _proposals_read():
    try:
        with open(SONG_MERGE_PROPOSALS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    data.setdefault("open", {})
    data.setdefault("declined", [])
    return data


def _proposals_write(data):
    tmp = SONG_MERGE_PROPOSALS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, SONG_MERGE_PROPOSALS_FILE)


def _song_merge_propose(pairs):
    """Stores the pairs the round judged one recording as open proposals; a pair
    already open or declined is left alone. Returns how many are new."""
    added = 0
    with _proposals_lock:
        data = _proposals_read()
        for entry in pairs:
            pid = _proposal_id(entry)
            if pid in data["open"] or pid in data["declined"]:
                continue
            slim = {k: entry.get(k) for k in ("kind", "keep", "drop", "keep_was", "drop_was", "title", "artist",
                                              "keep_quality", "drop_quality", "ber", "tone", "apart",
                                              "keep_duration", "drop_duration")}
            slim["found"] = int(time.time())
            data["open"][pid] = slim
            added += 1
        # a proposal whose files are gone (merged by hand, deleted) is dropped
        for pid, e in list(data["open"].items()):
            try:
                if not (os.path.exists(resolve_media_path(*e["keep"])) and os.path.exists(resolve_media_path(*e["drop"]))):
                    del data["open"][pid]
            except Exception:
                del data["open"][pid]
        if added:
            _proposals_write(data)
    return added


@routes.route("/api/music/merge-proposals", methods=["GET"])
@require_admin
def music_merge_proposals():
    with _proposals_lock:
        data = _proposals_read()
    out = []
    for pid, e in sorted(data["open"].items(), key=lambda kv: kv[1].get("found", 0)):
        row = dict(e, id=pid)
        for side in ("keep", "drop"):
            r, p = e[side]
            row[side + "_url"] = f"/api/media/file?root={quote(r, safe='')}&path={quote(p, safe='')}"
            row[side + "_cover"] = f"/api/music/cover?root={quote(r, safe='')}&path={quote(p, safe='')}&s=600"
        out.append(row)
    return jsonify({"proposals": out, "declined": len(data["declined"])})


@routes.route("/api/music/merge-proposals/decide", methods=["POST"])
@require_admin
def music_merge_decide():
    """{"id", "action": "merge" | "decline", "cover": "keep" | "drop" | null,
    "title"?, "artist"?}. A merge goes into the plan the next round applies (and a round is started)."""
    body = request.get_json(silent=True) or {}
    pid, action = str(body.get("id") or ""), body.get("action")
    if action not in ("merge", "decline"):
        return jsonify({"error": "action must be merge or decline"}), 400
    with _proposals_lock:
        data = _proposals_read()
        e = data["open"].get(pid)
        if not e:
            return jsonify({"error": "no such open proposal"}), 404
        if action == "merge":
            side = body.get("cover")
            cover = e[side] if side in ("keep", "drop") else None
            vid = None
            for side_name in ("keep", "drop"):
                try:
                    vid = vid or (music_probe_video_id(e[side_name]))
                except Exception:
                    pass
            entry = {"keep": e["keep"], "drops": [e["drop"]],
                     "title": str(body.get("title") or e["title"]), "artist": str(body.get("artist") or e["artist"]),
                     "cover": cover, "video_id": vid}
            try:
                with open(SONG_MERGE_PLAN_FILE, encoding="utf-8") as fh:
                    plan = json.load(fh)
            except (OSError, ValueError):
                plan = {"entries": []}
            plan.setdefault("entries", []).append(entry)
            tmp = SONG_MERGE_PLAN_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(plan, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, SONG_MERGE_PLAN_FILE)
        else:
            data["declined"].append(pid)
        del data["open"][pid]
        _proposals_write(data)
    started = False
    if action == "merge":
        # music_catalog() answers (catalogue, building). With no catalogue yet it has just started the build, and
        # the build starts the round when it is done; the approval is in the plan file either way.
        catalog, _building = music_catalog()
        started = maybe_merge_songs(catalog)
    return jsonify({"ok": True, "round_started": started})


def music_probe_video_id(ref):
    """The video id a file carries in its tags, or None."""
    return music_library.probe(resolve_media_path(*ref)).get("video_id") or None


def _song_merge_round(catalog):
    report, error = None, None
    try:
        roots = {r["id"]: r["path"] for r in get_all_roots()}
        if os.path.exists(SONG_MERGE_PLAN_FILE):
            # The owner's own decisions first (song_merge.run_plan); the file is set aside when
            # they were applied, so they run once.
            with open(SONG_MERGE_PLAN_FILE, encoding="utf-8") as fh:
                plan = json.load(fh)
            report = song_merge.run_plan(plan, catalog["songs"], roots, DEFAULT_ROOT_ID, DOWNLOADS_DIR,
                                         SONG_MERGE_FILE, shared=_shared_names(), busy=downloads_busy,
                                         record_song=music_store.record_song, on_merged=_song_merged,
                                         log=lambda m: print(f"[Info] song merge: {m}", flush=True))
            print(f"[Info] song merge plan: {report['merged']} merged, {report['skipped']} skipped, "
                  f"{report['failed']} not merged (trash batch {report['batch']})", flush=True)
            if not report.get("stopped"):
                os.replace(SONG_MERGE_PLAN_FILE, SONG_MERGE_PLAN_FILE + ".done")
            report = {"candidates": 0, "listened": 0, "same": 0, "different": 0, "undecodable": 0,
                      "merged": report["merged"], "failed": report["failed"], "held": 0, "stopped": report.get("stopped"),
                      "batch": report["batch"], "pairs": [], "plan": True}
        else:
            # Owner 2026-11-28 ("Only after review"): the listening round never merges on its
            # own any more. What it finds is a proposal (song_merge_proposals.json); a merge
            # happens when the owner approves it on /merges.html, which writes the plan above.
            report = song_merge.run(catalog["songs"], roots, DEFAULT_ROOT_ID, DOWNLOADS_DIR, SONG_MERGE_FILE,
                                    apply=False, shared=_shared_names(), busy=downloads_busy,
                                    record_song=music_store.record_song, on_merged=_song_merged,
                                    log=lambda m: print(f"[Info] song merge: {m}", flush=True))
            added = _song_merge_propose(report["pairs"])
            if added:
                print(f"[Info] song merge: {added} new proposals for review", flush=True)
        if report["listened"] or report["merged"] or report["failed"]:
            print(f"[Info] song merge: {report['candidates']} pairs to look at, {report['listened']} "
                  f"listened to, {report['same']} one recording, {report['merged']} merged, "
                  f"{report['failed']} not merged" + (f" (trash batch {report['batch']})" if report["batch"] else "")
                  + (f", stopped: {report['stopped']}" if report["stopped"] else ""), flush=True)
    except Exception as exc:
        error = str(exc)[:300]
        print(f"[Warning] song merge failed: {exc}", flush=True)
    finally:
        with _song_merge_lock:
            _song_merge.update(running=False, finished=time.time(), error=error, last=report)
    if report and (report["merged"] or report.get("tidied")):
        invalidate_media_caches()
        music_catalog(force=True)


# --- Where a merged-in video starts (video_offsets.py) -------------------------
# A song that absorbed a duplicate may offer the duplicate's video too, cut a
# few seconds differently from the song's audio. One background pass per
# catalogue measures the videos nobody has yet and builds the catalogue again
# when it found any, so the Song | Video switch can follow the difference.
VIDEO_OFFSETS_FILE = video_offsets.FILE_NAME
_video_offsets_lock = threading.Lock()


def maybe_measure_video_offsets(catalog):
    if not catalog or downloads_busy() or not video_offsets.pending(catalog["songs"], video_offsets.load(VIDEO_OFFSETS_FILE)):
        return False
    if not _video_offsets_lock.acquire(blocking=False):
        return False

    def run():
        try:
            roots = {r["id"]: r["path"] for r in get_all_roots()}
            if video_offsets.update(catalog["songs"], roots, VIDEO_OFFSETS_FILE, busy=downloads_busy,
                                    log=lambda m: print(f"[Info] {m}", flush=True)):
                music_catalog(force=True)
        except Exception as exc:
            print(f"[Warning] video offsets failed: {exc}", flush=True)
        finally:
            _video_offsets_lock.release()
    threading.Thread(target=run, daemon=True, name="video-offsets").start()
    return True


# ---------------------------------------------------------------------------
# Genre map (genres.html): every analysed track, placed so that tracks the
# genre model hears alike sit together. genre_map.py lays it out in a child
# process - seconds to minutes of O(n^2) numpy that has no place in a request
# thread or in this process's memory - and the route serves what it wrote,
# starting a rebuild when the store has moved on.
# ---------------------------------------------------------------------------
GENRE_MAP_REBUILD_S = 600          # at most one build started per 10 minutes
GENRE_MAP_THREADS = "4"            # BLAS threads for the build: it shares the VM
_genre_map = {"proc": None, "started": 0.0, "finished": 0.0, "exit": None,
              "last_line": "", "data": None, "mtime": None, "idsum": 0}
_genre_map_lock = threading.Lock()


def genre_map_building():
    proc = _genre_map["proc"]
    return proc is not None and proc.poll() is None


def genre_map_loaded():
    """The last map genre_map.py wrote, parsed once per write."""
    try:
        mtime = os.path.getmtime(genre_map.map_path(BASE_DIR))
    except OSError:
        return None
    if _genre_map["mtime"] != mtime:
        data = genre_map.load_map(BASE_DIR)
        _genre_map.update(data=data, mtime=mtime,
                          idsum=sum(t["id"] for t in data["tracks"]) if data else 0)
    return _genre_map["data"]


def start_genre_map_build():
    """genre_map.py in the background. False while one runs, or when one
    started under GENRE_MAP_REBUILD_S ago - during a backfill the store moves
    on every few seconds, and the map need not chase it."""
    with _genre_map_lock:
        if genre_map_building() or time.time() - _genre_map["started"] < GENRE_MAP_REBUILD_S:
            return False
        env = dict(os.environ, OPENBLAS_NUM_THREADS=GENRE_MAP_THREADS,
                   OMP_NUM_THREADS=GENRE_MAP_THREADS, MKL_NUM_THREADS=GENRE_MAP_THREADS, PYTHONPATH=BASE_DIR)
        try:
            proc = subprocess.Popen(
                [sys.executable, "-u", os.path.abspath(genre_map.__file__), BASE_DIR],
                cwd=BASE_DIR, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        except OSError as exc:
            _genre_map.update(started=time.time(), exit=-1, last_line=str(exc)[:300])
            return False
        _genre_map.update(proc=proc, started=time.time(), exit=None, last_line="")

    def watch():
        for line in proc.stdout:
            if line.strip():
                _genre_map["last_line"] = line.strip()[:300]
        _genre_map.update(exit=proc.wait(), finished=time.time())
        if _genre_map["exit"]:
            print(f"[Warning] genre map build failed ({_genre_map['exit']}): {_genre_map['last_line']}")

    threading.Thread(target=watch, daemon=True, name="genre-map").start()
    return True


def genre_map_counts(conn):
    """(tracks with an embedding, sum of their media ids): the map is behind
    when either differs from what it was built from - a count alone would
    miss one track trashed while another arrived."""
    return conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(e.media_id), 0) FROM audio_embeddings e"
        " JOIN media m ON m.id = e.media_id WHERE m.trashed IS NULL").fetchone()


def genre_map_behind(data, count, idsum):
    return count > 0 and (data is None or data.get("count") != count or _genre_map["idsum"] != idsum)


@routes.route("/api/media/genre-map", methods=["GET"])
def media_genre_map():
    """The map for genres.html: every track with an embedding in a root the
    user may see, as rows in the order of "fields". A map behind the store is
    served as it is while a rebuild runs; the page polls and glides over."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    try:
        conn = media_ai.connect(BASE_DIR)
        count, idsum = genre_map_counts(conn)
        music, analysed = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(genre_model IS NOT NULL), 0) FROM media"
            " WHERE kind = 'audio' AND trashed IS NULL").fetchone()
        trashed = {r[0] for r in conn.execute(
            "SELECT id FROM media WHERE kind = 'audio' AND trashed IS NOT NULL")}
    except Exception as exc:
        print(f"[Warning] genre map unavailable: {exc}")
        return jsonify({"error": "The AI index is not available"}), 503

    data = genre_map_loaded()
    stale = genre_map_behind(data, count, idsum)
    if stale:
        start_genre_map_build()

    allowed = {r["id"] for r in roots_for_user(user)}
    root_index = {}
    rows = []
    for t in (data or {}).get("tracks", []):
        if t["root"] not in allowed or t["id"] in trashed:
            continue
        ri = root_index.setdefault(t["root"], len(root_index))
        rows.append([t["id"], ri, t["path"], t["size"], t["g"], t["s"], t["p2"], t["p3"]])
    failed = _genre_map["exit"] not in (None, 0) and not genre_map_building()
    return jsonify({
        "fields": ["id", "root", "path", "size", "genre", "styles", "xy", "xyz"],
        "tracks": rows,
        "parents": (data or {}).get("parents", []),
        "styles": (data or {}).get("styles", []),
        "roots": [{"id": rid, "name": (get_root(rid) or {}).get("name", rid)} for rid in root_index],
        "built": (data or {}).get("built"),
        "method": (data or {}).get("method"),
        "model": (data or {}).get("model"),
        "building": genre_map_building(),
        "stale": stale,
        # The build's own last line for an admin; it can name server paths.
        "error": (_genre_map["last_line"] if is_admin(user) else "the layout could not be built") if failed else None,
        "music": music,
        "analysed": analysed,
    })


@routes.route("/api/music/library", methods=["GET"])
def music_library_api():
    """Everything the page shows, for this viewer: songs in the roots they may
    see, playlists, channels, albums, their own playlists, and whether they
    may sync (download). 202 while the first build is still running."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    catalog, building = music_catalog()
    if catalog is None:
        with _music_lock:
            error = _music["error"]
        return jsonify({"building": True, "error": error}), 202
    view = music_library.for_viewer(catalog, {r["id"] for r in roots_for_user(user)},
                                    music_playlists_store().of(user["username"]), can_sync=is_admin(user),
                                    positions=music_positions(),
                                    listening=music_listening_store().summary(user["username"]),
                                    categories=music_categories())
    view["building"] = building
    return _json_maybe_gzip(view)


MUSIC_SHARE_MAX = 500          # songs in one link


def _music_songs_by_ref(catalog, visible_roots):
    """{ref: song} for every song the viewer may see - the page's own refs
    ("v:<video id>" or "p:<root>:<path>"), including a song's other names, so
    a playlist's hard link finds the song it points at."""
    out = {}
    for s in catalog["songs"]:
        if s["root"] not in visible_roots:
            continue
        out.setdefault(music_library.song_ref(s), s)
        out.setdefault("p:%s:%s" % (s["root"], s["path"]), s)
        for r, p in s.get("names", []):
            out.setdefault("p:%s:%s" % (r, p), s)
    for s in catalog["songs"]:
        if s["root"] in visible_roots:
            for ref in s.get("aliases") or ():
                out.setdefault(ref, s)          # a merged song's dropped id or renamed name
    return out


def _beatsaber_resolve(user, refs):
    """{ref: {full, title, artist}} for the songs of the music page that this user may see (beatsaber_levels)."""
    catalog, _building = music_catalog()
    if catalog is None:
        return {}
    by_ref = _music_songs_by_ref(catalog, {r["id"] for r in roots_for_user(user)})
    out = {}
    for ref in refs:
        song = by_ref.get(ref)
        root = get_root(song["root"]) if song else None
        if not root:
            continue
        base = os.path.realpath(root["path"])
        full = os.path.realpath(os.path.join(base, song["path"]))
        if os.path.commonpath([base, full]) != base or not os.path.isfile(full):
            continue
        out[ref] = {"full": full, "title": song.get("title") or "", "artist": song.get("artist") or ""}
    return out


@routes.route("/api/music/share", methods=["POST"])
def music_share_create():
    """A link to songs, kept in AtriHord's own share store as a POOL share
    (user, 2026-09-23: "consider piggy-backing AtriHord's system such that the
    shared can be managed there"): Settings > Shares lists it, gives it an
    expiry, revokes it, counts its views and takes a cover for it, exactly as
    for a shared folder. `view`: "music" is the only thing that marks it, and
    it is what makes /share/<token> serve the music viewer.

    Body: {"refs": [song ref, ...], "label": "...", "kind": "playlist|album|
    artist|song|songs", "subtitle": "..."}. The ORDER of refs is the order of
    the link, which a share of a playlist needs."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    refs = data.get("refs")
    if not isinstance(refs, list) or not refs:
        return jsonify({"error": "refs is required"}), 400
    if len(refs) > MUSIC_SHARE_MAX:
        return jsonify({"error": "A link holds at most %d songs" % MUSIC_SHARE_MAX}), 400
    catalog, _building = music_catalog()
    if catalog is None:
        return jsonify({"error": "The music library is still being read"}), 503
    by_ref = _music_songs_by_ref(catalog, {r["id"] for r in roots_for_user(user)})

    items = []
    seen = set()
    for ref in refs:
        song = by_ref.get(ref) if isinstance(ref, str) else None
        if not song:
            continue
        key = (song["root"], song["path"])
        if key in seen:
            continue
        seen.add(key)
        items.append({"path": song["path"], "kind": "file", "root": song["root"]})
    if not items:
        return jsonify({"error": "None of those songs could be found"}), 404

    kind = (data.get("kind") or "songs").strip()[:40]
    label = (data.get("label") or "").strip()[:200]
    if not label:
        label = items[0]["path"].rsplit("/", 1)[-1] if len(items) == 1 else "Shared music"
    share = {
        "id": secrets.token_urlsafe(24),
        "kind": "pool",
        "view": "music",
        "music": {"kind": kind, "subtitle": (data.get("subtitle") or "").strip()[:200]},
        "label": label,
        "items": items,
        "created_by": user["username"],
        "created_at": time.time(),
        "expires_at": default_share_expiry(),
        "revoked": False,
    }
    with shares_lock:
        shares = _read_shares_unlocked()
        shares.append(share)
        _write_shares_unlocked(shares)
    out = share_summary(share)
    out["songs"] = len(items)
    return jsonify(out)


@routes.route("/api/music/cover", methods=["GET"])
def music_cover():
    """A song's embedded cover at 96, 300 or 600 px, as WebP, made once and
    kept (by file version, so every name of a song shares it). 404 when the
    song has none - remembered too, since a Matroska cover costs an ffmpeg run
    to look for."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    root_id = (request.args.get("root") or DEFAULT_ROOT_ID).strip()
    if not root_visible_to(user, root_id):
        return jsonify({"error": "Forbidden"}), 403
    return _music_cover_response(root_id, request.args.get("path", ""), request.args.get("s"))


def _music_cover_response(root_id, rel_path, want_size):
    """The cover itself, once the caller has decided who may see it: a signed
    in viewer with that root, or anyone holding a share token that covers this
    song."""
    full = resolve_media_path(root_id, rel_path)
    if not full or not os.path.isfile(full):
        return jsonify({"error": "Not found"}), 404
    try:
        want = int(want_size or 300)
    except (TypeError, ValueError):
        want = 300
    # The smallest rendition that covers what was asked for - and "full", the
    # file's own picture, for anything the ladder cannot reach. The screen a
    # song is played on asks for its own size (music.js stageCoverSize), so a
    # 4K display is sent the cover the file holds instead of a 600 px copy of
    # it stretched over 8 megapixels (user, 2026-09-23).
    size = next((s for s in MUSIC_COVER_SIZES if s >= want), "full")
    st = os.stat(full)
    key = hashlib.sha1(f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{size}".encode()).hexdigest()
    folder = os.path.join(MUSIC_COVER_DIR, key[:2])
    missing = os.path.join(folder, key + ".none")
    if os.path.exists(missing):
        return jsonify({"error": "No cover"}), 404
    if size == "full":
        for ext, mime in MUSIC_COVER_TYPES:
            hit = os.path.join(folder, f"{key}.{ext}")
            if os.path.isfile(hit):
                return music_cover_send(hit, mime)
    else:
        cached = os.path.join(folder, key + ".webp")
        if os.path.isfile(cached):
            return music_cover_send(cached, "image/webp")
    cover = get_embedded_cover(full)
    os.makedirs(folder, exist_ok=True)
    if not cover:
        open(missing, "w").close()
        return jsonify({"error": "No cover"}), 404
    blob = cover[1]
    if size == "full":
        mime, ext = music_cover_type(blob[:12])
        if mime and len(blob) <= MUSIC_COVER_FULL_MAX:
            out = os.path.join(folder, f"{key}.{ext}")
            with open(out + ".part", "wb") as fh:
                fh.write(blob)
            os.replace(out + ".part", out)
            return music_cover_send(out, mime)
        # A type nothing agrees on, or a picture too large to send whole: the
        # largest rendition instead, kept under the key that was asked for.
        size = MUSIC_COVER_SIZES[-1]
    cached = os.path.join(folder, key + ".webp")
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(blob))
        img.draft("RGB", (size, size))
        img = img.convert("RGB")
        img.thumbnail((size, size), Image.LANCZOS)
        tmp = cached + ".part"
        img.save(tmp, "WEBP", quality=82, method=4)
        os.replace(tmp, cached)
    except Exception as exc:
        print(f"[Warning] music: cover of {full} not made: {exc}", flush=True)
        return jsonify({"error": "Unreadable cover"}), 404
    return music_cover_send(cached, "image/webp")


def _music_refs(value):
    """The song references in a request body that look like references."""
    if not isinstance(value, list):
        return None
    return [v for v in value if isinstance(v, str) and MUSIC_REF_RE.match(v)]


@routes.route("/api/music/playlists", methods=["POST"])
def music_playlist_create():
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    try:
        pid, pl = music_playlists_store().create(user["username"], str(data.get("name") or ""))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    songs = _music_refs(data.get("songs")) or []
    if songs:
        pl = music_playlists_store().update(user["username"], pid, add=songs)
    return jsonify({"id": pid, "playlist": pl})


@routes.route("/api/music/playlists/<pid>", methods=["PATCH", "DELETE"])
def music_playlist_edit(pid):
    """Rename, reorder (songs = the whole new order), add or remove songs; or
    delete. Only the viewer's own playlists - there is no other kind here."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    if not USER_PLAYLIST_ID_RE.match(pid or ""):
        return jsonify({"error": "Not found"}), 404
    store = music_playlists_store()
    if request.method == "DELETE":
        return (jsonify({"success": True}) if store.delete(user["username"], pid)
                else (jsonify({"error": "Not found"}), 404))
    data = request.get_json(silent=True) or {}
    name = data.get("name")
    if name is not None and not isinstance(name, str):
        return jsonify({"error": "name must be text"}), 400
    songs = _music_refs(data.get("songs")) if "songs" in data else None
    if "songs" in data and songs is None:
        return jsonify({"error": "songs must be a list"}), 400
    pl = store.update(user["username"], pid, name=name, songs=songs,
                      add=_music_refs(data.get("add")), remove=_music_refs(data.get("remove")))
    if pl is None:
        return jsonify({"error": "Not found"}), 404
    return jsonify({"id": pid, "playlist": pl})


def _music_radio(value):
    """The radio a request names, checked: {id, kind, key, title}, None when
    it names none, False when what it sent is not one. The id is always
    "<kind>:<key>" - the page's own id must agree."""
    if value is None:
        return None
    if not isinstance(value, dict):
        return False
    kind, key, title = value.get("kind"), value.get("key"), value.get("title")
    if kind not in music_library.RADIO_KINDS or not isinstance(key, str) or not isinstance(title, str):
        return False
    if not 0 < len(key) <= 1000 or "\x00" in key or len(title) > 200:
        return False
    if kind == "song" and not MUSIC_REF_RE.match(key):
        return False
    rid = f"{kind}:{key}"
    if value.get("id") not in (None, rid):
        return False
    return {"id": rid, "kind": kind, "key": key, "title": title.strip()}


@routes.route("/api/music/played", methods=["POST"])
def music_played():
    """A song started: kept per account for the radios and the history. What
    was picked by hand ("user") seeds "Radios for you"; a radio ("radio", with
    the radio) remembers what it played, so it never plays a song twice; "ctx"
    names where the song was played from (music_library.Listening), which is
    what lets the history say "from Night drive"."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    ref, src = data.get("ref"), data.get("src")
    if not isinstance(ref, str) or not MUSIC_REF_RE.match(ref):
        return jsonify({"error": "ref must be a song reference"}), 400
    if src not in music_library.PLAY_SOURCES:
        return jsonify({"error": "src must be one of " + ", ".join(music_library.PLAY_SOURCES)}), 400
    radio = _music_radio(data.get("radio"))
    if radio is False or (radio is None) != (src != "radio"):
        return jsonify({"error": "a radio play names its radio, and only a radio play does"}), 400
    ctx = data.get("ctx")
    if ctx is not None and (not isinstance(ctx, str) or len(ctx) > MUSIC_CTX_MAX):
        return jsonify({"error": f"ctx must be a string of at most {MUSIC_CTX_MAX} characters"}), 400
    music_listening_store().record(user["username"], ref, src, radio, ctx=ctx or None)
    return jsonify({"success": True})


# ---- time listened, for charts (music_listened.py) ------------
_music_file_songs = {"catalog": None, "map": {}}


def _music_song_for_file(catalog, root, path):
    """The song a played FILE is: its audio under any of its names (a
    playlist's hard link as well as its home under the artist), or one of its
    music videos - "the video associated with an audio track counts as the
    song" (user, 2026-09-24). None for anything else. Mapped once per
    catalogue."""
    with _music_lock:
        if _music_file_songs["catalog"] is not catalog:
            files = {}
            for s in catalog["songs"]:
                files.setdefault((s["root"], s["path"]), s)
                for r, p in s.get("names") or []:
                    files.setdefault((r, p), s)
            # Videos after every audio name: a file that is somehow both keeps
            # the song it is the audio of.
            for s in catalog["songs"]:
                for v in s.get("videos") or [s.get("video")]:
                    if v:
                        files.setdefault((v[0], v[1]), s)
            _music_file_songs.update(catalog=catalog, map=files)
        return _music_file_songs["map"].get((root, path))


@routes.route("/api/music/listened", methods=["POST"])
def music_listened_add():
    """Seconds that played, from the music page (by song ref) or AtriHord's
    preview (by file: a song, or its music video, counts as the song).

    Body: {"items": [{"ref": "v:...", "s": 42.5} | {"root": "...", "path": "...",
    "s": 42.5}, ...]}. Answers {"counted": [bool per item]}: false is a file
    that is not a song, or a ref no longer in the library - the preview stops
    reporting that file. 503 while the first catalogue is being built, when a
    file cannot be told from a song yet (the page keeps the time and sends it
    again)."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    items = data.get("items")
    if not isinstance(items, list) or not items or len(items) > MUSIC_LISTENED_MAX_ITEMS:
        return jsonify({"error": f"items must be a list of 1 to {MUSIC_LISTENED_MAX_ITEMS} entries"}), 400
    catalog, _building = music_catalog()
    visible = {r["id"] for r in roots_for_user(user)}
    by_ref = _music_songs_by_ref(catalog, visible) if catalog else None
    counted, rows = [], []
    for item in items:
        seconds = item.get("s") if isinstance(item, dict) else None
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 < seconds < float("inf"):
            return jsonify({"error": "every item needs s, the seconds listened"}), 400
        ref, root, path = item.get("ref"), item.get("root"), item.get("path")
        song = None
        if isinstance(ref, str):
            if not MUSIC_REF_RE.match(ref):
                return jsonify({"error": "ref must be a song reference"}), 400
            if by_ref is not None:
                song = by_ref.get(ref)
                ref = music_library.song_ref(song) if song else None
        elif isinstance(root, str) and isinstance(path, str):
            if catalog is None:
                return jsonify({"error": "The music library is still being read"}), 503
            root = root or DEFAULT_ROOT_ID           # AtriHord's entries may leave the built-in root blank
            song = _music_song_for_file(catalog, root, path) if root in visible else None
            ref = music_library.song_ref(song) if song and song["root"] in visible else None
        else:
            return jsonify({"error": "every item needs a ref, or a root and a path"}), 400
        counted.append(ref is not None)
        if ref is not None:
            rows.append((ref, seconds, song))
    if rows:
        music_listened_store().add(user["username"], rows)
    return jsonify({"counted": counted})


@routes.route("/api/music/listened", methods=["GET"])
def music_listened_summary():
    """The viewer's own listening: the total, songs by time listened and the
    time per UTC day. ?days=N for the last N days (default: everything)."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    try:
        days = float(request.args.get("days") or 0)
    except ValueError:
        days = 0
    try:
        limit = min(500, max(1, int(request.args.get("limit") or 50)))
    except ValueError:
        limit = 50
    since = time.time() - days * 86400 if days > 0 else None
    return jsonify(music_listened_store().summary(user["username"], since, limit))


# ---------------------------------------------------------------------------
# Song covers: the job that remakes a cover from a better frame (song_covers.py,
# It reads the songs, fetches videos again and writes pictures
# back, so it is admin-only from the outside; the worker itself runs from the
# server's own thread.
# ---------------------------------------------------------------------------

def song_covers_settings():
    merged = json.loads(json.dumps(song_covers.DEFAULTS))
    merged.update(CONFIG.get("song_covers") or {})
    return merged


def music_cover_type(blob):
    """(mimetype, extension) read from the picture's own bytes, or (None, None)
    for something this route will not serve whole.

    Read from the bytes rather than taken from get_embedded_cover, which
    reports what the CONTAINER claims: a .mka cover comes back declared
    "image/png" whatever it is, because get_mka_cover copies the attachment's
    own bitstream into a file it happens to have named cover.png."""
    if blob[:3] == b"\xff\xd8\xff":
        return "image/jpeg", "jpg"
    if blob[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", "png"
    if blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return "image/webp", "webp"
    if blob[:4] == b"GIF8":
        return "image/gif", "gif"
    return None, None


def music_cover_send(path, mime):
    resp = send_file(path, mimetype=mime)
    resp.headers["Cache-Control"] = "private, max-age=604800"
    return resp


def music_forget_cover(full, old_stat):
    """Throws away what music_cover() made of a song's old picture.

    The job puts the song's timestamp back after writing (so the library keeps
    dating it by when it was downloaded), which leaves the cache key it was
    stored under reachable - the picture inside the file is simply not that
    one any more."""
    for st in (old_stat, os.stat(full)):
        for size in MUSIC_COVER_SIZES + ("full",):
            key = hashlib.sha1(f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{size}".encode()).hexdigest()
            folder = os.path.join(MUSIC_COVER_DIR, key[:2])
            for name in [key + ".webp", key + ".none"] + [f"{key}.{e}" for e, _m in MUSIC_COVER_TYPES]:
                try:
                    os.remove(os.path.join(folder, name))
                except OSError:
                    pass


MERGES_PAGE = None              # the file of merges.html; set by register()
_song_covers = None             # the job (song_covers.SongCovers); set by register()


@routes.route("/api/music/covers", methods=["GET"])
def music_covers_status():
    """What the job has done and what is left of it."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    if not is_admin(user):
        return jsonify({"error": "Forbidden"}), 403
    return jsonify(_song_covers.status())


@routes.route("/api/music/covers/scan", methods=["POST"])
@require_admin
def music_covers_scan():
    """Reads every song's cover again and fills the queue. Downloads nothing,
    so it is safe to press at any time; `force` also reconsiders the songs it
    has already been through."""
    data = request.get_json(silent=True) or {}
    force = bool(data.get("force"))
    result = {}

    def work():
        result.update(_song_covers.scan(force=force))

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(timeout=25)
    if thread.is_alive():
        return jsonify({"started": True, "running": True})
    return jsonify({"started": True, "running": False, **result})


@routes.route("/api/music/covers/song", methods=["POST"])
@require_admin
def music_covers_song():
    """Puts one song at the front of the queue - the page's "improve this
    cover" (body {root, path}, the song's own path in the library)."""
    data = request.get_json(silent=True) or {}
    root_id = (data.get("root") or DEFAULT_ROOT_ID).strip()
    full = resolve_media_path(root_id, data.get("path", ""))
    store = os.path.join(DOWNLOADS_DIR, "youtube_music")
    if not full or not os.path.isfile(full):
        return jsonify({"error": "Not found"}), 404
    real = os.path.realpath(full)
    if not real.startswith(os.path.realpath(store) + os.sep):
        return jsonify({"error": "Only songs in the music store have a video to take a frame from"}), 400
    rel = os.path.relpath(real, os.path.realpath(store)).replace(os.sep, "/")
    if not _song_covers.enqueue(rel):
        return jsonify({"error": "Not found"}), 404
    return jsonify({"queued": True, "path": rel, "status": _song_covers.status()})


# --- Deleting a song, every copy of it ------------------------------------------
# User, 2026-10-14: "Add a delete button on music-dl. It should identify all
# copies of the song (hardlinks) and delete all of them", behind a dialog that
# asks again. A song is one file hard-linked into every playlist that holds it, so deleting one name frees nothing and leaves the song in the
# other playlists. The catalogue groups the names by inode already; each is
# stat'ed again here, so the dialog lists what is on disk now, not what the last
# build saw. The delete itself goes through the trash like /api/media/delete
# (trash_resolved): every name lands in one batch and can be restored until the
# 30-day purge.

def _music_song_copies(root_id, rel):
    """(copies, nlink) for the song that has the name (root_id, rel). copies:
    [{root, root_name, path, full}] - every name the catalogue knows that is
    still this same file on disk; nlink: the file's link count, so the caller
    can tell links the library does not know about (outside the music folders,
    or made since the last build). Raises LookupError."""
    catalog, _building = music_catalog()
    if catalog is None:
        raise LookupError("The music library is still being built")
    song = None
    for s in catalog["songs"]:
        names = [(s["root"], s["path"])] + [tuple(n) for n in s.get("names", [])]
        if (root_id, rel) in names:
            song = s
            break
    if song is None:
        raise LookupError("No such song")
    full = resolve_media_path(root_id, rel)
    try:
        st0 = os.stat(full) if full else None
    except OSError:
        st0 = None
    if st0 is None:
        raise LookupError("The song's file is gone")
    roots = {r["id"]: r for r in get_all_roots()}
    copies, seen = [], set()
    for r, p in [(song["root"], song["path"])] + [tuple(n) for n in song.get("names", [])]:
        if (r, p) in seen:
            continue
        seen.add((r, p))
        f = resolve_media_path(r, p)
        try:
            st = os.stat(f) if f else None
        except OSError:
            st = None
        if st is None or (st.st_dev, st.st_ino) != (st0.st_dev, st0.st_ino):
            continue                  # renamed or replaced since the build: not this file any more
        copies.append({"root": r, "root_name": (roots.get(r) or {}).get("name") or r, "path": p, "full": f})
    return copies, st0.st_nlink


def _music_copies_answer(copies, nlink):
    return {"copies": [{k: c[k] for k in ("root", "root_name", "path")} for c in copies],
            "nlink": nlink, "unlisted": max(0, nlink - len(copies))}


@routes.route("/api/music/song/copies", methods=["POST"])
@require_admin
def music_song_copies():
    """Body {root, path}: every name of that song's file, for the delete
    dialog. Admin-only, like every delete."""
    data = request.get_json(silent=True) or {}
    root_id = (data.get("root") or DEFAULT_ROOT_ID).strip()
    rel = (data.get("path") or "").strip("/").replace("\\", "/")
    try:
        copies, nlink = _music_song_copies(root_id, rel)
    except LookupError as e:
        return jsonify({"error": str(e)}), 404
    return jsonify(_music_copies_answer(copies, nlink))


@routes.route("/api/music/song/delete", methods=["POST"])
@require_admin
def music_song_delete():
    """Body {root, path, copies: ["root:path", ...], allow_redownload}: moves
    every name of the song's file to the trash. `copies` is the list the dialog
    showed; if the file has other names by now the delete is refused (409) with
    the new list, so nothing is deleted that the user did not see. With
    allow_redownload the yt-dlp archive forgets the video and a playlist sync
    fetches it again; without, it stays recorded and does not come back."""
    data = request.get_json(silent=True) or {}
    user = get_authenticated_user()
    root_id = (data.get("root") or DEFAULT_ROOT_ID).strip()
    rel = (data.get("path") or "").strip("/").replace("\\", "/")
    shown = data.get("copies")
    if not isinstance(shown, list) or not shown:
        return jsonify({"error": "copies is required"}), 400
    try:
        copies, nlink = _music_song_copies(root_id, rel)
    except LookupError as e:
        return jsonify({"error": str(e)}), 404
    if sorted(str(c) for c in shown) != sorted("%s:%s" % (c["root"], c["path"]) for c in copies):
        return jsonify(dict(_music_copies_answer(copies, nlink),
                            error="The copies of this song changed since the dialog opened")), 409
    for c in copies:
        if not root_visible_to(user, c["root"]) or c["path"].split("/")[0] == TRASH_DIR_NAME:
            return jsonify({"error": "Forbidden: %s" % c["path"]}), 403
    mode = DELETE_RELEASE if data.get("allow_redownload") else DELETE_BAN
    batch, deleted, notes, failed = trash_resolved(
        [(c["root"], c["path"], c["full"]) for c in copies], mode, user)
    # Gone from the page at once: the catalogue is only rebuilt once the path
    # index has been walked again (a minute or more), and until then the song
    # would still be listed. A rebuild replaces the catalogue, and this with it,
    # so a restore from the trash shows the song again after the next build.
    with _music_lock:
        catalog = _music["catalog"]
        if catalog is not None:
            gone = set(catalog.get("deleted") or ())
            gone.update((d["root"], d["path"]) for d in deleted)
            catalog["deleted"] = gone
    threading.Thread(target=lambda: music_catalog(force=True), daemon=True).start()
    return jsonify({"batch": batch, "mode": mode, "deleted": [{"root": d["root"], "path": d["path"]} for d in deleted],
                    "failed": failed, "records": sorted(set(notes)), "unlisted": max(0, nlink - len(copies))})


@routes.route("/api/music/history", methods=["GET"])
def music_history():
    """The viewer's plays, newest first, in pages: what the history view
    lists. The library hands out only the newest few hundred plays (all the
    radios need), so everything older is read here - ?before=<time> asks for
    the page after the one the view already has."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    try:
        limit = min(500, max(1, int(request.args.get("limit") or 200)))
    except ValueError:
        limit = 200
    try:
        before = float(request.args.get("before") or 0) or None
    except ValueError:
        before = None
    return jsonify(music_listening_store().history(user["username"], before, limit))


@routes.route("/api/music/radio", methods=["GET"])
def music_radio_state():
    """One of the viewer's radios (?id=<kind>:<key>) with everything it
    played, to go on from where it stopped."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    radio = music_listening_store().radio(user["username"], request.args.get("id") or "")
    if radio is None:
        return jsonify({"error": "Not found"}), 404
    return jsonify(radio)


# The loudness a viewer may pick for the music page (LUFS). Below -30 every
# song is a whisper; above -5 nearly every file stops at its clipping ceiling.
MUSIC_TARGET_LUFS_MIN = -30.0
MUSIC_TARGET_LUFS_MAX = 0.0


@routes.route("/api/music/settings", methods=["PUT"])
def music_settings():
    """The viewer's player settings that follow them between devices, each
    optional: autoplay - go on with similar songs when what was started runs
    out; target_lufs - the loudness every file plays at (null: the library's
    own, music_loudness.choose_target)."""
    user = get_authenticated_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    if "autoplay" not in data and "target_lufs" not in data:
        return jsonify({"error": "nothing to set"}), 400
    if "autoplay" in data and not isinstance(data["autoplay"], bool):
        return jsonify({"error": "autoplay must be true or false"}), 400
    target = data.get("target_lufs")
    if target is not None and (isinstance(target, bool) or not isinstance(target, (int, float))
                               or not MUSIC_TARGET_LUFS_MIN <= target <= MUSIC_TARGET_LUFS_MAX):
        return jsonify({"error": f"target_lufs must be null or a number from {MUSIC_TARGET_LUFS_MIN:g} "
                                 f"to {MUSIC_TARGET_LUFS_MAX:g}"}), 400
    store = music_listening_store()
    out = {}
    if "autoplay" in data:
        store.set_autoplay(user["username"], data["autoplay"])
        out["autoplay"] = data["autoplay"]
    if "target_lufs" in data:
        store.set_target_lufs(user["username"], target)
        out["target_lufs"] = target
    return jsonify(out)


def _music_share_songs(share, token):
    """The songs of a music share, named as the music page names them: the
    catalogue is asked first (it knows that a visualiser channel is not the
    artist, and what the album is), the file's own tags only where a song has
    left the catalogue since the link was made."""
    catalog, _building = music_catalog()
    by_path = {}
    if catalog:
        for s in catalog["songs"]:
            for r, p in s.get("names", []) or [(s["root"], s["path"])]:
                by_path.setdefault((r, p), s)
    gains = ((catalog or {}).get("loudness") or {}).get("gains") or {}
    tags = music_tag_cache()
    out = []
    for item in share.get("items", []):
        root_id = share_root_of(item)
        rel = item["path"]
        full = resolve_media_path(root_id, rel)
        if not full or not os.path.isfile(full):
            continue
        song = by_path.get((root_id, rel))
        if song:
            title, artist = song["title"], song["artist"]
            album, duration, cover = song["album"], song["duration"], song["cover"]
        else:
            info = tags.get(full, os.stat(full))
            stem = os.path.splitext(os.path.basename(rel))[0]
            title = info.get("title") or stem
            artist = info.get("artist") or "Unknown artist"
            album, duration, cover = info.get("album"), info.get("duration") or 0, bool(info.get("cover"))
        q = "path=%s&root=%s" % (quote(rel, safe=""), quote(root_id, safe=""))
        out.append({
            # Shown as the music page shows it (no "Music Visualization", no emoji).
            "title": music_library.shown_title(title, artist), "artist": artist,
            "album": music_library.shown_title(album, artist) if album else "",
            "duration": round(duration or 0), "path": rel, "root": root_id,
            "url": "/api/public/share/%s/file?%s" % (token, q),
            "cover_url": ("/api/public/share/%s/music/cover?%s" % (token, q)) if cover else None,
            # dB to the common loudness, as the music page plays it.
            "gain": (gains.get(song["root"]) or {}).get(song["path"]) if song else None,
            # for the visualizer, which picks its scenes by genre
            "genre": (song.get("genre") or None) if song else None,
        })
    return out


def music_loudness_public():
    """The common loudness and an unmeasured file's gain, for a page that
    plays songs: what goes with each song's "gain"."""
    catalog, _building = music_catalog()
    loud = (catalog or {}).get("loudness") or {}
    return {"target": loud.get("target"), "unknown": loud.get("unknown", 0.0)}


@routes.route("/api/public/share/<token>/music", methods=["GET"])
def public_share_music(token):
    """What the music viewer needs: the songs, in the order they were shared."""
    share = find_share(token)
    if not share:
        stale = find_share_including_expired(token)
        if stale and share_expired(stale):
            return jsonify({"error": "expired"}), 410
        return jsonify({"error": "Not found"}), 404
    if share.get("view") != "music":
        return jsonify({"error": "Not a music link"}), 404
    music = share.get("music") or {}
    return jsonify({
        "title": share_label(share), "subtitle": music.get("subtitle") or "",
        "kind": music.get("kind") or "songs", "created_at": share.get("created_at"),
        "expires_at": share.get("expires_at"), "songs": _music_share_songs(share, token),
        "loudness": music_loudness_public(),
    })


@routes.route("/api/public/share/<token>/music/cover", methods=["GET"])
def public_share_music_cover(token):
    """One song's cover art. Gated by the same rule as every other public
    file route: the path must be one this share actually holds."""
    share = find_share(token)
    if not share or share.get("view") != "music":
        return jsonify({"error": "Not found"}), 404
    root_id = (request.args.get("root") or DEFAULT_ROOT_ID).strip()
    rel = (request.args.get("path") or "").strip("/").replace("\\", "/")
    if not path_allowed_by_share(share, rel, root_id):
        return jsonify({"error": "Forbidden"}), 403
    return _music_cover_response(root_id, rel, request.args.get("s"))


# What a link preview says about a music link: the share page's own header in
# one line (user, 2026-09-23: "A music share should expose a preview to
# discord") - "Playlist · Owner · 42 songs · 2 hr 13 min", "Song · Artist ·
# 3:41" - where it had said "Media Library" and "1 item". The picture stays
# /cover: a cover chosen in Settings > Shares wins there, else the first song's.
MUSIC_SHARE_KINDS = {"playlist": "Playlist", "album": "Album", "artist": "Artist",
                     "style": "Style", "song": "Song"}
MUSIC_OG_TYPES = {"song": "music.song", "album": "music.album", "playlist": "music.playlist"}


def music_share_preview(share, token):
    """(description, og:type) of a music link, from the songs it still holds."""
    music = share.get("music") or {}
    kind = music.get("kind") or "songs"
    subtitle = (music.get("subtitle") or "").strip()
    songs = _music_share_songs(share, token)
    total = sum(s["duration"] for s in songs)
    parts = [MUSIC_SHARE_KINDS.get(kind, "")]
    if kind == "song":
        parts.append(subtitle or (songs[0]["artist"] if songs else ""))
        if total:
            h, m, s = total // 3600, total // 60 % 60, total % 60
            parts.append(f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}")
    else:
        parts.append(subtitle)
        parts.append(f"{len(songs):,} song{'' if len(songs) == 1 else 's'}")
        minutes = round(total / 60)
        if minutes:
            parts.append(f"{minutes} min" if minutes < 60 else f"{minutes // 60} hr {minutes % 60} min")
    return " · ".join(p for p in parts if p), MUSIC_OG_TYPES.get(kind, "website")


@routes.route("/merges.html", methods=["GET"])
def merges_page():
    """Song merge proposals to decide on: a page of the module that only an admin gets (root_pages are for everybody)."""
    user = get_authenticated_user()
    if not user:
        return login_redirect_for(request.url)
    if not is_admin(user):
        return redirect("/media.html")
    return send_file(MERGES_PAGE)


def _restart_probe():
    """What a safe restart waits for."""
    out = ["genre map build"] if genre_map_building() else []
    if _song_merge["running"]:
        out.append("song merge")
    if _video_offsets_lock.locked():
        out.append("video offsets")
    return out


def _leaves():
    return ("Your playlists, what was listened to, loudness and tempo of the songs and the merge decisions stay on the "
            "server and are used again when the module comes back. The songs stay in the library.")


def register(core):
    global BASE_DIR, HOLD, MERGES_PAGE, MUSIC_ORIGINALS_DIR, _song_covers
    core.bind(globals(), NAMES)
    BASE_DIR, HOLD = core.base_dir, core.hold_while_draining
    for name in PLACES:
        globals()[name] = os.path.join(BASE_DIR, globals()[name])
    MUSIC_ORIGINALS_DIR = MUSIC_ORIGINALS_DIR or os.path.join(
        os.path.dirname(os.path.abspath(BASE_DIR).rstrip("/")), "atrihord-music-originals")
    MERGES_PAGE = core.web_path("merges.html")
    _song_covers = song_covers.SongCovers(
        BASE_DIR, os.path.join(DOWNLOADS_DIR, "youtube_music"),
        song_covers_settings, downloads_busy,
        log=lambda text: print(text, flush=True), forget_cover=music_forget_cover)
    site = core.blueprint()
    routes.attach(site)
    # Beat Saber levels made from songs: one level per song or a pack of up to 30, built in a child process at nice 15
    # and cached per song file version.
    beatsaber_levels.register(site, get_authenticated_user, _beatsaber_resolve, os.path.join(BASE_DIR, "cache", "beatsaber"))
    companion.register(core)
    core.site_addresses({"id": "music", "title": "Music"}, after="downloads")
    core.settings("music", SITE_FIELDS, defaults={"song_merge": {"enabled": True}})
    core.settings({"id": "song_covers", "title": "Song covers"}, SONG_COVER_FIELDS,
                  defaults={"song_covers": dict(song_covers.DEFAULTS)}, after="video_trim")
    core.provide("music.catalog", music_catalog)
    core.provide("music.catalog_now", lambda: _music["catalog"])
    core.provide("music.sources", music_sources)
    core.provide("music.cover_response", _music_cover_response)
    core.provide("music.share_preview", music_share_preview)
    core.provide("music.leaves", _leaves)
    core.restart_probe("music", _restart_probe)
    core.on_start(_song_covers.start)
