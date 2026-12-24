"""The fields this module puts on the settings page (core.settings). Their defaults stay in server.py's DEFAULT_CONFIG
(see __init__.py)."""


def pause_fields(categories):
    """The first fields of "Download behaviour"."""
    return [
        {"key": "pipeline_wait_seconds", "type": "map_int", "keys": list(categories),
         "min": 0, "max": 3600, "unit": "s", "label": "Pause between items, per site",
         "help": "Waited after each downloaded item - the main lever against rate limits."},
        {"key": "youtube_playlist_sleep.min_seconds", "type": "int", "min": 0, "max": 3600, "unit": "s",
         "label": "YouTube playlist pause - shortest"},
        {"key": "youtube_playlist_sleep.max_seconds", "type": "int", "min": 0, "max": 7200, "unit": "s",
         "label": "YouTube playlist pause - longest",
         "help": "A random pause in this range between the videos of a playlist or channel. Single videos never wait."},
        {"key": "youtube_playlist_sleep.threshold_count", "type": "int", "min": 0, "max": 10000,
         "label": "Pauses begin after this many videos"},
        {"key": "youtube_playlist_sleep.window_minutes", "type": "int", "min": 1, "max": 1440, "unit": "min",
         "label": "counted over this window"},
    ]


# In "General".
PIPES_FIELD = {"key": "max_displayed_tasks_per_pipe", "type": "int", "min": 1, "max": 50,
               "label": "Tasks listed per pipeline",
               "help": "How many queued tasks each pipeline card shows on the dashboard."}
