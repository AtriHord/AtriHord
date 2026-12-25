#!/usr/bin/env python3
"""Optional AtriHord modules: list, install, update and remove them (MODULE_SYSTEM_PLAN.md).

A module is a folder of browser files: the source lives in the repo at modules/<id>/ (with module.json); it is
INSTALLED when it is in web_files/js/modules/<id>/ (git-ignored, so `git pull` never installs, removes or
overwrites one). A module may also carry server code (SERVER_MODULES_PLAN.md): the .py files under its server/
folder. Those are installed to server_modules/<id>/ (git-ignored too, and outside web_files, so they are never
served) and are loaded by server.py at its next start (module_host.py), never while it runs: an install, update
or removal of such a module waits in server_modules/.pending/ and server.py puts it in place when it starts
(apply_pending), both halves together. Two sources:
  - the local checkout (modules/<id>/), used by install.sh, no network;
  - the online repo (GitHub), read where the server's own updates come from (core_update.py, the channel an admin
    chose): on "release" from the commit of the last release, so that no module is newer than the AtriHord this
    server can have, on "latest" from main. modules/index2.json lists every module with each file's
    SHA-256 and size and is signed (index2.json.sig, Ed25519). The signature is checked against the public key
    below before anything is downloaded, then every file against its hash, so neither a hijacked branch nor a
    tampered download can bring code onto the server. modules/index.json is the same list without the modules
    that carry server code or anything else than .js files: it is all that installs from before server modules
    accept, and what this one reads from a repo that has no index2.json yet.
    A list without a signature, or with one that is not the key's, is read all the same and says so
    (index["unsigned"]): an install from it is refused (Unsigned) unless the person who asks for it has seen the
    warning and said yes - Settings asks, the CLI asks or takes --unsigned. The files are still checked against
    the list's hashes, but then nothing says who wrote the list.
server.py uses this module for Settings -> Modules; install.sh and people use the CLI:

    python3 module_manager.py list [--online]
    python3 module_manager.py install <id> [<id> ...] [--online]     # default source: this checkout
    python3 module_manager.py update <id> | --all                     # from the online repo
                                     (--unsigned with --online or update: also from a list that is not signed)
    python3 module_manager.py remove <id>
    python3 module_manager.py setup [<id>] [--print] [--again]        # what modules need from root on this computer

A module can declare programs and Python packages it needs and bring setup scripts: module_setup.py. While something
is missing that only a person on the host can supply, the module waits; what it replaces goes on running.
"""
import argparse
import base64
import hashlib
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

import atri_ed25519
import module_setup
import worker_features
from module_setup import ModuleError

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SOURCE_DIR = os.path.join(BASE_DIR, "modules")
INSTALL_DIR = os.path.join(BASE_DIR, "web_files", "js", "modules")
SERVER_INSTALL_DIR = os.path.join(BASE_DIR, "server_modules")   # the server/ part of installed modules
SERVER_PREFIX = "server/"
SERVER_ENTRY = "server/__init__.py"                        # holds register(core), see module_host.py
PREVIOUS_DIR = os.path.join(INSTALL_DIR, ".previous")     # the version an update replaced (one per module)
REMOVED_DIR = os.path.join(INSTALL_DIR, ".removed")       # removed modules, kept until they are installed again

REPO = os.environ.get("MEDIA_MODULES_REPO", "AtriHord/AtriHord").strip()
BRANCH = os.environ.get("MEDIA_MODULES_BRANCH", "main").strip()
# Where index.json and the module folders are read from on the channel "latest": the raw files of REPO/BRANCH on
# GitHub. A mirror or a test server can stand in, on both channels then (it must serve the same signed files; the
# signature is what is trusted, not the host). online_source() has the rest.
MAIN_URL = "https://raw.githubusercontent.com/%s/%s/modules/" % (REPO, BRANCH)
BASE_URL = os.environ.get("MEDIA_MODULES_URL", "").strip() or MAIN_URL
# Public half of the maintainer's module signing key (the secret half never leaves the maintainer's machine).
# A fork that publishes its own modules sets MEDIA_MODULES_PUBKEY to its own key (64 hex digits).
PUBKEY_HEX = os.environ.get("MEDIA_MODULES_PUBKEY", "").strip() or "3ce0e3c9c4f542530d30b05940c5d30ed6ef2bd0d01781457fc0244bb9fa1902"

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
FILE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
# What the browser half of a module may hold besides module.json. Everything here is served to signed-in accounts
# as a static file; signed-out visitors get only what the module lists as "public".
BROWSER_TYPES = (".js", ".css", ".html", ".webp", ".txt")       # .txt: the licence of a vendored library
# "pages" in module.json: which of the module's files a page of the server loads, and where. A page marks the
# places with <!--modules:head-->, <!--modules:before--> and <!--modules:after--> (before and after its own script).
# "esm" lists the scripts among them that are ES modules (<script type="module">). "root_pages" lists .html files of
# the module that the server also serves at /<name>, to every signed-in account, where it has no page of that name.
PAGE_RE = re.compile(r"^[a-z0-9_-]{1,40}\.html$")
PAGE_SLOTS = {"head": ".css", "before": ".js", "after": ".js"}
# "hosts": {"watch": "watch.html"} makes a root page a site: it is the front page of the hosts an admin gives it
# (watch.* until then) and has the short path /watch (module_host.py). Not a name whose addresses the server uses.
HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,30}[a-z0-9])?$")
# "share_pages": {"music": "music_share.html"} is the page that shared links of that kind open ("view" of the share).
HOST_TAKEN = ("api", "app", "css", "downloads", "js", "login", "logout", "party", "share")
MAX_FILES = 64
MAX_MODULE_BYTES = 8 * 1024 * 1024
MAX_INDEX_BYTES = 512 * 1024
INDEX_TTL = 600                       # seconds an online index is reused (like the bridge's release check)
INDEX_NAME = "index2.json"            # format 2: may list modules with server code
LEGACY_INDEX_NAME = "index.json"      # format 1: browser-only modules (see the top of this file)

_lock = threading.Lock()
_index_cache = {"at": 0.0, "index": None, "error": None}     # the index knows where it is from: index["base"]


class NoRelease(ModuleError):
    """The channel is "release", and there is none yet."""

    def __init__(self):
        ModuleError.__init__(self, "no release has been published yet")


