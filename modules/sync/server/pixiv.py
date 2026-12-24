"""What the two jobs ask of pixiv, and the process that asks it (pixiv_helper.py).

Pixiv      the few reads the jobs need, and what pixiv's answers mean
Helper     starts the process, hands it one request at a time, ends it when it hangs

Nothing here decides when a request goes out: that is follow.py and tags.py. A crash, a hang or rubbish from the
process is an ordinary failed request (PixivError "other"), so the jobs' own back-off applies before it is started
again.
"""
import json
import os
import queue
import subprocess
import threading

from . import limits

AJAX = "https://www.pixiv.net/ajax/"


class PixivError(Exception):
    """kind: "throttled" (back off), "session" (cookie no longer signed in),
    "gone" (this artist left pixiv or is hidden), "other"."""

    def __init__(self, kind, msg):
        super().__init__(msg)
        self.kind = kind


class NotReady(Exception):
    """Nothing was asked, and nothing can be until somebody does something: PixivUtil2's Python is not there, or the
    old program still runs. Not a failed request; the text says what is in the way."""


class Stopped(Exception):
    """The job was switched off, or the server is stopping: raised out of a wait, to end what the job is doing."""


class Helper:
    def __init__(self, base_dir, log=print, python=None):
        self.python = python or os.path.join(base_dir, "PixivUtil2", "pixiv_venv", "bin", "python")
        self.config = os.path.join(base_dir, "PixivUtil2", "config.ini")
        self.script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pixiv_helper.py")
        self.log = log
        self.turn = threading.Lock()        # held by the job whose request it is; the jobs take it (runner.py)
        self._guard = threading.Lock()      # self._proc and self._closed
        self._proc = None
        self._lines = None
        self._n = 0
        self._closed = False

    def pid(self):
        proc = self._proc
        return proc.pid if proc is not None and proc.poll() is None else None

    def start(self):
        """Runs and is ready, or NotReady with the reason."""
        if self.pid():
            return
        self.stop()
        if not os.path.isfile(self.python):
            raise NotReady("PixivUtil2's Python is not there (%s)" % self.python)
        options = {} if os.name == "nt" else {"start_new_session": True}    # Ctrl-C in a terminal is for the server
        with self._guard:
            if self._closed:
                raise Stopped()
            try:
                proc = subprocess.Popen([self.python, "-I", "-u", self.script, self.config],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, **options)
            except OSError as exc:
                raise NotReady("PixivUtil2's Python does not start (%s)" % exc)
            self._proc, self._lines = proc, queue.Queue()
        threading.Thread(target=self._read, args=(proc, self._lines), daemon=True, name="pixiv-helper-out").start()
        said = self._line(limits.HELPER_START_S)
        if not isinstance(said, dict) or not said.get("ready"):
            self.stop()
            if self._closed:
                raise Stopped()
            raise NotReady(str(said.get("missing")) if isinstance(said, dict) else
                           "the helper process %s when it should have started" % said)

    @staticmethod
    def _read(proc, lines):
        """Its output, line by line; None at the end, or when a line is longer than any answer."""
        try:
            while True:
                line = proc.stdout.readline(limits.ANSWER_MAX_BYTES)
                lines.put(line if line.endswith(b"\n") else None)
                if not line.endswith(b"\n"):
                    return
        except (OSError, ValueError):
            lines.put(None)

    def _line(self, timeout):
        """The next answer, a dict; else what came instead of one, in words."""
        try:
            line = self._lines.get(timeout=timeout)
            answer = json.loads(line) if line is not None else "ended"
        except queue.Empty:
            return "gave no answer within %d s" % timeout
        except ValueError:
            answer = None
        return answer if isinstance(answer, dict) or answer == "ended" else "gave an answer that is none"

    def ask(self, job, **what):
        """One request, one answer (a dict). The caller has the turn."""
        self.start()
        self._n += 1
        proc = self._proc
        try:
            proc.stdin.write(json.dumps(dict(what, n=self._n, job=job, timeout=limits.REQUEST_TIMEOUT_S))
                             .encode("ascii") + b"\n")
            proc.stdin.flush()
            answer = self._line(limits.ANSWER_TIMEOUT_S)
        except (OSError, ValueError):               # it is gone, or was ended while this wrote
            answer = "ended"
        if isinstance(answer, dict) and answer.get("n") != self._n:
            answer = "gave an answer that is none"
        if not isinstance(answer, dict):
            self.stop()
            if self._closed:
                raise Stopped()
            raise PixivError("other", "the helper process %s, asked for %s" % (answer, what.get("url") or "the account"))
        if answer.get("error"):
            raise PixivError(answer.get("kind") or "other", str(answer["error"]))
        return answer

    def stop(self):
        """End it; the next request starts another."""
        with self._guard:
            proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.log("[Warning] the pixiv helper process (pid %d) does not end" % proc.pid)

    def close(self):
        """End it for good: the server is stopping."""
        self._closed = True
        self.stop()


