"""Harness: safe restart (graceful_restart.py and its wiring in server.py and the modules).

    python tests/server_checks/restart_check.py <staged server.py>

graceful_restart.py is imported from next to the staged server.py. The drain is
run on fake probes with a fake exit, in a temp folder; worker_loop is loaded out
of the AST of modules/downloads and run on a fake queue to see that a pending
restart leaves a task Queued and that calling it off lets the task run. Nothing
of the live server is touched.
"""
import ast
import json
import os
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import types
from collections import deque

SERVER = sys.argv[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(SERVER)))
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import graceful_restart as gr  # noqa: E402
import module_part  # noqa: E402

SRC = open(SERVER, encoding="utf-8").read()
tree = module_part.with_module(SERVER, "downloads")
FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  ({detail})"))
    if not cond:
        FAILS.append(name)


def wait_for(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def make(tmp, **kw):
    exited = threading.Event()
    logs = []
    c = gr.RestartCoordinator(exit_fn=exited.set, state_dir=tmp, poll_s=0.05, log=logs.append, **kw)
    return c, exited, logs


# ---- 1. the drain waits for running work, then exits
with tempfile.TemporaryDirectory() as tmp:
    c, exited, logs = make(tmp)
    busy = ["youtube: https://example/v (40%)"]
    flushed = []
    c.add_probe("downloads", lambda: list(busy))
    c.on_exit("flush", lambda: flushed.append(1))
    held_done = threading.Event()

    def worker():
        c.hold_while_draining()
        held_done.set()

    st = c.request(by="agent", reason="deploy", timeout_s=30)
    check("request starts a drain", st["state"] == "draining" and st["request"]["by"] == "agent", st)
    threading.Thread(target=worker, daemon=True).start()
    time.sleep(0.3)
    check("worker held while draining", not held_done.is_set())
    check("not exited while a download runs", not exited.is_set())
    on_disk = json.load(open(os.path.join(tmp, gr.STATUS_NAME)))
    check("status file names what it waits on",
          on_disk["state"] == "draining" and on_disk["waiting_on"][0]["what"] == "downloads", on_disk)
    busy.clear()
    check("exits once the download is done", wait_for(exited.is_set))
    check("on-exit hooks ran first", flushed == [1])
    st = c.status()
    check("outcome drained", st["state"] == "exiting" and st["request"]["outcome"] == "drained", st)
    check("held worker stays held when exiting", not held_done.is_set())

    # the next process reads how the last one ended
    c2, _, _ = make(tmp)
    lr = c2.last_restart or {}
    check("successor sees last restart", lr.get("outcome") == "drained" and lr.get("by") == "agent"
          and lr.get("cut_off") == [] and "back_at" in lr, lr)
    c2.announce_up()
    check("announce_up writes this pid", json.load(open(os.path.join(tmp, gr.STATUS_NAME)))["pid"] == os.getpid())

# ---- 2. deadline cuts it off, and says what it cut
with tempfile.TemporaryDirectory() as tmp:
    c, exited, _ = make(tmp)
    c.add_probe("downloads", lambda: ["gallery-dl: forever"])
    c.request(by="a", timeout_s=0.3)
    check("deadline exits anyway", wait_for(exited.is_set))
    check("outcome deadline", c.status()["request"]["outcome"] == "deadline")
    c2, _, _ = make(tmp)
    check("successor lists what was cut off", (c2.last_restart or {}).get("cut_off") == ["downloads"], c2.last_restart)

# ---- 3. force: no waiting; a second request can force a running drain, and only shorten it
with tempfile.TemporaryDirectory() as tmp:
    c, exited, _ = make(tmp)
    c.add_probe("x", lambda: ["busy"])
    c.request(timeout_s=600)
    time.sleep(0.15)
    c.request(timeout_s=3600)
    check("a later request never lengthens the deadline", c.status()["seconds_left"] <= 600)
    check("still draining", not exited.is_set())
    c.request(force=True)
    check("force exits at once", wait_for(exited.is_set, 2))
    check("outcome forced", c.status()["request"]["outcome"] == "forced")

# ---- 4. cancel: workers carry on, nothing exits
with tempfile.TemporaryDirectory() as tmp:
    c, exited, _ = make(tmp)
    c.add_probe("x", lambda: ["busy"])
    c.request(timeout_s=600)
    released = threading.Event()
    threading.Thread(target=lambda: (c.hold_while_draining(), released.set()), daemon=True).start()
    time.sleep(0.1)
    check("cancel succeeds", c.cancel(by="owner") is True)
    check("held worker released by cancel", wait_for(released.is_set, 2))
    time.sleep(0.2)
    check("cancelled drain does not exit", not exited.is_set())
    st = json.load(open(os.path.join(tmp, gr.STATUS_NAME)))
    check("status file shows the cancel", st["state"] == "idle" and st["request"].get("cancelled_by") == "owner", st)
    check("cancel when idle is refused", c.cancel() is False)

# ---- 5. a probe that raises counts as busy; the signal path reads and consumes the request file
with tempfile.TemporaryDirectory() as tmp:
    c, exited, _ = make(tmp)

    def broken():
        raise RuntimeError("boom")
    c.add_probe("broken", broken)
    check("broken probe is a blocker", c.blockers() and "boom" in c.blockers()[0]["items"][0], c.blockers())
    with open(os.path.join(tmp, gr.REQUEST_NAME), "w") as fh:
        json.dump({"by": "safe_restart", "timeout_s": 0.2, "reason": "r"}, fh)
    st = c.handle_signal_request()
    check("signal request uses the file", st["request"]["by"] == "safe_restart"
          and st["request"]["timeout_s"] == 0.2, st)
    check("request file consumed", not os.path.exists(os.path.join(tmp, gr.REQUEST_NAME)))
    check("broken probe held it until the deadline", wait_for(exited.is_set)
          and c.status()["request"]["outcome"] == "deadline")
    check("bad timeout falls back to default", gr._clean_timeout("x") == gr.DEFAULT_TIMEOUT_S
          and gr._clean_timeout(-5) == 0 and gr._clean_timeout(1e12) == gr.MAX_TIMEOUT_S)

# ---- 6. wiring in the staged server.py
funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}


