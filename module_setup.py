"""What an optional module needs on the host, and how it gets there (SERVER_MODULES_PLAN.md, "What a module needs on
the host"). module_manager.py and module_host.py use this file; people use `module_manager.py setup`.

In module.json, for modules with server code only:

    "needs": {"programs": {"smbd": {"apt": "samba"},
                           "deno": {"hint": "deno 2.3 or newer, https://deno.com", "optional": "all YouTube formats"}},
              "pip": ["name==1.2.3"]}
    "setup": {"user": true,                              setup/user.py, run as the server's own user
              "root": {"does": "...", "undo": "..."}}    setup/root.sh, run by a person through sudo

Who does what:
- Python packages are resolved and downloaded when the module is installed (fetch_packages) and installed without the
  network at the next server start (install_packages), before the module is put in place. pip gets everything the venv
  holds as constraints, so a module can add packages but never change one the server or another module uses.
- setup/user.py runs at that start too (run_user_script), with a time limit: the site is down meanwhile. A large
  download belongs into a thread of the module, not here.
- Programs and setup/root.sh need root. THE SERVER NEVER RUNS sudo, and nothing here does except run_setup(), which is
  the command `module_manager.py setup` and needs a person at a terminal. Settings only shows the command to type.
  A click in a web page must not be able to become root.

What that does not protect against: the server parts of modules run as the server's user, who may write this file. A
malicious one could make run_setup() show one script and run another. A root script is therefore trusted like
anything a person runs with sudo, and the person is told so before it runs (ROOT_WARNING).
"""
import hashlib
import importlib
import importlib.metadata
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

SETUP_PREFIX = "setup/"
USER_SCRIPT = "setup/user.py"
ROOT_SCRIPT = "setup/root.sh"
MAX_SCRIPT_BYTES = 64 * 1024          # one argument of a Linux command holds less than 128 KB, and root.sh is one
MAX_NEEDS = 16

PROGRAM_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}")
# Debian's own rule, without a "-" at the end: `apt-get install name-` REMOVES the package, even after "--".
APT_RE = re.compile(r"[a-z0-9][a-z0-9+.-]{0,98}[a-z0-9+]")
PIP_RE = re.compile(r"([A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?)==([0-9][A-Za-z0-9.]{0,48})")

# The service's PATH has no sbin folder, where Debian puts daemons such as smbd.
SBIN = ("/usr/local/sbin", "/usr/sbin", "/sbin")
# One file per module whose setup/root.sh succeeded on this computer, written by root in the same sudo run. A folder of
# its own directly below /var/lib, where only root can create anything.
ROOT_STATE_DIR = "/var/lib/atrihord-setup"

DOWNLOAD_S = 120                      # at install time, the server goes on meanwhile
STEP_S = 120                          # one step at server start ...
START_BUDGET_S = 150                  # ... and all of them together: safe_restart.py gives up on a start after 180 s

IN_SERVER = False                     # module_host.Host.load_all sets it: this process's PATH is the server's

ROOT_WARNING = """\
This script will run as root and can change anything on this computer. Run it only if you trust the module's author.
AtriHord shows it to you, and code of an installed module could change what AtriHord shows. If in doubt, compare it
with the module's setup/root.sh in the repository, on another computer."""

# $1 script, $2 its hash, $3 stamp name, $4 the server's user, $5 AtriHord's folder, $6 ROOT_STATE_DIR. The stamp is
# written only when the script ended with 0.
_ROOT_WRAPPER = ('set -eu; /bin/bash -c "$1" module-setup "$4" "$5"; '
                 'install -d -m 755 "$6"; printf "%s\\n" "$2" > "$6/$3"')


class ModuleError(Exception):
    """Anything that stops an operation; the message is meant for the person who asked."""


class NoTimeLeft(ModuleError):
    """This start has used up its time for setup; the module goes on waiting and is tried at the next one."""


