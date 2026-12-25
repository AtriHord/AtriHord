#!/usr/bin/env python3
"""Where the data goes: the storage part of install.sh. Standard library only.

It writes what the server already reads: atrihord.env (server.py loads it at every start) and "ai_data_dir" in
config.json. The downloads library is the exception: media_indexer.py, the Pixiv sync and others look in
web_files/downloads whatever MEDIA_LIBRARY_DIR says, so a chosen folder is linked there and every program finds
it. (A MEDIA_LIBRARY_DIR somebody set in atrihord.env is kept as the way.) Nothing is ever moved or removed, except
empty folders under web_files/downloads that stand where the link goes.

  install_storage.py ask|check|apply [--modules a,b] [--bulk-dir D] [--fast-dir D] [--<one folder>-dir D]
"""
import json
import os
import shlex
import shutil
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
# (key, option, label, kind, where under --bulk-dir/--fast-dir, the module it needs)
SETTINGS = (
    ("library", "--library-dir", "Downloads library", "bulk", "library", None),
    ("MEDIA_CACHE_DIR", "--cache-dir", "Big rebuildable files", "bulk", "cache", None),
    ("MEDIA_PREVIEW_DIR", "--preview-dir", "Thumbnails and face crops", "fast", "previews", None),
    ("ai_data_dir", "--ai-dir", "AI index", "fast", "ai_data", None),
    ("MEDIA_MUSIC_ORIGINALS_DIR", "--music-originals-dir", "Music files as they were", "bulk", "music-originals", "music"),
    ("MEDIA_3D_CACHE", "--3d-cache-dir", "2D to 3D cache", "bulk", None, "stereo3d"),
)
OPTIONS = ("--bulk-dir", "--fast-dir") + tuple(s[1] for s in SETTINGS)
DEFAULT = "default"                                 # typed: back to the folder inside the app
WHAT = {
    "library": "Everything that is downloaded. Grows with what you collect.",
    "MEDIA_CACHE_DIR": "Video copies and analysis, upscaled copies (20 GB at most unless Settings says more), 2D to 3D (150 GB at most).",
    "MEDIA_PREVIEW_DIR": "One small picture per file and per face. Many small files, read all the time.",
    "ai_data_dir": "The database of tags, captions and faces. Read all the time, grows with the library.",
    "MEDIA_MUSIC_ORIGINALS_DIR": "Each song as it was before its loudness was changed. Not rebuildable; up to the size of the music.",
    "MEDIA_3D_CACHE": "Converted videos and pictures. Inside the big rebuildable files unless named here.",
}


def usable(settings, modules):
    return [s for s in settings if s[5] is None or s[5] in modules]


def library_path(app):
    return os.path.join(app, "web_files", "downloads")


# -- what is set now ------------------------------------------------------------------------------------------------

def env_lines(app):
    try:
        with open(os.path.join(app, "atrihord.env"), encoding="utf-8") as fh:
            text = fh.read().rstrip("\n")
        return text.split("\n") if text else []     # as server.py reads it: only a line end ends a line
    except FileNotFoundError:
        return []


def env_key(line):
    line = line.strip()
    return line.partition("=")[0].strip() if "=" in line and not line.startswith("#") else None


def env_values(app):
    out = {}
    for line in env_lines(app):
        key = env_key(line)
        if key:
            out.setdefault(key, line.partition("=")[2].strip().strip("'\""))       # server.py: the first one wins
    return out


