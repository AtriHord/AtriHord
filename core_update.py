"""Updates of AtriHord itself (Settings -> Update, or this file on the command line).

    python3 core_update.py status            what runs, what waits, how the last update went
    python3 core_update.py check             look for a newer version now
    python3 core_update.py fetch             fetch and verify it; the next start of the server puts it in place
    python3 core_update.py back              put the previous version back at the next start
    python3 core_update.py discard           forget what waits for the next start
    python3 core_update.py setup             install the system packages an update waits for (asks, and uses sudo)

What may be installed is named by one list, core.json in the root of the repo (tools/publish_core.py writes it): the
version, the commit it was made from, and size and hash of every file. It is signed with the key that signs the
modules (module_manager.PUBKEY_HEX). From a list that is not signed nothing is installed without a person's yes.

There are two channels, the same kind of list on two branches: "release" (the default) is what the maintainer released
(tools/release.py --promote), "latest" is main, a new version with every push. An admin picks one in Settings; it is
"core_update.channel" in config.json, and --channel asks another one just this time.

An update has two halves:
- fetch(), while the server runs: everything is downloaded and verified into core_update_files/ and nothing else
  changes. A folder without git downloads the files that differ from the commit the list names. A git checkout
  fetches, and takes the commit only when it holds exactly the files of the list and is a fast-forward.
- at_start(), the first thing server.py does: what is replaced is kept, the new files are put in place, and the process
  starts again as the new version. The server calls confirm() once it is up. A start that finds an update in place
  that was never confirmed puts the old version back. So does anything that fails on the way.
Both starts are systemd's. A server that systemd does not run (a private trial) starts itself again for an update,
and _watch() is the one that starts it once more when the new version does not come up.

This never runs sudo while the server runs it. An update that needs a system package this computer lacks waits, and
status() names the command for a person to type; `core_update.py setup` runs it for a person at a terminal.

Standard library only, and at the top nothing of AtriHord either: at_start() has to work in a folder where an update
was cut off half-way. The other modules are imported where they are used.
"""
import argparse
import atexit
import concurrent.futures
import contextlib
import fnmatch
import hashlib
import http.client
import json
import os
import re
import select
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE_DIR, "core_update_state.json")
FILES_DIR = os.path.join(BASE_DIR, "core_update_files")   # <id>/new, <id>/old and <id>/wheels of one update each

LIST_NAME = "core.json"
SIG_NAME = LIST_NAME + ".sig"
SYSTEM_FILE = "system_packages.txt"
REPO = os.environ.get("MEDIA_MODULES_REPO", "AtriHord/AtriHord").strip()
BRANCH = os.environ.get("MEDIA_MODULES_BRANCH", "main").strip()
RELEASE_BRANCH = os.environ.get("MEDIA_RELEASE_BRANCH", "").strip() or "release"
CHANNELS = {"release": RELEASE_BRANCH, "latest": BRANCH}       # the first is the default
NO_RELEASE = "No release has been published yet"
# <BASE_URL><branch or commit>/<path>. A mirror can stand in: the signature is what is trusted, not the host.
BASE_URL = os.environ.get("MEDIA_CORE_URL", "").strip() or "https://raw.githubusercontent.com/%s/" % REPO

VERSION_RE = re.compile(r"\d+\.\d+\.\d+")
PATH_RE = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_.-]*(/[A-Za-z0-9_.][A-Za-z0-9_.-]*)*")
MAX_LIST_BYTES = 2 * 1024 * 1024
MAX_FILES = 5000
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
CHECK_TTL = 600                       # seconds an answer from the repo is reused, as for the module list
PIP_FETCH_S = 900
PIP_INSTALL_S = 120                   # at a start: safe_restart.py gives up on one after 180 s
STARTED = "ATRIHORD_CORE_UPDATE"      # in the environment of the start that follows an update: the update's id

# Never written by an update, whatever a list names: other people's folders, secrets, and what the server writes
# (.gitignore has the same names; core_update_check.py compares them).
FORBIDDEN_DIRS = (".git", ".claude", "venv", "venv_wsl", ".venv", "server_modules", "web_files/downloads",
                  "web_files/js/modules", "core_update_files", "ai_data", "pixivutil2", "private_notes", "stage",
                  "scratchpad", "watch_skip_fp", "watch_cache", "music_cover_cache", "cover_work", "cache",
                  "media_thumb_cache", "media_face_cache", "media_ugoira_cache", "media_mka_cache", "media_tracks_cache",
                  "media_upscale_cache", "video_trim_cache", "web_files/atrihord-upscale-cache",
                  "web_files/app/spatial-bridge", "web_files/app/spatial-bridge-cache",
                  "module_replica_files")
FORBIDDEN_NAMES = (
    "users.json", "auth.txt", "cookies_*.txt", "config.json", "*_config.json", "*.env", "security_private.md",
    "tasks.json", "tool_success.json", "tool_updates.json", "download_volume.json", "restart_status.json",
    "restart_request.json", "video_trim.json*", "pixiv_follow_sync.*", "pixiv_tag_sync.*", "pixiv_tag_priority.json",
    "pipeline_usage.json", "youtube_download_events.json", "recent_media*.json", "media_dimensions.json", "shares.json",
    "roots.json", "watch_*.json", "music_*.json", "music_*.sqlite*", "song_*.json", "video_offsets.json", "genre_categories.json",
    "module_*_*.json", "core_update_state.json*", "*.sqlite", "*.sqlite-*", "*.sqlite3", "*.sqlite3-*", "*.lock",
    "*.log", "*.tmp", "*.part", "*.pyc", "*.bak", "*.bak_*", "*.bak-*", "*.pre-*", "*.orig")

# What a person reads before installing from a list that is not signed. The owner's wording (module_manager.py has the
# same for modules); Settings -> Update shows it from status().
UNSIGNED_WARNING = ("The upstream Github repository's file list is currently not properly signed. "
                    "The identity of the uploader is not verified. Proceed at your own risk.")


NET_ERRORS = (OSError, ValueError, http.client.HTTPException)      # no network, an HTTP error, a broken answer


class UpdateError(Exception):
    """Something a person can read; nothing was changed unless it says so."""


class Unsigned(UpdateError):
    def __init__(self, why):
        super().__init__("The file list is not properly signed: %s." % why)
        self.why = why


class Changed(UpdateError):
    """The repo offers another version than the one the person agreed to."""


def log(text, kind="Info"):
    print("[%s] core update: %s" % (kind, text), flush=True)


# ---- state ------------------------------------------------------------------------------------------------------
# {"waiting": what the next start does, "placed": in place and not confirmed (or cut off half-way),
#  "previous": what "back" returns to, "last": how the last one went}
_lock = threading.RLock()


