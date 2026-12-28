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
import time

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
import install_storage as st
BIG = os.path.join(TMP, "big")                      # stands in for a spinning disk of its own
os.makedirs(BIG)
DRIVES = [{"mount": "/", "free": 200e9, "kind": "ssd", "readonly": False}, {"mount": BIG, "free": 4e12, "kind": "hdd", "readonly": False}]
st.running = lambda app: False
real_drives, st.drives = st.drives, lambda *a, **k: list(DRIVES)
KEEP = ("Where the data goes", ["enter"])


def wizard(script, lacking=(), apt=True, venv=False, no_apt=False, worker=False, ask_version=False):
    term = ui.Scripted(script, cols=120, rows=50, patience=60)
    w = iw.Wizard(term, no_apt, here=HERE, worker=worker, ask_version=ask_version)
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
term, w = wizard([("is made new", ["enter"]), ("Which optional modules?", ["enter"]), KEEP, ("Nothing is changed before", QUIT)], lacking=["ffmpeg"])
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

# ------------------------------------------------------------------ which version (install_version_check.py has the rest) --
iv = iw.install_version
TAKEN = []


def offer(channel, version="", same=False, unsigned=None, error=""):
    return {"channel": channel, "version": version, "same": same, "error": error, "found": {"unsigned": unsigned} if version else None}


def takes(o, unsigned_ok=False):
    TAKEN.append((o["channel"], unsigned_ok))
    if o["version"] == "9.9.9":
        raise iv.cu.UpdateError("the line is dead")
    return not o["same"]


real_iv = iv.offers, iv.take
iv.take = takes
iv.offers = lambda: [offer("release", "1.4.0"), offer("latest", "1.5.2", same=True)]
term, w = wizard([("is made new", ["enter"]), ("Which version of AtriHord?", ["enter"])], ask_version=True)
code, said = go(w)
check("the version is asked for, the last release first; taking it ends with 97 for install.sh to start again",
      code == 97 and said == "" and TAKEN == [("release", False)] and "(*) The last release: 1.4.0" in screen(term)
      and "( ) The latest on main: 1.5.2 (it is in this folder)" in screen(term) and "What is in this folder" not in screen(term), (code, said, screen(term)))
term, w = wizard([("is made new", ["enter"]), ("Which version of AtriHord?", ["down", "enter"]), ("Which optional modules?", ["enter"]), KEEP,
                  ("Nothing is changed before", QUIT)], ask_version=True)
code, said = go(w)
check("... the one that is here already: the screens go on", code == 1 and TAKEN[-1] == ("latest", False), (code, TAKEN))
iv.offers = lambda: [offer("release", error=iv.cu.NO_RELEASE), offer("latest", "1.5.2", unsigned="no signature")]
count = len(TAKEN)
term, w = wizard([("is made new", ["enter"]), ("The last release: No release has been published yet.", ["enter"]), ("not properly signed", ["enter"]),
                  ("Which version of AtriHord?", ["enter"]), ("not properly signed", ["right", "enter"])], ask_version=True)
code, said = go(w)
check("no release: said, and main is offered; not signed: a warning first, whose first button goes back",
      code == 97 and TAKEN[count:] == [("latest", True)], (code, TAKEN[count:]))
iv.offers = lambda: [offer("release", "9.9.9"), offer("latest", error="The online repo could not be reached")]
term, w = wizard([("is made new", ["enter"]), ("could not be reached", ["enter"]), ("It was not taken: the line is dead", ["down", "enter"]),
                  ("Which optional modules?", ["enter"]), KEEP, ("Nothing is changed before", QUIT)], ask_version=True)
code, said = go(w)
check("a version that cannot be had: said, and what is in the folder can be installed instead", code == 1 and "What is in this folder" in screen(term, 1), code)
iv.offers, iv.take = real_iv

rows = {mid: i for i, mid in enumerate(ORDER)}
keys = ["home"] + ["down"] * rows["downloads"] + ([] if "downloads" not in DEFAULTS else ["space"]) + ["home"] + ["down"] * rows["sync"] + ["space"]
term, w = wizard([("is made new", ["enter"]), ("Which optional modules?", keys),
                  ("Ticked as well, because it is needed: Downloads", ["home"] + ["down"] * rows["downloads"] + ["space"]),
                  ("Unticked as well, because it needs this: Pixiv sync", ["enter"]), KEEP, ("Nothing is changed before", QUIT)])
