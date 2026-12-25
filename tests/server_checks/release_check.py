#!/usr/bin/env python3
"""tools/release.py, which a GitHub Action runs on every push to main, and what the workflow file says.

    python tests/server_checks/release_check.py <staged server.py>

A throw-away bare repository plays GitHub, one clone the person who pushes, and a fresh clone each time the runner.
No network, nothing outside a temp folder. What GitHub does with the workflow cannot be tested here.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

STAGE = os.path.dirname(os.path.abspath(sys.argv[1]))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True
sys.path.insert(0, STAGE)
import atri_ed25519  # noqa: E402

FAILED = []
TMP = os.path.realpath(tempfile.mkdtemp(prefix="release_check_"))
HUB, ME = os.path.join(TMP, "hub.git"), os.path.join(TMP, "me")
KEY = "42" * 32
KEY_FILE = os.path.join(TMP, "key")
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
ENV["MEDIA_MODULES_PUBKEY"] = atri_ed25519.public_key(bytes.fromhex(KEY)).hex()
LIST = ("core.json", "core.json.sig")


def beside(rel):
    path = os.path.join(STAGE, rel)
    return path if os.path.exists(path) else os.path.join(REPO, rel)


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else "   -> %s" % (detail,)), flush=True)
    if not cond:
        FAILED.append(label)


def git(folder, *args, ok=True):
    r = subprocess.run(["git", "-c", "user.name=someone", "-c", "user.email=someone@example.invalid", "-c", "core.autocrlf=false",
                        "-c", "commit.gpgsign=false", *args], cwd=folder, env=ENV, stdin=subprocess.DEVNULL, capture_output=True)
    if ok and r.returncode:
        raise SystemExit("git %s: %s" % (" ".join(args), r.stderr.decode()))
    return r.stdout.decode().strip()


def put(rel, data):
    path = os.path.join(ME, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())


def tool(folder, name, *args):
    r = subprocess.run([sys.executable, "-B", os.path.join(folder, "tools", name), *args], cwd=folder, env=ENV,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def push(message, **files):
    """A person's push."""
    git(ME, "pull", "-q", "--ff-only", "origin", "main")
    for rel, data in files.items():
        put(rel, data)
    git(ME, "add", "-A")
    git(ME, "commit", "-q", "-m", message)
    git(ME, "push", "-q", "origin", "HEAD:main")
    return tip()


RUNS = []


def runner(*clone):
    folder = os.path.join(TMP, "runner%d" % len(RUNS))
    RUNS.append(folder)
    git(TMP, "clone", "-q", "-c", "core.autocrlf=false", "-b", "main", *clone, HUB, folder)
    return folder


def action():
    return tool(runner(), "release.py", "--push")


def tip():
    return git(HUB, "rev-parse", "main")


def at(rel, ref="main"):
    return git(HUB, "show", "%s:%s" % (ref, rel), ok=False)


def new_commits(since):
    return git(HUB, "log", "--reverse", "--format=%s", since + "..main").splitlines()


def published():
    """The version of the list on main, when it holds what servers need: exactly the files of its commit, and those are
    the files of main."""
    d = json.loads(at("core.json"))
    if git(HUB, "merge-base", d["commit"], "main", ok=False) != d["commit"]:
        return "a commit that is not on main"
    differs = [x for x in git(HUB, "diff", "--name-only", d["commit"], "main").splitlines() if x not in LIST]
    names = set(git(HUB, "ls-tree", "-r", "--name-only", d["commit"]).splitlines()) - set(LIST)
    return d["version"] if not differs and names == set(d["files"]) and at("VERSION") == d["version"] else ("differs", differs)


