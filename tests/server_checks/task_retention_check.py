"""Harness: how long finished downloads stay listed, and Dismiss.

Loads cleanup_completed_tasks and dismiss_task out of a STAGED server.py's AST
and runs them on a fake task list; nothing else of the server is executed.
    python tests/server_checks/task_retention_check.py <staged server.py>
"""
import ast
import os
import sys
import threading
import time

SERVER = sys.argv[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import module_part  # noqa: E402

tree = module_part.with_module(SERVER, "downloads")
FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  ({detail})"))
    if not cond:
        FAILS.append(name)


consts, funcs = {}, {}
for node in tree.body:
    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
        consts[node.targets[0].id] = node
    elif isinstance(node, ast.FunctionDef):
        funcs[node.name] = node


class FakeApp:
    def route(self, *a, **k):
        return lambda f: f


saved = []
ns = {"time": time, "active_tasks": {}, "task_lock": threading.RLock(), "app": FakeApp(), "routes": FakeApp(),
      "require_admin": lambda f: f, "jsonify": lambda d: d, "save_state": lambda: saved.append(1)}
for name in ("MAX_COMPLETED_AGE_SECONDS", "MAX_COMPLETED_TASKS", "FAILED_TASK_KEEP_SECONDS", "FAILED_TASK_MAX"):
    exec(compile(ast.Module(body=[consts[name]], type_ignores=[]), SERVER, "exec"), ns)
for name in ("get_completion_time", "cleanup_completed_tasks", "dismiss_task"):
    exec(compile(ast.Module(body=[funcs[name]], type_ignores=[]), SERVER, "exec"), ns)

NOW = time.time()
DAY = 86400


def task(tid, status, url, ago):
    return {"id": tid, "status": status, "url": url, "created_at": NOW - ago - 5, "completed_at": NOW - ago}


def run(*tasks):
    ns["active_tasks"].clear()
    for t in tasks:
        ns["active_tasks"][t["id"]] = t
    ns["cleanup_completed_tasks"]()
    return set(ns["active_tasks"])


check("constants", ns["FAILED_TASK_KEEP_SECONDS"] == 7 * DAY and ns["FAILED_TASK_MAX"] == 200
      and ns["MAX_COMPLETED_AGE_SECONDS"] == 600 and ns["MAX_COMPLETED_TASKS"] == 25)

left = run(task("f1", "Failed", "a", 3 * 3600), task("c1", "Completed", "b", 3 * 3600), task("t1", "Terminated", "c", 3600))
check("failed kept for hours, completed/terminated gone after 10 min", left == {"f1"}, left)

left = run(task("f1", "Failed", "a", 6 * DAY), task("f2", "Failed", "b", 8 * DAY))
check("failed kept 7 days, then gone", left == {"f1"}, left)

left = run(task("f1", "Failed", "a", 600), task("c1", "Completed", "a", 60))
check("a later completed run of the same link clears the failure", left == {"c1"}, left)

left = run(task("c1", "Completed", "a", 300), task("f1", "Failed", "a", 60))
check("an earlier completed run does not clear a newer failure", left == {"c1", "f1"}, left)

left = run(task("f1", "Failed", "a", 3600), task("f2", "Failed", "a", 60), task("f3", "Failed", "b", 30))
check("only the newest failure per link is listed", left == {"f2", "f3"}, left)

left = run(task("f1", "Failed", "a", 600), task("r1", "Running", "a", 0), task("q1", "Queued", "z", 0))
check("a re-run still running leaves the failure (and running/queued) alone", left == {"f1", "r1", "q1"}, left)

many = [task(f"f{i}", "Failed", f"u{i}", 1000 + i) for i in range(230)]
left = run(*many)
check("failed capped at 200, oldest dropped", len(left) == 200 and "f229" not in left and "f0" in left, len(left))

recent = [task(f"c{i}", "Completed", f"u{i}", i) for i in range(30)]
left = run(*recent, task("fx", "Failed", "x", 5))
check("25-cap counts completed only, failures do not push them out",
      "fx" in left and len([t for t in left if t.startswith("c")]) == 25, len(left))

left = run(task("z", "Failed", "a", 0) | {"completed_at": None, "created_at": None})
check("failed without any time is dropped", left == set(), left)

# --- dismiss
run(task("f1", "Failed", "a", 60), task("r1", "Running", "b", 0))
saved.clear()
r = ns["dismiss_task"]("f1")
check("dismiss a failed task", r == {"success": True} and "f1" not in ns["active_tasks"] and saved, r)
r = ns["dismiss_task"]("r1")
check("dismiss refuses a running task", r[1] == 409 and "r1" in ns["active_tasks"], r)
r = ns["dismiss_task"]("nope")
check("dismiss unknown -> 404", r[1] == 404, r)

print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
