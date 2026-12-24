"""Runs the two pixiv jobs (follow.py, tags.py) as threads of the server.

They were programs of their own, restarted by systemd. Here a job
  - does nothing until it is switched on, and stops within seconds when it is switched off (every wait ends by raising
    Stopped); a download it had queued is still followed to its end;
  - asks pixiv only when it has the helper process to itself, no safe restart is draining and the old programs do not
    run; a safe restart waits only from there until the answer is stored;
  - may fail in any way without harm to the server: the error is logged and shown, and the job is built anew from its
    files after a wait.

What the settings page shows is put together by the threads; looking at it asks nobody anything.
"""
import contextlib
import os
import threading
import time
import traceback

from . import follow, limits, settings, tags
from .downloads import Queue
from .pixiv import Helper, NotReady, Pixiv, Stopped

OLD_PROGRAMS = ("pixiv_follow_sync.py", "pixiv_tag_sync.py")


def old_programs():
    """[(name, pid)] of the programs these jobs were before, as far as they run now. There is no lock and no pid file to
    go by. Raises NotReady when it cannot be told."""
    try:
        import psutil
        found, seen = [], set()
        for process in psutil.process_iter():
            seen.add(process.pid)
            try:
                args = process.cmdline()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            for i, arg in enumerate(args):
                name = os.path.basename(arg)
                # Without a word behind it, the first prints its status and the second runs.
                word = args[i + 1] if len(args) > i + 1 else "run" if name == OLD_PROGRAMS[1] else ""
                if name in OLD_PROGRAMS and word == "run":
                    found.append((name, process.pid))
    except Exception as exc:
        raise NotReady("cannot tell whether the old program still runs (%s: %s)" % (type(exc).__name__, exc))
    if os.getpid() not in seen:
        raise NotReady("cannot tell whether the old program still runs (the running programs cannot be listed)")
    return found


class Clock:
    """The time, and waiting for it to pass; the check brings its own."""
    now = staticmethod(time.time)
    steady = staticmethod(time.monotonic)

    @staticmethod
    def wait(event, seconds):
        event.wait(seconds)


class Job:
    """One of the two: a thread that builds the job, lets it work and builds it again when it fell over."""
    name = label = ""
    error_wait = "FOLLOW_ERROR_WAIT_S"

    def __init__(self, runner):
        self.runner, self.clock = runner, runner.clock
        self.wake = threading.Event()
        self.writing = threading.RLock()        # held around what a shutdown waits for
        self._steps = 0                         # how many step() are entered; changed only by who holds it
        self.busy = None                        # what a safe restart waits for
        self.state, self.text, self.until = "off", "", None
        self.error = None                       # {"text", "at"} of the last one
        self.last_request = None
        self.facts = {}
        self._logged = (None, 0.0)
        self.thread = None

    # ---- what the job is told
    def on(self):
        raise NotImplementedError

    def wanted(self):
        return self.on()

    def check(self):
        if self.runner.stopping or not self.wanted():
            raise Stopped()

    def log(self, text):
        self.runner.log("[%s] %s" % (self.label, text))

    def say(self, state, text=""):
        self.state, self.text = state, text

    # ---- waiting
    def sleep(self, seconds):
        """Raises Stopped as soon as the job is not wanted any more. Nothing is in flight here."""
        self.busy = None
        end = self.clock.steady() + seconds
        self.until = self.clock.now() + seconds
        try:
            while True:
                self.wake.clear()
                self.check()
                left = end - self.clock.steady()
                if left <= 0:
                    return
                self.clock.wait(self.wake, left)
        finally:
            self.until = None

    def hold(self):
        """Until no safe restart is draining."""
        self.busy = None
        self.runner.hold_while_draining()
        self.check()

    @contextlib.contextmanager
    def turn(self):
        """Around one request: this job has the helper process, it is ready, and the request may go out. Waiting for all
        that holds no restart back."""
        helper = self.runner.helper
        while not helper.turn.acquire(timeout=1):
            self.check()
        try:
            helper.start()
            self.runner.check_old_programs()
            self.hold()
            self.busy = "a request to pixiv"
            self.request_begins()
            self.last_request = self.clock.now()
            yield
        finally:
            helper.turn.release()

    def request_begins(self):
        pass

    @contextlib.contextmanager
    def step(self):
        """Around what must not be cut in two by the end of the server (Runner.stop waits for it). When the server is
        stopping none begins; one that has begun goes through, with every step inside it."""
        while not self.writing.acquire(timeout=0.5):
            if self.runner.stopping:            # Runner.stop has it, and keeps it
                raise Stopped()
        try:
            if self.runner.stopping and not self._steps:
                raise Stopped()
            self._steps += 1
            try:
                yield
            finally:
                self._steps -= 1
        finally:
            self.writing.release()

    # ---- the thread
    def work(self):
        """Until Stopped, or an error."""
        raise NotImplementedError

    def close(self):
        pass

    def run(self):
        begin = self.clock.steady() + limits.FIRST_ACTION_S
        while not self.runner.stopping:
            try:
                if not self.wanted():
                    self.say("off")
                    self.runner.idle()
                    self.wake.clear()
                    if not self.wanted() and not self.runner.stopping:
                        self.clock.wait(self.wake, limits.HOUR)
                    continue
                if begin > self.clock.steady():
                    self.say("starting", "the server has only just started")
                    self.sleep(begin - self.clock.steady())
                self.work()
            except Stopped:
                pass
            except NotReady as exc:
                self.failed(exc, "waiting", limits.CHECK_AGAIN_S)
            except Exception as exc:                # whatever it is, it ends neither the thread nor the server
                self.failed(exc, "error", getattr(limits, self.error_wait))
            finally:
                self.busy = None
                self.close()

    def failed(self, exc, state, wait):
        text = str(exc) if state == "waiting" else "%s: %s" % (type(exc).__name__, exc)
        now = self.clock.now()
        if state == "error":
            self.error = {"text": text, "at": now}
        # The same again and again is said once an hour.
        if self._logged[0] != text or now - self._logged[1] >= limits.HOUR:
            self._logged = (text, now)
            self.log(text if state == "waiting" else "".join(traceback.format_exception(exc)).rstrip())
        self.close()
        self.say(state, text)
        try:
            self.sleep(wait)
        except Stopped:
            pass

    def status(self):
        return {"on": self.on(), "state": self.state, "text": self.text, "until": self.until, "error": self.error,
                "last_request": self.last_request, **self.facts}