@contextlib.contextmanager
def _file_lock(name, wait=True):
    """One process at a time (the server and somebody at a terminal). Where there is no flock, one thread at a time."""
    try:
        import fcntl
    except ImportError:
        yield
        return
    os.makedirs(FILES_DIR, exist_ok=True)
    with open(os.path.join(FILES_DIR, name + ".lock"), "a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            raise UpdateError("an update is being fetched already")
        yield


def _load():
    try:
        with open(STATE_FILE, encoding="utf-8") as fh:
            st = json.load(fh)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        log("%s cannot be read (%s)" % (STATE_FILE, e), "Warning")
        return {}
    return st if isinstance(st, dict) else {}


def _save(st):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, STATE_FILE)


@contextlib.contextmanager
def _state():
    """Read, change, write; what no entry names any more is deleted from FILES_DIR afterwards."""
    with _lock, _file_lock("state"):
        st = _load()
        yield st
        _save(st)
        _tidy(st)


def _tidy(st):
    keep = {(st.get(k) or {}).get("id") for k in ("waiting", "placed", "previous")}
    try:
        for entry in os.scandir(FILES_DIR):
            if entry.is_dir(follow_symlinks=False) and entry.name not in keep:
                # A fetch that runs (maybe in another process) fills one of these: only one left behind goes.
                if not entry.name.startswith("fetch-") or time.time() - entry.stat().st_mtime > 86400:
                    shutil.rmtree(entry.path, ignore_errors=True)
        previous = (st.get("previous") or {}).get("id")
        if previous and not st.get("placed"):
            shutil.rmtree(os.path.join(FILES_DIR, previous, "new"), ignore_errors=True)
    except OSError:
        pass


def _folder(uid, part):
    return os.path.join(FILES_DIR, uid, part)


def _new_id():
    return "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), os.urandom(3).hex())


# ---- the folder -------------------------------------------------------------------------------------------------
def disk_version():
    try:
        with open(os.path.join(BASE_DIR, "VERSION"), encoding="utf-8") as fh:
            v = fh.readline().strip()
    except (OSError, UnicodeDecodeError):
        return ""
    return v if VERSION_RE.fullmatch(v) else ""


def version_tuple(v):
    return tuple(int(x) for x in v.split(".")) if VERSION_RE.fullmatch(v or "") else (0, 0, 0)


def stored_channel():
    """The channel an admin chose (config.json), else "release"."""
    try:
        with open(os.path.join(BASE_DIR, "config.json"), encoding="utf-8") as fh:
            channel = json.load(fh)["core_update"]["channel"]
    except (OSError, ValueError, KeyError, TypeError):
        return "release"
    return channel if isinstance(channel, str) and channel in CHANNELS else "release"


def is_git():
    return os.path.exists(os.path.join(BASE_DIR, ".git"))


def path_fault(path):
    """Why an update may not write this path, or None."""
    if not isinstance(path, str) or len(path) > 240 or not PATH_RE.fullmatch(path):
        return "is not a plain path inside the folder"
    parts = path.split("/")
    if any(set(p) == {"."} for p in parts):
        return "leaves the folder"
    low = path.lower()                       # a folder on a Windows drive (WSL) does not tell A from a
    if any(low == d or low.startswith(d + "/") for d in FORBIDDEN_DIRS) or ".git" in low.split("/"):
        return "is in a folder that updates do not touch"
    if any(fnmatch.fnmatchcase(low.rsplit("/", 1)[-1], n) for n in FORBIDDEN_NAMES):
        return "is a file of this server, not of AtriHord"
    return None


def _target(path):
    return os.path.join(BASE_DIR, *path.split("/"))


def _check_target(path):
    """No link on the way: an update writes in this folder and nowhere else."""
    at = BASE_DIR
    parts = path.split("/")
    for i, part in enumerate(parts):
        at = os.path.join(at, part)
        if os.path.islink(at):
            raise UpdateError("%s is a link on this computer; an update does not write through it" % "/".join(parts[:i + 1]))
        if i < len(parts) - 1 and os.path.exists(at) and not os.path.isdir(at):
            raise UpdateError("%s is a file here, and a folder in the new version" % "/".join(parts[:i + 1]))
    if os.path.isdir(at):
        raise UpdateError("%s is a folder here, and a file in the new version" % path)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _read(path):
    with open(path, "rb") as fh:
        return fh.read()


# The list names the bytes git stores and GitHub hands out, and an update writes those. A checkout or a git archive
# gives these files other line ends (.gitattributes, eol=crlf), so the same file can be here in two forms: whoever
# compares a file with a hash passes it as `wanted`, or a file nobody touched counts as changed by hand.
CRLF_SUFFIXES = (".ps1", ".bat")


def _disk_sha(path, wanted=None):
    """The hash of a file here, None when there is none; `wanted` when it is that file but for git's line ends."""
    try:
        data = _read(_target(path))
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError, PermissionError):
        return None
    sha = _sha(data)
    if wanted and sha != wanted and path.endswith(CRLF_SUFFIXES) and _sha(data.replace(b"\r\n", b"\n")) == wanted:
        return wanted
    return sha


