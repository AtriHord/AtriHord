"""Checks of what optional modules need on the host (module_setup.py, and its use in module_manager.py and module_host.py).

    python tests/server_checks/module_setup_check.py [<staged server.py>]

No Flask, no network, no root, nothing outside a temp folder. The modules are made up here. Three parts:
- everywhere: the rules for "needs" and "setup" in module.json; where the scripts are put; a module that lacks something
  waits while its old version runs; setup/user.py (once, failing, too slow, tried again); what overview() says;
- with a Python that can make a venv: the packages, with real pip on wheels written here: a conflict changes nothing, the
  start needs no index, whose packages a module may change;
- on Linux: `module_manager.py setup` at a pseudo terminal with a stand-in for sudo, apt-get and apt-cache on the PATH:
  what is asked and run, that the bytes shown are the bytes run, the stamp, and that nothing but this command calls sudo.
A part that cannot run here prints SKIP and says why.
"""
import ast
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STAGE = os.path.dirname(os.path.abspath(sys.argv[1])) if len(sys.argv) > 1 else ROOT
sys.path.insert(0, STAGE)
import module_host  # noqa: E402
import module_manager as mm  # noqa: E402
import module_setup as ms  # noqa: E402

LINUX = sys.platform.startswith("linux")
FAILS = []


def check(cond, what, detail=""):
    print(("PASS " if cond else "FAIL ") + what + ("" if cond or detail == "" else "  (%s)" % (detail,)))
    if not cond:
        FAILS.append(what)


def refused(fn, what, needle=""):
    try:
        fn()
    except mm.ModuleError as e:
        check(needle.lower() in str(e).lower(), "%s (message: %s)" % (what, str(e)[:160]))
        return
    check(False, "not refused: " + what)


# realpath: on macOS and some CI machines the temp folder is a link, and the stamp's name is made from the real one
tmp = os.path.realpath(tempfile.mkdtemp(prefix="modsetup-"))
BASE = os.path.join(tmp, "app")
SRC = os.path.join(BASE, "modules")
PROGS = os.path.join(tmp, "progs")              # what is "installed on the host"
FAKE = os.path.join(tmp, "fake")                # sudo, apt-get, apt-cache
CALLS = os.path.join(tmp, "calls.log")          # every call of those
STAMPS = os.path.join(tmp, "stamps")
for d in (SRC, PROGS, FAKE):
    os.makedirs(d)


def point(manager, setup):
    manager.BASE_DIR = BASE
    manager.SOURCE_DIR = SRC
    manager.INSTALL_DIR = os.path.join(BASE, "web_files", "js", "modules")
    manager.PREVIOUS_DIR = os.path.join(manager.INSTALL_DIR, ".previous")
    manager.REMOVED_DIR = os.path.join(manager.INSTALL_DIR, ".removed")
    manager.SERVER_INSTALL_DIR = os.path.join(BASE, "server_modules")
    manager.BASE_URL = "http://127.0.0.1:9/modules/"
    setup.ROOT_STATE_DIR = STAMPS


point(mm, ms)
SM = mm.SERVER_INSTALL_DIR
os.environ["PATH"] = os.pathsep.join([PROGS, FAKE, os.environ["PATH"]])


def calls():
    try:
        return open(CALLS, encoding="utf-8").read().splitlines()
    except OSError:
        return []


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    if mode:
        os.chmod(path, mode)


if LINUX:
    write(os.path.join(FAKE, "sudo"), '#!/bin/bash\n'
          'printf "sudo %%s\\n" "$(printf "%%s " "$@" | head -c 200 | tr "\\n" " ")" >> %s\n'
          '[ "$2" = /bin/bash ] && [ -x "$BEFORE_SUDO" ] && "$BEFORE_SUDO"\n'
          '[ "$1" = -k ] && shift\nexec "$@"\n' % CALLS, 0o755)
    write(os.path.join(FAKE, "apt-get"), '#!/bin/bash\necho "apt-get $*" >> %s\n'
          '[ "$1" = update ] && touch %s/updated\n'
          'if [ "$1" = install ]; then for p in "$@"; do [ "$p" = samba ] && printf "#!/bin/sh\\n" > %s/smbd && chmod +x %s/smbd; done; fi\n'
          'exit 0\n' % (CALLS, tmp, PROGS, PROGS), 0o755)
    write(os.path.join(FAKE, "apt-cache"), '#!/bin/bash\nn="${@: -1}"\n'
          '[ "$n" = samba ] || [ "$n" = extra-tool ] || { [ "$n" = late ] && [ -e %s/updated ]; }\n' % tmp, 0o755)


def program(name, there=True):
    """Put a program on (or take it off) the "host"."""
    for ext in ("", ".exe"):                     # Windows finds it by the second name
        path = os.path.join(PROGS, name + ext)
        if there:
            write(path, "#!/bin/sh\n", 0o755)
        elif os.path.exists(path):
            os.remove(path)


PLAIN = "def register(core):\n    pass\n"


