"""save_state in modules/downloads: many saves at once all succeed, and an older list never replaces a
newer one. The function is taken out of the source and run alone, in a temp folder.

  python state_save_check.py [<server.py>]
"""
import ast
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from collections import deque

path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "server.py")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import module_part  # noqa: E402

wanted = [n for n in module_part.with_module(path, "downloads").body
          if (isinstance(n, ast.FunctionDef) and n.name == "save_state")
          or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in ("_state_file_lock", "_state_saves"))]
tmp = tempfile.mkdtemp(prefix="state_save_check_")
errors = []
env = {"threading": threading, "json": json, "os": os, "deque": deque, "task_lock": threading.Lock(),
       "active_tasks": {"a": {"n": 0, "logs": deque(["x"])}}, "TASKS_STATE_FILE": os.path.join(tmp, "tasks.json"),
       "_queue": {"loaded": True},           # the queue of the last run has been read
       "remember_tool_success": lambda: None, "cleanup_completed_tasks": lambda: None,
       "print": lambda *a, **k: errors.append(a)}
exec(compile(ast.Module(wanted, []), path, "exec"), env)


def work():
    for _ in range(40):
        with env["task_lock"]:
            env["active_tasks"]["a"]["n"] += 1
        env["save_state"]()


threads = [threading.Thread(target=work) for _ in range(8)]
[t.start() for t in threads]
[t.join(60) for t in threads]
stuck = any(t.is_alive() for t in threads)
saved = json.load(open(env["TASKS_STATE_FILE"], encoding="utf-8"))

# A slow, older save arrives after a newer one.
dump, gate = json.dump, threading.Event()
class SlowOnce:                                                             # noqa: E302
    def dump(self, *a, **k):
        if not gate.is_set():
            gate.set()
            time.sleep(0.3)
        return dump(*a, **k)
env["json"] = SlowOnce()                                                    # noqa: E305
old = threading.Thread(target=env["save_state"])
old.start()
gate.wait(5)
env["active_tasks"]["a"]["n"] = 999
env["save_state"]()
old.join(10)
last = json.load(open(env["TASKS_STATE_FILE"], encoding="utf-8"))

results = [("320 saves from 8 threads, none failed", not errors and not stuck, errors[:2]),
           ("the last save is on disk", saved == [{"n": 320, "logs": ["x"]}], saved),
           ("an older list never replaces a newer one", last[0]["n"] == 999, last),
           ("no temp file left", os.listdir(tmp) == ["tasks.json"], os.listdir(tmp))]
for label, good, detail in results:
    print(("PASS " if good else "FAIL ") + label + ("" if good else f"  ({detail})"))
shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if all(r[1] for r in results) else "FAILED")
sys.exit(0 if all(r[1] for r in results) else 1)