class Pixiv:
    """The few pixiv reads the jobs need, with PixivUtil2's own cookie and
    browser impersonation, so pixiv sees the same client either way.

    turn() is entered around each request: it waits until the request may go out (runner.py)."""

    def __init__(self, helper, job, turn, sleep):
        self.helper, self.job, self.turn, self.sleep = helper, job, turn, sleep

    def _get(self, url):
        with self.turn():
            answer = self.helper.ask(self.job, url=url)
        status = answer.get("status")
        if status in (429, 503):
            raise PixivError("throttled", f"{url}: HTTP {status}")
        if status in (401, 403) and "/following" in url:
            raise PixivError("session", f"{url}: HTTP {status}")
        try:
            data = json.loads(answer.get("text") or "")
        except ValueError:
            # Cloudflare's challenge page is HTML: treat it as being throttled.
            raise PixivError("throttled", f"{url}: HTTP {status}, not JSON")
        if not isinstance(data, dict):
            raise PixivError("other", f"{url}: HTTP {status}, not an answer of pixiv's")
        if data.get("error"):
            message = str(data.get("message") or "")
            if status in (400, 404) or "/profile/all" in url:
                raise PixivError("gone", f"{url}: {message or status}")
            raise PixivError("other", f"{url}: {message or status}")
        return data.get("body") or {}

    def own_id(self):
        with self.turn():
            return self.helper.ask(self.job, account=True)["account"]

    def following(self, gap_s):
        """[(member_id, name)] in pixiv's order (most recently followed first),
        public and private follows. Raises unless every page was read, so a
        failed read never looks like a wave of unfollows."""
        uid = self.own_id()
        out, seen = [], set()
        for rest in ("show", "hide"):
            offset = 0
            while True:
                body = self._get(f"{AJAX}user/{uid}/following"
                                 f"?offset={offset}&limit={limits.FOLLOWS_PAGE}&rest={rest}&lang=en")
                users = body.get("users") or []
                for u in users:
                    mid = str(u.get("userId") or "")
                    if mid.isdigit() and mid not in seen:
                        seen.add(mid)
                        out.append((mid, u.get("userName") or ""))
                offset += len(users)
                if not users or offset >= int(body.get("total") or 0):
                    break
                self.sleep(gap_s)
            self.sleep(gap_s)
        return out

    def work_ids(self, member_id):
        """Every illustration and manga id of one artist: one request."""
        body = self._get(f"{AJAX}user/{member_id}/profile/all?lang=en")
        ids = set()
        for key in ("illusts", "manga"):
            part = body.get(key) or {}
            ids.update(int(i) for i in part if str(i).isdigit())
        return ids

    def feed_page(self, page):
        """([(work_id, member_id)], is_last) - newest first."""
        body = self._get(f"{AJAX}follow_latest/illust?p={page}&mode=all&lang=en")
        ids = (body.get("page") or {}).get("ids") or []
        owner = {str(t.get("id")): str(t.get("userId") or "")
                 for t in (body.get("thumbnails") or {}).get("illust") or []}
        items = [(int(i), owner.get(str(i), "")) for i in ids if str(i).isdigit()]
        return items, bool((body.get("page") or {}).get("isLastPage")) or not items
