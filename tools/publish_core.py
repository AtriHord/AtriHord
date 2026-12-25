#!/usr/bin/env python3
"""Write and sign core.json, the list Settings -> Update installs AtriHord itself from (core_update.py).

    python3 tools/publish_core.py --key <secret key file>     # the key of tools/publish_modules.py
    python3 tools/publish_core.py --unsigned                  # without the key: every install from it shows a warning
    python3 tools/publish_core.py --check                     # is the list of HEAD one that servers can install from?

On GitHub every push to main becomes a version without a signature (tools/release.py). To sign what is there: pull, run this
with --key, commit core.json and core.json.sig, push. The next push of something else is a version without a signature
again; servers on the channel "Release" get what tools/release.py --promote picks.

A release is two commits: the one that raises VERSION, then this tool and a commit of core.json (and core.json.sig).
The list describes the commit it is made on, HEAD, by its id: servers download the files from there. So both commits
have to reach the branch as they are. A rebase or a squash gives the first one another id; run this again then.
main may move on afterwards; servers get the files of the list until the next one is published.
"""
import argparse
import base64
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.join(HERE, "tools"))
import atri_ed25519                    # noqa: E402
import core_update as cu               # noqa: E402
import module_manager as mm            # noqa: E402


def build():
    dirty = cu._git_dirty()
    if dirty:
        raise SystemExit("commit first, the list describes HEAD: %s" % cu._some(dirty))
    commit = cu._git_line("rev-parse", "HEAD")
    files = cu.git_tree(commit)
    for name in (cu.LIST_NAME, cu.SIG_NAME):
        files.pop(name, None)
    version = cu._git_blobs([commit + ":VERSION"])[0].decode("utf-8").strip()
    return {"format": 1, "version": version, "commit": commit,
            "generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "system": cu.parse_system(cu._git_blobs([commit + ":" + cu.SYSTEM_FILE])[0].decode("utf-8")),
            "files": files}


def published():
    """The list in this checkout, or None."""
    try:
        with open(os.path.join(cu.BASE_DIR, cu.LIST_NAME), "rb") as fh:
            return cu.parse_list(fh.read())
    except FileNotFoundError:
        return None


def check():
    """The list of HEAD names a commit HEAD descends from, and exactly the files of that commit."""
    old = published()
    if not old:
        raise SystemExit("there is no core.json")
    if not cu._git_ancestor(old["commit"], "HEAD"):
        raise SystemExit("core.json names the commit %s, which is not in this branch (rebased?): publish again" % old["commit"][:7])
    files = cu.git_tree(old["commit"])
    for name in (cu.LIST_NAME, cu.SIG_NAME):
        files.pop(name, None)
    if files != old["files"]:
        raise SystemExit("core.json does not name the files of its commit: publish again")
    print("core.json: %s, %d files of commit %s" % (old["version"], len(files), old["commit"][:7]))


def write(new, seed=None):
    """core.json for what build() returned, and its signature when there is a key (seed)."""
    old = published()
    if old and old["version"] == new["version"] and old["files"] != new["files"]:
        raise cu.UpdateError("%s is published already, with other files: raise VERSION first" % new["version"])
    raw = (json.dumps(new, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    cu.parse_list(raw)                           # what a server will do with it
    sig_path = os.path.join(cu.BASE_DIR, cu.SIG_NAME)
    with open(os.path.join(cu.BASE_DIR, cu.LIST_NAME), "wb") as fh:
        fh.write(raw)
    if seed:
        with open(sig_path, "w", encoding="ascii", newline="\n") as fh:
            fh.write(base64.b64encode(atri_ed25519.sign(seed, raw)).decode("ascii") + "\n")
    elif os.path.exists(sig_path):               # it would be the signature of another list
        os.remove(sig_path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--key", help="secret key file (64 hex digits)")
    g.add_argument("--unsigned", action="store_true", help="write core.json without a signature")
    g.add_argument("--check", action="store_true", help="only look at the list that is there")
    a = ap.parse_args()
    try:
        if a.check:
            return check()
        seed = None
        if a.key:
            import publish_modules
            seed = publish_modules.read_key(a.key)
            if atri_ed25519.public_key(seed).hex() != mm.PUBKEY_HEX:
                print("warning: this key's public half is not module_manager.PUBKEY_HEX; servers will treat the list as not signed")
        new = build()
        write(new, seed)
    except cu.UpdateError as e:
        raise SystemExit(str(e))
    print("wrote core.json%s: %s, %d files of commit %s. Commit it, and push both commits as they are."
          % (" and core.json.sig" if seed else ", NOT SIGNED (every install from it shows a warning)", new["version"],
             len(new["files"]), new["commit"][:7]))


if __name__ == "__main__":
    main()
