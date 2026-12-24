"""modules/sync around the two jobs: the switches, the threads and their errors, safe restart and shutdown, what a
restart keeps of the pace, the guard against the old programs, the download queue's answers, the settings section and
its route, and the helper process - as a real process, with a stand-in for curl_cffi. (What the jobs decide:
pixiv_follow_check.py, pixiv_tag_sync_check.py.)

No request leaves this machine and nothing outside a temp folder is written. Most of it runs on a clock of its own:
the job's thread function is called here, and waiting only moves the clock.

  venv/bin/python sync_module_check.py /tmp/<stage>/server.py
"""
import contextlib
import functools
import importlib
import io
import json
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

import flask
import psutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import module_part  # noqa: E402

SERVER = os.path.abspath(sys.argv[1])
ok = True
random.seed(5)
os.fsync = lambda fd: None      # the state file is written some ten thousand times here


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if not cond and detail != "" else ""), flush=True)


TMP = tempfile.mkdtemp(prefix="sync_module_check_")


def eventually(cond, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return bool(cond())


# ============================================================ the module on a server
class Tasks:
    """What the downloads module provides."""

    def __init__(self):
        self.list = []              # None: the queue has not been read yet
        self.queued = []
        self.answer = None          # what queue() does instead: an exception to raise, or "none"
        self.begun = self.go_on = None

    def tasks(self, category=None):
        if self.list is None:
            return None
        return [dict(t) for t in self.list if category in (None, t["category"])]

    def queue(self, url):
        if self.begun:
            self.begun.set()
            self.go_on.wait(20)
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer == "none":
            return None
        self.queued.append(url)
        tid = "t%d" % len(self.queued)
        self.list.append({"id": tid, "url": url, "category": "pixiv", "status": "Queued", "started_at": None,
                          "completed_at": None})
        return tid, "pixiv"

    def provides(self):
        return {"downloads.queue": self.queue, "downloads.tasks": self.tasks}


def require_admin(fn):
    @functools.wraps(fn)
    def view(*args, **kwargs):
        if flask.request.headers.get("X-Test") != "admin":
            return flask.jsonify({"error": "Forbidden"}), 403
        return fn(*args, **kwargs)
    return view


def not_loaded(**more):
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            module_part.load(SERVER, "sync", {"CONFIG": {}, "require_admin": require_admin}, base_dir=TMP, **more)
        except (SystemExit, Exception) as exc:
            return str(exc)


why = not_loaded()
check("without the downloads module it is not installed, and the reason names it",
      why and "sync needs the module(s) downloads" in why, why)
why = not_loaded(stand_ins={"downloads": None})       # it is there, and fails to load
check("with a downloads module that does not run it is not loaded", why and "needs the module(s) downloads, which are not"
      in why, why)

MODULE_BASE = os.path.join(TMP, "module")
os.makedirs(MODULE_BASE)
CONFIG = {"other": 1}
schema = [{"id": "general", "title": "General", "fields": []}, {"id": "downloads", "title": "Downloads", "fields": []},
          {"id": "watch", "title": "Watch", "fields": []}]
module_tasks = Tasks()


class Restart:
    def __init__(self):
        self.probes = []

    def add_probe(self, label, fn):
        self.probes.append((label, fn))

    def on_exit(self, label, fn):
        pass

    def hold_while_draining(self):
        pass


part = module_part.load(SERVER, "sync", {"CONFIG": CONFIG, "require_admin": require_admin}, base_dir=MODULE_BASE,
                        config=CONFIG, schema=schema, restart=Restart(), stand_ins={"downloads": module_tasks.provides()})
runner_part, follow, tags, pixiv_part, limits = (importlib.import_module(part.package.__name__ + "." + name)
                                                 for name in ("runner", "follow", "tags", "pixiv", "limits"))
check("its settings section stands behind the downloads'", [s["id"] for s in schema]
      == ["general", "downloads", "pixiv_sync", "watch"], [s["id"] for s in schema])
check("three switches, all off, and nothing else to set", CONFIG["pixiv_sync"] == {"follow": False, "backfill": False,
      "tags": False} and [f["type"] for f in schema[2]["fields"]] == ["bool"] * 3, CONFIG)
switch = part.names["switch"]
check("a switch is on for true only", [switch("tags"), CONFIG["pixiv_sync"].update(tags="yes"), switch("tags"),
      CONFIG["pixiv_sync"].update(tags=True), switch("tags")] == [False, None, False, None, True])
CONFIG["pixiv_sync"].update(tags=False)
broken, CONFIG["pixiv_sync"] = CONFIG["pixiv_sync"], "nonsense"
check("... and off when config.json holds nonsense there", switch("tags") is False)
CONFIG["pixiv_sync"] = broken
web = part.app.test_client()
r = web.get("/api/settings/pixiv-sync")
check("the status is for admins", r.status_code == 403, r.status_code)
r = web.get("/api/settings/pixiv-sync", headers={"X-Test": "admin"})
st = r.get_json()
check("... and names both jobs, off", r.status_code == 200 and {k: (v["on"], v["state"]) for k, v in st["jobs"].items()}
      == {"follow": (False, "off"), "tags": (False, "off")} and st["helper"] is False, st)
check("the safe restart asks it", [label for label, _ in part.host.restart.probes] == ["pixiv sync"]
      and part.host.restart.probes[0][1]() == [])
check("what stays when it is removed is said", "pixiv_follow_sync.json" in part.host.get("sync.leaves")())
module_runner = part.names["_runner"]
module_runner.jobs[0].wake.clear()
part.host.emit("settings.changed", {"other": 2})
first = module_runner.jobs[0].wake.is_set()
part.host.emit("settings.changed", {"pixiv_sync.follow": True})
check("a switch set on the page wakes the jobs, another setting does not", not first
      and all(j.wake.is_set() for j in module_runner.jobs))


# ============================================================ a clock, pixiv, a library
NOON = time.mktime((2026, 12, 1, 12, 0, 0, 0, 0, -1))


class Clock:
    """Waiting moves it. `plan` holds [when, what to do then]; past `end` the server stops."""

    def __init__(self, at=NOON):
        self.t, self.plan, self.end, self.runner = at, [], None, None

    def now(self):
        return self.t

    def steady(self):
        return self.t

    def wait(self, event, seconds):
        target = self.t + seconds
        while not event.is_set():
            upcoming = min((p for p in self.plan if p[0] <= target), key=lambda p: p[0], default=None)
            if self.end is not None and self.end <= min(target, upcoming[0] if upcoming else target):
                self.t = max(self.t, self.end)
                self.runner.stopping = True
                return
            if upcoming is None:
                self.t = target
                return
            self.plan.remove(upcoming)
            self.t = max(self.t, upcoming[0])
            upcoming[1]()


class Site:
    """pixiv, behind a helper process that is none."""

    def __init__(self, clock):
        self.clock = clock
        self.turn = threading.Lock()
        self.asked = []             # [(when, job, path)]
        self.follows = [("101", "A"), ("102", "B")]
        self.works = {"101": [1, 2, 3], "102": [11, 12]}
        self.say = []               # [(status, text) or an exception]: the next answers, before the usual ones
        self.missing = None
        self.started = self.stopped = 0
        self.running = False
        self.during = None          # called while a request is out

    def start(self):
        if self.missing:
            raise pixiv_part.NotReady(self.missing)
        self.started += not self.running
        self.running = True

    def stop(self):
        self.stopped += self.running
        self.running = False

    close = stop

    def pid(self):
        return 4711 if self.running else None

    def ask(self, job, url=None, account=False):
        if account:
            return {"account": "9"}
        path = urllib.parse.unquote(url[len("https://www.pixiv.net/ajax/"):])
        self.asked.append((self.clock.now(), job, path))
        if self.during:
            self.during()
        if self.say:
            answer = self.say.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return {"status": answer[0], "text": answer[1]}
        if "/following" in path:
            show = "rest=show" in path
            users = [{"userId": i, "userName": n} for i, n in self.follows] if show else []
            body = {"users": users, "total": len(users)}
        elif "profile/all" in path:
            body = {"illusts": {str(i): None for i in self.works.get(path.split("/")[1], [])}, "manga": []}
        elif path.startswith("follow_latest"):
            body = {"page": {"ids": [], "isLastPage": True}, "thumbnails": {"illust": []}}
        else:
            ids = [part.split("&")[0] for part in path.split("ids[]=")[1:]]
            body = {"works": {i: {"id": i, "aiType": 1, "tags": ["tag" + i]} for i in ids}}
        return {"status": 200, "text": json.dumps({"error": False, "body": body})}

    def times(self, job):
        return [t for t, j, _ in self.asked if j == job]


def media_index(path, works, member=10):
    conn = sqlite3.connect(path)
    conn.executescript("CREATE TABLE media (id INTEGER PRIMARY KEY, root TEXT, path TEXT, trashed REAL);"
                       "CREATE TABLE media_tags (media_id INTEGER, tag TEXT, category TEXT, p REAL);")
    conn.executemany("INSERT INTO media VALUES (?, 'downloads', ?, NULL)",
                     [(i, "pixiv/Artist (%d)/%d_p0 - x.png" % (member, i)) for i in works])
    conn.commit()
    conn.close()


class World:
    """A folder of the server's, a clock, pixiv and the download queue; runners come and go in it."""
    count = 0

    def __init__(self, works=0, at=NOON):
        World.count += 1
        self.base = os.path.join(TMP, "world%d" % World.count)
        os.makedirs(os.path.join(self.base, "web_files", "downloads", "pixiv"))
        self.media = os.path.join(TMP, "media%d.sqlite3" % World.count)     # beside it: self.base shows what a job made
        media_index(self.media, range(1, works + 1))
        self.clock, self.on, self.log, self.tasks = Clock(at), set(), [], Tasks()
        self.site = Site(self.clock)
        self.old = []
        self.hold = lambda: None
        self.services = self.tasks.provides()
        self.runner = None

    def new(self, clock=None, helper=None):
        """The server starts."""
        r = self.runner = runner_part.Runner(
            self.base, lambda name: name in self.on, self.services.get, lambda: self.hold(), lambda: self.media,
            log=self.log.append, clock=clock or self.clock, helper=helper or self.site)
        r.old_programs = lambda: self.old

        def library(*where):
            lib = follow.Library(*where)
            lib.free_gb = lambda: 5000.0
            return lib
        r.library = library
        if self.site.turn.locked():
            self.site.turn = threading.Lock()
        self.clock.runner = r
        self.follow, self.tags = r.jobs
        return r

    def run(self, job, seconds):
        """The job's thread, for this long; then the server stops."""
        if self.runner is None or self.runner.stopping:
            self.new()
        self.clock.end = self.clock.t + seconds
        getattr(self, job).run()
        return self.runner

    def at(self, seconds, what):
        self.clock.plan.append([self.clock.t + seconds, what])

    def file(self, name):
        return os.path.join(self.base, name)

    def state(self):
        with open(self.file("pixiv_follow_sync.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def write_state(self, **values):
        st = dict(follow.fresh_state(), **values)
        with open(self.file("pixiv_follow_sync.json"), "w", encoding="utf-8") as fh:
            json.dump(st, fh)
        # Two writes a minute apart on this clock are less than a tick of the disk's apart: it gets this clock's time.
        os.utime(self.file("pixiv_follow_sync.json"), (self.clock.t, self.clock.t))

    def switch(self, *names, on=True):
        def do():
            (self.on.update if on else self.on.difference_update)(names)
            self.runner.changed()
        return do


HOUR, DAY = 3600, 86400

# ============================================================ switches
w = World(works=100)
for job in ("follow", "tags"):
    w.run(job, 2 * DAY)
check("off: in two days no request, no helper process, no file", not w.site.asked and not w.site.started
      and os.listdir(w.base) == ["web_files"], (w.site.asked, os.listdir(w.base)))

w = World(works=100)
w.on.add("tags")
w.run("follow", DAY)
check("only the tags on: the follow job does nothing", not w.site.asked and not w.tasks.queued)
w.run("tags", HOUR)
check("... and the tag job works", w.site.times("tags") and os.path.exists(w.file("pixiv_tags.sqlite3")))
w = World(works=100)
w.on.add("follow")
w.run("tags", DAY)
check("only new works on: the tag job does nothing", not w.site.asked)
start = w.clock.t
w.run("follow", DAY)
check("... the follow job reads pixiv", w.site.times("follow"))
check("... not before 150 s after the start", w.site.times("follow")[0] - start >= 150, w.site.times("follow")[0] - start)
check("... and downloads no whole gallery", not w.tasks.queued, w.tasks.queued)
w = World()
w.on.add("backfill")
w.run("follow", 2 * HOUR)
check("only the galleries on: the follow list is read, one gallery queued, no artist checked, no feed",
      w.tasks.queued == ["https://www.pixiv.net/users/101"] and all("/following" in p for _, _, p in w.site.asked),
      (w.tasks.queued, w.site.asked))

w = World(works=3000)
w.new()
w.at(2 * HOUR, w.switch("tags"))
w.at(2 * HOUR + 1800, w.switch("tags", on=False))
start = w.clock.t
w.run("tags", DAY)
seen = [t - start for t in w.site.times("tags")]
check("switched on while the server runs: at work at once", seen and seen[0] == 2 * HOUR, seen[:3])
check("switched off in the middle of a wait: no request after it", seen[-1] <= 2 * HOUR + 1800, seen[-1])
check("... and the helper process ends", not w.site.running and w.site.stopped == 1)
check("... and the status says off", w.tags.state == "off" and not w.tags.status()["on"])

w = World()
w.on.add("backfill")
w.new()


def finish_download():
    w.tasks.list[0].update(status="Completed", started_at=w.clock.t - 60, completed_at=w.clock.t)


w.at(1 * HOUR, w.switch("backfill", on=False))
w.at(3 * HOUR, finish_download)
asked_until = []
w.at(1 * HOUR + 1, lambda: asked_until.append(len(w.site.asked)))
w.run("follow", 5 * HOUR)
st = w.state()
check("switched off while its download runs: that one is seen to its end", st["inflight"] is None
      and st["follows"]["101"]["backfill"] == "done", (st["inflight"], st["follows"]["101"]))
check("... nothing else is read or queued", len(w.site.asked) == asked_until[0] and len(w.tasks.queued) == 1)
check("... and then it is off", w.follow.state == "off" and not w.site.running)

w = World(works=100)
w.on.update(("follow", "tags"))
w.run("follow", 600)
open(w.file("pixiv_follow_sync.pause"), "w").close()
open(w.file("pixiv_tag_sync.pause"), "w").close()
n = len(w.site.asked)
w.run("follow", DAY)
check("the pause file still stops the follow job, and the status names it", len(w.site.asked) == n
      and w.follow.state == "waiting" and "pixiv_follow_sync.pause" in w.follow.text, w.follow.text)
w.run("tags", DAY)
check("... and the tag job's", len(w.site.asked) == n and "pixiv_tag_sync.pause" in w.tags.text, w.tags.text)
os.unlink(w.file("pixiv_follow_sync.pause"))
with open(w.file("pixiv_follow_sync.settings.json"), "w") as fh:
    json.dump({"enabled": False, "server_url": "http://x", "api_user": "root"}, fh)
w.run("follow", DAY)
check('"enabled": false in the old settings file too', len(w.site.asked) == n and "settings.json" in w.follow.text,
      w.follow.text)
with open(w.file("pixiv_follow_sync.settings.json"), "w") as fh:
    json.dump({"sync_enabled": False}, fh)
w.run("follow", HOUR)
check("a half that is off in the old settings file is named", any("new works: switched off in" in line
      for line in w.follow.facts["lines"]), w.follow.facts["lines"])

# ============================================================ errors
w = World()
w.on.add("follow")
w.site.works = {"101": [1], "102": [2]}
boom = {"left": 2, "at": []}
w.new()
make_library = w.runner.library


def bad_library(*where):
    if boom["left"]:
        boom["left"] -= 1
        boom["at"].append(w.clock.t)
        raise sqlite3.OperationalError("database is locked")
    return make_library(*where)


w.runner.library = bad_library
states = []
w.at(200, lambda: states.append(w.follow.status()))
w.run("follow", HOUR)
check("an error nobody expected: shown", states[0]["state"] == "error" and "database is locked" in states[0]["text"], states)
check("... logged with its place, once for the same error", sum("Traceback" in line for line in w.log) == 1
      and w.log[0].startswith("[pixiv follow] "), w.log[:2])
check("... tried again after 60 s", boom["at"][1] - boom["at"][0] == 60, boom["at"])
check("... and then it works, and the error stays readable", w.site.asked and w.follow.state != "error"
      and "locked" in w.follow.status()["error"]["text"])
w = World(works=10)
w.on.add("tags")
w.new()
w.runner.media_index = lambda: 1 / 0
w.run("tags", 1000)
check("the tag job survives one as well", w.tags.state == "error" and "ZeroDivisionError" in w.tags.text, w.tags.text)
for what, content in (("no JSON", b'{"version": 1, "follows": {"1'), ("empty", b""), ("a list", b"[]"), ("null", b"null")):
    w = World()
    w.on.update(("follow", "backfill"))
    with open(w.file("pixiv_follow_sync.json"), "wb") as fh:
        fh.write(content)
    w.run("follow", 6 * HOUR)
    with open(w.file("pixiv_follow_sync.json"), "rb") as fh:
        after = fh.read()
    check(f"a state file that is {what}: left as it is, no request, said", after == content and not w.site.asked
          and w.follow.error and not w.tasks.queued, (after, w.site.asked, w.follow.text))

# ============================================================ the old programs
w = World(works=100)
w.on.update(("follow", "backfill", "tags"))
w.old = [("pixiv_follow_sync.py", 77)]
for job in ("follow", "tags"):
    w.run(job, DAY)
    status = getattr(w, job).status()
    check(f"the old program runs: the {job} job does nothing and says why", not w.site.asked and not w.tasks.queued
          and status["state"] == "waiting" and "old program is still running" in status["text"] and "77" in status["text"],
          status)
w.old = []
w.run("follow", HOUR)
check("... gone: it works", bool(w.site.asked))
w.tasks.list.clear()
w.new()
w.at(30 * 60, lambda: setattr(w, "old", [("pixiv_tag_sync.py", 78)]))
start = w.clock.t
w.run("tags", DAY)
check("one that is started later is seen before the next request", w.site.times("tags")
      and w.site.times("tags")[-1] - start <= 30 * 60, w.site.times("tags")[-1:])
w.old = []


def cannot_tell():
    raise pixiv_part.NotReady("cannot tell whether the old program still runs")


w.new()
w.runner.old_programs = cannot_tell
n = len(w.site.asked)
w.run("tags", DAY)
check("processes that cannot be listed: it does not work either", len(w.site.asked) == n and "cannot tell" in w.tags.text)

w = World()
w.on.update(("follow", "backfill"))
w.write_state(events=[])
w.new()


def foreign():
    w.write_state(events=[[w.clock.t, "the old program"]])
    w.at(60, foreign)


w.at(60, foreign)
w.run("follow", 3 * HOUR)
check("somebody else writes the state file: no request, no download, nothing written over", not w.site.asked
      and not w.tasks.queued and w.state()["events"][0][1] == "the old program", (w.site.asked, w.state()["events"]))
check("... and the status says so", "somebody else writes" in w.follow.text or "nobody else writes" in w.follow.text,
      w.follow.text)
w.clock.plan.clear()
w.new()
w.at(20 * 60 + 30, lambda: w.write_state(events=[[1, "changed by hand"]]))
at_change = []
w.at(20 * 60 + 31, lambda: at_change.append(len(w.site.asked)))
logged = len(w.log)
w.run("follow", 24 * 60)
check("a change in the middle of its work is not written over", w.state()["events"][0][1] == "changed by hand",
      w.state()["events"][:2])
w.run("follow", HOUR)
check("... it goes on from the changed file when that stays quiet", w.state()["events"][0][1] == "changed by hand"
      and len(w.state()["events"]) > 1)

child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "/opt/atrihord/pixiv_follow_sync.py", "run"])
other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "pixiv_follow_sync.py", "status"])
try:
    def pids(process):
        return {process.pid} | {c.pid for c in psutil.Process(process.pid).children()}

    def found():                # others of that name may run here: the real old program, this check a second time
        return {pid: name for name, pid in runner_part.old_programs()}
    eventually(lambda: pids(child) & set(found()))
    time.sleep(0.5)
    names = found()
    check("the real list of processes: the running one is found, `status` is not one",
          {names.get(pid) for pid in pids(child)} - {None} == {"pixiv_follow_sync.py"} and not pids(other) & set(names),
          (names, pids(child), pids(other)))
