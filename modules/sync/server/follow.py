"""Downloads the pixiv artists the account follows, slowly, forever.

Two halves, one job (runner.py runs it as a thread of the server):

  BACKFILL  once per followed artist: if the library holds 10 or fewer of their
            files, their whole gallery is downloaded. The artists go one at a
            time, with a long pause after each (at least as long as the download
            took, at least 20 minutes). The backfill takes months, not hours.
  SYNC      from then on, their new works. A daily read of pixiv's "new from
            followed artists" feed, plus a slow sweep that checks one artist
            every 15 minutes (a full round of about 4,300 artists takes about
            six weeks), queue whatever is missing. Nothing here is real-time,
            on purpose.

It downloads nothing itself. Every download is an ordinary AtriHord task of the
downloads module, so it runs in the pixiv pipeline like a pasted URL: it shows
in the UI, it survives a server restart (which requeues it under the same id),
and PixivUtil2's database keeps what was banned out. A user's own pixiv tasks go
first: nothing is submitted while another pixiv task is queued or running.

Its own reads of pixiv (the follow list, the feed, one artist's work ids) happen
only while no download of its own is running.

Everything it knows is in pixiv_follow_sync.json, written atomically after
every step, so a reboot or a restart continues where it stopped - including a
download that was in flight, and the day's counts. Settings: settings.py (the
settings page, then pixiv_follow_sync.settings.json, then limits.FOLLOW). A file named
pixiv_follow_sync.pause next to it pauses everything, including new submissions
(a running download finishes).

Was a program of its own, pixiv_follow_sync.py; the files are where they were.
"""
import contextlib
import json
import os
import random
import re
import shutil
import sqlite3
import tempfile
import time

from . import limits, settings
from .limits import DAY, HOUR
from .pixiv import NotReady, PixivError
from .downloads import QueueError

# Sidecars PixivUtil2 writes next to a work; they are not items.
SIDECAR_EXT = {".js", ".json", ".txt", ".html", ".htm", ".ini", ".part"}
FOLDER_ID = re.compile(r"\((\d+)\)\s*$")
EVENTS_KEPT = 200
DAYS_KEPT = 8


class ChangedByAnother(NotReady):
    """Somebody else wrote the state file since this job read or wrote it last. It is left as it is."""


def settings_file(path, log=print):
    """What pixiv_follow_sync.settings.json says; {} without one."""
    try:
        with open(path, encoding="utf-8") as f:
            own = json.load(f)
        if not isinstance(own, dict):
            raise ValueError("not a JSON object")
        return own
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        log(f"settings file unreadable, not used: {exc}")
    return {}


def write_json_atomic(path, data):
    # In one piece: json.dump() writes a large state in thousands of small ones, and holds Python's lock for it.
    text = json.dumps(data, ensure_ascii=False)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".pfs-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def written(path):
    """What tells one version of a file from the next; None when there is none."""
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    return st.st_mtime_ns, st.st_size, st.st_ino


# ------------------------------------------------------------- library

class Library:
    """What is already here: files on disk, and PixivUtil2's own record."""

    def __init__(self, pixiv_dir, db_path):
        self.pixiv_dir = pixiv_dir
        self.db_path = db_path

    def folders(self):
        """member_id -> [folder]. An artist who renamed has several
        "Name (id)" folders; all of them count."""
        out = {}
        try:
            with os.scandir(self.pixiv_dir) as it:
                for e in it:
                    m = FOLDER_ID.search(e.name)
                    if m and e.is_dir(follow_symlinks=False) and not e.name.startswith("."):
                        out.setdefault(m.group(1), []).append(e.path)
        except FileNotFoundError:
            pass
        return out

    def files_on_disk(self, member_id, folders=None):
        folders = self.folders() if folders is None else folders
        n = 0
        for d in folders.get(str(member_id), []):
            for root, dirs, files in os.walk(d):
                dirs[:] = [x for x in dirs if not x.startswith(".")]
                for name in files:
                    if name.startswith(".") or os.path.splitext(name)[1].lower() in SIDECAR_EXT:
                        continue
                    try:
                        # 0 bytes = a ban's tombstone, not an item.
                        if os.path.getsize(os.path.join(root, name)) > 0:
                            n += 1
                    except OSError:
                        pass
        return n

    def known_ids(self, member_id):
        """Work ids PixivUtil2 has a record of: downloaded, or deleted with a
        ban (the row is what keeps a banned work out)."""
        if not os.path.exists(self.db_path):
            return set()
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=30)
        try:
            return {r[0] for r in conn.execute(
                "SELECT image_id FROM pixiv_master_image WHERE member_id = ?", (int(member_id),))}
        finally:
            conn.close()

    def free_gb(self):
        return shutil.disk_usage(self.pixiv_dir).free / 1e9


