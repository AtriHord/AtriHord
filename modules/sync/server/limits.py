"""Every schedule and limit of the pixiv sync, in one place.

The jobs look a value up here each time they use it (`limits.NAME`, never `from .limits import NAME`). These are the
defaults; which of them the settings page can change, and how far, is in settings.py.

They are chosen to keep the owner's pixiv account safe. The pauses, sessions, rests and back-offs are the owner's "do
not look like a bot" rule: slower is always fine, faster is not.
"""
HOUR = 3600
DAY = 24 * HOUR

# ---- both jobs
FIRST_ACTION_S = 150            # after the start of the server nothing happens for this long
SOLO_WATCH_S = 150              # nobody else may write the state file for this long before the follow job begins (the
                                # old program writes it every minute)
CHECK_AGAIN_S = 5 * 60          # something is missing or in the way (the helper, the old program): look again
FOLLOW_ERROR_WAIT_S = 60        # an error nobody expected: the job is built anew after this (what systemd did)
TAGS_ERROR_WAIT_S = 300
SHUTDOWN_WAIT_S = 3             # the server is stopping: a write in progress gets this long
TICK_S = 60                     # the follow job looks at everything this often

# ---- the helper process (pixiv_helper.py)
HELPER_START_S = 30             # it has to say that it is ready
REQUEST_TIMEOUT_S = 60          # ... and gives pixiv this long to answer
ANSWER_TIMEOUT_S = 75           # no word from the helper for this long: it hangs, and is ended
ANSWER_MAX_BYTES = 64 * 2 ** 20

# ---- the follow job (follow.py)
# pixiv_follow_sync.settings.json may override each of these by its name (not quiet_hours), within settings.py's bounds.
FOLLOW = {
    "enabled": True,
    "backfill_enabled": True,
    "sync_enabled": True,
    # The user's rule: more than this many files already there, no backfill.
    "backfill_threshold": 10,
    # The pause after a download = its duration x gap_ratio, clamped, then
    # stretched by a random 0..gap_jitter so the rhythm is not a clock.
    "gap_ratio": 1.0,
    "gap_jitter": 0.5,
    "backfill_gap_min_s": 20 * 60,
    "backfill_gap_max_s": 4 * HOUR,
    "sync_gap_min_s": 4 * 60,
    "sync_gap_max_s": 1 * HOUR,
    "follows_refresh_s": 7 * DAY,
    "feed_interval_s": DAY,
    "feed_max_pages": 20,
    "sweep_interval_s": 15 * 60,
    "request_gap_s": 3,
    # Free space under which nothing more is downloaded. The backfill of every
    # followed artist is larger than the disk, so this is where it stops.
    "free_floor_backfill_gb": 500,
    "free_floor_sync_gb": 150,
    "max_attempts": 3,
    "retry_after_s": 6 * HOUR,
    # A "complete" artist (next to nothing missing) is synced by artist URL,
    # which fetches everything missing; others work by work.
    "complete_missing_max": 3,
    "complete_missing_share": 0.05,
    # Limits per local day, 0 = none: whole galleries begun, and files that arrived with any download of the sync.
    "galleries_per_day": 0,
    "files_per_day": 0,
    "quiet_hours": None,        # (from, to) in local hours: no request, no new download
}
FOLLOW_BACKOFF_MIN_S = HOUR     # pixiv refused: no reads for this long, doubling ...
FOLLOW_BACKOFF_MAX_S = DAY      # ... up to this, which is also the wait when signed out
LATE_START_S = 30 * 60          # after quiet hours or a day's limit it goes on up to this much later, never on the minute
CUT_OFF_WAIT_S = 15 * 60        # a read that a restart cut off is not repeated earlier than this after it began
FOLLOWS_PAGE = 100              # followed artists per request

# ---- the tag job (tags.py)
TAGS_BATCH = 30                 # works per request, all of one artist
TAGS_GAP = (20, 75)             # seconds between two requests
TAGS_LONG_GAP_CHANCE = 0.1      # ... and this often a longer one: these seconds on top
TAGS_LONG_GAP = (60, 240)
TAGS_SESSION = (6, 14)          # requests before a rest: 6 to 13, the draw is rounded down
TAGS_REST = (25 * 60, 70 * 60)
TAGS_DAILY_CAP = 150            # requests per local day
TAGS_QUIET_HOURS = (2, 8)       # from, to: no request in these local hours
TAGS_QUIET_LOOK_S = 900
TAGS_CAP_LOOK_S = 1800
TAGS_THROTTLE_START_S = 900     # pixiv refused: wait, doubling ...
TAGS_THROTTLE_MAX_S = 4 * HOUR  # ... up to this
TAGS_SESSION_WAIT_S = HOUR      # signed out
TAGS_BUSY_WAIT_S = 300          # a pixiv download runs: look again
TAGS_REINDEX_EVERY_S = HOUR     # read the library again
TAGS_NOTHING_WAIT_S = 1800      # every work has been looked up
TAGS_PAUSED_LOOK_S = 60
TAGS_UNREADABLE_WAIT_S = 300    # the media index cannot be read
