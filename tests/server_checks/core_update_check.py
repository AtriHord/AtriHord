#!/usr/bin/env python3
"""Updates of AtriHord itself: core_update.py and tools/publish_core.py.

    python tests/server_checks/core_update_check.py <staged server.py>

A throw-away git repository plays the project. The real publishing tool writes its list, a local web server hands out
its files the way GitHub does (<branch or commit>/<path>), and throw-away folders and checkouts are updated from it.
Starting the server again is recorded instead of done, and pip, dpkg and sudo are stand-ins; on Linux one update and
one that does not come up also run with a real process that replaces itself. No network, nothing outside a temp folder.
"""
import contextlib
import http.server
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import urllib.parse

SERVER = os.path.abspath(sys.argv[1])
STAGE = os.path.dirname(SERVER)
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True
sys.path.insert(0, STAGE)
FAILED = []
TMP = os.path.realpath(tempfile.mkdtemp(prefix="core_update_check_"))
PROJECT = os.path.join(TMP, "project")
KEY = "42" * 32


def beside(rel):
    path = os.path.join(STAGE, rel)
    return path if os.path.exists(path) else os.path.join(REPO, rel)


import atri_ed25519  # noqa: E402
import module_manager  # noqa: E402
import module_setup  # noqa: E402
PUB = atri_ed25519.public_key(bytes.fromhex(KEY)).hex()
module_manager.PUBKEY_HEX = PUB


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else "   -> %s" % (detail,)), flush=True)
    if not cond:
        FAILED.append(label)


def put(path, data, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())
    if mode:
        os.chmod(path, mode)


def get(path):
    try:
        with open(path, "rb") as fh:
            return fh.read().decode("utf-8", "replace")
    except FileNotFoundError:
        return None


def git(folder, *args):
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false",
                        "-c", "commit.gpgsign=false", *args], cwd=folder, stdin=subprocess.DEVNULL, capture_output=True)
    if r.returncode:
        raise SystemExit("git %s: %s" % (" ".join(args), r.stderr.decode()))
    return r.stdout


# ---- the project and its web server ------------------------------------------------------------------------------
SMALL_SERVER = '''import core_update
if __name__ == "__main__":
    core_update.at_start()
import sys
print("up", open("VERSION").read().strip(), flush=True)
if "%s" == "broken":
    sys.exit(3)
core_update.confirm()
'''
OWN = ("core_update.py", "module_manager.py", "module_setup.py", "atri_ed25519.py")


def write_version(version, server="ok", **files):
    put(PROJECT + "/VERSION", version + "\n")
    put(PROJECT + "/server.py", SMALL_SERVER % server + "# %s\n" % version)
    for path, data in files.items():
        put(os.path.join(PROJECT, path), data)


def publish(version, *how):
    """The release as CLAUDE.md describes it: a commit, the list, a commit of the list."""
    git(PROJECT, "add", "-A")
    git(PROJECT, "commit", "-q", "-m", "version " + version)
    out = publish_core(*(how or ("--unsigned",)))
    if out.returncode == 0:
        git(PROJECT, "add", "-A")
        git(PROJECT, "commit", "-q", "-m", "list of " + version)
    return out


def publish_core(*how):
    return subprocess.run([sys.executable, "-B", os.path.join(PROJECT, "tools", "publish_core.py"), *how], capture_output=True,
                          text=True, env=dict(os.environ, MEDIA_MODULES_PUBKEY=PUB))


ANSWERS = {}                          # path of an address: bytes instead of the project's, or None for a 404
ASKED = []


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = urllib.parse.unquote(self.path).lstrip("/")
        ASKED.append(path)
        if path in ANSWERS:
            data = ANSWERS[path]
        else:
            ref, _, rel = path.partition("/")
            r = subprocess.run(["git", "cat-file", "blob", "%s:%s" % (ref, rel)], cwd=PROJECT, capture_output=True)
            data = r.stdout if r.returncode == 0 else None
        self.send_response(404 if data is None else 200)
        self.send_header("Content-Length", str(len(data or b"")))
        self.end_headers()
        self.wfile.write(data or b"")

    def log_message(self, *args):
        pass


web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=web.serve_forever, daemon=True).start()
WEB = "http://127.0.0.1:%d/" % web.server_port

for name in OWN:
    put(PROJECT + "/" + name, open(beside(name), "rb").read())
put(PROJECT + "/tools/publish_core.py", open(beside("tools/publish_core.py"), "rb").read())
put(PROJECT + "/tools/publish_modules.py", open(beside("tools/publish_modules.py"), "rb").read())
put(PROJECT + "/worker_features.py", open(beside("worker_features.py"), "rb").read())
put(PROJECT + "/system_packages.txt", "# what it needs\npython3-venv  package\ngit  command git\n")
put(PROJECT + "/requirements.txt", "flask>=3.0\n")
put(PROJECT + "/.gitignore", open(beside(".gitignore"), "rb").read())
put(PROJECT + "/web_files/page.html", "one")
put(PROJECT + "/web_files/old/only.js", "gone in 1.1.0")
put(PROJECT + "/run.sh", "#!/bin/sh\n")
git(TMP, "init", "-q", "-b", "main", PROJECT)
write_version("1.0.0")
git(PROJECT, "add", "-A")
os.chmod(PROJECT + "/run.sh", 0o755)
git(PROJECT, "update-index", "--chmod=+x", "run.sh")
publish("1.0.0")
BASE_COMMIT = git(PROJECT, "rev-parse", "HEAD").decode().strip()


# ---- a folder that is updated ---------------------------------------------------------------------------------------
def files_of(folder):
    out = {}
    for root, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in (".git", "core_update_files", "__pycache__")]
        for n in names:
            if n not in ("core_update_state.json", "config.json"):
                rel = os.path.relpath(os.path.join(root, n), folder).replace(os.sep, "/")
                out[rel] = get(os.path.join(root, n))
    return out