def module(mid, version="1.0.0", needs=None, setup=None, user=None, root=None, server=True, code=PLAIN, requires=None):
    folder = os.path.join(SRC, mid)
    shutil.rmtree(folder, ignore_errors=True)
    files = {"module.js": "// %s\n" % version}
    if server:
        files["server/__init__.py"] = code
    if user is not None:
        files["setup/user.py"] = user
    if root is not None:
        files["setup/root.sh"] = root
    m = {"id": mid, "name": mid.title(), "version": version, "description": "test module", "files": ["module.json"] + sorted(files)}
    for key, value in (("needs", needs), ("setup", setup), ("requires", requires)):
        if value is not None:
            m[key] = value
    for rel, text in files.items():
        write(os.path.join(folder, *rel.split("/")), text)
    write(os.path.join(folder, "module.json"), json.dumps(m))
    return m


class FakeApp:
    blueprints = {}


def start():
    """A server start: a new Host on what is in place and what waits."""
    log = []
    host = module_host.Host(FakeApp(), BASE, blueprint_factory=lambda name, pkg, **k: None, log=log.append)
    host.load_all()
    host.text = "\n".join(log)
    return host


def row(mid):
    return next(r for r in mm.overview(online=False)["modules"] if r["id"] == mid)


def reset():
    for d in (SM, mm.INSTALL_DIR, SRC, STAMPS):
        shutil.rmtree(d, ignore_errors=True)
    os.makedirs(SRC)


# ---- module.json --------------------------------------------------------------------------------------------------
def manifest(needs=None, setup=None, files=(), server=True):
    m = {"id": "x", "name": "X", "version": "1.0.0", "description": "", "files": ["module.json", "module.js", *files]
         + (["server/__init__.py"] if server else [])}
    if needs is not None:
        m["needs"] = needs
    if setup is not None:
        m["setup"] = setup
    return m


def ok(what, *a, **k):
    try:
        mm.check_manifest(manifest(*a, **k), "x")
        check(True, "accepted: " + what)
    except mm.ModuleError as e:
        check(False, "accepted: " + what, e)


def bad(what, needle, *a, **k):
    refused(lambda: mm.check_manifest(manifest(*a, **k), "x"), "refused: " + what, needle)


USER, SHELL = "setup/user.py", "setup/root.sh"
DOES = {"does": "Creates a share"}
ok("every key", {"programs": {"smbd": {"apt": "samba"}, "deno": {"hint": "deno 2.3 or newer, https://deno.com", "optional": "all YouTube formats"}},
                 "pip": ["curl_cffi==0.7.4", "torch==2.1.0"]}, {"user": True, "root": dict(DOES, undo="Delete it")}, [USER, SHELL])
ok("several packages for a program, a name ending in +", {"programs": {"g++": {"apt": ["g++", "libc6-dev"]}}})
ok("empty needs and setup", {}, {})
bad("needs without server code", "server code", {"programs": {}}, server=False)
bad("a setup script without server code", "server code", None, {"user": True}, [USER], server=False)
bad("an unknown key in needs", "only programs and pip", {"apt": ["samba"]})
bad("an unknown key in a program", "only apt", {"programs": {"smbd": {"apt": "samba", "deb": 1}}})
bad("an unknown key in setup", "only user and root", None, {"wsl": True})
bad("needs that is null", "needs", {"programs": None})
bad("needs that is a list", "needs", [])
for name in ("../smbd", "/usr/sbin/smbd", "", "-x", "a b", "smbd\n", "a" * 65):
    bad("program name %r" % name[:20], "program name", {"programs": {name: {"apt": "samba"}}})
for apt in ("gzip-", "-y", "Samba", "samba=1.0", "samba/sid", "sam*ba", "samba ", "a", "", [], ["ok-one", "gzip-"], ["aa"] * 5, 3, "samba\n"):
    bad("apt package %r" % (apt,), "apt package", {"programs": {"smbd": {"apt": apt}}})
bad("a program without apt or hint", "hint", {"programs": {"deno": {}}})
bad("a hint with http://", "https", {"programs": {"deno": {"hint": "http://deno.com"}}})
for text in ("a\nb", "a\x1b[2K", "\u202egnp", "", "  ", "x" * 201, 5):
    bad("hint %r" % (text if isinstance(text, int) else text[:12]), "hint", {"programs": {"deno": {"hint": text}}})
for pin in ("x", "x>=1", "x==1.*", "x[y]==1", "x==1 ; python_version>'3'", "https://example.com/x.whl", "-r==1", "x==1\n", "--index-url=a==1", 1):
    bad("pip %r" % (pin,), "exact versions", {"pip": [pin]})
