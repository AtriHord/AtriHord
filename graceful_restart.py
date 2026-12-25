"""Safe restart of the server: drain, then exit and let systemd bring it back.

A plain SIGTERM ends the process at once: running downloads are killed and
requeued, a live upscale or a 3D upload is cut off mid-transfer. A restart
asked for through here instead

  1. stops STARTING work: the download pipelines, the upscale worker and the
     3D dispatcher call hold_while_draining() before they take the next job,
     and sit there (their job stays queued and persisted) until the restart
     happens or is called off;
  2. waits until nothing is running any more - every registered probe says
     what of its kind is still busy - or until the deadline;
  3. runs the on-exit hooks (flush what is only in memory) and calls exit_fn,
     which in the server sends itself SIGTERM: the existing shutdown handler
     then requeues whatever is still running (only if the deadline cut it
     off) and exits; Restart=always starts it again.

Two ways to ask, both ending in request():
  * HTTP, admin or API key: POST /api/admin/restart {timeout_s, force, reason},
    GET for the status, DELETE to call it off;
  * on the host, no key needed: write restart_request.json next to server.py
    and send the process SIGUSR1 (SIGUSR2 calls it off). safe_restart.py does
    both and follows the status file until the new process is up.

The status is kept in restart_status.json (atomically rewritten every poll),
so a caller on the host can follow it without HTTP, and the next process reads
it at start-up to report when the last restart happened and how it ended.
"""
import json
import os
import threading
import time

DEFAULT_TIMEOUT_S = 1200          # 20 min: long enough for most single downloads
MAX_TIMEOUT_S = 24 * 3600
STATUS_NAME = "restart_status.json"
REQUEST_NAME = "restart_request.json"