def tree(ref):
    return {p: git(PROJECT, "cat-file", "blob", "%s:%s" % (ref, p)).decode()
            for p in git(PROJECT, "ls-tree", "-r", "--name-only", ref).decode().split()}


LATEST = '{"core_update": {"channel": "latest"}}'


def install(name, ref=None, clone=False):
    """A server's folder of its own, on the channel "latest", and a core_update that works on it."""
    folder = os.path.join(TMP, name)
    if clone:
        git(TMP, "clone", "-q", "-c", "core.autocrlf=false", PROJECT, folder)
        git(folder, "reset", "-q", "--hard", ref or BASE_COMMIT)
    else:
        for path, text in tree(ref or BASE_COMMIT).items():
            put(folder + "/" + path, text)
    put(folder + "/config.json", LATEST)
    spec = importlib.util.spec_from_file_location("core_update_" + re.sub(r"\W", "_", name), beside("core_update.py"))
    cu = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cu)
    cu.BASE_DIR, cu.BASE_URL = folder, WEB
    cu.STATE_FILE = os.path.join(folder, "core_update_state.json")
    cu.FILES_DIR = os.path.join(folder, "core_update_files")
    cu.again = []
    cu._start_again = cu.again.append
    cu._has_system = lambda e: True
    cu.log = lambda text, kind="Info": None
    return folder, cu


def refused(fn, *kinds):
    try:
        fn()
    except kinds or Exception as e:
        return str(e) or type(e).__name__
    return None


def started(cu):
    """The start that follows an update, and the server that comes up."""
    os.environ[cu.STARTED] = cu.again.pop()
    cu.at_start()
    cu.confirm()


# ---- paths and lists ------------------------------------------------------------------------------------------------
_, cu = install("rules")
for path in ("../x.py", "a/../../x", "/etc/passwd", "C:/x", "a\\b", "a//b", "./x", ".", "a/", "", "a b", ".git/config", "sub/.git/x",
             "venv/bin/python", "Venv/bin/python", "web_files/downloads/a.mp4", "web_files/js/modules/x/module.js",
             "server_modules/x/__init__.py", "config.json", "users.json", "sub/users.json", "indexer_config.json",
             "atrihord.env", "tasks.json", "media.sqlite3", "core_update_state.json", "core_update_files/x"):
    if cu.path_fault(path) is None:
        check("not a path for an update: %r" % path, False)
check("paths that leave the folder, or are the server's own, are refused", all(map(cu.path_fault, ("../x.py", "venv/x", "config.json"))))
tracked = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True).stdout.decode().split("\0")
wrong = [(p, cu.path_fault(p)) for p in tracked if p and cu.path_fault(p)]
check("... and no file of AtriHord is", not wrong, wrong[:5])
media = ("*.opus", "*.webm", "*.mp4", "*.mka", "*.m4a")
ignored = [x.strip() for x in get(beside(".gitignore")).splitlines()]
lacking = []
for pattern in ignored:
    if pattern and not pattern.startswith("#") and pattern not in media and pattern not in ("__pycache__/", ".DS_Store", "Thumbs.db"):
        sample = pattern.strip("/").replace("*", "x") + ("/x" if pattern.endswith("/") else "")
        if not cu.path_fault(sample):
            lacking.append(pattern)
check("what git ignores (state, secrets, folders of the server) no update may write", not lacking, lacking)

import install_storage  # noqa: E402
here = ["atrihord.env", "atrihord.env.part", "config.json", "config.json.part", "web_files/downloads", "web_files/downloads/a.jpg", "web_files/Downloads"]
for setting in install_storage.SETTINGS:
    here += [os.path.relpath(p, "/app").replace(os.sep, "/") for p in install_storage.places("/app", setting[0], {}) or []]
free = [p for p in here if not p.startswith("..") and not cu.path_fault(p)]
check("... nor what the installer's storage stage writes, or the folders it speaks of", not free and len(here) > 9, free)

good = json.loads(get(PROJECT + "/core.json"))
check("publish_core.py writes a list that an install accepts", cu.parse_list(json.dumps(good).encode())["version"] == "1.0.0")
check("... of exactly the files of the commit it names, without itself",
      set(good["files"]) == set(tree(good["commit"])) - {"core.json"} and good["files"]["run.sh"]["exec"] is True
      and good["files"]["VERSION"]["exec"] is False, sorted(good["files"]))
check("... with the system packages", good["system"] == [{"package": "python3-venv", "command": None}, {"package": "git", "command": "git"}],
      good["system"])


def list_with(**change):
    d = json.loads(json.dumps(good))
    d["files"].update(change.pop("files", {}))
    d.update(change)
    return json.dumps(d).encode()


ok = good["files"]["VERSION"]
for label, raw in (("not JSON", b"<html>"), ("another format", list_with(format=2)), ("a version that is none", list_with(version="new")),
                   ("no commit", list_with(commit="main")), ("a path that leaves the folder", list_with(files={"../x.py": ok})),
                   ("a secret of the server", list_with(files={"config.json": ok})),
                   ("a folder of the server", list_with(files={"venv/bin/python": ok})),
                   ("a bad hash", list_with(files={"x.py": dict(ok, sha256="xyz")})),
                   ("a size that is none", list_with(files={"x.py": dict(ok, size=True)})),
                   ("a file that is too large", list_with(files={"x.py": dict(ok, size=10 ** 12)})),
                   ("one name for a file and a folder", list_with(files={"VERSION/x": ok})),
                   ("two spellings of one name", list_with(files={"version": ok})),
                   ("a package name with options in it", list_with(system=[{"package": "-o=x", "command": None}])),
                   ("no server.py", json.dumps(dict(good, files={"VERSION": ok})).encode())):
    check("a list is refused: " + label, refused(lambda: cu.parse_list(raw), cu.UpdateError))

