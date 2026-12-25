"""The fields of the music site on the settings page (core.settings). The addresses of the site are core.site_addresses'."""
SITE_FIELDS = [
    {"key": "song_merge.enabled", "type": "bool",
     "label": "Keep one copy of a song downloaded twice", "danger": True,
     "help": "When two files are the same recording (compared by sound, so remixes and edits "
             "stay), the one with the higher audio bitrate stays, under the title without the "
             "artist in it. The other goes to the trash (restorable) and its playlist entries "
             "move to the one that stays."},
]

SONG_COVER_FIELDS = [
    {"key": "song_covers.enabled", "type": "bool",
     "label": "Remake covers that show the wrong frame",
     "help": "A one-off repair for covers taken ten seconds in, which can show an intro or a fade "
             "to black: fetches each video again and takes the cover from a moment chosen for that "
             "video. Weeks of work at the rate below; it carries on across restarts and never runs "
             "while a download does."},
    {"key": "song_covers.scope", "type": "select",
     "options": ["black", "channels", "all"],
     "labels": {"black": "Only covers that are black",
                "channels": "Black covers and the channels below",
                "all": "Every song in the library"},
     "label": "Which songs"},
    {"key": "song_covers.channels", "type": "lines",
     "label": "Channels with an intro",
     "help": "One per line; a folder name in youtube_music/ counts when it starts with this."},
    {"key": "song_covers.songs_per_hour", "type": "int", "min": 1, "max": 240, "unit": "/h",
     "label": "Songs per hour",
     "help": "Each song costs one small download of the whole video (360p) and one of a few seconds "
             "at full size - about 8 MB. Low is the point: this shares YouTube with the downloads."},
    {"key": "song_covers.frame_height", "type": "int", "min": 360, "max": 2160, "unit": "px",
     "label": "Tallest frame to fetch"},
    {"key": "song_covers.min_gain", "type": "float", "min": 0, "max": 1, "step": 0.01,
     "label": "Improvement a new frame needs",
     "help": "How much better the new frame has to look (contrast and brightness, 0-1) before it "
             "replaces the cover. A black cover is replaced whatever this says."},
    {"key": "song_covers.rescan_days", "type": "int", "min": 1, "max": 90, "unit": "days",
     "label": "Look for new songs to fix every"},
    {"key": "song_covers.probe_height", "type": "int", "min": 144, "max": 1080, "unit": "px",
     "label": "Height of the copy that is looked through"},
    {"key": "song_covers.step_seconds", "type": "float", "min": 0.5, "max": 60, "step": 0.5, "unit": "s",
     "label": "Time between two frames looked at"},
    {"key": "song_covers.max_tries", "type": "int", "min": 1, "max": 20,
     "label": "Attempts per song", "help": "After that a song is left alone until a scan is asked for."},
    {"key": "song_covers.min_free_gb", "type": "int", "min": 0, "max": 10000, "unit": "GB",
     "label": "Stop below this much free disk space"},
]