finally:
    for p in (child, other):
        for c in psutil.Process(p.pid).children():
            c.kill()
        p.kill()
        p.wait()
real_iter = psutil.process_iter
for what, fake in (("an error", lambda: 1 / 0), ("an empty list", lambda: iter(()))):
    psutil.process_iter = fake
    try:
        runner_part.old_programs()
        said_so = False
    except pixiv_part.NotReady as exc:
        said_so = "cannot tell" in str(exc)
    check(f"... {what} instead of it is no all-clear", said_so)
psutil.process_iter = real_iter

# ============================================================ the download queue
w = World()
w.on.add("backfill")
w.run("follow", HOUR)
check("a gallery is queued and noted", w.state()["inflight"]["task"] == "t1", w.state()["inflight"])
for what, change in (("has not read its tasks yet", lambda: setattr(w.tasks, "list", None)),
                     ("module is not running", lambda: w.services.clear())):
    kept = w.tasks.list
    change()
    w.run("follow", 6 * HOUR)
    st = w.state()
    check(f"the queue {what}: the running download is not written off", st["inflight"]["task"] == "t1"
          and st["follows"]["101"]["backfill"] == "running" and what in w.follow.text, (st["inflight"], w.follow.text))
    w.tasks.list = kept
w.services.update(w.tasks.provides())
finish_download()
w.run("follow", 600)
check("... and finished once the queue answers", w.state()["follows"]["101"]["backfill"] == "done")
for what, answer in (("ValueError", ValueError("Rejected")), ("RuntimeError", RuntimeError("not loaded")), ("None", "none")):
    w = World()
    w.on.add("backfill")
    w.tasks.answer = answer
    w.run("follow", 6 * HOUR)
    st = w.state()
    check(f"queueing gives {what}: the artist waits as before, nothing counted against them", st["inflight"] is None
          and st["follows"]["101"]["backfill"] == "pending" and st["follows"]["101"]["attempts"] == 0
          and "did not take" in w.follow.text, (st["follows"]["101"], w.follow.text))
    w.tasks.answer = None
    w.run("follow", 600)
    check("... and is queued once it is taken", len(w.tasks.queued) == 1, w.tasks.queued)

