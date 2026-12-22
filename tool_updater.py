"""Keeps the downloaders (gallery-dl, yt-dlp) on their newest release.

User, 2026-11-29, after every Twitter download failed with "Exited code 4":
"Make the app auto-update gallery-dl and yt-dlp". Sites change their pages all
the time and both projects ship a fix within days, but nothing updated the
venv, so a fixed bug stayed broken until someone ran pip by hand.

How it works:
- Every CHECK_INTERVAL the newest version on PyPI is compared with the one in
  this venv. A failed download of a tool asks for an extra check (at most every
  FAIL_CHECK_MIN_GAP), because a failure is the most likely sign that a fix
  has just been released.
- A newer version is installed only while no process of that tool runs, so a
  running download never sees its package swapped underneath it (gallery-dl
  and yt-dlp import extractor modules lazily). While pip runs, a new download
  of that tool waits in before_launch() - seconds, not minutes.
- If the tool stays busy for PENDING_DRAIN_AFTER, new downloads of it are held
  (at most DRAIN_HOLD_MAX) so the running ones can finish and the update gets
  its gap.
- After installing, `python -m <module> --version` must report the new
  version. If pip or that check fails, the old version is put back.
- Exact versions are installed (pkg==X), so a release published during the
  check cannot slip in untested. yt-dlp is installed with its [default] extra:
  that pins the matching yt-dlp-ejs (YouTube's challenge solver), which must
  move together with yt-dlp.

State and a short history live in a JSON file for the Downloads > System tab.
Standalone on purpose: no import of server.py, so a harness can test it with a
throwaway venv and fake PyPI answers.
"""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.request

TOOLS = {
    "gallery-dl": {"dist": "gallery-dl", "spec": "gallery-dl", "module": "gallery_dl"},
    "yt-dlp": {"dist": "yt-dlp", "spec": "yt-dlp[default]", "module": "yt_dlp"},
}
MODULE_TO_TOOL = {t["module"]: name for name, t in TOOLS.items()}

CHECK_INTERVAL = 6 * 3600       # regular check
FAIL_CHECK_MIN_GAP = 30 * 60    # a failed download may ask for a check this often
BUSY_RETRY = 5 * 60             # an update waiting for the tool to go idle looks again
PENDING_DRAIN_AFTER = 6 * 3600  # busy this long -> hold new downloads so it drains
DRAIN_HOLD_MAX = 2 * 3600       # ...but never hold them longer than this
LAUNCH_GRACE = 15               # a launch announced this recently counts as running
PIP_TIMEOUT = 600
HISTORY_MAX = 50


def tool_of_cmd(cmd):
    """The tool a download command runs ("gallery-dl" / "yt-dlp"), else None.
    Commands look like [python, "-u", "-m", "gallery_dl", ...]."""
    try:
        i = list(cmd).index("-m")
        return MODULE_TO_TOOL.get(cmd[i + 1])
    except (ValueError, IndexError, TypeError):
        return None