class MissingRequirement(ModuleError):
    """An install that needs other modules first; .lacks names them."""

    def __init__(self, mid, lacks):
        ModuleError.__init__(self, "%s needs the module(s) %s: install them first" % (mid, ", ".join(lacks)))
        self.lacks = lacks


class Unsigned(ModuleError):
    """An install from an online list that the maintainer's key did not sign, without the word of the person who
    asked for it that they want it anyway. .why says what is wrong with the signature."""

    def __init__(self, why):
        ModuleError.__init__(self, "the module list online is not signed by the maintainer's key (%s): "
                                   "nothing was installed" % why)
        self.why = why


# ---- manifests --------------------------------------------------------------------------------------------------
def check_manifest(m, expect_id=None):
    """Validate a module.json dict (also the entries of the online index); return it. Raises ModuleError."""
    if not isinstance(m, dict):
        raise ModuleError("module.json is not an object")
    mid = m.get("id")
    if not isinstance(mid, str) or not ID_RE.match(mid):
        raise ModuleError("bad module id %r" % (mid,))
    if expect_id and mid != expect_id:
        raise ModuleError("module.json says %r, expected %r" % (mid, expect_id))
    if not isinstance(m.get("version"), str) or not VERSION_RE.match(m["version"]):
        raise ModuleError("%s: bad version %r" % (mid, m.get("version")))
    for k in ("name", "description"):
        if not isinstance(m.get(k), str) or len(m[k]) > 300:
            raise ModuleError("%s: bad %s" % (mid, k))
    files = m.get("files")
    if not isinstance(files, list) or not files or len(files) > MAX_FILES:
        raise ModuleError("%s: bad file list" % mid)
    for f in files:
        if not isinstance(f, str) or not FILE_RE.match(f) or ".." in f.split("/"):
            raise ModuleError("%s: bad file name %r" % (mid, f))
        if f.startswith(SERVER_PREFIX):
            if not f.endswith(".py"):
                raise ModuleError("%s: %r is not a .py file (server/ holds Python only)" % (mid, f))
        elif f.startswith(module_setup.SETUP_PREFIX):
            pass                                                 # module_setup.check_manifest knows the two names
        elif not (f.endswith(BROWSER_TYPES) or f == "module.json"):
            raise ModuleError("%s: %r is not a file a module may carry (%s)" % (mid, f, ", ".join(BROWSER_TYPES)))
    if "module.json" not in files or "module.js" not in files:
        raise ModuleError("%s: module.json and module.js must be in the file list" % mid)
    if len(set(files)) != len(files):
        raise ModuleError("%s: a file is listed twice" % mid)
    if has_server(m) and SERVER_ENTRY not in files:
        raise ModuleError("%s: a module with server files needs %s" % (mid, SERVER_ENTRY))
    req = m.get("requires", [])
    if not isinstance(req, list) or len(req) > 16 or any(not isinstance(r, str) or not ID_RE.match(r) or r == mid for r in req):
        raise ModuleError("%s: bad requires list" % mid)
    module_setup.check_manifest(m, has_server(m))
    wrong = worker_features.problem(m)
    if wrong:
        raise ModuleError("%s: %s" % (mid, wrong))
    browser = {f for f in files if not server_side(f) and f != "module.json"}
    pages = m.get("pages", {})
    if not isinstance(pages, dict) or len(pages) > 16:
        raise ModuleError("%s: bad pages" % mid)
    for page, slots in pages.items():
        if not isinstance(page, str) or not PAGE_RE.match(page) or not isinstance(slots, dict) or set(slots) - set(PAGE_SLOTS):
            raise ModuleError("%s: bad pages entry %r" % (mid, page))
        for slot, names in slots.items():
            if not isinstance(names, list) or any(n not in browser or not n.endswith(PAGE_SLOTS[slot]) for n in names):
                raise ModuleError("%s: pages[%r][%r] must list %s files of the module" % (mid, page, slot, PAGE_SLOTS[slot]))
    public = m.get("public", [])
    if not isinstance(public, list) or any(n not in browser for n in public):
        raise ModuleError("%s: public must list browser files of the module" % mid)
    esm = m.get("esm", [])
    if not isinstance(esm, list) or any(n not in browser or not n.endswith(".js") for n in esm):
        raise ModuleError("%s: esm must list .js files of the module" % mid)
    root_pages = m.get("root_pages", [])
    if (not isinstance(root_pages, list) or len(root_pages) > 8
            or any(not isinstance(n, str) or n not in browser or not PAGE_RE.match(n) for n in root_pages)):
        raise ModuleError("%s: root_pages must list .html files at the top of the module" % mid)
    hosts = m.get("hosts", {})
    if (not isinstance(hosts, dict) or len(hosts) > 1
            or any(not isinstance(n, str) or not HOST_RE.match(n) or n in HOST_TAKEN or p not in root_pages for n, p in hosts.items())):
        raise ModuleError("%s: hosts must be one name with one of the root_pages, like {\"watch\": \"watch.html\"}" % mid)
    share_pages = m.get("share_pages", {})
    if (not isinstance(share_pages, dict) or len(share_pages) > 4
            or any(not isinstance(n, str) or not isinstance(p, str) or not HOST_RE.match(n) or p not in browser
                   or not PAGE_RE.match(p) for n, p in share_pages.items())):
        raise ModuleError("%s: share_pages must name .html files at the top of the module, like {\"music\": \"music_share.html\"}" % mid)
    return m


def legacy_ok(m):
    """Can an install from before server modules take this module? Those accept .js files only. The modules for
    which this holds are also listed in index.json (LEGACY_INDEX_NAME)."""
    return not has_server(m) and all(f.endswith(".js") or f == "module.json" for f in (m or {}).get("files") or ())


def has_server(m):
    """Does this manifest carry server code (files under server/)?"""
    return any(isinstance(f, str) and f.startswith(SERVER_PREFIX) for f in (m or {}).get("files") or ())


def server_side(rel):
    """Does this file of a module go to server_modules/<id>/, which is never served? Everything else is."""
    return rel.startswith((SERVER_PREFIX, module_setup.SETUP_PREFIX))


def read_manifest(folder, expect_id=None):
    try:
        with open(os.path.join(folder, "module.json"), encoding="utf-8") as f:
            return check_manifest(json.load(f), expect_id)
    except (OSError, ValueError) as e:
        raise ModuleError("%s: module.json unreadable (%s)" % (os.path.basename(folder), e))