code, said = go(w)
check("a module takes the one it needs with it, and goes with the one it needs", code == 1 and "sync" not in w.picked and "downloads" not in w.picked and len(term.seen) == 6, w.picked)

term, w = wizard([("is made new", ["enter"]), ("Which optional modules?", ["enter"]), KEEP, ("Nothing is changed before", QUIT)], no_apt=True, lacking=["ffmpeg"])
code, said = go(w)
check("--no-apt: what is missing is named, not installed, and the option is passed on",
      "ffmpeg missing, and not installed by this" in screen(term) and "As root" not in screen(term) and w.command()[-2:] == ["--no-worker", "--no-apt"], screen(term))

put(os.path.join(mm.INSTALL_DIR, "downloads", "module.json"), json.dumps(dict(SOURCES["downloads"], version="0.9.0")))
put(os.path.join(mm.INSTALL_DIR, "music", "module.json"), json.dumps(SOURCES["music"]))
term, w = wizard([("this is an update", ["enter"]), ("Which optional modules?", ["enter"]), KEEP, ("Nothing is changed before", QUIT)], venv=True)
code, said = go(w)
check("an update ticks what is installed, not the defaults again", sorted(w.picked) == ["downloads", "music"], w.picked)
check("... shows the installed version and the newer one", "0.9.0, update to %s" % SOURCES["downloads"]["version"] in screen(term, 1)
      and "installed %s" % SOURCES["music"]["version"] in screen(term, 1) and "Unticking does not remove it" in screen(term, 1), screen(term, 1))
check("... and the plan says a running server takes server code at its next restart", "safe_restart.py" in screen(term) and "venv/ is brought up to date" in screen(term), screen(term))
shutil.rmtree(mm.INSTALL_DIR)

put(os.path.join(HERE, "modules", "broken", "module.json"), "{")
term, w = wizard([("is made new", ["enter"]), ("Which optional modules?", ["home"] + ["down"] * sorted(ORDER + ["broken"]).index("broken")),
                  ("It cannot be installed", ["space", "enter"]), KEEP, ("Nothing is changed before", QUIT)])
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
term, w = wizard([("is made new", ["enter"]), ("Which optional modules?", ["enter"]), KEEP, ("Nothing is changed before", QUIT)], lacking=["ffmpeg"], apt=False)
code, said = go(w)
check("ffmpeg missing where there is no apt: a warning, and the install can go on", "[ Install ]" in screen(term) and "ffmpeg missing, and not installed by this" in screen(term), screen(term))

try:
    iw.main(["--bogus"])
    refused = ""
except SystemExit as exc:
    refused = str(exc)
check("install_wizard.py refuses an option it does not have", "started by install.sh" in refused, refused)