# ---- nothing new, then 1.1.0 --------------------------------------------------------------------------------------
folder, cu = install("plain")
s = cu.status(force=True)
check("nothing newer: no update", s["update"] is False and s["latest"] == "1.0.0" and not s["error"], s)
check("... and fetch says so", "newest" in (refused(cu.fetch, cu.UpdateError) or ""))

put(PROJECT + "/loose.txt", "x")
git(PROJECT, "add", "loose.txt")
check("the tool refuses a tree that is not committed", publish_core("--unsigned").returncode != 0)
git(PROJECT, "rm", "-q", "--cached", "loose.txt")
os.remove(PROJECT + "/loose.txt")
put(PROJECT + "/web_files/page.html", "other")
r = publish("1.0.0")
check("... and other files under a version that is published", r.returncode != 0 and "raise VERSION" in r.stderr, r.stderr)

os.remove(PROJECT + "/web_files/old/only.js")
write_version("1.1.0", **{"web_files/page.html": "two", "web_files/new.js": "new"})
git(PROJECT, "add", "-A")
git(PROJECT, "commit", "-q", "-m", "1.1.0, no list yet")
s = cu.status(force=True)
check("a higher VERSION without its list: said, and nothing to install", s["unpublished"] == "1.1.0" and not s["update"], s)
publish_core("--unsigned")
git(PROJECT, "add", "-A")
git(PROJECT, "commit", "-q", "-m", "list")
UNSIGNED_110 = git(PROJECT, "rev-parse", "HEAD").decode().strip()
check("publish_core.py --check is content", publish_core("--check").returncode == 0, publish_core("--check").stderr)

s = cu.status(force=True)
check("a newer version is offered, with what it changes", s["update"] and s["latest"] == "1.1.0" and s["change"]["files"] == 5
      and s["change"]["packages"] == [] and s["change"]["local"] == [], s)
check("... and says that its list is not signed", s["unsigned"] == "it has no signature" and "own risk" in s["warning"], s["unsigned"])
ASKED.clear()
cu.status()
check("the answer is reused for a while", not ASKED, ASKED)

before = files_of(folder)
check("a fetch can be announced only once at a time", cu.fetch_starts() and not cu.fetch_starts()
      and "already" in (refused(lambda: cu.fetch(unsigned_ok=True), cu.UpdateError) or ""))
cu.cancel_fetch()
check("a cancel before the thread runs counts", refused(lambda: cu.fetch(unsigned_ok=True, announced=True), cu.UpdateError) == "called off"
      and not cu._load().get("waiting") and cu.progress["state"] == "idle", cu.progress)
cu.fetch_starts()
cu._save({"placed": {"id": "x"}})
refused(lambda: cu.fetch(unsigned_ok=True, announced=True), cu.UpdateError)
check("refused early on: the status does not stay at fetching", cu.progress["state"] == "failed", cu.progress)
os.remove(cu.STATE_FILE)
why = refused(lambda: cu.fetch(), cu.Unsigned)
check("not signed, and no yes: refused, nothing changed", why and files_of(folder) == before and not cu.status(online=False)["waiting"], why)
check("the yes was for another version: refused", refused(lambda: cu.fetch(unsigned_ok=True, version="1.0.9"), cu.Changed))

COMMIT = json.loads(get(PROJECT + "/core.json"))["commit"]
for label, data in (("another content", b"TWO"), ("a wrong size", b"more than two"), ("not there", None)):
    ANSWERS[COMMIT + "/web_files/page.html"] = data
    why = refused(lambda: cu.fetch(unsigned_ok=True), cu.UpdateError)
    check("a file with %s: refused, nothing changed, nothing kept" % label, why and "page.html" in why and files_of(folder) == before
          and not cu._load().get("waiting") and not [n for n in os.listdir(cu.FILES_DIR) if not n.endswith(".lock")],
          (why, os.listdir(cu.FILES_DIR)))
    s = cu.status(online=False)
    check("... and the status says why, and still that there is a newer version", s["progress"]["state"] == "failed" and s["update"]
          and s["latest"] == "1.1.0" and s["change"], s)
ANSWERS.clear()
real_step, steps = cu._step, []


def last_moment(step, *n):
    real_step(step, *n)
    steps.append(step)
    if steps.count("Checking the new files") == 2:
        cu.discard()


cu._step = last_moment
why = refused(lambda: cu.fetch(unsigned_ok=True), cu.UpdateError)
cu._step = real_step
check("a cancel in the last moment of a fetch counts", why == "called off" and not cu._load().get("waiting")
      and cu.progress["state"] == "idle" and not [n for n in os.listdir(cu.FILES_DIR) if not n.endswith(".lock")], why)
if hasattr(os, "symlink") and os.name != "nt":
    os.rename(folder + "/web_files", folder + "/elsewhere")
    os.symlink(folder + "/elsewhere", folder + "/web_files")
    why = refused(lambda: cu.fetch(unsigned_ok=True), cu.UpdateError)
    check("no update writes through a link", why and "link" in why, why)
    os.remove(folder + "/web_files")
    os.rename(folder + "/elsewhere", folder + "/web_files")

ASKED.clear()
w = cu.fetch(unsigned_ok=True, by="alice")
got = [a for a in ASKED if a.startswith(COMMIT)]
check("with the yes it is fetched: only what differs, from the commit of the list", len(got) == 4 and w["files"] == 5, got)
check("... and nothing is changed yet", files_of(folder) == before)
s = cu.status(online=False)
check("... it waits", s["waiting"]["version"] == "1.1.0" and s["waiting"]["unsigned"] and s["progress"]["state"] == "idle", s)