def _scan(root):
    out = {}
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root)):
        folder = os.path.join(root, name)
        if name.startswith(".") or not os.path.isdir(folder) or not ID_RE.match(name):
            continue
        try:
            out[name] = read_manifest(folder, name)
        except ModuleError as e:
            out[name] = {"id": name, "error": str(e)}
    return out


def installed():
    """{id: manifest} of the installed modules (a broken one carries "error")."""
    return _scan(INSTALL_DIR)


def server_installed():
    """{id: manifest} of the server parts that are in place: what a starting server.py loads."""
    return _scan(SERVER_INSTALL_DIR)


def server_fingerprint(mid):
    """SHA-256 over the installed server part of a module (None: it has none). server.py compares the one it
    loaded with the one on disk to tell that a restart is needed."""
    folder = os.path.join(SERVER_INSTALL_DIR, mid)
    try:
        m = read_manifest(folder, mid)
        h = hashlib.sha256()
        for rel in sorted(f for f in m["files"] if server_side(f) or f == "module.json"):
            with open(os.path.join(folder, *rel.split("/")), "rb") as f:
                h.update(rel.encode() + b"\0" + f.read() + b"\0")
        return h.hexdigest()
    except (ModuleError, OSError):
        return None


def local_sources(source_dir=None):
    """{id: manifest} of the modules in a checkout's modules/ folder."""
    return _scan(source_dir or SOURCE_DIR)


def version_tuple(v):
    try:
        return tuple(int(x) for x in v.split("."))
    except (AttributeError, ValueError):
        return (0, 0, 0)


# ---- installing -------------------------------------------------------------------------------------------------
# A browser-only module is put in place at once. A module with a server part never is while a server may be running:
# its files wait in server_modules/.pending/<id>/, and apply_pending() - which server.py calls at start-up, before it
# imports any server part - puts both halves in place together. So the Python a running server has imported is never
# replaced or taken away under it (what it imports later still comes from the version it started with), and pages
# never get browser files of another version than the server part that answers them.
def _dirs(server=False):
    """(installed, .previous, .removed) of the browser parts or of the server parts."""
    if server:
        return SERVER_INSTALL_DIR, os.path.join(SERVER_INSTALL_DIR, ".previous"), os.path.join(SERVER_INSTALL_DIR, ".removed")
    return INSTALL_DIR, PREVIOUS_DIR, REMOVED_DIR


def _swap_in(mid, staged, server=False):
    """Make the staged folder the installed module in one rename; the replaced version goes to .previous/<id>. When
    the rename fails the replaced version is put back."""
    root, previous, removed_root = _dirs(server)
    os.makedirs(previous, exist_ok=True)
    dest = os.path.join(root, mid)
    prev = os.path.join(previous, mid)
    had = os.path.isdir(dest)
    if had:
        if os.path.isdir(prev):
            shutil.rmtree(prev)
        os.replace(dest, prev)
    try:
        os.replace(staged, dest)
    except OSError:
        if had:
            os.replace(prev, dest)
        raise
    removed = os.path.join(removed_root, mid)
    if os.path.isdir(removed):
        shutil.rmtree(removed, ignore_errors=True)


def _move_aside(mid, server=False):
    """Installed -> .removed/<id>. False when it was not installed."""
    root, _previous, removed_root = _dirs(server)
    dest = os.path.join(root, mid)
    if not os.path.isdir(dest):
        return False
    os.makedirs(removed_root, exist_ok=True)
    target = os.path.join(removed_root, mid)
    if os.path.isdir(target):
        shutil.rmtree(target)
    os.replace(dest, target)
    return True