# ------------------------------------------------------------------ where the data goes --
MOUNTS = """/dev/sda2 / ext4 rw,relatime 0 0
proc /proc proc rw 0 0
/dev/sdb1 /mnt/big ext4 rw 0 0
/dev/mapper/vg-data /srv/lvm xfs rw 0 0
nas:/share /mnt/nas nfs4 rw 0 0
/dev/vda1 /srv/virtual ext4 rw 0 0
C:\\ /mnt/c 9p rw 0 0
/dev/sdc1 /mnt/ro\\040disk ext4 ro 0 0
"""
if os.name == "posix":
    SYS = os.path.join(TMP, "sys")


    def disk(name, spinning, parts=(), vendor="ATA"):
        put(os.path.join(SYS, "all", name, "queue", "rotational"), "%d\n" % spinning)
        put(os.path.join(SYS, "all", name, "device", "vendor"), vendor)
        os.symlink(os.path.join(SYS, "all", name), os.path.join(SYS, "class", name))
        for part in parts:
            os.makedirs(os.path.join(SYS, "all", name, part))
            os.symlink(os.path.join(SYS, "all", name, part), os.path.join(SYS, "class", part))


    os.makedirs(os.path.join(SYS, "class"))
    disk("sda", 0, ["sda2"])
    disk("sdb", 1, ["sdb1"])
    disk("sdc", 1, ["sdc1"])
    disk("vda", 1, ["vda1"])
    disk("sdq", 1, ["sdq1"], vendor="QEMU")
    for name, below in (("dm-0", ["sdb1", "sdc1"]), ("dm-1", ["sda2", "sdb1"])):
        os.makedirs(os.path.join(SYS, "all", name, "slaves"))
        for one in below:
            os.symlink(os.path.join(SYS, "class", one), os.path.join(SYS, "all", name, "slaves", one))
        os.symlink(os.path.join(SYS, "all", name), os.path.join(SYS, "class", name))
    usage = lambda point: shutil._ntuple_diskusage(10, 5, 5)
    whole = real_drives(MOUNTS + "user /mnt/user fuse.shfs rw 0 0\n", os.path.join(SYS, "class"), False, usage)
    got = {d["mount"]: d for d in whole if d["offer"]}
    check("the drives: local and network ones, not the system's own", sorted(got) == ["/", "/mnt/big", "/mnt/c", "/mnt/nas", "/mnt/ro disk", "/srv/lvm", "/srv/virtual"], sorted(got))
    check("... SSD and spinning disk from the block device", got["/"]["kind"] == "ssd" and got["/mnt/big"]["kind"] == "hdd" and got["/mnt/ro disk"]["readonly"], got)
    check("... unknown for network, Windows and virtual disks", [got[m]["kind"] for m in ("/mnt/nas", "/mnt/c", "/srv/virtual")] == ["unknown"] * 3, got)
    check("... a mapper stack is what its disks are, unknown when mixed or not found",
          [st.block_kind(n, os.path.join(SYS, "class")) for n in ("dm-0", "dm-1", "dm-9", "sdq1")] == ["hdd", "unknown", "unknown", "unknown"])
    check("... and on WSL nothing is told", {d["kind"] for d in real_drives(MOUNTS, os.path.join(SYS, "class"), True, usage)} == {"unknown"})
    check("a mounted drive of a type it does not know is not listed, but a folder on it is not called unmounted",
          "/mnt/user" not in "\n".join(st.drive_rows(whole)) and "Nothing is mounted" not in st.refuse("/app", "MEDIA_CACHE_DIR", "/mnt/user/x", {}, whole)
          and "Nothing is mounted" in st.refuse("/app", "MEDIA_CACHE_DIR", "/mnt/other/x", {}, whole))


    def dead(point):
        if point == "/mnt/nas":
            time.sleep(30)
        return usage(point)


    began = time.time()
    slow = [{d["mount"]: d for d in real_drives(MOUNTS, os.path.join(SYS, "class"), False, dead)} for _ in range(3)][-1]
    check("a network drive that does not answer is listed without its free space, and waited for once",
          slow["/mnt/nas"]["free"] is None and slow["/"]["free"] and time.time() - began < 6 and "?" in "\n".join(st.drive_rows(list(slow.values()))), time.time() - began)
    st.SILENT.clear()

    APP = os.path.join(TMP, "app")
    DATA = os.path.join(TMP, "data")
    os.makedirs(os.path.join(APP, "web_files", "downloads", "pixiv"))
    os.makedirs(DATA)
    there = st.mount_of
    better = st.recommend(APP, DRIVES)
    check("suggested only with both kinds: bulk on the spinning disk, fast on the SSD",
          better and better[0] == BIG + "/atrihord" and better[1].endswith("/atrihord-fast") and st.recommend(APP, DRIVES[:1]) is None, better)
    check("... and only folders that its own check lets through", not any(st.refuse(APP, "MEDIA_CACHE_DIR", b, {}, DRIVES) for b in better if b), better)


    def refused(key, path, everything=None, found=DRIVES[:1]):
        return st.refuse(APP, key, path, everything or {}, found)


    put(os.path.join(TMP, "afile"), "x")
    for what, said, words in (("a relative path", refused("MEDIA_CACHE_DIR", "data"), "not an absolute"),
                              ("a folder in the app folder", refused("MEDIA_CACHE_DIR", APP + "/c"), "inside the app folder"),
                              ("the app's parent", refused("MEDIA_CACHE_DIR", TMP), "The app folder is inside"),
                              ("another setting's folder", refused("MEDIA_PREVIEW_DIR", DATA + "/c/p", {"MEDIA_CACHE_DIR": DATA + "/c"}), "inside one another"),
                              ("a place where nothing is mounted", refused("library", "/mnt/nowhere/x"), "Nothing is mounted"),
                              ("a read only drive", refused("library", "/proc/x", found=[{"mount": "/proc", "kind": "ssd", "free": 1, "readonly": True}]), "read only"),
                              ("a file", refused("library", TMP + "/afile/x"), "is a file"),
                              ("an unmounted place, however it is written",
                               refused("library", st.chosen({"--library-dir": "//mnt/nowhere/x"}, [], APP)["library"]), "Nothing is mounted"),
                              ("what a line of the env file ends at elsewhere", refused("library", DATA + "/a\x0cb"), "cannot be written"),
                              ("a line separator", refused("library", DATA + "/a\u2028b"), "cannot be written"),
                              ("what the env file cannot hold", refused("library", DATA + "/a$b"), "cannot be written")):
        check("refused: %s" % what, words in said, said)
    os.symlink("/mnt/nowhere", os.path.join(TMP, "shortcut"))
    check("refused: a link to an unmounted place", "Nothing is mounted" in refused("library", TMP + "/shortcut/x"), refused("library", TMP + "/shortcut/x"))
    if os.geteuid():
        check("refused: a place only root can write, with the command", "sudo install -d" in refused("library", "/etc/atrihord"), refused("library", "/etc/atrihord"))
        check("... but no command that would take over a folder that is there", "cannot write" in refused("library", "/etc") and "sudo" not in refused("library", "/etc"),
              refused("library", "/etc"))
    check("the 3D cache may be inside the big files", refused("MEDIA_3D_CACHE", DATA + "/c/3d", {"MEDIA_CACHE_DIR": DATA + "/c"}) == "")

    put(os.path.join(APP, "atrihord.env"), "# mine\nMEDIA_PORT=9000\n#MEDIA_CACHE_DIR=/example\n")
    put(os.path.join(APP, "config.json"), '{"port": 1}')
    options = {"--bulk-dir": DATA + "/bulk", "--fast-dir": DATA + "/fast"}
    wanted = st.chosen(options, ["music"], APP)
    check("two options make each folder; 3D only with its module", wanted == {"library": DATA + "/bulk/library", "MEDIA_CACHE_DIR": DATA + "/bulk/cache",
          "MEDIA_MUSIC_ORIGINALS_DIR": DATA + "/bulk/music-originals", "MEDIA_PREVIEW_DIR": DATA + "/fast/previews", "ai_data_dir": DATA + "/fast/ai_data"}, wanted)
    changes, lines, no = st.review(APP, wanted, ["music"], [{"mount": "/", "free": 1, "kind": "hdd", "readonly": False}])
    check("a spinning disk under the fast data is a warning, not a refusal", not no and ("    on a spinning disk: it will be slow there", True) in lines, (no, lines))
    st.apply(APP, changes)
    env = open(os.path.join(APP, "atrihord.env")).read()
    check("atrihord.env keeps its lines and gets ours", env.startswith("# mine\nMEDIA_PORT=9000\n#MEDIA_CACHE_DIR=/example\n")
          and "MEDIA_CACHE_DIR=%s/bulk/cache\n" % DATA in env and "MEDIA_PREVIEW_DIR=%s/fast/previews\n" % DATA in env and "LIBRARY" not in env, env)
    conf = json.load(open(os.path.join(APP, "config.json")))
    check("config.json keeps its keys and gets the AI index's folder", conf == {"port": 1, "ai_data_dir": DATA + "/fast/ai_data"}, conf)
    check("the library is linked, the folders are made, the 3D one too",
          os.readlink(os.path.join(APP, "web_files", "downloads")) == DATA + "/bulk/library" and os.path.isdir(DATA + "/bulk/cache/3d") and os.path.isdir(DATA + "/fast/ai_data"))
    check("what is set now is what was written", st.current(APP) == wanted, st.current(APP))
    check("a second run with the same answers changes nothing", st.review(APP, wanted, ["music"], DRIVES[:1])[0] == {})
    put(DATA + "/bulk/library/a.jpg", "x")
    put(DATA + "/bulk/cache/b", "x")
    changes, lines, no = st.review(APP, {"library": DATA + "/other", "MEDIA_CACHE_DIR": DATA + "/other-cache"}, ["music"], DRIVES[:1])
    text = "\n".join(line for line, _ in lines)
    check("changed: the files stay, and the plan says how to move them",
          not no and "stay there" in text and st.move_command(DATA + "/bulk/cache", DATA + "/other-cache") in text, (no, text))
    st.apply(APP, changes)
    check("... and they did stay", os.path.exists(DATA + "/bulk/library/a.jpg") and os.path.exists(DATA + "/bulk/cache/b"))
    st.apply(APP, {"library": "default", "MEDIA_CACHE_DIR": "default", "ai_data_dir": "default"})
    check("default: the folder in the app again, the line and the key gone",
          not os.path.islink(os.path.join(APP, "web_files", "downloads")) and os.path.isdir(os.path.join(APP, "web_files", "downloads"))
          and "MEDIA_CACHE_DIR=" not in open(os.path.join(APP, "atrihord.env")).read().replace("#MEDIA_CACHE_DIR=", "")
          and json.load(open(os.path.join(APP, "config.json"))) == {"port": 1}, st.current(APP))
    put(os.path.join(APP, "web_files", "downloads", "mine.jpg"), "x")
    no = st.review(APP, {"library": DATA + "/new"}, [], DRIVES[:1])[2]
    check("a library with files in the app folder is not linked over: move them first", len(no) == 1 and "Move them first" in no[0], no)
    put(os.path.join(APP, "web_files", "downloads", ".hidden"), "x")
    moved = subprocess.run(["bash", "-c", no[0].partition("run this again:  ")[2]])
    check("... with a command that works as it is printed, hidden files too",
          moved.returncode == 0 and {".hidden", "mine.jpg"} <= set(os.listdir(DATA + "/new")), os.listdir(DATA + "/new"))
    check("... after which it is accepted", st.review(APP, {"library": DATA + "/new"}, [], DRIVES[:1])[2] == [])
    os.symlink(DATA, os.path.join(APP, "web_files", "downloads", "linked"))
    no = st.review(APP, {"library": DATA + "/new"}, [], DRIVES[:1])[2]
    check("a link among the downloads counts as a file: it is refused before anything is installed", len(no) == 1 and "Move them first" in no[0], no)
    os.remove(os.path.join(APP, "web_files", "downloads", "linked"))

    # a folder that is set and gone; thumbnails; the 3D cache; MEDIA_AI_DIR; files with secrets
    st.apply(APP, {"library": DATA + "/gone"})
    os.rmdir(DATA + "/gone")
    kept = st.review(APP, {}, [], DRIVES[:1])[1]
    changes = st.review(APP, {"library": DATA + "/gone"}, [], DRIVES[:1])[0]
    st.apply(APP, changes)
    check("a chosen folder that is gone: the plan says so, and naming it again makes it", ("    is not there: is its drive mounted?", True) in kept
          and os.path.isdir(DATA + "/gone") and os.readlink(os.path.join(APP, "web_files", "downloads")) == DATA + "/gone", (kept, changes))
    st.apply(APP, {"library": "default"})
    put(os.path.join(APP, "atrihord.env"), "")
    put(os.path.join(APP, "media_thumb_cache", "ab", "1.jpg"), "x")
    put(os.path.join(APP, "media_face_cache", "2.jpg"), "x")
    text = "\n".join(line for line, _ in st.review(APP, {"MEDIA_PREVIEW_DIR": DATA + "/pv"}, [], DRIVES[:1])[1])
    check("thumbnails and faces are moved to where the server looks for them", st.move_command(APP + "/media_thumb_cache", DATA + "/pv/thumbs") in text
          and st.move_command(APP + "/media_face_cache", DATA + "/pv/faces") in text, text)
    put(DATA + "/c1/ugoira/x", "x")
    put(DATA + "/d1/x", "x")
    put(os.path.join(APP, "atrihord.env"), "MEDIA_CACHE_DIR=%s/c1\nMEDIA_3D_CACHE=%s/d1\nMEDIA_AI_DIR=%s/oldai\nSECRET=1\n" % (DATA, DATA, DATA))
    os.chmod(os.path.join(APP, "atrihord.env"), 0o600)
    check("a MEDIA_AI_DIR set by hand is what holds now", st.current(APP)["ai_data_dir"] == DATA + "/oldai", st.current(APP))
    changes, lines, no = st.review(APP, {"MEDIA_CACHE_DIR": "default"}, ["stereo3d"], DRIVES[:1])
    check("the big files back to default: said that they are made again, no command", not no and any("makes them again" in t for t, _ in lines), (no, lines))
    st.apply(APP, st.review(APP, {"MEDIA_CACHE_DIR": DATA + "/c2", "MEDIA_3D_CACHE": "default", "ai_data_dir": DATA + "/newai"}, ["stereo3d"], DRIVES[:1])[0])
    env = open(os.path.join(APP, "atrihord.env")).read()
    check("the 3D cache back to default beside a new cache folder: its folder is there", os.path.isdir(DATA + "/c2/3d") and "MEDIA_3D_CACHE" not in env, env)
    check("... and MEDIA_AI_DIR follows the choice", "MEDIA_AI_DIR=%s/newai\n" % DATA in env and st.current(APP)["ai_data_dir"] == DATA + "/newai", env)
    check("a private atrihord.env stays private", os.stat(os.path.join(APP, "atrihord.env")).st_mode & 0o777 == 0o600 and not os.path.exists(os.path.join(APP, "atrihord.env.part")))
    modes, real_replace = [], os.replace
    os.replace = lambda a, b: (modes.append(os.stat(a).st_mode & 0o777), (_ for _ in ()).throw(OSError("stopped")))
    try:
        st.write_env(APP, {"SECRET": "2"})
    except OSError:
        pass
    os.replace = real_replace
    check("... also the new one before it is in place, and none is left behind when that fails",
          modes == [0o600] and not os.path.exists(os.path.join(APP, "atrihord.env.part")) and "SECRET=1" in open(os.path.join(APP, "atrihord.env")).read(), modes)
    os.rename(os.path.join(APP, "atrihord.env"), DATA + "/real.env")
    os.symlink(DATA + "/real.env", os.path.join(APP, "atrihord.env"))
    st.write_env(APP, {"SECRET": "3"})
    check("an atrihord.env that is a link stays one", os.path.islink(os.path.join(APP, "atrihord.env")) and "SECRET=3" in open(DATA + "/real.env").read())
    os.remove(os.path.join(APP, "atrihord.env"))
    st.running = lambda app: True
    lines = st.review(APP, {"MEDIA_PREVIEW_DIR": DATA + "/pv2"}, [], DRIVES[:1])[1]
    check("a server that runs is named in the plan, but only when something changes", any("stop it before" in t for t, _ in lines)
          and not any("stop it before" in t for t, _ in st.review(APP, {}, [], DRIVES[:1])[1]), lines)
    st.running = lambda app: False
    put(os.path.join(APP, "atrihord.env"), "MEDIA_LIBRARY_DIR=/old\n")
    st.apply(APP, {"library": DATA + "/new"})
    check("a MEDIA_LIBRARY_DIR set by hand stays the way", open(os.path.join(APP, "atrihord.env")).read() == "MEDIA_LIBRARY_DIR=%s/new\n" % DATA)
    put(os.path.join(APP, "config.json"), "{")
    try:
        st.current(APP)
        broke = False
    except ValueError:
        broke = True
    check("a config.json that cannot be read is not written over", broke)

    # -- the screens of the stage
    AWAY = os.path.join(TMP, "away")
    TYPED = list(AWAY + "/bulk")
    term, w = wizard([("is made new", ["enter"]), ("Which optional modules?", ["enter"]),
                     ("Where the data goes", ["down", "enter"]), ("Bulk data", ["ctrl-u"] + TYPED + ["enter"]), ("Fast data", ["ctrl-u", "enter"]),
                     ("Nothing is changed before", QUIT)])
    code, said = go(w)
    check("two places: it lists the drives and suggests", "spinning disk" in screen(term, 2) and "Suggested" in screen(term, 2), screen(term, 2))
    check("... the plan names the folders and the installer gets them", AWAY + "/bulk/library" in screen(term) and w.storage == {"--bulk-dir": AWAY + "/bulk"}
          and w.command()[-2:] == ["--bulk-dir", AWAY + "/bulk"], (w.storage, screen(term)))
    term, w = wizard([("is made new", ["enter"]), ("Which optional modules?", ["enter"]), ("Where the data goes", ["down", "down", "enter"]),
                      ("Downloads library", ["r", "e", "l", "enter"]), ("not an absolute", ["ctrl-c"]), ("Leave the installer?", ["l"])])
    code, said = go(w)
    check("each folder separately: what is wrong is said under the field", any("rel is not an absolute path" in "\n".join(seen[1]) for seen in term.seen), screen(term))
    term, w = wizard([("is made new", ["enter"]), ("Which optional modules?", ["enter"]), ("Nothing is changed before", QUIT)])
    w.asked_storage, w.storage = False, {"--cache-dir": DATA + "/flag"}
    code, said = go(w)
    check("folders given as options are not asked about", len(term.seen) == 3 and DATA + "/flag" in screen(term), screen(term))

