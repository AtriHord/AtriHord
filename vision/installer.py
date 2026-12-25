#!/usr/bin/env python3
"""The work behind install.sh: installs or updates the GPU worker. Standard library only.

It runs three times over. As you: looks at the machine, asks, shows the plan, and calls sudo for the few
commands that need it. As the user the worker runs as (--build): packages, models, programs, self-test,
everything inside the install folder. Then as you again: the systemd unit, the restart, the address and token.

  <prefix>/                    the worker's code, vision_config.json (0600), models/, hf/, insightface/
  <prefix>/.venv               link to venvs/<hash of the package list>, switched after the self-test
  <prefix>/vidinterp, stereo   Smooth motion, 2D to 3D
  <prefix>/.install/           src/ (what this was started from), previous/ (for --rollback), settings.json
"""
import argparse
import glob
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import features as features_list
import fetch_models

HERE = os.path.dirname(os.path.abspath(__file__))
SYS = "/"                                   # where /etc, /proc and /sys are; the checks point it elsewhere
PREFIX = "/opt/atrihord-vision"
SERVICE = "atrihord-vision"
OLD_UNIT = "atri-vision.service"            # the user unit installs from before this script have
PORT = 8410
GB = 1 << 30

# id: (question, needs, ticked by default). The licence questions come from models.json.
FEATURES = {f["id"]: (f["question"], tuple(f["needs"]), f["default"]) for f in features_list.catalogue()}
# file in vision/ -> file in the install folder
CODE = {**{f: f for f in ("vision_worker.py", "gpus.py", "genre.py", "names.py", "names_blocked.txt", "grain.py",
                          "upscaler.py", "features.py", "features.json")},
        "stereo/stereo_job.py": "stereo/job/stereo_job.py"}
WORKER_PY = ((3, 10), (3, 14))              # what locks/ has packages for
STEREO_PY = ((3, 10), (3, 13))
ENV_GB = {"worker": 9, "stereo": 8}         # an estimate, for the disk check


class Stop(Exception):
    """Ends the install with a message, no traceback."""


# ------------------------------------------------------------------ talking and running --

def say(text=""):
    print(text, flush=True)


def head(text):
    say("\n== " + text)


def shown(cmd):
    return " ".join(c if re.fullmatch(r"[\w@%+=:,./-]+", c) else "'" + c.replace("'", "'\\''") + "'" for c in cmd)


def out(cmd, timeout=20):
    """(exit code, output) of a quick question to the system; 127 when the program is not there."""
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                           timeout=timeout)
        return r.returncode, r.stdout.decode("utf-8", "replace").strip()
    except FileNotFoundError:
        return 127, ""
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def run(cmd, show=True, **kw):
    if show:
        say("  $ " + shown(cmd))
    if subprocess.run(cmd, **kw).returncode != 0:
        raise Stop("that command failed: " + shown(cmd))


