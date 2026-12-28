#!/usr/bin/env python3
"""Which version a new install gets: install_version.py.

    python3 tests/server_checks/install_version_check.py [server.py]     a few seconds; needs git, no network

A throw-away git repository plays the project: a released version, and a newer one on main. The real publishing tool
writes its lists, and a local web server hands out its files the way GitHub does. Fresh checkouts and plain folders
are moved between the two.
"""
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if len(sys.argv) > 1 and os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), "install_version.py")):
    REPO = os.path.dirname(os.path.abspath(sys.argv[1]))
sys.path.insert(0, REPO)
import atri_ed25519  # noqa: E402
import core_update as cu  # noqa: E402
import install_version as iv  # noqa: E402
import module_manager  # noqa: E402

FAILED = []
TMP = os.path.realpath(tempfile.mkdtemp(prefix="install_version_check_"))
PROJECT = os.path.join(TMP, "project")
KEY = "42" * 32
PUB = atri_ed25519.public_key(bytes.fromhex(KEY)).hex()
module_manager.PUBKEY_HEX = PUB


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else "   -> %s" % (detail,)), flush=True)
    if not cond:
        FAILED.append(label)


def put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())


def get(path):
    try:
        with open(path, "rb") as fh:
            return fh.read().decode()
    except FileNotFoundError:
        return None


def git(folder, *args):
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false",
                        "-c", "commit.gpgsign=false", *args], cwd=folder, stdin=subprocess.DEVNULL, capture_output=True)
    if r.returncode:
        raise SystemExit("git %s: %s" % (" ".join(args), r.stderr.decode()))
    return r.stdout.decode().strip()


def publish(version, **files):
    put(PROJECT + "/VERSION", version + "\n")
    for path, data in files.items():
        put(os.path.join(PROJECT, path), data)
    git(PROJECT, "add", "-A")
    git(PROJECT, "commit", "-q", "-m", "version " + version)
    keyfile = os.path.join(TMP, "key")
    put(keyfile, KEY)
    r = subprocess.run([sys.executable, "-B", PROJECT + "/tools/publish_core.py", "--key", keyfile], capture_output=True, text=True,
                       env=dict(os.environ, MEDIA_MODULES_PUBKEY=PUB))
    if r.returncode:
        raise SystemExit(r.stdout + r.stderr)
    git(PROJECT, "add", "-A")
    git(PROJECT, "commit", "-q", "-m", "list of " + version)
    return git(PROJECT, "rev-parse", "HEAD")


DOWN, UNSIGNED = [], []


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        ref, _, rel = urllib.parse.unquote(self.path).lstrip("/").partition("/")
        r = subprocess.run(["git", "cat-file", "blob", "%s:%s" % (ref, rel)], cwd=PROJECT, capture_output=True)
        found = r.returncode == 0 and not (UNSIGNED and rel.endswith(".sig"))
        self.send_response(500 if DOWN else 200 if found else 404)
        self.send_header("Content-Length", str(len(r.stdout) if found and not DOWN else 0))
        self.end_headers()
        if found and not DOWN:
            self.wfile.write(r.stdout)

    def log_message(self, *args):
        pass


web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=web.serve_forever, daemon=True).start()
cu.BASE_URL = "http://127.0.0.1:%d/" % web.server_port

for name in ("core_update.py", "module_manager.py", "module_setup.py", "atri_ed25519.py", "worker_features.py", "tools/publish_core.py",
             "tools/publish_modules.py", ".gitignore", "system_packages.txt"):
    put(PROJECT + "/" + name, open(os.path.join(REPO, name), "rb").read())
git(TMP, "init", "-q", "-b", "main", PROJECT)
OLD = publish("1.4.0", **{"server.py": "old", "requirements.txt": "", "web/a.js": "a", "web/gone.js": "only in 1.4.0"})
os.remove(PROJECT + "/web/gone.js")
NEW = publish("1.5.0", **{"server.py": "new", "web/b.js": "only in 1.5.0"})


def folder(name, ref, clone):
    here = os.path.join(TMP, name)
    git(TMP, "clone", "-q", "-c", "core.autocrlf=false", PROJECT, here)
    git(here, "reset", "-q", "--hard", ref)
    if not clone:
        shutil.rmtree(here + "/.git", onerror=lambda f, p, e: (os.chmod(p, 0o700), f(p)))
    cu.BASE_DIR, cu.STATE_FILE, cu.FILES_DIR = here, here + "/core_update_state.json", here + "/core_update_files"
    return here


def state(here):
    """(VERSION, server.py, the two files only one version has, the channel)"""
    return (cu.disk_version(), get(here + "/server.py"), get(here + "/web/gone.js") is not None, get(here + "/web/b.js") is not None,
            json.loads(get(here + "/config.json") or "{}").get("core_update", {}).get("channel"))


IS_OLD, IS_NEW = ("1.4.0", "old", True, False), ("1.5.0", "new", False, True)