# ------------------------------------------------------------------ the question about the GPU worker --
ASKED = "Install the GPU worker on this machine too?"
TO_PLAN = [("is made new", ["enter"]), ("Which optional modules?", ["enter"])]
term, w = wizard(TO_PLAN + [(ASKED, ["enter"]), KEEP, ("Nothing is changed before", QUIT)], worker=None)
code, said = go(w)
check("after the modules it asks about the worker, and says what the check found", "Found: NVIDIA GeForce" in screen(term, 2), screen(term, 2))
check("... a usable card: yes is what enter takes, and the plan names it",
      w.worker is True and "GPU worker is installed on this machine after AtriHord" in screen(term) and "ticked on its screens" in screen(term), screen(term))
FOUND[:2] = [False, "nvidia-smi is not installed, so there is no working NVIDIA driver."]
term, w = wizard(TO_PLAN + [(ASKED, ["enter"]), KEEP, ("Nothing is changed before", QUIT)], worker=None)
code, said = go(w)
check("no usable card: the reason is shown, no is what enter takes, and the plan says so",
      "nvidia-smi is not installed" in screen(term, 2) and w.worker is False and "GPU worker is not installed on this machine" in screen(term), screen(term, 2))
FOUND[:2] = [True, "Found: NVIDIA GeForce, driver 575."]
for flag in (True, False):
    term, w = wizard(TO_PLAN + [KEEP, ("Nothing is changed before", QUIT)], worker=flag)
    code, said = go(w)
    check("--%sworker answers it: not asked" % ("" if flag else "no-"), len(term.seen) == 4 and w.worker is flag, term.seen[-1][0])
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