# ---------------------------------------------------------------- sync

def fresh_state():
    return {
        "version": 1,
        "follows": {},          # member_id -> see enroll()
        "order": [],            # member ids, pixiv's follow order
        "follows_refreshed_at": 0,
        "feed_checked_at": 0,
        "feed_seen_max": 0,
        "sweep_at": 0,
        "sync_queue": {},       # member_id -> [work ids]
        "inflight": None,
        "next_submit_at": 0,
        "pixiv_backoff_until": 0,
        "pixiv_backoff_s": 0,
        "blocked": None,        # why nothing is happening, for status
        "events": [],
        "reading_since": 0,     # a read of pixiv has begun and not ended
        "daily": {},            # local day -> {"galleries", "files"}, the last DAYS_KEPT days
        "late": {},             # what a limit or quiet hours stopped -> not before this time
        "threshold": None,      # the backfill_threshold the artists were last divided by
    }


class Sync:
    """What to read and what to download next. tick() looks once; runner.py calls it every minute.

    switches()  (new works, backfill) as set on the settings page
    page()      {name: value} of what else is set there (settings.py)
    hold()      returns when a new download may be started (not while a safe restart drains)
    step()      a context for "queue the download and note it" and for a write: the server does not stop in between.
                One may be inside another
    sleep(s)    a wait that ends early, by raising Stopped, when the job is switched off or the server stops"""

    def __init__(self, state_file, settings_file, pause_file, pixiv, server, library, clock=time.time,
                 sleep=time.sleep, switches=lambda: (True, True), hold=lambda: None, step=contextlib.nullcontext,
                 log=print, page=dict):
        self.state_file = state_file
        self.settings_file = settings_file
        self.pause_file = pause_file
        self.clock = clock
        self.sleep = sleep
        self.switches = switches
        self.hold = hold
        self.step = step
        self.log = log
        self.page = page
        self.s = self.settings()
        self.pixiv = pixiv
        self.server = server
        self.library = library
        self.state = self._load()

    def settings(self):
        s = settings.for_follow(self.page(), settings_file(self.settings_file, self.log))
        new_works, backfill = self.switches()
        s["switched_on"] = new_works or backfill
        # Switched on, on the settings page, and off in the file: said there, or nobody would know why.
        s["off_in_file"] = [what for on, key, what in ((new_works, "sync_enabled", "new works"),
                                                       (backfill, "backfill_enabled", "whole galleries"))
                            if on and not s[key]]
        s["sync_enabled"] = bool(s["sync_enabled"] and new_works)
        s["backfill_enabled"] = bool(s["backfill_enabled"] and backfill)
        return s

    # --- state
    def _load(self):
        """The state file as it is now. One that cannot be read raises: it is never replaced by an empty state."""
        self.seen = written(self.state_file)
        try:
            with open(self.state_file, encoding="utf-8") as f:
                st = json.load(f)
        except FileNotFoundError:
            return fresh_state()
        if not isinstance(st, dict):
            raise ValueError(f"{os.path.basename(self.state_file)} does not hold the state of the sync")
        base = fresh_state()
        base.update(st)
        busy = (base["inflight"] or {}).get("member")
        for mid, f in base["follows"].items():
            if f.get("backfill") == "running" and mid != busy:
                f["backfill"] = "pending"
        return base

    def untouched(self):
        if written(self.state_file) != self.seen:
            raise ChangedByAnother(f"{os.path.basename(self.state_file)} was changed by somebody else")

    def save(self):
        with self.step():
            self.untouched()
            write_json_atomic(self.state_file, self.state)
            self.seen = written(self.state_file)

    def event(self, msg):
        self.log(msg)
        ev = self.state["events"]
        ev.append([int(self.clock()), msg])
        del ev[:-EVENTS_KEPT]

    def block(self, why):
        if self.state.get("blocked") != why:
            self.state["blocked"] = why
            if why:
                self.event("waiting: " + why)

    # --- the loop
    def tick(self):
        self.s = self.settings()
        now = self.clock()
        if self.state["inflight"]:
            self.poll_inflight(now)
            if self.state["inflight"]:
                return self.save()
        if not self.s["enabled"] or os.path.exists(self.pause_file):
            self.block("paused")
            return self.save()
        if not self.s["switched_on"]:       # it was only still running for the download that has now ended
            self.block("switched off")
            return self.save()
        hours, late = self.s["quiet_hours"], self.state["late"]
        if settings.within(hours, now):
            late["quiet"] = self.a_little_later(now)
            self.block(f"quiet hours until {settings.clock(hours[1])}, or a little later")
            return self.save()
        if hours and self.not_yet("quiet", now):
            return self.save()
        if self.state["blocked"] in ("paused", "switched off") or (self.state["blocked"] or "").startswith("quiet hours"):
            self.block(None)
        self.divide()
        try:
            if now >= self.state["pixiv_backoff_until"] and not self.cut_off(now):
                # One pixiv read job per tick, and never during a download.
                if self.read_job(now):
                    self.state["pixiv_backoff_s"] = 0
                    self.state["reading_since"] = 0
                    return self.save()
        except PixivError as exc:
            self.pixiv_failed(now, exc)
            self.state["reading_since"] = 0
            return self.save()
        self.maybe_submit(now)
        self.save()

    # --- quiet hours and the limits of a day
    def a_little_later(self, now):
        """Drawn anew at every look while something is stopped, so the last draw decides when it goes on: at another
        minute every day."""
        return now + limits.TICK_S + random.random() * limits.LATE_START_S

    def not_yet(self, what, now):
        return 0 < self.state["late"].get(what, 0) - now <= limits.TICK_S + limits.LATE_START_S

    def used(self, now):
        """{"galleries", "files"} of this local day. Counted whether there is a limit or not, so one that is set or
        changed in the middle of a day finds what the day has already brought."""
        return {"galleries": 0, "files": 0, **self.state["daily"].get(day(now), {})}

    def count(self, now, **more):
        days = self.state["daily"]
        days[day(now)] = {what: n + more.get(what, 0) for what, n in self.used(now).items()}
        for old in sorted(days)[:-DAYS_KEPT]:
            del days[old]

    def limit_reached(self, what, now):
        """Why nothing more may begin today, or None."""
        most, n = self.s[what + "_per_day"], self.used(now)[what]
        name = "whole galleries" if what == "galleries" else "new files"
        if most and n >= most:
            self.state["late"][what] = self.a_little_later(now)
            return f"the day's limit is reached: {n:,} of {most:,} {name}"
        if most and self.not_yet(what, now):
            return f"the day's limit of {name} was reached; it goes on within {limits.LATE_START_S // 60} min"
        return None

    def divide(self):
        """backfill_threshold was changed: who was put on the wrong side of it by enroll() changes over. Decided by the
        files that were here then; what has been fetched, given up or stopped by hand stays as it is."""
        st, most = self.state, self.s["backfill_threshold"]
        before = st["threshold"]
        if before is None:              # a state from before this was noted: divided by what held without the page
            before = settings.for_follow({}, settings_file(self.settings_file, self.log))["backfill_threshold"]
        st["threshold"] = most
        if before == most:
            return
        more = less = 0
        for f in st["follows"].values():
            files = f.get("files_at_enroll")
            if files is None:
                continue
            if f["backfill"] == "skipped" and files <= most:
                # mode and baseline stay: they are needed again if the threshold goes back.
                f.update(backfill="pending", attempts=0, retry_at=0)
                more += 1
            elif f["backfill"] == "pending" and files > most:
                f.update(backfill="skipped", attempts=0, retry_at=0)
                if f["checked_at"] <= 0:        # never examined: the sweep does it, as after enroll()
                    f["mode"] = None
                less += 1
        self.event(f"whole galleries now of artists with at most {most} files (before: {before}): "
                   f"{more} artists more, {less} fewer")

    def cut_off(self, now):
        """A read began and its end was never saved: the server stopped in it. Not again at once, or a server that
        keeps restarting would ask pixiv at every start."""
        return 0 <= now - self.state["reading_since"] < limits.CUT_OFF_WAIT_S

    def read_begins(self):
        """Called right before a request goes out: noted on the disk first."""
        if not self.state["reading_since"] or not self.cut_off(self.clock()):
            self.state["reading_since"] = self.clock()
            self.save()

    def pixiv_failed(self, now, exc):
        if exc.kind == "session":
            wait = limits.FOLLOW_BACKOFF_MAX_S
            self.block("pixiv session not signed in - refresh the cookie in PixivUtil2/config.ini")
        else:
            least = limits.FOLLOW_BACKOFF_MIN_S
            wait = min(limits.FOLLOW_BACKOFF_MAX_S, max(least, 2 * (self.state["pixiv_backoff_s"] or least // 2)))
        self.state["pixiv_backoff_s"] = wait
        self.state["pixiv_backoff_until"] = now + wait
        self.event(f"pixiv read failed ({exc.kind}: {exc}); no pixiv reads for {wait // 60} min")

    def read_job(self, now):
        st, s = self.state, self.s
        if now - st["follows_refreshed_at"] >= s["follows_refresh_s"]:
            self.refresh_follows(now)
            return True
        if not st["follows"]:
            return False
        if s["sync_enabled"] and now - st["feed_checked_at"] >= s["feed_interval_s"]:
            self.read_feed(now)
            return True
        if s["sync_enabled"] and now - st["sweep_at"] >= s["sweep_interval_s"]:
            st["sweep_at"] = now
            mid = self.next_to_sweep()
            if mid:
                self.check_artist(mid, now)
                return True
        return False

    # --- follow list
    def refresh_follows(self, now):
        st = self.state
        listed = self.pixiv.following(self.s["request_gap_s"])
        folders = self.library.folders()
        added = 0
        ids = []
        for mid, name in listed:
            ids.append(mid)
            f = st["follows"].get(mid)
            if f is None:
                st["follows"][mid] = self.enroll(mid, name, now, folders)
                added += 1
            else:
                f["name"] = name or f.get("name")
                f.pop("unfollowed_at", None)
        gone = 0
        current = set(ids)
        for mid, f in st["follows"].items():
            if mid not in current and not f.get("unfollowed_at"):
                f["unfollowed_at"] = now
                gone += 1
        st["order"] = ids
        st["follows_refreshed_at"] = now
        pending = sum(1 for m in ids if st["follows"][m]["backfill"] == "pending")
        self.event(f"follow list: {len(ids)} artists, {added} new, {gone} unfollowed; "
                   f"{pending} waiting for their backfill")

    def enroll(self, mid, name, now, folders):
        """A newly seen follow. The backfill decision needs only the disk: over
        the threshold, the artist is left alone until the sweep has examined
        them (their ids against PixivUtil2's record)."""
        n = self.library.files_on_disk(mid, folders)
        over = n > self.s["backfill_threshold"]
        return {
            "name": name,
            "followed_seen_at": now,
            "files_at_enroll": n,
            "backfill": "skipped" if over else "pending",
            # member: synced by artist URL (fetches everything missing);
            # artwork: by work URL, only ids above `baseline`.
            "mode": None if over else "member",
            "baseline": 0,
            "checked_at": 0,
            "attempts": 0,
            "retry_at": 0,
        }

    # --- examining one artist
    def check_artist(self, mid, now):
        f = self.state["follows"][mid]
        try:
            ids = self.pixiv.work_ids(mid)
        except PixivError as exc:
            if exc.kind != "gone":
                raise
            f["checked_at"] = now
            f["gone"] = str(exc)
            self.event(f"{self.label(mid)}: not available on pixiv ({exc}); skipped")
            return
        f.pop("gone", None)
        f["checked_at"] = now
        known = self.library.known_ids(mid)
        if f["mode"] is None:
            missing = ids - known
            limit = max(self.s["complete_missing_max"], int(len(ids) * self.s["complete_missing_share"]))
            if len(missing) <= limit:
                f["mode"], f["baseline"] = "member", 0
            else:
                # Already partly here and not backfilled, by the user's rule:
                # from now on, only what is new.
                f["mode"], f["baseline"] = "artwork", max(ids) if ids else 0
            self.event(f"{self.label(mid)}: {len(ids)} works on pixiv, {len(missing)} not here; "
                       f"synced by {'artist' if f['mode'] == 'member' else 'work, new ones only'}")
        if f["backfill"] == "pending":
            return
        new = sorted(i for i in ids if i > f["baseline"] and i not in known)
        if new:
            self.enqueue(mid, new)

    def next_to_sweep(self):
        """Never-examined artists over the threshold first (they have no sync
        mode yet), then whoever was checked longest ago. Artists still waiting
        for their backfill are left out: it will fetch everything anyway."""
        best, best_key = None, None
        for mid in self.state["order"]:
            f = self.state["follows"].get(mid)
            if not f or f.get("unfollowed_at") or f["backfill"] in ("pending", "running"):
                continue
            key = (f["mode"] is not None, f["checked_at"])
            if best_key is None or key < best_key:
                best, best_key = mid, key
        return best

    # --- the feed
    def read_feed(self, now):
        st = self.state
        seen = st["feed_seen_max"]
        top, queued, examine = seen, 0, 0
        for page in range(1, self.s["feed_max_pages"] + 1):
            items, last = self.pixiv.feed_page(page)
            older = False
            for wid, mid in items:
                top = max(top, wid)
                if wid <= seen:
                    older = True
                    continue
                f = st["follows"].get(mid)
                if not f or f.get("unfollowed_at") or f["backfill"] in ("pending", "running"):
                    continue
                if f["mode"] is None:
                    # Unexamined: move them to the front of the sweep.
                    f["checked_at"] = -1
                    examine += 1
                    continue
                if wid > f["baseline"] and wid not in self.library.known_ids(mid):
                    self.enqueue(mid, [wid])
                    queued += 1
            # The first read has nothing to stop at: one page is enough, the
            # sweep covers the rest.
            if last or older or not seen:
                break
            self.sleep(self.s["request_gap_s"])
        st["feed_seen_max"] = top
        st["feed_checked_at"] = now
        self.event(f"feed: {queued} new works queued" + (f", {examine} artists to examine" if examine else ""))

    def enqueue(self, mid, ids):
        q = self.state["sync_queue"].setdefault(mid, [])
        for i in ids:
            if i not in q:
                q.append(i)

    # --- submitting
    def pick(self, now):
        """((kind, member, url, work ids), None), or (None, why not). New works
        first, then the backfill in follow order (most recently followed
        first)."""
        st, s = self.state, self.s
        free = self.library.free_gb()
        why = None
        if s["sync_enabled"] and st["sync_queue"]:
            if free < s["free_floor_sync_gb"]:
                return None, f"only {free:.0f} GB free (floor for new works: {s['free_floor_sync_gb']} GB)"
            full = self.limit_reached("files", now)
            if full:
                return None, full
            for mid, ids in st["sync_queue"].items():
                f = st["follows"].get(mid)
                if not f or f.get("unfollowed_at") or not ids or f.get("retry_at", 0) > now:
                    continue
                if f["mode"] == "member":
                    return ("sync", mid, f"https://www.pixiv.net/users/{mid}", list(ids)), None
                return ("sync", mid, f"https://www.pixiv.net/artworks/{min(ids)}", [min(ids)]), None
        if s["backfill_enabled"]:
            for mid in st["order"]:
                f = st["follows"].get(mid)
                if not f or f["backfill"] != "pending" or f.get("unfollowed_at") or f.get("retry_at", 0) > now:
                    continue
                if free < s["free_floor_backfill_gb"]:
                    return None, f"only {free:.0f} GB free (backfill floor: {s['free_floor_backfill_gb']} GB)"
                full = self.limit_reached("files", now) or self.limit_reached("galleries", now)
                if full:
                    return None, full
                return ("backfill", mid, f"https://www.pixiv.net/users/{mid}", []), None
        return None, why

    def maybe_submit(self, now):
        st = self.state
        if now < st["next_submit_at"]:
            return
        item, why = self.pick(now)
        if not item:
            self.block(why)
            return
        self.hold()
        try:
            others = [t for t in self.server.tasks()
                      if t.get("category") == "pixiv" and t.get("status") in ("Queued", "Running")]
        except QueueError as exc:
            self.block(f"the download queue is not answering ({exc})")
            return
        if others:
            self.block("another pixiv download (not the sync's) is queued or running")
            return
        kind, mid, url, ids = item
        files_before, known_before = self.library.files_on_disk(mid), len(self.library.known_ids(mid))
        # One step: a stop between the two would leave a download nobody knows is the sync's own.
        with self.step():
            self.untouched()
            try:
                task_id = self.server.submit(url)
            except QueueError as exc:
                self.block(f"the download queue did not take the download ({exc})")
                return
            self.block(None)
            if kind == "backfill":
                st["follows"][mid]["backfill"] = "running"
                self.count(now, galleries=1)
            st["inflight"] = {"task": task_id, "kind": kind, "member": mid, "url": url, "ids": ids,
                              "submitted_at": now, "files_before": files_before, "known_before": known_before}
            self.event(f"{kind} {self.label(mid)}: submitted {url} (task {task_id})")
            self.save()

    def poll_inflight(self, now):
        inf = self.state["inflight"]
        try:
            tasks = self.server.tasks()
        except QueueError as exc:
            self.block(f"the download queue is not answering ({exc})")
            return
        task = next((t for t in tasks if t.get("id") == inf["task"]), None)
        status = task.get("status") if task else None
        if status in ("Queued", "Running"):
            if status == "Running" and not inf.get("started_at"):
                inf["started_at"] = task.get("started_at") or now
            self.block(None)
            return
        # Finished - or already gone from the list (completed tasks age out
        # after 10 minutes, and the server may have been down that long).
        # Either way the library says what happened.
        self.finish(now, inf, status or "gone", task or {})

    def finish(self, now, inf, status, task):
        st, s = self.state, self.s
        mid = inf["member"]
        f = st["follows"].get(mid) or {}
        started = task.get("started_at") or inf.get("started_at") or inf["submitted_at"]
        ended = task.get("completed_at") or now
        took = max(0, ended - started)
        files = self.library.files_on_disk(mid)
        known = self.library.known_ids(mid)
        # Files that are gone again already (removed by a rule) still came: PixivUtil2 has a record of their works.
        self.count(now, files=max(0, files - inf["files_before"], len(known) - inf.get("known_before", len(known))))
        ok = status == "Completed"
        if status == "gone":
            # Aged out of the task list while nobody looked: judge by
            # whether anything arrived.
            ok = files > inf["files_before"] or len(known) > inf.get("known_before", 0)
        if inf["kind"] == "backfill":
            if status == "Terminated":
                # Stopped by hand in the UI: that artist is not wanted in full.
                # Left to the sweep, which will sync their new works only.
                f.update(backfill="cancelled", mode=None, attempts=0, retry_at=0)
            elif ok:
                f.update(backfill="done", attempts=0, retry_at=0, backfilled_at=now,
                         checked_at=now, mode="member", baseline=0)
            else:
                self.retry_later(f, now)
                if f["attempts"] >= s["max_attempts"]:
                    # Given up; the sweep examines them like any artist that
                    # was partly here, so the new works still come.
                    f.update(backfill="failed", mode=None, attempts=0, retry_at=0)
                else:
                    f["backfill"] = "pending"
        else:
            q = [i for i in st["sync_queue"].get(mid, []) if i not in known]
            if f.get("mode") == "artwork":
                work = inf["ids"][0] if inf["ids"] else None
                if work in q and status == "Terminated":
                    q.remove(work)
                elif work in q:
                    self.retry_later(f, now)
                    if f["attempts"] >= s["max_attempts"]:
                        q.remove(work)
                        f["attempts"], f["retry_at"] = 0, 0
                        self.event(f"sync {self.label(mid)}: gave up on work {work}")
                else:
                    f["attempts"], f["retry_at"] = 0, 0
            elif q and not ok and status != "Terminated":
                self.retry_later(f, now)
                if f["attempts"] >= s["max_attempts"]:
                    # The sweep queues whatever is still missing, in weeks.
                    q = []
                    f["attempts"], f["retry_at"] = 0, 0
            else:
                # One artist run fetched whatever it could get.
                q = []
                f["attempts"], f["retry_at"] = 0, 0
            if q:
                st["sync_queue"][mid] = q
            else:
                st["sync_queue"].pop(mid, None)
        gap_min = s["backfill_gap_min_s"] if inf["kind"] == "backfill" else s["sync_gap_min_s"]
        gap_max = s["backfill_gap_max_s"] if inf["kind"] == "backfill" else s["sync_gap_max_s"]
        gap = min(gap_max, max(gap_min, took * s["gap_ratio"])) * (1 + random.random() * s["gap_jitter"])
        st["next_submit_at"] = now + gap
        st["inflight"] = None
        self.event(f"{inf['kind']} {self.label(mid)}: {status} after {took / 60:.0f} min, "
                   f"{files} files here now; next download in {gap / 60:.0f} min")

    def retry_later(self, f, now):
        f["attempts"] = f.get("attempts", 0) + 1
        f["retry_at"] = now + self.s["retry_after_s"] * f["attempts"]

    def label(self, mid):
        name = (self.state["follows"].get(mid) or {}).get("name")
        return f"{name} ({mid})" if name else mid

    # --- status
    def in_turn(self):
        """How many artists the sweep goes round."""
        follows = (self.state["follows"].get(m) for m in self.state["order"])
        return sum(1 for f in follows if f and not f.get("unfollowed_at") and f["backfill"] not in ("pending", "running"))

    def why_paused(self):
        """The file that keeps the job from working although it is switched on, or None."""
        if os.path.exists(self.pause_file):
            return f"paused by the file {os.path.basename(self.pause_file)}"
        if not self.s["enabled"]:
            return f'paused by "enabled" in {os.path.basename(self.settings_file)}'
        return None

    def summary(self, recent=True):
        st = self.state
        follows = [st["follows"][m] for m in st["order"] if m in st["follows"]]
        count = {}
        for f in follows:
            count[f["backfill"]] = count.get(f["backfill"], 0) + 1
        now = self.clock()
        lines = [
            f"followed artists: {len(follows)}  (list read {ago(now, st['follows_refreshed_at'])})",
            "backfill: " + ", ".join(f"{k} {v}" for k, v in sorted(count.items())),
            f"sync: {sum(len(v) for v in st['sync_queue'].values())} works queued for "
            f"{len(st['sync_queue'])} artists; feed read {ago(now, st['feed_checked_at'])}; "
            f"checked on pixiv {sum(1 for f in follows if f['checked_at'] > 0)} of "
            f"{sum(1 for f in follows if f['backfill'] not in ('pending', 'running'))} not waiting for a backfill",
        ]
        if st["inflight"]:
            i = st["inflight"]
            lines.append(f"downloading: {i['kind']} {self.label(i['member'])}, task {i['task']}, "
                         f"submitted {ago(now, i['submitted_at'])}")
        elif st["next_submit_at"] > now:
            lines.append(f"next download in {(st['next_submit_at'] - now) / 60:.0f} min")
        if os.path.exists(self.pause_file) or not self.s["enabled"]:
            lines.append("PAUSED")
        if st["blocked"]:
            lines.append("waiting: " + st["blocked"])
        if st["pixiv_backoff_until"] > now:
            lines.append(f"no pixiv reads for another {(st['pixiv_backoff_until'] - now) / 60:.0f} min")
        try:
            lines.append(f"free space: {self.library.free_gb():.0f} GB")
        except OSError:
            pass
        used = self.used(now)
        lines.append(f"today: {used['galleries']:,} whole galleries begun, {used['files']:,} new files")
        if self.s["file_notes"]:
            lines.append(f"from {os.path.basename(self.settings_file)}: " + "; ".join(self.s["file_notes"]))
        for what in self.s["off_in_file"]:
            lines.append(f"{what}: switched off in {os.path.basename(self.settings_file)}")
        if not recent:
            return "\n".join(lines)
        lines.append("recent:")
        lines += [f"  {time.strftime('%m-%d %H:%M', time.localtime(t))}  {m}" for t, m in st["events"][-15:]]
        return "\n".join(lines)


def day(now):
    return time.strftime("%Y-%m-%d", time.localtime(now))


def ago(now, t):
    if not t:
        return "never"
    d = now - t
    return f"{d / 60:.0f} min ago" if d < 2 * HOUR else f"{d / HOUR:.1f} h ago" if d < 2 * DAY else f"{d / DAY:.1f} days ago"
