#!/usr/bin/env python3
"""The server's version: the VERSION file, the commit read from .git, and where both are handed out.

    python tests/server_checks/version_check.py <staged server.py>

read_version is taken out of the staged server.py and run on throw-away folders; nothing else of the server runs.
"""
import ast
import os
import re
import shutil
import sys
import tempfile

SERVER = os.path.abspath(sys.argv[1])
STAGE = os.path.dirname(SERVER)
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FAILED = []
TMP = tempfile.mkdtemp(prefix="version_check_")


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else "   -> %s" % (detail,)), flush=True)
    if not cond:
        FAILED.append(label)


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def beside(rel):
    """A file of the staged copy, else of this checkout (a stage may hold server.py alone)."""
    path = os.path.join(STAGE, rel)
    return path if os.path.exists(path) else os.path.join(REPO, rel)


with open(SERVER, encoding="utf-8") as fh:
    SOURCE = fh.read()
TREE = ast.parse(SOURCE)
funcs = {n.name: n for n in TREE.body if isinstance(n, ast.FunctionDef)}
space = {"os": os, "re": re}
exec(compile(ast.Module(body=[funcs["read_version"]], type_ignores=[]), SERVER, "exec"), space)
read_version = space["read_version"]
A, B = "a1b2c3d" + "0" * 33, "b7c8d9e" + "1" * 33


def folder(name):
    path = os.path.join(TMP, name)
    os.makedirs(path)
    return path


d = folder("bare")
check("a folder without VERSION and without git: neither is known", read_version(d) == ("", ""), read_version(d))
put(d + "/VERSION", "1.4.2\nmore lines are not read\n")
check("the first line of VERSION is the version; a copied folder has no commit", read_version(d) == ("1.4.2", ""), read_version(d))
put(d + "/VERSION", "<b>1.0</b>\n")
check("a VERSION that is not a version is not shown", read_version(d) == ("", ""), read_version(d))
put(d + "/VERSION", "2.0.0-rc1+build.5\n")
check("... letters, dots, plus and minus are fine", read_version(d)[0] == "2.0.0-rc1+build.5", read_version(d))

d = folder("branch")
put(d + "/VERSION", "1.0.0\n")
put(d + "/.git/HEAD", "ref: refs/heads/main\n")
put(d + "/.git/refs/heads/main", A + "\n")
check("a checkout on a branch: the branch's commit, seven characters", read_version(d) == ("1.0.0", "a1b2c3d"), read_version(d))
put(d + "/.git/HEAD", B + "\n")
check("a detached checkout: HEAD's own commit", read_version(d) == ("1.0.0", "b7c8d9e"), read_version(d))

d = folder("packed")
put(d + "/.git/HEAD", "ref: refs/heads/feature/x\n")
put(d + "/.git/packed-refs", "# pack-refs with: peeled fully-peeled sorted\n%s refs/heads/main\n%s refs/heads/feature/x\n" % (A, B))
check("a branch that only packed-refs knows", read_version(d) == ("", "b7c8d9e"), read_version(d))
put(d + "/.git/HEAD", "ref: refs/heads/gone\n")
check("a branch nobody knows: no commit", read_version(d) == ("", ""), read_version(d))
put(d + "/.git/HEAD", "ref: refs/heads/../../../secret\n")
put(os.path.join(TMP, "secret"), A + "\n")
check("a reference that leaves the folder is not followed", read_version(d) == ("", ""), read_version(d))
put(d + "/.git/HEAD", "not a commit\n")
check("a HEAD that is no commit: no commit", read_version(d) == ("", ""), read_version(d))

d = folder("worktree")
put(os.path.join(TMP, "main/.git/worktrees/wt/HEAD"), "ref: refs/heads/side\n")
put(os.path.join(TMP, "main/.git/worktrees/wt/commondir"), "../..\n")
put(os.path.join(TMP, "main/.git/refs/heads/side"), A + "\n")
put(d + "/.git", "gitdir: ../main/.git/worktrees/wt\n")
check("a worktree: its own HEAD, the branch from the shared folder", read_version(d) == ("", "a1b2c3d"), read_version(d))

with open(beside("VERSION"), encoding="utf-8") as fh:
    shipped = fh.read()
check("VERSION is one line of numbers, like 1.0.0", re.fullmatch(r"\d+\.\d+\.\d+\n", shipped), shipped)
check("... and read_version takes it", read_version(os.path.dirname(beside("VERSION")))[0] == shipped.strip())

me = ast.get_source_segment(SOURCE, funcs["get_me"])
check("/api/me hands out the version and the commit, to somebody signed in only",
      '"version": APP_VERSION' in me and '"commit": APP_COMMIT' in me and me.index("Unauthorized") < me.index("APP_VERSION"), me)
check("it is read once, at start", SOURCE.count("APP_VERSION, APP_COMMIT = read_version(BASE_DIR)") == 1)
check("Settings, Server, Modules gets it too", 'ov["core"] = {"version": APP_VERSION, "commit": APP_COMMIT}' in SOURCE)
with open(beside("web_files/media.html"), encoding="utf-8") as fh:
    page = fh.read()
with open(beside("web_files/js/next-shell.js"), encoding="utf-8") as fh:
    shell = fh.read()
brand = page[page.index('id="nxBrand"'):page.index("</a>", page.index('id="nxBrand"'))]
check("the main page has the place for it beside the name, empty until the server says it", 'id="nxVersion" hidden' in brand, brand)
check("... and the page's shell fills it from /api/me", "getElementById('nxVersion')" in shell and "me.version" in shell)

shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS" if not FAILED else "%d FAILED: %s" % (len(FAILED), "; ".join(FAILED)))
sys.exit(bool(FAILED))