WHOLE = [("is made new", ["enter"]), ("Which optional modules?", ["enter"]), KEEP, ("Nothing is changed before", ["enter"]), ("Go on? [y/N]", "y\r")]
free = socket.socket()
free.bind(("127.0.0.1", 0))
os.environ["MEDIA_PORT"] = str(free.getsockname()[1])          # bound, not listening: nothing answers there
term, w = wizard(WHOLE + [("Finished.", "\r"), ("AtriHord is installed", ["enter"])])
code, said = go(w)
check("a whole install: install.sh runs with the choice, and its question is answered in the pane",
      code == 0 and asked() == "--plain --modules %s --no-worker" % ",".join(DEFAULTS) and "answered: y" in screen(term, 5), (code, asked(), screen(term, 5)))
check("... its steps tick off, and what it said at the end is printed once the screens are gone",
      "ok  Installing modules" in screen(term, 5) and said.startswith("== Done\nStart a private trial") and "\x1b" not in said, said)
check("... afterwards it offers to leave, or to start a private trial that it warns about",
      "(*) Leave the installer" in screen(term, 6) and "there is no login" in screen(term, 6) and not w.start, screen(term, 5))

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
      code == 4 and "pip: no matching distribution" in said and "did not finish (exit code 4)" in said and len(term.seen) == 6, said)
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
shutil.copy(os.path.join(REPO, "install_storage.py"), BOX + "/app/install_storage.py")
put(BOX + "/app/requirements.txt", "")
put(BOX + "/app/install_wizard.py", "")
put(BOX + "/worker-check", "1")
put(BOX + "/bin/python3", """#!/bin/bash
# python3's stand-in: the full screen ends as $BOX/code says, and "-m venv" makes a venv of stubs.
case "$*" in
  "-B install_wizard.py --check-worker") echo "Found: a stand-in card."; exit "$(cat "$BOX/worker-check")" ;;
  "-B install_wizard.py --worker-plain"*) echo "WORKER [$*]"; exit "$(cat "$BOX/worker-code" 2>/dev/null || echo 0)" ;;
  "-B install_wizard.py"*) echo "WIZARD [$*]"; exit "$(cat "$BOX/code")" ;;
  "-B install_version.py"*) echo "VERSION [$*] ${ATRIHORD_VERSION_CHOSEN:-}"; exit "$(cat "$BOX/version-code" 2>/dev/null || echo 0)" ;;
  "-B install_storage.py"*) exec /usr/bin/python3 "$@" ;;
  "-m venv venv") mkdir -p venv/bin; printf '#!/bin/bash\\nexit 0\\n' > venv/bin/pip; printf '#!/bin/bash\\ncat > /dev/null\\n' > venv/bin/python; chmod +x venv/bin/pip venv/bin/python ;;
esac
""", 0o755)