for mid, fn in (("downloads", "worker_loop"), ("downloads", "worker_fallback"), ("downloads", "wait_for_rate_limit_reset"),
                ("upscale", "_upscale_worker_loop"), ("stereo3d", "_stereo3d_loop")):
    with open(os.path.join(module_part.source(SERVER, mid), "server", "__init__.py"), encoding="utf-8") as fh:
        funcs_mod = {n.name: n for n in ast.parse(fh.read()).body if isinstance(n, ast.FunctionDef)}
    check(f"{fn} (modules/{mid}) holds while draining", "HOLD()" in ast.unparse(funcs_mod[fn])
          and "HOLD = core.hold_while_draining" in ast.unparse(funcs_mod["register"]))
with tempfile.TemporaryDirectory() as tmp:
    out = []
    c = gr.RestartCoordinator(exit_fn=lambda: out.append(1), state_dir=tmp, poll_s=0.02, log=lambda m: None)
    busy = ["a download"]
    c.add_probe("downloads", lambda: busy)
    c.request(reason="update to 9.9.9", again=True)
    check("starting itself again: not while the restart still waits", not c.starts_again())
    c.cancel()
    c.request(reason="ordinary")
    busy.clear()
    wait_for(lambda: out)
    check("... an update that was called off leaves nothing to an ordinary restart", out and not c.starts_again())
    c = gr.RestartCoordinator(exit_fn=lambda: out.append(1), state_dir=tmp, poll_s=0.02, log=lambda m: None)
    out.clear()
    c.add_probe("downloads", lambda: ["x"])
    c.request(reason="ordinary")
    c.request(reason="update to 9.9.9", force=True, again=True)
    wait_for(lambda: out)
    check("... an update that joins an ordinary restart counts", out and c.starts_again())

check("restart route is admin-only", "admin_restart" in funcs and any(
    isinstance(d, ast.Name) and d.id == "require_admin" for d in funcs["admin_restart"].decorator_list))
check("SIGUSR1/SIGUSR2 wired", "signal.SIGUSR1" in SRC and "signal.SIGUSR2" in SRC)
check("announce_up before app.run", 0 < SRC.find("RESTART.announce_up()") < SRC.rfind('if __name__ == "__main__"'))
check("exit goes through the SIGTERM handler", "os.kill(os.getpid(), signal.SIGTERM)" in SRC)