cu.at_start()
now = files_of(folder)
check("the next start puts it in place, and starts again", len(cu.again) == 1 and now["VERSION"] == "1.1.0\n", cu.again)
check("... what is there is what the list names", now == tree("main"), set(now) ^ set(tree("main")))
check("... a file that is gone took its empty folder along", not os.path.exists(folder + "/web_files/old"))
started(cu)
s = cu.status(online=False)
check("the new version came up: it stays", s["last"]["ok"] and s["last"]["version"] == "1.1.0" and not s["waiting"]
      and "placed" not in cu._load(), s)
check("... and 1.0.0 is kept", s["previous"] == "1.0.0")
cu.at_start()
check("later starts do nothing", not cu.again and files_of(folder) == now)

# ---- going back ---------------------------------------------------------------------------------------------------
put(folder + "/web_files/page.html", "by hand")
why = refused(cu.back, cu.UpdateError)
check("files changed by hand since: going back is refused, and names them", why and "page.html" in why, why)
put(folder + "/web_files/page.html", "two")
cu.back()
check("going back waits as well", files_of(folder) == now and cu.status(online=False)["waiting"]["action"] == "back")
cu.at_start()
check("... and puts back every file, the removed one too", files_of(folder) == before and len(cu.again) == 1,
      {k for k in before if before[k] != files_of(folder).get(k)})
started(cu)
s = cu.status(online=False)
check("... after which nothing is kept", s["previous"] is None and s["last"]["action"] == "back" and s["last"]["ok"]
      and not [n for n in os.listdir(cu.FILES_DIR) if not n.endswith(".lock")], (s, os.listdir(cu.FILES_DIR)))

# ---- what goes wrong ------------------------------------------------------------------------------------------------
cu.fetch(unsigned_ok=True)
check("discarded: nothing waits, nothing is kept", cu.discard() and not cu.discard() and not cu.status(online=False)["waiting"])
cu.at_start()
check("... and the next start changes nothing", files_of(folder) == before and not cu.again)

cu.fetch(unsigned_ok=True)
cu.at_start()
cu.again.clear()
os.environ.pop(cu.STARTED, None)
cu.at_start()                                 # a start without the mark: the one after the update never confirmed
check("a version that does not come up is taken back at the next start", files_of(folder) == before and cu.again == [""], cu.again)
s = cu.status(online=False)
check("... and the status says so", s["last"]["ok"] is False and "did not start" in s["last"]["error"] and not s["waiting"], s["last"])
cu.again.clear()
cu.at_start()
check("... without trying again by itself", files_of(folder) == before and not cu.again)

real_put = cu._put
cu.fetch(unsigned_ok=True)
done = []


def breaks(path, source):
    if len(done) == 3 and source and "new" in source.replace("\\", "/").split("/"):
        raise OSError("disk full")
    done.append(path)
    real_put(path, source)


cu._put = breaks
cu.at_start()
cu._put = real_put
s = cu.status(online=False)
check("a failure in the middle puts everything back, and this start goes on", files_of(folder) == before and not cu.again
      and "disk full" in s["last"]["error"] and not s["waiting"], s["last"])

cu.fetch(unsigned_ok=True)


class PowerCut(BaseException):
    pass


def cut(path, source):
    if path == "server.py":
        raise PowerCut
    real_put(path, source)


cu._put = cut
refused(cu.at_start, PowerCut)
cu._put = real_put
check("cut off in the middle: a mix of both", files_of(folder) != before and get(folder + "/server.py") == before["server.py"])
cu.at_start()
check("... the next start puts the old one back", files_of(folder) == before and cu.again == [""], cu._load())
cu.again.clear()

cu.fetch(unsigned_ok=True)
put(folder + "/VERSION", "1.0.5\n")
cu.at_start()
check("the folder got another version meanwhile: the update is dropped", get(folder + "/VERSION") == "1.0.5\n" and not cu.again
      and "1.0.5" in cu.status(online=False)["last"]["error"])
put(folder + "/VERSION", before["VERSION"])
put(folder + "/web_files/page.html", "mine")
check("files changed on this server are named before they are replaced", cu.status(force=True)["change"]["local"] == ["web_files/page.html"])
cu.fetch(unsigned_ok=True)
put(folder + "/run.sh", "changed after the fetch")
cu.at_start()
check("a file changed after the fetch: nothing is put in place", get(folder + "/VERSION") == "1.0.0\n"
      and "run.sh" in cu.status(online=False)["last"]["error"])
put(folder + "/run.sh", before["run.sh"])
put(folder + "/web_files/page.html", before["web_files/page.html"])

put(cu.STATE_FILE, "{ not json")
cu.at_start()
check("a state file that cannot be read keeps no server from starting", files_of(folder) == before and not cu.again)
os.remove(cu.STATE_FILE)

# ---- system packages, Python packages, a server.py that is broken ---------------------------------------------------
put(PROJECT + "/system_packages.txt", "python3-venv  package\ngit  command git\nlibvips-tools  command vips\n")
put(PROJECT + "/requirements.txt", "flask>=4.0\nNewThing\n")
write_version("1.2.0")
publish("1.2.0", "--key", os.path.join(TMP, "key")) if not put(os.path.join(TMP, "key"), KEY + "\n") else None
s = cu.status(force=True)
check("signed with the maintainer's key: no warning", s["latest"] == "1.2.0" and s["unsigned"] is None, s["unsigned"])
check("new Python packages are named beforehand", s["change"]["packages"] == ["NewThing"] and s["change"]["requirements"], s["change"])

calls = []


def fake_pip(py, args, timeout):
    calls.append(args)
    if args[0] == "list":
        return True, "Flask==3.0.1\nother==1.0\n"
    if "--report" in args:
        put(args[args.index("--report") + 1], json.dumps({"install": [{"metadata": {"name": "Flask", "version": "4.0.0"}},
                                                                      {"metadata": {"name": "NewThing", "version": "0.1"}}]}))
    return PIP_OK(args), "ERROR: no"


