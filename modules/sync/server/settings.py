"""What of limits.py can be set, how far, and which value holds.

A value can stand in three places. The settings page (config.json "pixiv_sync") wins over the follow job's old settings
file (pixiv_follow_sync.settings.json), and that over limits.py. What nobody set is not written into config.json: the
page shows what holds, whichever place it comes from.

The bounds keep the pixiv account safe. The server refuses what is outside them when the page saves; a config.json or a
settings file that was edited by hand is held to them here, each time a value is used. The pauses between requests, the
sessions, the rests and the back-offs cannot be set at all.
"""
import math
import re
import time

from . import limits
from .limits import DAY, HOUR

SPEEDS = {"slow": (1 * HOUR, 8 * HOUR)}         # the pause after a whole gallery, from and to; "normal" is limits.FOLLOW's
TAGS_QUIET_AT_LEAST_H = 4
FILES_AT_LEAST = 50             # a smaller limit would be over with the first gallery of the day

# name on the page -> (key in limits.FOLLOW, seconds in one)
FOLLOW_KEYS = {"feed_every_h": ("feed_interval_s", HOUR), "follows_every_d": ("follows_refresh_s", DAY),
               "backfill_threshold": ("backfill_threshold", 1), "galleries_per_day": ("galleries_per_day", 1),
               "files_per_day": ("files_per_day", 1), "free_sync_gb": ("free_floor_sync_gb", 1),
               "free_backfill_gb": ("free_floor_backfill_gb", 1)}
# name on the page -> (least, most)
BOUNDS = {"artists_per_day": (10, 144), "feed_every_h": (12, 7 * 24), "follows_every_d": (1, 30),
          "backfill_threshold": (0, 100), "galleries_per_day": (0, 20), "files_per_day": (0, 20000),
          "free_sync_gb": (50, 100000), "free_backfill_gb": (50, 100000), "tag_requests_per_day": (10, 180)}


def _number(name, label, text, unit=None):
    low, high = BOUNDS[name]
    field = {"key": "pixiv_sync." + name, "type": "int", "label": label, "min": low, "max": high, "help": text}
    return dict(field, unit=unit) if unit else field


FIELDS = [
    _number("artists_per_day", "Followed artists checked per day",
            "One request to pixiv each, spread evenly over the day. 10 to 144: more could get the account limited or "
            "banned. The status below says how long a round of all artists takes.", "artists"),
    _number("feed_every_h", "Read pixiv's page of new works every",
            "It lists the new works of all followed artists. At least 12 hours, at most 168 (a week).", "hours"),
    _number("follows_every_d", "Read the list of followed artists every",
            "Finds artists you have followed or left since. 1 to 30 days.", "days"),
    {"key": "pixiv_sync.backfill_speed", "type": "select", "label": "Speed of the whole galleries",
     "options": ["normal", "slow"], "labels": {"normal": "Normal: a pause of 20 minutes to 4 hours after each",
                                               "slow": "Slow: a pause of 1 to 8 hours after each"},
     "help": "The pause is as long as the download took, within these limits, and up to half as long again. There is "
             "nothing faster, for the account's sake. A change holds from the next pause on."},
    _number("backfill_threshold", "Whole galleries only of artists with at most",
            "Files that were here when the sync first saw the artist. A change also counts for artists already on the "
            "list; a gallery that was finished, given up or stopped by hand is not fetched again. 0 to 100.", "files here"),
    _number("galleries_per_day", "Whole galleries per day",
            "0 = no limit, at most 20. Each one begun counts, also one that fails. A day is from midnight to midnight.",
            "galleries"),
    _number("files_per_day", "New files per day",
            "0 = no limit, else 50 to 20,000. For everything the sync downloads, new works and whole galleries; not for "
            "your own downloads. Counted when a download ends: a gallery that has begun runs to its end, so a day can "
            "bring more, and after it nothing begins until the next day.", "files"),
    _number("free_sync_gb", "Download new works only while this much is free", "At least 50 GB.", "GB"),
    _number("free_backfill_gb", "Download whole galleries only while this much is free",
            "At least 50 GB, and not less than for new works.", "GB"),
    {"key": "pixiv_sync.follow_quiet_from", "type": "time", "label": "Quiet hours of the downloads, from",
     "help": "No request and no new download between these times; a running download goes on. They may go past "
             "midnight. Both empty = none."},
    {"key": "pixiv_sync.follow_quiet_to", "type": "time", "label": "... to"},
    _number("tag_requests_per_day", "Requests for tags per day",
            "One request reads up to %d works of one artist. 10 to 180: the pauses between requests allow no more, and "
            "they cannot be shortened." % limits.TAGS_BATCH, "requests"),
    {"key": "pixiv_sync.tag_quiet_from", "type": "time", "label": "Quiet hours of the tags, from",
     "help": "No request for tags between these times. At least 4 hours, for the account's sake. They may go past midnight."},
    {"key": "pixiv_sync.tag_quiet_to", "type": "time", "label": "... to"},
]
NAMES = tuple(field["key"].split(".", 1)[1] for field in FIELDS)