# ---- 7. worker_loop out of the AST: a pending restart leaves the task Queued; cancel lets it run
with tempfile.TemporaryDirectory() as tmp:
    c, exited, _ = make(tmp)
    ran = []
    ns = {"time": time, "traceback": traceback, "threading": threading, "HOLD": c.hold_while_draining,
          "task_lock": threading.RLock(), "active_tasks": {}, "pipelines": {"youtube": queue.Queue()},
          "CONFIG": {"pipeline_wait_seconds": {}}, "save_state": lambda: None,
          "mark_task_started": lambda t: t.update(started_at=time.time()),
          "execute_download_task": lambda tid, url, cat: ran.append(tid)}
    ns["SHUTTING_DOWN"] = threading.Event()
    exec(compile(ast.Module(body=[funcs["wait_for_rate_limit_reset"], funcs["worker_loop"]], type_ignores=[]),
                 SERVER, "exec"), ns)
    c.add_probe("x", lambda: ["busy"])
    c.request(timeout_s=600)
    ns["active_tasks"]["t1"] = {"id": "t1", "url": "u", "category": "youtube", "status": "Queued",
                                "logs": [], "progress": "0%"}
    ns["pipelines"]["youtube"].put("t1")
    threading.Thread(target=ns["worker_loop"], args=("youtube",), daemon=True).start()
    time.sleep(0.3)
    check("queued task not started during a drain", ns["active_tasks"]["t1"]["status"] == "Queued" and not ran,
          ns["active_tasks"]["t1"]["status"])
    c.cancel()
    check("task runs after the drain is called off", wait_for(lambda: ran == ["t1"]), ran)
    ns["pipelines"]["youtube"].put(None)

# ---- 8. the download probe from the AST
ns = {"task_lock": threading.RLock(), "active_tasks": {
    "a": {"status": "Running", "category": "youtube", "url": "https://y/1", "progress": "12%"},
    "b": {"status": "Queued", "category": "youtube", "url": "https://y/2"}}}
if "_restart_probe_downloads" in funcs:
    ns["re"] = re
    wanted = [n for n in tree.body if isinstance(n, ast.Assign)
              and any(getattr(t, "id", "") == "RATE_LIMIT_WAIT_RE" for t in n.targets)]
    wanted += [funcs[f] for f in ("_restart_waits_out_rate_limit", "_restart_probe_downloads") if f in funcs]
    exec(compile(ast.Module(body=wanted, type_ignores=[]), SERVER, "exec"), ns)
    check("download probe lists only running tasks", ns["_restart_probe_downloads"]() == ["youtube: https://y/1 (12%)"],
          ns["_restart_probe_downloads"]())
    ns["active_tasks"]["c"] = {"status": "Running", "category": "twitter", "url": "https://x/1",
                               "logs": ["# /d/twitter/1.jpg",
                                        "[twitter][info] Waiting for 14 minutes until 22:11:11 (rate limit)"]}
    check("a download sleeping off a rate limit does not hold the restart",
          len(ns["_restart_probe_downloads"]()) == 1, ns["_restart_probe_downloads"]())
    ns["active_tasks"]["c"]["logs"].append("/d/twitter/2.jpg")
    check("it holds the restart again once it goes on", len(ns["_restart_probe_downloads"]()) == 2,
          ns["_restart_probe_downloads"]())
else:
    check("download probe exists", False)

# ---- 9. a rate-limit wait is carried over: interrupted, position and time kept, waited out after the restart
def assigned(name):
    return next(n for n in tree.body if isinstance(n, ast.Assign)
                and any(getattr(t, "id", "") == name for t in n.targets))


needed = ("rate_limit_reset_time", "_restart_waits_out_rate_limit", "stop_rate_limited_downloads",
          "handle_shutdown_signal", "downloads_shutdown", "load_state", "wait_for_rate_limit_reset")