def read_config(app):
    """config.json as it is; {} when there is none. A file that cannot be read as one is not to be written over."""
    try:
        with open(os.path.join(app, "config.json"), encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("config.json is not what the server writes")
    return data


def current(app):
    """{key: folder} of what is set; a folder inside the app is not in it."""
    env = env_values(app)
    out = {s[0]: env[s[0]] for s in SETTINGS if env.get(s[0])}
    if env.get("MEDIA_LIBRARY_DIR"):
        out["library"] = env["MEDIA_LIBRARY_DIR"]
    elif os.path.islink(library_path(app)):
        out["library"] = os.path.normpath(os.path.join(os.path.dirname(library_path(app)), os.readlink(library_path(app))))
    ai = env.get("MEDIA_AI_DIR") or read_config(app).get("ai_data_dir")         # media_ai.py: the first of them holds
    if ai:
        out["ai_data_dir"] = ai
    return out


def places(app, key, values):
    """The folders this setting's files are in when `values` ({key: folder or DEFAULT}) hold, always in one order.
    None for the big rebuildable files without a folder of their own: those are in many places."""
    folder = values.get(key, DEFAULT)
    if folder != DEFAULT:
        return [os.path.join(folder, "thumbs"), os.path.join(folder, "faces")] if key == "MEDIA_PREVIEW_DIR" else [folder]
    if key == "MEDIA_3D_CACHE":
        cache = values.get("MEDIA_CACHE_DIR", DEFAULT)
        return [os.path.join(cache, "3d") if cache != DEFAULT else os.path.expanduser("~/.cache/atrihord-3d")]
    return {"library": [library_path(app)], "ai_data_dir": [os.path.join(app, "ai_data")],
            "MEDIA_PREVIEW_DIR": [os.path.join(app, "media_thumb_cache"), os.path.join(app, "media_face_cache")],
            "MEDIA_MUSIC_ORIGINALS_DIR": [os.path.join(os.path.dirname(app), "atrihord-music-originals")]}.get(key)


def has_files(path):
    """Is there anything under it that is not an empty folder? A link counts, and so does what cannot be looked into."""
    if not os.path.isdir(path):
        return False
    closed = []
    for root, dirs, files in os.walk(path, onerror=closed.append):
        if files or any(os.path.islink(os.path.join(root, d)) for d in dirs):
            return True
    return bool(closed)


def move_command(old, new):
    """Everything in `old`, hidden files too, into `new`, which it makes."""
    return "mkdir -p %s && find %s/ -mindepth 1 -maxdepth 1 -exec mv -t %s {} +" % (shlex.quote(new), shlex.quote(old), shlex.quote(new))


def running(app):
    """Is the server of this folder running?"""
    try:
        import safe_restart
        return bool(safe_restart.server_pid(app))
    except ImportError:
        return False


# -- the drives -----------------------------------------------------------------------------------------------------

LOCAL = ("ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "zfs", "jfs", "ntfs", "ntfs3", "exfat", "vfat", "bcachefs")
ELSEWHERE = ("nfs", "nfs4", "cifs", "smb3", "9p", "fuseblk", "fuse.mergerfs", "fuse.sshfs", "drvfs", "virtiofs")


def mounts(text):
    """[(device, mount point, type, read only, is it a place to offer)] from /proc/mounts."""
    out, seen = [], {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        device, point, kind, flags = parts[:4]
        point = point.replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\")
        offer = kind in LOCAL + ELSEWHERE and not point.startswith(("/boot", "/snap", "/usr/lib/wsl", "/mnt/wsl", "/init"))
        row = (device, point, kind, "ro" in flags.split(","), offer)
        if point in seen:
            out[seen[point]] = row                  # mounted over: the last one is what is there
        else:
            seen[point] = len(out)
            out.append(row)
    return out


def sys_read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()
    except OSError:
        return None


def block_kind(name, sys_block, depth=0):
    """"ssd", "hdd" or "unknown" for /sys/class/block/<name>. A virtual disk says "rotational" whatever it is on."""
    here = os.path.realpath(os.path.join(sys_block, name))
    if not os.path.isdir(here) or depth > 8:
        return "unknown"
    try:
        below = sorted(os.listdir(os.path.join(here, "slaves")))
    except OSError:
        below = []
    if below:                                       # device-mapper and md: what they stand on, when that is one kind
        kinds = {block_kind(n, sys_block, depth + 1) for n in below}
        return kinds.pop() if len(kinds) == 1 else "unknown"
    if name.startswith(("dm-", "md", "loop", "vd", "xvd", "nbd", "zram")):
        return "unknown"
    disk = here if os.path.isdir(os.path.join(here, "queue")) else os.path.dirname(here)     # a partition
    maker = (sys_read(os.path.join(disk, "device", "vendor")) or "") + " " + (sys_read(os.path.join(disk, "device", "model")) or "")
    if any(word in maker for word in ("QEMU", "Msft", "VMware", "VBOX", "Virtual")):
        return "unknown"
    return {"0": "ssd", "1": "hdd"}.get(sys_read(os.path.join(disk, "queue", "rotational")), "unknown")


def drive_kind(device, kind, sys_block, wsl):
    if wsl or kind not in LOCAL or kind == "zfs" or not device.startswith("/dev/"):
        return "unknown"
    return block_kind(os.path.basename(os.path.realpath(device)), sys_block)


SILENT = set()                                      # mounts that did not answer: not asked a second time


def free_space(point, usage, wait=2.0):
    """The free bytes, or None. A network drive whose server is gone never answers, so nobody waits for it."""
    if point in SILENT:
        return None
    got = []

    def look():
        try:
            got.append(usage(point).free)
        except OSError:
            got.append(None)

    thread = threading.Thread(target=look, daemon=True)
    thread.start()
    thread.join(wait)
    if not got:
        SILENT.add(point)
        return None
    return got[0]


def drives(text=None, sys_block="/sys/class/block", wsl=None, usage=shutil.disk_usage):
    """[{"mount", "free", "kind", "readonly", "offer"}] of this machine. "offer" is False for what is mounted but is no
    drive this knows: it is not listed, but a folder on it is on something mounted all the same."""
    if text is None:
        text = sys_read("/proc/mounts") or ""
    if wsl is None:
        wsl = "microsoft" in (sys_read("/proc/sys/kernel/osrelease") or "").lower()
    out = []
    for device, point, fstype, readonly, offer in mounts(text):
        free = free_space(point, usage) if offer else None
        out.append({"mount": point, "free": free, "kind": drive_kind(device, fstype, sys_block, wsl) if free is not None else "unknown",
                    "readonly": readonly, "offer": offer})
    return out


def mount_of(path, found):
    best = None
    for d in found:
        if path == d["mount"] or path.startswith(d["mount"].rstrip("/") + "/"):
            if best is None or len(d["mount"]) > len(best["mount"]):
                best = d
    return best


def size(n):
    return "%.1f TB" % (n / 1e12) if n >= 1e12 else "%.0f GB" % (n / 1e9)


KIND = {"ssd": "SSD", "hdd": "spinning disk", "unknown": "unknown"}


def drive_rows(found):
    return ["%-28s %9s free   %s%s" % (d["mount"], "?" if d["free"] is None else size(d["free"]), KIND[d["kind"]],
                                       ", read only" if d["readonly"] else "")
            for d in found if d.get("offer", True)]


def recommend(app, found):
    """(bulk folder, fast folder) when there are both a spinning disk and an SSD, else None. Only folders this account
    can make are named: "" for a drive where there is none."""
    slow = [d for d in found if d["kind"] == "hdd" and not d["readonly"]]
    fast = [d for d in found if d["kind"] == "ssd" and not d["readonly"]]
    if not slow or not fast:
        return None
    bulk = max(slow, key=lambda d: d["free"])
    quick = mount_of(app, fast) or max(fast, key=lambda d: d["free"])

    def place(drive, name, key):
        home = os.path.expanduser("~")
        for folder in (drive["mount"], home):
            if folder == drive["mount"] or mount_of(os.path.realpath(home), found) is drive:
                path = os.path.join(folder, name)
                if not refuse(app, key, path, {}, found):
                    return path
        return ""

    both = place(bulk, "atrihord", "MEDIA_CACHE_DIR"), place(quick, "atrihord-fast", "MEDIA_PREVIEW_DIR")
    return both if any(both) else None


# -- what was chosen ------------------------------------------------------------------------------------------------

def chosen(options, modules, app):
    """{key: folder or DEFAULT} from the options; a single folder wins over --bulk-dir and --fast-dir."""
    out = {}
    for key, option, _label, kind, under, _module in usable(SETTINGS, modules):
        both = options.get("--%s-dir" % kind)
        if options.get(option):
            out[key] = options[option]
        elif both and under:
            out[key] = DEFAULT if both == DEFAULT else os.path.join(both, under)

    def tidy(v):
        v = os.path.normpath(os.path.expanduser(v))
        return "/" + v.lstrip("/") if v.startswith("/") else v              # normpath keeps "//"

    return {k: tidy(v) if v.startswith(("/", "~")) else v for k, v in out.items()}


def within(path, folder):
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def nearest(path):
    while not os.path.exists(path) and os.path.dirname(path) != path:
        path = os.path.dirname(path)
    return path


def refuse(app, key, path, everything, found):
    """What is wrong with `path` for this setting, or "". `everything` is {key: folder} of all that will be set."""
    if path == DEFAULT:
        return ""
    if not path.startswith("/"):
        return "%s is not an absolute path." % path
    if not path.isprintable() or any(c in path for c in "\"'\\$") or path != path.strip():
        return "Quotes, backslashes, $ and invisible characters cannot be written to atrihord.env: choose another name."
    real = os.path.realpath(path)
    home = os.path.realpath(app)
    linked = os.path.realpath(library_path(app))
    if within(real, home) and not (key == "library" and real == linked):
        return "%s is inside the app folder, which is the default: leave it empty for that." % path
    if within(home, real):
        return "The app folder is inside %s." % path
    for other, folder in everything.items():
        if other == key or folder == DEFAULT:
            continue
        there = os.path.realpath(folder)
        nested = (key == "MEDIA_3D_CACHE" and other == "MEDIA_CACHE_DIR") or (other == "MEDIA_3D_CACHE" and key == "MEDIA_CACHE_DIR")
        if (within(real, there) or within(there, real)) and not (nested and real != there):
            return "%s and the folder of \"%s\" are inside one another." % (path, next(s[2] for s in SETTINGS if s[0] == other))
    mount = mount_of(real, found)
    if any(within(real, top) for top in ("/mnt", "/media", "/run/media")) and (mount is None or mount["mount"] in ("/", "/run")):
        return "Nothing is mounted for %s: it would be written on the system disk." % path
    if mount and mount["readonly"]:
        return "%s is mounted read only." % mount["mount"]
    there = nearest(path)
    if not os.path.isdir(there):
        return "%s is a file, not a folder." % there
    if not os.access(there, os.W_OK | os.X_OK):
        if os.path.lexists(path) or not os.access(there, os.X_OK):         # never a command that takes over what is there
            return "This account cannot write to %s. Choose another folder, or a new one inside it." % there
        return ("This account cannot write to %s. Make the folder first:  sudo install -d -o \"$(id -un)\" -m 755 %s"
                % (there, shlex.quote(path)))
    return ""


def review(app, wanted, modules, found):
    """-> (changes {key: folder or DEFAULT}, lines of the plan, refusals). Lines are (text, is a warning)."""
    now = current(app)
    everything = dict(now)
    everything.update(wanted)
    in_env = env_values(app)
    changes, lines, refused = {}, [], []
    for key, option, label, kind, _under, _module in usable(SETTINGS, modules):
        folder = everything.get(key, DEFAULT)
        shown = "in the app folder" if folder == DEFAULT else folder
        if key == "MEDIA_3D_CACHE" and folder == DEFAULT:      # it is never in the app folder: the module refuses that
            shown = places(app, key, everything)[0]
        lines.append(("  %-26s %s" % (label, shown), False))
        gone = folder != DEFAULT and not os.path.isdir(folder)
        if key not in wanted:
            if gone:
                lines.append(("    is not there: is its drive mounted?", True))
            continue
        if wanted[key] == now.get(key, DEFAULT) and not gone:
            continue
        wrong = refuse(app, key, wanted[key], everything, found)
        if not wrong and key == "library" and not in_env.get("MEDIA_LIBRARY_DIR") and not os.path.islink(library_path(app)) \
                and has_files(library_path(app)):
            wrong = "%s holds files. Move them first, then run this again:  %s" % (library_path(app), move_command(library_path(app), wanted[key]))
        if wrong:
            refused.append("%s: %s" % (label, wrong))
            continue
        changes[key] = wanted[key]
        new = wanted[key]
        if new != DEFAULT:
            mount = mount_of(os.path.realpath(new), found)
            if kind == "fast" and mount and mount["kind"] == "hdd":
                lines.append(("    on a spinning disk: it will be slow there", True))
            if os.path.isdir(new) and os.listdir(new):
                lines.append(("    %s is not empty" % new, True))
            if "stereo3d" in modules and key in ("MEDIA_CACHE_DIR", "MEDIA_3D_CACHE") and within(new, "/data2"):
                lines.append(("    2D to 3D refuses a cache under /data2", True))
        before, after = places(app, key, now) or [], places(app, key, everything) or []
        for i, old in enumerate(before):
            if not has_files(old):
                continue
            lines.append(("    the files in %s stay there" % old, True))
            lines.append(("    to move them, with AtriHord stopped:  " + move_command(old, after[i]) if after
                          else "    they are not needed: AtriHord makes them again", True))
    if changes and running(app):
        lines.append(("  AtriHord is running: stop it before you go on, or it works with some of the new folders at once and "
                      "with the others only after a restart", True))
    return changes, lines, refused


# -- writing it down --------------------------------------------------------------------------------------------------

def replace_file(path, text):
    """The file, or the one it is a link to, in one step. It may hold secrets, so nobody else can read the new one
    before it has the old one's mode."""
    path = os.path.realpath(path)
    part = path + ".part"
    if os.path.lexists(part):
        os.remove(part)
    try:
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        if os.path.exists(path):
            was = os.stat(path)
            if hasattr(os, "chown") and os.geteuid() == 0:
                os.chown(part, was.st_uid, was.st_gid)
            os.chmod(part, was.st_mode & 0o777)
        else:
            mask = os.umask(0)
            os.umask(mask)
            os.chmod(part, 0o666 & ~mask)
        os.replace(part, path)
    except BaseException:
        if os.path.lexists(part):
            os.remove(part)
        raise


def write_env(app, values):
    """{name: value or None} into atrihord.env; every other line stays as it is."""
    out, done = [], set()
    for line in env_lines(app):
        key = env_key(line)
        if key not in values:
            out.append(line)
        elif key not in done and values[key] is not None:
            out.append("%s=%s" % (key, values[key]))
        if key in values:
            done.add(key)
    out += ["%s=%s" % (k, v) for k, v in values.items() if k not in done and v is not None]
    if out != env_lines(app):
        replace_file(os.path.join(app, "atrihord.env"), "\n".join(out) + "\n")


def set_library(app, folder):
    link = library_path(app)
    os.makedirs(os.path.dirname(link), exist_ok=True)
    if env_values(app).get("MEDIA_LIBRARY_DIR"):
        write_env(app, {"MEDIA_LIBRARY_DIR": None if folder == DEFAULT else folder})
        return
    if os.path.islink(link):
        os.remove(link)                             # the link only: what it points to stays
    elif os.path.isdir(link):
        for root, _dirs, _files in os.walk(link, topdown=False):
            os.rmdir(root)                          # refuses anything that is not empty
    if folder == DEFAULT:
        os.makedirs(link, exist_ok=True)
    else:
        os.symlink(folder, link)


def apply(app, changes):
    for key, folder in changes.items():
        if folder != DEFAULT:
            os.makedirs(folder, exist_ok=True)
    if "MEDIA_CACHE_DIR" in changes or "MEDIA_3D_CACHE" in changes:    # the 2D to 3D module never makes its folder
        os.makedirs(places(app, "MEDIA_3D_CACHE", dict(current(app), **changes))[0], exist_ok=True)
    if "library" in changes:
        set_library(app, changes["library"])
    env = {k: None if v == DEFAULT else v for k, v in changes.items() if k.startswith("MEDIA_")}
    if "ai_data_dir" in changes and env_values(app).get("MEDIA_AI_DIR"):           # it holds before config.json does
        env["MEDIA_AI_DIR"] = None if changes["ai_data_dir"] == DEFAULT else changes["ai_data_dir"]
    if env:
        write_env(app, env)
    if "ai_data_dir" in changes:
        data = read_config(app)
        if changes["ai_data_dir"] == DEFAULT:
            data.pop("ai_data_dir", None)
        else:
            data["ai_data_dir"] = changes["ai_data_dir"]
        replace_file(os.path.join(app, "config.json"), json.dumps(data, indent=4, ensure_ascii=False))


# -- the command line ---------------------------------------------------------------------------------------------------

def ask(app, modules, say, read):
    """The two questions, line by line. -> the options they make."""
    found, now = drives(), current(app)
    say("\nWhere should the data go? Drives of this machine:\n")
    for row in drive_rows(found):
        say("  %s\n" % row)
    better = recommend(app, found)
    if better:
        say("Suggested: bulk data on the spinning disk%s, fast data on the SSD%s.\n" % tuple(" (%s)" % b if b else "" for b in better))
    out = []
    for kind, what, one in (("bulk", "Bulk data (downloads, big rebuildable files)", "library"),
                            ("fast", "Fast data (thumbnails, AI index)", "ai_data_dir")):
        kept = "as now: %s" % now[one] if now.get(one) else "in the app folder"
        while True:
            typed = read("%s, a folder [enter: %s]: " % (what, kept)).strip()
            if not typed:
                break
            options = {"--%s-dir" % kind: typed}
            refused = review(app, chosen(options, modules, app), modules, found)[2]
            if not refused:
                out += ["--%s-dir" % kind, typed]
                break
            for line in refused:
                say("  %s\n" % line)
    return out


def parse(argv):
    """-> (modules, {option: value})"""
    modules, options = [], {}
    rest = list(argv)
    while rest:
        name = rest.pop(0)
        if name not in OPTIONS + ("--modules",) or not rest:
            sys.exit("install_storage.py: %s needs a value, or is no option of it" % name)
        if name == "--modules":
            modules = [m for m in rest.pop(0).split(",") if m]
        else:
            options[name] = rest.pop(0)
    return modules, options


def main(argv, app=HERE):
    if not argv or argv[0] not in ("ask", "check", "apply"):
        sys.exit(__doc__)
    modules, options = parse(argv[1:])
    try:
        if argv[0] == "ask":                        # prompts on the terminal, the options they make on stdout
            with open("/dev/tty", "r") as tty, open("/dev/tty", "w") as out:
                def read(prompt):
                    out.write(prompt)
                    out.flush()
                    return tty.readline()

                for word in ask(app, modules, lambda t: (out.write(t), out.flush()), read):
                    print(word)
            return 0
        changes, lines, refused = review(app, chosen(options, modules, app), modules, drives())
        for text in refused:
            print("  refused    %s" % text)
        if refused:
            return 1
        if argv[0] == "check":
            for text, _warning in lines:
                print(text)
        else:
            apply(app, changes)
            for key, folder in changes.items():
                print("  %-26s %s" % (next(s[2] for s in SETTINGS if s[0] == key), "in the app folder" if folder == DEFAULT else folder))
        return 0
    except (OSError, ValueError) as exc:
        print("  The folders were not set: %s" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
