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
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import module_part  # noqa: E402

WANT = {"TOOL_FAIL_STREAK", "TOOL_BROKEN_RE", "TOOL_ERROR_LINE_RE", "TOOL_NO_CONTENT_RE",
        "tool_for_category", "newest_tool_successes",
        "_task_error_text", "tool_health", "get_completion_time"}
body = []
for node in module_part.with_module(SERVER, "downloads").body:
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
                   task("danbooru", "Failed", 2, ["[danbooru][error] Login required"])])
check("two failures in a row -> gallery-dl warning", list(two) == ["gallery-dl"] and two["gallery-dl"]["failures"] == 2)
check("warning names the latest error", "Login required" in two["gallery-dl"]["error"])
check("a success after failures clears it",
      tool_health([task("twitter", "Failed", 1), task("twitter", "Failed", 2), task("danbooru", "Completed", 3)]) == {})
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
old = [task("twitter", "Failed", 1), task("twitter", "Failed", 5)]
check("a success that already left the list still counts", tool_health(old, {"gallery-dl": 6}) == {})
check("one between the failures ends the streak", tool_health(old, {"gallery-dl": 3}) == {})
check("a success older than both does not hide them", list(tool_health(old, {"gallery-dl": 0.5})) == ["gallery-dl"])
check("another tool's success does not clear it", list(tool_health(old, {"yt-dlp": 9})) == ["gallery-dl"])
check("pixiv failures are not gallery-dl's", list(tool_health([task("pixiv", "Failed", 1), task("pixiv", "Failed", 2)])) == ["PixivUtil2"])
empty = ["Page 1 of 0", "Member ID (1): PixivException(1004 No images for Member Id:1, from Bookmark: False)"]
check("an artist without images says nothing about the tool",
      tool_health([task("pixiv", "Failed", 1, empty), task("pixiv", "Failed", 2, empty)]) == {})
net = ["Traceback (most recent call last):", "common.PixivException.PixivException: PixivException(9005 Failed to get page)"]
check("one network failure of the pixiv tool is not a warning", tool_health([task("pixiv", "Failed", 1, net)]) == {})
check("a missing module warns at once", list(tool_health([task("pixiv", "Failed", 1,
      ["Traceback (most recent call last):", "ModuleNotFoundError: No module named 'x'"])])) == ["PixivUtil2"])
check("newest success is kept per tool", ns["newest_tool_successes"](
      [task("pixiv", "Completed", 4), task("twitter", "Failed", 9)], {"PixivUtil2": 2, "yt-dlp": 7}) == {"PixivUtil2": 4, "yt-dlp": 7})
sys.exit(1 if fails else 0)
