"""The "stereo3d" block of config.json and its section on the settings page (core.settings)."""
# Conversion runs on the vision worker (engine.py). On demand: nothing converts until "Convert to 3D", a
# favourite or the VR app asks. Pictures are never resolution-capped.
DEFAULTS = {
    "enabled": True,
    # "" = ~/.cache/atrihord-3d (or MEDIA_3D_CACHE). Never created here, never /data2 or the app dir.
    "cache_dir": "",
    "cache_max_gb": 150,
    # Videos only: the longer side of each eye, in pixels (2160 = the headset panel).
    "max_eye_long_side": 2160,
    "divergence": 2.0,
    "convergence": 0.5,
    # Bitrate cap of the side-by-side stream by eye resolution.
    "mbps_1080": 30,
    "mbps_1440": 50,
    "mbps_2160": 80,
    # Favourites of admins are converted in the background (hook and backfill: later phase).
    "favorites_auto": True,
    "favorites_backfill_days": 7,
    # Folders whose videos and pictures are all converted and never leave the cache - one per
    # line, "Downloads / youtube/Some channel" or a bare path for every library.
    "permanent_folders": [],
    "max_attempts": 2,
    # The VR app asks for 3D when it opens a picture/video without one (POST /api/media/3d/view):
    # view_auto off = never; view_auto_admin_only = only admins' views count.
    "view_auto": True,
    "view_auto_admin_only": False,
    # Queued "viewing" items per user; a newer view demotes the oldest to the manual lane.
    "viewing_max_per_user": 3
}

FIELDS = [
    {"key": "stereo3d.enabled", "type": "bool", "label": "Allow 3D conversion",
     "help": "Videos and pictures become side-by-side 3D (plus a depth map) on the vision worker, one job at "
             "a time, when its GPU is free. Nothing converts on its own: admins start it with Convert to 3D."},
    {"key": "stereo3d.cache_max_gb", "type": "int", "min": 10, "max": 5000, "unit": "GB",
     "label": "3D cache size limit",
     "help": "Over this, the least recently watched conversions go first; favourites of admins last."},
    {"key": "stereo3d.max_eye_long_side", "type": "select", "options": [1440, 2160, 2560, 3840],
     "labels": {"1440": "1440 px", "2160": "2160 px (the headset panel)", "2560": "2560 px", "3840": "3840 px"},
     "label": "Largest video, per eye (long side)",
     "help": "Videos only: a bigger source is scaled down to this on its longer side. Pictures are never "
             "scaled, so they stay zoomable. A change re-converts a video on its next request."},
    {"key": "stereo3d.divergence", "type": "float", "min": 1, "max": 5, "step": 0.1,
     "label": "3D strength (divergence)",
     "help": "How far the eyes' views are pushed apart. A change re-converts a file on its next request."},
    {"key": "stereo3d.convergence", "type": "float", "min": 0, "max": 1, "step": 0.05,
     "label": "Screen depth (convergence)",
     "help": "Which depth sits on the screen plane. A change re-converts a file on its next request."},
    {"key": "stereo3d.mbps_1080", "type": "int", "min": 5, "max": 300, "unit": "Mbit/s",
     "label": "Video bitrate cap, 1080p eyes"},
    {"key": "stereo3d.mbps_1440", "type": "int", "min": 5, "max": 300, "unit": "Mbit/s",
     "label": "Video bitrate cap, 1440p eyes"},
    {"key": "stereo3d.mbps_2160", "type": "int", "min": 5, "max": 300, "unit": "Mbit/s",
     "label": "Video bitrate cap, 2160p eyes",
     "help": "Between these sizes the cap follows the eye's pixel count."},
    {"key": "stereo3d.favorites_auto", "type": "bool", "label": "Prepare new favourites",
     "help": "An admin's favourite video or picture is queued for conversion behind manual requests."},
    {"key": "stereo3d.favorites_backfill_days", "type": "int", "min": 0, "max": 3650, "unit": "days",
     "label": "Prepare favourites from the last",
     "help": "Existing favourites this recent are queued too, newest first. 0 = only new ones."},
    {"key": "stereo3d.permanent_folders", "type": "lines",
     "label": "Permanent 3D folders",
     "help": "One folder per line, as the info panel names it (Downloads / youtube/Some channel), or just "
             "the path to count it in every library. Every video and picture in these folders and their "
             "subfolders is converted in the background, newest first, behind your own requests, and is "
             "never evicted - so the cache size above has to hold them. New files are picked up within "
             "the hour."},
    {"key": "stereo3d.view_auto", "type": "bool", "label": "Convert what is viewed in VR",
     "help": "Opening a picture or video in the VR app that has no 3D version queues it ahead of manual "
             "requests and favourites; the next visit is 3D. The 2D site never does this."},
    {"key": "stereo3d.view_auto_admin_only", "type": "bool", "label": "Only admins' views convert",
     "help": "Off = every signed-in user (guests included) who can see the file triggers the conversion."},
    {"key": "stereo3d.viewing_max_per_user", "type": "int", "min": 1, "max": 20,
     "label": "Items one user can have queued as viewed",
     "help": "A newer view beyond this moves that user's oldest to the manual lane (a lost leave)."},
    {"key": "stereo3d.max_attempts", "type": "int", "min": 1, "max": 10,
     "label": "Attempts before an item is marked failed"},
    {"key": "stereo3d.cache_dir", "type": "text", "label": "3D cache folder",
     "help": "Empty = ~/.cache/atrihord-3d (or $MEDIA_3D_CACHE). The folder must already exist; it is never created "
             "and never falls back to another disk."},
]