# ============================================================ restarts keep the pace
limits.TAGS_BATCH = 1           # one work a request: as many requests with a small library
w = World(works=1200)
w.on.add("tags")
w.run("tags", 12 * DAY)
times = w.site.times("tags")
hours = [time.localtime(t).tm_hour for t in times]
per_day = {}
for t in times:
    per_day[time.strftime("%Y-%m-%d", time.localtime(t))] = per_day.get(time.strftime("%Y-%m-%d", time.localtime(t)), 0) + 1
check("tags, twelve days: never in the quiet hours, also not after a long pause", len(times) == 1200
      and not any(2 <= h < 8 for h in hours), sorted(set(hours)))
check("... at most 150 a day, at least 20 s apart", max(per_day.values()) <= 150
      and min(b - a for a, b in zip(times, times[1:])) >= 20, per_day)


def pace(world):
    with contextlib.closing(sqlite3.connect(world.file("pixiv_tags.sqlite3"))) as conn:
        return dict(conn.execute("SELECT key, value FROM pace").fetchall()), dict(conn.execute("SELECT day, n FROM daily"))


w = World(works=1500)
w.on.add("tags")
rng = random.Random(3)
gone_by = w.clock.t
restarts = 0
while w.clock.t < NOON + 6 * DAY:
    w.run("tags", rng.uniform(100, 4000))
    restarts += 1
