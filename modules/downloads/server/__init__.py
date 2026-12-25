"""Downloads: the queue, one worker per site, yt-dlp / gallery-dl / PixivUtil2, YouTube Music playlists as songs,
rate limits, cookie files, and the updates of the two tools. Routes: /api/download, /api/tasks, /api/task/*,
/api/pipes, /api/pipe/*, /api/downloads/*, /api/music/sync and /api/music/task/*.

What happens to a file once it is here (the recent list, the caches, joining, one copy, trimming) is the server's:
library_intake() in server.py.

What the server and other modules get of it (core.provide; without this module they get nothing and go without):
    downloads.queue(url)                 queues a link: (task id, site). ValueError: the link is refused.
                                         RuntimeError: the queue has not been read yet, try again later
    downloads.tasks(category=None)       copies of the tasks (id, url, category, status, started_at, completed_at),
                                         or None until the queue has been read: "cannot say", not "no tasks"
    downloads.busy()                     True while one runs or waits
    downloads.items_last_minutes(n)      files that arrived in the last n minutes
    downloads.stats()                    the queue, the sites and the YouTube sign-in, for the settings page

Moved out of server.py as it was (SERVER_MODULES_PLAN.md): the names of server.py it uses are NAMES below, bound by
register(); its routes are collected in `routes` and put on the module's blueprint there. Its files stay next to
server.py under their old names: tasks.json, pipeline_usage.json, tool_success.json, tool_updates.json,
youtube_download_events.json and cookies_<site>.txt. The defaults of its settings stay in server.py's DEFAULT_CONFIG,
because youtube_rate_limit_guard.py reads config.json itself, and the server writes those into it at every start.
"""
import json
import os
import queue
import re
import secrets
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
from collections import deque
from datetime import date, timedelta

from flask import jsonify, request

import module_host
import music_names
import youtube_music_extractor as music_store

from . import tool_updater
from .settings import PIPES_FIELD, pause_fields

# What this file uses of server.py (the exports where MODULES is made).
NAMES = ("ALL_CATEGORIES", "BASE_DIR", "CONFIG", "DEFAULT_ROOT_ID", "DOWNLOADS_DIR", "SHUTTING_DOWN", "get_sso_user",
         "library_intake", "require_admin", "sanitize_folder_name")
require_admin = module_host.late_decorator(globals(), "require_admin")
routes = module_host.Routes()

HERE = os.path.dirname(os.path.abspath(__file__))
HOLD = None                     # core.hold_while_draining; these are set by register()
FEATURE = None                  # core.get: what other modules offer
USAGE_FILE = None
TASKS_STATE_FILE = None
TOOL_SUCCESS_FILE = None
TOOL_UPDATER = None
_tool_success = {}
pipelines = {}                  # site -> queue.Queue of task ids; one of each for every site, from register()
pipeline_stats = {}
_queue = {"loaded": False}      # True once the queue of the last run has been read (load_queue)


class QueueNotLoaded(RuntimeError):
    """The queue of the last run has not been read (yet), so nothing can be added to it."""


# Limits & Cleanup Settings
MAX_LOG_LINES = 500
MAX_COMPLETED_AGE_SECONDS = 10 * 60
MAX_COMPLETED_TASKS = 25

# Failed downloads are kept far longer than finished ones (user, 2026-11-29):
# with the 10 minutes above, a Twitter outage failed ~14 downloads during one
# afternoon and the Failed tab only ever showed the last two - the rest were
# gone before anyone saw them, so nobody knew what to run again.
FAILED_TASK_KEEP_SECONDS = 7 * 24 * 3600
FAILED_TASK_MAX = 200
USAGE_RETENTION_DAYS = 7

# In-memory tracking for active and historic downloads
active_tasks = {}
task_lock = threading.Lock()
usage_lock = threading.Lock()
running_processes = {}

# Global (all-pipeline) item-download timestamps, used for the "items in the
# last N minutes" system stat. Mutated/read only while holding task_lock,
# since it's appended to from the same code path as pipeline_stats.
item_download_events = deque()

# gallery_dl's own wording when it sleeps off a rate limit, e.g.
# "[twitter][info] Waiting for 14 minutes until 11:06:18 (rate limit)".
RATE_LIMIT_WAIT_RE = re.compile(r"\(rate limit\)", re.IGNORECASE)

# Across a restart: the time that line names, and the position gallery-dl prints when it is interrupted.
RATE_LIMIT_UNTIL_RE = re.compile(r"until (\d{1,2}):(\d{2}):(\d{2}) \(rate limit\)", re.IGNORECASE)
GALLERY_CURSOR_RE = re.compile(r"Use '-o (cursor=[^']+)' to continue")


def rate_limit_reset_time(line, now):
    """When the wait named in `line` ends (epoch seconds), or None. gallery-dl prints a local time of day."""
    match = RATE_LIMIT_UNTIL_RE.search(line)
    if not match:
        return None
    day = time.localtime(now)
    until = time.mktime((day.tm_year, day.tm_mon, day.tm_mday, int(match.group(1)), int(match.group(2)),
                         int(match.group(3)), 0, 0, -1))
    return until + 86400 if until < now - 3600 else until       # "until 00:05" said before midnight


class RateLimitStallDetector:
    """Watches a downloader's output for a rate limit it won't recover from.

    gallery_dl answers a rate limit by sleeping until the reset and then
    retrying, which is the right thing while the run is still producing
    files. Twitter can instead settle into a loop where every retry is
    limited again straight away; left alone that repeats indefinitely
    (observed: 9 hours, 36 waits, not one file) while holding the
    category's pipeline slot the whole time.

    Waiting is therefore only treated as a stall when two waits in a row
    have nothing downloaded between them - a run that is still making
    progress keeps waiting as long as it needs to."""

    def __init__(self, dest_path):
        self.dest_path = dest_path
        self.files_downloaded = 0
        self._files_at_last_wait = None

    def observe(self, line):
        """Feeds one output line in. Returns True once the run is stalled."""
        # gallery_dl prints each file's destination path as it saves it;
        # a file it already has is the same line prefixed with "# ".
        #
        # A skipped file counts as progress too. It means the run is walking
        # forward through the timeline, which is the thing this detector
        # exists to distinguish from going nowhere - and it is ALL a resumed
        # run does at first, because everything fetched before the restart is
        # already on disk. Counting only new files killed exactly the
        # downloads a restart had just brought back: two rate-limit waits
        # during that skip phase and the run was declared stalled, having in
        # fact been making perfectly good progress.
        if self.dest_path and (line.startswith(self.dest_path)
                               or line.startswith("# " + self.dest_path)):
            self.files_downloaded += 1
            return False

        if not RATE_LIMIT_WAIT_RE.search(line):
            return False

        stalled = self._files_at_last_wait == self.files_downloaded
        self._files_at_last_wait = self.files_downloaded
        return stalled


def mark_task_started(task):
    """Records the first Running transition. Must be called while holding
    task_lock. Uses an explicit None-check (not dict.setdefault) since the
    task dict already has a "started_at": None key from creation - setdefault
    only fires when a key is *missing*, not when it's present-but-None."""
    if task.get("started_at") is None:
        task["started_at"] = time.time()


def flatten_youtube_entry_dicts(entries):
    """Recursively flattens yt-dlp's --flat-playlist entry tree (a channel
    URL nests as channel -> tabs (Videos/Shorts/...) -> videos) down to a
    flat list of the video entry dicts, in encounter order."""
    result = []
    for e in entries or []:
        if not e:
            continue
        if e.get("entries") is not None:
            result.extend(flatten_youtube_entry_dicts(e.get("entries")))
        elif e.get("id"):
            result.append(e)
    return result


def flatten_youtube_entries(entries):
    """Same traversal as flatten_youtube_entry_dicts, but just the IDs."""
    return [e["id"] for e in flatten_youtube_entry_dicts(entries)]


# yt-dlp's per-format intermediates: "<title> [<id>].f251.webm". Present only
# between download and merge, and only ever one stream.
_YTDLP_FORMAT_PART = re.compile(r"\.f\d+\.[A-Za-z0-9]+$")

# What a finished YouTube download can actually be. Used to keep a sidecar
# (.info.json, .description) from outranking the media just by being bigger.
_DOWNLOADED_MEDIA_EXTS = {
    ".webm", ".mkv", ".mp4", ".m4v", ".mov", ".avi", ".flv",
    ".m4a", ".mp3", ".opus", ".ogg", ".flac", ".wav", ".mka",
}


def find_downloaded_media_file(target_dir, video_id, listing=None):
    """Locates the media file yt-dlp just produced for a given video ID
    (naming template is "%(title)s [%(id)s].%(ext)s"), skipping temp files.

    Pass `listing` (a pre-read os.listdir of target_dir) when resolving many
    tracks from one folder, so a 200-track playlist doesn't re-read the same
    directory 200 times off a spinning disk."""
    if not video_id or (listing is None and not os.path.isdir(target_dir)):
        return None
    if listing is None:
        listing = os.listdir(target_dir)
    marker = f"[{video_id}]"
    candidates = [
        f for f in listing
        if marker in f and not f.endswith((".part", ".ytdl"))
        # "<title> [<id>].f251.webm" is one half of a download yt-dlp is
        # about to merge, not the download. It carries the same marker, it
        # is deleted the moment the merge finishes, and it holds only one
        # stream - so matching it means either racing the merger to a file
        # that is about to vanish, or extracting audio from a video-only
        # track. Both were observed while a playlist was still running.
        and not _YTDLP_FORMAT_PART.search(f)
    ]
    if not candidates:
        return None
    # Sorting by size alone hands the win to any sidecar bigger than the
    # media, and an .info.json easily is. Prefer things that are actually
    # playable; fall back to the old rule only if nothing looks like media.
    media = [f for f in candidates
             if os.path.splitext(f)[1].lower() in _DOWNLOADED_MEDIA_EXTS]
    candidates = media or candidates

    # Prefer the largest match in case of leftover thumbnail/info sidecars.
    # A file can still disappear between listing and stat while a download is
    # in flight, so a vanished candidate sorts last rather than raising.
    def _size(name):
        try:
            return os.path.getsize(os.path.join(target_dir, name))
        except OSError:
            return -1

    candidates.sort(key=_size, reverse=True)
    if _size(candidates[0]) < 0:
        return None
    return os.path.join(target_dir, candidates[0])


def clean_artist_name(name):
    """YouTube Music auto-generates "<Artist> - Topic" channels for
    non-official uploads - strip that suffix, nobody wants it in their
    folder name or artist tag."""
    name = name or "Unknown Artist"
    return re.sub(r'\s*-\s*Topic$', '', name, flags=re.IGNORECASE).strip() or name


