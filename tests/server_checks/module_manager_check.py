"""Checks of the optional-module system (module_manager.py, atri_ed25519.py, tools/publish_modules.py).

    py -3 tests/server_checks/module_manager_check.py

No network, nothing outside a temp folder is written: a local HTTP server stands in for the online repo, serving a
copy of modules/ signed with a throwaway key. Covers: the RFC 8032 vectors, local install / update / remove, the
online install, that a tampered file and hostile paths are refused, and that a list which is not signed (changed
after signing, a foreign key, no signature) installs nothing without the word that it is wanted all the same.
"""
import base64
import contextlib
import functools
import hashlib
import http.server
import io
import json
import os
import shutil
import sys
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import atri_ed25519 as ed  # noqa: E402
import module_manager as mm  # noqa: E402

ok = 0


def check(cond, what):
    global ok
    if not cond:
        raise SystemExit("FAIL: " + what)
    ok += 1


def refused(fn, what, needle=""):
    try:
        fn()
    except mm.ModuleError as e:
        check(needle.lower() in str(e).lower(), "%s (message: %s)" % (what, e))
        return
    raise SystemExit("FAIL: not refused: " + what)


# ---- Ed25519 against RFC 8032 section 7.1 ------------------------------------------------------------------------
for sk, pk, msg, sig in [
    ("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60", "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
     "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
    ("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb", "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
     "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
]:
    sk, pk, msg, sig = (bytes.fromhex(x) for x in (sk, pk, msg, sig))
    check(ed.public_key(sk) == pk, "RFC public key")
    check(ed.sign(sk, msg) == sig, "RFC signature")
    check(ed.verify(pk, msg, sig), "RFC verify")
    check(not ed.verify(pk, msg + b"!", sig), "verify refuses another message")
    s = bytearray(sig)
    s[40] ^= 1
    check(not ed.verify(pk, msg, bytes(s)), "verify refuses a changed signature")

# ---- a sandbox: installs go into a temp folder ------------------------------------------------------------------
tmp = tempfile.mkdtemp(prefix="modcheck-")
mm.INSTALL_DIR = os.path.join(tmp, "installed")
mm.PREVIOUS_DIR = os.path.join(mm.INSTALL_DIR, ".previous")
mm.REMOVED_DIR = os.path.join(mm.INSTALL_DIR, ".removed")
mm.SERVER_INSTALL_DIR = os.path.join(tmp, "server_modules")
try:
    # local install / reinstall / remove
    m = mm.install_local("visualizer")
    check(os.path.isfile(os.path.join(mm.INSTALL_DIR, "visualizer", "vendor", "butterchurn.min.js")), "local install copies the files")
    check(mm.installed()["visualizer"]["version"] == m["version"], "installed() reads the manifest")
    mm.install_local("visualizer")
    check(os.path.isdir(os.path.join(mm.PREVIOUS_DIR, "visualizer")), "a reinstall keeps the replaced copy in .previous")
    mm.remove("visualizer")
    check("visualizer" not in mm.installed() and os.path.isdir(os.path.join(mm.REMOVED_DIR, "visualizer")), "remove moves it aside")
    refused(lambda: mm.remove("visualizer"), "removing what is not installed", "not installed")
    refused(lambda: mm.install_local("../etc"), "a path as module id", "bad module id")

    # manifest rules
    site = {"id": "site", "name": "Site", "version": "1.0.0", "description": "", "files": ["module.json", "module.js", "site.html", "server/__init__.py"], "root_pages": ["site.html"]}
    check(mm.check_manifest(dict(site, hosts={"site": "site.html"}))["hosts"] == {"site": "site.html"}, "hosts: one name for a root page")
    for bad in ({"site": "other.html"}, {"Site": "site.html"}, {"a.b": "site.html"}, {"": "site.html"}, {"-a": "site.html"}, {"api": "site.html"},
                {"share": "site.html"}, {"a": "site.html", "b": "site.html"}, ["site"], "site", None, {"site": ["site.html"]}):
        refused(lambda: mm.check_manifest(dict(site, hosts=bad)), "hosts %r" % (bad,), "hosts must be")
    check(mm.check_manifest(dict(site, share_pages={"songs": "site.html"}))["share_pages"] == {"songs": "site.html"}, "share_pages: the page of one kind of link")
    for bad in ({"songs": "other.html"}, {"songs": "module.js"}, {"songs": "server/__init__.py"}, {"Songs": "site.html"}, {"": "site.html"},
                {"a/b": "site.html"}, {"songs": ["site.html"]}, {"songs": None}, {c: "site.html" for c in "abcde"}, ["songs"], "songs", None):
        refused(lambda: mm.check_manifest(dict(site, share_pages=bad)), "share_pages %r" % (bad,), "share_pages must")
    base = mm.read_manifest(os.path.join(mm.SOURCE_DIR, "visualizer"))
    for bad, needle in [
        (dict(base, files=base["files"] + ["../../server.py"]), "bad file name"),
        (dict(base, files=base["files"] + ["/etc/passwd"]), "bad file name"),
        (dict(base, files=base["files"] + ["evil.exe"]), "may carry"),
        (dict(base, files=base["files"] + ["evil.py"]), "may carry"),
        (dict(base, files=[f for f in base["files"] if f != "module.js"]), "must be in the file list"),
        (dict(base, version="1.0"), "bad version"),
        (dict(base, worker=["interp; reboot"]), "bad worker list"),
    ]:
        refused(lambda b=bad: mm.check_manifest(b), "manifest: " + needle, needle)

    # ---- the online repo: a copy of modules/ signed with a throwaway key, served locally -------------------------
    repo = os.path.join(tmp, "repo")
    shutil.copytree(mm.SOURCE_DIR, os.path.join(repo, "modules"), ignore=shutil.ignore_patterns("index*.json*"))   # its own lists
    seed = os.urandom(32)
    pub = ed.public_key(seed).hex()

    def publish(index, name="index.json"):
        raw = (json.dumps(index, indent=1, sort_keys=True) + "\n").encode()
        with open(os.path.join(repo, "modules", name), "wb") as f:
            f.write(raw)
        with open(os.path.join(repo, "modules", name + ".sig"), "w") as f:
            f.write(base64.b64encode(ed.sign(seed, raw)).decode())
        return raw

    entry = dict(base)
    entry["sha256"], entry["sizes"] = {}, {}
    for rel in base["files"]:
        data = open(os.path.join(repo, "modules", "visualizer", *rel.split("/")), "rb").read()
        entry["sha256"][rel] = hashlib.sha256(data).hexdigest()
        entry["sizes"][rel] = len(data)
    good = {"format": 1, "generated": "test", "modules": {"visualizer": entry}}
    publish(good)

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=repo)
    handler.log_message = lambda *a: None
    http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    mm.BASE_URL = "http://127.0.0.1:%d/modules/" % srv.server_address[1]
    mm.PUBKEY_HEX = pub

    # This repo has only index.json (format 1), like one published before server modules: it is still read.
    idx = mm.online_index(force=True)
    check("visualizer" in idx["modules"], "signed index accepted (index.json, when there is no index2.json)")
    got = mm.install_online("visualizer")
    check(got["version"] == base["version"] and mm.installed()["visualizer"]["version"] == base["version"], "online install")
    row = lambda: next(m for m in mm.overview()["modules"] if m["id"] == "visualizer")    # other modules have rows too
    check(row()["installed"] == base["version"] and not row()["update"], "overview: installed, no update")

    # ---- the channel of the server's updates says which commit the online modules come from -----------------------
    import core_update
    web, commit, said = mm.BASE_URL[:-len("modules/")], "c" * 40, {"channel": "release", "list": None}
    shutil.copytree(os.path.join(repo, "modules"), os.path.join(repo, commit, "modules"))
    older = json.loads(json.dumps(good))
    older["modules"]["visualizer"]["version"] = "0.5.0"
    raw = json.dumps(older).encode()
    open(os.path.join(repo, commit, "modules", "index.json"), "wb").write(raw)
    open(os.path.join(repo, commit, "modules", "index.json.sig"), "w").write(base64.b64encode(ed.sign(seed, raw)).decode())
    was = mm.MAIN_URL, core_update.BASE_URL, core_update.stored_channel, core_update.check
    mm.MAIN_URL, core_update.BASE_URL = mm.BASE_URL, web                # as if no address had been named
    core_update.stored_channel = lambda: said["channel"]
    core_update.check = lambda force=False, channel=None: {"list": said["list"]} if channel == "release" else None
    try:
        ov = mm.overview()
        check(ov["no_release"] and ov["online_error"] is None and ov["branch"] is None and any(m["local"] for m in ov["modules"]),
              "no release yet: no error, no online modules, this folder's own are there")
        refused(mm.online_index, "... nothing to install online", "no release has been published")
        check(mm.install_local("visualizer")["version"] == base["version"], "... installing from the folder works")
        said["channel"] = "latest"
        ov = mm.overview()
        check(not ov["no_release"] and ov["branch"] == mm.BRANCH and mm.online_index()["modules"]["visualizer"]["version"] == base["version"],
              "latest: the list of the branch")
        said.update(channel="release", list={"commit": commit, "version": "1.4.0"})
        ov = mm.overview()
        check(ov["branch"] == "release 1.4.0" and mm.online_index()["modules"]["visualizer"]["version"] == "0.5.0",
              "release: the list of the release's commit, at once and not the one kept from latest")
        asked = []
        get, mm._get = mm._get, lambda url, *a, **k: (asked.append(url), get(url, *a, **k))[1]
        try:
            idx = mm.online_index()
            said["channel"] = "latest"                                      # changed between the list and the files
            refused(lambda: mm.install_online("visualizer", index=idx), "a file that is not the one of the list", "")
        finally:
            mm._get = get
        check(asked and all("/%s/modules/visualizer/" % commit in u for u in asked), "... and the files come from the same commit")
        mm.BASE_URL = web + "modules/x/../"
        said.update(channel="release", list=None)
        check(mm.online_source() == (mm.BASE_URL, mm.BRANCH), "an address the owner named (MEDIA_MODULES_URL) wins on both channels")
    finally:
        mm.MAIN_URL, core_update.BASE_URL, core_update.stored_channel, core_update.check = was
        mm.BASE_URL = web + "modules/"
        mm.online_index(force=True)

    # a newer version online shows as an update
    newer = json.loads(json.dumps(good))
    newer["modules"]["visualizer"]["version"] = "9.0.0"
    publish(newer)
    mm.online_index(force=True)
    check(row()["update"], "overview marks a newer online version as an update")
    publish(good)

    # a file changed after signing -> refused, nothing replaced
    vf = os.path.join(repo, "modules", "visualizer", "visualizer.js")
    orig = open(vf, "rb").read()
    open(vf, "ab").write(b"\n// evil\n")
    before = open(os.path.join(mm.INSTALL_DIR, "visualizer", "visualizer.js"), "rb").read()
    refused(lambda: mm.install_online("visualizer", index=mm.online_index(force=True)), "a tampered file", "does not match")
    check(open(os.path.join(mm.INSTALL_DIR, "visualizer", "visualizer.js"), "rb").read() == before, "a refused update leaves the installed copy alone")
    open(vf, "wb").write(orig)

    check(idx["unsigned"] is None and got["unsigned"] is None and mm.overview()["unsigned"] is None,
          "a signed list is not marked, nor what was installed from it")
    refused(lambda: mm.check_index(publish(good), None), "check_index without a signature, when not told to take one", "not signed")

    # ---- a list that is not signed: read, marked, and nothing installs from it without a yes ---------------------
    def not_signed(what, needle):
        idx = mm.online_index(force=True)
        check(needle in (idx["unsigned"] or ""), "%s: the list is read and marked (%s)" % (what, idx["unsigned"]))
        check(mm.overview()["unsigned"] == idx["unsigned"], "%s: the overview says so" % what)
        mm.remove("visualizer")
        try:
            mm.install_online("visualizer")
        except mm.Unsigned as e:
            check(e.why == idx["unsigned"] and "not signed" in str(e), "%s: an install is refused, and says why" % what)
        else:
            raise SystemExit("FAIL: not refused: an install from a list that is not signed (%s)" % what)
        refused(lambda: mm.install_online("visualizer", index=idx), "%s: also with the list handed in" % what, "not signed")
        check("visualizer" not in mm.installed(), "%s: nothing was installed" % what)
        got = mm.install_online("visualizer", unsigned_ok=True)
        check(got["unsigned"] == idx["unsigned"] and "visualizer" in mm.installed(),
              "%s: with the word that it is wanted it installs, and the result says where it came from" % what)

    # the index changed after signing
    raw = publish(good)
    with open(os.path.join(repo, "modules", "index.json"), "wb") as f:
        f.write(raw.replace(b'"format": 1', b'"format": 1 '))
    not_signed("an index changed after signing", "not the maintainer's")

    # signed by another key
    publish(good)
    mm.PUBKEY_HEX = ed.public_key(os.urandom(32)).hex()
    not_signed("an index signed by a foreign key", "not the maintainer's")
    mm.PUBKEY_HEX = "not a key"
    not_signed("a server without a valid key", "MEDIA_MODULES_PUBKEY")
    mm.PUBKEY_HEX = pub

    # no signature at all, and one that is not base64
    os.remove(os.path.join(repo, "modules", "index.json.sig"))
    not_signed("an index without a signature", "no signature")
    open(os.path.join(repo, "modules", "index.json.sig"), "w").write("not base64 !!")
    not_signed("a signature that is not base64", "not the maintainer's")

    # what the files must be still holds for a list that is not signed
    os.remove(os.path.join(repo, "modules", "index.json.sig"))
    open(vf, "ab").write(b"\n// evil\n")
    refused(lambda: mm.install_online("visualizer", index=mm.online_index(force=True), unsigned_ok=True),
            "a file that is not the one in the unsigned list", "does not match")
    open(vf, "wb").write(orig)

    # the command line: the warning, and no install without --unsigned where nobody can be asked
    def cli(*argv):
        out, err, real_in = io.StringIO(), io.StringIO(), sys.stdin
        sys.stdin = io.StringIO("")                  # not a terminal
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = mm._main(list(argv) + ([] if argv[0] == "list" else ["--as-me"]))
        finally:
            sys.stdin = real_in
        return code, out.getvalue(), err.getvalue()

    mm.remove("visualizer")
    code, out, err = cli("install", "visualizer", "--online")
    check(code == 1 and "WARNING: " + mm.UNSIGNED_WARNING in err and "--unsigned" in err
          and "visualizer" not in mm.installed(), "CLI: an unsigned list warns and installs nothing by itself (%r)" % err)
    code, out, err = cli("install", "visualizer", "--online", "--unsigned")
    check(code == 0 and "WARNING: " + mm.UNSIGNED_WARNING in err and "not verified" in out
          and "visualizer" in mm.installed(), "CLI: --unsigned installs, under the same warning (%r %r)" % (out, err))
    code, out, err = cli("update", "visualizer")
    check(code == 1 and "--unsigned" in err, "CLI: update asks for the same word")
    code, out, err = cli("update", "visualizer", "--unsigned")
    check(code == 0 and "not verified" in out, "CLI: update --unsigned")
    code, out, err = cli("list", "--online")
    check(code == 0 and mm.UNSIGNED_WARNING in err, "CLI: list --online names an unsigned list")
    publish(good)
    mm.online_index(force=True)                      # a process of its own would read it anew
    # the page keeps the words as two strings: the first sentence is the heading of its warning box
    page = open(os.path.join(ROOT, "web_files", "js", "next-settings.js"), encoding="utf-8").read().replace("\\'", "'")
    first, rest = mm.UNSIGNED_WARNING.split(". ", 1)
    check("'%s.'" % first in page and "'%s'" % rest in page, "Settings shows the same warning as the command line")
    code, out, err = cli("install", "visualizer", "--online")
    check(code == 0 and "WARNING" not in err and "not verified" not in out, "CLI: a signed list installs without a word of it")

    # a signed index with a hostile path is still refused
    hostile = json.loads(json.dumps(good))
    e = hostile["modules"]["visualizer"]
    e["files"].append("../../../server.py")
    e["sha256"]["../../../server.py"] = "0" * 64
    e["sizes"]["../../../server.py"] = 1
    publish(hostile)
    refused(lambda: mm.online_index(force=True), "a signed index with a hostile path", "bad file name")
    os.remove(os.path.join(repo, "modules", "index.json.sig"))
    refused(lambda: mm.online_index(force=True), "... and an unsigned one with it", "bad file name")

    # ---- a module with server code, from the online repo (SERVER_MODULES_PLAN.md) --------------------------------
    sdir = os.path.join(repo, "modules", "srvmod")
    os.makedirs(os.path.join(sdir, "server"))
    smeta = {"id": "srvmod", "name": "Server module", "version": "1.0.0", "description": "test",
             "files": ["module.json", "module.js", "server/__init__.py"]}
    sfiles = {"module.json": json.dumps(smeta).encode(), "module.js": b"// manifest\n",
              "server/__init__.py": b"def register(core):\n    pass\n"}
    for rel, data in sfiles.items():
        open(os.path.join(sdir, *rel.split("/")), "wb").write(data)
    sentry = dict(smeta, sha256={r: hashlib.sha256(d).hexdigest() for r, d in sfiles.items()},
                  sizes={r: len(d) for r, d in sfiles.items()})
    with_server = {"format": 2, "generated": "test", "modules": {"visualizer": entry, "srvmod": sentry}}
    # Server code in the old list is refused: an install from before server modules would refuse that whole list.
    publish(dict(with_server, format=1))
    refused(lambda: mm.online_index(force=True), "server files in a format 1 index", "format 1 index")
    publish(good)
    publish(with_server, "index2.json")
    idx = mm.online_index(force=True)
    check(idx["format"] == 2 and "srvmod" in idx["modules"], "index2.json is read when the repo has one; index.json stays as it was")
    check(next(r for r in mm.overview()["modules"] if r["id"] == "srvmod")["server"], "overview: the offered module is server code")
    mm.install_online("srvmod", index=idx)
    spart = os.path.join(mm.SERVER_INSTALL_DIR, "srvmod", "server", "__init__.py")
    check(mm.pending() == {"srvmod": {"action": "install", "version": "1.0.0", "server": True}}
          and not os.path.exists(spart) and not os.path.exists(os.path.join(mm.INSTALL_DIR, "srvmod")),
          "online install of server code: checked, stored, and waiting for the server's next start")
    check(mm.apply_pending() == {"srvmod": None} and mm.pending() == {}, "the start puts it in place")
    check(os.path.isfile(spart) and os.path.isfile(os.path.join(mm.INSTALL_DIR, "srvmod", "module.js"))
          and not os.path.exists(os.path.join(mm.INSTALL_DIR, "srvmod", "server")),
          "server files go to server_modules/, not under the web folder")
    fp = mm.server_fingerprint("srvmod")
    open(os.path.join(sdir, "server", "__init__.py"), "ab").write(b"import os\n")
    refused(lambda: mm.install_online("srvmod", index=mm.online_index(force=True)), "a tampered server file", "does not match")
    check(mm.server_fingerprint("srvmod") == fp and mm.pending() == {}, "a refused update leaves the server part alone and nothing waiting")
    # module.json swapped for one that lists other files than the signed index does
    open(os.path.join(sdir, "server", "__init__.py"), "wb").write(sfiles["server/__init__.py"])
    other = json.dumps(dict(smeta, files=["module.json", "module.js"])).encode()
    open(os.path.join(sdir, "module.json"), "wb").write(other)
    lying = json.loads(json.dumps(with_server))
    lying["modules"]["srvmod"]["sha256"]["module.json"] = hashlib.sha256(other).hexdigest()
    lying["modules"]["srvmod"]["sizes"]["module.json"] = len(other)
    publish(lying, "index2.json")
    refused(lambda: mm.install_online("srvmod", index=mm.online_index(force=True)), "module.json and index disagree", "different files")
    check(mm.pending() == {}, "... and nothing waits after the refusal")
    os.remove(os.path.join(repo, "modules", "index2.json"))
    os.remove(os.path.join(repo, "modules", "index2.json.sig"))

    # ---- tools/publish_modules.py writes both lists ---------------------------------------------------------------
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import publish_modules
    open(os.path.join(sdir, "module.json"), "wb").write(sfiles["module.json"])
    keyfile = os.path.join(tmp, "signing.key")
    open(keyfile, "w").write(seed.hex() + "\n")
    real_source, real_argv = mm.SOURCE_DIR, sys.argv
    mm.SOURCE_DIR, sys.argv = os.path.join(repo, "modules"), ["publish_modules.py", "--key", keyfile]
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            publish_modules.main()
    finally:
        mm.SOURCE_DIR, sys.argv = real_source, real_argv
    full = json.load(open(os.path.join(repo, "modules", "index2.json")))
    legacy = json.load(open(os.path.join(repo, "modules", "index.json")))
    # what the folder holds, read here and not through module_manager: every module, and those an older install can
    # take (nothing but .js files beside module.json)
    folder = os.path.join(repo, "modules")
    every = sorted(d for d in os.listdir(folder) if os.path.isfile(os.path.join(folder, d, "module.json")))
    old_kind = [d for d in every
                if all(f == "module.json" or f.endswith(".js")
                       for f in json.load(open(os.path.join(folder, d, "module.json"), encoding="utf-8"))["files"])]
    check(full["format"] == 2 and sorted(full["modules"]) == every and {"srvmod", "visualizer"} <= set(every),
          "publish: index2.json lists every module")
    check(legacy["format"] == 1 and sorted(legacy["modules"]) == old_kind
          and "visualizer" in old_kind and "srvmod" not in old_kind,
          "publish: index.json leaves out the modules with server code")
    check(mm.online_index(force=True)["format"] == 2 and mm.online_index()["unsigned"] is None, "... and what it published is accepted")
    # --unsigned: index2.json alone, without a signature; the old list and its signature stay
    legacy_before = [open(os.path.join(folder, n), "rb").read() for n in ("index.json", "index.json.sig")]
    mm.SOURCE_DIR, sys.argv = folder, ["publish_modules.py", "--unsigned"]
    try:
        with contextlib.redirect_stdout(io.StringIO()) as said:
            publish_modules.main()
    finally:
        mm.SOURCE_DIR, sys.argv = real_source, real_argv
    check(not os.path.exists(os.path.join(folder, "index2.json.sig")) and "NOT SIGNED" in said.getvalue()
          and sorted(json.load(open(os.path.join(folder, "index2.json")))["modules"]) == every,
          "publish --unsigned: index2.json without a signature, and it says so")
    check([open(os.path.join(folder, n), "rb").read() for n in ("index.json", "index.json.sig")] == legacy_before,
          "... index.json and its signature are left alone")
    check(mm.online_index(force=True)["unsigned"] == "it has no signature", "... and an install reads it as not signed")
    os.remove(os.path.join(repo, "modules", "index2.json"))
    check(mm.online_index(force=True)["format"] == 1 and mm.online_index()["unsigned"] is None, "... both lists")

    srv.shutdown()

    # the real published lists (those present): signed by the key in module_manager.py, or published without a
    # signature (tools/publish_modules.py --unsigned), never with a signature that is not the key's
    import importlib
    fresh = importlib.reload(mm)
    for name in (fresh.LEGACY_INDEX_NAME, fresh.INDEX_NAME):
        real = os.path.join(fresh.SOURCE_DIR, name)
        if not os.path.isfile(real):
            continue
        raw = open(real, "rb").read()
        if os.path.isfile(real + ".sig"):
            fresh.check_index(raw, open(real + ".sig").read())
            check(True, "modules/%s verifies with the embedded public key" % name)
        else:
            check(name == fresh.INDEX_NAME and fresh.check_index(raw, None, unsigned_ok=True)["unsigned"] == "it has no signature",
                  "modules/%s has no signature: only index2.json may be published like that" % name)
        for mid, ent in json.loads(raw)["modules"].items():
            for rel in ent["files"]:
                data = open(os.path.join(fresh.SOURCE_DIR, mid, *rel.split("/")), "rb").read()
                check(hashlib.sha256(data).hexdigest() == ent["sha256"][rel], "%s is current for %s/%s (run tools/publish_modules.py)" % (name, mid, rel))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("module_manager checks: %d passed" % ok)