def install_sh(code, *args, tty=True, answer=None, folders=("", "")):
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
        os.write(fd, (answer + "\n" + "".join(t + "\n" for t in folders)).encode())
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
rc, text = install_sh(0, "--plain", "--no-apt", "--no-worker", answer="")
check("--no-worker: not asked, not installed", rc == 0 and "Install it on this machine" not in text and "WORKER" not in text, text)
put(BOX + "/worker-code", "2")
rc, text = install_sh(0, "--plain", "--no-apt", "--worker", answer="")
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
rc, text = install_sh(0, "--plain", "--no-apt", answer="n", folders=("", ""))
check("--plain asks the two questions; enter leaves it all in the app folder",
      rc == 0 and "Bulk data" in text and "Fast data" in text and "Drives of this machine" in text and "== Folders" not in text
      and not os.path.exists(BOX + "/app/atrihord.env"), text)
rc, text = install_sh(0, "--plain", "--no-apt", answer="n", folders=("rel", BOX + "/bulk", ""))
check("... a refused folder is said and asked again; a good one is checked, then written",
      rc == 0 and "not an absolute path" in text and "== Folders" in text and "== Writing down the folders" in text
      and "MEDIA_CACHE_DIR=%s/bulk/cache" % BOX in open(BOX + "/app/atrihord.env").read() and os.path.islink(BOX + "/app/web_files/downloads"), text)