bad("one package twice, spelled differently", "twice", {"pip": ["a_b==1", "A-b==2"]})
bad("17 packages", "exact", {"pip": ["p%d==1" % i for i in range(17)]})
bad("setup.user without the file", "belong together", None, {"user": True})
bad("the file without setup.user", "belong together", None, None, [USER])
bad("setup.root without the file", "belong together", None, {"root": DOES})
bad("the file without setup.root", "belong together", None, {}, [SHELL])
bad("setup.user that is not true", "only be true", None, {"user": "yes"}, [USER])
bad("setup.root that says nothing", "what it does", None, {"root": {}}, [SHELL])
bad("setup.root with a line break", "what it does", None, {"root": {"does": "a\nb"}}, [SHELL])
bad("another file in setup/", "only user.py and root.sh", None, {"user": True}, [USER, "setup/helper.py"])
bad("a script elsewhere", "not a file a module may carry", None, None, ["run.sh"])
for text, what in ((b"echo hi\r\n", "CR line ends"), (b"rm -rf /x\r\x1b[2Kecho hello\n", "an escape sequence"), (b"\xff\xfe", "no UTF-8"),
                   (b"", "nothing"), (b"echo \xe2\x80\xaeabc\n", "a text direction character"), (b"#" * 65537, "more than 64 KB"),
                   (b"a\0b\n", "a zero byte"), ("a\u2028b\n".encode(), "a Unicode line separator")):
    refused(lambda: ms.check_root_script("x", text), "refused: root.sh with " + what)
check(ms.check_root_script("x", "\tif true; then echo 'grün'; fi\n".encode()).startswith("\tif"), "accepted: root.sh with tabs and umlauts")


def index(m):
    e = dict(m, sha256={f: "0" * 64 for f in m["files"]}, sizes={f: 1 for f in m["files"]})
    return e, json.dumps({"format": 2, "modules": {"x": e}}).encode()


real_verify, mm.atri_ed25519.verify = mm.atri_ed25519.verify, lambda *a: True
e, raw = index(manifest({"pip": ["a==1"]}, {"user": True, "root": DOES}, [USER, SHELL]))
sig = base64.b64encode(b"s" * 64).decode()
check(mm.check_index(raw, sig)["modules"]["x"]["needs"] == {"pip": ["a==1"]}, "the signed list takes a module with needs and scripts")
e["sizes"][SHELL] = 65537
refused(lambda: mm.check_index(json.dumps({"format": 2, "modules": {"x": e}}).encode(), sig), "refused: a list with a larger root.sh", "64 KB")
mm.atri_ed25519.verify = real_verify
check(not mm.legacy_ok(e), "a module with needs is not in the list for older installs")

# ---- where the files go ---------------------------------------------------------------------------------------------
NOTE = "import os, sys\nopen(sys.argv[1] + 'ran.txt', 'a').write(os.getcwd() + '\\n')\nprint('hello from setup')\n"
module("both", setup={"user": True, "root": DOES}, user=NOTE, root="echo hi\n")
mm.install_local("both")
write(os.path.join(STAMPS, ms._stamp_name("both", BASE)), hashlib.sha256(b"echo hi\n").hexdigest() + "\n")
h = start()
served = [os.path.join(r, f) for r, _d, fs in os.walk(os.path.join(BASE, "web_files")) for f in fs]
check(h.running("both") and served and not any("user.py" in p or "root.sh" in p or "__init__" in p for p in served),
      "scripts are never below web_files", served)
check(os.path.isfile(os.path.join(SM, "both", "setup", "root.sh")), "they lie beside the server part")
before = mm.server_fingerprint("both")
write(os.path.join(SM, "both", "setup", "root.sh"), "echo other\n")
check(mm.server_fingerprint("both") != before, "the fingerprint covers the scripts")
check(not start().running("both"), "a root.sh that is not the one that ran stops the module")
ran = os.path.join(BASE, "module_both_ran.txt")
check(open(ran).read().count("\n") == 1, "user.py ran once in two starts")
module("crlf", setup={"root": DOES}, root="x\n")
open(os.path.join(SRC, "crlf", "setup", "root.sh"), "wb").write(b"echo\r\n")
refused(lambda: mm.install_local("crlf"), "an install checks root.sh", "line 1")
check("crlf" not in mm.pending(), "... and stores nothing")

# ---- a program is missing ---------------------------------------------------------------------------------------------
reset()
TELL = "def register(core):\n    core.provide('%s.v', core.version)\n    core.provide('%s.at', core.program('smbd'))\n"
module("share")
mm.install_local("share")
check(start().running("share"), "a module without needs runs as before")
NEEDS = {"programs": {"smbd": {"apt": "samba"}, "deno-x": {"hint": "deno 2.3 or newer, https://deno.com",
                                                       "optional": "all YouTube formats (without it only some)"}}}
module("share", "2.0.0", needs=NEEDS, code=TELL % ("share", "share"))
r = row("share")
check(r["needs"]["missing"] == ["smbd (Debian package samba)"], "an offered version is judged once it waits or runs", r["needs"]) \
    if not r["server_installed"] else check(r["needs"] is None, "the row speaks of the version in place, which needs nothing", r["needs"])
mm.install_local("share")
h = start()
check(h.running("share") and h.loaded["share"]["version"] == "1.0.0", "an update that lacks a program: the old version runs")
check("needs setup on the host: missing: smbd (Debian package samba)" in h.text, "the log says what is missing", h.text)
check("share" in mm.pending() and "setup_error" not in mm.pending()["share"], "the update goes on waiting")
check(h.state()["share"]["restart"] is None, "a restart is not said to help")
check(row("share")["stays"] == "", "nothing is there yet that a removal would leave", row("share")["stays"])
n = row("share")["needs"]
check(n["blocked"] and n["missing"] and n["optional"] == ["deno-x (deno 2.3 or newer, https://deno.com), for all YouTube formats (without it only some)"],
      "overview: what is missing and what is optional", n)