def _stage(mid, blobs, server=False):
    """Write {relative path: bytes} into a fresh staging folder next to the installed modules; return its path."""
    staged = os.path.join(_dirs(server)[0], ".staging-%s-%d" % (mid, os.getpid()))
    if os.path.isdir(staged):
        shutil.rmtree(staged)
    for rel, data in blobs.items():
        path = os.path.join(staged, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    return staged


def _place(mid, blobs):
    """Put a module's files in place now: server/ and setup/ (with a copy of module.json) under SERVER_INSTALL_DIR, the
    rest under INSTALL_DIR; a version without server files takes an older version's server part away. Both halves
    are written out before either is swapped in, and when the second swap fails the first is undone: a failure
    leaves the module as it was."""
    client = {k: v for k, v in blobs.items() if not server_side(k)}
    server = {k: v for k, v in blobs.items() if server_side(k)}
    root, previous, removed_root = _dirs(server=True)
    dest, prev, gone = (os.path.join(d, mid) for d in (root, previous, removed_root))
    staged = []
    try:
        os.makedirs(INSTALL_DIR, exist_ok=True)
        staged.append(_stage(mid, client))
        if server:
            server["module.json"] = blobs["module.json"]
            os.makedirs(SERVER_INSTALL_DIR, exist_ok=True)
            staged.append(_stage(mid, server, server=True))
        had_server = os.path.isdir(dest)
        if server:
            _swap_in(mid, staged[1], server=True)
        elif had_server:
            _move_aside(mid, server=True)
        try:
            _swap_in(mid, staged[0])
        except OSError:
            if server:                       # the browser half did not go in: the server half goes back
                shutil.rmtree(dest, ignore_errors=True)
                if had_server:
                    os.replace(prev, dest)
            elif had_server:
                os.replace(gone, dest)
            raise
    except OSError as e:
        for path in staged:
            shutil.rmtree(path, ignore_errors=True)
        raise ModuleError("%s could not be put in place (%s); it is as it was before" % (mid, e))


# ---- what waits for the next server start -------------------------------------------------------------------------
def _pending_dir(mid=None):
    root = os.path.join(SERVER_INSTALL_DIR, ".pending")
    return os.path.join(root, mid) if mid else root


def pending():
    """{id: {"action": "install" | "remove", "version", "server"}} of what waits for the next server start
    ("server": the waiting version has a server part; "setup_error": its setup failed, and it is not tried again
    before somebody asks for it, see retry_setup). An entry that cannot be read has action "broken"."""
    out = {}
    root = _pending_dir()
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return out
    for name in names:
        if name.startswith(".") or not ID_RE.match(name):
            continue
        try:
            with open(os.path.join(root, name, "pending.json"), encoding="utf-8") as f:
                p = json.load(f)
            if p.get("action") not in ("install", "remove"):
                raise ValueError("unknown action")
            out[name] = {"action": p["action"], "version": p.get("version"), "server": bool(p.get("server"))}
            if p.get("setup_error"):
                out[name]["setup_error"] = str(p["setup_error"])
        except (OSError, ValueError, AttributeError) as e:
            out[name] = {"action": "broken", "version": None, "server": False, "error": str(e)}
    return out


def _pending_manifest(mid):
    """The manifest of a waiting install, or None."""
    try:
        return read_manifest(os.path.join(_pending_dir(mid), "files"), mid)
    except ModuleError:
        return None


def _write_pending(mid, info, blobs=None, wheels=None):
    """Make this what waits for <id> (replacing what waited before): pending.json and, for an install, the module's
    files under files/ and the folder of Python packages fetched for it as wheels/. Written to the side and renamed,
    so a half-written entry is never read."""
    root = _pending_dir()
    staged = os.path.join(root, ".staging-%s-%d" % (mid, os.getpid()))
    if os.path.isdir(staged):
        shutil.rmtree(staged)
    os.makedirs(staged)
    for rel, data in (blobs or {}).items():
        path = os.path.join(staged, "files", *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    with open(os.path.join(staged, "pending.json"), "w", encoding="utf-8") as f:
        json.dump(info, f)
    if wheels:
        os.replace(wheels, os.path.join(staged, "wheels"))
    dest = _pending_dir(mid)
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    os.replace(staged, dest)


def _clear_pending(mid):
    dest = _pending_dir(mid)
    if not os.path.isdir(dest):
        return False
    shutil.rmtree(dest, ignore_errors=True)
    return True


def _set_setup_error(mid, text):
    """Write (or with None: take away) the reason why a waiting install is not tried at the next start."""
    path = os.path.join(_pending_dir(mid), "pending.json")
    with open(path, encoding="utf-8") as f:
        info = json.load(f)
    info.pop("setup_error", None)
    if text:
        info["setup_error"] = text
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(info, f)
    os.replace(path + ".new", path)


def retry_setup(mid):
    """Try the failed setup of a waiting install again, at the next server start."""
    with _lock:
        if not pending().get(mid, {}).get("setup_error"):
            raise ModuleError("%s has no failed setup" % mid)
        try:
            _set_setup_error(mid, None)
        except (OSError, ValueError) as e:
            raise ModuleError("%s could not be marked for the next start (%s)" % (mid, e))


def held_back(mid, waits=None):
    """Why the next server start will not put this waiting install in place (None: it will): something is missing on
    the host, or its setup failed."""
    w = (pending() if waits is None else waits).get(mid)
    if not w or w["action"] != "install":
        return None
    if w.get("setup_error"):
        return "its setup failed: " + w["setup_error"]
    m = _pending_manifest(mid)
    return _host_problem(m, os.path.join(_pending_dir(mid), "files")) if m else None


def _host_problem(m, folder):
    state = module_setup.host_state(m, folder, SERVER_INSTALL_DIR, BASE_DIR)
    return module_setup.host_problem(m, state) if module_setup.blocks(state) else None


def unmet(mid, m):
    """Why an installed server part must not be loaded: something it needs is gone from this computer. None: fine."""
    lacks = module_setup.packages_lacking(m, BASE_DIR)
    return (_host_problem(m, os.path.join(SERVER_INSTALL_DIR, mid))
            or ("Python packages are missing (%s): install the module again" % ", ".join(lacks) if lacks else None))


def _others(mid):
    """The manifests of the other modules, installed or waiting; for an update that waits, both versions count."""
    found = [m for m in list(server_installed().values()) if "error" not in m] + list(_manifests().values())
    return [m for m in found if m["id"] != mid]


def apply_pending():
    """Put in place what waits (see above). For server.py's start-up only (module_host.Host.load_all), before any
    server part is imported; never while a server is running. Returns {id: None | error text}. An entry that cannot
    be applied is dropped with its error, and that module stays as it was. One that lacks something on the host, or
    whose setup failed, goes on waiting: the version it would replace stays in place and runs."""
    done = {}
    deadline = time.monotonic() + module_setup.START_BUDGET_S
    with _lock:
        for mid, p in pending().items():
            try:
                if p["action"] == "remove":
                    _move_aside(mid, server=True)
                    module_setup.forget(mid, SERVER_INSTALL_DIR)
                elif p["action"] == "install":
                    files = os.path.join(_pending_dir(mid), "files")
                    m = read_manifest(files, mid)
                    held = held_back(mid, {mid: p})
                    if held:
                        done[mid] = "it goes on waiting: " + held
                        continue
                    if m.get("needs") or m.get("setup"):
                        try:
                            # Written first: a setup that takes the server down with it is not started over and over.
                            _set_setup_error(mid, "it was interrupted")
                            module_setup.prepare(m, _others(mid), files, os.path.join(_pending_dir(mid), "wheels"),
                                                 SERVER_INSTALL_DIR, BASE_DIR, deadline)
                        except Exception as e:           # whatever it is, the server has to start
                            later = isinstance(e, module_setup.NoTimeLeft)
                            _set_setup_error(mid, None if later else str(e))
                            done[mid] = "it goes on waiting: %s%s" % ("" if later else "its setup failed: ", e)
                            continue
                    blobs = {}
                    for rel in m["files"]:
                        with open(os.path.join(files, *rel.split("/")), "rb") as f:
                            blobs[rel] = f.read()
                    _place(mid, blobs)
                else:
                    raise ModuleError("%s: what waited for it could not be read (%s)" % (mid, p.get("error")))
                done[mid] = None
            except (ModuleError, OSError) as e:
                done[mid] = str(e)
            _clear_pending(mid)
    return done


# ---- requirements -------------------------------------------------------------------------------------------------
def _manifests():
    """{id: manifest} of every module that is installed in some form - browser half, server part, or waiting to be
    installed - without the ones whose removal waits for the next start."""
    waits = pending()
    out = {}
    try:
        found = list(server_installed().items()) + list(installed().items())
    except OSError as e:
        raise ModuleError("the modules folders cannot be read (%s)" % e)
    for mid, m in found:
        if "error" not in m:
            out[mid] = m
    for mid, p in waits.items():
        if p["action"] == "install":
            m = _pending_manifest(mid)
            if m:
                out[mid] = m
        elif p["action"] == "remove":
            out.pop(mid, None)
    return out


def _install_blobs(mid, blobs, manifest):
    """An install or update. True: in place now (browser-only, and no server part to take away). False: it waits
    for the next server start; a second install before that replaces the first."""
    lacks = sorted(set(manifest.get("requires", [])) - set(_manifests()))
    if lacks:
        raise MissingRequirement(mid, lacks)
    module_setup.check_files(manifest, blobs)
    wheels = _fetch_packages(mid, manifest)
    try:
        return _store_or_place(mid, blobs, manifest, wheels)
    finally:
        if wheels:
            shutil.rmtree(wheels, ignore_errors=True)            # moved away unless something failed


def _fetch_packages(mid, manifest):
    """The Python packages the module needs, downloaded into a folder beside what waits; None when it needs none. A
    conflict with what the server or another module uses stops the install here, with nothing changed."""
    if not module_setup.pins_of(manifest):
        return None
    try:
        os.makedirs(_pending_dir(), exist_ok=True)
        folder = tempfile.mkdtemp(prefix=".wheels-%s-" % mid, dir=_pending_dir())
    except OSError as e:
        raise ModuleError("%s could not be stored for the next start (%s)" % (mid, e))
    fetched = False
    try:
        fetched = module_setup.fetch_packages(manifest, _others(mid), SERVER_INSTALL_DIR, BASE_DIR, folder)
    finally:
        if not fetched:
            shutil.rmtree(folder, ignore_errors=True)
    return folder if fetched else None


def _store_or_place(mid, blobs, manifest, wheels):
    with _lock:
        if not has_server(manifest) and not os.path.isdir(os.path.join(SERVER_INSTALL_DIR, mid)):
            _clear_pending(mid)
            _place(mid, blobs)
            return True
        try:
            os.makedirs(_pending_dir(), exist_ok=True)
            _write_pending(mid, {"action": "install", "version": manifest["version"],
                                 "server": has_server(manifest)}, blobs, wheels)
        except OSError as e:
            raise ModuleError("%s could not be stored for the next start (%s)" % (mid, e))
        return False


def install_local(mid, source_dir=None):
    """Install (or reinstall) a module from a checkout's modules/<id>/. Returns its manifest. A module with server
    code is not in place after this: see pending()."""
    if not ID_RE.match(mid or ""):
        raise ModuleError("bad module id %r" % (mid,))
    src = os.path.join(source_dir or SOURCE_DIR, mid)
    m = read_manifest(src, mid)
    blobs, total = {}, 0
    for rel in m["files"]:
        try:
            with open(os.path.join(src, *rel.split("/")), "rb") as f:
                blobs[rel] = f.read(MAX_MODULE_BYTES + 1)
        except OSError as e:
            raise ModuleError("%s: %s is missing (%s)" % (mid, rel, e))
        total += len(blobs[rel])
        if total > MAX_MODULE_BYTES:
            raise ModuleError("%s: larger than %d MB" % (mid, MAX_MODULE_BYTES // 2 ** 20))
    _install_blobs(mid, blobs, m)
    return m


def remove(mid):
    """Uninstall. The browser half moves to .removed/<id> at once (installing again clears it), so the feature is
    gone from the pages. A server part that is in place is taken away at the next server start, like every change
    to server code; an install that only waited is dropped."""
    if not ID_RE.match(mid or ""):
        raise ModuleError("bad module id %r" % (mid,))
    needed_by = sorted(o for o, m in _manifests().items() if o != mid and mid in m.get("requires", []))
    if needed_by:
        raise ModuleError("%s is needed by %s: remove that first" % (mid, ", ".join(needed_by)))
    with _lock:
        waited = pending().get(mid)
        removal_waits = bool(waited and waited["action"] == "remove")
        try:
            had_client = _move_aside(mid)
            has_server_part = os.path.isdir(os.path.join(SERVER_INSTALL_DIR, mid))
            if not had_client and (not waited or removal_waits) and (not has_server_part or removal_waits):
                raise ModuleError("%s is not installed%s" % (
                    mid, " (its server part stops with the next server start)" if removal_waits else ""))
            _clear_pending(mid)
            if has_server_part:
                os.makedirs(_pending_dir(), exist_ok=True)
                _write_pending(mid, {"action": "remove", "version": None, "server": True})
            else:
                module_setup.forget(mid, SERVER_INSTALL_DIR)
        except OSError as e:
            raise ModuleError("%s could not be removed (%s)" % (mid, e))


# ---- the online repo --------------------------------------------------------------------------------------------
def online_source(force=False):
    """(address of the modules/ folder, what to call it) of the online repo now. Raises ModuleError."""
    if BASE_URL != MAIN_URL:
        return BASE_URL, BRANCH                   # the owner named an address
    import core_update                            # it imports this module where it needs it, too
    if core_update.stored_channel() != "release":
        return BASE_URL, BRANCH
    try:
        listing = core_update.check(force=force, channel="release")["list"]
    except core_update.UpdateError as e:
        raise ModuleError(str(e))
    if not listing:
        raise NoRelease()
    return core_update.BASE_URL.rstrip("/") + "/" + listing["commit"] + "/modules/", "release " + listing["version"]


def raw_url(path, base=None):
    return (base or BASE_URL).rstrip("/") + "/" + path


def _get(url, limit, timeout=20, too_big=None):
    req = urllib.request.Request(url, headers={"User-Agent": "atrihord-modules", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ModuleError(too_big or "%s is larger than allowed" % url)
    return data


def signature_fault(raw, sig_text, pubkey_hex=None):
    """None when the maintainer's key signed these bytes, else what is wrong (sig_text None: no signature file)."""
    key = pubkey_hex or PUBKEY_HEX
    if not re.fullmatch(r"[0-9a-f]{64}", key or ""):
        return "this server has no valid key to check it with, see MEDIA_MODULES_PUBKEY"
    if sig_text is None:
        return "it has no signature"
    try:
        sig = base64.b64decode(sig_text.strip(), validate=True)
    except ValueError:
        sig = b""
    if not atri_ed25519.verify(bytes.fromhex(key), raw, sig):
        return "its signature is not the maintainer's, so the list was changed after signing or signed with another key"
    return None


# What a person reads before installing from a list that is not signed: the CLI prints it, Settings -> Modules shows
# the same words (web_files/js/next-settings.js). The owner's wording.
UNSIGNED_WARNING = ("The upstream Github repository's module list is currently not properly signed. "
                    "The identity of the uploader is not verified. Proceed at your own risk.")


def check_index(raw, sig_text, pubkey_hex=None, unsigned_ok=False):
    """Verify the signature of the raw index bytes and validate its content; return the parsed index. Its
    "unsigned" is None for a list the maintainer's key signed. Any other list is refused, or with unsigned_ok
    returned with what is wrong with its signature there: install_online then wants a person's yes."""
    fault = signature_fault(raw, sig_text, pubkey_hex)
    if fault and not unsigned_ok:
        raise Unsigned(fault)
    try:
        idx = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise ModuleError("the module index is not JSON")
    if not isinstance(idx, dict) or idx.get("format") not in (1, 2) or not isinstance(idx.get("modules"), dict):
        raise ModuleError("unknown module index format")
    for mid, m in idx["modules"].items():
        check_manifest(m, mid)
        if idx["format"] == 1 and not legacy_ok(m):
            raise ModuleError("%s: more than .js files in a format 1 index (it belongs in %s)" % (mid, INDEX_NAME))
        hashes = m.get("sha256")
        sizes = m.get("sizes")
        if not isinstance(hashes, dict) or not isinstance(sizes, dict) or set(hashes) != set(m["files"]) or set(sizes) != set(m["files"]):
            raise ModuleError("%s: the index lacks hashes or sizes" % mid)
        for f in m["files"]:
            if not re.fullmatch(r"[0-9a-f]{64}", str(hashes[f])) or not isinstance(sizes[f], int) or not 0 <= sizes[f] <= MAX_MODULE_BYTES:
                raise ModuleError("%s: bad hash or size for %s" % (mid, f))
            if f.startswith(module_setup.SETUP_PREFIX) and sizes[f] > module_setup.MAX_SCRIPT_BYTES:
                raise ModuleError("%s: %s is larger than %d KB" % (mid, f, module_setup.MAX_SCRIPT_BYTES // 1024))
        if sum(sizes.values()) > MAX_MODULE_BYTES:
            raise ModuleError("%s: larger than %d MB" % (mid, MAX_MODULE_BYTES // 2 ** 20))
    idx["unsigned"] = fault                      # never what the list says of itself
    return idx


def online_index(force=False):
    """The online index (cached for INDEX_TTL seconds), its content checked. index["unsigned"] is None when the
    maintainer's key signed it, else what is wrong with the signature. Raises ModuleError when it cannot be had."""
    now = time.time()
    base, called = online_source(force)
    known = _index_cache["index"]
    if not force and known is not None and known["base"] == base and now - _index_cache["at"] < INDEX_TTL:
        return known
    try:
        name = INDEX_NAME
        try:
            raw = _get(raw_url(name, base), MAX_INDEX_BYTES)
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            name = LEGACY_INDEX_NAME              # a repo that has not published a format 2 index (yet)
            raw = _get(raw_url(name, base), MAX_INDEX_BYTES)
        try:
            sig = _get(raw_url(name + ".sig", base), 1024).decode("ascii", "replace")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            sig = None                            # a list that was published without a signature
        idx = check_index(raw, sig, unsigned_ok=True)
        idx.update(base=base, called=called)      # never what the list says of itself; its files come from there too
    except ModuleError as e:
        _index_cache.update(at=now, error=str(e))
        raise
    except Exception as e:                       # network, HTTP errors
        _index_cache.update(at=now, error="the online repo could not be reached (%s)" % e)
        raise ModuleError(_index_cache["error"])
    _index_cache.update(at=now, index=idx, error=None)
    return idx


def _signed_or_wanted(idx, unsigned_ok):
    if idx.get("unsigned") and not unsigned_ok:
        raise Unsigned(idx["unsigned"])


def install_online(mid, index=None, unsigned_ok=False):
    """Install or update a module from the online repo. Every file must match the index, and the index must be
    signed by the maintainer's key: from any other list (index["unsigned"]) this raises Unsigned, unless
    unsigned_ok says that the person who asked has seen the warning and wants it. The result's "unsigned" is what
    was wrong with the signature of the list it came from, None for a signed one."""
    if not ID_RE.match(mid or ""):
        raise ModuleError("bad module id %r" % (mid,))
    idx = index or online_index()
    _signed_or_wanted(idx, unsigned_ok)
    m = idx["modules"].get(mid)
    if not m:
        raise ModuleError("%s is not in the online repo" % mid)
    blobs = {}
    for attempt in (0, 1):
        try:
            for rel in m["files"]:
                data = _get(raw_url("%s/%s" % (mid, rel), idx.get("base")), m["sizes"][rel], timeout=60,
                            too_big="%s/%s does not match the index (larger)" % (mid, rel))
                if len(data) != m["sizes"][rel] or hashlib.sha256(data).hexdigest() != m["sha256"][rel]:
                    raise ModuleError("%s/%s does not match the index" % (mid, rel))
                blobs[rel] = data
            break
        except ModuleError:
            # the branch may have moved between reading the index and the files: read both once more
            if attempt or index is not None:
                raise
            idx = online_index(force=True)
            _signed_or_wanted(idx, unsigned_ok)      # the list that is there now may be another one
            m = idx["modules"].get(mid)
            if not m:
                raise ModuleError("%s is no longer in the online repo" % mid)
            blobs = {}
        except Exception as e:
            raise ModuleError("download of %s failed (%s)" % (mid, e))
    try:
        manifest = check_manifest(json.loads(blobs["module.json"].decode("utf-8")), mid)
    except ValueError:
        raise ModuleError("%s: its module.json is not JSON" % mid)
    if manifest["files"] != m["files"] or manifest["version"] != m["version"]:
        raise ModuleError("%s: its module.json and the index list different files or versions" % mid)
    _install_blobs(mid, blobs, manifest)
    return dict({k: m[k] for k in ("id", "name", "version", "description", "files")}, unsigned=idx.get("unsigned"))


# ---- setup --------------------------------------------------------------------------------------------------------
def _setup_of(mid, waits):
    """(manifest, folder with its setup/) of the version that waits, else of the one in place; None without either."""
    if waits.get(mid, {}).get("action") == "install":
        m, folder = _pending_manifest(mid), os.path.join(_pending_dir(mid), "files")
    else:
        m, folder = server_installed().get(mid), os.path.join(SERVER_INSTALL_DIR, mid)
    return (m, folder) if m and "error" not in m else None


def _needs_row(mid, waits, offered):
    """overview(): what the version that waits, runs or is offered needs on this computer (module_setup.summary)."""
    m, folder = _setup_of(mid, waits) or (offered, None)
    row = module_setup.summary(m, folder, SERVER_INSTALL_DIR, BASE_DIR) if m else None
    error = waits.get(mid, {}).get("setup_error")
    if row is None and not error:
        return None
    return dict(row or {}, error=error, log=module_setup.log_tail(mid, SERVER_INSTALL_DIR) if error else "")


def _worker_row(m):
    """overview(): the worker features a manifest names, or None."""
    row = {"needs": list(m.get("worker", [])), "extra": list(m.get("worker_extra", []))} if "error" not in m else {}
    return row if any(row.values()) else None


def stays_after_removal(mid):
    """What removing this module leaves on the computer, for the person who removes it."""
    found = _setup_of(mid, pending())
    try:
        return module_setup.stays(found[0], _others(mid), found[1], SERVER_INSTALL_DIR, BASE_DIR) if found else ""
    except (ModuleError, OSError):                   # never in the way of removing it
        return ""


def _published(m, digest):
    """What the signed index says about the root script a person is about to run."""
    try:
        idx = online_index()
    except ModuleError as err:
        return "Not compared with the signed list online: %s" % err
    if idx.get("unsigned"):                      # a list anybody may have written says nothing about a script
        return "Not compared with the list online: that list is not signed (%s)." % idx["unsigned"]
    e = idx["modules"].get(m["id"]) or {}
    if e.get("version") != m["version"]:
        return "The signed list online has %s of this module: not compared." % (
            "version %s" % e["version"] if e else "no version")
    if e["sha256"].get(module_setup.ROOT_SCRIPT) == digest:
        return "It is the script of version %s in the signed list online." % m["version"]
    return "WARNING: IT IS NOT the script of version %s in the signed list online." % m["version"]


def setup(ids=(), print_only=False, again=False):
    """`module_manager.py setup`: what only root can supply, for these modules or for all. The exit code."""
    try:
        os.listdir(SERVER_INSTALL_DIR)
    except FileNotFoundError:
        pass                                     # no module with server code yet
    except OSError as e:                         # else it would look as if nothing were needed
        raise ModuleError("your account cannot read what is installed (%s). As the server's user, with --print, this "
                          "shows the commands to type" % e)
    waits = pending()
    for mid in ids:
        if not ID_RE.match(mid) or not _setup_of(mid, waits):
            raise ModuleError("%s is not installed (or has no server code): install it first" % mid)
    found = [_setup_of(mid, waits) for mid in (ids or sorted(set(waits) | set(server_installed())))]
    return module_setup.run_setup([f for f in found if f], SERVER_INSTALL_DIR, BASE_DIR, print_only, again, _published)


def overview(online=True):
    """What Settings -> Modules shows: every module that is installed in some form, waits for the next server start,
    or is available, merged by id."""
    try:
        inst = installed()
        srv = server_installed()
    except OSError as e:
        raise ModuleError("the modules folders cannot be read (%s)" % e)
    waits = pending()
    idx, error, no_release = None, None, False
    if online:
        try:
            idx = online_index()
        except NoRelease:
            no_release = True                     # no fault: this server's own modules/ folder has them meanwhile
        except ModuleError as e:
            error = str(e)
    avail = (idx or {}).get("modules", {})
    local = {k: v for k, v in local_sources().items() if "error" not in v}
    rows = []
    for mid in sorted(set(inst) | set(avail) | set(local) | set(srv) | set(waits)):
        i, a, lo, sv, w = inst.get(mid), avail.get(mid), local.get(mid), srv.get(mid), waits.get(mid)
        good = [x for x in (i, sv) if x and "error" not in x]
        src = (good[0] if good else None) or a or lo or (_pending_manifest(mid) if w else None) or i or sv or {}
        waiting = w["version"] if w and w["action"] == "install" else None
        have = waiting or ((i or {}).get("version") if i and "error" not in i else None)
        target = a or lo                                     # what an Install or Update button would bring
        rows.append({
            "id": mid,
            "name": src.get("name", mid),
            "description": src.get("description", ""),
            "installed": (i or {}).get("version") if i else None,
            "broken": (i or {}).get("error") or (sv or {}).get("error"),
            "available": a["version"] if a else None,
            "local": lo["version"] if lo else None,           # in this server's checkout (modules/)
            "size": sum(a["sizes"].values()) if a else None,
            "update": bool(have and a and version_tuple(a["version"]) > version_tuple(have)),
            # carries code that runs on the server: the installed, the waiting or the offered version
            "server": any(has_server(x) for x in (i, sv, a, lo)) or bool(w and w["server"]),
            # ... and the offered version would be the first with server code
            "adds_server": bool(good and not sv and not (w and w["server"]) and not has_server(i) and has_server(target)),
            "server_installed": (sv or {}).get("version") if sv else None,   # the server part that is in place
            "pending": {"action": w["action"], "version": w["version"]} if w else None,   # waits for the next start
            # what it needs on this computer, and whether that keeps it from starting (module_setup.summary)
            "needs": _needs_row(mid, waits, target),
            "stays": stays_after_removal(mid),
            # what it needs from the GPU worker (worker_features.add says what of it is there)
            "worker": _worker_row((_pending_manifest(mid) if waiting else None) or src),
        })
    # "unsigned": what is wrong with the signature of the online list (None: signed, or no list); an install from
    # such a list wants a yes from the person who asks for it
    # "branch": the branch or release the online list is of, None without one; "no_release": the channel is "release"
    # and there is none yet
    return {"modules": rows, "online_error": error, "no_release": no_release, "repo": REPO, "branch": (idx or {}).get("called"),
            "unsigned": (idx or {}).get("unsigned")}


# ---- CLI --------------------------------------------------------------------------------------------------------
WAITS = "%s %s: it has server code and is put in place when the server starts next (restart it)"


def _say_held_back(mid):
    held = held_back(mid)
    if held:
        print("  %s\n  see: python3 module_manager.py setup %s" % (held, mid))


def _lacks_from(mid, others, args):
    """The modules of `others` that <id> needs and that are not installed yet (for the install order)."""
    try:
        m = online_index()["modules"].get(mid) if args.online else read_manifest(os.path.join(args.source or SOURCE_DIR, mid), mid)
    except ModuleError:
        return []
    have = _manifests()
    return [r for r in (m or {}).get("requires", []) if r in others and r not in have]


def _unsigned_wanted(args):
    """Before an install from the online repo: False when its list is signed. For any other list the warning is
    printed, and this is True only with the person's yes: --unsigned, or "yes" typed at a terminal."""
    why = online_index().get("unsigned")
    if not why:
        return False
    print("WARNING: " + UNSIGNED_WARNING, file=sys.stderr)
    if args.unsigned:
        return True
    if sys.stdin is not None and sys.stdin.isatty():
        try:
            answer = input("Install anyway? Type yes: ")
        except EOFError:
            answer = ""
        if answer.strip().lower() == "yes":
            return True
        raise ModuleError("nothing was installed")
    raise ModuleError("nothing was installed. To install anyway, add --unsigned")


NOT_VERIFIED = "  %s: not verified"


def _wrong_user(argv):
    """The command to use instead when somebody else than the owner of AtriHord's folder would write in it: files with
    another owner are files the server cannot replace at its next update. None: go on. (--as-me: a container in which
    the server runs as root on a folder that belongs to somebody else.)"""
    if not hasattr(os, "geteuid") or os.stat(BASE_DIR).st_uid == os.geteuid():
        return None
    return "cd %s && sudo -u %s %s" % (shlex.quote(BASE_DIR), shlex.quote(module_setup.owner_of(BASE_DIR)[0]),
                                       shlex.join([module_setup.python(BASE_DIR), "module_manager.py"] + list(argv)))


def _main(argv):
    ap = argparse.ArgumentParser(prog="module_manager.py", description="Optional AtriHord modules.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list", help="installed modules (and with --online the ones in the online repo)")
    p.add_argument("--online", action="store_true")
    p.add_argument("--json", action="store_true", help="machine-readable (install.sh reads it)")
    p = sub.add_parser("install", help="install modules (default: from this checkout)")
    p.add_argument("ids", nargs="+")
    p.add_argument("--online", action="store_true", help="from the online repo instead of this checkout")
    p.add_argument("--from", dest="source", default=None, help="another checkout's modules/ folder")
    p = sub.add_parser("update", help="update from the online repo")
    p.add_argument("ids", nargs="*")
    p.add_argument("--all", action="store_true")
    for cmd in ("install", "update"):
        sub.choices[cmd].add_argument("--unsigned", action="store_true",
                                      help="also install from an online list that the maintainer's key did not sign")
    p = sub.add_parser("remove", help="uninstall (kept in web_files/js/modules/.removed/)")
    p.add_argument("ids", nargs="+")
    for cmd in ("install", "update", "remove"):
        sub.choices[cmd].add_argument("--as-me", action="store_true",
                                      help="the server runs as this account, although the folder is not its own")
    p = sub.add_parser("setup", help="supply what modules need from root on this computer (asks, and uses sudo)")
    p.add_argument("ids", nargs="*")
    p.add_argument("--print", dest="print_only", action="store_true", help="only show what is missing and the commands")
    p.add_argument("--again", action="store_true", help="also offer root scripts that have run already")
    a = ap.parse_args(argv)
    try:
        if a.cmd in ("install", "update", "remove"):
            instead = None if a.as_me else _wrong_user(argv)
            if instead:
                raise ModuleError("AtriHord's folder belongs to another account, and so must what is installed there. "
                                  "Use this instead:\n    " + instead)
        if a.cmd == "setup":
            return setup(a.ids, a.print_only, a.again)
        if a.cmd == "list":
            if a.json:
                local = local_sources()
                print(json.dumps({"installed": installed(), "local": local}, indent=1))
                return 0
            ov = overview(online=a.online)
            for mid, m in local_sources().items():
                if not any(r["id"] == mid for r in ov["modules"]):
                    ov["modules"].append({"id": mid, "name": m.get("name", mid), "installed": None, "available": None,
                                          "description": m.get("description", ""), "update": False, "broken": m.get("error"),
                                          "pending": None})
            for r in ov["modules"]:
                state = ("installed %s" % r["installed"]) if r["installed"] else "not installed"
                if r.get("pending"):
                    state += (", removal" if r["pending"]["action"] == "remove" else ", %s" % r["pending"]["version"]) \
                        + " waits for the next server start"
                needs = r.get("needs") or {}
                if needs.get("error"):
                    state += ", its setup failed: " + needs["error"]
                elif needs.get("blocked") and (r["installed"] or r.get("pending")):
                    state += ", needs setup on the host (module_manager.py setup %s)" % r["id"]
                if r.get("broken"):
                    state = "BROKEN: " + r["broken"]
                extra = " (online: %s%s)" % (r["available"], ", update available" if r["update"] else "") if r.get("available") else ""
                print("%-14s %-34s %s%s" % (r["id"], r["name"], state, extra))
            if ov["online_error"]:
                print("online repo: " + ov["online_error"], file=sys.stderr)
            if ov["no_release"]:
                print("online repo: no release has been published yet. Install from this checkout, without --online.")
            if ov.get("unsigned"):
                print("WARNING: " + UNSIGNED_WARNING, file=sys.stderr)
            return 0
        if a.cmd == "install":
            todo = list(dict.fromkeys(a.ids))
            unsigned_ok = _unsigned_wanted(a) if a.online else False
            while todo:                       # a module that needs another one of the list goes after it
                mid = next((x for x in todo if not _lacks_from(x, todo, a)), todo[0])
                todo.remove(mid)
                m = install_online(mid, unsigned_ok=unsigned_ok) if a.online else install_local(mid, a.source)
                print((WAITS if mid in pending() else "installed %s %s") % (mid, m["version"]))
                if a.online and m.get("unsigned"):
                    print(NOT_VERIFIED % mid)
                _say_held_back(mid)
            return 0
        if a.cmd == "update":
            ids = [r["id"] for r in overview()["modules"] if r["update"]] if a.all else a.ids
            if not ids:
                print("nothing to update")
            unsigned_ok = _unsigned_wanted(a) if ids else False
            for mid in ids:
                m = install_online(mid, unsigned_ok=unsigned_ok)
                print((WAITS if mid in pending() else "updated %s to %s") % (mid, m["version"]))
                if m.get("unsigned"):
                    print(NOT_VERIFIED % mid)
                _say_held_back(mid)
            return 0
        if a.cmd == "remove":
            for mid in a.ids:
                stays = stays_after_removal(mid)
                remove(mid)
                print("removed %s%s" % (mid, ": its server part stops when the server starts next (restart it)"
                                        if mid in pending() else ""))
                if stays:
                    print("  " + stays)
            return 0
    except ModuleError as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
