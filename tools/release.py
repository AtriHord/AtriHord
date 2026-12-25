#!/usr/bin/env python3
"""Make versions that servers can update to (core_update.py): one for "Latest" with every push, a release by hand.

    python3 tools/release.py                      # what is on main becomes a version: the commits only, in this checkout
    python3 tools/release.py --push               # and push them to main; .github/workflows/release.yml, on every push
    python3 tools/release.py --promote [VERSION]  # what would be released: that version, or what main has now
    python3 tools/release.py --promote [VERSION] --push

A release moves the branch "release" forward to a commit of main whose core.json describes it. Nothing is ever
committed on that branch, and the workflow does not touch it. To release something signed, sign first
(tools/publish_core.py --key, commit, push), then promote.

Without --promote it goes by what is there, not by what a push changed, so a run that was left out or failed is made up for by the next:
- core.json describes the files of HEAD: nothing to do. So it is after a push of the list alone, signed or not: a list
  that the maintainer signed is never replaced as long as it is the list of what is on main.
- VERSION is higher than the version of core.json: somebody raised it. Only the list is written.
- else the files are other ones than those of the published version: the last number is raised, and committed, first.

The list is never signed here: the key does not belong on GitHub. The maintainer signs afterwards, by hand
(tools/publish_core.py --key).

It does not go round in circles: GitHub starts no workflow for a push made with a workflow's own token, and if one
started all the same, it would find a list that describes HEAD.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "tools"))
import publish_core                    # noqa: E402
from publish_core import cu, mm        # noqa: E402

BRANCH = "main"
AUTHOR = ("AtriHord", "372447411+AtriHord@users.noreply.github.com")


def commit(message, *paths):
    for who in ("AUTHOR", "COMMITTER"):
        os.environ["GIT_%s_NAME" % who], os.environ["GIT_%s_EMAIL" % who] = AUTHOR
    cu._git("add", "-A", "--", *paths)
    cu._git("commit", "--quiet", "-m", message)


def tracked(name):
    return bool(cu._git_line("ls-files", "--", name))


def signed():
    """Whether the maintainer's key signed the list that is there."""
    paths = [os.path.join(cu.BASE_DIR, n) for n in (cu.LIST_NAME, cu.SIG_NAME)]
    if not os.path.exists(paths[1]):
        return False
    return mm.signature_fault(cu._read(paths[0]), cu._read(paths[1]).decode("ascii", "replace")) is None


