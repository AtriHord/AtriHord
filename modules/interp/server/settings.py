"""The "interpolation" block of config.json and its section on the settings page (core.settings)."""
# Frame interpolation in the video player (Lossless Scaling frame generation
# on the vision worker, vision/vidinterp). The viewer turns it on per device
# and picks a bandwidth cap there; these are the server-side bounds.
DEFAULTS = {
    "enabled": True,
    # The bandwidth caps the player offers, in Mbit/s. 0 is "Max": no cap,
    # the encoder's quality target alone decides (~57 Mbit/s at 4K120).
    "bitrates_mbps": [5, 10, 20, 40, 80, 0],
    # 20 Mbit/s: enough for 1080p120 and a clean 1440p120, a sensible floor
    # for 4K120 on a home connection; LAN viewers pick Max.
    "default_mbps": 20,
    # Highest frame rate to generate, whatever the screen reports.
    "max_output_fps": 240,
    # Resolution the stream is interpolated at, at most.
    "max_height": 2160,
}

FIELDS = [
    {"key": "interpolation.enabled", "type": "bool", "label": "Offer Smooth motion in the video player",
     "help": "In-between frames made on the vision worker. Each viewer turns it on in the player."},
    {"key": "interpolation.bitrates_mbps", "type": "ints", "min": 0, "max": 1000, "unit": "Mbit/s",
     "label": "Bandwidth caps to choose from", "help": "Separated by commas, as the player lists them. 0 = no cap."},
    {"key": "interpolation.default_mbps", "type": "int", "min": 0, "max": 1000, "unit": "Mbit/s",
     "label": "Cap a new viewer starts with", "help": "One of the caps above."},
    {"key": "interpolation.max_output_fps", "type": "int", "min": 30, "max": 480, "unit": "fps",
     "label": "Highest frame rate", "help": "Whatever the screen reports."},
    {"key": "interpolation.max_height", "type": "select", "options": [720, 1080, 1440, 2160, 4320],
     "labels": {"720": "720p", "1080": "1080p", "1440": "1440p", "2160": "2160p (4K)", "4320": "4320p (8K)"},
     "label": "Largest picture", "help": "Bigger videos are scaled down first. A change makes every video's frames again."},
]