times = w.site.times("tags")
check(f"tags, {restarts} restarts in six days: still at least 20 s apart", min(b - a for a, b in zip(times, times[1:])) >= 20)
check("... never at night, and every request counted", not any(2 <= time.localtime(t).tm_hour < 8 for t in times)
      and sum(pace(w)[1].values()) == len(times), (len(times), pace(w)[1]))
run_length, longest = 1, 1
for a, b in zip(times, times[1:]):
    run_length = run_length + 1 if b - a < 25 * 60 else 1
    longest = max(longest, run_length)
check("... no session longer than 13 requests: a restart begins none anew", longest <= 13, longest)

w = World(works=100)
w.on.add("tags")
while not (w.site.asked and pace(w)[0]["next_at"] - w.clock.t > 20 * 60):
    w.run("tags", 200)
rest_ends, n = pace(w)[0]["next_at"], len(w.site.asked)
while w.clock.t + 300 < rest_ends:
    w.run("tags", 160)
check("restarted again and again in a rest: no request before it is over", len(w.site.asked) == n)
w.run("tags", 2 * HOUR)
check("... and the next one is not earlier than planned", w.site.asked[n][0] >= rest_ends)

w = World(works=30)
w.on.add("tags")
w.site.say = [(429, ""), (429, ""), (429, "")]
w.run("tags", 200)
w.run("tags", 200)
w.run("tags", HOUR)
w.run("tags", 2 * HOUR)
a, b, c, d = w.site.times("tags")[:4]
check("a refusal: 15 min, then 30, then 60, also across restarts", 900 <= b - a <= 1300 and 1800 <= c - b <= 2300
      and 3600 <= d - c <= 4300, (b - a, c - b, d - c))