class FollowJob(Job):
    name, label = "follow", "pixiv follow"

    def __init__(self, runner):
        super().__init__(runner)
        self.sync = None
        self.state_file = runner.path("pixiv_follow_sync.json")
        self.watched = (follow.written(self.state_file), self.clock.steady())     # the file, and since when it is so

    def switches(self):
        return self.runner.switch("follow"), self.runner.switch("backfill")

    def on(self):
        return any(self.switches())

    def wanted(self):
        # Switched off with a download on the way: seen to its end, as with the pause file.
        sync = self.sync
        return self.on() or bool(sync is not None and sync.state["inflight"])

    def request_begins(self):
        self.sync.read_begins()

    def alone(self):
        """Returns when nobody else has written the state file for a while."""
        while True:
            seen, since = self.watched
            now = follow.written(self.state_file)
            if now is None:
                return
            left = limits.SOLO_WATCH_S - (self.clock.steady() - since)
            if now == seen and left <= 0:
                return
            if now != seen:
                self.watched, left = (now, self.clock.steady()), limits.SOLO_WATCH_S
            self.say("starting", "making sure that nobody else writes %s" % os.path.basename(self.state_file))
            self.sleep(left)
            if follow.written(self.state_file) != self.watched[0]:
                raise follow.ChangedByAnother("somebody else writes %s: is the old program still running?"
                                              % os.path.basename(self.state_file))

    def work(self):
        runner = self.runner
        runner.check_old_programs()
        self.alone()
        pixiv_dir = runner.path("web_files", "downloads", "pixiv")
        self.sync = follow.Sync(
            self.state_file, runner.path("pixiv_follow_sync.settings.json"), runner.path("pixiv_follow_sync.pause"),
            pixiv=Pixiv(runner.helper, self.name, self.turn, self.sleep), server=runner.queue,
            library=runner.library(pixiv_dir, runner.path("PixivUtil2", "db.sqlite")), clock=self.clock.now,
            sleep=self.sleep, switches=self.switches, hold=self.hold, step=self.step, log=self.log, page=runner.page)
        inflight = self.sync.state["inflight"]
        self.log("started" + (f"; resuming task {inflight['task']}" if inflight else ""))
        while True:
            self.check()
            runner.check_old_programs()
            self.say("working", "looking what is due")
            self.sync.tick()
            self.busy = None
            self.show()
            self.sleep(limits.TICK_S)

    def show(self):
        sync, st = self.sync, self.sync.state
        paused = sync.why_paused()
        if st["inflight"]:
            self.say("waiting" if st["blocked"] else "working", st["blocked"] or "a download is queued or running")
        elif paused or st["blocked"]:
            self.say("waiting", paused or st["blocked"])
        else:
            self.say("working")
        self.facts = {"lines": sync.summary(recent=False).split("\n"), "in_turn": sync.in_turn(),
                      "events": [{"at": at, "text": text} for at, text in reversed(st["events"][-15:])]}

    def status(self):
        return dict(super().status(), pace=settings.follow_pace(self.runner.follow_settings(), self.facts.get("in_turn")))

    def close(self):
        if self.sync is not None:
            self.watched = (self.sync.seen, self.clock.steady() - limits.SOLO_WATCH_S)     # written by this job
            self.sync = None