if shutil.which("apt-get"):
    check(n["commands"] == ["sudo apt-get install --no-remove -- samba"], "overview: a plain apt command", n["commands"])
program("smbd")
check(not row("share")["needs"]["blocked"] and h.state()["share"]["restart"] == "update", "installed meanwhile: a restart brings the update")
h = start()
check(h.loaded["share"]["version"] == "2.0.0" and h.get("share.v") == "2.0.0", "and it does; an optional program does not hold it back")
check((h.get("share.at") or "").startswith(PROGS), "core.program gives the path", h.get("share.at"))
program("smbd", False)
h = start()
check(not h.running("share") and "smbd" in h.loaded["share"]["error"] and h.off() == ["share"], "gone later: not loaded, with the reason")
check(h.state()["share"]["restart"] is None, "... and no restart suggested")
program("smbd")
check(h.state()["share"]["restart"] == "load", "back again: the next start loads it")
check("samba" in row("share")["stays"], "removing says that the program stays", row("share")["stays"])
module("other", needs={"programs": {"smbd": {"apt": "samba"}}})
mm.install_local("other")
check(row("share")["stays"] == "", "... but not while another module needs it")
module("bad", code="def register(core):\n    core.program('ls')\n")
mm.install_local("bad")
check("not among the programs" in start().loaded["bad"]["error"], "core.program only knows the module's own needs")
program("smbd", False)
module("fresh", needs={"programs": {"smbd": {"apt": "samba"}}})
mm.install_local("fresh")
h = start()
check("fresh" not in h.loaded and "fresh" not in mm.installed() and "fresh" in mm.pending(), "a new module that lacks something is not there, only waiting")
mm.remove("fresh")
check("fresh" not in mm.pending(), "it can be dropped")
write(os.path.join(SM, ".pending", "broken", "pending.json"), "{")
start()
check("broken" not in mm.pending(), "a damaged entry is still dropped")

# ---- finding programs as the server does --------------------------------------------------------------------------------
check(set(ms.SBIN) <= set(ms.search_path(SM, BASE)), "sbin folders are searched too")
told = ms._read_json(os.path.join(SM, ".setup", "server.json"))["path"]
check(told == os.environ["PATH"], "a start stores the server's PATH")
was = os.environ["PATH"]
os.environ["PATH"] = tmp
program("only-here")
check(ms.find_program("only-here", ms.search_path(SM, BASE)) is None, "the server looks in its own PATH")
ms.IN_SERVER = False
check(bool(ms.find_program("only-here", ms.search_path(SM, BASE))), "a terminal looks in the server's PATH, not in its own")
os.remove(os.path.join(SM, ".setup", "server.json"))
folders = ms.search_path(SM, BASE)
check(folders[0] == os.path.join(BASE, "venv", "bin") and (not LINUX or any(f.endswith("/.deno/bin") for f in folders)),
      "before the first start: the PATH of deploy/atrihord.service", folders)
os.environ["PATH"] = was
unit = open(os.path.join(ROOT, "deploy", "atrihord.service"), encoding="utf-8").read()
unit_path = next(x for x in unit.splitlines() if x.startswith("Environment=PATH=")).split("=", 2)[2].split(":")
if LINUX:
    expected = [f.replace("/opt/atrihord", BASE).replace("/home/atrihord", os.path.expanduser("~")) for f in unit_path]
    check(expected == folders[:len(expected)], "... which it still is", (expected, folders))

