#!/usr/bin/env python3
"""Which AtriHord a new install gets: the last release, or the latest version on main. Standard library only.

    python3 install_version.py ask                          line by line, at a terminal (install.sh --plain)
    python3 install_version.py take release|latest [--unsigned]

Both put the chosen version into this folder and write the choice down as the channel of later updates. The full
screen (install_wizard.py) uses the same functions. Exit code 97: the files were changed, so install.sh starts again
as the installer of that version; 0: this folder has it already, or is to stay as it is.

What the versions are, and whether their files are the listed ones, is core_update.py's to say. That one also updates
a server that has run, forward only. Here nothing has run yet, so a fresh checkout of main may go back to the release.
"""
import json
import os
import shutil
import sys

import core_update as cu
import install_storage

AGAIN = 97
CHOSEN = "ATRIHORD_VERSION_CHOSEN"                  # in the environment once the question is answered
LABELS = {"release": "The last release", "latest": "The latest on main"}
HINTS = {"release": "Finished versions only. Updates offer the next release.",
         "latest": "Every change as soon as it is pushed; it may be unfinished. Updates offer each new one."}
# What a server that has run leaves behind (config.json and atrihord.env may be the installer's own).
LIVED_IN = ("venv", "users.json", "roots.json", "tasks.json", "favorites.json", "core_update_state.json")
RAN = ("AtriHord is installed in this folder already. It is updated in Settings, Server, Update, or with: "
       "python3 core_update.py fetch --channel %s")


def fresh():
    return not any(os.path.lexists(os.path.join(cu.BASE_DIR, name)) for name in LIVED_IN)


def offers():
    """[{"channel", "found", "version", "same": this folder has exactly it, "error": why there is none}], the release first."""
    out = []
    for channel in ("release", "latest"):
        o = {"channel": channel, "found": None, "version": "", "same": False, "error": ""}
        try:
            found = cu.check(force=True, channel=channel)
            if found["list"]:
                write, remove, _local = cu.plan(found["list"])
                o.update(found=found, version=found["list"]["version"], same=not write and not remove)
            else:
                o["error"] = cu.NO_RELEASE
        except (cu.UpdateError, OSError) as e:
            o["error"] = str(e)
        out.append(o)
    return out


def choices(found):
    """[(channel, or "" to leave this folder as it is, label, hint)], the default first."""
    rows = [(o["channel"], "%s: %s%s" % (LABELS[o["channel"]], o["version"], " (it is in this folder)" if o["same"] else ""),
             HINTS[o["channel"]]) for o in found if o["found"]]
    if not any(o["same"] for o in found):
        rows.append(("", "What is in this folder: %s" % (cu.disk_version() or "unknown version"), "Nothing is fetched."))
    return rows


def unavailable(found):
    return ["%s: %s." % (LABELS[o["channel"]], o["error"].rstrip(".")) for o in found if o["error"]]


def take(offer, unsigned_ok=False):
    """Put it in place and remember the channel. -> whether files were changed. Raises cu.UpdateError."""
    found, changed = offer["found"], False
    if not found:
        raise cu.UpdateError(offer["error"])
    if not fresh():
        raise cu.UpdateError(RAN % offer["channel"])
    if not offer["same"]:
        if found["unsigned"] and not unsigned_ok:
            raise cu.Unsigned(found["unsigned"])
        (_take_git if cu.is_git() else _take_files)(found)
        changed = True
    config = install_storage.read_config(cu.BASE_DIR)
    config["core_update"] = dict(config.get("core_update") or {}, channel=offer["channel"])
    install_storage.replace_file(os.path.join(cu.BASE_DIR, "config.json"), json.dumps(config, indent=4, ensure_ascii=False))
    return changed