PIP_OK = lambda args: True                                       # noqa: E731
module_setup._pip = fake_pip
cu._has_system = lambda e: e["command"] != "vips"
real_which = shutil.which
shutil.which = lambda n, *a, **k: "/usr/bin/apt-get" if n == "apt-get" else real_which(n, *a, **k)
PIP_OK = lambda args: args[0] != "download"                      # noqa: E731
why = refused(cu.fetch, cu.UpdateError)
check("packages that cannot be fetched: the update is not taken", why and "could not be fetched" in why and not cu._load().get("waiting"), why)
PIP_OK = lambda args: True                                       # noqa: E731
calls.clear()
cu.fetch()
check("a signed list needs no yes; its packages are fetched with it, and the versions of now for going back",
      [a[-1] for a in calls if a[0] == "download"] == ["NewThing==0.1", "Flask==3.0.1"] and not [a for a in calls if a[0] == "install"
                                                                                                and "--dry-run" not in a], calls)
s = cu.status(online=False)
check("a system package is missing: it waits, and the command is named", s["waiting"]["missing"] == ["libvips-tools"]
      and s["waiting"]["command"] == "sudo apt-get install --no-remove -- libvips-tools", s["waiting"])
cu.at_start()
check("... and the next start leaves the old version running", files_of(folder) == before and not cu.again and cu._load()["waiting"])
cu._has_system = lambda e: e["command"] not in ("vips", "git")
check("a package the running version lacks as well holds nothing back", cu.status(online=False)["waiting"]["missing"] == ["libvips-tools"])


class Person:
    as_root, can, ran = False, True, []


out = io.StringIO()
with contextlib.redirect_stdout(out):
    code = cu.setup()
check("setup without a terminal only shows the command", code == 1 and "sudo apt-get install" in out.getvalue() and "nothing was run" in out.getvalue())
asked = []
module_setup._Person, module_setup._install_apt = Person, lambda person, names, why: asked.append(names)
tty = io.StringIO()
tty.isatty = lambda: True
real_in, sys.stdin = sys.stdin, tty
with contextlib.redirect_stdout(tty):
    cu.setup()
sys.stdin = real_in
check("... at a terminal it installs exactly what is missing", asked == [["libvips-tools"]], asked)

cu._has_system = lambda e: True
calls.clear()
cu.at_start()
inst = [a for a in calls if a[0] == "install"]
check("the package is there: the update goes in, its Python packages from the folder, without the network",
      len(inst) == 1 and "--no-index" in inst[0] and inst[0][-2:] == ["Flask==4.0.0", "NewThing==0.1"] and len(cu.again) == 1, calls)
started(cu)
calls.clear()
cu.back()
cu.at_start()
inst = [a for a in calls if a[0] == "install"]
check("going back brings the old version of a package back", len(inst) == 1 and inst[0][-1] == "Flask==3.0.1"
      and "NewThing" not in " ".join(inst[0]) and files_of(folder) == before, calls)
started(cu)
cu.fetch()
PIP_OK = lambda args: "Flask==4.0.0" not in args                 # noqa: E731
cu.at_start()
check("Python packages that do not install: everything is put back", files_of(folder) == before and not cu.again
      and "Python packages" in cu.status(online=False)["last"]["error"], cu.status(online=False)["last"])
PIP_OK = lambda args: True                                       # noqa: E731

put(PROJECT + "/requirements.txt", "flask>=3.0\n")
put(PROJECT + "/system_packages.txt", "git  command git\n")
write_version("1.3.0")
put(PROJECT + "/server.py", "def broken(:\n")
publish("1.3.0")
why = refused(lambda: cu.fetch(unsigned_ok=True), cu.UpdateError)
check("a server.py this Python cannot read is not even fetched to the end", why and "server.py does not run" in why, why)
ANSWERS["main/core.json.sig"] = b"AAAA"
check("a signature of something else is no signature", "maintainer" in (cu.check(force=True)["unsigned"] or ""), cu.check()["unsigned"])
ANSWERS["main/core.json"] = None
check("a repo without a list: an error, no update", cu.status(force=True)["error"] and not cu.status()["update"])
ANSWERS.clear()
shutil.which = real_which

# ---- git checkouts --------------------------------------------------------------------------------------------------
write_version("1.4.0", **{"web_files/page.html": "four"})
publish("1.4.0")
LIST = git(PROJECT, "rev-parse", "HEAD").decode().strip()
put(PROJECT + "/web_files/page.html", "work on 1.5.0")
git(PROJECT, "commit", "-q", "-am", "main moves on")

folder, cu = install("checkout", clone=True)
module_setup._pip = fake_pip
head = lambda: git(folder, "rev-parse", "HEAD").decode().strip()       # noqa: E731
put(folder + "/web_files/page.html", "mine")
why = refused(lambda: cu.fetch(unsigned_ok=True), cu.UpdateError)
check("a checkout with changes is refused", why and "page.html" in why and "with git" in why, why)
check("... which the status says beforehand", "page.html" in (cu.status(force=True)["change"]["problem"] or ""))
git(folder, "checkout", "-q", "web_files/page.html")
git(folder, "commit", "-q", "--allow-empty", "-m", "mine")
why = refused(lambda: cu.fetch(unsigned_ok=True), cu.UpdateError)
check("... and one with commits of its own", why and "commits that main does not have" in why, why)
git(folder, "reset", "-q", "--hard", BASE_COMMIT)

ANSWERS["main/core.json"] = get(PROJECT + "/core.json").replace('"generated"', '"generatec"').encode()
why = refused(lambda: cu.fetch(unsigned_ok=True), cu.UpdateError)
check("a list that is not the one in git is not matched to a commit", why and "no commit with exactly" in why, why)
ANSWERS.clear()