check("... an answer resets it", "throttle" not in pace(w)[0], pace(w)[0])
w = World(works=30)
w.on.add("tags")
w.site.say = [pixiv_part.PixivError("session", "no pixiv cookie")]
w.run("tags", 200)
w.run("tags", 2 * HOUR)
a, b = w.site.times("tags")[:2]
check("signed out: an hour, also across a restart", b - a >= HOUR, b - a)

w = World(works=300)
w.on.add("tags")
w.new()
busy_from = w.clock.t + 600
w.at(600, lambda: w.tasks.list.append({"id": "x", "url": "u", "category": "pixiv", "status": "Running"}))
w.at(5 * HOUR, w.tasks.list.clear)
w.run("tags", 8 * HOUR)
times = w.site.times("tags")
check("a pixiv download that begins during a pause is seen after it", not [t for t in times
      if busy_from < t < busy_from - 600 + 5 * HOUR] and times[-1] > busy_from + 4 * HOUR, [t - busy_from for t in times])

w = World()
w.on.add("follow")


def server_dies():
    w.runner.stopping = True
    raise pixiv_part.Stopped()


w.site.during = server_dies
start = w.clock.t
for _ in range(20):
    w.run("follow", 300)
asked = w.site.times("follow")
check("twenty restarts, each in the middle of a request: one attempt in 15 min", len(asked) <= (w.clock.t - start) / 900 + 1
      and all(b - a >= 900 for a, b in zip(asked, asked[1:])), [t - start for t in asked])
w.site.during = None
w.run("follow", HOUR)
check("... and then the list is read", len(w.state()["follows"]) == 2 and not w.state()["reading_since"])
before = w.state()
asked = len(w.site.asked)
for _ in range(20):
    w.run("follow", 160)
after = w.state()
check("twenty restarts of a job at rest: only what was due anyway", len(w.site.asked) - asked <= 20 * 160 / 900 + 1,
      len(w.site.asked) - asked)
check("... and nothing of the state is lost", all(after["follows"][m]["backfill"] == before["follows"][m]["backfill"]
      for m in before["follows"]) and after["feed_checked_at"] == before["feed_checked_at"])

w = World()
w.on.add("follow")
w.site.follows = [(str(i), "N") for i in range(200, 210)]
w.site.missing = "curl_cffi is not installed"
w.run("follow", 2 * HOUR)
check("the helper cannot work: said, no back-off, no attempt noted", "curl_cffi" in w.follow.text
      and w.follow.state == "waiting" and not os.path.exists(w.file("pixiv_follow_sync.json")), w.follow.text)
w.site.missing = None
w.run("follow", 600)
check("... and it begins as soon as it can", bool(w.site.asked))
w = World(works=30)
w.on.add("tags")
w.site.missing = "curl_cffi is not installed"
w.run("tags", 2 * HOUR)
check("... the tag job counts no request for it", pace(w)[1] == {}, pace(w)[1])

old = limits.TAGS_GAP, limits.TAGS_LONG_GAP_CHANCE, limits.TAGS_REST, limits.FOLLOW["sweep_interval_s"]
w = World(works=300)
w.on.add("tags")
w.new()


def slower():
    limits.TAGS_GAP, limits.TAGS_REST = (700, 700), (700, 700)
    limits.TAGS_LONG_GAP_CHANCE = 0


w.at(2 * HOUR, slower)
start = w.clock.t
w.run("tags", 8 * HOUR)
late = [t for t in w.site.times("tags") if t - start > 4 * HOUR]
check("a limit changed while the job runs holds from the next request", {round(b - a) for a, b in zip(late, late[1:])} == {700},
      [round(b - a) for a, b in zip(late, late[1:])])
