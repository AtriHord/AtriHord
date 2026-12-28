#!/usr/bin/env python3
"""The full-screen way through install.sh, on the system's python3 (there is no venv yet). Standard library only.

install.sh starts this when somebody runs it at a terminal without saying which modules. The screens show what is
on the machine, let the person tick the optional modules and show the plan; then install.sh itself runs in a pane,
with the choice as its --modules option. So what is installed, and how, is in install.sh alone.

In a folder where AtriHord has not run yet it first asks for the version (install_version.py): the last release or the
latest on main. When that changes the files here it ends with 97, and install.sh starts again as that version's.

It also asks whether the GPU worker goes on this machine too. If so, its own screens (vision/worker_wizard.py)
follow once the server is installed. The stage "Storage" asks where the data goes (install_storage.py, which
install.sh --plain uses as well). --check-worker and --worker-plain are that question's part of the line-by-line way.

Exit code 98: no full screen can be drawn here; install.sh then asks line by line as it always did.
The screens themselves are vision/console_ui.py, which the GPU worker's installer (vision/worker_wizard.py) uses too.
"""
import os
import shutil
import socket
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "vision"))
import console_ui as ui                             # noqa: E402
import install_storage                              # noqa: E402
import install_version                              # noqa: E402

STAGES = ["This machine", "Modules", "Storage", "Plan", "Install"]
NEEDS_PYTHON = (3, 10)


def packages():
    """[(package, command or None)] of system_packages.txt, which install.sh reads too."""
    with open(os.path.join(HERE, "system_packages.txt"), encoding="utf-8") as f:
        rows = [line.split("#", 1)[0].split() for line in f]
    return [(r[0], r[2] if r[1] == "command" else None) for r in rows if r]


PACKAGES = [(name, "Python's venv module" if name == "python3-venv" else name) for name, _command in packages()]


def quiet(cmd):
    try:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def missing_packages():
    """The system packages install.sh would install, by the same tests."""
    def there(name, command):
        if command:
            return shutil.which(command)
        if shutil.which("dpkg"):
            return quiet(["dpkg", "-s", name])
        return name != "python3-venv" or quiet([sys.executable, "-c", "import venv, ensurepip"])
    return [name for name, command in packages() if not there(name, command)]


def start_trial(here):
    """Becomes the server of this folder: for this machine only, without a login."""
    python = os.path.join(here, "venv", "bin", "python")
    os.chdir(here)
    # Under its own path: started as plain "python" it would not know that it is venv's, and find no packages.
    os.execve(python, [python, "server.py"], dict(os.environ, MEDIA_SINGLE_USER="me"))