def _clean_timeout(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_S
    if value != value:            # NaN
        return DEFAULT_TIMEOUT_S
    return max(0.0, min(float(MAX_TIMEOUT_S), value))


class RestartCoordinator:
    def __init__(self, exit_fn, state_dir=None, clock=time.time, poll_s=2.0, log=print):
        self._exit_fn = exit_fn
        self._clock = clock
        self._poll_s = poll_s
        self._log = log
        self._lock = threading.Lock()
        self._changed = threading.Event()          # wakes the drain loop (cancel, force, shorter deadline)
        self._open = threading.Condition(self._lock)   # workers held while draining wait on it
        self._probes = []                          # (name, fn) - fn() -> list of short strings
        self._on_exit = []                         # (name, fn)
        self._state = "idle"                       # idle | draining | exiting
        self._req = None
        self._waiting = []
        self._thread = None
        self.status_path = os.path.join(state_dir, STATUS_NAME) if state_dir else None
        self.request_path = os.path.join(state_dir, REQUEST_NAME) if state_dir else None
        self.last_restart = self._read_last()

    # ---- wiring
    def add_probe(self, name, fn):
        """fn() returns a list of short descriptions of what of this kind is
        still running (empty: nothing). A probe that raises counts as busy
        with its error, so a broken probe holds the restart until the deadline
        instead of letting it through blind."""
        self._probes.append((name, fn))

    def on_exit(self, name, fn):
        self._on_exit.append((name, fn))

    # ---- what workers call
    def draining(self):
        return self._state != "idle"

    def hold_while_draining(self):
        """Blocks while a restart is pending. Returns when it is called off; when
        it goes through the process ends and this never returns."""
        with self._open:
            while self._state != "idle":
                self._open.wait(5)

    # ---- asking
    def request(self, by="", reason="", timeout_s=None, force=False, again=False):
        """Starts a drain, or adjusts the one running: a second request can make
        the deadline shorter (never longer) or force it. again: nobody else will
        start the server, so it is to do that itself; server.py asks
        starts_again() when it ends. Returns the status."""
        now = self._clock()
        timeout_s = _clean_timeout(DEFAULT_TIMEOUT_S if timeout_s is None else timeout_s)
        with self._lock:
            if self._state == "idle":
                self._req = {"by": str(by or "")[:120], "reason": str(reason or "")[:300],
                             "requested_at": now, "deadline": now + timeout_s,
                             "timeout_s": timeout_s, "force": bool(force), "again": bool(again)}
                self._state = "draining"
                self._waiting = []
                self._thread = threading.Thread(target=self._run, daemon=True, name="safe-restart")
                self._thread.start()
                self._log(f"[Info] Restart requested by {self._req['by'] or '?'}"
                          f"{' (force)' if force else ''}: draining, at most {timeout_s:.0f}s"
                          f"{' - ' + self._req['reason'] if self._req['reason'] else ''}")
            else:
                self._req["deadline"] = min(self._req["deadline"], now + timeout_s)
                self._req["force"] = self._req["force"] or bool(force)
                self._req["again"] = self._req["again"] or bool(again)
        self._changed.set()
        return self.status()

    def cancel(self, by=""):
        """Calls a drain off; held workers carry on. Too late once it is exiting."""
        with self._open:
            if self._state != "draining":
                return False
            self._state = "idle"
            self._log(f"[Info] Restart called off by {by or '?'}: back to work")
            self._req = dict(self._req, cancelled_at=self._clock(), cancelled_by=str(by or "")[:120])
            self._open.notify_all()
        self._changed.set()
        self._write_status()
        return True

    def starts_again(self):
        """The process ends because of a request that asked for `again` (and was not called off)."""
        with self._lock:
            return self._state == "exiting" and bool(self._req["again"])

    def handle_signal_request(self):
        """SIGUSR1: the arguments come from restart_request.json (optional) and
        are consumed with it."""
        args = {}
        if self.request_path:
            try:
                with open(self.request_path, encoding="utf-8") as fh:
                    args = json.load(fh) or {}
            except (OSError, ValueError):
                args = {}
            try:
                os.remove(self.request_path)
            except OSError:
                pass
        if not isinstance(args, dict):
            args = {}
        return self.request(by=args.get("by") or "signal", reason=args.get("reason") or "",
                            timeout_s=args.get("timeout_s"), force=bool(args.get("force")))

    # ---- looking
    def blockers(self):
        out = []
        for name, fn in self._probes:
            try:
                items = list(fn() or [])
            except Exception as exc:
                items = [f"probe failed: {type(exc).__name__}: {exc}"[:200]]
            if items:
                out.append({"what": name, "items": [str(i)[:200] for i in items[:20]],
                            "count": len(items)})
        return out

    def status(self):
        with self._lock:
            st = {"state": self._state, "pid": os.getpid(), "now": self._clock(),
                  "waiting_on": list(self._waiting)}
            if self._req:
                st["request"] = dict(self._req)
                if self._state != "idle":
                    st["seconds_left"] = max(0.0, round(self._req["deadline"] - st["now"], 1))
        if self.last_restart:
            st["last_restart"] = self.last_restart
        return st

    # ---- the drain
    def _run(self):
        while True:
            waiting = self.blockers()
            with self._lock:
                if self._state != "draining":
                    return                                  # called off
                self._waiting = waiting
                now = self._clock()
                force, late = self._req["force"], now >= self._req["deadline"]
                if not waiting or force or late:
                    self._state = "exiting"
                    self._req["outcome"] = ("forced" if force and waiting else
                                            "deadline" if waiting else "drained")
                    self._req["exiting_at"] = now
            if self._state == "exiting":
                break
            self._write_status()
            self._changed.wait(self._poll_s)
            self._changed.clear()
        self._log(f"[Info] Restart: {self._req['outcome']}"
                  + (f", cut off: {[w['what'] for w in waiting]}" if waiting else "")
                  + (" - starting the server again" if self._req["again"] else " - exiting for systemd to start the server again"))
        for name, fn in self._on_exit:
            try:
                fn()
            except Exception as exc:
                self._log(f"[Warning] Restart: on-exit step {name} failed: {exc}")
        self._write_status()
        self._exit_fn()

    # ---- the status file
    def _write_status(self):
        if not self.status_path:
            return
        try:
            tmp = self.status_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.status(), fh, indent=1)
            os.replace(tmp, self.status_path)
        except OSError as exc:
            self._log(f"[Warning] Restart status not written: {exc}")

    def _read_last(self):
        """What the previous process wrote. An "exiting" record means it went
        down through here; this process is its successor."""
        if not self.status_path:
            return None
        try:
            with open(self.status_path, encoding="utf-8") as fh:
                old = json.load(fh) or {}
        except (OSError, ValueError):
            return None
        last = old.get("last_restart")
        if old.get("state") == "exiting" and old.get("request"):
            last = dict(old["request"], old_pid=old.get("pid"), back_at=self._clock(),
                        cut_off=[w.get("what") for w in old.get("waiting_on") or []])
        return last

    def announce_up(self):
        """Called once the server is ready: the status file now names this pid,
        which is how safe_restart.py knows the new process is up."""
        self._write_status()