# ---- module.json ------------------------------------------------------------------------------------------------
def _line(value, limit=200):
    """One line of text that a terminal shows as it is (no control or text-direction characters)."""
    return isinstance(value, str) and 0 < len(value.strip()) and len(value) <= limit and value.isprintable()


def norm(name):
    """pip's normal form of a package name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def apt_names(program):
    apt = program.get("apt", [])
    return [apt] if isinstance(apt, str) else list(apt)


def check_manifest(m, has_server):
    """The "needs" and "setup" parts of a module.json whose file list is already checked. Raises ModuleError."""
    mid, files = m["id"], m["files"]
    scripts = {f for f in files if f.startswith(SETUP_PREFIX)}
    if scripts - {USER_SCRIPT, ROOT_SCRIPT}:
        raise ModuleError("%s: setup/ holds only user.py and root.sh" % mid)
    if ("needs" in m or "setup" in m or scripts) and not has_server:
        raise ModuleError("%s: only a module with server code can have needs or a setup" % mid)

    needs = m.get("needs", {})
    if not isinstance(needs, dict) or set(needs) - {"programs", "pip"}:
        raise ModuleError("%s: needs holds only programs and pip" % mid)
    programs = needs.get("programs", {})
    if not isinstance(programs, dict) or len(programs) > MAX_NEEDS:
        raise ModuleError("%s: bad needs.programs" % mid)
    for name, p in programs.items():
        if not PROGRAM_RE.fullmatch(name):
            raise ModuleError("%s: bad program name %r" % (mid, name))
        if not isinstance(p, dict) or set(p) - {"apt", "hint", "optional"}:
            raise ModuleError("%s: %s holds only apt, hint and optional" % (mid, name))
        if "apt" in p:
            apt = [p["apt"]] if isinstance(p["apt"], str) else p["apt"]
            if (not isinstance(apt, list) or not 1 <= len(apt) <= 4
                    or any(not isinstance(a, str) or not APT_RE.fullmatch(a) for a in apt)):
                raise ModuleError("%s: bad apt package for %s: %r" % (mid, name, p["apt"]))
        elif "hint" not in p:
            raise ModuleError("%s: %s needs an apt package or a hint where to get it" % (mid, name))
        for k in ("hint", "optional"):
            if k in p and not _line(p[k]):
                raise ModuleError("%s: bad %s for %s" % (mid, k, name))
        if "http://" in p.get("hint", ""):
            raise ModuleError("%s: the hint for %s must name an https:// address" % (mid, name))
    pins = needs.get("pip", [])
    if (not isinstance(pins, list) or len(pins) > MAX_NEEDS
            or any(not isinstance(x, str) or not PIP_RE.fullmatch(x) for x in pins)):
        raise ModuleError("%s: needs.pip must list exact versions (name==1.2.3)" % mid)
    if len(pins_of(m)) != len(pins):
        raise ModuleError("%s: needs.pip names a package twice" % mid)

    setup = m.get("setup", {})
    if not isinstance(setup, dict) or set(setup) - {"user", "root"}:
        raise ModuleError("%s: setup holds only user and root" % mid)
    if "user" in setup and setup["user"] is not True:
        raise ModuleError("%s: setup.user can only be true" % mid)
    if "root" in setup:
        root = setup["root"]
        if (not isinstance(root, dict) or set(root) - {"does", "undo"} or not _line(root.get("does"), 300)
                or ("undo" in root and not _line(root["undo"], 300))):
            raise ModuleError("%s: setup.root says in one line each what it does and how to undo it" % mid)
    for key, script in (("user", USER_SCRIPT), ("root", ROOT_SCRIPT)):
        if (key in setup) != (script in scripts):
            raise ModuleError("%s: setup.%s and the file %s belong together" % (mid, key, script))


def check_root_script(mid, data):
    """The text of a setup/root.sh, or ModuleError: a person has to be able to read all of it on a terminal, so no
    character may hide or reorder what is there."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ModuleError("%s: %s is not UTF-8 text" % (mid, ROOT_SCRIPT))
    if len(data) > MAX_SCRIPT_BYTES or not text.strip():
        raise ModuleError("%s: %s is empty or larger than %d KB" % (mid, ROOT_SCRIPT, MAX_SCRIPT_BYTES // 1024))
    for n, line in enumerate(text.split("\n"), 1):
        if not line.replace("\t", " ").isprintable():
            raise ModuleError("%s: line %d of %s holds a character that a terminal does not show as it is "
                              "(or a CR line end)" % (mid, n, ROOT_SCRIPT))
    return text


def check_files(m, blobs):
    """The setup scripts among a module's files, before anything is stored."""
    for rel in (USER_SCRIPT, ROOT_SCRIPT):
        if len(blobs.get(rel, b"")) > MAX_SCRIPT_BYTES:
            raise ModuleError("%s: %s is larger than %d KB" % (m["id"], rel, MAX_SCRIPT_BYTES // 1024))
    if ROOT_SCRIPT in blobs:
        check_root_script(m["id"], blobs[ROOT_SCRIPT])


def pins_of(m):
    """{normal name: (name as written, version)} of needs.pip."""
    out = {}
    for pin in ((m or {}).get("needs") or {}).get("pip", ()):
        name, version = PIP_RE.fullmatch(pin).groups()
        out[norm(name)] = (name, version)
    return out


# ---- finding programs ---------------------------------------------------------------------------------------------
def _state_dir(server_dir):
    return os.path.join(server_dir, ".setup")


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def owner_of(folder):
    """(user name, home folder) of a folder's owner; (None, None) where there is no such thing (Windows)."""
    try:
        import pwd
        uid = os.stat(folder).st_uid
    except (ImportError, OSError):
        return None, None
    try:
        entry = pwd.getpwuid(uid)
        return entry.pw_name, entry.pw_dir
    except KeyError:                  # a container: the number has no name here
        return "#%d" % uid, None


def remember_path(server_dir):
    """Called by the starting server: a terminal has another PATH, and `module_manager.py setup` must look for a
    program where the server will."""
    path = os.path.join(_state_dir(server_dir), "server.json")
    now = {"path": os.environ.get("PATH", "")}
    if _read_json(path) != now:
        _write_json(path, now)


def search_path(server_dir, base_dir):
    """The folders in which the server finds programs, sbin included. In the server: its own PATH. Elsewhere: the PATH
    it had at its last start, and before its first start the one of deploy/atrihord.service."""
    if IN_SERVER:
        path = os.environ.get("PATH", "")
    else:
        path = _read_json(os.path.join(_state_dir(server_dir), "server.json")).get("path")
    if isinstance(path, str) and path:
        folders = path.split(os.pathsep)
    else:
        home = owner_of(base_dir)[1]
        folders = ([os.path.join(base_dir, "venv", "bin")] + ([os.path.join(home, ".deno", "bin")] if home else [])
                   + ["/usr/local/bin", "/usr/bin", "/bin"])
    return list(dict.fromkeys([f for f in folders if os.path.isabs(f)] + list(SBIN)))


def find_program(name, folders):
    return shutil.which(name, path=os.pathsep.join(folders))


def hidden_folders(folders):
    """The folders this account may not look into (the home of the server's user, seen by another account)."""
    out = []
    for f in folders:
        try:
            os.listdir(f)
        except PermissionError:
            out.append(f)
        except OSError:
            pass
    return out


# ---- what is missing ----------------------------------------------------------------------------------------------
def _stamp_name(mid, base_dir):
    """The setup may depend on the folder and the user it was run for, so another one asks again."""
    base = os.path.realpath(base_dir)
    return "%s.%s" % (mid, hashlib.sha256(("%s\0%s" % (base, owner_of(base)[0])).encode()).hexdigest()[:12])


def root_done(mid, script_hash, base_dir):
    """Did exactly this setup/root.sh succeed on this computer?"""
    try:
        with open(os.path.join(ROOT_STATE_DIR, _stamp_name(mid, base_dir)), encoding="ascii") as f:
            return f.read(200).strip() == script_hash
    except (OSError, ValueError):
        return False


def file_hash(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read(MAX_SCRIPT_BYTES + 1)).hexdigest()


def describe(name, p):
    how = [("Debian package %s" % " ".join(apt_names(p)))] if "apt" in p else []
    return "%s (%s)" % (name, "; ".join(how + ([p["hint"]] if "hint" in p else [])))


def host_state(m, folder, server_dir, base_dir):
    """What only a person at the host can supply for this manifest: {"missing": {program: entry}, "optional": the same
    for what the module can do without, "root": the root script still has to run}. folder: where the module's setup/
    is; None: it is not on this computer yet, so its root script counts as not run."""
    folders = search_path(server_dir, base_dir)
    out = {"missing": {}, "optional": {}, "root": False}
    for name, p in ((m.get("needs") or {}).get("programs") or {}).items():
        if not find_program(name, folders):
            out["optional" if "optional" in p else "missing"][name] = p
    if (m.get("setup") or {}).get("root"):
        try:
            out["root"] = folder is None or not root_done(
                m["id"], file_hash(os.path.join(folder, *ROOT_SCRIPT.split("/"))), base_dir)
        except OSError:
            out["root"] = True
    return out


def blocks(state):
    return bool(state["missing"] or state["root"])


def host_problem(m, state):
    """One sentence for a module that cannot run before somebody did something on the host."""
    parts = []
    if state["missing"]:
        parts.append("missing: " + ", ".join(describe(n, p) for n, p in state["missing"].items()))
    if state["root"]:
        parts.append("its root script has not run here (%s)" % m["setup"]["root"]["does"])
    return "needs setup on the host: " + "; ".join(parts)


def commands(m, state, base_dir):
    """The lines a person types on the host. Packages get a plain apt command: it can be judged by reading it, and no
    file that the server's user may write has a part in it."""
    out = []
    apt = sorted({a for p in state["missing"].values() for a in apt_names(p)})
    if apt and shutil.which("apt-get"):
        out.append("sudo apt-get install --no-remove -- " + " ".join(apt))
    if state["root"]:
        out.append("cd %s && python3 module_manager.py setup %s" % (shlex.quote(os.path.realpath(base_dir)), m["id"]))
    return out


def summary(m, folder, server_dir, base_dir):
    """What Settings -> Modules shows of a module's needs, or None when it has none."""
    if not (m.get("needs") or m.get("setup")):
        return None
    state = host_state(m, folder, server_dir, base_dir)
    return {"missing": [describe(n, p) for n, p in state["missing"].items()],
            "optional": ["%s, for %s" % (describe(n, p), p["optional"]) for n, p in state["optional"].items()],
            "root": m["setup"]["root"]["does"] if state["root"] else None,
            "pip": ["%s %s" % p for p in pins_of(m).values()],
            "user": bool((m.get("setup") or {}).get("user")),
            "blocked": blocks(state),
            # nothing installed yet: `setup <id>` would not find it
            "commands": commands(m, state if folder else dict(state, root=False), base_dir)}


def stays(m, others, folder, server_dir, base_dir):
    """What removing a module leaves on the computer and AtriHord does not undo, as one text ("" when nothing). Only
    what is really there: a module that still waits for its setup leaves nothing."""
    state = host_state(m, folder, server_dir, base_dir)
    absent = set(state["missing"]) | set(state["optional"])
    lacking = {norm(x.split("==")[0]) for x in packages_lacking(m, base_dir)}
    pins = [v[0] for k, v in pins_of(m).items() if k not in lacking and not any(k in pins_of(o) for o in others)]
    used = {n for o in others for n in ((o.get("needs") or {}).get("programs") or {})}
    programs = [describe(n, p) for n, p in ((m.get("needs") or {}).get("programs") or {}).items()
                if n not in used and n not in absent and "apt" in p]
    out = []
    if pins:
        out.append("Python packages of this module stay installed: %s." % ", ".join(pins))
    if programs:
        out.append("Programs it needed stay installed: %s." % ", ".join(programs))
    root = (m.get("setup") or {}).get("root")
    if root and not state["root"]:
        out.append("What its root script did stays (%s)%s" % (root["does"], "; to undo it: %s" % root["undo"] if "undo" in root else "."))
    return " ".join(out)


# ---- Python packages ------------------------------------------------------------------------------------------------
def python(base_dir):
    """The Python the server runs with. `python3 module_manager.py` is the system's: then the one of venv/ counts."""
    if sys.prefix != sys.base_prefix:
        return sys.executable
    for rel in (("venv", "bin", "python"), ("venv", "Scripts", "python.exe")):
        path = os.path.join(base_dir, *rel)
        if os.path.isfile(path):
            return path
    return sys.executable


def _pip(py, args, timeout):
    """Run pip; (ok, output). -I: nothing from the current folder or PYTHONPATH is imported."""
    try:
        r = subprocess.run([py, "-I", "-m", "pip", *args, "--disable-pip-version-check", "--no-input"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "ERROR: pip did not finish within %d seconds" % timeout
    except OSError as e:
        return False, "ERROR: pip could not be started (%s)" % e
    return r.returncode == 0, r.stdout.decode("utf-8", "replace")


def _pip_error(text):
    lines = [printable(x.strip()) for x in text.splitlines() if x.strip()]
    errors = [x for x in lines if x.startswith("ERROR:")][:2] or lines[-2:]
    why = [x for x in lines if " depends on " in x or x.startswith("The user requested")][:4]      # a conflict
    return "; ".join(errors + why)[:600] or "pip gave no reason"


def packages(py, timeout=60):
    """{normal name: (name, version)} of what is installed for this Python."""
    ok, text = _pip(py, ["list", "--format=freeze"], timeout)
    if not ok:
        raise ModuleError("the installed Python packages could not be listed: " + _pip_error(text))
    out = {}
    for line in text.splitlines():
        name, eq, version = line.strip().partition("==")
        if eq and re.fullmatch(r"[A-Za-z0-9._-]+", name) and re.fullmatch(r"[A-Za-z0-9.!+_-]+", version):
            out[norm(name)] = (name, version)
    return out


def packages_lacking(m, base_dir):
    """The entries of needs.pip that are not installed in exactly that version."""
    pins = pins_of(m)
    if not pins:
        return []
    py = python(base_dir)
    if py == sys.executable:
        importlib.invalidate_caches()
        have = {}
        for key, (name, _version) in pins.items():
            try:
                have[key] = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                pass
    else:
        have = {k: v[1] for k, v in packages(py).items()}
    return ["%s==%s" % v for k, v in pins.items() if have.get(k) != v[1]]


def _requirements(base_dir):
    try:
        with open(os.path.join(base_dir, "requirements.txt"), encoding="utf-8") as f:
            return {norm(re.match(r"[A-Za-z0-9._-]*", line.strip()).group()) for line in f}
    except OSError:
        return set()


def _owners_file(server_dir):
    return os.path.join(_state_dir(server_dir), "pip.json")


def _constraints(m, others, have, server_dir, base_dir):
    """The lines that hold every installed package at its version, without the ones that only this module (or a module
    that is gone) brought: those it may change."""
    owners = _read_json(_owners_file(server_dir))
    present = {o["id"] for o in others}
    core = _requirements(base_dir)
    free = {k for k, mids in owners.items() if k not in core and isinstance(mids, list) and not present & set(mids)}
    return ["%s==%s" % v for k, v in sorted(have.items()) if k not in free]


def fetch_packages(m, others, server_dir, base_dir, into):
    """Install time: download what needs.pip lacks, and what that needs, into the folder `into`; nothing is installed.
    False when everything is there already. Raises ModuleError for a conflict, before anything changed."""
    pins = pins_of(m)
    for o in others:
        for key, (name, version) in pins_of(o).items():
            if key in pins and pins[key][1] != version:
                raise ModuleError("%s needs %s %s, but the module %s needs %s" % (m["id"], name, pins[key][1], o["id"], version))
    if not pins:
        return False
    py = python(base_dir)
    have = packages(py)
    if all(k in have and have[k][1] == v[1] for k, v in pins.items()):
        return False
    with tempfile.TemporaryDirectory(prefix="atri-pip-") as tmp:
        limits = os.path.join(tmp, "constraints.txt")
        with open(limits, "w", encoding="utf-8") as f:
            f.write("\n".join(_constraints(m, others, have, server_dir, base_dir)) + "\n")
        ok, text = _pip(py, ["download", "--only-binary=:all:", "-d", into, "-c", limits, *("%s==%s" % v for v in pins.values())],
                        DOWNLOAD_S)
    if not ok:
        raise ModuleError("the Python packages of %s could not be fetched (nothing was changed): %s" % (m["id"], _pip_error(text)))
    return True


def install_packages(m, others, server_dir, base_dir, wheels, timeout):
    """Server start: install what fetch_packages stored, without the network."""
    if not packages_lacking(m, base_dir):
        return
    if not os.path.isdir(wheels):
        raise ModuleError("Python packages are missing (%s): install the module again" % ", ".join(packages_lacking(m, base_dir)))
    py, end = python(base_dir), time.monotonic() + timeout
    before = packages(py, timeout)
    with tempfile.TemporaryDirectory(prefix="atri-pip-") as tmp:
        limits = os.path.join(tmp, "constraints.txt")
        with open(limits, "w", encoding="utf-8") as f:
            f.write("\n".join(_constraints(m, others, before, server_dir, base_dir)) + "\n")
        ok, text = _pip(py, ["install", "--no-index", "--find-links", wheels, "-c", limits,
                             *("%s==%s" % v for v in pins_of(m).values())], max(1, end - time.monotonic()))
    if not ok:
        raise ModuleError("its Python packages could not be installed: " + _pip_error(text))
    after = packages(py)
    present = {o["id"] for o in others}
    owners = {k: [x for x in v if x in present] for k, v in _read_json(_owners_file(server_dir)).items() if isinstance(v, list)}
    fetched = {norm(n.split("-")[0]) for n in os.listdir(wheels)}
    for key, value in after.items():
        if before.get(key) != value or (key in owners and key in fetched):      # new, changed, or shared from now on
            owners[key] = sorted(set(owners.get(key, [])) | {m["id"]})
    _write_json(_owners_file(server_dir), owners)


# ---- setup/user.py --------------------------------------------------------------------------------------------------
def printable(text):
    return "".join(c if c.isprintable() else " " for c in text)


def _log_path(mid, server_dir):
    return os.path.join(_state_dir(server_dir), mid + ".log")


def log_tail(mid, server_dir, lines=20):
    try:
        with open(_log_path(mid, server_dir), "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 8192))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return "\n".join(printable(x.replace("\t", "    ")).rstrip() for x in text.splitlines()[-lines:])


_KEEP_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy",
             "no_proxy", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR")


def run_user_script(mid, folder, server_dir, base_dir, timeout):
    """Run the module's setup/user.py unless this very script has succeeded before. It is started in `folder` (the
    module's files) with two arguments: what the names of its data files begin with (core.data_path) and AtriHord's
    folder. It has to be safe to run again, and the version it replaces has to work after it."""
    script = os.path.join(folder, *USER_SCRIPT.split("/"))
    state = os.path.join(_state_dir(server_dir), mid + ".json")
    wanted = file_hash(script)
    if _read_json(state).get("user") == wanted:
        return
    os.makedirs(_state_dir(server_dir), exist_ok=True)
    env = {k: os.environ[k] for k in _KEEP_ENV if k in os.environ}
    with open(_log_path(mid, server_dir), "wb") as log:       # a file: a pipe would wait for a child left behind
        try:
            p = subprocess.Popen([python(base_dir), "-I", script, os.path.join(base_dir, "module_%s_" % mid), base_dir],
                                 cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                 start_new_session=True)
        except OSError as e:
            raise ModuleError("setup/user.py could not be started (%s)" % e)
        try:
            code = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)              # with everything it started
            except (AttributeError, OSError):
                p.kill()
            p.wait()
            raise ModuleError("setup/user.py did not finish within %d seconds" % timeout)
    if code != 0:
        raise ModuleError("setup/user.py ended with exit code %d" % code)
    _write_json(state, {"user": wanted, "at": int(time.time())})


def prepare(m, others, folder, wheels, server_dir, base_dir, deadline):
    """Everything a waiting module needs right before it is put in place, in order. Raises ModuleError."""
    def left():
        s = min(STEP_S, deadline - time.monotonic())
        if s < 5:
            raise NoTimeLeft("no time left for its setup in this start of the server; it goes on with the next one")
        return s
    if packages_lacking(m, base_dir):
        install_packages(m, others, server_dir, base_dir, wheels, left())
    if (m.get("setup") or {}).get("user"):
        run_user_script(m["id"], folder, server_dir, base_dir, left())


def forget(mid, server_dir):
    """The module is gone: installed again, its setup/user.py runs again."""
    for path in (os.path.join(_state_dir(server_dir), mid + ".json"), _log_path(mid, server_dir)):
        try:
            os.remove(path)
        except OSError:
            pass


# ---- module_manager.py setup: a person at a terminal ------------------------------------------------------------------
class _Person:
    """The one asking and answering in run_setup(), and the only place in AtriHord that calls sudo."""

    def __init__(self):
        self.as_root = hasattr(os, "geteuid") and os.geteuid() == 0
        self.sudo = [] if self.as_root else ["sudo", "-k"]       # -k: ask for the password, whatever was typed before
        self.can = self.as_root or bool(shutil.which("sudo"))

    def ask(self, text):
        try:
            return input(text).strip()
        except EOFError:
            return ""

    def run(self, args):
        """Run as root in the foreground, so sudo and the command can ask their own questions."""
        sys.stdout.flush()
        return subprocess.call(self.sudo + args) == 0


def _install_apt(person, names, why):
    """apt-get install for these packages; every name must exist exactly (apt tries an unknown one as a pattern)."""
    def unknown():
        return [n for n in names if subprocess.call(["apt-cache", "show", "--no-all-versions", "--", n],
                                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) != 0]
    print("\n%s:\n    %s" % (why, shlex.join(person.sudo + ["apt-get", "install", "--no-remove", "--"] + names)))
    lacking = unknown()
    if lacking:
        print("apt does not know %s (yet)." % ", ".join(lacking))
        if person.ask("Refresh its package lists first (%s)? [y/N] " % shlex.join(person.sudo + ["apt-get", "update"])).lower() == "y":
            person.run(["apt-get", "update"])
            lacking = unknown()
        if lacking:
            print("Not installed: apt has no package %s." % ", ".join(lacking))
            return
    if not person.run(["apt-get", "install", "--no-remove", "--"] + names):
        print("apt-get did not finish.")


def _run_root_script(person, m, folder, base_dir, published):
    """Show a module's setup/root.sh and, when the person types the module's id, run exactly the bytes shown."""
    path = os.path.join(folder, *ROOT_SCRIPT.split("/"))
    with open(path, "rb") as f:                              # once: what is hashed, shown and run is this one reading
        data = f.read(MAX_SCRIPT_BYTES + 1)
    text = check_root_script(m["id"], data)
    digest = hashlib.sha256(data).hexdigest()
    print("\n---- %s: %s" % (m["id"], m["setup"]["root"]["does"]))
    print("%s\n%d bytes, SHA-256 %s\n%s\n" % (printable(path), len(data), digest, published(m, digest)))
    for line in text.rstrip("\n").split("\n"):
        print("  | " + line)
    print("---- end of the script\n\n" + ROOT_WARNING + "\n")
    if person.ask("Type %s to run it as root, anything else to leave it: " % m["id"]) != m["id"]:
        print("Not run.")
        return
    user = owner_of(base_dir)[0] or ""
    if not person.run(["/bin/bash", "-c", _ROOT_WRAPPER, "module-setup", text, digest, _stamp_name(m["id"], base_dir), user,
                       os.path.realpath(base_dir), ROOT_STATE_DIR]):
        print("The script of %s did not finish: it counts as not run." % m["id"])


def run_setup(items, server_dir, base_dir, print_only=False, again=False, published=lambda m, digest: ""):
    """`module_manager.py setup`. items: [(manifest, folder that holds its setup/)]; published(manifest, hash): what the
    signed index says about a root script. Returns the exit code: 0 when nothing is left to do on the host."""
    folders = search_path(server_dir, base_dir)

    def look():
        return [(m, folder, host_state(m, folder, server_dir, base_dir)) for m, folder in items]

    def wants_root(m, state):
        return state["root"] or (again and bool((m.get("setup") or {}).get("root")))

    states = look()
    todo = [(m, f, s) for m, f, s in states if s["missing"] or s["optional"] or wants_root(m, s)]
    if not todo:
        print("Nothing to set up on this computer.")
        return 0
    for m, _folder, state in todo:
        print("%s %s" % (m["id"], m["version"]))
        for name, p in state["missing"].items():
            print("  needs    " + describe(name, p))
        for name, p in state["optional"].items():
            print("  optional " + describe(name, p) + ", for " + p["optional"])
        if wants_root(m, state):
            print("  root     " + m["setup"]["root"]["does"])
    hidden = hidden_folders(folders) if any(s["missing"] or s["optional"] for _m, _f, s in todo) else []
    if hidden:
        print("Your account cannot look into %s, where the server also finds programs: Settings -> Modules knows better."
              % ", ".join(hidden))

    person = _Person()
    has_apt = bool(shutil.which("apt-get"))
    by_hand = {n: p for _m, _f, s in todo for n, p in s["missing"].items() if not ("apt" in p and has_apt)}
    if by_hand:
        print("\nInstall by hand: " + ", ".join(describe(n, p) for n, p in by_hand.items()))

    def apt_for(kind):
        return sorted({a for _m, _f, s in todo for p in s[kind].values() for a in apt_names(p)}) if has_apt else []
    needed = apt_for("missing")
    extra = [a for a in apt_for("optional") if a not in needed]

    if not print_only and not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("\nThis has to be agreed to at a terminal; nothing was run.")
        print_only = True
    elif not print_only and person.as_root and owner_of(base_dir)[0] not in (None, "root"):
        print("\nRun this as yourself, not as root: it calls sudo where it needs to. Nothing was run.")
        return 1
    elif not print_only and not person.can:
        print("\nThere is no sudo here; somebody with root rights has to run what follows.")
        print_only = True
    if print_only:
        for m, _folder, state in todo:
            for line in commands(m, dict(state, root=wants_root(m, state)), base_dir):
                print("    " + line)
        if extra:
            print("    sudo apt-get install --no-remove -- %s    (optional)" % " ".join(extra))
    else:
        if needed:
            _install_apt(person, needed, "Packages from apt")
        if extra and person.ask("\nAlso install what is optional (%s)? [y/N] " % " ".join(extra)).lower() == "y":
            _install_apt(person, extra, "Optional packages from apt")
        for m, folder, state in todo:
            if wants_root(m, state):
                try:
                    _run_root_script(person, m, folder, base_dir, published)
                except (ModuleError, OSError) as e:
                    print("Not run: %s" % e)

    left = [(m, s) for m, _folder, s in look() if blocks(s)]
    print("")
    for m, state in left:
        print("%s still %s" % (m["id"], host_problem(m, state)))
        if state["missing"] and not print_only:
            print("  looked in " + ":".join(folders))
    if not left:
        print("Nothing is left to do on this computer. A module that waits is put in place when the server starts next.")
    return 1 if left else 0