def port_answers(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def worker_installer():
    import installer                                # vision/installer.py, on the path since the top of this file
    return installer


def worker_check():
    """(can the GPU worker be installed here, what to say about it, is one installed already). The answer is the
    worker installer's own: it looks at this machine and makes its plan, which stops where nothing can be installed."""
    try:
        ins = worker_installer()
        if getattr(os, "geteuid", lambda: 1)() == 0:
            return False, "The worker installer does not run as root. Run vision/install.sh as your own account.", False
        args = ins.parse([])
        info = ins.look(args)
        there = bool((info["existing"] or {}).get("config"))
        try:
            ins.make_plan(args, info, [], None, None, ins.fetch_models.catalogue())
        except ins.Stop as exc:
            return False, str(exc), there
        return True, "Found: %s." % ", ".join("%s, driver %s" % (g["name"], g["driver"]) for g in info["gpus"]), there
    except Exception as exc:                        # a machine the check cannot read: say so, the server still installs
        return False, "This machine could not be looked at (%s: %s)." % (type(exc).__name__, exc), False


def worker_arguments(no_apt, fresh):
    """What the server's installer knows for the worker's: the server is on this machine, so a new worker listens on
    127.0.0.1. One that is there keeps its address: it may serve another server as well."""
    return (["--listen", "127.0.0.1"] if fresh else []) + (["--no-apt"] if no_apt else [])


def worker_plain(no_apt):
    """The worker's install, line by line, after the server's. -> its exit code."""
    _ok, _said, there = worker_check()
    args = worker_arguments(no_apt, not there) + ["--plain"] + ([] if sys.stdin.isatty() else ["--yes"])
    return subprocess.call([sys.executable, "-B", os.path.join(HERE, "vision", "installer.py")] + args)


WORKER_STATE = {"installed": "installed on this machine", "partly": "installed, but a feature failed its test",
                "left": "not installed: you left its screens", "failed": "not installed: its installer did not finish"}


class Wizard:
    def __init__(self, term, no_apt=False, here=HERE, worker=None, storage=None, ask_version=False):
        self.here, self.no_apt, self.script = here, no_apt, os.path.join(here, "install.sh")
        self.term = term
        self.worker, self.asked_worker = worker, worker is None      # True or False once answered; None before
        self.worker_state, self.worker_said = None, []
        self.ask_version, self.version_changed = ask_version, False
        self.storage = dict(storage or {})              # {option of install_storage: folder}
        self.asked_storage = not storage
        self.python_ok = sys.version_info[:2] >= NEEDS_PYTHON
        self.lacking = missing_packages()
        self.apt = bool(shutil.which("apt-get")) and not no_apt
        self.venv = os.access(os.path.join(here, "venv", "bin", "python"), os.X_OK)
        self.mm, self.sources, self.installed, self.broken = None, {}, {}, ""
        if self.python_ok:
            try:
                if here not in sys.path:
                    sys.path.insert(0, here)
                import module_manager
                self.mm = module_manager
                self.sources = {mid: m for mid, m in module_manager.local_sources(os.path.join(here, "modules")).items()}
                self.installed = {mid: m for mid, m in module_manager.installed().items() if "error" not in m}
            except Exception as exc:                # the modules cannot be listed: say so, the rest still installs
                self.broken = "%s: %s" % (type(exc).__name__, exc)
        first = not self.installed
        self.picked = [mid for mid, m in self.sources.items() if "error" not in m
                       and (mid in self.installed or (first and m.get("install_default")))]
        self.code, self.out, self.start = None, None, False
        try:
            with open(os.path.join(here, "VERSION"), encoding="utf-8") as fh:
                version = fh.readline().strip()[:32]
        except (OSError, UnicodeDecodeError):
            version = ""
        self.ui = ui.Console(term, "AtriHord %s installer" % version if version else "AtriHord installer")
        self.ui.trail = STAGES

    def go(self):
        with self.ui:
            done = self.ui.walk([self.machine, self.version, self.modules, self.gpu_worker, self.folders, self.plan, self.install], None)
        if self.version_changed:
            return install_version.AGAIN
        if done and self.code == 0:
            if self.worker:
                self.worker_state = self.install_worker()
            with self.ui:
                self.after(None)
        if not done or self.code is None:
            print("Nothing%s was changed." % (" else" if os.environ.get(install_version.CHOSEN) else ""))
            return 1
        print("\n".join(self.out.last_part() if self.code == 0 else self.out.text()[-40:]))
        if self.worker_state:
            if self.worker_said:
                print("\n== The GPU worker\n" + "\n".join(self.worker_said))
            print("\nAtriHord: installed. GPU worker: %s." % WORKER_STATE[self.worker_state])
            if self.worker_state in ("left", "failed"):
                print("To install it later: bash vision/install.sh")
        if self.code:
            print("\nThe install did not finish (exit code %d). Running ./install.sh again goes on from where it stopped." % self.code)
        elif self.start:
            print("\nStarting AtriHord for this machine only, without a login. Ctrl-C stops it.\n", flush=True)
            start_trial(self.here)
        return self.code

    def name(self, mid):
        return self.sources.get(mid, {}).get("name") or mid

    def requires(self, mid, seen=()):
        """The modules this one cannot be without, itself included."""
        got = [mid]
        for other in self.sources.get(mid, {}).get("requires") or ():
            if other not in seen and other not in got:
                got += [m for m in self.requires(other, tuple(seen) + tuple(got)) if m not in got]
        return got

    # ---------------------------------------------------------------- screens

    def machine(self, _):
        self.ui.at = 0
        lines = ["  Folder    %s" % self.here,
                 ("  Python    %d.%d%s" % (sys.version_info[0], sys.version_info[1],
                                           "" if self.python_ok else ": too old, AtriHord needs %d.%d or newer" % NEEDS_PYTHON),
                  "" if self.python_ok else "bad")]
        there = [what for name, what in PACKAGES if name not in self.lacking]
        if there:
            lines.append("  There     %s" % ", ".join(there))
        if self.lacking:
            lines.append(("  Missing   %s%s" % (", ".join(self.lacking), ": the installer adds them with apt" if self.apt else
                                                ": this does not install them%s. AtriHord needs them" % (", because of --no-apt" if self.no_apt else "")),
                          "warn"))
        lines.append("  venv/     %s" % ("is there: this is an update" if self.venv else "is made new"))
        if self.installed:
            lines.append("  Modules   installed now: %s" % ", ".join("%s %s" % (self.name(mid), m.get("version", "")) for mid, m in self.installed.items()))
        if self.broken:
            lines.append(("  Modules   cannot be listed (%s)" % self.broken, "warn"))
        lines += ["", "This installs AtriHord in this folder: venv/, its packages and the modules you choose. Nothing outside "
                  "it is changed, except missing system packages, which the plan shows first.",
                  "", "Running it again is safe: it adds what is missing."]
        if not self.python_ok or ("python3-venv" in self.lacking and not self.apt and not self.venv):
            self.ui.page("This machine", lines + ["", ("It cannot be installed here before that is put right.", "bad")],
                         [("quit", "Quit")], back=False)
            return ui.QUIT
        got = self.ui.page("This machine", lines, [("next", "Continue"), ("quit", "Quit")], back=False)
        return ui.NEXT if got == "next" else ui.QUIT

    def version(self, _):
        self.ui.at = 0
        if not self.ask_version:
            return ui.SKIP
        self.ui.busy("Which version?", "Looking at what there is…")
        found = install_version.offers()
        rows = install_version.choices(found)
        lines = [(line, "warn") for line in install_version.unavailable(found)]
        while True:
            got = self.ui.menu("Which version of AtriHord?", lines, rows)
            if got in (ui.BACK, ui.QUIT):
                return got
            if not got:
                return ui.NEXT
            offer = next(o for o in found if o["channel"] == got)
            unsigned = bool(offer["found"]["unsigned"]) and not offer["same"]
            if unsigned:
                sure = self.ui.page("Not properly signed", [(install_version.cu.UNSIGNED_WARNING, "warn")],
                                    [("back", "Back"), ("go", "Take it anyway")])
                if sure == ui.QUIT:
                    return sure
                if sure != "go":
                    continue
            if not offer["same"]:
                self.ui.busy("Which version?", "Getting AtriHord %s…" % offer["version"])
            try:
                self.version_changed = install_version.take(offer, unsigned)
            except (install_version.cu.UpdateError, OSError, ValueError) as exc:
                lines = [("It was not taken: %s" % exc, "bad")]
                continue
            return ui.QUIT if self.version_changed else ui.NEXT

    def modules(self, _):
        self.ui.at = 1
        if not self.sources:
            return ui.SKIP
        mm, items = self.mm, []
        for mid, m in self.sources.items():
            if "error" in m:
                items.append({"id": mid, "label": mid, "note": "", "detail": [], "on": False, "locked": "It cannot be installed: " + m["error"]})
                continue
            was = self.installed.get(mid, {}).get("version")
            detail = [m.get("description", "")]
            if mm.has_server(m):
                detail.append("Carries server code: it runs as the server's account and can do what that account can.")
            if m.get("requires"):
                detail.append("Needs the module: " + ", ".join(self.name(r) for r in m["requires"]))
            for prog, p in ((m.get("needs") or {}).get("programs") or {}).items():
                found = bool(shutil.which(prog))
                if "optional" in p:
                    detail.append("Works with %s for %s: %s" % (prog, p["optional"], "it is here." if found else "not found here (%s)." % p.get("hint", "install it yourself")))
                else:
                    detail.append(("Needs the program %s: %s" % (prog, "it is here." if found else "not found here. The installer says how to get it, and the module waits until then."),
                                   "" if found else "warn"))
            if (m.get("setup") or {}).get("root"):
                detail.append("Needs one step as root: %s. The installer shows it and asks before it runs." % m["setup"]["root"].get("does", ""))
            if m.get("worker"):
                detail.append("Needs the GPU worker with: %s%s. That is vision/install.sh, on the machine with the graphics card."
                              % (", ".join(m["worker"]), " (and for all of it: %s)" % ", ".join(m["worker_extra"]) if m.get("worker_extra") else ""))
            if was:
                detail.append("Installed here: %s. Unticking does not remove it; that is done in Settings, Server, Modules." % was)
            note = ("installed %s" % was if was == m.get("version") else "%s, update to %s" % (was, m.get("version"))) if was \
                else "GPU worker" if m.get("worker") else ""
            items.append({"id": mid, "label": m.get("name") or mid, "note": note, "detail": detail, "on": mid in self.picked})

        def follow(items, i):
            by_id = {it["id"]: it for it in items}
            me, moved = items[i], []
            others = self.requires(me["id"]) if me["on"] else [mid for mid in by_id if me["id"] in self.requires(mid)]
            for mid in others:
                it = by_id.get(mid)
                if it and mid != me["id"] and it["on"] != me["on"] and not it.get("locked"):
                    it["on"] = me["on"]
                    moved.append(it["label"])
            return ("Ticked as well, because it is needed: %s" if me["on"] else "Unticked as well, because it needs this: %s") % ", ".join(moved) if moved else ""

        got = self.ui.checklist("Which optional modules?", [
            "The library itself is always installed. Everything here can be added or removed later in Settings."], items, follow)
        if got in (ui.BACK, ui.QUIT):
            return got
        self.picked = got
        return ui.NEXT

    def gpu_worker(self, _):
        self.ui.at = 1
        if not self.asked_worker:
            return ui.SKIP
        self.ui.busy("The GPU worker", "Looking at the graphics card…")
        ok, said, there = worker_check()
        lines = ["The GPU worker does the graphics card's work: tags, captions, faces, upscaling, Smooth motion, 2D to 3D.", ""]
        lines += [(line.strip(), "" if ok else "warn") for line in said.splitlines()]
        if there:
            lines.append("A worker is installed here already: this would update it.")
        got = self.ui.menu("Install the GPU worker on this machine too?", lines, [
            ("no", "No", "The worker can be installed later, here or on another machine, with vision/install.sh."),
            ("yes", "Yes", "After AtriHord is installed, the worker's own screens ask for features, licences and hours.")],
            ("yes" if ok else "no") if self.worker is None else "yes" if self.worker else "no")
        if got in (ui.BACK, ui.QUIT):
            return got
        self.worker = got == "yes"
        return ui.NEXT

    def storage_review(self, options):
        modules = list(self.picked)
        return install_storage.review(self.here, install_storage.chosen(options, modules, self.here), modules, install_storage.drives())

    def folders(self, _):
        self.ui.at = 2
        if not self.asked_storage:
            return ui.SKIP
        try:
            now = install_storage.current(self.here)
        except (OSError, ValueError) as exc:
            got = self.ui.page("Where the data goes", [("The folders cannot be changed here: %s" % exc, "warn")], [("next", "Continue")])
            return ui.NEXT if got == "next" else got
        found = install_storage.drives()
        better = install_storage.recommend(self.here, found)
        lines = ["Drives of this machine:"] + [("  " + row, "") for row in install_storage.drive_rows(found)]
        if better:
            lines += ["", "Suggested: bulk data on the spinning disk, fast data on the SSD."]
        steps = ["menu"]
        options = dict(self.storage)
        while steps:
            step = steps[-1]
            if step == "menu":
                got = self.ui.menu("Where the data goes", lines, [
                    ("keep", "As it is now" if now else "Inside the app folder", ""),
                    ("two", "Two places: bulk and fast", "Downloads and big files in one, thumbnails and the AI index in the other."),
                    ("each", "Set each folder separately", "")],
                    "two" if "--bulk-dir" in self.storage or "--fast-dir" in self.storage else "each" if self.storage else "keep")
                if got in (ui.BACK, ui.QUIT):
                    return got
                if got == "keep":
                    self.storage = {}
                    return ui.NEXT
                options = {}
                asks = ([("--bulk-dir", "Bulk data", "Downloads and big rebuildable files. Big, may be a spinning disk.", better[0] if better else ""),
                         ("--fast-dir", "Fast data", "Thumbnails and the AI index. Small, read all the time: an SSD.", better[1] if better else "")]
                        if got == "two" else
                        [(s[1], s[2], install_storage.WHAT[s[0]], now.get(s[0], ""))
                         for s in install_storage.usable(install_storage.SETTINGS, self.picked)])
                steps.append(0)
                continue
            option, label, what, start = asks[step]

            def wrong(text, option=option):
                if not text:
                    return ""
                refused = self.storage_review(dict(options, **{option: text}))[2]
                return refused[0] if refused else ""

            typed = self.ui.ask_text(label, [what, "Empty: %s." % ("as it is now" if now else "inside the app folder")],
                                     "Folder", self.storage.get(option, start), wrong)
            if typed == ui.QUIT:
                return typed
            if typed == ui.BACK:
                steps.pop()
                continue
            if typed:
                options[option] = typed
            else:
                options.pop(option, None)
            if step + 1 < len(asks):
                steps.append(step + 1)
                continue
            self.storage = options
            return ui.NEXT

    def features_wanted(self):
        """What the chosen modules want from a GPU worker."""
        chosen = [m for mid, m in self.sources.items() if mid in self.picked]
        return sorted({f for m in chosen for key in ("worker", "worker_extra") for f in m.get(key) or ()})

    def install_worker(self):
        """The worker's screens, on the same terminal. -> a key of WORKER_STATE; what they print is kept."""
        import worker_wizard
        ins = worker_installer()
        try:
            there = worker_check()[2]
            args = ins.parse(worker_arguments(self.no_apt, not there))
            wizard = worker_wizard.Wizard(ins, args, self.term, wanted=self.features_wanted())
            wizard.say = self.worker_said.append
            code = wizard.go()
        except ins.Stop as exc:
            self.worker_said.append(str(exc))
            return "failed"
        except Exception as exc:                    # the server is installed all the same: say what went wrong
            self.worker_said.append("%s: %s" % (type(exc).__name__, exc))
            return "failed"
        if wizard.code is None:
            return "left"
        return "installed" if code == 0 else "partly" if code == 3 else "failed"

    def command(self):
        return (["bash", self.script, "--plain", "--modules", ",".join(self.picked) or "none", "--no-worker"]
                + [word for pair in self.storage.items() for word in pair]
                + (["--no-apt"] if self.no_apt else []))

    def plan(self, _):
        self.ui.at = 3
        apt = ["sudo", "apt-get", "install", "-y"] + self.lacking
        lines = ["  Folder     %s" % self.here,
                 ("  Packages   %s" % ("%s are there" % ", ".join(name for name, _what in PACKAGES) if not self.lacking else ", ".join(self.lacking) if self.apt
                                       else "%s missing, and not installed by this" % ", ".join(self.lacking)),
                  "" if self.apt or not self.lacking else "warn"),
                 "  Python     venv/ %s, with the packages of requirements.txt" % ("is brought up to date" if self.venv else "is made")]
        chosen = [m for mid, m in self.sources.items() if mid in self.picked]
        lines.append("  Modules    %s" % (", ".join("%s %s" % (m["name"], m["version"]) for m in chosen) or "none"))
        server = [m["name"] for m in chosen if self.mm.has_server(m)]
        if server:
            lines.append("             with server code, which runs as this account: %s" % ", ".join(server))
        kept = [self.name(mid) for mid in self.installed if mid not in self.picked]
        if kept:
            lines.append("             installed and left as they are: %s" % ", ".join(kept))
        if any((m.get("needs") or {}).get("programs") or (m.get("setup") or {}).get("root") or (m.get("needs") or {}).get("apt") for m in chosen):
            lines.append("  Setup      after the modules, the installer says what they need on this machine and asks before each step that uses sudo")
        if self.lacking and self.apt:
            lines += ["  As root    " + " ".join(apt)]
        try:
            _changes, folders, refused = self.storage_review(self.storage)
            lines += [("  Folders", "")] + [(text, "warn" if warning else "") for text, warning in folders]
            lines += [("    refused: " + text, "bad") for text in refused]
        except (OSError, ValueError) as exc:
            refused = []
            lines.append(("  Folders    could not be read: %s" % exc, "warn"))
        worker = sorted({f for m in chosen for f in m.get("worker") or ()})
        lines.append("  GPU worker %s" % ("is installed on this machine after AtriHord; its own screens ask the rest" if self.worker
                                          else "is not installed on this machine"))
        if worker:
            lines.append(("  NOTE       %s work on the GPU worker (features: %s). %s"
                          % (", ".join(m["name"] for m in chosen if m.get("worker")), ", ".join(worker),
                             "They are ticked on its screens." if self.worker else
                             "Install it with vision/install.sh on the machine with the graphics card."), "warn"))
        if self.venv and server:
            lines.append(("  NOTE       a server that is running takes these modules at its next restart: venv/bin/python safe_restart.py", "warn"))
        lines += ["", "Nothing is changed before you choose Install."]
        if self.lacking and self.apt:
            lines.append("sudo asks for your password on the next screen; it is not kept.")
        shown = [line if isinstance(line, tuple) else (line, "accent" if line.startswith("  As root") else "") for line in lines]
        got = self.ui.page("The plan", shown, ([] if refused else [("go", "Install")]) + [("back", "Back"), ("quit", "Quit")])
        if got == "go":
            return ui.NEXT
        return ui.QUIT if got in ("quit", ui.QUIT) else ui.BACK

    def install(self, _):
        self.ui.at = 4
        self.code, self.out = self.ui.run(
            "Installing", self.command(), cwd=self.here,
            note="The Python packages take a few minutes. If a module asks something, answer it here.",
            done="Finished.")
        return ui.NEXT

    def after(self, _):
        self.ui.at = 4
        if self.code != 0:
            return ui.SKIP
        worker = []
        if self.worker_state:
            worker = ["AtriHord: installed.", "GPU worker: %s." % WORKER_STATE[self.worker_state]]
            if self.worker_state in ("installed", "partly"):
                worker.append("Its address and token are printed when you leave; enter them in Settings, Vision worker.")
            else:
                worker.append("To install it later: bash vision/install.sh")
            worker.append("")
        try:
            port = int(os.environ.get("MEDIA_PORT") or 8000)
        except ValueError:
            port = 8000
        if port_answers(port):
            self.ui.page("AtriHord is installed", worker + [
                "Something already answers on port %d, so a server seems to run here." % port, "",
                "It takes new modules with server code, and folders you chose, at its next restart:",
                "    venv/bin/python safe_restart.py",
                "That stops a server which systemd does not run: start it again by hand."],
                [("exit", "Leave the installer")], back=False, changed="The install is done.")
            return ui.NEXT
        got = self.ui.menu("AtriHord is installed", worker + ["What next?"], [
            ("exit", "Leave the installer",
             "Start it later with: MEDIA_SINGLE_USER=me venv/bin/python server.py. For a service with sign-in see README.md."),
            ("start", "Start it now, as a private trial",
             "Only this machine reaches it, at http://127.0.0.1:%d/, and there is no login: every request counts as the admin. "
             "Never run it like this where others can reach it. Ctrl-C stops it." % port)],
            back=False, changed="The install is done.")
        self.start = got == "start"
        return ui.NEXT


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    rest, storage, unknown = list(argv), {}, []
    while rest:
        word = rest.pop(0)
        if word in install_storage.OPTIONS and rest:
            storage[word] = rest.pop(0)
        elif word not in ("--no-apt", "--worker", "--no-worker", "--check-worker", "--worker-plain"):
            unknown.append(word)
    if unknown:
        sys.exit("install_wizard.py is started by install.sh; it takes no option %s" % " ".join(unknown))
    if "--check-worker" in argv:
        ok, said, _there = worker_check()
        print(said)
        return 0 if ok else 1
    if "--worker-plain" in argv:
        return worker_plain("--no-apt" in argv)
    try:
        term = ui.Terminal()
    except ui.NoConsole:
        return ui.NO_CONSOLE
    return Wizard(term, "--no-apt" in argv,
                  worker=True if "--worker" in argv else False if "--no-worker" in argv else None, storage=storage,
                  ask_version=not os.environ.get(install_version.CHOSEN) and install_version.fresh()).go()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nstopped.")