def _music_extraction_cmd(track, target_dir, listing=None, keep_video=False):
    """Builds the extractor argv for one track, or None if its downloaded
    video isn't sitting in target_dir.

    A missing video is also how an already-converted track is recognised:
    the extractor deletes the source once the tagged audio is safely
    written, so "no video here" means either "not downloaded" or "already
    done" - both of which mean there is nothing to do."""
    video_path = find_downloaded_media_file(target_dir, track["id"], listing=listing)
    if not video_path:
        return None, None

    artist = clean_artist_name(track.get("artist"))
    # The song itself lives under its artist, once, however many playlists
    # hold it (user, 2026-09-20). A playlist still stays together under
    # <Owner>/<Playlist>/ - as a folder of hard links to those files, so it
    # reads and plays exactly as before while the audio is stored once.
    output_dir = os.path.join(DOWNLOADS_DIR, "youtube_music", sanitize_folder_name(artist))

    extractor_script = os.path.join(BASE_DIR, "youtube_music_extractor.py")
    cmd = [
        sys.executable, "-u", extractor_script, video_path, output_dir,
        track.get("title") or "Unknown Title", artist, track["id"] or ""
    ]
    if track.get("thumbnail"):
        cmd.append(track["thumbnail"])
    link_dir = playlist_dir_for(track)
    if link_dir:
        cmd += ["--link", link_dir]
    if keep_video:
        cmd.append("--keep-video")
    return cmd, output_dir


def playlist_dir_for(track):
    """<Owner>/<Playlist>/ for a track that came from one, else None: a single
    video has no playlist folder, only its artist folder."""
    if not track.get("album"):
        return None
    folder_owner = clean_artist_name(track.get("folder_owner") or track.get("artist"))
    return os.path.join(DOWNLOADS_DIR, "youtube_music", sanitize_folder_name(folder_owner),
                        sanitize_folder_name(track["album"]))


def link_stored_songs(tracks):
    """Puts the songs a playlist holds that are ALREADY stored into its folder,
    as hard links. Nothing is downloaded and nothing is stored twice.

    This is what a playlist sharing songs with an earlier one needs: yt-dlp's
    archive knows the video and skips it, so before this the second playlist
    simply had a hole where that song should be."""
    index = music_store.read_songs_index(DOWNLOADS_DIR)
    if not index:
        return 0
    linked = 0
    for track in tracks:
        link_dir = playlist_dir_for(track)
        rel = index.get(track.get("id") or "")
        if not link_dir or not rel:
            continue
        song = os.path.join(DOWNLOADS_DIR, rel)
        if not os.path.isfile(song):
            continue                      # the index remembers a file since gone
        try:
            _name, created = music_store.link_into(song, link_dir, track.get("id") or "")
            linked += 1 if created else 0
        except Exception as exc:
            print(f"[Warning] could not link {rel} into {link_dir}: {exc}")
    return linked