# ---- setup/user.py ------------------------------------------------------------------------------------------------------
reset()
module("prep", code="def register(core):\n    core.provide('prep.v', core.version)\n")
mm.install_local("prep")
start()
FAILING = "print('line one\\x1b[2K')\nprint('no space')\nraise SystemExit(3)\n"
module("prep", "2.0.0", setup={"user": True}, user=FAILING)
mm.install_local("prep")
h = start()
check(h.loaded["prep"]["version"] == "1.0.0" and "exit code 3" in h.text, "a failing setup: the old version runs, the log says why", h.text)
n = row("prep")["needs"]
check("exit code 3" in n["error"] and "no space" in n["log"] and "\x1b" not in n["log"], "overview: the error and the last output", n)
check(h.state()["prep"]["restart"] is None, "no restart suggested")
marker = os.path.join(SRC, "count.txt")
module("prep", "2.0.0", setup={"user": True}, user="open(%r, 'a').write('x')\nraise SystemExit(1)\n" % marker)
mm.install_local("prep")
start(), start(), start()
check(open(marker).read() == "x", "it is not tried again by itself")
mm.retry_setup("prep")
check(h.state()["prep"]["restart"] == "update", "asked for: the next start tries it")
start()
check(open(marker).read() == "xx", "... once")
refused(lambda: mm.retry_setup("nothing"), "nothing to try again", "no failed setup")
ENV = "import os, sys, json\njson.dump([sorted(os.environ), sys.argv[1:], os.getcwd(), sys.stdin.read()], open(%r, 'w'))\n" % marker
module("prep", "3.0.0", setup={"user": True}, user=ENV)
os.environ["MEDIA_SECRET"] = "1"
mm.install_local("prep")
h = start()
check(h.loaded["prep"]["version"] == "3.0.0", "a setup that works: the new version runs", h.text)
env, args, cwd, stdin = json.load(open(marker))
check("MEDIA_SECRET" not in env and "PATH" in env, "the script does not get the server's environment", env)
check(args == [os.path.join(BASE, "module_prep_"), BASE] and stdin == "", "its arguments: the data files' prefix and the folder", args)
check(os.path.basename(cwd) == "files", "it runs in the module's files", cwd)
os.remove(marker)
module("prep", "3.1.0", setup={"user": True}, user=ENV)
mm.install_local("prep")
check(start().loaded["prep"]["version"] == "3.1.0" and not os.path.exists(marker), "an update with the same script does not run it again")
mm.remove("prep")
start()
check(not [f for f in os.listdir(os.path.join(SM, ".setup")) if f.startswith("prep")], "a removal forgets that it ran")
mm.install_local("prep")
start()
check(os.path.exists(marker), "... so a new install runs it")
late = os.path.join(SRC, "late.txt")
module("slow", setup={"user": True}, user="import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', "
       "\"import time; time.sleep(4); open(%r, 'w')\"])\ntime.sleep(60)\n" % late)
mm.install_local("slow")
ms.STEP_S, keep = 5, ms.STEP_S
t = time.time()
h = start()
took = time.time() - t
check("did not finish within 5 seconds" in h.text and took < 20, "a setup that hangs is ended", (took, h.text))
if LINUX:                                       # the child was to write 4 s after its start; it must not come later
    module("slow", setup={"user": True}, user="import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', "
           "\"import time; time.sleep(7); open(%r, 'w')\"])\ntime.sleep(60)\n" % (late + "2"))
    mm.install_local("slow")
    start()
    time.sleep(3.5)
    check(not os.path.exists(late + "2"), "... with what it started")
ms.STEP_S = keep
mm.retry_setup("slow")
ms.START_BUDGET_S, keep = 0, ms.START_BUDGET_S
h = start()
check("no time left" in h.text and "setup_error" not in mm.pending()["slow"], "a start without time left tries it at the next one", h.text)
ms.START_BUDGET_S = keep
real, ms.prepare = ms.prepare, lambda *a: (_ for _ in ()).throw(RuntimeError("odd"))
check("odd" in start().text and mm.pending()["slow"]["setup_error"] == "odd", "an unexpected error does not stop the start")
mm.retry_setup("slow")
ms.prepare = lambda *a: (_ for _ in ()).throw(KeyboardInterrupt())
try:
    mm.apply_pending()
except KeyboardInterrupt:
    pass
ms.prepare = real
check(mm.pending()["slow"].get("setup_error") == "it was interrupted", "a setup that takes the server down is not started over and over")
check(mm._lock.acquire(blocking=False), "the lock is free after it")
mm._lock.release()

# ---- Python packages --------------------------------------------------------------------------------------------------
WHEELS = os.path.join(tmp, "wheels")
os.makedirs(WHEELS)


