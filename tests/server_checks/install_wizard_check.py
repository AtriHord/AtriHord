#!/usr/bin/env python3
"""The full-screen installer of the server (install.sh -> install_wizard.py).

    python3 tests/server_checks/install_wizard_check.py [server.py]      a few seconds; tests the installer next to
                                                                         that server.py, else this checkout's

The screens are drawn on the stand-in terminal (console_ui.Scripted) over a temp folder that holds this
checkout's module manifests and a stand-in install.sh, so nothing is installed and nothing here is changed. On
Linux the install runs in its pane, and the real install.sh is started in a real pty to see when it shows the full
screen and when it asks line by line (python3, pip and the screens are stand-ins there). The screens themselves
are checked in tests/vision/console_ui_check.py.
"""
import contextlib
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if len(sys.argv) > 1 and os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), "install_wizard.py")):
    REPO = os.path.dirname(os.path.abspath(sys.argv[1]))                # a staged copy, as run_all.sh passes it
sys.path.insert(0, REPO)
import install_wizard as iw                         # it finds vision/console_ui.py itself
import console_ui as ui
import module_manager as mm

FAILED = []
TMP = tempfile.mkdtemp(prefix="install_wizard_check_")
HERE = os.path.join(TMP, "atrihord")
LINUX = ui.termios is not None and bool(shutil.which("bash"))


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else "   -> %s" % (detail,)), flush=True)
    if not cond:
        FAILED.append(label)