def _take_git(found):
    cu._refuse_dirty()
    remote, holds = cu._git_holds(found)
    head = cu._git_line("rev-parse", "HEAD")
    if not any(cu._git_ancestor(head, commit) for commit in holds):
        # Back is fine as long as nothing gets lost: everything here has to be on main there.
        cu._git("fetch", "--quiet", "--no-tags", remote, "refs/heads/" + cu.CHANNELS["latest"], timeout=900)
        if not cu._git_ancestor(head, cu._git_line("rev-parse", "FETCH_HEAD")):
            raise cu.UpdateError("this git checkout has commits that %s does not have: change its version with git" % remote)
    cu._git("reset", "--quiet", "--keep", holds[0])


def _take_files(found):
    listing = found["list"]
    write, remove, local = cu.plan(listing)
    if local:
        raise cu.UpdateError("changed in this folder: %s" % cu._some(local))
    for path in write + remove + [cu.LIST_NAME, cu.SIG_NAME]:
        cu._check_target(path)
    new = os.path.join(cu.FILES_DIR, "install-" + cu._new_id())
    try:
        os.makedirs(new)
        cu._download(listing, write, new)                       # all of it is here and checked before the first file moves
        files = {path: os.path.join(new, *path.split("/")) for path in write}
        files.update(dict.fromkeys(remove))
        for name, data in ((cu.LIST_NAME, found["raw"]), (cu.SIG_NAME, found["sig"])):
            files[name] = os.path.join(new, name) if data is not None else None
            if data is not None:
                cu._write_new(files[name], data)
        for path in sorted(files, key=lambda p: (p == "VERSION", p)):
            cu._put(path, files[path])
    finally:
        shutil.rmtree(new, ignore_errors=True)


# -- the command line -----------------------------------------------------------------------------------------------------

def ask(say, read):
    """-> whether files were changed."""
    say("\nWhich version of AtriHord?\n")
    found = offers()
    rows = choices(found)
    for line in unavailable(found):
        say("  %s\n" % line)
    for i, (_channel, label, hint) in enumerate(rows, 1):
        say("  %d) %s\n     %s\n" % (i, label, hint))
    while True:
        typed = read("Number [1]: ")
        if not typed:                                          # the terminal is gone
            raise cu.UpdateError("no answer")
        typed = typed.strip() or "1"
        if not (typed.isascii() and typed.isdigit() and 1 <= int(typed) <= len(rows)):
            continue
        channel = rows[int(typed) - 1][0]
        if not channel:
            return False
        offer = next(o for o in found if o["channel"] == channel)
        unsigned = bool(offer["found"]["unsigned"]) and not offer["same"]
        if unsigned:
            say("WARNING: %s\n" % cu.UNSIGNED_WARNING)
            if read("Take it anyway? Type yes: ").strip().lower() != "yes":
                continue
        return take(offer, unsigned)


def main(argv):
    try:
        if argv == ["ask"]:
            if not fresh():
                return 0
            with open("/dev/tty", "r") as tty, open("/dev/tty", "w") as out:
                def say(text):
                    out.write(text)
                    out.flush()

                changed = ask(say, lambda prompt: (say(prompt), tty.readline())[1])
        elif argv[:1] == ["take"] and argv[1:2] and argv[1] in cu.CHANNELS and argv[2:] in ([], ["--unsigned"]):
            if not fresh():
                raise cu.UpdateError(RAN % argv[1])
            offer = next(o for o in offers() if o["channel"] == argv[1])
            if offer["found"] and offer["found"]["unsigned"] and not offer["same"]:
                print("WARNING: " + cu.UNSIGNED_WARNING, file=sys.stderr)
                if not argv[2:]:
                    raise cu.UpdateError("nothing was fetched. To install anyway, add --unsigned")
            changed = take(offer, bool(argv[2:]))
        else:
            sys.exit(__doc__)
    except (cu.UpdateError, OSError, ValueError) as e:
        print("The version was not changed: %s" % e, file=sys.stderr)
        return 1
    if changed:
        print("This folder has AtriHord %s now." % cu.disk_version(), flush=True)
    return AGAIN if changed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