# ------------------------------------------------------------ hours of the day

def hour(text):
    """"02:30" -> 2.5, None for anything else."""
    match = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", text) if isinstance(text, str) else None
    return int(match[1]) + int(match[2]) / 60 if match else None


def clock(hours):
    minutes = round(hours * 60)
    return "%02d:%02d" % (minutes // 60, minutes % 60)


def within(hours, at):
    """Is the time `at` inside (from, to), hours of the local day? They may go past midnight. None: never."""
    if not hours:
        return False
    local = time.localtime(at)
    now = local.tm_hour + local.tm_min / 60
    begin, end = hours
    return begin <= now < end if begin <= end else now >= begin or now < end


def _quiet(page, which, usual, least=0.0):
    """(from, to) as set on the page; None when neither is, or when they are what the page would not have taken. The page
    saves only what was changed, so one of the two may be missing: it is still the `usual` one."""
    names = [which + "_quiet_from", which + "_quiet_to"]
    if not any(name in page for name in names):
        return None
    begin, end = (hour(page[name]) if name in page else usual[i] if usual else None for i, name in enumerate(names))
    if begin is None or end is None or begin == end or (end - begin) % 24 < least:
        return None
    return begin, end


# ------------------------------------------------------------ which value holds

def _set(page, name):
    """The number set on the page, inside its bounds; None when there is none."""
    value = page.get(name)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    low, high = BOUNDS[name]
    return min(high, max(low, value))


def _file_bounds():
    """{key of limits.FOLLOW: (least, most)} for the settings file. Slower than the page allows is fine there; what the
    page does not offer may only be slower than limits.py."""
    out = {key: (BOUNDS[name][0] * unit, math.inf) for name, (key, unit) in FOLLOW_KEYS.items()}
    out["sweep_interval_s"] = (DAY / BOUNDS["artists_per_day"][1], math.inf)
    out["backfill_threshold"] = BOUNDS["backfill_threshold"]
    for key in ("gap_ratio", "gap_jitter", "backfill_gap_min_s", "backfill_gap_max_s", "sync_gap_min_s", "sync_gap_max_s",
                "request_gap_s", "retry_after_s"):
        out[key] = (limits.FOLLOW[key], math.inf)
    for key in ("max_attempts", "feed_max_pages"):
        out[key] = (1, limits.FOLLOW[key])
    out["complete_missing_max"] = (0, math.inf)
    out["complete_missing_share"] = (0, 1)
    return out


def for_follow(page, own=None):
    """What holds for the follow job: limits.FOLLOW, over it `own` (the settings file), over it the page.
    "file_notes" says what of the file holds, and what of it does not."""
    s, notes = dict(limits.FOLLOW), []
    bounds = _file_bounds()
    from_file = {}
    for key, value in (own or {}).items():
        if key in ("enabled", "sync_enabled", "backfill_enabled"):
            s[key] = value
        elif key in bounds:
            low, high = bounds[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                notes.append("%s is no number, %g holds" % (key, s[key]))
                continue
            held = min(high, max(low, value))
            if key in ("max_attempts", "feed_max_pages"):
                held = int(held)
            from_file[key] = "%s %g%s" % (key, held, "" if held == value else " (%g is not allowed)" % value)
            s[key] = held
    for name, (key, unit) in FOLLOW_KEYS.items():
        value = _set(page, name)
        if value is not None:
            s[key] = value * unit
            from_file.pop(key, None)
    artists = _set(page, "artists_per_day")
    if artists is not None:
        s["sweep_interval_s"] = DAY / artists
        from_file.pop("sweep_interval_s", None)
    speed = page.get("backfill_speed")
    if speed in ("normal", *SPEEDS):
        s["backfill_gap_min_s"], s["backfill_gap_max_s"] = SPEEDS.get(speed) or (
            limits.FOLLOW["backfill_gap_min_s"], limits.FOLLOW["backfill_gap_max_s"])
        from_file.pop("backfill_gap_min_s", None)
        from_file.pop("backfill_gap_max_s", None)
    if "follow_quiet_from" in page or "follow_quiet_to" in page:
        s["quiet_hours"] = _quiet(page, "follow", limits.FOLLOW["quiet_hours"])
    s["file_notes"] = list(from_file.values()) + notes
    return s


def for_tags(page):
    """{name: value} for tags.Pacer: what holds instead of limits.TAGS_<NAME>."""
    out = {}
    requests, hours = _set(page, "tag_requests_per_day"), _quiet(
        page, "tag", limits.TAGS_QUIET_HOURS, TAGS_QUIET_AT_LEAST_H)
    if requests is not None:
        out["daily_cap"] = requests
    if hours is not None:
        out["quiet_hours"] = hours
    return out


def shown(page, own=None):
    """{name: value} of every field, as it holds now."""
    s, t = for_follow(page, own), for_tags(page)
    out = {name: round(s[key] / unit) for name, (key, unit) in FOLLOW_KEYS.items()}
    out["artists_per_day"] = round(DAY / s["sweep_interval_s"])
    out["backfill_speed"] = "slow" if s["backfill_gap_min_s"] >= SPEEDS["slow"][0] else "normal"
    out["tag_requests_per_day"] = t.get("daily_cap", limits.TAGS_DAILY_CAP)
    for which, hours in (("follow", s["quiet_hours"]), ("tag", t.get("quiet_hours", limits.TAGS_QUIET_HOURS))):
        out[which + "_quiet_from"], out[which + "_quiet_to"] = map(clock, hours) if hours else ("", "")
    return out


# ------------------------------------------------------------ what the page may save

def problems(new, now):
    """{name: what is wrong} about `new`, the values being saved, which the page's own bounds have passed. `now` is
    shown(): what stays as it is counts too."""
    out = {}

    def value(name):
        return new.get(name, now[name])

    def say(names, text):
        for name in names:
            if name in new:
                out.setdefault(name, text)

    if 0 < new.get("files_per_day", 0) < FILES_AT_LEAST:
        say(["files_per_day"], "0 for no limit, or at least %d" % FILES_AT_LEAST)
    if value("free_backfill_gb") < value("free_sync_gb"):
        say(["free_backfill_gb"], "not less than for new works (%d GB)" % value("free_sync_gb"))
        if "free_backfill_gb" not in new:
            say(["free_sync_gb"], "not more than for whole galleries (%d GB)" % value("free_backfill_gb"))
    for which, least in (("follow", 0), ("tag", TAGS_QUIET_AT_LEAST_H)):
        names = [which + "_quiet_from", which + "_quiet_to"]
        begin, end = (hour(value(name)) for name in names)
        if begin is None and end is None:
            if least:
                say(names, "at least %d hours: they keep the account safe" % least)
        elif begin is None or end is None:
            say(names, "both times" + ("" if least else ", or none"))
        elif begin == end:
            say(names, "two different times")
        elif (end - begin) % 24 < least:
            say(names, "at least %d hours from the first to the second: they keep the account safe" % least)
    return out


# ------------------------------------------------------------ the pace, in words

def _span(seconds):
    if seconds < 2 * HOUR:
        return "%d min" % round(seconds / 60)
    return "%g h" % round(seconds / HOUR, 1) if seconds < 2 * DAY else "%g days" % round(seconds / DAY, 1)


def quiet_text(hours):
    return "quiet hours: %s to %s" % tuple(map(clock, hours)) if hours else "no quiet hours"


def follow_pace(s, artists=None):
    """Lines for the status. artists: how many are checked in turn."""
    every, reads = s["sweep_interval_s"], []
    if artists:
        reads.append("a round of %s artists takes about %s" % (f"{artists:,}", _span(max(DAY, artists * every))))
    reads.append("page of new works every %s" % _span(s["feed_interval_s"]))
    reads.append("list of followed artists every %s" % _span(s["follows_refresh_s"]))
    return ["pace: one artist every %s (%d a day); " % (_span(every), round(DAY / every)) + "; ".join(reads),
            "after a whole gallery a pause of %s to %s, after new works of %s to %s; %s"
            % (*(_span(s[key]) for key in ("backfill_gap_min_s", "backfill_gap_max_s", "sync_gap_min_s", "sync_gap_max_s")),
               quiet_text(s["quiet_hours"])),
            "limits per day: %s, %s" % (_limit(s["galleries_per_day"], "whole galleries"), _limit(s["files_per_day"], "new files"))]


def _limit(number, what):
    return f"{number:,} {what}" if number else f"any number of {what}"


def tags_pace(t):
    cap, hours = t.get("daily_cap", limits.TAGS_DAILY_CAP), t.get("quiet_hours", limits.TAGS_QUIET_HOURS)
    return [f"pace: at most {cap:,} requests a day, up to {cap * limits.TAGS_BATCH:,} works; {quiet_text(hours)}"]
