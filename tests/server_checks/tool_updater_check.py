"""Harness for modules/downloads/server/tool_updater.py (auto-update of gallery-dl / yt-dlp).

Fakes pip, PyPI and the process list; nothing is installed and nothing in the
live app dir is touched (state goes to a temp dir).
    python tests/server_checks/tool_updater_check.py <server.py, or its folder>
Optional end-to-end with a real throwaway venv (network, ~1 min):
    python tests/server_checks/tool_updater_check.py <server.py> --e2e <venv python>
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
import types

src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import module_part  # noqa: E402

tu = module_part.submodule(os.path.join(src, "server.py") if os.path.isdir(src) else src, "downloads", "tool_updater")

FAILS = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def make(latest, installed, procs=None, pip_ok=True, verify=None):
    """An updater whose pip/PyPI/version probes are fakes.
    installed: {tool: version}, changed by the fake pip like the real one."""
    d = tempfile.mkdtemp()
    clock = Clock()
    procs = procs if procs is not None else []
    u = tu.ToolUpdater("python", os.path.join(d, "s.json"), log=lambda *_: None,
                       pypi_latest=lambda dist: latest[dist], process_iter=lambda: list(procs),
                       clock=clock)
    u.pip_calls = []
    u.installed_version = lambda tool: installed.get(tool)

    def fake_pip(spec_version):
        u.pip_calls.append(spec_version)
        spec, ver = spec_version.split("==")
        tool = next(t for t, v in tu.TOOLS.items() if v["spec"] == spec)
        ok = pip_ok(spec_version) if callable(pip_ok) else pip_ok
        if ok:
            installed[tool] = ver
        return types.SimpleNamespace(returncode=0 if ok else 1, stdout="", stderr="" if ok else "boom")
    u._pip = fake_pip
    u._module_version = (lambda tool: verify(tool, installed)) if verify else (lambda tool: installed.get(tool))
    u.clock_obj = clock
    return u


GDL = ["/v/bin/python", "-u", "-m", "gallery_dl", "x"]
YTD = ["/v/bin/python", "-u", "-m", "yt_dlp", "x"]

# --- helpers
check("tool_of_cmd gallery_dl", tu.tool_of_cmd(GDL) == "gallery-dl")
check("tool_of_cmd yt_dlp", tu.tool_of_cmd(YTD) == "yt-dlp")
check("tool_of_cmd other", tu.tool_of_cmd(["python", "PixivUtil2.py"]) is None)
check("is_newer gallery-dl", tu.is_newer("1.32.21", "1.32.18") and not tu.is_newer("1.32.18", "1.32.21"))
check("is_newer 1.32.9 < 1.32.10", tu.is_newer("1.32.10", "1.32.9"))
check("is_newer yt-dlp dates", tu.is_newer("2026.12.1", "2026.11.23"))
check("is_newer equal", not tu.is_newer("2026.11.23", "2026.11.23"))
check("is_newer nothing installed", tu.is_newer("1.0", None))
check("same_version zero-padded", tu.same_version("2026.01.05", "2026.1.5") and not tu.same_version(None, "1"))

# --- 0. yt-dlp's --version is zero-padded, pip's is not: still a success
inst0 = {"gallery-dl": "1.32.21", "yt-dlp": "2025.12.30"}
u0 = make({"gallery-dl": "1.32.21", "yt-dlp": "2026.1.5"}, inst0,
          verify=lambda tool, i: "2026.01.05" if tool == "yt-dlp" else i[tool])
u0.check()
check("padded --version: kept", inst0["yt-dlp"] == "2026.1.5" and u0.state["history"][0]["ok"] is True)


# --- 1. newer + idle -> installed, exact pins, yt-dlp with [default]
inst = {"gallery-dl": "1.32.18", "yt-dlp": "2026.11.23"}
u = make({"gallery-dl": "1.32.21", "yt-dlp": "2026.12.01"}, inst)
done = u.check()
check("idle: pass done", done)
check("idle: pip pinned", u.pip_calls == ["gallery-dl==1.32.21", "yt-dlp[default]==2026.12.01"])
check("idle: installed", inst == {"gallery-dl": "1.32.21", "yt-dlp": "2026.12.01"})
check("idle: history ok", [h["ok"] for h in u.state["history"]] == [True, True])
check("idle: state saved", os.path.exists(u.state_path))
u2 = tu.ToolUpdater("python", u.state_path)
check("state reloads", u2.state["tools"]["gallery-dl"]["last_update"]["to"] == "1.32.21")

# --- 2. up to date -> no pip
u = make({"gallery-dl": "1.32.21", "yt-dlp": "2026.11.23"}, {"gallery-dl": "1.32.21", "yt-dlp": "2026.11.23"})
check("current: done", u.check())
check("current: no pip", u.pip_calls == [])

# --- 3. busy -> waits, nothing installed, not holding launches yet
procs = [GDL]
inst = {"gallery-dl": "1.32.18", "yt-dlp": "2026.11.23"}
u = make({"gallery-dl": "1.32.21", "yt-dlp": "2026.11.23"}, inst, procs=procs)
check("busy: not done", not u.check())
check("busy: no pip", u.pip_calls == [])
check("busy: pending recorded", u.state["tools"]["gallery-dl"].get("pending_since"))
t0 = time.time(); u.before_launch(GDL, max_wait=2)
check("busy: launch not held", time.time() - t0 < 0.5)
check("busy: install flag cleared", not u._installing)
procs.clear()
u.clock_obj.t += tu.LAUNCH_GRACE + 1   # the launch above has gone stale
check("busy->idle: done", u.check())
check("busy->idle: installed", inst["gallery-dl"] == "1.32.21")
check("busy->idle: pending cleared", "pending_since" not in u.state["tools"]["gallery-dl"])

# --- 4. a launch just announced counts as running (closes the Popen gap)
inst = {"gallery-dl": "1.32.18", "yt-dlp": "2026.11.23"}
u = make({"gallery-dl": "1.32.21", "yt-dlp": "2026.11.23"}, inst)
u.before_launch(GDL)
check("fresh launch: waits", not u.check() and u.pip_calls == [])

# --- 5. pip fails -> rollback to old pin, failed version not retried
inst = {"gallery-dl": "1.32.18", "yt-dlp": "2026.11.23"}
u = make({"gallery-dl": "1.32.21", "yt-dlp": "2026.11.23"}, inst,
         pip_ok=lambda sv: sv != "gallery-dl==1.32.21")
u.check()
check("pip fail: rollback pinned", u.pip_calls == ["gallery-dl==1.32.21", "gallery-dl==1.32.18"])
check("pip fail: still old", inst["gallery-dl"] == "1.32.18")
h = u.state["history"][0]
check("pip fail: history", h["ok"] is False and "boom" in h["error"] and "ROLLBACK" not in h["error"])
u.pip_calls.clear(); u.check()
check("pip fail: same version not retried", u.pip_calls == [])

# --- 6. installs but the module reports something else -> rollback
inst = {"gallery-dl": "1.32.18", "yt-dlp": "2026.11.23"}
u = make({"gallery-dl": "1.32.21", "yt-dlp": "2026.11.23"}, inst,
         verify=lambda tool, i: None if i[tool] == "1.32.21" else i[tool])
u.check()
check("verify fail: rolled back", inst["gallery-dl"] == "1.32.18" and u.pip_calls[-1] == "gallery-dl==1.32.18")
check("verify fail: recorded", u.state["tools"]["gallery-dl"]["failed_version"] == "1.32.21")

# --- 7. rollback itself fails -> said loudly
inst = {"gallery-dl": "1.32.18", "yt-dlp": "2026.11.23"}
u = make({"gallery-dl": "1.32.21", "yt-dlp": "2026.11.23"}, inst, pip_ok=False)
u.check()
check("rollback fail: flagged", "ROLLBACK to 1.32.18 FAILED" in u.state["history"][0]["error"])

# --- 8. busy for PENDING_DRAIN_AFTER -> new launches held until the update ran
procs = [GDL]
inst = {"gallery-dl": "1.32.18", "yt-dlp": "2026.11.23"}
u = make({"gallery-dl": "1.32.21", "yt-dlp": "2026.11.23"}, inst, procs=procs)
u.check()
u.clock_obj.t += tu.PENDING_DRAIN_AFTER + 1
u.check()
check("drain: holding", "gallery-dl" in u._draining and u.snapshot()["tools"]["gallery-dl"]["holding"])
released = []
th = threading.Thread(target=lambda: (u.before_launch(GDL, max_wait=60), released.append(1)))
th.start(); time.sleep(0.3)
check("drain: launch held", not released)
yt_t0 = time.time(); u.before_launch(YTD, max_wait=5)
check("drain: other tool not held", time.time() - yt_t0 < 0.5)
procs.clear()
u.clock_obj.t += tu.LAUNCH_GRACE + 1
u.check()
th.join(timeout=10)
check("drain: launch released after update", released == [1] and inst["gallery-dl"] == "1.32.21")
check("drain: hold cleared", not u._draining)

# --- 9. drain gives up after DRAIN_HOLD_MAX
procs = [GDL]
u = make({"gallery-dl": "1.32.21", "yt-dlp": "2026.11.23"}, {"gallery-dl": "1.32.18", "yt-dlp": "2026.11.23"}, procs=procs)
u.check(); u.clock_obj.t += tu.PENDING_DRAIN_AFTER + 1; u.check()
u.clock_obj.t += tu.DRAIN_HOLD_MAX + 1; u.check()
check("drain: gives up", not u._draining)

# --- 10. PyPI down -> error noted, nothing installed
u = make({}, {"gallery-dl": "1.32.18", "yt-dlp": "2026.11.23"})
u.pypi_latest = lambda dist: (_ for _ in ()).throw(OSError("offline"))
check("pypi down: done", u.check() and u.pip_calls == [])
check("pypi down: error noted", "offline" in u.state["tools"]["gallery-dl"]["check_error"])

# --- 11. failed download asks for a check, debounced
u = make({"gallery-dl": "1.32.21", "yt-dlp": "2026.11.23"}, {"gallery-dl": "1.32.21", "yt-dlp": "2026.11.23"})
u.download_failed(GDL)
check("fail: wakes", u._wake.is_set())
u._wake.clear(); u.download_failed(GDL)
check("fail: debounced", not u._wake.is_set())
u.clock_obj.t += tu.FAIL_CHECK_MIN_GAP + 1; u.download_failed(YTD)
check("fail: after gap wakes again", u._wake.is_set())
u._wake.clear(); u.clock_obj.t += tu.FAIL_CHECK_MIN_GAP + 1
u.download_failed(["python", "PixivUtil2.py"])
check("fail: other tools ignored", not u._wake.is_set())

# --- 12. disabled -> loop does not check
u = make({"gallery-dl": "1.32.21", "yt-dlp": "2026.11.23"}, {"gallery-dl": "1.32.18", "yt-dlp": "2026.11.23"})
u.enabled = lambda: False
check("disabled: snapshot says so", u.snapshot()["enabled"] is False)

# --- 13. process list: console-script form counts as running
u = make({}, {}, procs=[["/v/bin/python", "/v/bin/yt-dlp", "--version"]])
check("console script running", u.running("yt-dlp") and not u.running("gallery-dl"))

# --- optional end-to-end with a real venv
if "--e2e" in sys.argv:
    py = sys.argv[sys.argv.index("--e2e") + 1]
    d = tempfile.mkdtemp()
    real = tu.ToolUpdater(py, os.path.join(d, "s.json"), log=print, process_iter=lambda: [])
    old = real.installed_version("gallery-dl")
    newest = tu._pypi_latest("gallery-dl")
    real.check()
    now = real.installed_version("gallery-dl")
    print("e2e gallery-dl", old, "->", now, "(pypi", newest + ")")
    check("e2e: gallery-dl upgraded to newest", now == newest)
    ver = subprocess.run([py, "-m", "gallery_dl", "--version"], capture_output=True, text=True).stdout.strip()
    check("e2e: module runs", ver == newest)
    y = real.installed_version("yt-dlp")
    check("e2e: yt-dlp installed to newest", y == tu._pypi_latest("yt-dlp"))
    check("e2e: yt-dlp-ejs present",
          subprocess.run([py, "-c", "import importlib.metadata as m; m.version('yt-dlp-ejs')"]).returncode == 0)

print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