def read(*parts):
    try:
        with open(os.path.join(SYS, *parts), encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def tty_write(text):
    """To the terminal itself, so a token does not end up in `| tee log`. False without one."""
    try:
        with open("/dev/tty", "w", encoding="utf-8") as fh:
            fh.write(text)
        return True
    except OSError:
        return False


def write_file(path, text, mode=0o644):
    """Whole or not at all, and never readable by others for a moment when mode says so."""
    tmp = path + ".tmp"
    if os.path.lexists(tmp):
        os.remove(tmp)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


# ------------------------------------------------------------------ looking at the machine --

def query_gpus():
    """[{name, driver, mb, cc}] or a sentence why there are none."""
    code, text = out(["nvidia-smi", "--query-gpu=name,driver_version,memory.total,compute_cap",
                      "--format=csv,noheader,nounits"])
    if code == 127:
        return "nvidia-smi is not installed, so there is no working NVIDIA driver"
    rows = [[c.strip() for c in line.split(",")] for line in text.splitlines()]
    gpus = []
    for r in (r for r in rows if len(r) == 4):
        try:
            cc = float(r[3])
        except ValueError:                  # "[N/A]", or a driver that does not know the field
            cc = None
        gpus.append({"name": r[0], "driver": r[1], "mb": int(float(r[2])) if r[2].replace(".", "").isdigit() else 0,
                     "cc": cc})
    return gpus or "nvidia-smi does not answer (%s)" % (text.splitlines()[0][:150] if text else "exit code %d" % code)


def pci_cards():
    """The graphics cards on the bus, for a machine without a driver."""
    found = []
    for dev in sorted(glob.glob(os.path.join(SYS, "sys/bus/pci/devices/*"))):
        if read(dev, "class").startswith("0x03"):
            found.append({"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}.get(read(dev, "vendor").strip(), "other"))
    return found


def choose_cuda(gpus):
    """("cu128" | "cu126", warnings). cu128 has no code for cards before Turing (7.5); cu126 has none for
    the RTX 50 (12.0) and Blackwell."""
    caps = [g["cc"] for g in gpus]
    warn = []
    if None in caps:
        warn.append("the driver does not say which generation the card is; taking it for a current one")
        caps = [c if c is not None else 7.5 for c in caps]
    if caps[0] < 5.0:
        raise Stop("%s is too old: PyTorch supports NVIDIA cards from the Maxwell generation (GTX 900) on" % gpus[0]["name"])
    if all(c >= 7.5 for c in caps):
        return "cu128", warn
    if all(5.0 <= c <= 9.0 for c in caps):
        return "cu126", warn
    cuda = "cu128" if caps[0] >= 7.5 else "cu126"
    warn.append("these cards are too far apart for one PyTorch: it is installed for the first (%s), leave the others "
                "off in Settings > GPU" % gpus[0]["name"])
    return cuda, warn


def driver_problem(driver, cuda, gpus, features):
    major = int(re.match(r"\d+", driver).group()) if re.match(r"\d+", driver) else 0
    need = 570 if any((g["cc"] or 0) >= 12 for g in gpus) or "interp" in features else 525
    if major and major < need:
        return "driver %s is too old, this needs %d or newer" % (driver, need)
    return None


PYTHON_NAMES = ["python3"] + ["python3.%d" % n for n in (13, 12, 11, 10, 14)]      # the check narrows this to its stand-in


def pythons(explicit=None):
    """[(path, (major, minor), has venv)]: the one named, else what is on the PATH."""
    found = []
    for name in ([explicit] if explicit else PYTHON_NAMES):
        path = shutil.which(name)
        if not path:
            continue
        code, text = out([path, "-c", "import sys, importlib.util as u; print(sys.version_info[0], sys.version_info[1], "
                                      "int(bool(u.find_spec('ensurepip') and u.find_spec('venv'))))"])
        try:
            major, minor, venv = (int(x) for x in text.split())
        except ValueError:
            continue
        found.append((path, (major, minor), bool(venv)))
    return found


def pick_python(found, span):
    fit = [p for p in found if span[0] <= p[1] <= span[1]]
    return next((p for p in fit if p[2]), fit[0] if fit else None)


def addresses():
    """This machine's IPv4 addresses, without the loopback and container bridges."""
    code, text = out(["ip", "-o", "-4", "addr", "show", "scope", "global"])
    got = re.findall(r"^\d+:\s+(\S+)\s+inet (\d+\.\d+\.\d+\.\d+)/", text, re.M)
    return [a for dev, a in got if not re.match(r"docker|br-|veth|virbr", dev)]


def port_taken(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def check_listen(addr):
    """The address, checked. Raises Stop; returns (address, is it a public one)."""
    if addr == "localhost":
        addr = "127.0.0.1"
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        raise Stop("--listen needs one IP address of this machine, not %r" % addr)
    if ip.is_unspecified or ip.is_multicast:
        raise Stop("--listen %s would open the worker on every network this machine is in. Name one address." % addr)
    return str(ip), ip.is_global


def unit_of(prefix):
    """(mode, unit, its environment) of the service that already runs this folder, or None."""
    for mode, base, unit in (("system", ["systemctl"], SERVICE + ".service"),
                             ("user", ["systemctl", "--user"], OLD_UNIT), ("user", ["systemctl", "--user"], SERVICE + ".service")):
        code, text = out(base + ["show", unit, "-p", "LoadState", "-p", "ExecStart", "-p", "Environment", "-p", "User"])
        props = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
        if code == 0 and props.get("LoadState") == "loaded" and prefix + "/" in props.get("ExecStart", ""):
            env = dict(e.split("=", 1) for e in props.get("Environment", "").split() if "=" in e)
            return {"mode": mode, "unit": unit, "env": env, "user": props.get("User") or ""}
    return None


def existing(prefix):
    """What is in the install folder: None for nothing. Stops on a folder that is something else."""
    if not os.path.isdir(prefix) or not os.listdir(prefix):
        return None
    if not (os.path.isfile(prefix + "/vision_worker.py") or os.path.isdir(prefix + "/.install")):
        raise Stop("%s holds something else. Name an empty or new folder with --prefix." % prefix)
    settings = load_json(prefix + "/.install/settings.json", {}) or {}
    if not settings:                        # a first run of this script that broke off is no install by hand
        begun = load_json(prefix + "/.install/plan.json", {}) or {}
        if begun and not begun.get("adopted"):
            settings = {"features": begun.get("features"), "service": begun.get("service"), "managed": True}
        elif not os.path.isfile(prefix + "/vision_worker.py"):
            settings = {"managed": True}
    return {"settings": settings, "managed": bool(settings.get("managed")), "config": os.path.isfile(prefix + "/vision_config.json"),
            "worker": os.path.isfile(prefix + "/vision_worker.py")}


def found_features(prefix, cat):
    """What an install by hand can do, from the files that are there."""
    got = []
    for f in FEATURES:
        models = [m for m in cat["models"] if m["feature"] == f]
        there = [fetch_models.installed(prefix, m) for m in models]
        if f == "captions":                             # an older or newer download counts as well
            there = [os.path.isdir(prefix + "/hf/hub/models--microsoft--Florence-2-large")]
        if f == "interp":
            there = [os.path.isfile(prefix + "/vidinterp/bin/vidinterp-gpu")]
        if f == "stereo3d":
            there = [os.path.isfile(prefix + "/stereo/.venv/bin/python")]
        if any(there) and all(n in got for n in FEATURES[f][1]):
            got.append(f)
    return got


def look(args):
    osr = dict(re.findall(r'^(\w+)="?([^"\n]*)"?$', read("etc/os-release"), re.M))
    return {"arch": os.uname().machine if hasattr(os, "uname") else "x86_64",
            "os": osr.get("PRETTY_NAME", "unknown Linux"),
            "wsl": "microsoft" in read("proc/version").lower(),
            "gpus": query_gpus(), "pythons": pythons(args.python),
            "apt": bool(shutil.which("apt-get") and shutil.which("dpkg-query")),
            "existing": existing(args.prefix), "unit": unit_of(args.prefix)}


# ------------------------------------------------------------------ questions --

def ask(question, default=False):
    try:
        got = input("  %s [%s] " % (question, "Y/n" if default else "y/N")).strip().lower()
    except EOFError:
        return default
    return got.startswith("y") if got else default


def ask_line(question, default):
    try:
        return input("  %s [%s] " % (question, default)).strip() or default
    except EOFError:
        return default


def with_needs(features):
    todo, got = list(features), set()
    while todo:
        f = todo.pop()
        if f not in got:
            got.add(f)
            todo += FEATURES[f][1]
    return [f for f in FEATURES if f in got]


def noncommercial(feature, cat):
    return [m for m in cat["models"] if m["feature"] == feature and m.get("noncommercial")]


def usual_features(args, info, cat):
    """(what is ticked before anybody chooses, the features whose licences count as accepted): what is installed
    here already, else the catalogue's defaults."""
    before = (info["existing"] or {}).get("settings", {}).get("features")
    if before is None and info["existing"] and not info["existing"]["managed"]:
        before = found_features(args.prefix, cat) or None
    default = before if before is not None else [f for f, (_, _, on) in FEATURES.items() if on]
    return default, set(before or []) | set(args.accept)


def named_features(args, default):
    """What --features says."""
    words = [w.strip() for w in args.features.split(",") if w.strip()]
    if words and all(w.startswith("+") for w in words):             # +interp: that one too, the rest as it is
        words = default + [w[1:] for w in words if w[1:] not in default]
    picked = {"all": list(FEATURES), "none": [], "default": default}.get(args.features, words)
    unknown = [w for w in picked if w not in FEATURES]
    if unknown:
        raise Stop("no such feature: %s. There are: %s" % (", ".join(unknown), ", ".join(FEATURES)))
    return picked


def choose_features(args, info, cat, interactive):
    default, accepted = usual_features(args, info, cat)
    if args.features is not None:
        picked = named_features(args, default)
    elif interactive:
        head("What should this machine do for AtriHord?")
        picked = []
        for f, (title, needs, _) in FEATURES.items():
            if any(n not in picked for n in needs) or (info["wsl"] and f in ("interp", "stereo3d")):
                continue
            size = sum(x["size"] for m in cat["models"] if m["feature"] == f for x in m["files"]) // 10**6
            if ask("%s%s" % (title, " (%d MB)" % size if size else ""), f in default):
                picked.append(f)
    else:
        picked = default
    picked = with_needs(picked)
    if info["wsl"] and "interp" in picked:
        raise Stop("Smooth motion and 2D to 3D do not work under WSL: they need the NVIDIA kernel driver of a real Linux")
    for f in list(picked):
        for m in noncommercial(f, cat):
            if f in accepted:
                continue
            text = "%s is for NON-COMMERCIAL use only (%s, %s)" % (m["name"], m["licence"], m["page"])
            if interactive and not args.yes:
                say("  " + text)
                if ask("Is your use non-commercial, and do you accept that?"):
                    accepted.add(f)
                    continue
                say("  left out: " + FEATURES[f][0])
                picked.remove(f)
            else:
                raise Stop("%s. To accept that: --accept-noncommercial %s" % (text, f))
    return picked


def choose_listen(args, info, interactive):
    """The address for the config; None keeps what an existing config says."""
    if args.listen:
        addr, public = check_listen(args.listen)
        if public:
            say("  %s is a PUBLIC address: the token and your pictures would cross the internet unencrypted." % addr)
            if args.yes or not interactive or not ask("Listen there all the same?"):
                raise Stop("not listening on a public address. Use a private one, or a VPN between the two machines.")
        return addr
    if (info["existing"] or {}).get("config"):
        return None
    if not interactive or args.yes:
        return "127.0.0.1"
    head("Where does the AtriHord server run?")
    if ask("On this same machine?", True):
        return "127.0.0.1"
    private = [a for a in addresses() if not ipaddress.ip_address(a).is_global]
    while True:
        try:
            addr, public = check_listen(ask_line("This machine's address in your network, that the server can reach",
                                                 private[0] if private else "127.0.0.1"))
            if not public:
                return addr
            say("  That is a public address. For that, start again with --listen %s." % addr)
        except Stop as exc:
            say("  %s" % exc)
            if not sys.stdin.isatty():
                raise


def parse_hours(text):
    if text == "any":
        return []
    m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)", text)
    if not m:
        raise Stop("--hours is any, or a time span like 02:30-08:00")
    return [{"start": text[:5], "end": text[6:]}]


def choose_hours(args, info, interactive):
    if args.hours:
        return parse_hours(args.hours)
    if (info["existing"] or {}).get("config"):
        return None
    if not interactive or args.yes:
        return []
    head("When may it work through the library?")
    say("  Upscaling, Smooth motion and single pictures you ask for work at any time.")
    while True:
        try:
            return parse_hours(ask_line("any, or hours like 02:30-08:00", "any"))
        except Stop as exc:
            say("  %s" % exc)


# ------------------------------------------------------------------ the plan --

def missing_packages(info, features, py, stereo_py):
    """(apt packages, what is missing in plain words)."""
    apt, words = [], []

    def need(ok, word, *names):
        if not ok:
            words.append(word)
            apt.extend(n for n in names if n not in apt)

    for p in {py, stereo_py} - {None}:
        need(p[2], "Python %d.%d's venv module" % p[1], "python%d.%d-venv" % p[1])
    if "interp" in features:
        libs = out(["ldconfig", "-p"])[1] or out(["/sbin/ldconfig", "-p"])[1]
        for prog, pkg in (("git", "git"), ("curl", "curl"), ("xz", "xz-utils"), ("g++", "g++"), ("patch", "patch")):
            need(shutil.which(prog), prog, pkg)
        need("libvulkan.so.1" in libs, "the Vulkan loader", "libvulkan1")
        need("libEGL.so.1" in libs, "EGL", "libegl1")
        if "libnvidia-encode.so.1" not in libs or "libnvcuvid.so.1" not in libs:
            # Ubuntu names them by driver branch (and flavour: 570-server), Debian does not.
            _, text = out(["dpkg-query", "-W", "-f", "${Package}\n", "libnvidia-compute-*"])
            tail = re.search(r"^libnvidia-compute-(\d+(?:-server)?)$", text, re.M)
            names = (["libnvidia-encode-" + tail.group(1), "libnvidia-decode-" + tail.group(1)] if tail
                     else ["libnvidia-encode1", "libnvcuvid1"])
            need(False, "the NVIDIA video libraries (NVENC, NVDEC)", *names)
    return apt, words


def lock_name(kind, cuda):
    return "%s-%s.txt" % (kind, cuda)


def env_name(kind, cuda, py):
    with open(os.path.join(HERE, "locks", lock_name(kind, cuda)), "rb") as fh:
        return "%s-%s-py%d.%d" % (kind, hashlib.sha256(fh.read()).hexdigest()[:10], *py[1])


def make_plan(args, info, features, listen, hours, cat):
    if isinstance(info["gpus"], str):
        cards = pci_cards()
        raise Stop("%s.\n  Graphics cards in this machine: %s. Install NVIDIA's driver first (on Ubuntu: "
                   "ubuntu-drivers install), restart, and run this again. This script never installs drivers."
                   % (info["gpus"], ", ".join(cards) or "none found"))
    if info["arch"] not in ("x86_64", "AMD64"):
        raise Stop("this needs an x86-64 machine, not %s" % info["arch"])
    gpus = info["gpus"]
    cuda, warnings = choose_cuda(gpus)
    problem = driver_problem(gpus[0]["driver"], cuda, gpus, features)
    if problem:
        raise Stop(problem)
    if gpus[0]["mb"] < 7500:
        warnings.append("%s has %d MB. This was only ever run on 8 GB; captions alone take 4 GB." % (gpus[0]["name"], gpus[0]["mb"]))

    old = info["existing"]
    unit = info["unit"]
    mode = args.service or (unit["mode"] if unit else (old or {}).get("settings", {}).get("service")) or "system"
    if unit and args.service and args.service != unit["mode"]:
        raise Stop("%s already runs this folder as a %s service. Remove that first." % (unit["unit"], unit["mode"]))
    adopted = bool(old and not old["managed"])
    if adopted and not unit and mode == "system":
        raise Stop("%s was installed by hand and no service of it was found, so its files belong to some other user. "
                   "Use --service user (as the owner of the folder), or a new --prefix." % args.prefix)
    if mode == "system" and not os.path.isdir(os.path.join(SYS, "run/systemd/system")):
        raise Stop("systemd does not run here. Use --service none and start the worker yourself%s."
                   % (", or switch systemd on in /etc/wsl.conf" if info["wsl"] else ""))
    port = args.port or int((unit or {"env": {}})["env"].get("MEDIA_VISION_PORT", PORT))
    if not unit and mode != "none" and port_taken(port):
        raise Stop("port %d is taken by another program. Stop it, or choose one with --port." % port)
    user = (unit["user"] if unit and unit["user"] else args.user) if mode == "system" else ""
    if user and not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", user) or user == "root":
        raise Stop("--user needs the name of an ordinary user, not %r" % user)

    # An install this script did not make keeps the packages and programs it is known to work with.
    keep = adopted and not args.upgrade_packages
    has = lambda rel: os.path.exists(os.path.join(args.prefix, rel))
    want_stereo = "stereo3d" in features
    keep_env = keep and has(".venv/bin/python")
    keep_stereo = keep and has("stereo/.venv/bin/python")
    py = None if keep_env else pick_python(info["pythons"], WORKER_PY)
    stereo_py = None if keep_stereo or not want_stereo else pick_python(info["pythons"], STEREO_PY)
    if py is None and not keep_env:
        raise Stop("no Python from 3.10 to 3.14 here. Install one, or name it with --python.")
    if want_stereo and not keep_stereo and stereo_py is None:
        raise Stop("2D to 3D needs a Python from 3.10 to 3.13, because the PyTorch it is written for has none newer. "
                   "Install one and name it with --python, or leave stereo3d out.")
    dll = os.path.abspath(args.dll) if args.dll else ""
    if dll and not os.path.isfile(dll):
        raise Stop("no such file: " + dll)
    if "interp" in features and not dll and not has("vidinterp/lsfg-vk.dll"):
        warnings.append("without lsfg-vk.dll, Smooth motion%s will be installed but NOT work. It comes with Lossless Scaling "
                        "(Steam, beta branch \"lsfg-vk\"); run this again with --dll PATH once you have it."
                        % (" and 2D to 3D" if want_stereo else ""))
    models = fetch_models.models_for(features, cat)
    fetch = fetch_models.bytes_to_fetch(args.prefix, models)
    envs = {}
    if py:
        envs["worker"] = {"python": py[0], "name": env_name("worker", cuda, py)}
    if stereo_py:
        envs["stereo"] = {"python": stereo_py[0], "name": env_name("stereo", cuda, stereo_py)}
    new_envs = [k for k, e in envs.items() if not has("venvs/%s/.complete" % e["name"])]
    apt, words = missing_packages(info, features, py if "worker" in new_envs else None, stereo_py if "stereo" in new_envs else None)
    # The tagger is on the disk twice while it is converted.
    twice = sum(m["files"][0]["size"] for m in models if m.get("export") and not fetch_models.installed(args.prefix, m))
    need = fetch + twice + sum(ENV_GB[k] for k in new_envs) * GB + (2 * GB if "interp" in features and not has("vidinterp/bin/vidinterp-gpu") else 0)
    where = args.prefix
    while not os.path.isdir(where):
        where = os.path.dirname(where)
    free = shutil.disk_usage(where).free
    if free < need:
        raise Stop("%s has %.0f GB free, this needs about %.0f GB. Free some, or name another disk with --prefix."
                   % (where, free / GB, need / GB))
    left = (free - need) / GB
    if want_stereo and left < 60:
        warnings.append("about %.0f GB will be left: no 3D job starts with less than 60 GB free (stereo_min_free_gb in "
                        "vision_config.json)" % left)
    if mode == "system" and re.match(r"/(home|root)(/|$)", args.prefix):
        raise Stop("a system service should not live in a home folder: choose another --prefix, or --service user")
    asked = [w.strip()[1:] for w in (args.features or "").split(",") if w.strip().startswith("+")]
    return {"prefix": args.prefix, "features": features, "asked": with_needs(asked), "cuda": cuda, "gpu": gpus[0]["name"], "service": mode,
            "unit": unit["unit"] if unit else (SERVICE + ".service" if mode != "none" else ""),
            "own_unit": not (unit and unit["unit"] == OLD_UNIT), "unit_env": unit["env"] if unit else {},
            "user": user, "listen": listen, "hours": hours, "port": port,
            "envs": envs, "new_envs": new_envs, "adopted": adopted, "update": bool(old), "refresh": args.upgrade_packages,
            "apt": apt, "missing": words, "dll": dll, "cache_gb": int(min(100, max(10, left * 0.4))),
            "models": [m["id"] for m in models], "fetch_mb": fetch // 10**6, "need_gb": round(need / GB, 1),
            "selftest": not args.skip_selftest, "had": bool(old and old["worker"]), "strict": bool(old and old["worker"]) and not args.ignore_selftest, "warnings": warnings}


def root_commands(plan, user_exists):
    """The sudo commands before and after the build, as they will run."""
    first, last = [], []
    if plan["apt"]:
        first += [["apt-get", "update"], ["apt-get", "install", "-y", "--no-remove", "--no-install-recommends"] + plan["apt"]]
    if plan["service"] == "system":
        if not user_exists:
            first.append(["useradd", "--system", "--home-dir", plan["prefix"], "--no-create-home", "--shell",
                          "/usr/sbin/nologin", plan["user"]])
        if not plan["update"]:
            first.append(["install", "-d", "-o", plan["user"], "-m", "755", plan["prefix"]])
        if plan["own_unit"]:
            last.append(["install", "-m", "644", plan["unit"], "/etc/systemd/system/" + plan["unit"]])
        last += [["systemctl", "daemon-reload"], ["systemctl", "enable", plan["unit"]], ["systemctl", "restart", plan["unit"]]]
    elif not plan["update"]:
        parent = os.path.dirname(plan["prefix"])
        while not os.path.isdir(parent):
            parent = os.path.dirname(parent)
        if not os.access(parent, os.W_OK):
            first.append(["install", "-d", "-o", str(os.getuid()), "-m", "755", plan["prefix"]])
    return first, last


def show_plan(plan, info, cat, first, last):
    head("The plan")
    say("  Machine      %s%s, %s, driver %s" % (info["os"], " (WSL)" if info["wsl"] else "", plan["gpu"], info["gpus"][0]["driver"]))
    say("  Folder       %s (%s)" % (plan["prefix"], "update" if plan["had"] else "new" if not plan["update"] else "going on with an install that broke off"))
    say("  Features     %s" % (", ".join(plan["features"]) or "none"))
    if plan["asked"]:                                   # --features +a,+b, as Settings > Modules on the server writes it
        others = [f for f in plan["features"] if f not in plan["asked"]]
        say("               asked for: %s%s" % (", ".join(plan["asked"]), "; not asked for, %s: %s" % (
            "here already" if plan["had"] else "the usual choice", ", ".join(others)) if others else ""))
    if plan["adopted"] and not plan["refresh"]:
        say("  Kept         this install was not made by this script: its Python packages, programs, models, settings and")
        say("               service stay as they are (--upgrade-packages replaces packages and programs)")
    for kind, e in plan["envs"].items():
        say("  Python       %s: %s, locks/%s%s" % (kind, e["python"], lock_name(kind, plan["cuda"]),
                                                   "" if kind in plan["new_envs"] else " (there)"))
    for m in cat["models"]:
        if m["id"] in plan["models"]:
            there = fetch_models.installed(plan["prefix"], m)
            say("  Model        %-32s %6s  %s" % (m["name"], "there" if there else "%d MB" % (sum(f["size"] for f in m["files"]) // 10**6), m["licence"]))
    if "interp" in plan["features"]:
        say("  Programs     lsfg-vk and vidinterp-gpu, built here; FFmpeg 8.1%s" % ("; nunif/iw3" if "stereo3d" in plan["features"] else ""))
    say("  Disk         about %s GB" % plan["need_gb"])
    say("  Listens on   %s, port %d" % (plan["listen"] or "what vision_config.json says", plan["port"]))
    if plan["hours"] is not None:
        say("  Library work %s" % (", ".join("%(start)s-%(end)s" % w for w in plan["hours"]) or "at any time"))
    say("  Service      %s" % {"system": "%s, as the user %s" % (plan["unit"], plan["user"]), "user": "%s, as you" % plan["unit"],
                               "none": "none: you start it yourself"}[plan["service"]])
    if first or last:
        say("  As root      (sudo asks for your password, before and after the long part)")
        for cmd in first + last:
            say("                 sudo " + shown(cmd))
    for w in plan["warnings"]:
        say("  NOTE         " + w)


# ------------------------------------------------------------------ the build, as the worker's user --

def cuda_dirs(prefix, env_dir):
    """The CUDA libraries inside the environment, by the .venv link. onnxruntime loads them without torch."""
    return [prefix + "/.venv/" + os.path.relpath(d, env_dir).replace(os.sep, "/")
            for d in sorted(glob.glob(env_dir + "/lib/python3*/site-packages/nvidia/*/lib"))]


ENV_CHECK = """
import importlib.metadata as m, sys
names = {(d.metadata["Name"] or "").lower() for d in m.distributions()}
if "onnxruntime" in names:
    sys.exit("the CPU onnxruntime is installed and hides onnxruntime-gpu")
import torch
if not torch.cuda.is_available():
    sys.exit("PyTorch %s cannot use the graphics card" % torch.__version__)
if "worker" == sys.argv[1]:
    import onnxruntime
    if "CUDAExecutionProvider" not in onnxruntime.get_available_providers():
        sys.exit("onnxruntime was installed without CUDA")
print("  PyTorch %s on %s" % (torch.__version__, torch.cuda.get_device_name(0)))
"""


def build_env(plan, kind):
    e = plan["envs"][kind]
    target = "%s/venvs/%s" % (plan["prefix"], e["name"])
    if not os.path.isfile(target + "/.complete"):
        shutil.rmtree(target, ignore_errors=True)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        run([e["python"], "-m", "venv", target])
        run([target + "/bin/python", "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "--no-deps",
             "--require-hashes", "--only-binary", ":all:", "--progress-bar", "off", "--quiet",
             "--extra-index-url", "https://download.pytorch.org/whl/" + plan["cuda"],
             "-r", os.path.join(HERE, "locks", lock_name(kind, plan["cuda"]))])
    env = dict(os.environ, LD_LIBRARY_PATH=":".join(glob.glob(target + "/lib/python3*/site-packages/nvidia/*/lib")))
    run([target + "/bin/python", "-c", ENV_CHECK, kind], show=False, env=env if kind == "worker" else None)
    write_file(target + "/.complete", "")
    return target


def relink(link, target):
    """link -> target in one step. A real folder in its place (an install by hand) is put aside, not deleted."""
    if os.path.isdir(link) and not os.path.islink(link):
        os.rename(link, "%s.by-hand-%d" % (link, time.time()))
    tmp = link + ".new"
    if os.path.lexists(tmp):
        os.remove(tmp)
    os.symlink(target, tmp)
    os.replace(tmp, link)


def build_models(plan, cat, env_dir):
    for m in cat["models"]:
        if m["id"] not in plan["models"]:
            continue
        fetch_models.fetch_model(m, plan["prefix"], say)
        if m.get("export") and not fetch_models.installed(plan["prefix"], m):
            src, to = (fetch_models.inside(plan["prefix"], m["export"][k]) for k in ("from", "to"))
            say("  converting it to ONNX (a few minutes, several GB of memory)")
            shutil.rmtree(to + ".new", ignore_errors=True)
            run([env_dir + "/bin/python", "-I", os.path.join(HERE, "tagger/export_timm_tagger.py"), src, to + ".new", "--check"])
            if os.path.isdir(to):
                os.rename(to, "%s.incomplete-%d" % (to, time.time()))
            os.replace(to + ".new", to)
            shutil.rmtree(src)


def tree_hash(folder):
    h = hashlib.sha256()
    for path in sorted(glob.glob(folder + "/*")):
        if os.path.isfile(path):
            with open(path, "rb") as fh:
                h.update(os.path.basename(path).encode() + b"\0" + hashlib.sha256(fh.read()).digest())
    return h.hexdigest()


def build_interp(plan, state):
    home = plan["prefix"] + "/vidinterp"
    dll = os.path.join(HERE, "lsfg-vk.dll")            # handed over next to the source by the first part
    source = tree_hash(os.path.join(HERE, "vidinterp"))
    if os.path.isfile(home + "/bin/vidinterp-gpu") and not plan["refresh"] and (plan["adopted"] or state.get("vidinterp") == source):
        say("  vidinterp-gpu: there")
        if os.path.isfile(dll):
            shutil.copyfile(dll, home + "/lsfg-vk.dll.new")
            os.replace(home + "/lsfg-vk.dll.new", home + "/lsfg-vk.dll")
        return
    run(["bash", os.path.join(HERE, "vidinterp/install.sh"), "--prefix", home, "--skip-system"]
        + (["--dll", dll] if os.path.isfile(dll) else []))
    state["vidinterp"] = source


def build_repo(plan, repo):
    """A git repository at its fixed commit, in a new folder that is renamed when complete."""
    to = fetch_models.inside(plan["prefix"], repo["to"])
    pin = to + "/COMMIT_PINNED"
    have = (open(pin, encoding="utf-8").read().split() or [""])[0] if os.path.isfile(pin) else ""
    if have == repo["commit"] or (plan["adopted"] and os.path.isdir(to)):
        say("  %s: there" % repo["id"])
        return
    new = to + ".new"
    shutil.rmtree(new, ignore_errors=True)
    os.makedirs(os.path.dirname(to), exist_ok=True)
    for cmd in (["init", "-q", new], ["-C", new, "fetch", "-q", "--depth", "1", repo["url"], repo["commit"]],
                ["-C", new, "-c", "advice.detachedHead=false", "checkout", "-q", "FETCH_HEAD"]):
        run(["git"] + cmd)
    code, got = out(["git", "-C", new, "rev-parse", "HEAD"])
    if got != repo["commit"]:
        raise Stop("%s: got commit %s, not %s" % (repo["url"], got, repo["commit"]))
    write_file(new + "/COMMIT_PINNED", repo["commit"] + "\n")
    models = "/iw3/pretrained_models"
    if os.path.isdir(to):
        if os.path.isdir(to + models):                  # the downloaded weights move over
            shutil.rmtree(new + models, ignore_errors=True)
            os.rename(to + models, new + models)
        shutil.rmtree(to)
    os.replace(new, to)


def make_config(plan):
    """vision_config.json. What is in an existing one stays, unless it was asked for on the command line."""
    path = plan["prefix"] + "/vision_config.json"
    there = os.path.isfile(path)
    cfg = load_json(path) if there else {}
    if not isinstance(cfg, dict):
        raise Stop("%s is not readable JSON. Repair it first; it is not overwritten." % path)
    new = dict(cfg)
    if plan["listen"]:
        new["host"] = plan["listen"]
    if plan["hours"] is not None:
        new["windows"] = plan["hours"]
    if not there:
        new["interp_cache_gb"] = plan["cache_gb"]
    exposed = not str(new.get("host") or "127.0.0.1").startswith("127.")
    if not new.get("token"):
        if there and not exposed:
            say("  NOTE: vision_config.json has no token, so any program on this machine can use the worker. Put one in, "
                "and the same in the server's settings.")
        else:
            new["token"] = secrets.token_urlsafe(32)
    if new != cfg or not there:
        write_file(path, json.dumps(new, indent=2) + "\n", 0o600)
    elif os.stat(path).st_mode & 0o077:
        os.chmod(path, 0o600)
    return new


def call(base, path, token="", data=None, timeout=10):
    """(status, answer) of the worker; status 0 when nothing answers."""
    req = urllib.request.Request(base + path, data=None if data is None else json.dumps(data).encode(),
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, {}
    except (OSError, ValueError):
        return 0, {}


class QuietCard:
    """The running worker is paused and gives the card back during the self-test, whatever happens in it."""

    def __init__(self, plan, cfg):
        host = plan["unit_env"].get("MEDIA_VISION_HOST") or cfg.get("host") or "127.0.0.1"
        self.base, self.token, self.paused = "http://%s:%d" % (host, plan["port"]), cfg.get("token", ""), False

    def __enter__(self):
        code, st = call(self.base, "/v1/status")
        if code == 200 and not st.get("paused"):
            if call(self.base, "/v1/stereo/status", self.token)[1].get("running"):
                raise Stop("a 3D conversion is running. Run this again when it is done, or with --skip-selftest.")
            self.paused = call(self.base, "/v1/pause", self.token, {"paused": True})[0] == 200
            if not self.paused:
                raise Stop("the running worker does not take the token of vision_config.json, so it cannot be paused for "
                           "the self-test. Restart it, or use --skip-selftest.")
            call(self.base, "/v1/unload", self.token, {}, timeout=120)
        return self

    def __exit__(self, *exc):
        if self.paused:
            call(self.base, "/v1/pause", self.token, {"paused": False})
        return False


def switch_code(plan, new_links):
    """The new files and links in, the old ones to .install/previous (for --rollback)."""
    prefix, prev = plan["prefix"], plan["prefix"] + "/.install/previous"
    shutil.rmtree(prev + ".new", ignore_errors=True)
    os.makedirs(prev + ".new")
    links = {}
    for link in new_links:
        path = os.path.join(prefix, link)
        if os.path.islink(path):
            links[link] = os.readlink(path)
    for src, dst in CODE.items():
        here = os.path.join(prefix, dst)
        if os.path.isfile(here):
            shutil.copy2(here, os.path.join(prev + ".new", src.replace("/", "__")))
    write_file(prev + ".new/links.json", json.dumps(links))
    shutil.rmtree(prev, ignore_errors=True)
    os.replace(prev + ".new", prev)
    for src, dst in CODE.items():
        here = os.path.join(prefix, dst)
        os.makedirs(os.path.dirname(here), exist_ok=True)
        shutil.copyfile(os.path.join(HERE, src), here + ".new")
        os.replace(here + ".new", here)
    for link, target in new_links.items():
        relink(os.path.join(prefix, link), target)


def rollback(prefix):
    prev = prefix + "/.install/previous"
    files = [s for s in CODE if os.path.isfile(os.path.join(prev, s.replace("/", "__")))]
    if not files:
        raise Stop("there is no earlier version in %s" % prev)
    for src in files:
        here = os.path.join(prefix, CODE[src])
        shutil.copyfile(os.path.join(prev, src.replace("/", "__")), here + ".new")
        os.replace(here + ".new", here)
    for link, target in (load_json(prev + "/links.json", {}) or {}).items():
        relink(os.path.join(prefix, link), target)
    say("  the code and packages of before the last update are back; settings and models were not touched")


def build(plan):
    prefix, cat = plan["prefix"], fetch_models.catalogue()
    os.umask(0o022)
    os.makedirs(prefix + "/.install/tmp", exist_ok=True)
    os.environ["TMPDIR"] = prefix + "/.install/tmp"      # /tmp may be small, and packages are not
    os.chdir(prefix)
    old = load_json(prefix + "/.install/settings.json", {}) or {}
    state = dict(old.get("state") or {})

    links, env_dir = {}, prefix + "/.venv"
    for kind, link in (("worker", ".venv"), ("stereo", "stereo/.venv")):
        if kind in plan["envs"]:
            head("Python packages: " + kind)
            target = build_env(plan, kind)
            links[link] = target
            env_dir = target if kind == "worker" else env_dir
    if "interp" in plan["features"]:
        head("Smooth motion")
        build_interp(plan, state)
    if "stereo3d" in plan["features"]:
        head("2D to 3D")
    for repo in cat["repos"]:
        if repo["feature"] in plan["features"]:
            build_repo(plan, repo)                       # before the models: weights go inside
    head("Models")
    build_models(plan, cat, env_dir)

    before = load_json(prefix + "/vision_config.json") if plan["update"] else None
    results = []
    if plan["selftest"]:
        head("Self-test")
        import selftest
        # The running worker still has the old settings, a new token included: pause it with those.
        with QuietCard(plan, before or {}):
            results = selftest.run(plan, HERE, env_dir, links.get("stereo/.venv", prefix + "/stereo/.venv"), say)
        bad = [r for r in results if not r["ok"] and not r.get("waits")]
        if bad and (plan["strict"] or bad[0]["feature"] == "worker"):
            raise Stop("the self-test failed, so nothing was switched%s" % (
                ": the worker you had stays as it was (--ignore-selftest switches all the same)" if plan["had"] else ""))
    cfg = make_config(plan)
    switch_code(plan, links)
    write_file(prefix + "/.install/settings.json", json.dumps(
        {"features": plan["features"], "service": plan["service"], "cuda": plan["cuda"], "ld": cuda_dirs(prefix, env_dir),
         "host": cfg.get("host") or "127.0.0.1", "state": state, "managed": not plan["adopted"] or plan["refresh"],
         "selftest": [{k: r[k] for k in ("feature", "ok")} for r in results], "at": int(time.time())}, indent=1) + "\n")
    used = {os.path.realpath(prefix + "/" + l) for l in (".venv", "stereo/.venv")}
    used |= {os.path.realpath(t) for t in (load_json(prefix + "/.install/previous/links.json", {}) or {}).values()}
    for folder in glob.glob(prefix + "/venvs/*"):
        if os.path.realpath(folder) not in used:
            shutil.rmtree(folder, ignore_errors=True)    # this script's own, and neither current nor previous
    shutil.rmtree(prefix + "/.install/tmp", ignore_errors=True)


# ------------------------------------------------------------------ the unit --

def unit_text(plan, ld):
    prefix = plan["prefix"]
    good = re.compile(re.escape(prefix) + r"/\.venv/lib/python3\.\d+/site-packages/nvidia/[\w-]+/lib")
    if any(not good.fullmatch(d) for d in ld):
        raise Stop("unexpected library folder in settings.json")
    with open(os.path.join(HERE, "atrihord-vision.service.in"), encoding="utf-8") as fh:
        text = fh.read()
    system = plan["service"] == "system"
    text = re.sub(r"^#system (.*)$", r"\1" if system else "#drop", text, flags=re.M)
    text = "\n".join(line for line in text.split("\n") if line != "#drop")
    for key, value in {"PREFIX": prefix, "USER": plan["user"], "PORT": str(plan["port"]), "LD": ":".join(ld),
                       "TARGET": "multi-user.target" if system else "default.target",
                       "GROUPS": " ".join(g for g in ("video", "render") if re.search(r"^%s:" % g, read("etc/group"), re.M))}.items():
        text = text.replace("@%s@" % key, value)
    return re.sub(r"^\w+=\n", "", text, flags=re.M)      # e.g. no such groups here


# ------------------------------------------------------------------ all of it --

def as_worker(plan):
    return ["sudo", "-u", plan["user"], "-H", "--"] if plan["service"] == "system" else []


def hand_over(plan):
    """This folder, and the DLL, into <prefix>/.install/src, written by the worker's user: root copies nothing
    into a folder somebody else may write to."""
    src = plan["prefix"] + "/.install/src"
    if os.path.realpath(HERE).startswith(os.path.realpath(plan["prefix"]) + os.sep):
        raise Stop("run install.sh from a checkout (or a copy of vision/) outside %s" % plan["prefix"])
    who = as_worker(plan)
    run(who + ["rm", "-rf", src], show=False)
    run(who + ["mkdir", "-p", src], show=False)
    extra = ["-C", os.path.dirname(plan["dll"]), "--transform", "s|^%s$|lsfg-vk.dll|" % re.sub(r"([\\.*[\]^$|&])", r"\\\1", os.path.basename(plan["dll"])),
             os.path.basename(plan["dll"])] if plan["dll"] else []
    tar = subprocess.Popen(["tar", "-C", HERE, "--exclude", "__pycache__", "--exclude", "*_config.json", "-cf", "-", "."] + extra,
                           stdout=subprocess.PIPE)
    done = subprocess.run(who + ["tar", "-xf", "-", "--no-same-owner", "-C", src], stdin=tar.stdout)
    tar.stdout.close()
    if tar.wait() or done.returncode:
        raise Stop("copying the source to %s failed" % src)
    return src


def config_of(plan):
    """vision_config.json, read as the worker's user when it is not ours to read."""
    path = plan["prefix"] + "/vision_config.json"
    code, text = out(as_worker(plan) + ["cat", path], timeout=300)
    try:
        return json.loads(text)
    except ValueError:
        raise Stop("could not read " + path)


def show_token(plan, cfg):
    where = "http://%s:%d" % (plan["unit_env"].get("MEDIA_VISION_HOST") or cfg.get("host") or "127.0.0.1", plan["port"])
    say("  On the server: Settings > Vision worker")
    say("    Address  " + where)
    if not cfg.get("token"):
        say("    Token    none is set")
    elif not tty_write("    Token    %s\n" % cfg["token"]):
        say("    Token    not shown without a terminal: vision/install.sh --prefix %s --show-token" % plan["prefix"])


def control(plan):
    return {"system": ["sudo", "systemctl"], "user": ["systemctl", "--user"]}.get(plan["service"])


def verify(plan, cfg, tries=30):
    """The real port: answers, wants the token, and takes it."""
    base = "http://%s:%d" % (plan["unit_env"].get("MEDIA_VISION_HOST") or cfg.get("host") or "127.0.0.1", plan["port"])
    for _ in range(tries):
        if call(base, "/v1/status", timeout=3)[0] == 200:
            break
        time.sleep(1)
    else:
        raise Stop("the worker does not answer on %s. Its log: journalctl %s%s -n 50" % (
            base, "--user " if plan["service"] == "user" else "", "-u " + plan["unit"]))
    if cfg.get("token"):
        if call(base, "/v1/gpu")[0] != 401:
            raise Stop("the worker answers WITHOUT the token. Stop it: %s stop %s" % (shown(control(plan)), plan["unit"]))
        if call(base, "/v1/gpu", cfg["token"])[0] != 200:
            raise Stop("the worker does not take its own token")
    say("  it runs, and only answers with the token" if cfg.get("token") else "  it runs")


def finish(plan, last, selftest_ok):
    settings = load_json(plan["prefix"] + "/.install/settings.json", {}) or {}
    if plan["service"] != "none":
        head("The service")
        if plan["own_unit"]:
            tmp = os.path.join(os.environ.get("TMPDIR") or "/tmp", "atrihord-vision-%s.service" % secrets.token_hex(6))
            write_file(tmp, unit_text(plan, settings.get("ld", [])), 0o600)
            try:
                if plan["service"] == "system":
                    for cmd in last:
                        run(["sudo"] + [tmp if c == plan["unit"] and cmd[0] == "install" else c for c in cmd])
                else:
                    folder = os.path.expanduser("~/.config/systemd/user")
                    os.makedirs(folder, exist_ok=True)
                    shutil.copyfile(tmp, os.path.join(folder, plan["unit"]))
                    for cmd in (["daemon-reload"], ["enable", plan["unit"]], ["restart", plan["unit"]]):
                        run(["systemctl", "--user"] + cmd)
                    say("  It runs while you are logged in. To start it with the machine: sudo loginctl enable-linger " + (os.environ.get("USER") or ""))
            finally:
                os.remove(tmp)
        else:
            run(control(plan) + ["restart", plan["unit"]])
    cfg = config_of(plan)
    if plan["service"] != "none":
        verify(plan, cfg)
    head("Done" if selftest_ok else "Installed, but not everything works")
    show_token(plan, cfg)
    host = str(cfg.get("host") or "127.0.0.1")
    if not host.startswith("127."):
        say("  Firewall: this script changed nothing. Without one, every machine in the network reaches the worker. For example:")
        say("    sudo ufw allow from ADDRESS_OF_THE_SERVER to any port %d proto tcp" % plan["port"])
        say("  The connection is not encrypted: use it inside a network you trust, or through a VPN.")
    if {"tags", "captions", "faces", "names"} & set(plan["features"]):
        say("  Tags, captions and faces are asked for by media_indexer.py on the server. It has to run there as well.")
    if plan["service"] == "none":
        say("  Start it: MEDIA_VISION_PORT=%d HF_HOME=%s/hf LD_LIBRARY_PATH=%s %s/.venv/bin/python %s/vision_worker.py"
            % (plan["port"], plan["prefix"], ":".join(settings.get("ld", [])), plan["prefix"], plan["prefix"]))


def parse(argv):
    ap = argparse.ArgumentParser(prog="vision/install.sh", description="Installs or updates AtriHord's GPU worker on this machine. "
                                 "Safe to run again: it adds what is missing.")
    ap.add_argument("--features", help="exactly these, comma-separated, or all / none / default; +NAME adds one to what is there: " + ", ".join(FEATURES))
    ap.add_argument("--prefix", default=PREFIX, help="install folder (default %(default)s)")
    ap.add_argument("--listen", metavar="ADDRESS", help="the one address to listen on (default 127.0.0.1)")
    ap.add_argument("--port", type=int, help="default %d" % PORT)
    ap.add_argument("--hours", help="when library work may run: any (default), or 02:30-08:00")
    ap.add_argument("--dll", metavar="PATH", help="lsfg-vk.dll from your own Lossless Scaling")
    ap.add_argument("--python", metavar="PATH", help="the Python to use, 3.10 to 3.14 (3.13 for 2D to 3D)")
    ap.add_argument("--service", choices=("system", "user", "none"), help="default: system")
    ap.add_argument("--user", default=SERVICE, help="who the system service runs as (default %(default)s)")
    ap.add_argument("--accept-noncommercial", dest="accept", default="", metavar="FEATURES",
                    help="accept the non-commercial licences of these features")
    ap.add_argument("--upgrade-packages", action="store_true", help="also replace packages and programs of an install made by hand")
    ap.add_argument("--no-apt", action="store_true", help="install no system packages, only name them")
    ap.add_argument("--yes", action="store_true", help="ask nothing, take the defaults")
    ap.add_argument("--plain", action="store_true", help="ask line by line, without the full-screen installer")
    ap.add_argument("--dry-run", action="store_true", help="show the plan and stop")
    ap.add_argument("--skip-selftest", action="store_true")
    ap.add_argument("--ignore-selftest", action="store_true", help="switch to the new version even if a feature fails")
    ap.add_argument("--rollback", action="store_true", help="back to the version before the last update")
    ap.add_argument("--show-token", action="store_true", help="show the address and token again")
    ap.add_argument("--build", metavar="PLAN", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    args.prefix = os.path.abspath(args.prefix)
    if not re.fullmatch(r"/[\w./-]+", args.prefix) and os.name != "nt":
        ap.error("--prefix: only letters, digits, and . _ - / please")
    if args.port is not None and not 1024 <= args.port <= 65535:
        ap.error("--port: 1024 to 65535")
    args.accept = [w for w in args.accept.split(",") if w]
    if set(args.accept) - set(FEATURES):
        ap.error("--accept-noncommercial: no such feature: " + ", ".join(sorted(set(args.accept) - set(FEATURES))))
    return args


def small_plan(args):
    """For --rollback and --show-token: who owns it and how it runs."""
    unit = unit_of(args.prefix)
    settings = load_json(args.prefix + "/.install/settings.json", {}) or {}
    mode = unit["mode"] if unit else args.service or settings.get("service") or "none"
    return {"prefix": args.prefix, "service": mode, "user": (unit or {}).get("user") or args.user, "unit": unit["unit"] if unit else "",
            "unit_env": unit["env"] if unit else {}, "port": args.port or int((unit or {"env": {}})["env"].get("MEDIA_VISION_PORT", PORT))}


def main(argv=None):
    args = parse(argv)
    if args.build:
        plan = load_json(args.build)
        if args.rollback:
            rollback(args.prefix)
        else:
            build(plan)
        return 0
    if getattr(os, "geteuid", lambda: 1)() == 0 and args.service != "none":
        raise Stop("run this as yourself, not as root: it calls sudo for the few commands that need it, and shows them first")
    if args.show_token:
        plan = small_plan(args)
        show_token(plan, config_of(plan))
        return 0
    if args.rollback:
        plan = small_plan(args)
        run(as_worker(plan) + ["python3", plan["prefix"] + "/.install/src/installer.py", "--prefix", plan["prefix"], "--rollback", "--build", "-"])
        if control(plan) and plan["unit"]:
            run(control(plan) + ["restart", plan["unit"]])
            verify(plan, config_of(plan))
        return 0

    interactive = sys.stdin.isatty() and sys.stdout.isatty() and not args.yes
    if interactive and not args.plain and not args.dry_run:
        import worker_wizard                        # the same questions on a full screen; it runs this again with the answers
        code = worker_wizard.run(sys.modules[__name__], args)
        if code is not None:
            return code
    cat = fetch_models.catalogue()
    info = look(args)
    features = choose_features(args, info, cat, interactive)
    plan = make_plan(args, info, features, choose_listen(args, info, interactive), choose_hours(args, info, interactive), cat)
    if plan["missing"] and (args.no_apt or not info["apt"]):
        text = "missing here: %s%s" % (", ".join(plan["missing"]), " (packages: %s)" % " ".join(plan["apt"]) if info["apt"] else "")
        if not args.dry_run:
            raise Stop(text + ". Install that first.")
        plan["warnings"].append(text)
        plan["apt"] = []
    user_exists = plan["service"] != "system" or out(["id", "-u", plan["user"]])[0] == 0
    first, last = root_commands(plan, user_exists)
    show_plan(plan, info, cat, first, last)
    if args.dry_run:
        say("\nDry run: nothing was changed.")
        return 0
    if (first or last) and not shutil.which("sudo"):
        raise Stop("sudo is not installed. Install it, or use --service user.")
    if not args.yes:
        if not interactive:
            raise Stop("no terminal to ask on. Look at the plan above, then run it again with --yes.")
        if not ask("Go ahead?", True):
            say("Nothing was changed.")
            return 1

    if first:
        head("As root")
        for cmd in first:
            run(["sudo"] + cmd)
    if plan["service"] != "system":
        os.makedirs(plan["prefix"], exist_ok=True)
    src = hand_over(plan)
    who = as_worker(plan)
    path = plan["prefix"] + "/.install/plan.json"
    sent = subprocess.run(who + ["tee", path], input=json.dumps(plan).encode(), stdout=subprocess.DEVNULL)
    if sent.returncode:
        raise Stop("could not write " + path)
    run(who + ["python3", src + "/installer.py", "--prefix", plan["prefix"], "--build", path], show=False)
    settings = load_json(plan["prefix"] + "/.install/settings.json", {}) or {}
    ok = all(r["ok"] for r in settings.get("selftest", []))
    finish(plan, last, ok)
    return 0 if ok else 3


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Stop, fetch_models.FetchError) as exc:
        sys.exit("\nerror: %s" % exc)
    except KeyboardInterrupt:
        sys.exit("\nstopped. Run it again to go on.")