cu.fetch(unsigned_ok=True)
check("a checkout is fetched, and nothing in it changes", head() == BASE_COMMIT and not git(folder, "status", "--porcelain", "-uno"))
cu.at_start()
check("the next start goes forward to the commit of the list, not to where main is", head() == LIST and len(cu.again) == 1
      and get(folder + "/web_files/page.html") == "four", head())
check("... still on its branch, clean, and with the server's own files", git(folder, "symbolic-ref", "--short", "HEAD").strip() == b"main"
      and not git(folder, "status", "--porcelain", "-uno") and get(folder + "/config.json") == LATEST)
started(cu)
check("... and back is offered", cu.status(online=False)["previous"] == "1.0.0")
git(folder, "commit", "-q", "--allow-empty", "-m", "mine")
check("commits since: going back is left to git", "with git" in (refused(cu.back, cu.UpdateError) or ""))
git(folder, "reset", "-q", "--hard", LIST)
cu.back()
cu.at_start()
check("back at the commit from before", head() == BASE_COMMIT and get(folder + "/VERSION") == "1.0.0\n", (head(), cu._load()))
started(cu)

cu.fetch(unsigned_ok=True)
cu.at_start()
cu.again.clear()
cu.at_start()
check("a checkout that does not come up goes back as well", head() == BASE_COMMIT and cu.again == [""] and not cu.status(online=False)["last"]["ok"])
cu.again.clear()
cu.fetch(unsigned_ok=True)
put(folder + "/web_files/new.js", "an own file where the update has one")
cu.at_start()
check("git refuses to write over a file it does not know: all stays", head() == BASE_COMMIT and not cu.again
      and get(folder + "/web_files/new.js").startswith("an own") and "new.js" in cu.status(online=False)["last"]["error"],
      cu.status(online=False)["last"])

os.remove(folder + "/web_files/new.js")
cu.fetch(unsigned_ok=True)
put(folder + "/.git/index.lock", "somebody commits")
cu.at_start()
check("the lock of somebody else's git stays theirs", get(folder + "/.git/index.lock") == "somebody commits" and head() == BASE_COMMIT)
os.remove(folder + "/.git/index.lock")

# ---- a library that is a link (install.sh --library-dir) ---------------------------------------------------------------
if os.name != "nt":
    for clone in (False, True):
        folder, cu = install("linked-%s" % clone, clone=clone)
        library = os.path.join(TMP, "library-%s" % clone)
        put(library + "/pixiv/a.jpg", "a picture")
        put(library + "/VERSION", "not AtriHord's")
        put(folder + "/atrihord.env", "MEDIA_CACHE_DIR=%s\n" % library)
        os.symlink(library, folder + "/web_files/downloads")
        what = "a checkout" if clone else "a folder"
        cu.fetch(unsigned_ok=True)
        cu.at_start()
        there = lambda: (os.path.islink(folder + "/web_files/downloads") and os.readlink(folder + "/web_files/downloads") == library
                         and sorted(os.listdir(library)) == ["VERSION", "pixiv"] and get(library + "/pixiv/a.jpg") == "a picture"
                         and get(library + "/VERSION") == "not AtriHord's" and get(folder + "/atrihord.env") == "MEDIA_CACHE_DIR=%s\n" % library)
        check("%s whose library is a link is updated, and the link and what it points to stay" % what,
              len(cu.again) == 1 and get(folder + "/VERSION") != "1.0.0\n" and there(), cu._load())
        started(cu)
        cu.back()
        cu.at_start()
        check("... also when going back", get(folder + "/VERSION") == "1.0.0\n" and there(), cu._load())
        if clone:
            check("... and git does not list it", b"downloads" not in git(folder, "status", "--porcelain"), git(folder, "status", "--porcelain"))
    folder, cu = install("dangling")
    os.symlink(os.path.join(TMP, "no-such-drive"), folder + "/web_files/downloads")
    cu.fetch(unsigned_ok=True)
    cu.at_start()
    check("a link to a drive that is not there is not in the way either", len(cu.again) == 1 and os.path.islink(folder + "/web_files/downloads")
          and not os.path.exists(os.path.join(TMP, "no-such-drive")), cu._load())

# ---- the channel "release": the same lists, on the branch of the releases ----------------------------------------------
folder, cu = install("channels")
co, git_cu = install("channels clone", clone=True)
new = json.loads(get(PROJECT + "/core.json"))["version"]
for text in (None, "{}", "[]", "no json", '{"core_update": 5}', '{"core_update": {"channel": "nightly"}}', '{"core_update": {"channel": ["latest"]}}'):
    os.remove(folder + "/config.json") if text is None else put(folder + "/config.json", text)
    if cu.stored_channel() != "release":
        check("no channel chosen: release", False, text)
check("the channel is release unless an admin chose the other", cu.stored_channel() == "release" and git_cu.stored_channel() == "latest")
put(co + "/config.json", "{}")
before = files_of(folder)
s = cu.status(force=True)
check("no release yet: said so, nothing is offered, and it is no error", s["channel"] == "release" and s["no_release"] and not s["update"]
      and not s["error"] and s["latest"] is None and s["change"] is None, s)
check("... nor is there anything to fetch", refused(lambda: cu.fetch(unsigned_ok=True), cu.UpdateError) == cu.NO_RELEASE)
s = cu.status(force=True, channel="latest")
check("... while the other channel has something, asked just this time", s["update"] and s["latest"] == new and s["channel"] == "latest"
      and cu.stored_channel() == "release", s)
check("each channel has an answer of its own to reuse", cu.status()["no_release"] and cu.status(channel="latest")["update"])

git(PROJECT, "branch", "release", UNSIGNED_110)
s = cu.status(force=True)
check("a release: that version is offered, not the later one of main", s["update"] and s["latest"] == "1.1.0" and s["unsigned"]
      and not s["no_release"] and not s["ahead"], s)