os.remove(BOX + "/app/atrihord.env")
os.remove(BOX + "/app/web_files/downloads")
rc, text = install_sh(0, "--no-apt", tty=False)
check("without a terminal and without options nothing is set", rc == 0 and "Bulk data" not in text and not os.path.exists(BOX + "/app/atrihord.env"), text)
rc, text = install_sh(0, "--no-apt", "--preview-dir", BOX + "/thumbs", tty=False)
check("... an option sets it without asking",
      rc == 0 and open(BOX + "/app/atrihord.env").read() == "MEDIA_PREVIEW_DIR=%s/thumbs\n" % BOX and os.path.isdir(BOX + "/thumbs"), text)
rc, text = install_sh(0, "--no-apt", "--cache-dir", "rel", tty=False)
check("... a refused one stops before anything is installed", rc != 0 and "refused" in text and "== Python environment" not in text, text)
rc, text = install_sh(98, "--no-apt", "--fast-dir", BOX + "/f", answer="")
check("the options reach the screens", "WIZARD [-B install_wizard.py --no-apt --fast-dir %s/f]" % BOX in text, text)

rc, text = install_sh(0, "--plain", "--no-apt", "--no-worker", answer="")
check("--plain asks for the version", rc == 0 and "VERSION [-B install_version.py ask]" in text, text)
rc, text = install_sh(0, "--modules", "none", "--no-apt")
check("--modules alone does not: it is what is in the folder", rc == 0 and "VERSION" not in text, text)
# Another version is in the folder afterwards: the installer that goes on is that one's, told the rest of the options.
put(BOX + "/version-code", "97")
real_script = open(BOX + "/app/install.sh").read()
put(BOX + "/bin/python3", open(BOX + "/bin/python3").read().replace('echo "VERSION [$*]', r"""printf '#!/bin/bash\necho "OTHER [$*] $ATRIHORD_VERSION_CHOSEN"\n' > next && mv next install.sh; echo "VERSION [$*]"""), 0o755)
for args, how, passed in ((("--channel", "release", "--unsigned", "--modules", "none", "--no-apt"), "take release --unsigned", "--modules none --no-apt"),
                          (("--channel=latest",), "take latest", ""), (("--plain", "--no-apt"), "ask", "--plain --no-apt")):
    put(BOX + "/app/install.sh", real_script)
    rc, text = install_sh(0, *args, answer="")
    check("the version is another one now (%s): its own install.sh goes on, without --channel" % how,
          rc == 0 and "VERSION [-B install_version.py %s]" % how in text and "OTHER [%s] 1" % passed in text and "== Python environment" not in text, text)
put(BOX + "/app/install.sh", real_script)
put(BOX + "/version-code", "1")
rc, text = install_sh(0, "--channel", "release", "--modules", "none", "--no-apt")
check("a version that cannot be had stops the install", rc == 1 and "nothing was installed" in text and "== Python environment" not in text, text)
put(BOX + "/app/install.sh", real_script)
rc, text = install_sh(0, "--channel", "nightly")
check("--channel takes the two there are", rc == 1 and "release or latest" in text and "VERSION" not in text, text)

helped = subprocess.run(["bash", os.path.join(REPO, "install.sh"), "--help"], stdout=subprocess.PIPE).stdout.decode()
check("--help names the full screen, --plain and the rest", "--plain" in helped and "--modules" in helped and "--no-apt" in helped and "--no-worker" in helped and "--3d-cache-dir" in helped and "--channel release" in helped and "Settings" in helped, helped)

shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS" if not FAILED else "%d FAILED: %s" % (len(FAILED), "; ".join(FAILED)))
sys.exit(bool(FAILED))