def one(channel):
    return next(o for o in iv.offers() if o["channel"] == channel)


def refused(fn):
    try:
        fn()
    except cu.UpdateError as e:
        return str(e) or type(e).__name__
    return ""


# ---- while nothing is released
here = folder("early", NEW, True)
found = iv.offers()
check("no release yet: main is the only version offered, and it is here", [c[0] for c in iv.choices(found)] == ["latest"]
      and iv.unavailable(found) == ["The last release: %s." % cu.NO_RELEASE] and found[1]["same"], found)
check("... taking it only writes the channel down", iv.take(one("latest")) is False and state(here) == IS_NEW + ("latest",), state(here))
check("... the release cannot be taken", cu.NO_RELEASE in refused(lambda: iv.take(one("release"))))

git(PROJECT, "branch", "release", OLD)
for clone in (True, False):
    kind = "a git checkout" if clone else "a plain folder"
    here = folder("back%d" % clone, NEW, clone)
    found = iv.offers()
    check("%s of main: both are offered, the release first" % kind,
          [(o["channel"], o["version"], o["same"]) for o in found] == [("release", "1.4.0", False), ("latest", "1.5.0", True)]
          and [c[0] for c in iv.choices(found)] == ["release", "latest"], found)
    put(here + "/config.json", '{"theme": "dark"}')
    check("... the release: exactly its files, and the channel; the rest of config.json stays",
          iv.take(found[0]) is True and state(here) == IS_OLD + ("release",) and json.loads(get(here + "/config.json"))["theme"] == "dark"
          and one("release")["same"], state(here))
    check("... and nothing is left behind", not [n for n in (os.listdir(cu.FILES_DIR) if os.path.isdir(cu.FILES_DIR) else []) if n.startswith("install-")])
    check("... the update that follows is offered on the other channel only", not cu.newer(cu.check(force=True, channel="release"))
          and cu.newer(cu.check(force=True, channel="latest")))
    check("... and forward again", iv.take(one("latest")) is True and state(here) == IS_NEW + ("latest",), state(here))
    if clone:
        check("... on its own branch, clean", git(here, "rev-parse", "HEAD") == NEW and git(here, "branch", "--show-current") == "main"
              and git(here, "status", "--porcelain") == "", git(here, "status", "--porcelain"))

    put(here + "/web/a.js", "mine")
    said = refused(lambda: iv.take(one("release")))
    check("%s with a file somebody changed: refused, the file stays, the channel too" % kind,
          ("changes" if clone else "changed in this folder: web/a.js") in said and state(here) == IS_NEW + ("latest",) and get(here + "/web/a.js") == "mine", said)

here = folder("own", NEW, True)
put(here + "/mine.txt", "x")
git(here, "add", "-A")
git(here, "commit", "-q", "-m", "mine")
mine = git(here, "rev-parse", "HEAD")
said = refused(lambda: iv.take(one("release")))
check("a checkout with commits of its own is left alone", "does not have" in said and git(here, "rev-parse", "HEAD") == mine, said)

# ---- not signed, not reachable, not fresh
UNSIGNED.append(1)
here = folder("unsigned", NEW, False)
said = refused(lambda: iv.take(one("release")))
check("a list that is not signed needs the person's yes", said and state(here) == IS_NEW + (None,), said)
check("... with it, it is taken", iv.take(one("release"), True) is True and state(here) == IS_OLD + ("release",), state(here))
UNSIGNED.clear()

here = folder("typed", NEW, False)
answers, said = ["7\n", "x\n", "\n"], []
check("line by line: a wrong number is asked again, enter takes the release",
      iv.ask(said.append, lambda prompt: answers.pop(0)) is True and state(here) == IS_OLD + ("release",) and "1) The last release: 1.4.0" in "".join(said), said)
UNSIGNED.append(1)
here = folder("typed2", NEW, False)
answers, said = ["1\n", "no\n", "2\n"], []
check("... not signed: a warning, and anything but yes asks again; what is here needs none",
      iv.ask(said.append, lambda prompt: answers.pop(0)) is False and state(here) == IS_NEW + ("latest",) and "WARNING" in "".join(said), said)
UNSIGNED.clear()
check("... a terminal that is gone ends it", "no answer" in refused(lambda: iv.ask(said.append, lambda prompt: "")))

DOWN.append(1)
here = folder("offline", NEW, True)
found = iv.offers()
check("no network: said, and what is in the folder can be installed", [c[0] for c in iv.choices(found)] == [""] and len(iv.unavailable(found)) == 2, found)
DOWN.clear()

here = folder("lived", NEW, True)
put(here + "/users.json", "{}")
said = refused(lambda: iv.take(one("release")))
check("a folder where AtriHord has run is not touched: updates are for Settings", not iv.fresh() and "Settings" in said and state(here) == IS_NEW + (None,), said)

web.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS" if not FAILED else "%d FAILED: %s" % (len(FAILED), "; ".join(FAILED)))
sys.exit(bool(FAILED))