check("... with the same warning", refused(cu.fetch, cu.Unsigned))
check("fetching goes by the channel too", cu.fetch(unsigned_ok=True)["version"] == "1.1.0")
cu.at_start()
started(cu)
check("... and installs exactly the release", files_of(folder) == tree("release"))
s = cu.status(force=True)
check("on the release: nothing newer", not s["update"] and not s["ahead"] and s["latest"] == "1.1.0", s)
git_cu.fetch(unsigned_ok=True)
git_cu.at_start()
started(git_cu)
check("a checkout goes forward to the commit of the release", git(co, "rev-parse", "HEAD").decode().strip() == UNSIGNED_110
      and not git(co, "status", "--porcelain", "-uno"))

put(folder + "/config.json", LATEST)
cu.fetch(unsigned_ok=True)
cu.at_start()
started(cu)
put(folder + "/config.json", "{}")
s = cu.status(force=True)
check("from latest back to release: nothing is offered, and the status says that this server is ahead", s["version"] == new
      and s["ahead"] and not s["update"] and s["latest"] == "1.1.0", s)
check("... an older release is never fetched", "newest" in (refused(lambda: cu.fetch(unsigned_ok=True), cu.UpdateError) or ""))
git(PROJECT, "branch", "-f", "release", LIST)
s = cu.status(force=True)
check("... until the release is this version", not s["ahead"] and not s["update"] and s["latest"] == new, s)
s = git_cu.status(force=True)
check("the next release is offered", s["update"] and s["latest"] == new, s)

# ---- the tool after a rebase ----------------------------------------------------------------------------------------
d = json.loads(get(PROJECT + "/core.json"))
put(PROJECT + "/core.json", json.dumps(dict(d, commit="ab" * 20)))
r = publish_core("--check")
check("publish_core.py --check finds a list whose commit is not in the branch", r.returncode != 0 and "publish again" in r.stderr, r.stderr)
git(PROJECT, "checkout", "-q", "core.json")

# ---- a real process ---------------------------------------------------------------------------------------------------
if os.name != "nt":
    env = dict(os.environ, MEDIA_CORE_URL=WEB, MEDIA_MODULES_PUBKEY=PUB, PYTHONDONTWRITEBYTECODE="1")
    env.pop("ATRIHORD_CORE_UPDATE", None)
    folder, cu = install("process")

    def run(*args):
        return subprocess.run([sys.executable, *args], cwd=folder, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              timeout=120)

    r = run("core_update.py", "check", "--channel", "release")
    check("command line: --channel asks the other one", r.returncode == 0 and "channel    release" in r.stdout, r.stdout + r.stderr)
    r = run("core_update.py", "fetch")
    check("command line: without --unsigned nothing is fetched, and the warning is shown", r.returncode == 1 and "Proceed at your own risk" in r.stderr
          and "--unsigned" in r.stderr, r.stderr)
    r = run("core_update.py", "fetch", "--unsigned")
    check("... with it, it is", r.returncode == 0 and "1.4.0 is fetched" in r.stdout, r.stdout + r.stderr)
    r = run("-u", "server.py")
    check("a real start: the process becomes the new version, and it comes up", re.findall(r"^up (.*)$", r.stdout, re.M) == ["1.4.0"]
          and r.returncode == 0, r.stdout + r.stderr)
    r = run("core_update.py", "status")
    check("... the status says so", "previous   1.0.0" in r.stdout and "1.0.0 to 1.4.0: done" in r.stdout, r.stdout + r.stderr)

    put(PROJECT + "/tool.sh", "#!/bin/sh\n", 0o755)
    git(PROJECT, "add", "tool.sh")
    git(PROJECT, "update-index", "--chmod=+x", "tool.sh")
    write_version("1.5.0", server="broken")
    publish("1.5.0")
    run("core_update.py", "fetch", "--unsigned")
    env["INVOCATION_ID"], real_env = "x", env                 # systemd runs this one: it is the parent, process 1 ...
    one = "import core_update, os, runpy, sys\nos.getppid = lambda: 1\nsys.argv = ['server.py']\nrunpy.run_path('server.py', run_name='__main__')"
    env["SYSTEMD_EXEC_PID"] = ""
    r = run("-c", one)
    check("a version that ends while it starts", re.findall(r"^up (.*)$", r.stdout, re.M) == ["1.5.0"] and r.returncode == 3, r.stdout + r.stderr)
    check("... its executable files are", os.stat(folder + "/tool.sh").st_mode & stat.S_IXUSR)
    check("... and with systemd nobody else starts it", "nobody starts" not in r.stdout, r.stdout)
    r = run("-c", one)
    check("... the next start is the old version again, without a hand", re.findall(r"^up (.*)$", r.stdout, re.M) == ["1.4.0"]
          and r.returncode == 0 and not os.path.exists(folder + "/tool.sh"), r.stdout + r.stderr)
    del env["INVOCATION_ID"]
    run("core_update.py", "fetch", "--unsigned")
    r = run("-u", "server.py")
    check("without systemd the old version comes back by itself, from one start by hand",
          re.findall(r"^up (.*)$", r.stdout, re.M) == ["1.5.0", "1.4.0"] and "nobody starts the server" in r.stdout and r.returncode == 3, r.stdout + r.stderr)
    ends = ("import atexit, core_update, os\ncore_update.at_start()\nprint('pid', os.getpid(), os.environ.get('MEDIA_X'), flush=True)\n"
            "if not os.path.exists('../second'):\n    open('../second', 'w').close()\n    os.environ['MEDIA_X'] = 'read from atrihord.env'\n"
            "    os.chdir('/')\n    atexit.register(print, 'saved', flush=True)\n    core_update.start_again()\n")
    r = run("-c", ends)
    pids = re.findall(r"^pid (\d+) (.*)$", r.stdout, re.M)
    check("starting itself again: the same process, what a normal end saves is saved, and the environment is the one it was started with",
          len(pids) == 2 and pids[0] == pids[1] and pids[0][1] == "None" and r.stdout.count("saved") == 1, r.stdout + r.stderr)
    r = run("core_update.py", "back")
    check("... from which going back to 1.0.0 is still possible", r.returncode == 0, r.stderr)
    r = run("server.py")
    check("... and works", re.findall(r"^up (.*)$", r.stdout, re.M) == ["1.0.0"], r.stdout + r.stderr)