def release():
    """The commits that make HEAD a published version. Returns the version, or None when it is one already."""
    if cu._git_line("rev-parse", "--is-shallow-repository") != "false":
        raise cu.UpdateError("this checkout lacks the history (fetch-depth: 0)")
    new, old = publish_core.build(), publish_core.published()
    now = cu.version_tuple(new["version"])
    if not any(now):
        raise cu.UpdateError("VERSION is not three numbers: %r" % new["version"])
    before = cu.version_tuple(old["version"]) if old else (0, 0, 0)
    if old and now == before and new["files"] == old["files"]:
        if cu._git_ancestor(old["commit"], "HEAD"):
            return None
        # Rebased or squashed: the same files, but servers would ask for a commit that main does not have.
        if signed():
            raise cu.UpdateError("the signed core.json names the commit %s, which is not on %s (rebased?): sign again"
                                 % (old["commit"][:7], BRANCH))
    elif now <= before:
        version = "%d.%d.%d" % (before[0], before[1], before[2] + 1)
        with open(os.path.join(cu.BASE_DIR, "VERSION"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(version + "\n")
        commit("Version " + version, "VERSION")
        new = publish_core.build()
    publish_core.write(new)
    commit("The file list of %s, not signed" % new["version"], cu.LIST_NAME, *([cu.SIG_NAME] if tracked(cu.SIG_NAME) else []))
    return new["version"]


def describes(commit):
    """The list of this commit when it names exactly the files that are in it, else None; and whether it is signed."""
    tree = cu.git_tree(commit)
    if cu.LIST_NAME not in tree:
        return None, False
    raw = cu._git_blobs(["%s:%s" % (commit, cu.LIST_NAME)])[0]
    sig = cu._git_blobs(["%s:%s" % (commit, cu.SIG_NAME)])[0].decode("ascii", "replace") if cu.SIG_NAME in tree else None
    try:
        listing = cu.parse_list(raw)
    except cu.UpdateError:
        return None, False
    files = {path: f for path, f in tree.items() if path not in (cu.LIST_NAME, cu.SIG_NAME)}
    if files != listing["files"] or not cu._git_ancestor(listing["commit"], commit):
        return None, False
    return listing, mm.signature_fault(raw, sig) is None


def promote(version, push_it):
    """Move the branch of the releases forward to a version of main. Goes by what is on GitHub, not by this checkout."""
    def remote(branch):
        if not cu._git_line("ls-remote", "origin", "refs/heads/" + branch):
            return None
        cu._git("fetch", "--quiet", "--no-tags", "origin", "refs/heads/" + branch)
        return cu._git_line("rev-parse", "FETCH_HEAD")
    main_tip, released = remote(BRANCH), remote(cu.RELEASE_BRANCH)
    if not main_tip:
        raise cu.UpdateError("there is no branch %s" % BRANCH)
    if not version:
        commit, (listing, is_signed) = main_tip, describes(main_tip)
        if not listing:
            raise cu.UpdateError("the last commit of %s (%s) has no file list of its own: wait for the Release workflow, or name "
                                 "a version" % (BRANCH, main_tip[:7]))
    else:
        for commit in cu._git_line("rev-list", main_tip, "--", cu.LIST_NAME, cu.SIG_NAME).split():     # newest first: signed later
            listing, is_signed = describes(commit)
            if listing and listing["version"] == version:
                break
        else:
            raise cu.UpdateError("%s has no commit with the file list of %s" % (BRANCH, version))
    print("%s, commit %s, %s" % (listing["version"], commit[:7], "signed" if is_signed else "NOT SIGNED: servers show a warning"))
    if released == commit:
        print("this is the release already")
        return
    if released and not cu._git_ancestor(released, commit):
        raise cu.UpdateError("%s is at %s, and %s does not follow it: a release only moves forward"
                             % (cu.RELEASE_BRANCH, released[:7], commit[:7]))
    if not push_it:
        print("nothing is pushed; add --push to release it")
        return
    cu._git("push", "--quiet", "origin", "%s:refs/heads/%s" % (commit, cu.RELEASE_BRANCH))
    print("released: %s is at %s" % (cu.RELEASE_BRANCH, commit[:7]))


def push(start):
    """Both commits in one push. False when main has moved on meanwhile: that push has a run of its own."""
    try:
        cu._git("push", "--quiet", "origin", "HEAD:refs/heads/" + BRANCH)
        return True
    except cu.UpdateError:
        cu._git("fetch", "--quiet", "origin", "refs/heads/" + BRANCH)
        if cu._git_line("rev-parse", "FETCH_HEAD") == start:
            raise                                # not because of somebody's push: no permission, a protected branch
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--push", action="store_true", help="push; without it nothing leaves this computer")
    ap.add_argument("--promote", nargs="?", const="", metavar="VERSION", help="release a version of %s (default: its last)" % BRANCH)
    a = ap.parse_args()
    try:
        if a.promote is not None:
            return promote(a.promote, a.push)
        start = cu._git_line("rev-parse", "HEAD")
        version = release()
        if not version:
            print("core.json describes what is on %s: nothing to do" % BRANCH)
        elif not a.push:
            print("%s is committed, not pushed" % version)
        else:
            print("%s is published" % version if push(start) else "%s has moved on: the run of that push publishes it" % BRANCH)
    except cu.UpdateError as e:
        raise SystemExit("error: %s" % e)


if __name__ == "__main__":
    main()
