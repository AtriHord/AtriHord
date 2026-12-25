#!/usr/bin/env python3
"""Make what is on main a version that servers can update to. .github/workflows/release.yml runs this on every push.

    python3 tools/release.py            # the commits only, in this checkout
    python3 tools/release.py --push     # and push them to main

It goes by what is there, not by what a push changed, so a run that was left out or failed is made up for by the next:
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
    ap.add_argument("--push", action="store_true", help="push the commits to %s" % BRANCH)
    a = ap.parse_args()
    try:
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