# ---- line ends that git changes (.gitattributes) --------------------------------------------------------------------------
patterns = [x.split()[0] for x in get(beside(".gitattributes")).splitlines() if "eol=crlf" in x.split()]
check("every kind of file that .gitattributes gives CRLF is known to core_update.py", patterns
      and sorted(patterns) == sorted("*" + s for s in cu.CRLF_SUFFIXES), patterns)
put(PROJECT + "/.gitattributes", "*.ps1 text eol=crlf\n*.bat text eol=crlf\n")
put(PROJECT + "/win/a.ps1", "one\r\ntwo\r\n")
put(PROJECT + "/win/b.bat", "same\r\n")
put(PROJECT + "/win/dos.txt", "stored\r\nwith CRLF\r\n")
write_version("2.0.0")
publish("2.0.0")
listed = json.loads(get(PROJECT + "/core.json"))["files"]
check("the list names a script as git stores it, whatever the checkout it is made in holds", get(PROJECT + "/win/a.ps1") == "one\r\ntwo\r\n"
      and listed["win/a.ps1"]["sha256"] == cu._sha(b"one\ntwo\n") and listed["win/a.ps1"]["size"] == 8
      and listed["win/dos.txt"]["sha256"] == cu._sha(b"stored\r\nwith CRLF\r\n"), listed)
check("... and --check agrees", publish_core("--check").returncode == 0, publish_core("--check").stderr)


def unpack(folder):
    """What a git archive of main puts there."""
    with tarfile.open(fileobj=io.BytesIO(git(PROJECT, "archive", "main"))) as t:
        for m in t.getmembers():
            if m.isfile():
                put(folder + "/" + m.name, t.extractfile(m).read())


folder, cu = install("archive")
shutil.rmtree(folder)
unpack(folder)
put(folder + "/config.json", LATEST)
from_archive = files_of(folder)
check("a git archive has the scripts with CRLF, a file stored with CRLF as it is", from_archive["win/a.ps1"] == "one\r\ntwo\r\n"
      and from_archive["win/dos.txt"] == "stored\r\nwith CRLF\r\n")
check("... and no file of it counts as changed", cu.plan(cu.installed_list()) == ([], [], []), cu.plan(cu.installed_list()))
put(PROJECT + "/win/a.ps1", "one\r\nthree\r\n")
write_version("2.1.0")
publish("2.1.0")
check("a new version of the script: nothing here was changed by hand", cu.status(force=True)["change"]["local"] == [], cu.status()["change"])
cu.fetch(unsigned_ok=True)
cu.at_start()
started(cu)
check("the update writes the script as the list names it, and leaves the one that is the same", get(folder + "/win/a.ps1") == "one\nthree\n"
      and get(folder + "/win/b.bat") == "same\r\n" and cu.plan(cu.installed_list()) == ([], [], []), cu.plan(cu.installed_list()))
unpack(folder)
check("an archive of the same version over it: still nothing changed, and going back is not refused", get(folder + "/win/a.ps1") == "one\r\nthree\r\n"
      and cu.plan(cu.installed_list()) == ([], [], []) and refused(cu.back) is None, refused(cu.back))
cu.at_start()
check("... and puts back exactly what was there", files_of(folder) == from_archive and len(cu.again) == 1, cu._load())
started(cu)
put(folder + "/win/a.ps1", "one\r\nby hand\r\n")
check("a script that somebody did change still counts", cu.status(force=True)["change"]["local"] == ["win/a.ps1"], cu.status()["change"])
folder, cu = install("line-ends-git", ref="main~2", clone=True)
check("a checkout with converted line ends is not a changed one", get(folder + "/win/a.ps1") == "one\r\ntwo\r\n" and not cu._git_dirty())
cu.fetch(unsigned_ok=True)
cu.at_start()
check("... and git writes them as it does", get(folder + "/win/a.ps1") == "one\r\nthree\r\n" and len(cu.again) == 1 and not cu._git_dirty(), cu._load())
started(cu)
check("... nor is going back refused there", refused(cu.back) is None)

# ---- server.py and install.sh ------------------------------------------------------------------------------------------
src = get(SERVER)
code = re.sub(r"(?m)^#.*\n", "", src)
check("server.py begins with it, before every other import", code.lstrip().startswith(
    'import core_update\nif __name__ == "__main__":\n    core_update.at_start()\n'), code[:120])
check("... and confirms last, right before it serves", re.search(r"core_update\.confirm\(\).*\n\s+try:\n\s+app\.run\(", src))
check("... after which it starts itself again only when an update asked for it",
      re.search(r"finally:\n\s+if RESTART\.starts_again\(\):\n\s+core_update\.start_again\(\)\s*$", src))
check("install.sh reads the packages from the same file", "system_packages.txt" in get(beside("install.sh"))
      and "missing+=(ffmpeg)" not in get(beside("install.sh")) and cu.parse_system(get(beside("system_packages.txt"))))

web.shutdown()


def writable(fn, path, _exc):
    os.chmod(path, 0o700)
    fn(path)


shutil.rmtree(TMP, onerror=writable)
print("\n%s" % ("ALL PASS" + ("" if os.name != "nt" else " (without the Linux part)") if not FAILED else "%d FAILED: %s" % (len(FAILED), FAILED)))
sys.exit(1 if FAILED else 0)