missing = [f for f in needed if f not in funcs]
check("rate-limit carry-over functions exist", not missing, missing)
if not missing:
    with tempfile.TemporaryDirectory() as tmp:
        saved = []
        ns = {"time": time, "re": re, "os": os, "sys": sys, "json": json, "signal": signal, "threading": threading,
              "deque": deque, "task_lock": threading.RLock(), "active_tasks": {}, "running_processes": {},
              "SHUTTING_DOWN": threading.Event(), "MAX_LOG_LINES": 100, "pipelines": {"twitter": queue.Queue()},
              "TASKS_STATE_FILE": os.path.join(tmp, "tasks.json"), "HOLD": make(tmp)[0].hold_while_draining,
              "_queue": {"loaded": True}}
        # the server's handler asks the modules; of those there is this one here
        ns["MODULES"] = types.SimpleNamespace(shutdown=lambda: ns["downloads_shutdown"]())
        ns["save_state"] = lambda: saved.append({k: dict(v, logs=list(v["logs"])) for k, v in ns["active_tasks"].items()})
        body = [assigned(n) for n in ("RATE_LIMIT_WAIT_RE", "RATE_LIMIT_UNTIL_RE", "GALLERY_CURSOR_RE")]
        exec(compile(ast.Module(body=body + [funcs[f] for f in needed], type_ignores=[]), SERVER, "exec"), ns)

        reset = time.localtime(time.time() + 600)
        line = "[twitter][info] Waiting for 10 minutes until %s (rate limit)" % time.strftime("%H:%M:%S", reset)
        check("reset time read from the line", abs(ns["rate_limit_reset_time"](line, time.time())
                                                   - time.mktime(reset)) < 1.5)
        late = time.mktime((2026, 1, 10, 23, 59, 0, 0, 0, -1))
        check("a time after midnight is tomorrow's", 0 < ns["rate_limit_reset_time"](
            "until 00:05:00 (rate limit)", late) - late < 3600)

        child = ("import sys, time\n"
                 f"print({line!r}, flush=True)\n"
                 "try:\n    time.sleep(600)\n"
                 "except KeyboardInterrupt:\n"
                 "    print(\"[twitter][info] Use '-o cursor=2_123/ab' to continue downloading from the current position\", flush=True)\n"
                 "    sys.exit(1)\n")
        proc = subprocess.Popen([sys.executable, "-u", "-c", child], stdout=subprocess.PIPE, text=True)
        task = {"id": "s1", "url": "https://x/1", "category": "twitter", "status": "Running",
                "logs": deque([proc.stdout.readline().strip()]), "progress": ""}
        other = {"id": "q1", "url": "https://x/2", "category": "twitter", "status": "Queued", "logs": deque()}
        ns["active_tasks"].update(q1=other, s1=task)
        ns["running_processes"]["s1"] = proc

        def reader():
            for out in iter(proc.stdout.readline, ""):
                with ns["task_lock"]:
                    task["logs"].append(out.strip())
        threading.Thread(target=reader, daemon=True).start()
        try:
            ns["handle_shutdown_signal"](None, None)
        except SystemExit:
            pass
        kept = saved[-1]["s1"]
        check("shutdown: requeued with the reset time and the position",
              kept["status"] == "Queued" and kept.get("resume_cursor") == "cursor=2_123/ab"
              and abs(kept.get("resume_not_before", 0) - time.mktime(reset)) < 1.5, kept)
        check("interrupted, not left running", proc.wait(5) == 1, proc.poll())
        check("an ordinary queued task gets neither", "resume_not_before" not in saved[-1]["q1"])

        # the next process: it goes first, and is held back until the reset
        with open(ns["TASKS_STATE_FILE"], "w", encoding="utf-8") as fh:
            json.dump([saved[-1]["q1"], kept], fh)
        ns["active_tasks"].clear()
        ns["SHUTTING_DOWN"] = threading.Event()
        ns["load_state"]()
        check("after the restart it is first in its pipeline", ns["pipelines"]["twitter"].get_nowait() == "s1")
        t = ns["active_tasks"]["s1"]
        t["resume_not_before"] = time.time() + 1.5
        started = time.time()
        waiting = threading.Thread(target=ns["wait_for_rate_limit_reset"], args=("s1",), daemon=True)
        waiting.start()
        time.sleep(0.4)
        check("waiting: still Queued, marked, says until when", waiting.is_alive() and t["status"] == "Queued"
              and t.get("waiting_for_rate_limit") and t["progress"].startswith("Waiting for the rate limit"), t)
        waiting.join(5)
        check("released at the reset", not waiting.is_alive() and 1.0 < time.time() - started < 4
              and "waiting_for_rate_limit" not in t)
        t["resume_not_before"] = time.time() + 600
        waiting = threading.Thread(target=ns["wait_for_rate_limit_reset"], args=("s1",), daemon=True)
        waiting.start()
        time.sleep(0.2)
        t["status"] = "Terminated"
        waiting.join(3)
        check("Terminate ends the wait", not waiting.is_alive())
    download = ast.unparse(funcs["execute_download_task"])
    check("the position is passed to the next gallery-dl run", "pop('resume_cursor'" in download
          and "cmd[:at] + ['-o', cursor] + cmd[at:]" in download)

print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
