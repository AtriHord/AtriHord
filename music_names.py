"""How the library's songs and videos are named, and which links are YouTube Music playlists: what both the downloads and
the music module (modules/music) have to agree on.
"""
import re

AUDIO_EXTS = (".opus", ".m4a", ".mka", ".mp3", ".ogg", ".oga", ".flac", ".wav", ".aac", ".weba")
VIDEO_EXTS = (".mp4", ".webm", ".mkv", ".mov", ".m4v", ".avi")
NAME_ID_RE = re.compile(r"\s*\[([A-Za-z0-9_-]{11})\]")
LIST_ID_RE = re.compile(r"[?&]list=([A-Za-z0-9_-]+)")


def is_audio(name):
    return name.lower().endswith(AUDIO_EXTS)


def is_video(name):
    return name.lower().endswith(VIDEO_EXTS)


def playlist_url_ok(url):
    """A YouTube (Music) playlist or album link: what a sync can download."""
    url = (url or "").strip()
    return bool(re.match(r"^https://(music\.|www\.|m\.)?youtube\.com/", url)) and bool(LIST_ID_RE.search(url))


def sync_url(url):
    """The link a sync downloads: a YouTube or YouTube Music playlist or album
    link, always as music.youtube.com - only a music.youtube.com download is
    turned into songs (maybe_spawn_youtube_music_extraction). None when it is
    not a playlist link."""
    if not playlist_url_ok(url):
        return None
    return "https://music.youtube.com/playlist?list=" + LIST_ID_RE.search(url).group(1)