def put(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


# The checkout's module manifests (that is all the screens read), and nothing installed.
SOURCES = mm.local_sources(os.path.join(REPO, "modules"))
for mid in SOURCES:
    shutil.copytree(os.path.join(REPO, "modules", mid), os.path.join(HERE, "modules", mid),
                    ignore=lambda folder, names: [n for n in names if n != "module.json"])
mm.INSTALL_DIR = os.path.join(TMP, "installed")
# install.sh's stand-in: says what it was asked, asks one thing, ends as told.
put(os.path.join(HERE, "install.sh"), """#!/bin/bash
echo "$*" > "$(dirname "$0")/asked"
echo; echo "== Python environment (venv/)"; echo "packages"
echo; echo "== Installing modules"
read -r -p "Go on? [y/N] " answer; echo "answered: $answer"
[ -e "$(dirname "$0")/fails" ] && { echo "pip: no matching distribution"; exit 4; }
echo; echo "== Done"; echo "Start a private trial"
""")
DEFAULTS = [mid for mid, m in SOURCES.items() if m.get("install_default")]
ORDER = list(SOURCES)


FOUND = [True, "Found: NVIDIA GeForce, driver 575.", False]      # what the worker installer's check says, stood in
iw.worker_check = lambda: tuple(FOUND)


def wizard(script, lacking=(), apt=True, venv=False, no_apt=False, worker=False):
    term = ui.Scripted(script, cols=120, rows=50, patience=60)
    w = iw.Wizard(term, no_apt, here=HERE, worker=worker)
    w.lacking, w.apt, w.venv = list(lacking), apt and not no_apt, venv
    return term, w


def go(w):
    """-> (exit code, what it printed once the screens were gone)."""
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        code = w.go()
    return code, said.getvalue()


def screen(term, n=-1):
    return "\n".join(term.seen[n][1])


def asked():
    try:
        with open(os.path.join(HERE, "asked"), encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return None


QUIT = ["right", "right", "enter"]                  # the plan's third button
check("this checkout has modules to offer, some ticked by default", len(SOURCES) >= 10 and DEFAULTS and "sync" in SOURCES and "downloads" in SOURCES, DEFAULTS)

# ------------------------------------------------------------------ the screens --
term, w = wizard([("is made new", ["enter"]), ("Which optional modules?", ["enter"]), ("Nothing is changed before", QUIT)], lacking=["ffmpeg"])
code, said = go(w)
plan = screen(term)
check("leaving at the plan: nothing ran, and it says so", code == 1 and said.strip() == "Nothing was changed." and asked() is None, said)
check("the first screen says what is on the machine and what is missing",
      "Folder    " in screen(term, 0) and os.path.basename(TMP) in screen(term, 0) and "Missing   ffmpeg: the installer adds them with apt" in screen(term, 0)
      and "Python    %d.%d" % sys.version_info[:2] in screen(term, 0), screen(term, 0))
check("a first install ticks the modules that are meant for everybody",
      all(("[x] %s" % SOURCES[mid]["name"] in screen(term, 1)) == (mid in DEFAULTS) for mid in SOURCES), screen(term, 1))
check("... and says of each what it is and what it brings", SOURCES[ORDER[0]]["description"][:40] in screen(term, 1) and "Carries server code" in screen(term, 1), screen(term, 1))
check("the plan: packages with the root command, the modules with their versions, those with server code",
      "As root    sudo apt-get install -y ffmpeg" in plan and "%s %s" % (SOURCES["downloads"]["name"], SOURCES["downloads"]["version"]) in plan
      and "with server code, which runs as this account" in plan and "sudo asks for your password on the next screen" in plan, plan)
check("... and what works on the GPU worker", "work on the GPU worker (features:" in plan and "vision/install.sh" in plan, plan)
check("the choice becomes install.sh's own option", w.command() == ["bash", os.path.join(HERE, "install.sh"), "--plain", "--modules", ",".join(DEFAULTS), "--no-worker"], w.command())

rows = {mid: i for i, mid in enumerate(ORDER)}
keys = ["home"] + ["down"] * rows["downloads"] + ([] if "downloads" not in DEFAULTS else ["space"]) + ["home"] + ["down"] * rows["sync"] + ["space"]
term, w = wizard([("is made new", ["enter"]), ("Which optional modules?", keys),
                  ("Ticked as well, because it is needed: Downloads", ["home"] + ["down"] * rows["downloads"] + ["space"]),
                  ("Unticked as well, because it needs this: Pixiv sync", ["enter"]), ("Nothing is changed before", QUIT)])
code, said = go(w)
check("a module takes the one it needs with it, and goes with the one it needs", code == 1 and "sync" not in w.picked and "downloads" not in w.picked and len(term.seen) == 5, w.picked)

term, w = wizard([("is made new", ["enter"]), ("Which optional modules?", ["enter"]), ("Nothing is changed before", QUIT)], no_apt=True, lacking=["ffmpeg"])
code, said = go(w)
check("--no-apt: what is missing is named, not installed, and the option is passed on",
      "ffmpeg missing, and not installed by this" in screen(term) and "As root" not in screen(term) and w.command()[-2:] == ["--no-worker", "--no-apt"], screen(term))

put(os.path.join(mm.INSTALL_DIR, "downloads", "module.json"), json.dumps(dict(SOURCES["downloads"], version="0.9.0")))
put(os.path.join(mm.INSTALL_DIR, "music", "module.json"), json.dumps(SOURCES["music"]))
term, w = wizard([("this is an update", ["enter"]), ("Which optional modules?", ["enter"]), ("Nothing is changed before", QUIT)], venv=True)
code, said = go(w)
check("an update ticks what is installed, not the defaults again", sorted(w.picked) == ["downloads", "music"], w.picked)
check("... shows the installed version and the newer one", "0.9.0, update to %s" % SOURCES["downloads"]["version"] in screen(term, 1)
      and "installed %s" % SOURCES["music"]["version"] in screen(term, 1) and "Unticking does not remove it" in screen(term, 1), screen(term, 1))
check("... and the plan says a running server takes server code at its next restart", "safe_restart.py" in screen(term) and "venv/ is brought up to date" in screen(term), screen(term))
shutil.rmtree(mm.INSTALL_DIR)

put(os.path.join(HERE, "modules", "broken", "module.json"), "{")
term, w = wizard([("is made new", ["enter"]), ("Which optional modules?", ["home"] + ["down"] * sorted(ORDER + ["broken"]).index("broken")),
                  ("It cannot be installed", ["space", "enter"]), ("Nothing is changed before", QUIT)])
code, said = go(w)
check("a module whose manifest is broken is shown, and cannot be ticked", "broken" not in w.picked and "[-] broken" in screen(term, 2), screen(term, 2))
shutil.rmtree(os.path.join(HERE, "modules", "broken"))

term, w = wizard([("too old", ["enter"])])
w.python_ok = False
code, said = go(w)
check("a Python too old for AtriHord: said on the first screen, and there is only the way out",
      code == 1 and "[ Continue ]" not in screen(term) and "cannot be installed here" in screen(term), screen(term))
term, w = wizard([("cannot be installed here", ["enter"])], lacking=["python3-venv"], apt=False)
code, said = go(w)
check("no venv module and nothing to install it with: the same", code == 1 and "[ Continue ]" not in screen(term), screen(term))
term, w = wizard([("is made new", ["enter"]), ("Which optional modules?", ["enter"]), ("Nothing is changed before", QUIT)], lacking=["ffmpeg"], apt=False)
code, said = go(w)
check("ffmpeg missing where there is no apt: a warning, and the install can go on", "[ Install ]" in screen(term) and "ffmpeg missing, and not installed by this" in screen(term), screen(term))

try:
    iw.main(["--bogus"])
    refused = ""
except SystemExit as exc:
    refused = str(exc)
check("install_wizard.py refuses an option it does not have", "started by install.sh" in refused, refused)

# ------------------------------------------------------------------ the question about the GPU worker --
ASKED = "Install the GPU worker on this machine too?"
TO_PLAN = [("is made new", ["enter"]), ("Which optional modules?", ["enter"])]
term, w = wizard(TO_PLAN + [(ASKED, ["enter"]), ("Nothing is changed before", QUIT)], worker=None)
code, said = go(w)
check("after the modules it asks about the worker, and says what the check found", "Found: NVIDIA GeForce" in screen(term, 2), screen(term, 2))
check("... a usable card: yes is what enter takes, and the plan names it",
      w.worker is True and "GPU worker is installed on this machine after AtriHord" in screen(term) and "ticked on its screens" in screen(term), screen(term))
FOUND[:2] = [False, "nvidia-smi is not installed, so there is no working NVIDIA driver."]
term, w = wizard(TO_PLAN + [(ASKED, ["enter"]), ("Nothing is changed before", QUIT)], worker=None)
code, said = go(w)
check("no usable card: the reason is shown, no is what enter takes, and the plan says so",
      "nvidia-smi is not installed" in screen(term, 2) and w.worker is False and "GPU worker is not installed on this machine" in screen(term), screen(term, 2))
FOUND[:2] = [True, "Found: NVIDIA GeForce, driver 575."]
for flag in (True, False):
    term, w = wizard(TO_PLAN + [("Nothing is changed before", QUIT)], worker=flag)
    code, said = go(w)
    check("--%sworker answers it: not asked" % ("" if flag else "no-"), len(term.seen) == 3 and w.worker is flag, term.seen[-1][0])
check("what the server's installer knows: a new worker listens on 127.0.0.1, one that is there keeps its address",
      iw.worker_arguments(False, True) == ["--listen", "127.0.0.1"] and iw.worker_arguments(True, False) == ["--no-apt"])
w.sources = {"a": {"worker": ["tags"], "worker_extra": ["ultrasharp"]}, "b": {}}
w.picked = ["a", "b"]
check("the chosen modules' features are what is ticked for it", w.features_wanted() == ["tags", "ultrasharp"], w.features_wanted())

if not LINUX:
    print("SKIP the install in its pane, and install.sh in a terminal: they need Linux (WSL will do)")
    shutil.rmtree(TMP, ignore_errors=True)
    print("ALL PASS (without the Linux part)" if not FAILED else "%d FAILED: %s" % (len(FAILED), "; ".join(FAILED)))
    sys.exit(bool(FAILED))

# ------------------------------------------------------------------ the install in its pane (Linux) --
check("without a terminal there is no full screen: exit code 98, for install.sh to ask line by line",
      subprocess.run([sys.executable, "-B", os.path.join(REPO, "install_wizard.py")], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                     stderr=subprocess.STDOUT).returncode == ui.NO_CONSOLE == 98)

WHOLE = [("is made new", ["enter"]), ("Which optional modules?", ["enter"]), ("Nothing is changed before", ["enter"]), ("Go on? [y/N]", "y\r")]
free = socket.socket()
free.bind(("127.0.0.1", 0))
os.environ["MEDIA_PORT"] = str(free.getsockname()[1])          # bound, not listening: nothing answers there
term, w = wizard(WHOLE + [("Finished.", "\r"), ("AtriHord is installed", ["enter"])])
code, said = go(w)
check("a whole install: install.sh runs with the choice, and its question is answered in the pane",
      code == 0 and asked() == "--plain --modules %s --no-worker" % ",".join(DEFAULTS) and "answered: y" in screen(term, 4), (code, asked(), screen(term, 4)))
check("... its steps tick off, and what it said at the end is printed once the screens are gone",
      "ok  Installing modules" in screen(term, 4) and said.startswith("== Done\nStart a private trial") and "\x1b" not in said, said)
check("... afterwards it offers to leave, or to start a private trial that it warns about",
      "(*) Leave the installer" in screen(term, 5) and "there is no login" in screen(term, 5) and not w.start, screen(term, 5))

started = []
real_execve, real_chdir = os.execve, os.chdir
os.execve = lambda path, argv, env: started.append((path, argv, env.get("MEDIA_SINGLE_USER")))
os.chdir = lambda path: started.append(path)
try:
    term, w = wizard(WHOLE + [("Finished.", "\r"), ("AtriHord is installed", ["down", "enter"])])
    code, said = go(w)
finally:
    os.execve, os.chdir = real_execve, real_chdir
VENV_PY = os.path.join(HERE, "venv", "bin", "python")
check("the private trial starts the server of this folder, for this machine only",
      started == [HERE, (VENV_PY, [VENV_PY, "server.py"], "me")] and "without a login" in said, started)
# For real: a venv, and a server.py that only writes down which Python it runs on. A venv's python that is started
# under the bare name "python" does not know it is one, and finds none of the packages.
put(os.path.join(HERE, "server.py"), "import os, sys\nopen('started', 'w').write(sys.prefix + '\\n' + os.environ.get('MEDIA_SINGLE_USER', '') + '\\n' + os.getcwd())\n")
made = subprocess.run([sys.executable, "-m", "venv", "--without-pip", os.path.join(HERE, "venv")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
if made.returncode == 0:
    subprocess.run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0, %r); import install_wizard as iw; iw.start_trial(%r)" % (REPO, HERE)],
                   cwd=TMP, timeout=60)
    try:
        with open(os.path.join(HERE, "started"), encoding="utf-8") as fh:
            ran = fh.read().split("\n")
    except OSError:
        ran = []
    check("... on venv's Python, which finds venv's packages, in this folder", ran == [os.path.join(HERE, "venv"), "me", HERE], ran)
    shutil.rmtree(os.path.join(HERE, "venv"))
else:
    print("SKIP the trial on a real venv: this Python cannot make one (%s)" % made.stdout.decode(errors="replace").strip().splitlines()[-1:])
os.remove(os.path.join(HERE, "server.py"))

free.listen(1)
term, w = wizard(WHOLE + [("Finished.", "\r"), ("Something already answers on port", ["enter"])])
code, said = go(w)
check("where a server already answers, no second one is offered: it says how that one takes the modules",
      code == 0 and "safe_restart.py" in screen(term) and "(*)" not in screen(term), screen(term))
free.close()
os.environ.pop("MEDIA_PORT")

put(os.path.join(HERE, "fails"), "")
term, w = wizard(WHOLE + [("exit code 4", "\r")])
code, said = go(w)
check("an install that fails: its exit code, its last lines, and nothing is offered after it",
      code == 4 and "pip: no matching distribution" in said and "did not finish (exit code 4)" in said and len(term.seen) == 5, said)
os.remove(os.path.join(HERE, "fails"))

# -- the hand-over: the worker's screens are stood in, its wizard is what gets the arguments
import worker_wizard
import installer
HANDED = []
ENDS = [0, 0]                                       # (the code its go() gives, the code it holds: None when left)


class FakeWorker:
    def __init__(self, ins, args, term, wanted=()):
        HANDED.append((args.listen, args.no_apt, list(wanted)))
        self.say, self.code = print, ENDS[1]

    def go(self):
        self.say("Address  http://127.0.0.1:8410" if ENDS[1] == 0 else "Nothing was changed.")
        return ENDS[0]


real_worker, worker_wizard.Wizard = worker_wizard.Wizard, FakeWorker
for ends, state, words in (((0, 0), "installed", "installed on this machine"), ((1, None), "left", "not installed: you left its screens"),
                           ((3, 3), "partly", "a feature failed its test"), ((2, 2), "failed", "its installer did not finish")):
    ENDS[:] = ends
    del HANDED[:]
    term, w = wizard(WHOLE[:2] + [(ASKED, ["enter"])] + WHOLE[2:] + [("Finished.", "\r"), ("AtriHord is installed", ["enter"])], worker=None)
    code, said = go(w)
    check("worker %s: handed over with 127.0.0.1, and the end says which of the two is installed" % state,
          code == 0 and w.worker_state == state and HANDED == [("127.0.0.1", False, w.features_wanted())]
          and "AtriHord: installed." in screen(term) and words in screen(term) and "AtriHord: installed. GPU worker:" in said, (w.worker_state, HANDED, screen(term), said))
    if state == "installed":
        check("... and what the worker's installer said is printed at the end", "Address  http://127.0.0.1:8410" in said, said)

del HANDED[:]
term, w = wizard(WHOLE + [("Finished.", "\r"), ("AtriHord is installed", ["enter"])])
code, said = go(w)
check("answered no: no worker step", code == 0 and not HANDED and "GPU worker" not in said, said)
put(os.path.join(HERE, "fails"), "")
del HANDED[:]
term, w = wizard(WHOLE + [("exit code 4", "\r")], worker=True)
code, said = go(w)
check("a server install that fails offers no worker step", code == 4 and not HANDED and "GPU worker:" not in said, said)
os.remove(os.path.join(HERE, "fails"))
worker_wizard.Wizard = real_worker

# ------------------------------------------------------------------ install.sh at a terminal (Linux) --
import pty
import select
import time

BOX = os.path.join(TMP, "box")
os.makedirs(BOX + "/app")
shutil.copy(os.path.join(REPO, "install.sh"), BOX + "/app/install.sh")
put(BOX + "/app/requirements.txt", "")
put(BOX + "/app/install_wizard.py", "")
put(BOX + "/worker-check", "1")
put(BOX + "/bin/python3", """#!/bin/bash
# python3's stand-in: the full screen ends as $BOX/code says, and "-m venv" makes a venv of stubs.
case "$*" in
  "-B install_wizard.py --check-worker") echo "Found: a stand-in card."; exit "$(cat "$BOX/worker-check")" ;;
  "-B install_wizard.py --worker-plain"*) echo "WORKER [$*]"; exit "$(cat "$BOX/worker-code" 2>/dev/null || echo 0)" ;;
  "-B install_wizard.py"*) echo "WIZARD [$*]"; exit "$(cat "$BOX/code")" ;;
  "-m venv venv") mkdir -p venv/bin; printf '#!/bin/bash\\nexit 0\\n' > venv/bin/pip; printf '#!/bin/bash\\ncat > /dev/null\\n' > venv/bin/python; chmod +x venv/bin/pip venv/bin/python ;;
esac
""", 0o755)


def install_sh(code, *args, tty=True, answer=None):
    """The real install.sh over the stand-ins. -> (exit code, what it wrote)."""
    put(BOX + "/code", str(code))
    shutil.rmtree(BOX + "/app/venv", ignore_errors=True)
    env = {"PATH": BOX + "/bin:/usr/bin:/bin", "BOX": BOX, "TERM": "xterm-256color", "HOME": BOX}
    cmd = ["bash", BOX + "/app/install.sh"] + list(args)
    if not tty:
        r = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        return r.returncode, r.stdout.decode()
    pid, fd = pty.fork()
    if not pid:
        os.execve("/bin/bash", cmd, env)
    text, until = "", time.time() + 60
    if answer is not None:                          # typed ahead: the terminal keeps it for the question
        os.write(fd, (answer + "\n").encode())
    while time.time() < until:
        if select.select([fd], [], [], 0.2)[0]:
            try:
                got = os.read(fd, 65536)
            except OSError:
                break
            if not got:
                break
            text += got.decode("utf-8", "replace")
    else:
        os.kill(pid, 9)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), text.replace("\r\n", "\n")


rc, text = install_sh(0)
check("install.sh at a terminal starts the full screen, and is done when that is", rc == 0 and "WIZARD [-B install_wizard.py]" in text and "== Python environment" not in text, text)
rc, text = install_sh(7)
check("... with its exit code", rc == 7 and "== Python environment" not in text, text)
rc, text = install_sh(98, "--no-apt", answer="")
check("... where no full screen can be drawn (98) it goes on as it always did, and --no-apt reaches the screens too",
      rc == 0 and "WIZARD [-B install_wizard.py --no-apt]" in text and "== Python environment" in text and text.rstrip().endswith("see README.md."), text)
rc, text = install_sh(0, "--plain", "--no-apt", answer="")
check("--plain asks line by line, the worker too, with the check's word; its no is the default without a card",
      rc == 0 and "WIZARD" not in text and "== Done" in text and "Found: a stand-in card." in text and "[y/N]" in text and "WORKER" not in text, text)
put(BOX + "/worker-check", "0")
rc, text = install_sh(0, "--plain", "--no-apt", answer="")
check("... with a card enter means yes, and the worker follows the server",
      rc == 0 and "[Y/n]" in text and "WORKER [-B install_wizard.py --worker-plain --no-apt]" in text
      and text.index("== Done") < text.index("WORKER") and "GPU worker: installed on this machine." in text, text)
put(BOX + "/worker-check", "1")
rc, text = install_sh(0, "--plain", "--no-apt", answer="y")
check("... y installs it all the same", rc == 0 and "WORKER" in text, text)
rc, text = install_sh(0, "--plain", "--no-apt", "--no-worker")
check("--no-worker: not asked, not installed", rc == 0 and "Install it on this machine" not in text and "WORKER" not in text, text)
put(BOX + "/worker-code", "2")
rc, text = install_sh(0, "--plain", "--no-apt", "--worker")
check("--worker: not asked; a worker that fails leaves AtriHord installed and says so",
      rc == 2 and "Install it on this machine" not in text and "AtriHord: installed. GPU worker: not installed (exit code 2)" in text, text)
os.remove(BOX + "/worker-code")
rc, text = install_sh(0, "--modules", "none", "--no-apt")
check("--modules has said it all: no screens", rc == 0 and "WIZARD" not in text and "== Done" in text, text)
rc, text = install_sh(0, "--no-apt", tty=False)
check("without a terminal there are no screens, and no worker", rc == 0 and "WIZARD" not in text and "== Done" in text and "WORKER" not in text, text)
rc, text = install_sh(0, "--no-apt", "--worker", tty=False)
check("... unless --worker says so", rc == 0 and "WORKER" in text, text)
rc, text = install_sh(98, "--no-apt", "--worker")
check("--worker reaches the screens", "WIZARD [-B install_wizard.py --no-apt --worker]" in text, text)
helped = subprocess.run(["bash", os.path.join(REPO, "install.sh"), "--help"], stdout=subprocess.PIPE).stdout.decode()
check("--help names the full screen, --plain and the rest", "--plain" in helped and "--modules" in helped and "--no-apt" in helped and "--no-worker" in helped and "Settings" in helped, helped)

shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS" if not FAILED else "%d FAILED: %s" % (len(FAILED), "; ".join(FAILED)))
sys.exit(bool(FAILED))