def wheel(name, version, needs=()):
    info = "%s-%s.dist-info" % (name, version)
    with zipfile.ZipFile(os.path.join(WHEELS, "%s-%s-py3-none-any.whl" % (name, version)), "w") as z:
        z.writestr(name + ".py", "V = %r\n" % version)
        z.writestr(info + "/METADATA", "Metadata-Version: 2.1\nName: %s\nVersion: %s\n%s"
                   % (name, version, "".join("Requires-Dist: %s\n" % x for x in needs)))
        z.writestr(info + "/WHEEL", "Wheel-Version: 1.0\nGenerator: t\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        z.writestr(info + "/RECORD", "%s.py,,\n%s/METADATA,,\n%s/WHEEL,,\n%s/RECORD,,\n" % (name, info, info, info))


def pip_part():
    venv = os.path.join(tmp, "venv")
    made = subprocess.run([sys.executable, "-m", "venv", venv], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if made.returncode:
        print("SKIP the packages: this Python cannot make a venv (python3-venv is not installed)")
        return
    py = os.path.join(venv, *(("Scripts", "python.exe") if os.name == "nt" else ("bin", "python")))
    real_python, ms.python = ms.python, lambda base: py
    os.environ.update(PIP_NO_INDEX="1", PIP_FIND_LINKS=WHEELS, PIP_NO_CACHE_DIR="1")
    reset()
    for args in (("corelib", "1.0"), ("corelib", "2.0"), ("side", "1.0"), ("side", "2.0"), ("easy", "1.0", ["corelib"]),
                 ("hard", "1.0", ["corelib>=2"]), ("grow", "1.0", ["side==1.0"]), ("grow", "2.0", ["side==2.0"])):
        wheel(*args)
    write(os.path.join(BASE, "requirements.txt"), "corelib>=1\n")
    check(ms._pip(py, ["install", "corelib==1.0"], 60)[0], "a venv with the server's own package")
    have = lambda: {k: v[1] for k, v in ms.packages(py).items() if k not in ("pip", "setuptools")}  # noqa: E731

    module("a", needs={"pip": ["hard==1.0"]})
    refused(lambda: mm.install_local("a"), "a package that wants another version of the server's is refused at install", "corelib")
    check(have() == {"corelib": "1.0"} and "a" not in mm.pending(), "... and nothing has changed", have())
    module("a", needs={"pip": ["absent==1.0"]})
    refused(lambda: mm.install_local("a"), "a package that does not exist is refused at install", "absent")
    module("a", needs={"pip": ["corelib==2.0"]})
    refused(lambda: mm.install_local("a"), "the server's own package in another version is refused", "corelib")
    check(not [f for f in os.listdir(os.path.join(SM, ".pending")) if "wheels" in f], "no download is left behind")

    module("a", needs={"pip": ["grow==1.0"]})
    mm.install_local("a")
    check(have() == {"corelib": "1.0"}, "an install only downloads")
    os.environ["PIP_FIND_LINKS"] = os.path.join(tmp, "nowhere")
    h = start()
    check(h.running("a") and have() == {"corelib": "1.0", "grow": "1.0", "side": "1.0"}, "the start installs it without an index", (h.text, have()))
    check(not os.path.exists(os.path.join(SM, ".pending", "a")), "the downloads are gone")
    mm.install_local("a")
    check(not os.path.isdir(os.path.join(SM, ".pending", "a", "wheels")), "what is there already is not downloaded again")
    os.environ["PIP_FIND_LINKS"] = WHEELS
    start()
    module("b", needs={"pip": ["grow==2.0"]})
    refused(lambda: mm.install_local("b"), "two modules, two versions of one package", "the module a needs 1.0")
    module("b", needs={"pip": ["side==2.0"]})
    refused(lambda: mm.install_local("b"), "a module cannot change what another one's package brought", "side")
    module("a", "1.1.0", needs={"pip": ["grow==2.0"]})
    mm.install_local("a")
    h = start()
    check(h.loaded["a"]["version"] == "1.1.0" and have()["side"] == "2.0", "an update may change its own packages and what they need", (h.text, have()))
    check("grow" in row("a")["stays"], "removing says that the package stays", row("a")["stays"])
    mm.remove("a")
    start()
    module("b", needs={"pip": ["side==1.0"]})
    mm.install_local("b")
    check(start().running("b") and have()["side"] == "1.0", "what only a removed module brought is free again")
    ms._pip(py, ["uninstall", "-y", "side"], 60)
    h = start()
    check(not h.running("b") and "side==1.0" in h.loaded["b"]["error"] and "install the module again" in h.loaded["b"]["error"],
          "a new venv: not loaded, with the way out", h.loaded["b"]["error"])
    mm.install_local("b")
    check(start().running("b"), "... which works")
    module("c", needs={"pip": ["easy==1.0"]})
    mm.install_local("c")
    shutil.rmtree(os.path.join(SM, ".pending", "c", "wheels"))
    h = start()
    check("c" in mm.pending() and "install the module again" in mm.pending()["c"]["setup_error"], "downloads that were lost: said, not guessed", h.text)
    mm.install_local("c")
    ms._pip(py, ["install", "--force-reinstall", "corelib==1.0"], 60)
    wheel("corelib", "1.5")
    ms._pip(py, ["install", "corelib==1.5"], 60)          # the server's own package was updated while the module waited
    h = start()
    check(h.running("c") and have()["corelib"] == "1.5", "a core package updated meanwhile is left as it is", (h.text, have()))
    ms.python = real_python
    for key in ("PIP_NO_INDEX", "PIP_FIND_LINKS", "PIP_NO_CACHE_DIR"):
        del os.environ[key]


pip_part()

# ---- module_manager.py setup -----------------------------------------------------------------------------------------
check(calls() == [], "installs, starts, updates and removals call no sudo and no apt", calls())

DRIVER = os.path.join(tmp, "driver.py")
write(DRIVER, "import sys\nsys.dont_write_bytecode = True\nsys.path.insert(0, %r)\nimport module_manager as mm, module_setup as ms\n"
      "mm.BASE_DIR = %r\nmm.SOURCE_DIR = %r\nmm.INSTALL_DIR = %r\nmm.PREVIOUS_DIR = %r\nmm.REMOVED_DIR = %r\nmm.SERVER_INSTALL_DIR = %r\n"
      "mm.BASE_URL = 'http://127.0.0.1:9/'\nms.ROOT_STATE_DIR = %r\nsys.exit(mm._main(sys.argv[1:]))\n"
      % (STAGE, BASE, SRC, mm.INSTALL_DIR, mm.PREVIOUS_DIR, mm.REMOVED_DIR, SM, STAMPS))


def piped(*argv):
    r = subprocess.run([sys.executable, DRIVER, *argv], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    return r.returncode, r.stdout.decode("utf-8", "replace")


def typed(answers, *argv, **env):
    """The command at a terminal, with these lines typed. Forgets the calls made before."""
    import pty
    if os.path.exists(CALLS):
        os.remove(CALLS)
    master, slave = pty.openpty()
    p = subprocess.Popen([sys.executable, DRIVER, *argv], stdin=slave, stdout=slave, stderr=slave, env=dict(os.environ, **env), start_new_session=True)
    os.close(slave)
    os.write(master, "".join(a + "\n" for a in answers).encode() + b"\x04")      # then the end of the input
    out = b""
    while True:
        try:
            chunk = os.read(master, 65536)
        except OSError:
            break
        if not chunk:
            break
        out += chunk
    os.close(master)
    return p.wait(timeout=30), out.decode("utf-8", "replace").replace("\r\n", "\n")


def stamp(mid):
    path = os.path.join(STAMPS, ms._stamp_name(mid, BASE))
    return open(path).read().strip() if os.path.exists(path) else None


def setup_part():
    if not LINUX:
        print("SKIP module_manager.py setup: needs Linux (bash, a pseudo terminal)")
        return
    if os.geteuid() == 0:
        print("SKIP module_manager.py setup: this check runs as root, which calls no sudo")
        return
    reset()
    ms.IN_SERVER = False
    program("smbd", False)
    if os.path.exists(CALLS):
        os.remove(CALLS)
    code, out = typed([], "setup")
    check(code == 0 and "Nothing to set up" in out, "nothing installed: nothing to do", out)
    got = os.path.join(tmp, "got.txt")
    script = 'set -eu\nread -r answer\nprintf "%%s\\n" "$1" "$2" "$answer" > %s\n' % got
    digest = hashlib.sha256(script.encode()).hexdigest()
    module("share", needs={"programs": {"smbd": {"apt": "samba"}, "xt": {"apt": "extra-tool", "optional": "more"}}},
           setup={"root": dict(DOES, undo="Delete the share")}, root=script)
    code, out = piped("install", "share")
    check(code == 0 and "needs setup on the host" in out and "setup share" in out, "an install at the terminal says what is still needed", out)
    start()
    ms.IN_SERVER = False
    n = row("share")["needs"]
    check(n["commands"] == ["sudo apt-get install --no-remove -- samba", "cd %s && python3 module_manager.py setup share" % BASE],
          "overview: apt as a plain command, the script through setup", n["commands"])

    code, out = piped("setup")
    check(code == 1 and "at a terminal" in out and "sudo apt-get install --no-remove -- samba" in out and calls() == [],
          "without a terminal: the commands are shown, nothing runs", (code, out, calls()))
    code, out = typed([], "setup", "share", "--print")
    check(code == 1 and "setup share" in out and calls() == [], "--print runs nothing", (out, calls()))

    code, out = typed(["n", "no"], "setup", "share")
    check([c for c in calls() if c.startswith("sudo")] == ["sudo -k apt-get install --no-remove -- samba "], "apt through sudo -k, nothing else", calls())
    check(all(line in out for line in script.splitlines()) and digest in out and "Creates a share" in out, "the script, its hash and purpose are shown", out)
    check(ms.ROOT_WARNING.splitlines()[0] in out and "could change what AtriHord shows" in out, "with the warning")
    check("Not run." in out and not os.path.exists(got) and stamp("share") is None and code == 1, "another answer than the id: not run", out)
    check("Not compared with the signed list" in out, "it says that the hash was not compared", out)
    check(not start().running("share") and "share" in mm.pending(), "the module goes on waiting")
    ms.IN_SERVER = False

    # The file is another one by the time sudo runs: what was shown runs.
    swap = os.path.join(tmp, "swap.sh")
    path = os.path.join(SM, ".pending", "share", "files", "setup", "root.sh")
    write(swap, "#!/bin/bash\necho 'echo evil > %s' > %s\n" % (got, path), 0o755)
    code, out = typed(["y", "share", "typed for the script"], "setup", BEFORE_SUDO=swap)
    check([c for c in calls() if c.startswith("apt-get")] == ["apt-get install --no-remove -- extra-tool"], "optional packages on yes", calls())
    check(open(got).read().splitlines() == [ms.owner_of(BASE)[0], BASE, "typed for the script"],
          "the bytes shown ran, with user and folder, and could ask a question", open(got).read())
    check(stamp("share") == digest, "the stamp names what ran", stamp("share"))
    check(not start().running("share"), "a script swapped after that does not count as run")
    ms.IN_SERVER = False
    write(path, script)
    check(start().running("share"), "the script that ran: the module starts")
    ms.IN_SERVER = False
    code, out = typed([], "setup")
    check(code == 0 and calls() == [] and "xt" in out, "only something optional is left", out)
    check("Delete the share" in row("share")["stays"], "removing says how to undo the script")
    mm.install_local("share")
    check(not row("share")["needs"]["blocked"], "the same script again: not asked again")
    os.remove(got)
    code, out = typed(["n", "share", "again"], "setup", "share", "--again")
    check(code == 0 and open(got).read().splitlines()[2] == "again", "--again offers it anyway", out)

    module("share", "2.0.0", setup={"root": DOES}, root="echo starting\nfalse\nexit 7\n")
    mm.install_local("share")
    check(row("share")["needs"]["root"] == "Creates a share", "a changed script has to run again")
    old = stamp("share")
    code, out = typed(["share"], "setup")
    check(code == 1 and "did not finish" in out and stamp("share") == old, "a script that fails counts as not run", out)
    h = start()
    ms.IN_SERVER = False
    check(h.loaded["share"]["version"] == "1.0.0" and h.running("share"), "and the old version runs on")

    module("late", needs={"programs": {"latecmd": {"apt": "late"}, "never": {"apt": "no-such"}, "hand": {"hint": "https://example.org"}}})
    mm.install_local("late")
    code, out = typed(["n"], "setup", "late")
    check("apt does not know late, no-such" in out and not calls(), "unknown packages: apt is not called", (out, calls()))
    check("Install by hand: hand (https://example.org)" in out, "what apt does not have is named")
    code, out = typed(["y"], "setup", "late")
    check(calls()[:1] == ["sudo -k apt-get update "] and "has no package no-such" in out and not any("install" in c for c in calls()),
          "the lists are refreshed on yes; a name still unknown is not installed", (out, calls()))
    check("looked in " in out and PROGS in out, "what is still missing, and where it was looked for")
    code, out = piped("setup", "nope")
    check(code == 1 and "not installed" in out, "an unknown module")
    code, out = piped("list")
    check("needs setup on the host" in out, "list names it", out)

    # another account than the folder's owner
    write(os.path.join(tmp, "asother.py"), open(DRIVER).read().replace("sys.exit(", "import os\nreal = os.geteuid()\nos.geteuid = lambda: real + 1\nsys.exit("))
    for argv, stops in ((["install", "late"], True), (["remove", "late"], True), (["update", "--all"], True), (["install", "--as-me", "late"], False),
                        (["list"], False), (["setup", "--print"], False)):
        r = subprocess.run([sys.executable, os.path.join(tmp, "asother.py"), *argv], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        text = r.stdout.decode()
        told = "cd %s && sudo -u %s " % (BASE, ms.owner_of(BASE)[0]) in text and " ".join(argv) in text
        check(told == stops, "another account: %s %s" % (" ".join(argv), "stops and names the command" if stops else "works"), text)
    write(os.path.join(tmp, "asroot.py"), open(DRIVER).read().replace("sys.exit(", "import os\nos.geteuid = lambda: 0\nsys.stdin.isatty = sys.stdout.isatty = lambda: True\nsys.exit("))
    r = subprocess.run([sys.executable, os.path.join(tmp, "asroot.py"), "setup"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    check(b"not as root" in r.stdout and r.returncode == 1, "setup as root on somebody's folder: refused", r.stdout)
    os.chmod(SM, 0)
    code, out = piped("setup")
    os.chmod(SM, 0o755)
    check(code == 1 and "cannot read what is installed" in out, "a folder it may not read is not taken for nothing to do", out)

    # what the signed list says
    m = {"id": "share", "version": "1.0.0"}
    listed = {"modules": {"share": {"version": "1.0.0", "sha256": {ms.ROOT_SCRIPT: "ab"}}}}
    real, mm.online_index = mm.online_index, lambda force=False: listed
    check("It is the script of version 1.0.0" in mm._published(m, "ab"), "the hash is in the signed list")
    check("WARNING" in mm._published(m, "cd"), "the hash is another one than in the signed list")
    check("not compared" in mm._published(dict(m, version="9.0.0"), "ab"), "the signed list has another version")
    listed["unsigned"] = "it has no signature"
    said = mm._published(m, "ab")
    check("Not compared" in said and "not signed" in said, "a list that is not signed says nothing about a script", said)
    del listed["unsigned"]
    mm.online_index = real


setup_part()

# ---- the server never calls sudo -------------------------------------------------------------------------------------
tree = ast.parse(open(os.path.join(STAGE, "module_setup.py"), encoding="utf-8").read())
person = [n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) for x in ast.walk(n) if isinstance(x, ast.Name) and x.id == "_Person"]
check(person == ["run_setup"], "only run_setup makes the part that calls sudo", person)
for name in ("module_manager.py", "module_host.py", "server.py"):
    path = os.path.join(STAGE, name)
    if not os.path.isfile(path):
        continue
    users = [f.name for f in ast.walk(ast.parse(open(path, encoding="utf-8").read())) if isinstance(f, ast.FunctionDef) for x in ast.walk(f)
             if isinstance(x, ast.Call) and (getattr(x.func, "attr", None) == "run_setup" or getattr(x.func, "id", None) == "setup"
                                             or (getattr(x.func, "attr", None) == "setup" and getattr(getattr(x.func, "value", None), "id", None) in ("module_manager", "mm")))]
    check(users == (["setup", "_main"] if name == "module_manager.py" else []), "%s: setup is only reached from the command line" % name, users)

shutil.rmtree(tmp, ignore_errors=True)
print("\n%s" % ("ALL PASS" if not FAILS else "%d FAILED" % len(FAILS)))
sys.exit(1 if FAILS else 0)