limits.TAGS_GAP, limits.TAGS_LONG_GAP_CHANCE, limits.TAGS_REST = old[:3]
limits.TAGS_BATCH = 30
w = World()
w.on.add("follow")
w.site.follows, w.site.works = [("102", "B")], {}
os.makedirs(os.path.join(w.base, "web_files", "downloads", "pixiv", "B (102)"))
for i in range(12):
    with open(os.path.join(w.base, "web_files", "downloads", "pixiv", "B (102)", f"{i}_p0.jpg"), "wb") as fh:
        fh.write(b"x")
w.new()
w.at(3 * HOUR, lambda: limits.FOLLOW.update(sweep_interval_s=2 * HOUR))
start = w.clock.t
w.run("follow", 12 * HOUR)
limits.FOLLOW["sweep_interval_s"] = old[3]
sweeps = [t - start for t, _, p in w.site.asked if "profile/all" in p]
check("... of the follow job too: one artist in 15 min, then in 2 h", len([t for t in sweeps if t < 3 * HOUR]) in range(9, 13)
      and len([t for t in sweeps if t > 3 * HOUR]) in (4, 5), sweeps)

# ============================================================ what pixiv's answers mean
site = Site(Clock())
px = pixiv_part.Pixiv(site, "follow", contextlib.nullcontext, lambda s: None)


def kind(status, text, ask=lambda: px.work_ids("101")):
    site.say = [(status, text)]
    try:
        return ask()
    except pixiv_part.PixivError as exc:
        return exc.kind


gone = json.dumps({"error": True, "message": "left"})
check("429, 503 and a page that is no JSON: throttled", [kind(429, "{}"), kind(503, ""), kind(200, "<html>")]
      == ["throttled"] * 3)
check("401 and 403 for the follow list: signed out", [kind(s, "{}", lambda: px.following(0)) for s in (401, 403)]
      == ["session"] * 2)
check("an error for one artist: gone; for the feed: other, but 404: gone", [kind(200, gone), kind(200, gone,
      lambda: px.feed_page(1)), kind(404, gone, lambda: px.feed_page(1))] == ["gone", "other", "gone"])
check("JSON that is no answer of pixiv's: other", kind(200, "[1]") == "other")
check("no works at all is an empty answer", kind(200, json.dumps({"error": False, "body": {"illusts": [], "manga": []}}))
      == set())
site.follows = [(str(i), "N%d" % i) for i in range(1, 6)]
site.asked.clear()
check("the follow list: public and private, in order", px.following(0) == site.follows
      and ["rest=show" in p for _, _, p in site.asked] == [True, False], site.asked)

# ============================================================ real threads: safe restart and shutdown
import graceful_restart  # noqa: E402  (next to the staged server.py, which module_part put on the path)

quick = {"FIRST_ACTION_S": 0, "SOLO_WATCH_S": 0, "TICK_S": 0.05, "TAGS_GAP": (0.05, 0.06), "TAGS_LONG_GAP_CHANCE": 0,
         "TAGS_REST": (0.05, 0.06), "TAGS_QUIET_HOURS": None, "TAGS_BUSY_WAIT_S": 0.05, "TAGS_DAILY_CAP": 10 ** 6}
normal = {name: getattr(limits, name) for name in quick}
for name, value in quick.items():
    setattr(limits, name, value)
limits.FOLLOW["request_gap_s"] = 0


def threads(*on, works=30 * 3000):
    world = World(works=works)
    world.on.update(on)
    world.exits = []
    world.restart = graceful_restart.RestartCoordinator(exit_fn=lambda: world.exits.append(time.time()), poll_s=0.02,
                                                        log=lambda text: None)
    world.hold = world.restart.hold_while_draining
    world.site.clock = runner_part.Clock
    world.new(clock=runner_part.Clock)
    world.restart.add_probe("pixiv sync", world.runner.busy)
    return world


w = threads("tags")
w.runner.start()
check("threads: the tag job works", eventually(lambda: len(w.site.asked) >= 3), w.tags.status())
out, answer = threading.Event(), threading.Event()
w.site.during = lambda: (out.set(), answer.wait(20))
eventually(out.is_set)
w.restart.request(by="check")
eventually(lambda: w.restart.status()["waiting_on"])
time.sleep(0.2)
check("a safe restart waits for a request that is out", not w.exits and "pixiv tags" in
      str(w.restart.status()["waiting_on"]), w.restart.status())
n = len(w.site.asked)
w.site.during = None
answer.set()
check("... goes through once the answer is stored", eventually(lambda: w.exits))
with contextlib.closing(sqlite3.connect(w.file("pixiv_tags.sqlite3"))) as conn:
    check("... which it is", conn.execute("SELECT COUNT(*) FROM works").fetchone()[0] == 30 * n, n)
check("... and no other request began", len(w.site.asked) == n)
w.runner.stop()

w = threads("tags")
other_work = ["a download"]
w.restart.add_probe("downloads", lambda: other_work)
w.restart.request(by="check")
w.runner.start()
eventually(lambda: w.tags.state == "waiting" or w.site.started)
time.sleep(0.3)
check("while a restart drains for others no request goes out, and none is counted", not w.site.asked
      and pace(w)[1] == {}, w.site.asked)
check("... the job holds nothing up", [x["what"] for x in w.restart.status()["waiting_on"]] == ["downloads"],
      w.restart.status()["waiting_on"])
w.restart.cancel()
check("... called off: it goes on", eventually(lambda: w.site.asked))
w.runner.stop()

w = threads("follow", "backfill")
w.tasks.begun, w.tasks.go_on = threading.Event(), threading.Event()
w.runner.start()
check("threads: the follow job comes to queueing a gallery", w.tasks.begun.wait(10), w.follow.status())
stopper = threading.Thread(target=w.runner.stop)
stopper.start()
time.sleep(0.2)
check("the server stops while a download is being queued: it waits", stopper.is_alive())
w.tasks.go_on.set()
stopper.join(10)
check("... until the task's id is in the state file", w.tasks.queued and (w.state()["inflight"] or {}).get("task") == "t1",
      w.state()["inflight"])