def _run_music_extractions(tracks, target_dir, keep_video=False):
    """Runs the extractor for each track one at a time. Sequential on
    purpose: a 90-track playlist would otherwise fork 90 concurrent
    ffmpeg + thumbnail-download processes and bury the machine. Still fully
    decoupled from the pipeline - this runs on its own thread and the
    download worker never waits on it."""
    log_path = os.path.join(BASE_DIR, "youtube_music_extractor.log")
    try:
        listing = os.listdir(target_dir)
    except OSError:
        return
    for track in tracks:
        cmd, output_dir = _music_extraction_cmd(track, target_dir, listing=listing, keep_video=keep_video)
        if not cmd:
            # Not an error worth shouting about: on a resume or a re-run this
            # is simply every track that was already converted.
            continue
        try:
            with open(log_path, "a", encoding="utf-8") as log_file:
                log_file.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} | {track.get('title')} ({track['id']}) ---\n")
                log_file.flush()
                subprocess.run(cmd, stdout=log_file, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
        except Exception as e:
            print(f"[Warning] youtube_music extractor failed for {track['id']}: {str(e)}")


def merge_download_archive(run_archive, shared_archive):
    """Adds a dual run's own archive to the shared one (lines not already
    there) and removes it: a later plain download then skips these videos
    like any other it has fetched."""
    try:
        with open(run_archive, encoding="utf-8") as fh:
            new = [line.strip() for line in fh if line.strip()]
    except OSError:
        return
    try:
        with open(shared_archive, encoding="utf-8") as fh:
            have = {line.strip() for line in fh}
    except OSError:
        have = set()
    add = [line for line in dict.fromkeys(new) if line not in have]
    try:
        if add:
            with open(shared_archive, "a", encoding="utf-8") as fh:
                fh.write("".join(line + "\n" for line in add))
        os.remove(run_archive)
    except OSError as exc:
        print(f"[Warning] yt-dual: archive {run_archive} not merged: {exc}", flush=True)


def dual_complete_ids():
    """The video ids that have BOTH halves of a "yt-dual/" download already: a
    song in the song store and a video - one this pipeline kept under
    music_videos/, or any copy the music catalogue matched to the song
    (downloaded as a video before, the 4K120 copies...). An id missing
    either half is fetched again, past the shared download archive."""
    songs = {vid for vid, rel in music_store.read_songs_index(DOWNLOADS_DIR).items()
             if os.path.isfile(os.path.join(DOWNLOADS_DIR, rel))}
    videos = set()
    kept = os.path.join(DOWNLOADS_DIR, music_store.MUSIC_VIDEOS_NAME)
    for _dirpath, _dirs, files in os.walk(kept):
        for name in files:
            m = music_names.NAME_ID_RE.search(os.path.splitext(name)[0])
            if m and music_names.is_video(name):
                videos.add(m.group(1))
    # Without the music module only the videos kept here are known: one that lies elsewhere is fetched again.
    build = FEATURE("music.catalog")
    catalog, _building = build() if build is not None else (None, False)
    for s in (catalog or {}).get("songs", []):
        if s.get("video") and s.get("video_id"):
            videos.add(s["video_id"])
    return songs & videos


def maybe_spawn_youtube_music_extraction(url, info_data, target_dir, downloaded_ids=None, keep_video=False):
    """Turns just-downloaded YouTube Music video(s) into tagged,
    Jellyfin-friendly audio files under a separate youtube_music/ tree -
    decoupled from the main pipeline entirely (no queueing, no rate
    limiting, and server.py never waits on it).

    Runs after the downloader exits whether or not it exited cleanly: a
    cancelled or rate-limited playlist still leaves fully downloaded videos
    on disk, and those are exactly as convertible as the ones from a run
    that finished. Nothing here re-downloads anything.

    downloaded_ids is unused now (kept for callers): every playlist entry is
    considered, and the ones already converted cost a dict lookup because
    their source video is gone.

    keep_video: a "yt-dual/" download, from either kind of YouTube link - the
    extractor keeps each video (music_videos/) instead of deleting it."""
    if "music.youtube.com" not in url.lower() and not keep_video:
        return

    entries = flatten_youtube_entry_dicts(info_data.get("entries"))
    if not entries:
        tracks = [{
            "id": info_data.get("id"),
            "title": info_data.get("title"),
            "artist": info_data.get("uploader") or info_data.get("channel"),
            "thumbnail": info_data.get("thumbnail") or "",
            "album": None,
        }]
    else:
        # Per-track metadata (title/artist/thumbnail) comes from the flat
        # playlist entries, but the playlist is kept together on disk under
        # the owner's name - the same <Owner>/<Playlist>/ shape the videos
        # were downloaded into.
        #
        # Every entry is offered, not just the ones fetched this run. The
        # run that downloads a track and the run that converts it are no
        # longer required to be the same one - which is what was broken:
        # a cancelled run downloaded 51 videos and converted none, and no
        # later run would ever look at them again, because the archive
        # filter had already removed them from this run's id list.
        album = info_data.get("title") or info_data.get("playlist_title")
        owner = (info_data.get("uploader") or info_data.get("channel")
                 or info_data.get("uploader_id") or "Unknown_Channel")
        tracks = [{
            "id": entry.get("id"),
            "title": entry.get("title"),
            "artist": entry.get("uploader") or entry.get("channel"),
            "folder_owner": owner,
            "thumbnail": entry.get("thumbnail") or "",
            "album": album,
        } for entry in entries]

    if not tracks:
        return
    if entries:
        record_music_source(url, tracks)

    def work():
        # First the songs this run fetched, then the ones a previous run
        # already stored: a playlist ends up holding all of its songs either
        # way, each of them a name for one stored file.
        _run_music_extractions(tracks, target_dir, keep_video)
        linked = link_stored_songs(tracks)
        if linked:
            print(f"[youtube-music] linked {linked} song(s) already stored into their playlist")

    threading.Thread(target=work, daemon=True, name="music-extract").start()


def twitter_canonical_url(url):
    """A post link from a Twitter mirror (fxtwitter.com, vxtwitter.com,
    fixupx.com, faggotx.com, ... - anything that classify_url took for
    Twitter) pointed back at x.com: gallery-dl only knows the real hosts and
    rejects the rest as "Unsupported URL"."""
    m = re.match(r"(?i)^https?://(?:[\w-]+\.)*([\w-]+\.\w+)(/[^/?#]+/status/\d+)", url.strip())
    if not m or m.group(1).lower() in ("x.com", "twitter.com"):
        return url
    return "https://x.com" + m.group(2)


def classify_url(url):
    url_lower = url.lower()
    if any(k in url_lower for k in ["youtube.com", "youtu.be"]):
        return "youtube"
    # Ahead of twitter: "x.com" is also the end of a profile like instagram.com/max.com.
    elif "instagram.com" in url_lower or "instagr.am" in url_lower:
        return "instagram"
    elif any(k in url_lower for k in ["twitter.com", "x.com"]) or url.startswith("@"):
        return "twitter"
    elif "pixiv" in url_lower:
        return "pixiv"
    elif "danbooru" in url_lower:
        return "danbooru"
    elif "civitai.com" in url_lower:
        return "civitai"
    elif "patreon.com" in url_lower:
        return "patreon"
    elif "bsky.app" in url_lower or "bluesky" in url_lower:
        return "bluesky"
    elif "deviantart.com" in url_lower:
        return "deviantart"
    elif "discord.com" in url_lower or "discordapp.com" in url_lower:
        return "discord"
    elif "bilibili.com" in url_lower or "b23.tv" in url_lower:
        return "bilibili"
    return "unknown"


# Bilibili links gallery-dl handles: the pictures of an article / opus post, a
# user's article list and their favourited opus posts. Everything else on
# bilibili.com (videos, a user's videos, collections, favourites, bangumi)
# is yt-dlp's.
BILIBILI_GALLERY_RE = re.compile(r"/opus/|/read/cv|space\.bilibili\.com/\d+/article|fid=opus", re.I)


def resolve_bilibili_short_link(url):
    """b23.tv is Bilibili's link shortener and has no extractor of its own in
    yt-dlp; the page it redirects to does. Returns the link unchanged when the
    redirect cannot be followed."""
    link = url if re.match(r"^[a-z]+://", url, re.I) else "https://" + url
    try:
        parsed = urllib.parse.urlsplit(link)
    except ValueError:
        return url
    # Hostname must BE the shortener: a substring test let any address that merely contained "b23.tv"
    # make the server fetch it (internal hosts included).
    if parsed.scheme not in ("http", "https") or (parsed.hostname or "").lower() != "b23.tv":
        return url
    try:
        req = urllib.request.Request(link, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.geturl() or url
    except Exception:
        return url


def parse_progress_metrics(category, clean_line):
    stats = pipeline_stats[category]
    speed_match = re.search(r'(\d+(?:\.\d+)?)\s*([KMGT]?i?B)/s', clean_line, re.IGNORECASE)
    if speed_match:
        val, unit = float(speed_match.group(1)), speed_match.group(2).upper()
        mult = 1.0
        if "K" in unit: mult = 1/1024
        elif "G" in unit: mult = 1024
        stats["rate_mbps"] = val * mult

    if any(k in clean_line.lower() for k in ["[download] destination:", "downloading item", "writing"]):
        stats["items_downloaded"] += 1
        item_download_events.append(time.time())


# yt-dlp's refusals of a single video, as it prints them: "ERROR: [youtube] <id>:
# <why>". A channel or playlist run carries on past each one and exits 1 at the
# end, which on its own made every run with one age-restricted video read
# "Failed" - and said nothing about why.
YOUTUBE_ERROR_LINE = re.compile(r"^ERROR: (?:\[[^\]]+\] )?(?:[A-Za-z0-9_-]{11}: )?(.*)")
YOUTUBE_SKIP_REASONS = (
    ("age_restricted", re.compile(r"confirm your age|inappropriate for some users", re.I)),
    ("members_only", re.compile(r"members.only|join this channel|channel.s members", re.I)),
    ("private", re.compile(r"private video|video is private", re.I)),
    ("geo_blocked", re.compile(r"available in your country", re.I)),
    ("not_released", re.compile(r"premieres in|live event will begin", re.I)),
    ("unavailable", re.compile(r"video unavailable|this video is (?:no longer|not) available|"
                               r"has been removed|been terminated|copyright", re.I)),
)
YOUTUBE_SKIP_LABELS = {"age_restricted": "age-restricted", "members_only": "members-only",
                       "private": "private", "geo_blocked": "blocked in this country",
                       "not_released": "not released yet", "unavailable": "unavailable",
                       "error": "other error"}


def youtube_skip_reason(line):
    """Why yt-dlp gave up, from one output line: a key of YOUTUBE_SKIP_LABELS -
    "error" for any other ERROR (a bot check, HTTP 403, a missing format) - or
    None when the line is not an error at all."""
    m = YOUTUBE_ERROR_LINE.match(line)
    if not m:
        return None
    for key, pattern in YOUTUBE_SKIP_REASONS:
        if pattern.search(m.group(1)):
            return key
    return "error"


def youtube_skip_summary(skips, cookies_signed_out=False):
    """ "11 videos skipped: 9 age-restricted, 2 other errors", or "". """
    total = sum(skips.values())
    if not total:
        return ""
    parts = [f"{n} {YOUTUBE_SKIP_LABELS.get(key, key)}{'s' if key == 'error' and n != 1 else ''}"
             for key, n in sorted(skips.items(), key=lambda kv: (-kv[1], kv[0]))]
    text = f"{total} video{'' if total == 1 else 's'} skipped: {', '.join(parts)}"
    if cookies_signed_out and (skips.get("age_restricted") or skips.get("members_only")):
        text += " (YouTube cookies are signed out)"
    return text


def download_outcome(category, returncode, skips, cookies_signed_out=False):
    """(status, progress) for a finished downloader. yt-dlp exits 1 when any
    video failed; when every failure was a known refusal of one video, the run
    did all it could and is Completed, with the skips named. Anything
    unexplained still fails."""
    summary = youtube_skip_summary(skips, cookies_signed_out)
    tail = f" - {summary}" if summary else ""
    if returncode == 0 or (category == "youtube" and returncode == 1
                           and skips and not skips.get("error")):
        return "Completed", "100% Finished" + tail
    return "Failed", f"Exited code {returncode}" + tail


# Tool health for the dashboard's warning: the newest finished task per tool
# decides. Finished downloads leave the task list after minutes while failed
# ones stay for days, so the time of each tool's last success is kept apart
# (tool_success.json); without it, old failures with successes in between read
# as failures in a row. A tool is "failing" when that newest
# run failed AND either the last TOOL_FAIL_STREAK runs all failed or the error
# is one that means the tool itself is broken (every download would hit it).
# It clears by itself as soon as one run of that tool completes.
TOOL_FAIL_STREAK = 2
TOOL_BROKEN_RE = re.compile(
    r"requested format is not available|n.?challenge|\bejs\b|jsc?\b.*(?:solver|runtime)|"
    r"traceback|modulenotfounderror|importerror|no module named|"
    r"unable to extract|unsupported url: *$|executable.*not found", re.I)
TOOL_ERROR_LINE_RE = re.compile(r"^ERROR:|\[error\]|^Traceback|Error\b|Exception\b", re.I)

# The site answered and there is nothing to download: says nothing about the tool.
TOOL_NO_CONTENT_RE = re.compile(r"No images for Member Id", re.I)


def tool_for_category(category):
    if category in ("youtube", "bilibili"):
        return "yt-dlp"
    return "PixivUtil2" if category == "pixiv" else "gallery-dl"


def _task_error_text(task):
    """The last error-looking line of a task's log, else its progress text."""
    logs = list(task.get("logs") or [])
    for line in reversed(logs):
        if TOOL_ERROR_LINE_RE.search(line):
            return line.strip()[:300]
    return str(task.get("progress") or "")[:300]


def newest_tool_successes(tasks, known=None):
    """{tool: time of its newest completed run}, starting from `known`."""
    out = dict(known or {})
    for t in tasks:
        if t.get("status") == "Completed":
            tool = tool_for_category(t.get("category"))
            out[tool] = max(out.get(tool, 0), get_completion_time(t))
    return out


def tool_health(tasks, last_success=None):
    """{tool: {failing, error, task_id, url, since, failures}} for tools whose
    recent runs fail. `tasks` is any iterable of task dicts; a tool with no
    finished run, or whose newest run succeeded, is not listed. Runs the user
    stopped, rate-limit stalls and pages without content (the site's doing, not
    the tool's) are not runs of the tool and are ignored. `last_success`
    ({tool: time}) covers completed runs that already left the list."""
    last_success = last_success or {}
    by_tool = {}
    for t in tasks:
        status = t.get("status")
        if status not in ("Completed", "Failed"):
            continue
        if status == "Failed" and str(t.get("progress") or "").startswith("Rate limited"):
            continue
        if status == "Failed" and TOOL_NO_CONTENT_RE.search(_task_error_text(t)):
            continue
        tool = tool_for_category(t.get("category"))
        if status == "Failed" and get_completion_time(t) <= last_success.get(tool, 0):
            continue
        by_tool.setdefault(tool, []).append(t)
    out = {}
    for tool, runs in by_tool.items():
        runs.sort(key=get_completion_time, reverse=True)
        if runs[0].get("status") != "Failed":
            continue
        streak = 0
        for r in runs:
            if r.get("status") != "Failed":
                break
            streak += 1
        error = _task_error_text(runs[0])
        if streak >= TOOL_FAIL_STREAK or TOOL_BROKEN_RE.search(error):
            out[tool] = {"failing": True, "error": error, "task_id": runs[0].get("id"),
                         "url": runs[0].get("url"), "since": get_completion_time(runs[0]),
                         "failures": streak}
    return out


YOUTUBE_AUTH_COOKIES = {"SAPISID","__Secure-1PAPISID", "__Secure-3PAPISID"}


def youtube_cookie_status(path=None):
    """Whether yt-dlp will treat the YouTube cookie file as signed in, by its own
    rule (extractor/youtube/_base.py, _has_auth_cookies): LOGIN_INFO plus one of
    SAPISID / __Secure-1PAPISID / __Secure-3PAPISID. YouTube clears LOGIN_INFO
    when it ends an exported session and leaves the rest, and yt-dlp then runs
    signed out without a warning. Reads cookie names and expiry, never values."""
    path = path or os.path.join(BASE_DIR, "cookies_youtube.txt")
    out = {"present": False, "signed_in": False, "has_login_info": False,
           "cookies": 0, "modified_at": None, "path": path}
    names, now = set(), time.time()
    try:
        modified = os.stat(path).st_mtime
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("#HttpOnly_"):
                    line = line[len("#HttpOnly_"):]
                elif line.startswith("#"):
                    continue
                fields = line.rstrip("\r\n").split("\t")
                if len(fields) < 7 or not fields[0].lstrip(".").endswith("youtube.com"):
                    continue
                try:
                    expires = int(float(fields[4] or 0))
                except ValueError:
                    expires = 0
                if not expires or expires >= now:
                    names.add(fields[5])
    except OSError:
        return out
    out.update(present=True, modified_at=modified, cookies=len(names),
               has_login_info="LOGIN_INFO" in names,
               signed_in="LOGIN_INFO" in names and bool(names & YOUTUBE_AUTH_COOKIES))
    return out


def execute_download_task(task_id, url, category):
    dest_path = os.path.join(DOWNLOADS_DIR, category)
    # Overridden below for categories (youtube, civitai) where the exact
    # download folder is computed up front. Everything else (gallery_dl,
    # PixivUtil2) picks its own subfolder at runtime via its own naming
    # template, so the category root is the best we can point the media
    # browser at.
    target_dir = dest_path
    cookies_youtube_path = os.path.join(BASE_DIR, "cookies_youtube.txt")
    cookies_twitter_path = os.path.join(BASE_DIR, "cookies_twitter.txt")
    cookies_patreon_path = os.path.join(BASE_DIR, "cookies_patreon.txt")
    cookies_deviantart_path = os.path.join(BASE_DIR, "cookies_deviantart.txt")
    # A signed-in session gets 1080p; 4K, 1080p high-bitrate/60 fps, HDR and
    # Dolby need a premium (大会员) account. Without the file: 480p at most.
    cookies_bilibili_path = os.path.join(BASE_DIR, "cookies_bilibili.txt")
    cookies_instagram_path = os.path.join(BASE_DIR, "cookies_instagram.txt")
    pixiv_script_path = os.path.join(BASE_DIR, "PixivUtil2", "PixivUtil2.py")
    
    if category == "youtube":
        # "yt-dual/<link>": the prefix stays in the task (what the dashboard
        # shows and re-runs); from here on only the link itself is used.
        url, dual = split_dual_link(url)
        cookie_state = youtube_cookie_status(cookies_youtube_path)
        signed_out = cookie_state["present"] and not cookie_state["signed_in"]
        with task_lock:
            if task_id in active_tasks:
                active_tasks[task_id]["status"] = "Running"
                mark_task_started(active_tasks[task_id])
                active_tasks[task_id]["progress"] = "Extracting video metadata..."
                active_tasks[task_id]["cookies_signed_out"] = signed_out
                active_tasks[task_id].pop("skipped", None)
                if signed_out:
                    # Said up front, because yt-dlp itself never says it.
                    active_tasks[task_id]["logs"].append(
                        "[AtriHord] YouTube cookies are signed out (LOGIN_INFO is missing) - "
                        "age-restricted and members-only videos will be skipped. "
                        "Re-export them: Settings > Download behaviour.")

        # Step 1: Extract Metadata (No Download)
        info_cmd = [
            sys.executable, "-u", "-m", "yt_dlp",
            "--dump-single-json",
            # Playlist context on a video link must not expand the download.
            "--no-playlist",
            "--flat-playlist",
            "--no-warnings"
        ]
        if os.path.exists(cookies_youtube_path):
            info_cmd.extend(["--cookies", cookies_youtube_path])
        info_cmd.append(url)

        try:
            info_result = subprocess.run(info_cmd, capture_output=True, text=True, check=True)
            info_data = json.loads(info_result.stdout)
        except Exception as e:
            # A CalledProcessError's own text is just the command line; what
            # went wrong is yt-dlp's last ERROR line.
            errors = [l.strip() for l in (getattr(e, "stderr", None) or "").splitlines()
                      if l.startswith("ERROR:")]
            detail = errors[-1][len("ERROR:"):].strip()[:240] if errors else str(e)
            reason = youtube_skip_reason(errors[-1]) if errors else None
            with task_lock:
                if task_id in active_tasks:
                    task = active_tasks[task_id]
                    task["status"] = "Failed"
                    task["completed_at"] = time.time()
                    progress = f"Failed to extract metadata: {detail}"
                    if reason and reason != "error":
                        task["skipped"] = {reason: 1}
                        if reason in ("age_restricted", "members_only") and task.get("cookies_signed_out"):
                            progress += " (YouTube cookies are signed out)"
                    task["progress"] = progress
                    task["logs"].extend(errors[-5:])
            return

        # Step 2: Determine Folder Structure in Python
        _type = info_data.get("_type", "video")
        
        is_playlist = _type == "playlist" or "entries" in info_data
        # A channel page and a real playlist BOTH come back as
        # _type == "playlist" from the same "youtube:tab" extractor, so the
        # extractor name can't tell them apart. What does: for a channel the
        # top-level id IS the channel id (UC...), while a playlist's id is
        # its list id (PL... / OLAK5uy_...) and differs from channel_id.
        top_id = info_data.get("id")
        is_channel = bool(top_id) and top_id == info_data.get("channel_id")

        if is_channel:
            channel_name = info_data.get("uploader") or info_data.get("channel") or info_data.get("uploader_id") or "Unknown_Channel"
            folder_parts = [sanitize_folder_name(channel_name)]
        elif is_playlist:
            # Playlists nest as <Owner>/<Playlist>/ (replacing the older flat
            # "Owner____Playlist"), so everything by one uploader groups
            # under a single folder.
            uploader = info_data.get("uploader") or info_data.get("channel") or info_data.get("uploader_id") or "Unknown_Channel"
            title = info_data.get("title") or info_data.get("playlist_title") or "Unknown_Playlist"
            folder_parts = [sanitize_folder_name(uploader), sanitize_folder_name(title)]
        else:
            uploader = info_data.get("uploader") or info_data.get("channel") or info_data.get("uploader_id") or "Unknown_Channel"
            folder_parts = [sanitize_folder_name(uploader)]

        target_dir = os.path.join(dest_path, *folder_parts)
        youtube_archive_path = os.path.join(dest_path, ".yt_dlp_archive.txt")
        # A dual run cannot use the shared archive: it lists every video ever
        # downloaded, so the videos of songs already kept as music - exactly
        # what such a run is for - would be skipped. Its own archive still
        # lets a requeued run resume, and is merged into the shared one when
        # the run ends, so a later plain download skips what this one got.
        run_archive_path = (os.path.join(dest_path, f".yt_dlp_archive.dual-{task_id}.txt")
                            if dual else youtube_archive_path)

        # For a playlist/channel resume, filter out video IDs already
        # recorded in the archive *before* invoking yt-dlp at all, and pass
        # only the missing videos as explicit URLs. This is what actually
        # avoids per-video extraction requests (webpage + player API calls)
        # for already-downloaded videos on a resume - --download-archive
        # alone still lets yt-dlp fully extract every playlist entry before
        # it notices the file already exists, which burns API calls for
        # nothing and works against the whole point of the rate limiter.
        download_urls = [url]
        # Which video IDs this run actually fetches - used afterward to
        # convert only those to audio for a YouTube Music playlist.
        downloaded_ids = None
        if is_playlist:
            already_downloaded_ids = set()
            if os.path.exists(youtube_archive_path):
                try:
                    with open(youtube_archive_path, "r", encoding="utf-8") as f:
                        for line in f:
                            parts = line.strip().split()
                            if len(parts) == 2 and parts[0] == "youtube":
                                already_downloaded_ids.add(parts[1])
                except Exception:
                    pass

            if dual:
                # Done means a song AND a video, not "downloaded once".
                already_downloaded_ids = dual_complete_ids()

            entry_ids = flatten_youtube_entries(info_data.get("entries"))
            if entry_ids:
                remaining_ids = [vid for vid in entry_ids if vid not in already_downloaded_ids]
                if not remaining_ids:
                    with task_lock:
                        if task_id in active_tasks:
                            active_tasks[task_id]["status"] = "Completed"
                            active_tasks[task_id]["completed_at"] = time.time()
                            active_tasks[task_id]["progress"] = (
                                "Every song is already here as music and as video" if dual
                                else "All videos already downloaded (skipped, no API calls made)")
                            active_tasks[task_id]["media_path"] = os.path.relpath(target_dir, DOWNLOADS_DIR).replace(os.sep, "/")
                    # Downloaded is not the same as converted. Re-submitting
                    # the playlist is the natural way to ask for a stalled
                    # one to be finished, so let this path pick up any
                    # videos still waiting for their audio.
                    maybe_spawn_youtube_music_extraction(url, info_data, target_dir, None, keep_video=dual)
                    return
                download_urls = [f"https://www.youtube.com/watch?v={vid}" for vid in remaining_ids]
                downloaded_ids = remaining_ids

        # Step 3: Run full download directly inside computed directory.
        # --continue (resume partial files) and a shared --download-archive
        # are what let this pick back up at the interrupted video instead of
        # restarting from scratch whenever a task gets requeued (server
        # restart recovery) or aborted and retried.
        cmd = [
            sys.executable, "-u", "-m", "yt_dlp", "--remote-components", "ejs:github",
            "--no-playlist",
            "--newline",
            "--continue",
            "--download-archive", run_archive_path,
            # The id is in the filename, but a filename is the one piece of
            # a file anyone can change. --embed-metadata writes the source
            # URL into the container's own tags (yt-dlp's PURL field), so a
            # renamed or re-filed video still knows what it is - the same
            # record the extracted audio carries. Costs one stream-copy
            # remux per video, which is nothing next to fetching it.
            "--embed-metadata", "--no-write-comments",
            "-P", target_dir,
            # .180B: cut the title at 180 BYTES (on a character boundary). A
            # title in "bold" Unicode letters is 4 bytes a character and went
            # past the 255-byte name limit ("File name too long").
            "-o", "%(title).180B [%(id)s].%(ext)s"
        ]
        if is_playlist:
            rate_limit_guard = os.path.join(HERE, "youtube_rate_limit_guard.py")
            # %(filepath)q lets the guard tell a genuinely fresh download
            # apart from an entry yt-dlp skipped because it (or the archive
            # entry) already existed on disk from a previous run - only the
            # former should count toward the rate limit / trigger a sleep.
            exec_cmd = f"{shlex.quote(sys.executable)} {shlex.quote(rate_limit_guard)} %(filepath)q"
            cmd.extend(["--exec", exec_cmd])
            if dual or "music.youtube.com" in url.lower():
                # Convert each track as it lands. The end-of-run extraction
                # below still exists as a backstop, but on a playlist this
                # size it would be the FIRST audio to appear after eleven
                # hours of downloading - and nothing at all if the run were
                # stopped before then.
                music_hook = os.path.join(HERE, "youtube_music_hook.py")
                cmd.extend(["--exec",
                            f"{shlex.quote(sys.executable)} {shlex.quote(music_hook)} "
                            f"%(filepath)q %(id)q %(title)q %(uploader)q %(thumbnail)q"
                            + (" --keep-video" if dual else "")])
        if os.path.exists(cookies_youtube_path):
            cmd.extend(["--cookies", cookies_youtube_path])
        cmd.extend(download_urls)

    elif category == "twitter":
        target_url = twitter_canonical_url(url)
        if target_url.startswith("@"):
            handle = target_url.lstrip("@").strip()
            target_url = f"https://x.com/{handle}/media"

        cmd = [
            sys.executable, "-u", "-m", "gallery_dl",
            "-o", f"base-directory={dest_path}",
            "-o", 'directory=["@{author[name]}"]'
        ]
        if os.path.exists(cookies_twitter_path):
            cmd.extend(["--cookies", cookies_twitter_path])
        cmd.append(target_url)

    elif category == "pixiv":
        artist_match = re.search(r'pixiv\.net/(?:[a-zA-Z]+/)?users/(\d+)', url)
        artwork_match = re.search(r'pixiv\.net/(?:[a-zA-Z]+/)?artworks/(\d+)', url)

        pixiv_python_executable = os.path.join(BASE_DIR, "PixivUtil2", "pixiv_venv", "bin", "python")

        if artist_match:
            artist_id = artist_match.group(1)
            cmd = [pixiv_python_executable, "-u", pixiv_script_path, "-s", "1", artist_id, "-x"]
        elif artwork_match:
            artwork_id = artwork_match.group(1)
            cmd = [pixiv_python_executable, "-u", pixiv_script_path, "-s", "2", artwork_id, "-x"]
        else:
            with task_lock:
                if task_id in active_tasks:
                    active_tasks[task_id]["status"] = "Failed"
                    active_tasks[task_id]["completed_at"] = time.time()
                    active_tasks[task_id]["progress"] = "Unsupported or invalid Pixiv URL format."
            return

    elif category == "danbooru":
        cmd = [
            sys.executable, "-u", "-m", "gallery_dl",
            "-o", f"base-directory={dest_path}",
            "-o", 'directory=["{search_tags}"]',
            url
        ]

    elif category == "bluesky":
        cmd = [
            sys.executable, "-u", "-m", "gallery_dl",
            "-o", f"base-directory={dest_path}",
            "-o", 'directory=["@{author[handle]}"]',
            url
        ]

    elif category == "patreon":
        cmd = [
            sys.executable, "-u", "-m", "gallery_dl",
            "-o", f"base-directory={dest_path}",
            "-o", 'directory=["{creator}"]'
        ]
        if os.path.exists(cookies_patreon_path):
            cmd.extend(["--cookies", cookies_patreon_path])
        cmd.append(url)

    elif category == "instagram":
        # Instagram sends everyone without a session to its login page.
        if not os.path.exists(cookies_instagram_path):
            with task_lock:
                if task_id in active_tasks:
                    active_tasks[task_id]["status"] = "Failed"
                    active_tasks[task_id]["completed_at"] = time.time()
                    active_tasks[task_id]["progress"] = "Instagram needs a signed-in cookie file (cookies_instagram.txt)."
            return
        # Post id first: the leading digits are what image_dedup.py groups a post
        # by and what orders posts; the shortcode is what the post's URL is made of.
        cmd = [
            sys.executable, "-u", "-m", "gallery_dl",
            "-o", f"base-directory={dest_path}",
            "-o", 'directory=["@{username}"]',
            "-o", "filename={post_id}_{num}_{post_shortcode}.{extension}",
            "--cookies", cookies_instagram_path,
            url
        ]
    elif category == "deviantart":
        cmd = [
            sys.executable, "-u", "-m", "gallery_dl",
            "-o", f"base-directory={dest_path}",
            "-o", 'directory=["{author[username]}"]'
        ]
        if os.path.exists(cookies_deviantart_path):
            cmd.extend(["--cookies", cookies_deviantart_path])
        cmd.append(url)

    elif category == "civitai":
        info_cmd = [
            sys.executable, "-u", "-m", "gallery_dl",
            "-j", url
        ]
        
        uploader = "Unknown_User"
        model_name = "Unknown_Model"

        try:
            info_result = subprocess.run(info_cmd, capture_output=True, text=True, check=True)
            raw_data = json.loads(info_result.stdout)
            
            # gallery_dl gibt eine verschachtelte Liste aus: [[2, meta_dict], [3, url, meta_dict]]
            meta = {}
            if isinstance(raw_data, list):
                for entry in raw_data:
                    if isinstance(entry, list):
                        for item in entry:
                            if isinstance(item, dict) and "category" in item:
                                meta = item
                                break
                    if meta:
                        break

            if meta:
                # 1. Uploader auslesen
                user_obj = meta.get("user")
                if isinstance(user_obj, dict):
                    uploader = user_obj.get("username") or uploader
                elif isinstance(user_obj, str):
                    uploader = user_obj

                if uploader == "Unknown_User":
                    uploader = meta.get("username") or meta.get("author") or uploader

                # 2. Modellname / Post / ID auslesen
                model_obj = meta.get("model")
                if isinstance(model_obj, dict):
                    model_name = model_obj.get("name") or model_name

                if model_name == "Unknown_Model":
                    file_obj = meta.get("file") if isinstance(meta.get("file"), dict) else {}
                    post_id = file_obj.get("postId")
                    
                    if meta.get("modelName"):
                        model_name = meta.get("modelName")
                    elif meta.get("title"):
                        model_name = meta.get("title")
                    elif post_id:
                        model_name = f"Post_{post_id}"
                    elif meta.get("id"):
                        model_name = f"Image_{meta.get('id')}"

        except Exception:
            pass

        folder_name = sanitize_folder_name(f"{uploader}____{model_name}")
        target_dir = os.path.join(dest_path, folder_name)

        cmd = [
            sys.executable, "-u", "-m", "gallery_dl",
            "-o", f"base-directory={target_dir}",
            "-o", 'directory=[]',
            url
        ]

    elif category == "bilibili":
        link = resolve_bilibili_short_link(url)
        if BILIBILI_GALLERY_RE.search(link):
            # gallery-dl's default directory starts with the category, so
            # with downloads/ as the base this lands in downloads/bilibili/.
            cmd = [sys.executable, "-u", "-m", "gallery_dl",
                   "-o", f"base-directory={DOWNLOADS_DIR}", link]
            if os.path.exists(cookies_bilibili_path):
                cmd.extend(["--cookies", cookies_bilibili_path])
        else:
            # Same shape as a YouTube video download: one folder per uploader,
            # the id in the name, and an archive so a re-run or a user's video
            # list only fetches what is missing.
            cmd = [
                sys.executable, "-u", "-m", "yt_dlp",
                "--newline", "--continue",
                "--download-archive", os.path.join(dest_path, ".yt_dlp_archive.txt"),
                "--embed-metadata", "--no-write-comments",
                "-P", dest_path,
                "-o", "%(uploader,uploader_id|Unknown_Uploader).180B/%(title).180B [%(id)s].%(ext)s",
            ]
            if os.path.exists(cookies_bilibili_path):
                cmd.extend(["--cookies", cookies_bilibili_path])
            cmd.append(link)

    else:
        cmd = [sys.executable, "-u", "-m", "gallery_dl", "--directory", dest_path, url]

    media_path = os.path.relpath(target_dir, DOWNLOADS_DIR).replace(os.sep, "/")

    with task_lock:
        if task_id in active_tasks:
            active_tasks[task_id]["status"] = "Running"
            mark_task_started(active_tasks[task_id])
            active_tasks[task_id]["progress"] = "Initiating process..."
            active_tasks[task_id]["media_path"] = media_path

    # gallery-dl / yt-dlp update themselves (tool_updater.py): never start one
    # while pip is swapping its package.
    TOOL_UPDATER.before_launch(cmd)

    env = os.environ.copy()
    env["ATRIHORD_DIR"] = BASE_DIR      # for the two helper programs in this folder
    env["PYTHONUNBUFFERED"] = "1"

    # Stopped for a restart while it slept off a rate limit: go on from the position it was at.
    with task_lock:
        cursor = (active_tasks.get(task_id) or {}).pop("resume_cursor", None)
    if cursor and "gallery_dl" in cmd:
        at = cmd.index("gallery_dl") + 1
        cmd = cmd[:at] + ["-o", cursor] + cmd[at:]

    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, env=env, cwd=dest_path
        )
        with task_lock:
            running_processes[task_id] = proc

        stall_detector = RateLimitStallDetector(dest_path)
        stalled_on_rate_limit = False
        skips = {}

        for line in iter(proc.stdout.readline, ''):
            clean_line = line.strip()
            if not clean_line:
                continue

            if stall_detector.observe(clean_line):
                stalled_on_rate_limit = True
            skip = youtube_skip_reason(clean_line) if category == "youtube" else None

            with task_lock:
                if task_id not in active_tasks:
                    break
                active_tasks[task_id]["logs"].append(clean_line)
                if skip:
                    # Counted from the stream: the log keeps only its last
                    # MAX_LOG_LINES lines.
                    skips[skip] = skips.get(skip, 0) + 1
                    active_tasks[task_id]["skipped"] = dict(skips)
                if "%" in clean_line:
                    match = re.search(r'(\d{1,3}\.\d%)', clean_line)
                    if match:
                        active_tasks[task_id]["progress"] = f"Downloading: {match.group(1)}"
                else:
                    active_tasks[task_id]["progress"] = clean_line[:60]
                parse_progress_metrics(category, clean_line)

            if stalled_on_rate_limit:
                print(f"[Warning] {category} task {task_id} rate-limited with no progress "
                      f"between waits - stopping it: {url}")
                with task_lock:
                    if task_id in active_tasks:
                        active_tasks[task_id]["status"] = "Failed"
                        active_tasks[task_id]["completed_at"] = time.time()
                        # Nothing is lost by stopping: already-downloaded
                        # files are skipped on a re-run, so retrying later
                        # picks up exactly where this left off.
                        active_tasks[task_id]["progress"] = (
                            "Rate limited with no progress - stopped, retry later")
                proc.terminate()
                break

        proc.wait()

        task_started_at, finished_ok = None, False
        with task_lock:
            running_processes.pop(task_id, None)
            # A stall stop has already written its own status and message;
            # don't overwrite it with the kill's exit code. Same for a
            # shutdown, which has already re-queued this task to resume on
            # the next start - "Failed, exited code -9" would undo that.
            if (task_id in active_tasks and not stalled_on_rate_limit
                    and not SHUTTING_DOWN.is_set()
                    and active_tasks[task_id]["status"] != "Terminated"):
                task_started_at = active_tasks[task_id].get("started_at") or active_tasks[task_id].get("created_at")
                status, progress = download_outcome(category, proc.returncode, skips,
                                                    active_tasks[task_id].get("cookies_signed_out"))
                if status == "Failed":
                    TOOL_UPDATER.download_failed(cmd)
                active_tasks[task_id]["status"] = status
                active_tasks[task_id]["completed_at"] = time.time()
                active_tasks[task_id]["progress"] = progress
                finished_ok = status == "Completed"
                summary = youtube_skip_summary(skips, active_tasks[task_id].get("cookies_signed_out"))
                if summary:
                    # Closes the log too - the ERROR lines are what someone
                    # opening "View Logs" sees.
                    active_tasks[task_id]["logs"].append(f"[AtriHord] {summary}")

        if finished_ok and task_started_at:
            try:
                library_intake(target_dir, task_started_at, category)
            except Exception as e:
                print(f"[Warning] Failed to update recent-media list for task {task_id}: {str(e)}")

        # Not gated on the exit code: a cancelled or rate-limited YouTube
        # Music run leaves finished videos behind, and leaving them
        # unconverted in youtube/ is how a stopped playlist used to end up
        # with nothing in youtube_music/ at all - permanently, since a retry
        # skips them via the download archive.
        if category == "youtube":
            if dual:
                merge_download_archive(run_archive_path, youtube_archive_path)
            maybe_spawn_youtube_music_extraction(url, info_data, target_dir, downloaded_ids, keep_video=dual)

    except Exception as e:
        with task_lock:
            running_processes.pop(task_id, None)
            if task_id in active_tasks:
                active_tasks[task_id]["status"] = "Failed"
                active_tasks[task_id]["completed_at"] = time.time()
                active_tasks[task_id]["progress"] = str(e)


def get_completion_time(task):
    return task.get("completed_at") or task.get("created_at") or 0


def _load_tool_success():
    try:
        with open(TOOL_SUCCESS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {k: float(v) for k, v in data.items()}
    except FileNotFoundError:
        return {}
    except Exception as e:
        print(f"[Warning] Failed to load {TOOL_SUCCESS_FILE}: {e}")
        return {}


def remember_tool_success():
    """Keep each tool's newest success before the task is cleaned up. Call inside task_lock."""
    global _tool_success
    newest = newest_tool_successes(active_tasks.values(), _tool_success)
    if newest == _tool_success:
        return
    _tool_success = newest
    try:
        with open(TOOL_SUCCESS_FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(newest, f, indent=1)
        os.replace(TOOL_SUCCESS_FILE + ".tmp", TOOL_SUCCESS_FILE)
    except Exception as e:
        print(f"[Warning] Failed to save {TOOL_SUCCESS_FILE}: {e}")


def cleanup_completed_tasks():
    """Löscht alte Tasks. Muss innerhalb eines task_lock-Blocks aufgerufen werden!"""
    now = time.time()
    finished = sorted((t for t in active_tasks.values()
                       if t.get("status") in ("Completed", "Terminated", "Failed")),
                      key=get_completion_time)
    to_delete = set()

    # Failed: kept FAILED_TASK_KEEP_SECONDS (at most FAILED_TASK_MAX), so it
    # can still be run again later. Gone sooner when it no longer means
    # anything: a later run of the same link completed, or the same link
    # failed again (only its newest failure is listed).
    completed_at = {}
    newest_failed = {}
    for t in finished:
        if t.get("status") == "Completed":
            completed_at[t.get("url")] = max(completed_at.get(t.get("url"), 0), get_completion_time(t))
        elif t.get("status") == "Failed":
            newest_failed[t.get("url")] = t["id"]   # sorted oldest first: the last one wins
    failed = [t for t in finished if t.get("status") == "Failed"]
    for task in failed:
        task_time = get_completion_time(task)
        if (task_time == 0 or now - task_time > FAILED_TASK_KEEP_SECONDS
                or newest_failed.get(task.get("url")) != task["id"]
                or completed_at.get(task.get("url"), 0) >= task_time):
            to_delete.add(task["id"])
    kept_failed = [t for t in failed if t["id"] not in to_delete]
    for task in kept_failed[:max(0, len(kept_failed) - FAILED_TASK_MAX)]:
        to_delete.add(task["id"])

    # Completed and Terminated: a short while, as before.
    completed_tasks = [t for t in finished if t.get("status") != "Failed"]
    for task in completed_tasks:
        task_time = get_completion_time(task)
        if task_time == 0 or (now - task_time > MAX_COMPLETED_AGE_SECONDS):
            to_delete.add(task["id"])

    remaining = [t for t in completed_tasks if t["id"] not in to_delete]
    if len(remaining) > MAX_COMPLETED_TASKS:
        overflow_count = len(remaining) - MAX_COMPLETED_TASKS
        for task in remaining[:overflow_count]:
            to_delete.add(task["id"])

    for task_id in to_delete:
        del active_tasks[task_id]


_state_file_lock = threading.RLock()      # the shutdown handler may save in the middle of a save
_state_saves = {"taken": 0, "written": 0}


def save_state():
    """Bereinigt und speichert den Zustand atomar ab."""
    if not _queue["loaded"]:
        return                  # the file still holds the queue of the last run: see load_queue
    with task_lock:
        remember_tool_success()
        cleanup_completed_tasks()
        serializable_data = []
        for task in active_tasks.values():
            task_copy = task.copy()
            if isinstance(task_copy.get("logs"), deque):
                task_copy["logs"] = list(task_copy["logs"])
            serializable_data.append(task_copy)
        _state_saves["taken"] += 1
        number = _state_saves["taken"]

    # One writer at a time: two at once shared the temp file, and the second
    # found it already renamed away. Never the older list over the newer one.
    with _state_file_lock:
        if number < _state_saves["written"]:
            return
        temp_file = TASKS_STATE_FILE + ".tmp"
        try:
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(serializable_data, f, indent=2, ensure_ascii=False)
            os.replace(temp_file, TASKS_STATE_FILE)
            _state_saves["written"] = number
        except Exception as e:
            print(f"[Error] Fehlschlag beim Speichern von {TASKS_STATE_FILE}: {str(e)}")


def load_state():
    """Stellt gespeicherte Tasks wieder her."""
    if not os.path.exists(TASKS_STATE_FILE):
        return

    try:
        with open(TASKS_STATE_FILE, "r", encoding="utf-8") as f:
            tasks_list = json.load(f)
    except Exception as e:
        print(f"[Warning] Failed to load {TASKS_STATE_FILE}: {str(e)}")
        return

    with task_lock:
        # A download that was waiting out a rate limit had its pipeline: it gets it back first.
        for task in sorted(tasks_list, key=lambda t: not t.get("resume_not_before")):
            task_id = task.get("id")
            category = task.get("category")
            status = task.get("status")

            if not task_id or not category:
                continue

            if "logs" in task and isinstance(task["logs"], list):
                task["logs"] = deque(task["logs"], maxlen=MAX_LOG_LINES)
            else:
                task["logs"] = deque(maxlen=MAX_LOG_LINES)

            active_tasks[task_id] = task
            if status in ("Queued", "Running"):
                task["status"] = "Queued"
                task["progress"] = "Queued (Recovered)"
                if category in pipelines:
                    pipelines[category].put(task_id)


def _read_usage_unlocked():
    if not os.path.exists(USAGE_FILE):
        return {}
    with open(USAGE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _write_usage_unlocked(data):
    temp_file = USAGE_FILE + ".tmp"
    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(temp_file, USAGE_FILE)


def _prune_usage(data):
    """Entfernt Tageseintraege, die aelter als USAGE_RETENTION_DAYS sind. Reine Funktion."""
    cutoff = date.today() - timedelta(days=USAGE_RETENTION_DAYS - 1)
    pruned = {}
    for cat, days in data.items():
        kept_days = {
            day_str: count for day_str, count in days.items()
            if _safe_parse_date(day_str) and _safe_parse_date(day_str) >= cutoff
        }
        if kept_days:
            pruned[cat] = kept_days
    return pruned


def _safe_parse_date(day_str):
    try:
        return date.fromisoformat(day_str)
    except (ValueError, TypeError):
        return None


def record_pipeline_usage(category):
    """Einziger Weg, die Nutzung einer Pipeline zu erhoehen."""
    today_str = date.today().isoformat()
    with usage_lock:
        try:
            data = _read_usage_unlocked()
        except Exception as e:
            print(f"[Warning] Failed to read {USAGE_FILE}: {str(e)}")
            data = {}
        data.setdefault(category, {})
        data[category][today_str] = data[category].get(today_str, 0) + 1
        data = _prune_usage(data)
        try:
            _write_usage_unlocked(data)
        except Exception as e:
            print(f"[Warning] Failed to write {USAGE_FILE}: {str(e)}")


def get_weekly_usage():
    """Einziger Weg, die Nutzung der letzten USAGE_RETENTION_DAYS Tage zu lesen."""
    with usage_lock:
        try:
            data = _read_usage_unlocked()
        except Exception as e:
            print(f"[Warning] Failed to read {USAGE_FILE}: {str(e)}")
            data = {}
        pruned = _prune_usage(data)
        if pruned != data:
            try:
                _write_usage_unlocked(pruned)
            except Exception as e:
                print(f"[Warning] Failed to write {USAGE_FILE}: {str(e)}")
        return {
            cat: sum(pruned.get(cat, {}).values())
            for cat in ALL_CATEGORIES
        }


def count_items_last_minutes(minutes):
    """Muss innerhalb eines task_lock-Blocks aufgerufen werden!"""
    cutoff = time.time() - minutes * 60
    while item_download_events and item_download_events[0] < cutoff:
        item_download_events.popleft()
    return len(item_download_events)


def worker_fallback(task_id, url, category):
    HOLD()      # stays Queued (and persisted) until the restart
    with task_lock:
        if task_id in active_tasks:
            active_tasks[task_id]["status"] = "Running"
            mark_task_started(active_tasks[task_id])
    save_state()
    execute_download_task(task_id, url, category)
    save_state()


def wait_for_rate_limit_reset(task_id):
    """A task a restart took out of a rate-limit wait sits out the rest of it first. It holds its pipeline
    as it did before, but stays Queued: another restart does not wait for it, and Terminate works."""
    while True:
        HOLD()
        with task_lock:
            task = active_tasks.get(task_id)
            until = (task or {}).get("resume_not_before")
            if not until or task.get("status") != "Queued" or time.time() >= until:
                if task:
                    task.pop("waiting_for_rate_limit", None)
                return
            task["waiting_for_rate_limit"] = True
            task["progress"] = "Waiting for the rate limit until " + time.strftime("%H:%M", time.localtime(until))
        if SHUTTING_DOWN.wait(min(1.0, max(0.05, until - time.time()))):
            return


def worker_loop(category):
    q = pipelines[category]
    while True:
        task_id = q.get()
        if task_id is None:
            break
        # A restart is pending: leave the task Queued - it is in tasks.json and
        # the next process requeues it - and do not start anything new.
        HOLD()
        wait_for_rate_limit_reset(task_id)
        if SHUTTING_DOWN.is_set():
            break                       # the process is ending: the task stays Queued

        with task_lock:
            task = active_tasks.get(task_id)
            if task and task.get("status") != "Terminated":
                task.pop("resume_not_before", None)
                task["status"] = "Running"
                mark_task_started(task)
            else:
                task = None

        save_state()

        if task:
            # A task that raises must not take the whole pipeline with it:
            # an uncaught exception ends this thread, and the category's queue
            # then fills up forever without a word (2026-09-25: a NameError in
            # the first recovered YouTube task stalled YouTube for two days).
            try:
                execute_download_task(task["id"], task["url"], task["category"])
            except Exception as exc:
                traceback.print_exc()
                with task_lock:
                    t = active_tasks.get(task_id)
                    if t and t.get("status") in ("Queued", "Running"):
                        t["status"] = "Failed"
                        t["completed_at"] = time.time()
                        t["progress"] = f"Failed: {exc}"
                        t["logs"].append(f"[Error] {type(exc).__name__}: {exc}")
            save_state()
            wait_s = CONFIG.get("pipeline_wait_seconds", {}).get(category, 0)
            if wait_s > 0:
                time.sleep(wait_s)
        else:
            save_state()

        q.task_done()


def stop_rate_limited_downloads(sleepers):
    """For (task, process) pairs asleep on a rate limit: interrupts instead of killing, because gallery-dl
    then prints the position to continue from, and keeps that on the task."""
    for _, proc in sleepers:
        try:
            proc.send_signal(signal.SIGINT)
        except Exception:
            pass
    until = time.time() + 5
    while time.time() < until:
        # The worker thread reads the last lines into the task's log; wait for it to get them.
        with task_lock:
            for task, _ in sleepers:
                for line in list(task.get("logs") or [])[-20:]:
                    match = GALLERY_CURSOR_RE.search(line)
                    if match:
                        task["resume_cursor"] = match.group(1)
            done = all(task.get("resume_cursor") or proc.poll() is not None for task, proc in sleepers)
        if done and all(task.get("resume_cursor") for task, _ in sleepers):
            return
        if done:
            until = min(until, time.time() + 0.5)       # ended without one: a moment for the reader
        time.sleep(0.05)


def _restart_waits_out_rate_limit(task):
    """The downloader's last word is that it sleeps off a rate limit. Nothing is in transfer then, so a
    restart does not wait for it: the task is requeued and skips what is already on disk. With its next
    line of output it counts as running again."""
    logs = task.get("logs")
    return bool(logs) and bool(RATE_LIMIT_WAIT_RE.search(logs[-1]))


def _restart_probe_downloads():
    with task_lock:
        return [f"{t.get('category')}: {t.get('url')} ({t.get('progress') or '?'})"
                for t in active_tasks.values()
                if t.get("status") == "Running" and not _restart_waits_out_rate_limit(t)]


@routes.route("/api/download", methods=["POST"])
@require_admin
def trigger_download():
    data = request.get_json(silent=True) or {}
    url = data.get("url", "").strip()

    if not url:
        return jsonify({"error": "URL parameter is required"}), 400
    link, dual = split_dual_link(url)
    if dual:
        if not get_sso_user():
            return jsonify({"error": "yt-dual/ links are for the web page, not the API"}), 400
        if classify_url(link) != "youtube":
            return jsonify({"error": "yt-dual/ works with YouTube links only"}), 400
        url = DUAL_PREFIX + link
    try:
        task_id, category = queue_download(url)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except QueueNotLoaded as exc:
        return jsonify({"error": str(exc)}), 503
    return jsonify({"success": True, "task_id": task_id, "category": category})


# "yt-dual/<link>": a YouTube video or playlist kept as music AND as video
# (user, 2026-09-23: "How can I download a playlist as both music and
# videos?" - then: "let us not enable dual download via API and instead only
# via the webpage, maybe by manually modifying the link"). The prefix is kept
# in the task's own url, so the dashboard shows it and its Re-run button and
# a restart's recovery bring it back as the same kind of download;
# execute_download_task takes it off before anything reads the link. Only a
# request from the web page (an SSO session) may start one - an API key is
# refused, as asked.
DUAL_PREFIX = "yt-dual/"
DUAL_LINK_RE = re.compile(r"^\s*yt-dual(?:\s*[:/]\s*|\s+)(\S.*)$", re.IGNORECASE)


def split_dual_link(url):
    """(the link, True) for "yt-dual/<link>" - "yt-dual:" and a link without
    https:// as well - and (url, False) for anything else."""
    m = DUAL_LINK_RE.match(url or "")
    if not m:
        return url, False
    link = m.group(1).strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*://", link, re.IGNORECASE):
        link = "https://" + link
    return link, True


_PLAIN_URL_RE = re.compile(
    r"""^(?:https?://[^\s/?#<>"'`\x5c]+[^\s<>"'`\x5c]*|@[\w.\-]{1,100}|[A-Za-z0-9][A-Za-z0-9.\-]*\.[A-Za-z]{2,}(?:[/?#][^\s<>"'`\x5c]*)?)$""")


def download_url_is_plain(url):
    """A link is handed to yt-dlp / gallery-dl as one command-line argument, so anything starting with "-"
    would be read as an OPTION (yt-dlp --exec runs a program). classify_url only looks for a site name
    anywhere in the text, so it cannot be the guard: accept http(s) links, "@handle" and bare "site.tld/..."
    without whitespace or control characters, nothing else."""
    return (isinstance(url, str) and 0 < len(url) <= 2000 and not url.startswith("-")
            and _PLAIN_URL_RE.match(url) is not None and not any(ord(c) < 32 or ord(c) == 127 for c in url))


def queue_download(url):
    """Queues a download of `url` exactly as the dashboard does: (task id,
    category), or ValueError for a site nothing here downloads. The music
    page's playlist sync goes through here too. QueueNotLoaded before the last
    run's queue has been read."""
    if not _queue["loaded"]:
        raise QueueNotLoaded("The download queue has not been read yet - try again in a moment. "
                             "If it stays like this, the server's log says why.")
    if not download_url_is_plain(url[len(DUAL_PREFIX):] if url.startswith(DUAL_PREFIX) else url):
        raise ValueError("Rejected: not a plain web address")
    category = classify_url(url)
    if category == "unknown":
        raise ValueError("Rejected: Unsupported website URL format")

    task_id = secrets.token_hex(8)

    with task_lock:
        active_tasks[task_id] = {
            "id": task_id,
            "url": url,
            "category": category,
            "status": "Queued",
            "progress": "0%",
            "logs": deque(maxlen=MAX_LOG_LINES),
            "created_at": time.time(),
            "started_at": None,
            "completed_at": None,
            "media_path": None
        }

    save_state()
    record_pipeline_usage(category)

    if category in pipelines:
        pipelines[category].put(task_id)
    else:
        threading.Thread(target=worker_fallback, args=(task_id, url, category), daemon=True).start()
    return task_id, category


@routes.route("/api/tasks", methods=["GET"])
@require_admin
def get_tasks():
    tasks_response = []
    with task_lock:
        for task in active_tasks.values():
            task_copy = task.copy()
            if isinstance(task_copy.get("logs"), deque):
                task_copy["logs"] = list(task_copy["logs"])
            tasks_response.append(task_copy)
            
    return jsonify(tasks_response)


@routes.route("/api/pipes", methods=["GET"])
@require_admin
def get_pipes():
    max_display = CONFIG.get("max_displayed_tasks_per_pipe", 5)
    weekly_usage = get_weekly_usage()

    out = {}
    with task_lock:
        for cat, q in pipelines.items():
            stats = pipeline_stats[cat]
            elapsed = max(1, time.time() - stats["last_time"])

            current_task = None
            for t in active_tasks.values():
                if t["category"] == cat and t["status"] == "Running":
                    current_task = {"id": t["id"], "url": t["url"], "progress": t["progress"], "started_at": t.get("started_at")}
                    break

            remaining_slots = max(0, max_display - (1 if current_task else 0))
            upcoming_tasks = []
            for task_id in list(q.queue)[:remaining_slots]:
                t = active_tasks.get(task_id)
                if t:
                    upcoming_tasks.append({"id": t["id"], "url": t["url"], "status": t["status"], "created_at": t.get("created_at")})

            out[cat] = {
                "queued": q.qsize(),
                "rate_mbps": round(stats["rate_mbps"], 2),
                "items_per_hr": round(stats["items_downloaded"] * 3600 / elapsed, 1),
                "total_mb": round(stats["session_total_mb"], 2),
                "current_task": current_task,
                "upcoming_tasks": upcoming_tasks,
                "weekly_usage": weekly_usage.get(cat, 0)
            }
    return jsonify(out)


@routes.route("/api/downloads/tool-updates", methods=["GET"])
@require_admin
def tool_updates_status():
    return jsonify(TOOL_UPDATER.snapshot())


@routes.route("/api/downloads/tool-updates/check", methods=["POST"])
@require_admin
def tool_updates_check():
    TOOL_UPDATER.request_check()
    return jsonify({"success": True})


@routes.route("/api/task/<task_id>/terminate", methods=["POST"])
@require_admin
def terminate_task(task_id):
    with task_lock:
        task = active_tasks.get(task_id)
        if not task:
            return jsonify({"error": "Not found"}), 404
        task["status"] = "Terminated"
        task["completed_at"] = time.time()
        proc = running_processes.get(task_id)
        if proc:
            proc.kill()

    save_state()
    return jsonify({"success": True})


@routes.route("/api/task/<task_id>/dismiss", methods=["POST"])
@require_admin
def dismiss_task(task_id):
    """Takes a finished task off the list (failed ones stay for days)."""
    with task_lock:
        task = active_tasks.get(task_id)
        if not task:
            return jsonify({"error": "Not found"}), 404
        if task.get("status") not in ("Completed", "Terminated", "Failed"):
            return jsonify({"error": "Only a finished task can be dismissed"}), 409
        del active_tasks[task_id]
    save_state()
    return jsonify({"success": True})


@routes.route("/api/task/<task_id>/prioritize", methods=["POST"])
@require_admin
def prioritize_task(task_id):
    with task_lock:
        task = active_tasks.get(task_id)
        # One sitting out a rate limit is already in its worker's hands: queueing it again would run it twice.
        if not task or task["status"] != "Queued" or task.get("waiting_for_rate_limit"):
            return jsonify({"error": "Cannot prioritize non-queued task"}), 400
        cat = task["category"]
        q = pipelines[cat]
        items = []
        while not q.empty():
            items.append(q.get_nowait())
        items = [i for i in items if i != task_id]
        items.insert(0, task_id)
        for i in items:
            q.put(i)

    return jsonify({"success": True})


@routes.route("/api/pipe/<category>/purge", methods=["POST"])
@require_admin
def purge_pipe(category):
    if category not in pipelines:
        return jsonify({"error": "Invalid pipe"}), 404

    with task_lock:
        q = pipelines[category]
        while not q.empty():
            try:
                tid = q.get_nowait()
                if tid in active_tasks:
                    active_tasks[tid]["status"] = "Terminated"
                    active_tasks[tid]["completed_at"] = time.time()
            except queue.Empty:
                break

    save_state()
    return jsonify({"success": True})


@routes.route("/api/downloads/cookies", methods=["GET"])
@require_admin
def download_cookie_status():
    """Cookie-file presence for the Sites tiles and YouTube sign-in warning."""
    cookie_files = {
        "youtube": "cookies_youtube.txt", "twitter": "cookies_twitter.txt",
        "patreon": "cookies_patreon.txt", "deviantart": "cookies_deviantart.txt",
        "instagram": "cookies_instagram.txt", "bilibili": "cookies_bilibili.txt",
    }
    sites = {}
    for site, filename in cookie_files.items():
        path = os.path.join(BASE_DIR, filename)
        sites[site] = {"present": os.path.isfile(path), "filename": filename}
    sites["youtube"].update(youtube_cookie_status())
    return jsonify({"youtube": sites["youtube"], "sites": sites})


@routes.route("/api/downloads/cookies/<site>", methods=["POST"])
@require_admin
def replace_download_cookies(site):
    """Atomically set or replace a downloader cookie file from a .txt upload."""
    cookie_files = {
        "youtube": "cookies_youtube.txt", "twitter": "cookies_twitter.txt",
        "patreon": "cookies_patreon.txt", "deviantart": "cookies_deviantart.txt",
        "instagram": "cookies_instagram.txt", "bilibili": "cookies_bilibili.txt",
    }
    filename = cookie_files.get(site)
    if not filename:
        return jsonify({"error": "Cookie upload is not supported for this site"}), 404
    uploaded = request.files.get("file")
    if not uploaded or not uploaded.filename or not uploaded.filename.lower().endswith(".txt"):
        return jsonify({"error": "Choose a cookies.txt file"}), 400
    content = uploaded.stream.read(16 * 1024 * 1024 + 1)
    if not content:
        return jsonify({"error": "The cookie file is empty"}), 400
    if len(content) > 16 * 1024 * 1024:
        return jsonify({"error": "Cookie files must be 16 MiB or smaller"}), 413
    try:
        content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return jsonify({"error": "Cookie files must be UTF-8 text"}), 400
    destination = os.path.join(BASE_DIR, filename)
    fd, temporary = tempfile.mkstemp(prefix=".cookies-", suffix=".tmp", dir=BASE_DIR)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return jsonify({"success": True, "filename": filename})


@routes.route("/api/downloads/tool-health", methods=["GET"])
@require_admin
def download_tool_health():
    """yt-dlp / gallery-dl runs that keep failing, for the dashboard's warning."""
    with task_lock:
        tasks = [{**t, "logs": list(t.get("logs") or [])} for t in active_tasks.values()]
        last_success = dict(_tool_success)
    return jsonify({"tools": tool_health(tasks, last_success)})


def record_music_source(url, tracks):
    """A playlist download says where its folder came from and in which order
    YouTube Music holds the songs - what the page orders the playlist by and
    what its Sync button downloads again."""
    folder = playlist_dir_for(tracks[0]) if tracks else None
    sources = FEATURE("music.sources")
    if not folder or sources is None:
        return
    rel = os.path.relpath(folder, DOWNLOADS_DIR).replace(os.sep, "/")
    m = music_names.LIST_ID_RE.search(url or "")
    try:
        sources().put(f"{DEFAULT_ROOT_ID}:{rel}", url=music_names.sync_url(url) or url,
                      list_id=m.group(1) if m else None, title=tracks[0].get("album"),
                      owner=tracks[0].get("folder_owner"),
                      tracks=[t["id"] for t in tracks if t.get("id")], synced_at=time.time())
    except OSError as exc:
        print(f"[Warning] music: the source of {rel} was not recorded: {exc}", flush=True)


@routes.route("/api/music/sync", methods=["POST"])
@require_admin
def music_sync():
    """Downloads a playlist again: yt-dlp's archive skips every song already
    fetched, so only new entries download, and the songs it already stores
    are linked in afterwards (link_stored_songs) - holes filled. A playlist
    downloaded before its source was recorded needs its link once ("url");
    it is kept from then on."""
    data = request.get_json(silent=True) or {}
    build, sources = FEATURE("music.catalog"), FEATURE("music.sources")
    if build is None or sources is None:
        return jsonify({"error": "the music page is not installed"}), 404
    catalog, _building = build()
    if catalog is None:
        return jsonify({"error": "the library is still being read - try again in a minute"}), 409
    pl = next((p for p in catalog["playlists"] if p["id"] == data.get("playlist")), None)
    if not pl or pl["source"] != "youtube":
        return jsonify({"error": "no such downloaded playlist"}), 404
    key = f"{pl['root']}:{pl['folder']}"
    given = (data.get("url") or "").strip()
    url = music_names.sync_url(given) if given else (sources().get(key) or {}).get("url")
    if given and not url:
        return jsonify({"error": "that is not a YouTube Music playlist or album link"}), 400
    if not url:
        return jsonify({"need_url": True,
                        "error": "this playlist was downloaded before its link was kept - paste it once"}), 400
    if given:
        sources().put(key, url=url, claimed_at=time.time())
    try:
        task_id, _category = queue_download(url)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except QueueNotLoaded as exc:
        return jsonify({"error": str(exc)}), 503
    return jsonify({"task_id": task_id, "url": url})


@routes.route("/api/music/task/<task_id>", methods=["GET"])
@require_admin
def music_task(task_id):
    """How a sync is getting on, for the playlist page."""
    with task_lock:
        task = active_tasks.get(task_id)
        snap = {k: task.get(k) for k in ("id", "status", "progress", "created_at", "started_at",
                                         "completed_at", "skipped")} if task else None
    return jsonify(snap) if snap else (jsonify({"error": "Not found"}), 404)


def start_pipeline_workers():
    """Started last, after every function in this module exists. A worker
    picks up a recovered task the moment it starts, and anything that task
    calls must already be defined: started halfway down the file, the YouTube
    worker ran into split_dual_link (defined further down) and died with a
    NameError on the first task after a restart (2026-09-25)."""
    for cat in ALL_CATEGORIES:
        threading.Thread(target=worker_loop, args=(cat,), daemon=True,
                         name=f"pipe-{cat}").start()


# ---- start, shutdown, and what the server and other modules get ----------------------------------------
def load_queue():
    """Reads the queue of the last run, once. Until that has worked, save_state() writes nothing and queue_download()
    refuses: when load_state() fails, the server and this module's routes run all the same, and one new link would
    replace the whole file."""
    if not _queue["loaded"]:
        load_state()
        _queue["loaded"] = True


def downloads_start():
    load_queue()
    start_pipeline_workers()
    TOOL_UPDATER.start()


def downloads_shutdown():
    """Kill in-flight download subprocesses on server shutdown so they don't
    keep running as orphans and race with the requeued task after restart
    (load_state() marks Running/Queued tasks as "Queued (Recovered)").

    The requeue depends on those tasks still reading as Running/Queued in
    tasks.json, and that was a race: killing the subprocess makes the
    worker's `proc.wait()` return a non-zero code, which it writes as
    "Failed" - a status load_state() does NOT requeue. Whether a restart
    resumed a download or silently dropped it came down to which thread got
    there first. So mark them Queued and persist that BEFORE the kill, and
    have the worker leave the status alone once SHUTTING_DOWN is set."""
    if not _queue["loaded"]:
        return      # nothing ran; and the signal may have come in the middle of load_state(), which holds task_lock
    requeued = 0
    sleepers = []
    with task_lock:
        for task_id, task in active_tasks.items():
            if task.get("status") == "Running" and _restart_waits_out_rate_limit(task):
                until = rate_limit_reset_time(task["logs"][-1], time.time())
                if until:
                    task["resume_not_before"] = until
                if task_id in running_processes:
                    sleepers.append((task, running_processes[task_id]))
        for task in active_tasks.values():
            if task.get("status") in ("Running", "Queued"):
                task["status"] = "Queued"
                task["progress"] = "Queued (server restarting)"
                requeued += 1
    if requeued:
        # Called outside the lock - save_state takes it itself.
        save_state()
        print(f"[Info] Shutting down: {requeued} download(s) queued to resume on restart.")

    if sleepers:
        stop_rate_limited_downloads(sleepers)
        save_state()
        print(f"[Info] Shutting down: {len(sleepers)} download(s) waiting on a rate limit will wait out the rest.")

    with task_lock:
        procs = list(running_processes.values())
    if procs:
        print(f"[Info] Shutting down: terminating {len(procs)} active download process(es)...")
    for proc in procs:
        try:
            proc.kill()
        except Exception:
            pass


def _restart_probe_updates():
    return ["tool update (yt-dlp / gallery-dl)"] if TOOL_UPDATER._run_lock.locked() else []


def queue_for_modules(url):
    if not isinstance(url, str):
        raise ValueError("Rejected: not a plain web address")
    if split_dual_link(url)[1]:
        raise ValueError("Rejected: yt-dual/ links are for the web page")
    return queue_download(url)


def tasks_for_modules(category=None):
    if not _queue["loaded"]:
        return None
    with task_lock:
        return [{k: t.get(k) for k in ("id", "url", "category", "status", "started_at", "completed_at")}
                for t in active_tasks.values() if category is None or t.get("category") == category]


def downloads_busy():
    with task_lock:
        return any(t.get("status") in ("Running", "Queued") for t in active_tasks.values())


def items_last_minutes(minutes):
    with task_lock:
        return count_items_last_minutes(minutes)


def downloads_stats():
    weekly = get_weekly_usage()
    pipes, statuses = {}, {}
    with task_lock:
        for cat, q in pipelines.items():
            stats = pipeline_stats[cat]
            pipes[cat] = {"queued": q.qsize(), "rate_mbps": round(stats["rate_mbps"], 2),
                          "session_total_mb": round(stats["session_total_mb"], 1),
                          "weekly_usage": weekly.get(cat, 0)}
        for task in active_tasks.values():
            status = task.get("status") or "?"
            statuses[status] = statuses.get(status, 0) + 1
    return {"pipelines": pipes, "task_statuses": statuses, "youtube_cookies": youtube_cookie_status()}


def check_pauses(new):
    """The shortest pause of a playlist is not longer than its longest one, whichever of the two is being saved."""
    now = CONFIG.get("youtube_playlist_sleep") or {}
    shortest = new.get("youtube_playlist_sleep.min_seconds", now.get("min_seconds"))
    longest = new.get("youtube_playlist_sleep.max_seconds", now.get("max_seconds"))
    if shortest is not None and longest is not None and shortest > longest:
        return {"youtube_playlist_sleep.max_seconds": "must not be shorter than the shortest pause"}
    return {}


def register(core):
    global FEATURE, HOLD, USAGE_FILE, TASKS_STATE_FILE, TOOL_SUCCESS_FILE, TOOL_UPDATER, _tool_success
    core.bind(globals(), NAMES)
    HOLD = core.hold_while_draining
    FEATURE = core.get
    USAGE_FILE = os.path.join(BASE_DIR, "pipeline_usage.json")
    TASKS_STATE_FILE = os.path.join(BASE_DIR, "tasks.json")
    TOOL_SUCCESS_FILE = os.path.join(BASE_DIR, "tool_success.json")
    for cat in ALL_CATEGORIES:
        pipelines[cat] = queue.Queue()
        pipeline_stats[cat] = {"rate_mbps": 0.0, "items_downloaded": 0, "session_total_mb": 0.0, "last_time": time.time()}
    _tool_success = _load_tool_success()
    # Auto-update of gallery-dl and yt-dlp (tool_updater.py). User, 2026-11-29:
    # "Make the app auto-update gallery-dl and yt-dlp" - after every Twitter
    # download failed on an outdated gallery-dl. Off with
    # "tool_auto_update": false in config.json.
    TOOL_UPDATER = tool_updater.create(BASE_DIR, enabled=lambda: CONFIG.get("tool_auto_update", True))
    routes.attach(core.blueprint())
    core.settings("downloads", pause_fields(ALL_CATEGORIES), after="", check=check_pauses)
    core.settings("general", [PIPES_FIELD], after="max_recent_media_items")
    core.provide("downloads.queue", queue_for_modules)
    core.provide("downloads.tasks", tasks_for_modules)
    core.provide("downloads.busy", downloads_busy)
    core.provide("downloads.items_last_minutes", items_last_minutes)
    core.provide("downloads.stats", downloads_stats)
    core.restart_probe("downloads", _restart_probe_downloads)
    core.restart_probe("other", _restart_probe_updates)
    core.on_shutdown(downloads_shutdown)
    core.on_start(downloads_start)