# ---- the list ---------------------------------------------------------------------------------------------------
def parse_list(raw):
    """The list, every field checked. Raises UpdateError."""
    try:
        d = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise UpdateError("the file list is not JSON")
    if not isinstance(d, dict) or d.get("format") != 1:
        raise UpdateError("unknown format of the file list: update this server by hand")
    if not isinstance(d.get("version"), str) or not VERSION_RE.fullmatch(d["version"]):
        raise UpdateError("the file list has no version")
    if not isinstance(d.get("commit"), str) or not re.fullmatch(r"[0-9a-f]{40}", d["commit"]):
        raise UpdateError("the file list names no commit")
    files = d.get("files")
    if not isinstance(files, dict) or not 0 < len(files) <= MAX_FILES:
        raise UpdateError("the file list names no files, or too many")
    total, seen = 0, set()
    for path, f in files.items():
        fault = path_fault(path) or ("belongs to the list itself" if path in (LIST_NAME, SIG_NAME) else None)
        if fault:
            raise UpdateError("the file list is refused: %r %s" % (path[:80], fault))
        if path.lower() in seen:
            raise UpdateError("the file list is refused: %s is named twice" % path)
        seen.add(path.lower())
        if (not isinstance(f, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(f.get("sha256")))
                or type(f.get("size")) is not int or not 0 <= f["size"] <= MAX_FILE_BYTES
                or not isinstance(f.get("exec", False), bool)):
            raise UpdateError("the file list is refused: bad size or hash for %s" % path)
        total += f["size"]
    for path in seen:
        parts = path.split("/")
        if any("/".join(parts[:i]) in seen for i in range(1, len(parts))):
            raise UpdateError("the file list is refused: a folder and a file share a name (%s)" % path)
    if total > MAX_TOTAL_BYTES:
        raise UpdateError("the file list is refused: larger than %d MB" % (MAX_TOTAL_BYTES // 2 ** 20))
    for need in ("VERSION", "server.py", "core_update.py"):
        if need not in files:
            raise UpdateError("the file list is refused: it lacks %s" % need)
    d["system"] = check_system(d.get("system"))
    return d


def check_system(entries):
    if not isinstance(entries, list) or len(entries) > 64:
        raise UpdateError("the file list is refused: bad list of system packages")
    for e in entries:
        if (not isinstance(e, dict) or not re.fullmatch(r"[a-z0-9][a-z0-9+.-]{0,98}[a-z0-9+]", str(e.get("package")))
                or not (e.get("command") is None or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}", str(e["command"])))):
            raise UpdateError("the file list is refused: bad list of system packages")
    return entries


def parse_system(text):
    """system_packages.txt as the list carries it: [{"package", "command": name or None}]."""
    out = []
    for line in text.splitlines():
        words = line.split("#", 1)[0].split()
        if not words:
            continue
        if words[1:] == ["package"]:
            out.append({"package": words[0], "command": None})
        elif len(words) == 3 and words[1] == "command":
            out.append({"package": words[0], "command": words[2]})
        else:
            raise UpdateError("%s: cannot read the line %r" % (SYSTEM_FILE, line))
    return check_system(out)


def installed_list():
    """The list this folder was installed from, or None: none there, or it is of another version."""
    try:
        d = parse_list(_read(_target(LIST_NAME)))
    except (OSError, UpdateError):
        return None
    return d if d["version"] == disk_version() else None


def plan(listing):
    """What the list would change here: (paths to write, paths to remove, the ones of both that somebody changed on
    this server since it was installed)."""
    now = {p: _disk_sha(p, f["sha256"]) for p, f in listing["files"].items()}
    write = [p for p, f in listing["files"].items() if now[p] != f["sha256"]]
    before = (installed_list() or {}).get("files", {})
    remove = [p for p in before if p not in listing["files"] and _disk_sha(p) is not None]
    local = [p for p in write + remove
             if p in before and _disk_sha(p, before[p]["sha256"]) not in (None, before[p]["sha256"])]
    return sorted(write), sorted(remove), sorted(local)


# ---- system packages --------------------------------------------------------------------------------------------
def _has_system(e):
    import module_manager
    import module_setup
    if e["command"]:
        return bool(module_setup.find_program(e["command"], module_setup.search_path(module_manager.SERVER_INSTALL_DIR, BASE_DIR)))
    if not shutil.which("dpkg"):
        return True                          # not a Debian: nobody can tell, and it is no reason to hold an update back
    return subprocess.call(["dpkg", "-s", e["package"]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL) == 0


def system_missing(entries):
    """The packages the new version needs and this computer lacks. One that the running version names as well is left
    out: this server does without it already."""
    try:
        known = {e["package"] for e in parse_system(_read(_target(SYSTEM_FILE)).decode("utf-8"))}
    except (OSError, ValueError, UpdateError):
        known = set()
    return [e["package"] for e in entries if e["package"] not in known and not _has_system(e)]


def system_command(missing):
    if not missing:
        return None
    return ("sudo apt-get install --no-remove -- " + " ".join(missing)) if shutil.which("apt-get") else None


# ---- the repo ---------------------------------------------------------------------------------------------------
_cache = {}                           # channel: {"at", "found", "error"}


def _get(ref, path, limit):
    url = BASE_URL.rstrip("/") + "/" + ref + "/" + urllib.parse.quote(path)
    req = urllib.request.Request(url, headers={"User-Agent": "atrihord-update", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("%s is larger than allowed" % path)
    return data


def check(force=False, channel=None):
    """{"channel", "at", "raw", "sig", "list": None while there is no release, "unsigned": None or what is wrong with
    the signature, "unpublished": a version that main has and the list does not (yet)}, reused for CHECK_TTL seconds.
    Raises UpdateError."""
    channel = channel or stored_channel()
    now, known = time.time(), _cache.get(channel)
    if known and not force and now - known["at"] < CHECK_TTL:
        if known["error"]:
            raise UpdateError(known["error"])
        return known["found"]
    found, error = None, None
    try:
        found = dict(_check(channel), channel=channel, at=now)
    except UpdateError as e:
        error = str(e)
    except NET_ERRORS as e:
        error = "The online repo could not be reached (%s)" % e
    _cache[channel] = {"at": now, "found": found, "error": error}
    if error:
        raise UpdateError(error)
    return found


def newer(found):
    """Whether the channel has a version above the one that is here."""
    return bool(found["list"]) and version_tuple(found["list"]["version"]) > version_tuple(disk_version())


def _get_or_none(ref, path, limit):
    try:
        return _get(ref, path, limit)
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        return None


def _check(channel):
    import module_manager
    branch, head = CHANNELS[channel], ""
    if channel == "latest":                  # the other branch is moved to finished versions only
        head = (_get_or_none(branch, "VERSION", 100) or b"").decode("utf-8", "replace").strip()
    raw = _get_or_none(branch, LIST_NAME, MAX_LIST_BYTES)
    if raw is None and channel == "release":
        return {"raw": None, "sig": None, "list": None, "unsigned": None, "unpublished": None}
    if raw is None:
        raise UpdateError("The online repo has no file list (%s)" % LIST_NAME)
    sig = _get_or_none(branch, SIG_NAME, 1024)
    listing = parse_list(raw)
    return {"raw": raw, "sig": sig, "list": listing,
            "unsigned": module_manager.signature_fault(raw, sig.decode("ascii", "replace") if sig is not None else None),
            "unpublished": head if version_tuple(head) > version_tuple(listing["version"]) else None}


# ---- git --------------------------------------------------------------------------------------------------------
def _git(*args, ok=(0,), data=None, timeout=300):
    """Run git in this folder and return what it printed. No hooks, no questions."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
    try:
        r = subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull, "-c", "gc.auto=0", *args], cwd=BASE_DIR, env=env,
                           stdin=subprocess.DEVNULL if data is None else None, input=data,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    except FileNotFoundError:
        raise UpdateError("this folder is a git checkout, but git is not installed")
    except subprocess.TimeoutExpired:
        raise UpdateError("git %s did not finish within %d seconds" % (args[0], timeout))
    if r.returncode not in ok:
        said = " ".join(r.stderr.decode("utf-8", "replace").split())[-400:]
        raise UpdateError("git %s failed: %s" % (args[0], said or "exit code %d" % r.returncode))
    return r.stdout


def _git_line(*args, **kw):
    return _git(*args, **kw).decode("utf-8", "replace").strip()


def _git_dirty():
    """Tracked files with changes that are not committed."""
    out = _git("status", "--porcelain", "-z", "--untracked-files=no").decode("utf-8", "replace")
    return [x[3:] for x in out.split("\0") if len(x) > 3 and x[2] == " "]


def _refuse_dirty():
    dirty = _git_dirty()
    if dirty:
        raise UpdateError("this git checkout has changes that are not committed (%s): update it with git"
                          % _some(dirty))


def _some(names, n=4):
    return ", ".join(names[:n]) + (" and %d more" % (len(names) - n) if len(names) > n else "")


def _git_ancestor(old, new):
    try:
        _git("merge-base", "--is-ancestor", old, new)
        return True
    except UpdateError:
        return False


def _git_blobs(names):
    """The contents of many objects at once, in order."""
    out, data, at = [], _git("cat-file", "--batch", data=("\n".join(names) + "\n").encode()), 0
    for name in names:
        end = data.index(b"\n", at)
        head = data[at:end].split()
        if len(head) != 3 or head[1] != b"blob":
            raise UpdateError("git has no file %s" % name)
        size = int(head[2])
        out.append(data[end + 1:end + 1 + size])
        at = end + 1 + size + 1
    return out


def git_tree(commit):
    """{path: {"sha256", "size", "exec"}} of a commit. Raises UpdateError for links and submodules."""
    rows = []
    for line in _git("ls-tree", "-r", "-z", commit).decode("utf-8", "replace").split("\0"):
        if line:
            meta, path = line.split("\t", 1)
            mode, _kind, blob = meta.split()
            if mode not in ("100644", "100755"):
                raise UpdateError("%s is a link or a submodule; the file list has files only" % path)
            rows.append((path, mode, blob))
    return {path: {"sha256": _sha(data), "size": len(data), "exec": mode == "100755"}
            for (path, mode, _blob), data in zip(rows, _git_blobs([r[2] for r in rows]))}


def _git_holds(found):
    """Fetch, and return (the remote, the commits that hold the verified list and exactly its files)."""
    source = CHANNELS[found["channel"]]
    branch = _git_line("symbolic-ref", "-q", "--short", "HEAD", ok=(0, 1))
    remote = (_git_line("config", "branch.%s.remote" % branch, ok=(0, 1)) if branch else "") or "origin"
    _git("fetch", "--quiet", "--no-tags", remote, "refs/heads/" + source, timeout=900)
    tip = _git_line("rev-parse", "FETCH_HEAD")
    # The commit that brought the list; on a merged branch that is not the one on main, so both are looked at.
    commits = []
    for extra in ((), ("--first-parent",)):
        commits += _git_line("rev-list", "-n", "3", *extra, tip, "--", LIST_NAME, SIG_NAME).split()
    wanted = {p: (f["sha256"], f["size"], f.get("exec", False)) for p, f in found["list"]["files"].items()}
    holds = []
    for commit in dict.fromkeys(commits):
        tree = git_tree(commit)
        lists = [tree.pop(n, None) for n in (LIST_NAME, SIG_NAME)]
        same = [(x or {}).get("sha256") for x in lists] == [_sha(found["raw"]), None if found["sig"] is None else _sha(found["sig"])]
        if same and {p: (f["sha256"], f["size"], f["exec"]) for p, f in tree.items()} == wanted:
            holds.append(commit)
    if not holds:
        raise UpdateError("%s of this checkout has no commit with exactly the files of the list" % remote)
    return remote, holds


def _git_find(found):
    """(the commit of this checkout, the one of the list, which is ahead of it)."""
    source = CHANNELS[found["channel"]]
    _remote, holds = _git_holds(found)
    head = _git_line("rev-parse", "HEAD")
    for commit in holds:
        if _git_ancestor(head, commit):
            return head, commit
    raise UpdateError("this git checkout has commits that %s does not have: update it with git" % source)


# ---- Python packages --------------------------------------------------------------------------------------------
def _pip(args, timeout):
    import module_setup
    return module_setup._pip(module_setup.python(BASE_DIR), args, timeout)


def _fetch_packages(requirements, into):
    """Download what the new requirements.txt changes: {name: [version now or None, new version]}. The versions of now
    are fetched as well, for going back. What modules pinned stays as they pinned it."""
    import module_manager
    import module_setup
    have = module_setup.packages(module_setup.python(BASE_DIR))
    pins = {}
    for m in module_manager._manifests().values():
        pins.update(module_setup.pins_of(m))
    os.makedirs(into, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="atri-pip-") as tmp:
        wanted, limits, report = (os.path.join(tmp, n) for n in ("requirements.txt", "constraints.txt", "report.json"))
        with open(wanted, "wb") as fh:
            fh.write(requirements)
        with open(limits, "w", encoding="utf-8") as fh:
            fh.write("".join("%s==%s\n" % v for v in pins.values()))
        ok, text = _pip(["install", "--dry-run", "--quiet", "--only-binary=:all:", "--report", report, "-r", wanted, "-c", limits],
                        PIP_FETCH_S)
        if not ok and "no such option" in text:
            raise UpdateError("pip is too old to work out the new Python packages. On the host: cd %s && venv/bin/python -m "
                              "pip install --upgrade pip" % shlex.quote(BASE_DIR))
        if not ok:
            raise UpdateError("the Python packages of the new version could not be worked out: " + module_setup._pip_error(text))
        try:
            with open(report, encoding="utf-8") as fh:
                todo = [(x["metadata"]["name"], x["metadata"]["version"]) for x in json.load(fh)["install"]]
        except (OSError, ValueError, KeyError, TypeError):
            raise UpdateError("pip gave no readable answer about the new Python packages")
    out = {name: [have.get(module_setup.norm(name), (None, None))[1], version] for name, version in todo}
    get = ["download", "--no-deps", "--only-binary=:all:", "-d", into]
    if todo:
        ok, text = _pip(get + ["%s==%s" % x for x in todo], PIP_FETCH_S)
        if not ok:
            raise UpdateError("the Python packages of the new version could not be fetched: " + module_setup._pip_error(text))
    for name, (old, _new) in out.items():
        if old and not _pip(get + ["%s==%s" % (name, old)], PIP_FETCH_S)[0]:
            log("%s %s cannot be fetched: going back would leave the newer one" % (name, old), "Warning")
            out[name][0] = None
    return out


def _install_packages(versions, wheels):
    """versions: {name: version}; from the folder, without the network."""
    todo = ["%s==%s" % x for x in versions.items() if x[1]]
    if not todo:
        return
    import module_setup
    ok, text = _pip(["install", "--no-index", "--no-deps", "--find-links", wheels, *todo], PIP_INSTALL_S)
    if not ok:
        raise UpdateError("the Python packages could not be installed: " + module_setup._pip_error(text))


def _names(requirements):
    out = {}
    for line in requirements.decode("utf-8", "replace").splitlines():
        m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", line)
        if m:
            out[re.sub(r"[-_.]+", "-", m.group(1)).lower()] = m.group(1)
    return out


# ---- fetching ---------------------------------------------------------------------------------------------------
progress = {"state": "idle"}         # idle | fetching {"step", "done", "total"} | failed {"error"}
_cancel = threading.Event()


def _progress(**now):
    global progress
    progress = now


def fetch_starts():
    """Announce a fetch; False when one runs. Whoever hands fetch() to a thread calls this first (announced=True):
    the status shows it from that moment on, and a cancel() that comes before the thread runs still counts."""
    with _lock:
        if progress["state"] == "fetching":
            return False
        _cancel.clear()
        _progress(state="fetching", step="Preparing", done=0, total=0)
        return True


def _step(step, done=0, total=0):
    if _cancel.is_set():
        raise UpdateError("called off")
    _progress(state="fetching", step=step, done=done, total=total)


def fetch(unsigned_ok=False, version=None, by="", online=None, announced=False, channel=None):
    """Fetch and verify the newest version of the channel; the next start puts it in place. version: the one the person agreed to.
    unsigned_ok: the person read UNSIGNED_WARNING and said yes, this time. Returns what waits now."""
    if not announced and not fetch_starts():
        raise UpdateError("an update is being fetched already")
    try:
        waiting = _fetch(unsigned_ok, version, by, online or check(force=True, channel=channel))
        _progress(state="idle")
        return waiting
    except Exception as e:                        # also a mistake in here: the server goes on as it is
        why = str(e) or type(e).__name__
        # A person's missing yes, or a cancel, is no failure.
        _progress(state="idle") if _cancel.is_set() or isinstance(e, Unsigned) else _progress(state="failed", error=why)
        raise e if isinstance(e, UpdateError) else UpdateError(why)


def _fetch(unsigned_ok, version, by, found):
    listing = found["list"]
    if not listing:
        raise UpdateError(NO_RELEASE)
    if version and listing["version"] != version:
        raise Changed("the newest version is %s by now" % listing["version"])
    if not newer(found):
        raise UpdateError("%s is the newest version" % (disk_version() or "this"))
    if found["unsigned"] and not unsigned_ok:
        raise Unsigned(found["unsigned"])
    if _load().get("placed"):
        raise UpdateError("the last update is not finished: restart the server first")
    with _file_lock("fetch", wait=False):
        uid = _new_id()
        work = "fetch-" + uid                     # its name until everything in it is verified
        try:
            _step("Preparing")
            new, wheels = _folder(work, "new"), _folder(work, "wheels")
            os.makedirs(new)
            waiting = {"id": uid, "action": "update", "kind": "git" if is_git() else "files", "version": listing["version"],
                       "from": disk_version(), "unsigned": found["unsigned"], "by": by, "at": int(time.time()),
                       "system": listing["system"], "packages": {}}
            write, remove, _local = plan(listing)
            for path in write + remove:
                _check_target(path)
            if waiting["kind"] == "git":
                _refuse_dirty()
                _step("Fetching with git")
                old, target = _git_find(found)
                _git("update-ref", "refs/atrihord/update", target)       # keeps the commit until it is in place
                waiting["git"] = {"old": old, "new": target}

                def content(path):
                    return _git_blobs(["%s:%s" % (target, path)])[0]
            else:
                _download(listing, write, new)
                for name, data in ((LIST_NAME, found["raw"]), (SIG_NAME, found["sig"])):
                    _check_target(name)
                    if data is not None:
                        _write_new(os.path.join(new, name), data)

                def content(path):
                    return _read(os.path.join(new, *path.split("/")))
            _step("Checking the new files")
            for path in write:                    # what the server is made of; it could not even go back from a broken one
                if path.endswith(".py") and "/" not in path:
                    try:
                        compile(content(path), path, "exec", dont_inherit=True)
                    except (SyntaxError, ValueError) as e:
                        raise UpdateError("%s does not run with the Python of this server (%s): %s"
                                          % (path, sys.version.split()[0], e))
            if "requirements.txt" in write:
                _step("Fetching Python packages")
                waiting["packages"] = _fetch_packages(content("requirements.txt"), wheels)
            waiting["files"] = len(write) + len(remove)
            _step("Checking the new files")
            with _state() as st:
                if _cancel.is_set():              # discard() sets it first, then takes this lock: one of the two sees the other
                    raise UpdateError("called off")
                os.rename(os.path.join(FILES_DIR, work), os.path.join(FILES_DIR, uid))
                st["waiting"] = waiting
            log("%s is fetched and waits for the next start%s" % (waiting["version"], " (list NOT SIGNED: %s)" % found["unsigned"]
                                                                  if found["unsigned"] else ""))
            return waiting
        finally:
            shutil.rmtree(os.path.join(FILES_DIR, work), ignore_errors=True)       # renamed when all went well


def _write_new(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def _download(listing, paths, into):
    """The files as the commit of the list has them, each checked against its size and hash."""
    done = 0
    _step("Downloading", 0, len(paths))

    def one(path):
        f = listing["files"][path]
        if _cancel.is_set():
            raise UpdateError("called off")
        try:
            data = _get(listing["commit"], path, f["size"])
        except NET_ERRORS as e:
            raise UpdateError("%s could not be downloaded (%s)" % (path, e))
        if len(data) != f["size"] or _sha(data) != f["sha256"]:
            raise UpdateError("%s is not the file the list names" % path)
        out = os.path.join(into, *path.split("/"))
        _write_new(out, data)
        os.chmod(out, 0o755 if f.get("exec") else 0o644)

    pool = concurrent.futures.ThreadPoolExecutor(8)
    try:
        for job in concurrent.futures.as_completed([pool.submit(one, p) for p in paths]):
            job.result()
            done += 1
            _step("Downloading", done, len(paths))
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def cancel_fetch():
    _cancel.set()


def discard():
    """Forget what waits for the next start. Returns whether something did."""
    cancel_fetch()
    with _state() as st:
        return st.pop("waiting", None) is not None


def previous():
    """What "back" returns to, or None. Files that were replaced by hand since are no version to go back from."""
    p = _load().get("previous")
    return p if p and p.get("to") == disk_version() else None


def back(by=""):
    """Put the version before the last update back at the next start."""
    p = previous()
    if not p:
        raise UpdateError("no previous version is kept")
    if p["kind"] == "git":
        _check_git_back(p)
    else:
        _check_files_back(p)
    with _state() as st:
        st["waiting"] = {"id": _new_id(), "action": "back", "kind": p["kind"], "version": p["version"], "from": p["to"],
                         "by": by, "at": int(time.time()), "system": [], "packages": {}, "files": len(p.get("files") or {})}
        return st["waiting"]


def _check_git_back(p):
    if _git_line("rev-parse", "HEAD") != p["git"]["new"]:
        raise UpdateError("this git checkout has moved on since the update: go back with git")


def _check_files_back(p):
    changed = [path for path, f in p["files"].items() if _disk_sha(path, f["sha256"]) != f["sha256"]]
    if changed:
        raise UpdateError("changed on this server since the update: %s" % _some(sorted(changed)))


# ---- the start of the server --------------------------------------------------------------------------------------
_begun = None                         # the environment and folder this process was started with
WATCH_GRACE_S = 5


def at_start():
    """The first thing server.py does. Puts in place what waits, and puts back what did not come up. Returns when
    this process goes on as it is; nothing in here keeps the server from starting."""
    global _begun
    started = os.environ.pop(STARTED, None)
    _begun = (dict(os.environ), os.getcwd())
    try:
        if not os.path.exists(STATE_FILE):
            return
        with _lock, _file_lock("state"):
            again = _at_start(started)
    except Exception as e:
        log("%s: %s" % (type(e).__name__, e), "Error")
        return
    if again is not None:
        _start_again(again)


def _at_start(started):
    """None: go on. Else the id of the update that is in place now ("" after going back): start again."""
    st = _load()
    placed = st.get("placed")
    if placed:
        if placed["step"] == "started" and started == placed["id"]:
            return None                                   # the start right after the update; confirm() follows
        why = ("the server did not start with it" if placed["step"] == "started" else "it was cut off while it was put in place")
        log("%s: %s. Going back to %s" % (placed["version"], why, placed["from"]), "Error")
        return "" if _undo(st, why, cut_off=True) else None
    waiting = st.get("waiting")
    if not waiting:
        return None
    if waiting["from"] != disk_version():
        _failed(st, waiting, "the files here are of version %s by now, not %s" % (disk_version() or "?", waiting["from"]))
        return None
    missing = system_missing(waiting["system"])
    if missing:
        log("%s waits: this computer lacks %s. On the host: %s" % (waiting["version"], ", ".join(missing), system_command(missing)
                                                                    or "install them"), "Warning")
        return None
    log("putting %s in place (now: %s)" % (waiting["version"], waiting["from"]))
    try:
        _place(st, waiting)
    except Exception as e:
        why = str(e) or type(e).__name__
        log("%s could not be put in place: %s" % (waiting["version"], why), "Error")
        if st.get("placed"):
            _undo(st, why)
        else:
            _failed(st, waiting, why)
        return None                                       # this process has read the old files, and they are back
    return waiting["id"]


def _failed(st, what, why):
    st["last"] = {"action": what["action"], "version": what["version"], "from": what["from"], "ok": False, "error": why,
                  "at": int(time.time())}
    st.pop("waiting", None)
    st.pop("placed", None)
    _save(st)
    _tidy(st)


def _changes(st, waiting):
    """{path: the file to copy there, or None to remove it} for a folder without git, everything verified again."""
    if waiting["action"] == "back":
        p = st["previous"]
        _check_files_back(p)
        return {path: os.path.join(_folder(p["id"], "old"), *path.split("/")) if f["was"] else None
                for path, f in p["files"].items()}
    new = _folder(waiting["id"], "new")
    listing = parse_list(_read(os.path.join(new, LIST_NAME)))
    if listing["version"] != waiting["version"]:
        raise UpdateError("what was fetched is not %s" % waiting["version"])
    write, remove, _local = plan(listing)
    out = dict.fromkeys(remove)
    for path in write:
        out[path] = os.path.join(new, *path.split("/"))
        if not os.path.isfile(out[path]) or _sha(_read(out[path])) != listing["files"][path]["sha256"]:
            raise UpdateError("%s changed on this server after the update was fetched: fetch it again" % path)
    out[LIST_NAME] = os.path.join(new, LIST_NAME)
    sig = os.path.join(new, SIG_NAME)
    if os.path.isfile(sig):
        out[SIG_NAME] = sig
    elif os.path.exists(_target(SIG_NAME)):
        out[SIG_NAME] = None
    return out


# Last, in this order. A start that is cut off before them is undone by the old core_update.py, one that is cut off
# after it by the new one: the new one must be able to read what the old one wrote into STATE_FILE.
_LAST = {"VERSION": 1, "core_update.py": 2, "server.py": 3}


def _place(st, waiting):
    """Keep what is replaced, put the new version in place, and record it as started. Raises; st["placed"] then says
    whether something was changed."""
    uid, going_back = waiting["id"], waiting["action"] == "back"
    p = st.get("previous") if going_back else None
    if going_back and not p:
        raise UpdateError("no previous version is kept")
    placed = {k: waiting.get(k) for k in ("id", "action", "kind", "version", "from", "unsigned", "by")}
    placed["step"] = "placing"
    # {name: [before, after]}, and the folder that has both
    placed["packages"] = {n: v[::-1] for n, v in p["packages"].items()} if going_back else waiting["packages"]
    placed["wheels"] = p["id"] if going_back else uid
    if waiting["kind"] == "git":
        _refuse_dirty()
        old, new = (p["git"]["new"], p["git"]["old"]) if going_back else (waiting["git"]["old"], waiting["git"]["new"])
        if _git_line("rev-parse", "HEAD") != old:
            raise UpdateError("this git checkout has moved on: use git")
        placed["git"] = {"old": old, "new": new}
        st["placed"] = placed
        st.pop("waiting")
        _save(st)
        if going_back:
            _git("reset", "--quiet", "--keep", new)
        else:
            _git("-c", "merge.autoStash=false", "merge", "--quiet", "--ff-only", new)
        if _git_line("rev-parse", "HEAD") != new or _git_dirty():
            raise UpdateError("git did not put exactly the new files in place")
    else:
        changes, keep = _changes(st, waiting), _folder(uid, "old")
        shutil.rmtree(keep, ignore_errors=True)
        placed["files"] = {}
        for path, source in changes.items():
            _check_target(path)
            was = os.path.exists(_target(path))
            if was:
                kept = os.path.join(keep, *path.split("/"))
                os.makedirs(os.path.dirname(kept), exist_ok=True)
                shutil.copy2(_target(path), kept)
            placed["files"][path] = {"was": was, "sha256": _sha(_read(source)) if source else None}
        st["placed"] = placed
        st.pop("waiting")
        _save(st)
        for path in sorted(changes, key=lambda x: (_LAST.get(x, 0), x)):
            _put(path, changes[path])
    _install_packages({n: v[1] for n, v in placed["packages"].items()}, _folder(placed["wheels"], "wheels"))
    r = subprocess.run([sys.executable, "-c", "import core_update"], cwd=BASE_DIR, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    if r.returncode != 0:                 # it is what would go back, should the new server.py not start
        raise UpdateError("the new core_update.py does not run: " + r.stdout.decode("utf-8", "replace").strip()[-300:])
    placed["step"] = "started"
    _save(st)


def _put(path, source):
    """One file in one move, so there is never half a file."""
    target = _target(path)
    if source is None:
        with contextlib.suppress(FileNotFoundError):
            os.remove(target)
        with contextlib.suppress(OSError):               # a folder that is empty now
            folder = os.path.dirname(target)
            while folder != BASE_DIR:
                os.rmdir(folder)
                folder = os.path.dirname(folder)
        return
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = target + ".tmp"
    shutil.copy2(source, tmp)
    os.replace(tmp, target)


def _undo(st, why, cut_off=False):
    """Put back what placed replaced. True when the old version is in place again. cut_off: an earlier process did
    that and is gone, and so is the git it ran."""
    placed = st["placed"]
    try:
        if placed["kind"] == "git":
            if placed["step"] == "placing":
                # Nothing of the owner's is in the way: the checkout was clean right before.
                if cut_off:
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(os.path.join(BASE_DIR, _git_line("rev-parse", "--git-path", "index.lock")))
                _git("reset", "--quiet", "--hard", placed["git"]["old"])
            else:
                _git("reset", "--quiet", "--keep", placed["git"]["old"])
        else:
            keep = _folder(placed["id"], "old")
            for path in sorted(placed["files"], key=lambda x: (_LAST.get(x, 0), x)):
                _put(path, os.path.join(keep, *path.split("/")) if placed["files"][path]["was"] else None)
    except (UpdateError, OSError) as e:
        log("%s could not be put back: %s" % (placed["from"], e), "Error")
        placed["stuck"] = True                            # confirm() leaves it: the next start tries again
        st["last"] = {"action": placed["action"], "version": placed["version"], "from": placed["from"], "ok": False,
                      "error": "%s, and %s could not be put back (%s)" % (why, placed["from"], e), "at": int(time.time())}
        _save(st)
        return False
    try:
        _install_packages({n: v[0] for n, v in placed["packages"].items()}, _folder(placed["wheels"], "wheels"))
    except Exception as e:
        log("Python packages stay as the new version wanted them: %s" % e, "Warning")
    _failed(st, placed, why)
    log("%s is in place again" % placed["from"])
    return True


def start_again():
    """The server has ended for an update, and nobody else starts it: this process does, as it was started itself
    (server.py has read atrihord.env into the environment since, and that may say something else by now)."""
    atexit._run_exitfuncs()               # what a normal end runs: replacing the process skips it
    env, folder = _begun
    os.environ.clear()
    os.environ.update(env)
    os.chdir(folder)
    _start_again("")


def _watch(uid):
    """Going back takes a second start, and nobody gives one to a server that systemd does not run. So a process looks
    on, with the code that runs now, until the new version is up. When it ends before that, this one becomes the
    server: its start puts the old version back. It belongs to the same terminal, so Ctrl-C ends both."""
    ends, held = os.pipe()                # the other process has `held` open as long as it lives
    pid = os.fork()
    if pid:
        os.close(ends)
        os.set_inheritable(held, True)    # also as the new version
        os.waitpid(pid, 0)
        return
    try:
        os.close(held)
        if os.fork():                     # so that it is nobody's child, and leaves nothing behind when it is done
            os._exit(0)
        waits = lambda: (_load().get("placed") or {}).get("id") == uid
        while waits():
            if select.select([ends], [], [], 0.5)[0]:
                time.sleep(WATCH_GRACE_S)      # a loop in a shell or another supervisor may start it as well
                if waits():
                    log("the new version ended before it was up, and nobody starts the server: the old one comes back, "
                        "in the background as process %d (kill %d stops it)" % (os.getpid(), os.getpid()), "Error")
                    _start_again("")
                break
    except BaseException:                 # Ctrl-C too
        pass
    finally:
        os._exit(0)


def _start_again(uid):
    """This process becomes the version that is in place now. Same process id: systemd sees no restart."""
    if uid and starts_itself():
        try:
            _watch(uid)
        except OSError as e:
            log("nobody will notice if the new version does not start (%s)" % e, "Warning")
    env = dict(os.environ)
    if uid:
        env[STARTED] = uid
    # sys.executable, also as the name it is started under: that is how it knows that it is venv's Python.
    args = [sys.executable] + getattr(sys, "orig_argv", [sys.executable] + sys.argv)[1:]
    log("starting again")
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        os.execve(sys.executable, args, env)
    except OSError as e:                  # the next start settles it: without the mark it goes back
        sys.exit("[Error] core update: the server could not start itself again (%s)" % e)


def confirm():
    """The server is up. An update that was just put in place stays."""
    if not os.path.exists(STATE_FILE):
        return
    try:
        with _state() as st:
            placed = st.get("placed")
            if not placed or placed.get("stuck"):
                return
            st.pop("placed")
            st["last"] = {"action": placed["action"], "version": placed["version"], "from": placed["from"], "ok": True,
                          "error": None, "at": int(time.time()), "by": placed["by"], "unsigned": placed["unsigned"]}
            if placed["action"] == "back":
                st.pop("previous", None)
            else:
                st["previous"] = {"id": placed["id"], "kind": placed["kind"], "version": placed["from"], "to": placed["version"],
                                  "files": placed.get("files"), "git": placed.get("git"), "packages": placed["packages"]}
        log("%s runs" % placed["version"])
    except Exception as e:                # never in the way of the server
        log("%s: %s" % (type(e).__name__, e), "Error")


# ---- status -----------------------------------------------------------------------------------------------------
def supervised():
    """Whether systemd started this process, and so starts it again when it ends (our unit has Restart=always)."""
    if os.environ.get("SYSTEMD_EXEC_PID"):
        return os.environ["SYSTEMD_EXEC_PID"] == str(os.getpid())
    return bool(os.environ.get("INVOCATION_ID")) and hasattr(os, "getppid") and os.getppid() == 1


def starts_itself():
    """Whether the server starts itself again for an update: systemd does not, and this system can."""
    return not supervised() and hasattr(os, "fork")


_change_cache = {"key": None, "value": None}


def _change(found):
    """What the newest version would change here."""
    listing = found["list"]
    key = (_sha(found["raw"]), disk_version(), found["at"])
    if _change_cache["key"] == key:
        return _change_cache["value"]
    write, remove, local = plan(listing)
    packages, problem = [], None
    if "requirements.txt" in write:
        try:
            data = _get(listing["commit"], "requirements.txt", listing["files"]["requirements.txt"]["size"])
            if _sha(data) == listing["files"]["requirements.txt"]["sha256"]:
                old = _names(_read(_target("requirements.txt"))) if os.path.exists(_target("requirements.txt")) else {}
                packages = sorted(v for k, v in _names(data).items() if k not in old)
        except (*NET_ERRORS, UpdateError):
            pass                              # only a preview; the fetch says what is wrong
    if is_git():
        try:
            _refuse_dirty()
        except UpdateError as e:
            problem = str(e)
    value = {"files": len(write) + len(remove), "requirements": "requirements.txt" in write, "packages": packages,
             "local": [] if is_git() else local, "problem": problem}
    _change_cache.update(key=key, value=value)
    return value


def status(force=False, online=True, channel=None):
    """Everything Settings -> Update shows. online=False asks nobody and goes by the last answer of the repo."""
    st, now = _load(), disk_version()
    out = {"version": now, "kind": "git" if is_git() else "files", "repo": REPO, "channel": channel or stored_channel(),
           "latest": None, "update": False, "no_release": False, "ahead": False,
           "unpublished": None, "unsigned": None, "warning": UNSIGNED_WARNING, "error": None, "change": None,
           "progress": dict(progress), "waiting": None, "previous": None, "last": st.get("last"), "supervised": supervised(),
           "starts_itself": starts_itself()}
    known = _cache.get(out["channel"]) or {}
    found = None if online or st.get("waiting") or progress["state"] == "fetching" else known.get("found")
    if not online:
        out["error"] = known.get("error")
    if online or found:
        try:
            found = found or check(force, out["channel"])
            if found["list"]:
                out.update(latest=found["list"]["version"], unsigned=found["unsigned"], unpublished=found["unpublished"])
                # Went from "latest" back to "release": nothing is offered until a release passes what runs here.
                out["ahead"] = out["channel"] == "release" and version_tuple(now) > version_tuple(out["latest"])
            out["no_release"] = not found["list"]
            if newer(found):
                missing = system_missing(found["list"]["system"])
                out.update(change=dict(_change(found), missing=missing, command=system_command(missing)), update=True)
        except (UpdateError, OSError) as e:
            out["error"] = str(e)
    w = st.get("waiting")
    if w:
        missing = system_missing(w["system"])
        out["waiting"] = {"action": w["action"], "version": w["version"], "files": w["files"], "unsigned": w.get("unsigned"),
                          "packages": sorted("%s %s" % (n, v[1]) for n, v in w["packages"].items()),
                          "missing": missing, "command": system_command(missing)}
    p = previous()
    if p:
        out["previous"] = p["version"]
    return out


# ---- a person at a terminal -----------------------------------------------------------------------------------------
def setup(print_only=False):
    import module_setup
    waiting = _load().get("waiting")
    missing = system_missing(waiting["system"]) if waiting else []
    if not missing:
        print("Nothing to set up on this computer.")
        return 0
    print("AtriHord %s waits for: %s" % (waiting["version"], ", ".join(missing)))
    command = system_command(missing)
    if not command:
        print("There is no apt-get here: install them by hand.")
        return 1
    person = module_setup._Person()
    if not print_only:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            print("This has to be agreed to at a terminal; nothing was run.")
            print_only = True
        elif person.as_root and module_setup.owner_of(BASE_DIR)[0] not in (None, "root"):
            print("Run this as yourself, not as root: it calls sudo where it needs to. Nothing was run.")
            return 1
        elif not person.can:
            print("There is no sudo here; somebody with root rights has to run what follows.")
            print_only = True
    if print_only:
        print("    " + command)
        return 1
    module_setup._install_apt(person, missing, "Packages from apt")
    left = system_missing(waiting["system"])
    print("Still missing: %s" % ", ".join(left) if left
          else "Nothing is left to do here. The update is put in place when the server starts next.")
    return 1 if left else 0


def _wrong_user(argv):
    if not hasattr(os, "geteuid") or os.stat(BASE_DIR).st_uid == os.geteuid():
        return None
    import module_setup
    return "cd %s && sudo -u %s %s" % (shlex.quote(BASE_DIR), shlex.quote(module_setup.owner_of(BASE_DIR)[0]),
                                       shlex.join([module_setup.python(BASE_DIR), "core_update.py"] + list(argv)))


NEXT = "Restart the server to put it in place: venv/bin/python safe_restart.py"


def _yes(found, unsigned):
    """False for a signed list; for any other the warning is printed, and this is True only with the person's yes."""
    if not found["unsigned"]:
        return False
    print("WARNING: " + UNSIGNED_WARNING, file=sys.stderr)
    if unsigned:
        return True
    if sys.stdin is not None and sys.stdin.isatty():
        try:
            answer = input("Install anyway? Type yes: ")
        except EOFError:
            answer = ""
        if answer.strip().lower() == "yes":
            return True
        raise UpdateError("nothing was fetched")
    raise UpdateError("nothing was fetched. To install anyway, add --unsigned")


def _main(argv):
    ap = argparse.ArgumentParser(prog="core_update.py", description="Updates of AtriHord itself.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="what is installed, what waits, how the last update went")
    look = sub.add_parser("check", help="look for a newer version")
    p = sub.add_parser("fetch", help="fetch the newest version; the next start of the server puts it in place")
    for q in (look, p):
        q.add_argument("--channel", choices=list(CHANNELS), help="this time from here (default: the one chosen in Settings)")
    p.add_argument("--unsigned", action="store_true", help="also from a file list that the maintainer's key did not sign")
    sub.add_parser("back", help="put the previous version back at the next start")
    sub.add_parser("discard", help="forget what waits for the next start")
    p = sub.add_parser("setup", help="install the system packages an update waits for (asks, and uses sudo)")
    p.add_argument("--print", dest="print_only", action="store_true", help="only show the command")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "setup":
            return setup(a.print_only)
        if a.cmd in ("fetch", "back", "discard"):
            instead = _wrong_user(argv)
            if instead:
                raise UpdateError("AtriHord's folder belongs to another account. Use this instead:\n    " + instead)
        if a.cmd == "fetch":
            found = check(force=True, channel=a.channel)
            if not newer(found):
                print("no newer version" if found["list"] else NO_RELEASE)
                return 0
            w = fetch(unsigned_ok=_yes(found, a.unsigned), online=found)
            print("%s is fetched (%d files)%s" % (w["version"], w["files"], ", not verified" if w["unsigned"] else ""))
            missing = system_missing(w["system"])
            print("It waits for system packages: python3 core_update.py setup" if missing else NEXT)
            return 0
        if a.cmd == "back":
            print("%s waits. %s" % (back()["version"], NEXT))
            return 0
        if a.cmd == "discard":
            print("discarded" if discard() else "nothing waits")
            return 0
        s = status(force=a.cmd == "check", online=a.cmd == "check", channel=getattr(a, "channel", None))
        print("installed  %s" % (s["version"] or "unknown"))
        print("channel    %s" % s["channel"])
        if s["no_release"]:
            print("           " + NO_RELEASE)
        if s["ahead"]:
            print("           newer than the last release: nothing is offered until a release passes it")
        if s["latest"]:
            print("newest     %s%s" % (s["latest"], ", not signed" if s["unsigned"] else ""))
        if s["unpublished"]:
            print("           %s is on %s, but its file list is not published yet" % (s["unpublished"], BRANCH))
        if s["waiting"]:
            w = s["waiting"]
            print("waiting    %s%s" % (w["version"], " (going back)" if w["action"] == "back" else ""))
            if w["missing"]:
                print("           needs system packages: %s" % (w["command"] or ", ".join(w["missing"])))
        if s["previous"]:
            print("previous   %s" % s["previous"])
        if s["last"]:
            print("last       %s to %s: %s" % (s["last"]["from"], s["last"]["version"], "done" if s["last"]["ok"] else s["last"]["error"]))
        if s["error"]:
            raise UpdateError(s["error"])
        return 0
    except UpdateError as e:
        print("error: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