w.runner.jobs[0].thread.join(5)
check("... and the thread ends, the helper process too", not w.follow.thread.is_alive() and not w.site.running)
w.follow.thread = None
w.new(clock=runner_part.Clock)
w.tasks.begun = None
w.runner.start()
check("... and the next server follows that download up", eventually(lambda: "a download is queued or running"
      == w.follow.text) and len(w.tasks.queued) == 1, w.follow.status())
w.runner.stop()

w = threads("follow", "backfill")
w.tasks.begun, w.tasks.go_on = threading.Event(), threading.Event()
w.runner.start()
w.tasks.begun.wait(10)
t0 = time.monotonic()
w.runner.stop()
took = time.monotonic() - t0
check("a queue that does not answer holds the shutdown up 3 s at most", 2.5 <= took <= 5, took)
w.tasks.go_on.set()

w = threads("follow", "tags")
w.runner.media_index = lambda: 1 / 0
w.runner.start()
check("one job fails, the other goes on", eventually(lambda: w.tags.state == "error" and w.site.times("follow")),
      (w.tags.status(), w.follow.status()))
w.runner.stop()
t0 = time.monotonic()
for job in w.runner.jobs:
    job.thread.join(5)
check("both threads end with the server, also from a long wait", not any(j.thread.is_alive() for j in w.runner.jobs)
      and time.monotonic() - t0 < 3)

# ============================================================ the helper process, for real
STAND_IN = '''
import json, os, sys, time
class Cookies(dict):
    def set(self, name, value, domain=None):
        self[name] = value
class Answer:
    def __init__(self, status, content):
        self.status_code, self.content = status, content
class Session:
    made = 0
    def __init__(self, impersonate=None):
        Session.made += 1
        self.n, self.impersonate, self.cookies, self.asked = Session.made, impersonate, Cookies(), 0
    def get(self, url, headers=None, timeout=None):
        self.asked += 1
        print("a library that prints")
        mode = open(os.environ["STAND_IN_MODE"]).read()
        if mode == "crash":
            os._exit(139)
        if mode == "hang":
            time.sleep(60)
        if mode == "error":
            raise OSError("connection refused, cookie " + self.cookies["PHPSESSID"])
        body = {"session": self.n, "asked": self.asked, "impersonate": self.impersonate, "headers": headers,
                "timeout": timeout, "cookie_ok": self.cookies["PHPSESSID"].startswith("77_"), "name": "\\u540d\\u524d\\n"}
        return Answer(200, json.dumps({"error": False, "body": body}, ensure_ascii=False).encode("utf-8"))
'''
HELP = os.path.join(TMP, "help")
os.makedirs(os.path.join(HELP, "PixivUtil2"))
VENV = os.path.join(HELP, "PixivUtil2", "pixiv_venv")
subprocess.run([sys.executable, "-m", "venv", "--without-pip", VENV], check=True)
python = os.path.join(VENV, *(("Scripts", "python.exe") if os.name == "nt" else ("bin", "python")))
site_packages = subprocess.run([python, "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"], check=True,
                               capture_output=True, text=True).stdout.strip()
MODE = os.environ["STAND_IN_MODE"] = os.path.join(TMP, "mode")


def mode(text):
    with open(MODE, "w") as fh:
        fh.write(text)


def config_ini(cookie, extra=""):
    with open(os.path.join(HELP, "PixivUtil2", "config.ini"), "w", encoding="utf-8") as fh:
        fh.write("[Authentication]\ncookie = %s\nuserAgentImpersonation = chrome1\n%s" % (cookie, extra))


mode("")
SECRET = "77_verysecret%value"
config_ini(SECRET)
ASK = "https://www.pixiv.net/ajax/user/77/profile/all?lang=en"


def fails(fn):
    try:
        fn()
    except (pixiv_part.PixivError, pixiv_part.NotReady) as exc:
        return type(exc).__name__, getattr(exc, "kind", None), str(exc)
    return None


default = pixiv_part.Helper(HELP).python.replace("\\", "/")
check("its Python is PixivUtil2's own", default.endswith("/PixivUtil2/pixiv_venv/bin/python"), default)
missing = fails(pixiv_part.Helper(TMP).start)
check("no such Python: not ready, and it says so", missing and missing[0] == "NotReady" and "is not there" in missing[2], missing)
helper = pixiv_part.Helper(HELP, python=python)
missing = fails(helper.start)
check("no curl_cffi: not ready, and it says so", missing and missing[0] == "NotReady" and "curl_cffi" in missing[2]
      and helper.pid() is None, missing)

os.makedirs(os.path.join(site_packages, "curl_cffi"))
open(os.path.join(site_packages, "curl_cffi", "__init__.py"), "w").close()
with open(os.path.join(site_packages, "curl_cffi", "requests.py"), "w") as fh:
    fh.write(STAND_IN)
answer = helper.ask("follow", url=ASK)
body = json.loads(answer["text"])["body"]
check("an answer comes back whole, whatever the library prints", answer["status"] == 200 and body["name"] == "名前\n", answer)
check("... asked with the cookie, the browser's name and a referer", body["cookie_ok"] and body["impersonate"] == "chrome1"
      and body["headers"] == {"Referer": "https://www.pixiv.net/"} and body["timeout"] == 60, body)
check("the account is the cookie's", helper.ask("follow", account=True)["account"] == "77")
second = json.loads(helper.ask("tags", url=ASK)["text"])["body"]
third = json.loads(helper.ask("follow", url=ASK)["text"])["body"]
check("each job has a session of its own, and keeps it", (body["session"], second["session"], third["session"],
      third["asked"]) == (1, 2, 1, 2), (body, second, third))
config_ini("77_refreshed")
check("a cookie PixivUtil2 refreshed is used", json.loads(helper.ask("follow", url=ASK)["text"])["body"]["session"] == 3)
config_ini(SECRET)
check("one process for all of it", helper.pid() and helper.pid() == helper._proc.pid)
shown = " ".join(psutil.Process(helper.pid()).cmdline())
check("the cookie is not in its arguments", "verysecret" not in shown, shown)
refused = [fails(lambda url=url: helper.ask("follow", url=url)) for url in (
    "https://example.org/ajax/user/1", "http://www.pixiv.net/ajax/user/1", "https://www.pixiv.net/logout.php",
    "https://www.pixiv.net/ajax/../logout.php", "https://www.pixiv.net.evil.example/ajax/x", "file:///etc/passwd", None)]