try:
    with open(KEY_FILE, "w") as f:
        f.write(KEY + "\n")
    git(TMP, "init", "-q", "--bare", "-b", "main", HUB)
    git(TMP, "clone", "-q", "-c", "core.autocrlf=false", HUB, ME)
    git(ME, "checkout", "-q", "-B", "main")
    for rel in ("core_update.py", "module_manager.py", "module_setup.py", "worker_features.py", "atri_ed25519.py",
                "tools/publish_core.py", "tools/publish_modules.py", "tools/release.py"):
        with open(beside(rel), "rb") as f:
            put(rel, f.read())
    put("system_packages.txt", "git  command git\n")
    put("server.py", "x = 1\n")
    put("VERSION", "1.1.0\n")
    put(".gitignore", "__pycache__/\n")
    git(ME, "add", "-A")
    git(ME, "commit", "-q", "-m", "1.1.0")
    git(ME, "push", "-q", "origin", "HEAD:main")

    start = tip()
    rc, said = action()
    check("no list yet: the version that is there is published", rc == 0 and published() == "1.1.0"
          and new_commits(start) == ["The file list of 1.1.0, not signed"], (said, new_commits(start)))
    start = tip()
    rc, said = action()
    check("run again on its own commits: nothing, so it cannot go round in circles", rc == 0 and tip() == start and "nothing" in said, said)

    start = push("a fix", **{"server.py": "x = 2\n"})
    rc, said = action()
    check("a push that leaves VERSION alone: the last number is raised, then the list", rc == 0 and published() == "1.1.1"
          and new_commits(start) == ["Version 1.1.1", "The file list of 1.1.1, not signed"], (said, new_commits(start), published()))
    who = set(git(HUB, "log", "--format=%an <%ae>|%cn <%ce>|%(trailers)", start + "..main").split("\n")) - {""}
    check("... by the author of the repo, without trailers",
          who == {"|".join(["AtriHord <372447411+AtriHord@users.noreply.github.com>"] * 2) + "|"}, who)
    check("... each commit changes its own files only", git(HUB, "diff", "--name-only", start, "main~1") == "VERSION"
          and git(HUB, "diff", "--name-only", "main~1", "main") == "core.json")

    start = push("a feature", **{"server.py": "x = 3\n", "VERSION": "1.2.0\n"})
    rc, said = action()
    check("a person raised VERSION: it stays, only the list is written", rc == 0 and published() == "1.2.0" and len(new_commits(start)) == 1,
          (said, published()))

    push("raised", **{"server.py": "x = 4\n", "VERSION": "1.3.0\n"})
    push("one more before the first run", **{"server.py": "x = 5\n"})
    rc, said = action()
    check("two pushes and one run, the first of them raised VERSION: that version, with both", rc == 0 and published() == "1.3.0", said)

    push("an old VERSION came back", **{"VERSION": "1.1.0\n"})
    rc, said = action()
    check("VERSION is lower than what was published: higher than that again", rc == 0 and published() == "1.3.1", (said, published()))

    # ---- signed by hand
    git(ME, "pull", "-q", "--ff-only", "origin", "main")
    rc, said = tool(ME, "publish_core.py", "--key", KEY_FILE)
    check("the maintainer signs what is on main", rc == 0 and "NOT SIGNED" not in said and "warning" not in said, said)
    start = push("Sign 1.3.1")
    rc, said = action()
    check("... and the signed list is left alone", rc == 0 and tip() == start and at("core.json.sig") and published() == "1.3.1", said)

    put("VERSION", "1.4.0\n")
    git(ME, "add", "-A")
    git(ME, "commit", "-q", "-m", "1.4.0")
    tool(ME, "publish_core.py", "--key", KEY_FILE)
    start = push("1.4.0, signed")
    rc, said = action()
    check("a version pushed together with its signed list is left alone as well", rc == 0 and tip() == start and published() == "1.4.0", said)

    push("another fix", **{"server.py": "x = 6\n"})
    rc, said = action()
    check("the next push is a new version, and the old signature does not stay with its list", rc == 0 and published() == "1.4.1"
          and not at("core.json.sig"), (said, published()))

    # ---- somebody else pushes while it runs
    push("first", **{"server.py": "x = 7\n"})
    slow = runner()
    start = push("second", **{"server.py": "x = 8\n"})
    rc, said = tool(slow, "release.py", "--push")
    check("main moved on while it ran: nothing is pushed, and that is no failure", rc == 0 and tip() == start and "moved on" in said, said)
    rc, said = action()
    check("... and the run of the later push publishes both", rc == 0 and published() == "1.4.2", (said, published()))

    push("no rights", **{"server.py": "x = 9\n"})
    folder = runner()
    git(folder, "remote", "set-url", "--push", "origin", os.path.join(TMP, "nowhere.git"))
    start = tip()
    rc, said = tool(folder, "release.py", "--push")
    check("a push that fails for another reason is a failure", rc != 0 and "push failed" in said and tip() == start, said)
    action()

    # ---- the commit of the list is not on main any more
    def squash():
        git(ME, "pull", "-q", "--ff-only", "origin", "main")
        git(ME, "commit", "-q", "--amend", "-m", "all in one")
        tree = git(ME, "rev-parse", "HEAD^{tree}")
        lone = git(ME, "commit-tree", tree, "-m", "squashed")
        git(ME, "reset", "-q", "--hard", lone)
        git(ME, "push", "-q", "-f", "origin", "HEAD:main")
        return tip()
    start, version = squash(), at("VERSION")
    rc, said = action()
    check("squashed: the same version, its list with a commit that is there", rc == 0 and published() == version and len(new_commits(start)) == 1,
          (said, published()))
    git(ME, "pull", "-q", "--ff-only", "origin", "main")
    tool(ME, "publish_core.py", "--key", KEY_FILE)
    push("Sign it")
    start = squash()
    rc, said = action()
    check("... but not in place of a signed one: it says so and fails", rc != 0 and "sign again" in said and tip() == start, said)

    rc, said = tool(runner("--depth", "1", "--no-local"), "release.py")
    check("without the history it refuses to guess", rc != 0 and "history" in said, said)

    # ---- releases: the branch that is moved by hand
    def promote(*args, folder=None):
        return tool(folder or runner(), "release.py", "--promote", *args)

    def released():
        return git(HUB, "rev-parse", "-q", "--verify", "refs/heads/release", ok=False)
    git(ME, "fetch", "-q", "origin")
    git(ME, "reset", "-q", "--hard", "origin/main")
    push("a fix after that", **{"server.py": "x = 10\n"})
    rc, said = promote("--push")
    check("a commit without a list of its own is not released", rc != 0 and "no file list" in said and not released(), said)
    action()
    first, version = tip(), at("VERSION")
    rc, said = promote()
    check("promote shows what it would release, and that it is not signed", rc == 0 and version in said and "NOT SIGNED" in said
          and "nothing is pushed" in said and not released(), said)
    rc, said = promote("--push")
    check("... with --push the branch is there, at that commit of main", rc == 0 and released() == first and tip() == first, said)
    rc, said = promote("--push")
    check("... the same again changes nothing", rc == 0 and "already" in said and released() == first, said)
    start = push("one more", **{"server.py": "x = 11\n"})
    action()
    check("a push to main and its run leave the release where it is", released() == first and tip() != start)
    middle, middle_version = tip(), at("VERSION")
    git(ME, "pull", "-q", "--ff-only", "origin", "main")
    tool(ME, "publish_core.py", "--key", KEY_FILE)
    push("Sign it")
    middle_signed = tip()
    push("and more", **{"server.py": "x = 12\n"})
    action()
    put("server.py", "not committed\n")
    rc, said = promote(middle_version, "--push", folder=ME)
    check("an earlier version by its number: the signed commit of it, whatever this checkout has", rc == 0 and "NOT SIGNED" not in said
          and "signed" in said and released() == middle_signed != middle, (said, released()))
    git(ME, "checkout", "-q", "server.py")
    rc, said = promote(version, "--push")
    check("back to an older version: refused, a release only moves forward", rc != 0 and "forward" in said and released() == middle_signed, said)
    rc, said = promote("9.9.9", "--push")
    check("a version that never was", rc != 0 and "9.9.9" in said and released() == middle_signed, said)
    rc, said = promote("--push")
    check("the next one follows", rc == 0 and released() == tip(), said)
    lone = git(HUB, "commit-tree", "main^{tree}", "-m", "somebody else's")
    git(HUB, "update-ref", "refs/heads/release", lone)
    rc, said = promote("--push")
    check("something of its own on the branch: not a fast-forward, refused", rc != 0 and "forward" in said and released() == lone, said)

    # ---- the workflow file
    with open(beside(".github/workflows/release.yml"), encoding="utf-8") as f:
        text = f.read()
    try:
        import yaml
    except ImportError:
        yaml = None
        print("(no yaml module here: the workflow is only looked at as text)")
    if yaml:
        w = yaml.safe_load(text)
        job = w["jobs"]["release"]
        check("the workflow: pushes to main only, one at a time, may write contents and nothing else",
              w[True] == {"push": {"branches": ["main"]}} and w["permissions"] == {"contents": "write"}
              and w["concurrency"] == {"group": "release", "cancel-in-progress": False}, w)
        check("... the whole history of main, then the script", job["steps"][0]["with"] == {"ref": "main", "fetch-depth": 0}
              and [s.get("run") for s in job["steps"]] == [None, "python3 -B tools/release.py --push"], job)
    check("... no secret in it, and the action it uses is pinned to a commit", "secrets" not in text
          and all(re.fullmatch(r"\S+@[0-9a-f]{40}", x) for x in re.findall(r"uses: (\S+)", text)))
finally:
    def writable(fn, path, _why):
        os.chmod(path, 0o700)
        fn(path)
    shutil.rmtree(TMP, onerror=writable)

print()
print("ALL PASS" if not FAILED else "SOME CHECKS FAILED: " + "; ".join(FAILED))
sys.exit(1 if FAILED else 0)