def _pypi_latest(dist, timeout=20):
    req = urllib.request.Request(f"https://pypi.org/pypi/{dist}/json",
                                 headers={"User-Agent": "atrihord-tool-updater"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)["info"]["version"]


def _version_key(v):
    """Numeric compare for the plain release versions both projects use
    (1.32.21, 2026.11.23). Anything odd sorts as text, after the numbers."""
    parts = []
    for p in str(v).split("."):
        parts.append((0, int(p), "") if p.isdigit() else (1, 0, p))
    return parts


def same_version(a, b):
    """yt-dlp's `--version` prints 2026.01.05 while PyPI and pip say 2026.1.5."""
    return a is not None and b is not None and _version_key(a) == _version_key(b)


def is_newer(latest, installed):
    if not latest:
        return False
    if not installed:
        return True
    return _version_key(latest) > _version_key(installed)


class ToolUpdater:
    def __init__(self, python, state_path, *, enabled=lambda: True, log=print,
                 pypi_latest=_pypi_latest, process_iter=None, clock=time.time):
        self.python = python
        self.state_path = state_path
        self.enabled = enabled
        self.log = log
        self.pypi_latest = pypi_latest
        self.clock = clock
        self._process_iter = process_iter
        self._lock = threading.Lock()
        self._installing = {}         # tool -> True while pip runs
        self._draining = {}           # tool -> time a drain hold started
        self._launches = {}           # tool -> last before_launch() time
        self._ready = threading.Condition(self._lock)
        self._wake = threading.Event()
        self._fail_check_at = 0.0
        self._run_lock = threading.Lock()   # one check/update pass at a time
        self.state = self._load()

    # ------------------------------------------------------------ state

    def _load(self):
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                s = json.load(f)
            if isinstance(s, dict):
                s.setdefault("tools", {})
                s.setdefault("history", [])
                return s
        except (OSError, ValueError):
            pass
        return {"tools": {}, "history": [], "last_check": None}

    def _save(self):
        tmp = self.state_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, indent=1)
            os.replace(tmp, self.state_path)
        except OSError as exc:
            self.log(f"[tool-updater] could not save state: {exc}")

    def _tool_state(self, tool):
        return self.state["tools"].setdefault(tool, {})

    def _record(self, tool, frm, to, ok, error=None):
        entry = {"tool": tool, "from": frm, "to": to, "ok": ok, "at": self.clock()}
        if error:
            entry["error"] = str(error)[-600:]
        self.state["history"] = ([entry] + self.state["history"])[:HISTORY_MAX]
        self._tool_state(tool)["last_update"] = entry

    def snapshot(self):
        with self._lock:
            for _ in range(5):  # check() may be changing a dict right now
                try:
                    s = json.loads(json.dumps(self.state))
                    break
                except RuntimeError:
                    time.sleep(0.01)
            else:
                s = {"tools": {}, "history": []}
            for tool in TOOLS:
                t = s["tools"].setdefault(tool, {})
                t["installing"] = bool(self._installing.get(tool))
                t["holding"] = tool in self._draining
            s["enabled"] = bool(self.enabled())
            return s

    # ------------------------------------------------------------ hooks for server.py

    def before_launch(self, cmd, max_wait=900):
        """Call right before starting a downloader process. Waits while that
        tool is being installed (or drained for an update), then notes the
        launch so the updater does not start pip in the gap before the
        process shows up in the process list."""
        tool = tool_of_cmd(cmd)
        if not tool:
            return
        deadline = self.clock() + max_wait
        with self._ready:
            while (self._installing.get(tool) or tool in self._draining) and self.clock() < deadline:
                self._ready.wait(timeout=5)
            self._launches[tool] = self.clock()

    def download_failed(self, cmd):
        """A download of this command failed: maybe a fix is out already."""
        if not tool_of_cmd(cmd):
            return
        now = self.clock()
        if now - self._fail_check_at >= FAIL_CHECK_MIN_GAP:
            self._fail_check_at = now
            self._wake.set()

    def request_check(self):
        self._wake.set()

    # ------------------------------------------------------------ inspection

    def installed_version(self, tool):
        dist = TOOLS[tool]["dist"]
        try:
            out = subprocess.run(
                [self.python, "-c", "import importlib.metadata as m, sys; print(m.version(sys.argv[1]))", dist],
                capture_output=True, text=True, timeout=60)
            return (out.stdout.strip() or None) if out.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            return None

    def _module_version(self, tool):
        try:
            out = subprocess.run([self.python, "-m", TOOLS[tool]["module"], "--version"],
                                 capture_output=True, text=True, timeout=120)
            return out.stdout.strip().splitlines()[-1].strip() if out.returncode == 0 and out.stdout.strip() else None
        except (OSError, subprocess.SubprocessError):
            return None

    def _iter_cmdlines(self):
        if self._process_iter is not None:
            yield from self._process_iter()
            return
        import psutil
        for p in psutil.process_iter(["cmdline"]):
            try:
                yield p.info.get("cmdline") or []
            except Exception:
                continue

    def running(self, tool):
        """Is any process of this tool running (any caller: the download
        pipelines, music covers, jellyfin merge...), or was one just announced?"""
        if self.clock() - self._launches.get(tool, 0) < LAUNCH_GRACE:
            return True
        for cl in self._iter_cmdlines():
            if tool_of_cmd(cl) == tool:
                return True
            # the console script: `yt-dlp ...` or `python .../bin/yt-dlp ...`
            if any(os.path.basename(str(a)) == tool for a in cl[:2]):
                return True
        return False

    # ------------------------------------------------------------ the update

    def _pip(self, spec_version):
        return subprocess.run(
            [self.python, "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
             "--upgrade", spec_version],
            capture_output=True, text=True, timeout=PIP_TIMEOUT)

    def _install(self, tool, old, new):
        spec = TOOLS[tool]["spec"]
        self.log(f"[tool-updater] {tool}: installing {new} (was {old})")
        error = None
        try:
            r = self._pip(f"{spec}=={new}")
            if r.returncode != 0:
                error = "pip: " + (r.stderr or r.stdout).strip()
            else:
                got = self._module_version(tool)
                if not same_version(got, new):
                    error = f"after install `-m {TOOLS[tool]['module']} --version` said {got!r}, not {new!r}"
        except (OSError, subprocess.SubprocessError) as exc:
            error = f"{type(exc).__name__}: {exc}"
        if error is None:
            self.log(f"[tool-updater] {tool}: now {new}")
            return True, None
        self.log(f"[tool-updater] {tool}: update to {new} failed, putting {old} back: {error}")
        if old:
            try:
                rb = self._pip(f"{spec}=={old}")
                if rb.returncode != 0 or not same_version(self._module_version(tool), old):
                    error += f" | ROLLBACK to {old} FAILED: " + (rb.stderr or rb.stdout).strip()[-300:]
                    self.log(f"[tool-updater] {tool}: rollback to {old} failed")
            except (OSError, subprocess.SubprocessError) as exc:
                error += f" | ROLLBACK to {old} FAILED: {exc}"
        return False, error

    def _try_update(self, tool, old, new):
        """Install `new` if the tool is idle. Returns True when done (updated
        or failed for good), False when it has to wait for the tool to go idle."""
        ts = self._tool_state(tool)
        now = self.clock()
        pending = ts.get("pending_since") or now
        ts["pending_since"] = pending
        with self._lock:
            if now - pending >= PENDING_DRAIN_AFTER and tool not in self._draining:
                self._draining[tool] = now
                self.log(f"[tool-updater] {tool}: busy for {int((now - pending) / 3600)} h, "
                         "holding new downloads so the update gets a gap")
            if tool in self._draining and now - self._draining[tool] > DRAIN_HOLD_MAX:
                # Give up holding; try again with the next pending period.
                self._draining.pop(tool, None)
                ts["pending_since"] = now
                self._ready.notify_all()
            # Claim the install slot first, then look: a before_launch() that
            # got in earlier has stamped _launches and makes running() true.
            self._installing[tool] = True
        try:
            if self.running(tool):
                return False
            ok, error = self._install(tool, old, new)
            self._record(tool, old, new, ok, error)
            ts["installed"] = new if ok else old
            ts["failed_version"] = None if ok else new
            ts.pop("pending_since", None)
            return True
        finally:
            with self._lock:
                self._installing.pop(tool, None)
                if ts.get("pending_since") is None:
                    self._draining.pop(tool, None)
                self._ready.notify_all()

    def check(self):
        """One pass: look up versions, install what is newer and idle.
        Returns True when nothing is left waiting for an idle gap."""
        with self._run_lock:
            all_done = True
            now = self.clock()
            for tool in TOOLS:
                ts = self._tool_state(tool)
                installed = self.installed_version(tool)
                ts["installed"] = installed
                try:
                    latest = self.pypi_latest(TOOLS[tool]["dist"])
                    ts["latest"] = latest
                    ts["check_error"] = None
                except Exception as exc:
                    ts["check_error"] = f"{type(exc).__name__}: {exc}"[:300]
                    continue
                ts["checked_at"] = now
                if not is_newer(latest, installed):
                    ts.pop("pending_since", None)
                    continue
                if ts.get("failed_version") == latest:
                    # This exact release failed to install or verify; do not
                    # retry it every pass. The next release is tried normally.
                    continue
                if not self._try_update(tool, installed, latest):
                    all_done = False
            self.state["last_check"] = now
            self._save()
            return all_done

    def loop(self):
        """Thread body: first check soon after start, then every CHECK_INTERVAL,
        or sooner when asked or while an update waits for an idle gap."""
        delay = 120
        while True:
            self._wake.wait(timeout=delay)
            self._wake.clear()
            if not self.enabled():
                delay = CHECK_INTERVAL
                continue
            try:
                done = self.check()
            except Exception as exc:  # never let the thread die
                self.log(f"[tool-updater] check failed: {type(exc).__name__}: {exc}")
                done = True
            delay = CHECK_INTERVAL if done else BUSY_RETRY

    def start(self):
        threading.Thread(target=self.loop, daemon=True, name="tool-updater").start()


def create(base_dir, enabled=lambda: True, log=print):
    return ToolUpdater(sys.executable, os.path.join(base_dir, "tool_updates.json"),
                       enabled=enabled, log=log)
