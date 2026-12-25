#!/usr/bin/env python3
"""The full-screen way through install.sh, on the system's python3 (there is no venv yet). Standard library only.

install.sh starts this when somebody runs it at a terminal without saying which modules. The screens show what is
on the machine, let the person tick the optional modules and show the plan; then install.sh itself runs in a pane,
with the choice as its --modules option. So what is installed, and how, is in install.sh alone.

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

STAGES = ["This machine", "Modules", "Plan", "Install"]
NEEDS_PYTHON = (3, 10)
PACKAGES = (("python3-venv", "Python's venv module"), ("ffmpeg", "ffmpeg"), ("git", "git"))


def quiet(cmd):
    try:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def missing_packages():
    """The system packages install.sh would install, by the same tests."""
    lacking = []
    if shutil.which("dpkg"):
        if not quiet(["dpkg", "-s", "python3-venv"]):
            lacking.append("python3-venv")
    elif not quiet([sys.executable, "-c", "import venv, ensurepip"]):
        lacking.append("python3-venv")
    return lacking + [name for name in ("ffmpeg", "git") if not shutil.which(name)]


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


class Wizard:
    def __init__(self, term, no_apt=False, here=HERE):
        self.here, self.no_apt, self.script = here, no_apt, os.path.join(here, "install.sh")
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
            done = self.ui.walk([self.machine, self.modules, self.plan, self.install, self.after], None)
        if not done or self.code is None:
            print("Nothing was changed.")
            return 1
        print("\n".join(self.out.last_part() if self.code == 0 else self.out.text()[-40:]))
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

    def command(self):
        return ["bash", self.script, "--plain", "--modules", ",".join(self.picked) or "none"] + (["--no-apt"] if self.no_apt else [])

    def plan(self, _):
        self.ui.at = 2
        apt = ["sudo", "apt-get", "install", "-y"] + self.lacking
        lines = ["  Folder     %s" % self.here,
                 ("  Packages   %s" % ("python3-venv, ffmpeg and git are there" if not self.lacking else ", ".join(self.lacking) if self.apt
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
        worker = sorted({f for m in chosen for f in m.get("worker") or ()})
        if worker:
            lines.append(("  NOTE       %s work on the GPU worker (features: %s). Install it with vision/install.sh on the machine with the graphics card."
                          % (", ".join(m["name"] for m in chosen if m.get("worker")), ", ".join(worker)), "warn"))
        if self.venv and server:
            lines.append(("  NOTE       a server that is running takes these modules at its next restart: venv/bin/python safe_restart.py", "warn"))
        lines += ["", "Nothing is changed before you choose Install."]
        if self.lacking and self.apt:
            lines.append("sudo asks for your password on the next screen; it is not kept.")
        shown = [line if isinstance(line, tuple) else (line, "accent" if line.startswith("  As root") else "") for line in lines]
        got = self.ui.page("The plan", shown, [("go", "Install"), ("back", "Back"), ("quit", "Quit")])
        if got == "go":
            return ui.NEXT
        return ui.QUIT if got in ("quit", ui.QUIT) else ui.BACK

    def install(self, _):
        self.ui.at = 3
        self.code, self.out = self.ui.run(
            "Installing", self.command(), cwd=self.here,
            note="The Python packages take a few minutes. If a module asks something, answer it here.",
            done="Finished.")
        return ui.NEXT

    def after(self, _):
        self.ui.at = 3
        if self.code != 0:
            return ui.SKIP
        try:
            port = int(os.environ.get("MEDIA_PORT") or 8000)
        except ValueError:
            port = 8000
        if port_answers(port):
            self.ui.page("AtriHord is installed", [
                "Something already answers on port %d, so a server seems to run here." % port, "",
                "It takes new modules with server code at its next restart:", "    venv/bin/python safe_restart.py"],
                [("exit", "Leave the installer")], back=False, changed="The install is done.")
            return ui.NEXT
        got = self.ui.menu("AtriHord is installed", ["What next?"], [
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
    unknown = [a for a in argv if a != "--no-apt"]
    if unknown:
        sys.exit("install_wizard.py is started by install.sh; it only takes --no-apt, not %s" % " ".join(unknown))
    try:
        term = ui.Terminal()
    except ui.NoConsole:
        return ui.NO_CONSOLE
    return Wizard(term, "--no-apt" in argv).go()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nstopped.")
