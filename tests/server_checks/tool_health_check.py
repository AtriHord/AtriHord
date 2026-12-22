"""Dashboard warning for a failing yt-dlp / gallery-dl: tool_health() out of a
server.py's AST, on synthetic task lists. Nothing is run or written.

  python tool_health_check.py [path/to/server.py]
"""
import ast
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER = sys.argv[1] if len(sys.argv) > 1 else os.path.join(BASE, "server.py")
WANT = {"TOOL_FAIL_STREAK", "TOOL_BROKEN_RE", "TOOL_ERROR_LINE_RE", "tool_for_category",
        "_task_error_text", "tool_health", "get_completion_time"}
body = []
for node in ast.parse(open(SERVER, encoding="utf-8").read()).body:
    names = ([node.name] if isinstance(node, ast.FunctionDef)
             else [t.id for t in getattr(node, "targets", []) if isinstance(t, ast.Name)])
    if WANT & set(names):
        body.append(node)
ns = {"re": re}
exec(compile(ast.Module(body=body, type_ignores=[]), SERVER, "exec"), ns)
tool_health = ns["tool_health"]

fails = 0
def check(name, cond):
    global fails
    print(("ok   " if cond else "FAIL ") + name)
    fails += 0 if cond else 1

n = [0]
def task(cat, status, t, logs=(), progress=""):
    n[0] += 1
    return {"id": str(n[0]), "url": "https://x/" + str(n[0]), "category": cat, "status": status,
            "completed_at": t, "logs": list(logs), "progress": progress}

check("no tasks -> no warning", tool_health([]) == {})
check("one plain gallery-dl failure is not a warning",
      tool_health([task("twitter", "Failed", 1, progress="Exited code 1")]) == {})
two = tool_health([task("twitter", "Failed", 1, ["[twitter][error] 403"]),
                   task("pixiv", "Failed", 2, ["[pixiv][error] Login required"])])
check("two failures in a row -> gallery-dl warning", list(two) == ["gallery-dl"] and two["gallery-dl"]["failures"] == 2)
check("warning names the latest error", "Login required" in two["gallery-dl"]["error"])
check("a success after failures clears it",
      tool_health([task("twitter", "Failed", 1), task("twitter", "Failed", 2), task("pixiv", "Completed", 3)]) == {})
yt = tool_health([task("youtube", "Failed", 5, ["[download] x", "ERROR: [youtube] abc: Requested format is not available"])])
check("single yt-dlp 'format not available' warns at once", list(yt) == ["yt-dlp"] and "Requested format" in yt["yt-dlp"]["error"])
check("tools are judged separately",
      list(tool_health([task("youtube", "Failed", 9, ["ERROR: n challenge solving failed"]),
                        task("twitter", "Completed", 10)])) == ["yt-dlp"])
check("rate-limit stalls and terminated runs are ignored",
      tool_health([task("twitter", "Failed", 1, progress="Rate limited with no progress - stopped, retry later"),
                   task("twitter", "Failed", 2, progress="Rate limited with no progress - stopped, retry later"),
                   task("twitter", "Terminated", 3)]) == {})
check("youtube skips that completed do not warn",
      tool_health([task("youtube", "Completed", 1, ["ERROR: [youtube] a: age"])]) == {})
sys.exit(1 if fails else 0)