check("another address is refused", all(r and r[1] == "other" and "not an address" in r[2] for r in refused), refused)
check("... the tag job's own address is not", json.loads(helper.ask("tags", url=tags.batch_url(5, [1, 2]))["text"]))
mode("error")
failed = fails(lambda: helper.ask("follow", url=ASK))
check("a connection error is a failed request, without the cookie in its text", failed and failed[1] == "other"
      and "connection refused" in failed[2] and "verysecret" not in failed[2], failed)
mode("crash")
pid = helper.pid()
failed = fails(lambda: helper.ask("follow", url=ASK))
check("it crashes: a failed request, nothing worse", failed and failed[1] == "other" and "ended" in failed[2], failed)
mode("")
check("... the next request starts another", helper.ask("follow", url=ASK)["status"] == 200 and helper.pid() != pid)
mode("hang")
limits.ANSWER_TIMEOUT_S, keep = 1, limits.ANSWER_TIMEOUT_S
pid, t0 = helper.pid(), time.monotonic()
failed = fails(lambda: helper.ask("follow", url=ASK))
check("it hangs: ended after its time, a failed request", failed and failed[1] == "other" and "within 1 s" in failed[2]
      and time.monotonic() - t0 < 5 and eventually(lambda: not psutil.pid_exists(pid)), failed)
limits.ANSWER_TIMEOUT_S = keep
outcome = []


def ask_until_stopped():
    try:
        helper2.ask("follow", url=ASK)
    except Exception as exc:
        outcome.append(type(exc).__name__)


helper2 = pixiv_part.Helper(HELP, python=python)
asking = threading.Thread(target=ask_until_stopped)
helper2.start()
asking.start()
time.sleep(0.5)
t0 = time.monotonic()
helper2.close()
asking.join(10)
check("the server stops during a request: over at once, and no failure is noted", outcome == ["Stopped"]
      and time.monotonic() - t0 < 3, outcome)
mode("")
try:
    helper2.start()
    again = None
except pixiv_part.Stopped:
    again = "Stopped"
check("... and none is started after it", again == "Stopped" and helper2.pid() is None)
for name, cookie, extra in (("no cookie", "", ""), ("a file that cannot be read", SECRET, "verysecret line\n")):
    config_ini(cookie, extra)
    failed = fails(lambda: helper.ask("follow", url=ASK))
    check(f"{name}: signed out, and the text quotes nothing of the file", failed and failed[1] == "session"
          and "verysecret" not in failed[2], failed)
config_ini("abc")
failed = fails(lambda: helper.ask("follow", account=True))
check("a cookie without an account: signed out", failed and failed[1] == "session", failed)
config_ini(SECRET)
helper.stop()
check("stopped: gone", helper.pid() is None)

rubbish = os.path.join(TMP, "rubbish.py")
for what, lines, expect in (
        ("rubbish instead of its first word", "print('hello')", ("NotReady", None)),
        ("rubbish instead of an answer", "print('{\"ready\": true}')\ninput()\nprint('%%%')", ("PixivError", "other")),
        ("the answer to another request", "print('{\"ready\": true}')\ninput()\nprint('{\"n\": 99, \"status\": 200}')",
         ("PixivError", "other")),
        ("JSON that is no object", "print('{\"ready\": true}')\ninput()\nprint('[]')", ("PixivError", "other"))):
    with open(rubbish, "w") as fh:
        fh.write(lines + "\nimport time\ntime.sleep(30)\n")
    bad = pixiv_part.Helper(HELP, python=python)
    bad.script = rubbish
    failed = fails(lambda: bad.ask("follow", url=ASK))
    check(f"{what}: not taken for one, and the process is ended", failed and failed[:2] == expect and bad.pid() is None, failed)

lone = subprocess.Popen([python, "-I", "-u", helper.script, helper.config], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
ready = json.loads(lone.stdout.readline())
lone.stdin.close()
try:
    ended = lone.wait(10) == 0
except subprocess.TimeoutExpired:
    lone.kill()
    ended = False
check("a server that was killed leaves none behind: it ends with its input", ready == {"ready": True} and ended)

# ... and all of it together: the module as the server runs it, threads and helper process
runner = module_runner
runner.helper.python, runner.helper.config = python, helper.config
runner.old_programs = lambda: []
module_media = os.path.join(TMP, "module_media.sqlite3")
media_index(module_media, range(1, 31), member=77)
runner.media_index = lambda: module_media
part.host.start()


def job_status(name):
    return web.get("/api/settings/pixiv-sync", headers={"X-Test": "admin"}).get_json()["jobs"][name]


time.sleep(0.3)
check("the server starts it: off, no process", job_status("tags")["state"] == "off" and runner.helper.pid() is None)
CONFIG["pixiv_sync"]["tags"] = True
part.host.emit("settings.changed", {"pixiv_sync.tags": True})
check("switched on: it asks through the helper process, and the page can say so", eventually(
      lambda: job_status("tags")["last_request"] and job_status("tags").get("requests_today")), job_status("tags"))
pid = runner.helper.pid()
CONFIG["pixiv_sync"]["tags"] = False
part.host.emit("settings.changed", {"pixiv_sync.tags": False})
check("switched off: the process is gone within seconds", pid and eventually(lambda: job_status("tags")["state"] == "off"
      and runner.helper.pid() is None and not psutil.pid_exists(pid)), job_status("tags"))
part.host.shutdown()
check("the server's shutdown ends both threads", eventually(lambda: not any(j.thread.is_alive() for j in runner.jobs)))

for name, value in normal.items():
    setattr(limits, name, value)
shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS" if ok else "SOME CHECKS FAILED")