class TagsJob(Job):
    name, label = "tags", "pixiv tags"
    error_wait = "TAGS_ERROR_WAIT_S"

    def on(self):
        return self.runner.switch("tags")

    def status(self):
        now = settings.for_tags(self.runner.page())         # not as of the last wait: it may have been changed since
        st = dict(super().status(), pace=settings.tags_pace(now))
        if "requests_limit" in st:
            st["requests_limit"] = now.get("daily_cap", limits.TAGS_DAILY_CAP)
        return st

    @contextlib.contextmanager
    def whole(self):
        """The turn ends when the answer is stored: tags.py does both inside it."""
        with self.turn():
            try:
                yield
            finally:
                self.busy = None

    def work(self):
        runner = self.runner
        runner.check_old_programs()
        self.say("working", "reading the library")
        conn = tags.connect(runner.path("pixiv_tags.sqlite3"))      # made, used and closed in this thread
        try:
            pacer = None

            def tell(text):
                self.say("working" if text.startswith("working") else "waiting", text)
                self.facts = dict(self.facts, requests_today=pacer.used_today(self.clock.now),
                                  requests_limit=pacer.limit("daily_cap"))

            def report(counts):
                self.facts = dict(self.facts, counts=counts)

            pacer = tags.Pacer(conn, tell=tell, page=runner.page)
            tags.run(Pixiv(runner.helper, self.name, contextlib.nullcontext, self.sleep), runner.queue,
                     tags.Library(runner.media_index()), conn, sleep=self.sleep, now=self.clock.now, pacer=pacer,
                     priority_file=runner.path("pixiv_tag_priority.json"),
                     pause_file=runner.path("pixiv_tag_sync.pause"), turn=self.whole, step=self.step, tell=tell,
                     report=report, log=self.log)
        finally:
            conn.close()


class Runner:
    """switch(name) says whether a switch is on; get is core.get; media_index() is where the media index lies; page() is
    what the settings page has set besides the switches."""

    def __init__(self, base_dir, switch, get, hold_while_draining, media_index, log=print, clock=Clock, helper=None,
                 page=dict):
        self.base_dir, self.switch, self.hold_while_draining = base_dir, switch, hold_while_draining
        self.media_index, self.log, self.clock, self.page = media_index, log, clock, page
        self.queue = Queue(get)
        self.library = follow.Library
        self.helper = helper or Helper(base_dir, log)
        self.old_programs = old_programs
        self.stopping = False
        self.jobs = [FollowJob(self), TagsJob(self)]

    def path(self, *names):
        return os.path.join(self.base_dir, *names)

    def settings_file(self):
        return follow.settings_file(self.path("pixiv_follow_sync.settings.json"), log=lambda text: None)

    def follow_settings(self):
        return settings.for_follow(self.page(), self.settings_file())

    def check_old_programs(self):
        """The old programs and the jobs together would be twice the requests on one account."""
        found = self.old_programs()
        if found:
            raise NotReady("the old program is still running (%s)"
                           % ", ".join("%s, pid %d" % entry for entry in found))

    def start(self):
        for job in self.jobs:
            job.thread = threading.Thread(target=job.run, daemon=True, name="pixiv-sync-" + job.name)
            job.thread.start()

    def changed(self):
        """Something was set on the page: look now whether the job is still wanted, not when the wait is over."""
        for job in self.jobs:
            job.wake.set()

    def idle(self):
        """A job has stopped. The helper process ends with the last one."""
        if any(job.wanted() for job in self.jobs) or not self.helper.turn.acquire(blocking=False):
            return
        try:
            self.helper.stop()
        finally:
            self.helper.turn.release()

    def busy(self):
        """For the safe restart: what it should wait for."""
        return ["%s: %s" % (job.label, job.busy) for job in self.jobs if job.busy]

    def stop(self):
        """The server stops now. A download being queued and noted, or a write, may end first; nothing new begins."""
        self.stopping = True
        self.changed()
        end = time.monotonic() + limits.SHUTDOWN_WAIT_S
        for job in self.jobs:
            job.writing.acquire(timeout=max(0.0, end - time.monotonic()))       # and kept: this process is over
        self.helper.close()

    def status(self):
        return {"now": self.clock.now(), "helper": bool(self.helper.pid()),
                "jobs": {job.name: job.status() for job in self.jobs}}
