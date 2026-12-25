#!/usr/bin/env python3
"""The full-screen way through vision/install.sh. Standard library only.

installer.py calls run() where it would ask its questions line by line. The screens ask the same things, then start
installer.py again with the answers as its options (--features, --listen, --hours, ... and --yes): once with
--dry-run for the plan, then for real, in a pane. So what gets installed, and how, is in installer.py alone, and
everything a screen can choose can also be written on the command line.
"""
import os
import subprocess
import sys

import console_ui as ui

STAGES = ["This machine", "Features", "Settings", "Plan", "Install"]
NOT_UNDER_WSL = "Does not work under WSL: it needs the NVIDIA kernel driver of a real Linux."


def run(ins, args, term=None):
    """-> the exit code, or None where no full screen can be drawn: the caller then asks line by line.
    ins is installer.py, as the module that is running."""
    if args.listen and ins.check_listen(args.listen)[1]:
        return None                                 # a public address has a question of its own, asked in plain
    try:
        term = term or ui.Terminal()
    except ui.NoConsole:
        return None
    return Wizard(ins, args, term).go()


class Wizard:
    def __init__(self, ins, args, term, wanted=()):
        self.ins, self.args, self.term = ins, args, term
        self.say = print                            # the server's installer collects it, to print it at its own end
        self.cat = ins.fetch_models.catalogue()
        self.info = ins.look(args)
        ins.make_plan(args, self.info, [], None, None, self.cat)    # stops here, in plain words, where nothing can be installed
        self.default, self.accepted = ins.usual_features(args, self.info, self.cat)
        self.given = args.features is not None
        self.picked = ins.with_needs(ins.named_features(args, self.default)) if self.given else list(self.default)
        if not self.given:                          # what the server's modules want from a worker is ticked as well
            self.picked = ins.with_needs(self.picked + [f for f in wanted if f in ins.FEATURES])
        self.fresh = not (self.info["existing"] or {}).get("config")
        self.listen, self.hours, self.dll = args.listen, args.hours, args.dll or ""
        self.left_out, self.code, self.out = [], None, None
        self.base = [sys.executable, "-B", os.path.join(ins.HERE, "installer.py")]      # how installer.py is started again
        self.names = {f["id"]: f["name"] for f in ins.features_list.catalogue()}
        self.ui = ui.Console(term, "AtriHord GPU worker installer")
        self.ui.trail = STAGES

    def go(self):
        with self.ui:
            done = self.ui.walk([self.machine, self.features, self.licences, self.dll_file, self.server, self.when,
                                 self.plan, self.install], None)
        if not done or self.code is None:
            self.say("Nothing was changed.")
            return 1
        ok = self.code in (0, 3)                    # 3: installed, but a feature failed its test
        self.say("\n".join(self.out.last_part() if ok else self.out.text()[-40:]))
        if not ok:
            self.say("\nThe install did not finish (exit code %d). Running it again goes on from where it stopped." % self.code)
        return self.code

    def title(self, feature):
        return self.names.get(feature, feature)

    def needing(self, feature, among):
        """The features among those that cannot be without this one."""
        return [f for f in among if f != feature and feature in self.ins.with_needs([f])]

    # ---------------------------------------------------------------- screens

    def machine(self, _):
        self.ui.at = 0
        info, old = self.info, self.info["existing"]
        lines = ["  System   %s%s" % (info["os"], " (WSL)" if info["wsl"] else "")]
        for i, g in enumerate(info["gpus"]):
            lines.append("  %s %s, %d MB, driver %s" % ("Card    " if i == 0 else "        ", g["name"], g["mb"], g["driver"]))
        lines.append("  Python   " + (", ".join("%d.%d (%s)" % (v[0], v[1], p) for p, v, _ in info["pythons"]) or "none found"))
        if not old:
            lines.append("  Folder   %s: a new install" % self.args.prefix)
        elif old["managed"]:
            had = old["settings"].get("features")
            lines.append("  Folder   %s: an update of what is there%s" % (self.args.prefix, " (%s)" % ", ".join(had) if had else ""))
        else:
            lines.append("  Folder   %s: an install made by hand. Its packages, models and settings are kept." % self.args.prefix)
        if info["unit"]:
            lines.append("  Service  %s runs it" % info["unit"]["unit"])
        lines += ["", "This installs or updates the part of AtriHord that works on the graphics card: tags, captions, faces, "
                  "upscaling, Smooth motion, 2D to 3D. Nothing starts before you have seen the plan.",
                  "", "NVIDIA's driver is never installed or changed. Folder, port, service and the Python to use are "
                  "options of install.sh (--help)."]
        got = self.ui.page("This machine", lines, [("next", "Continue"), ("quit", "Quit")], back=False)
        return ui.NEXT if got == "next" else ui.QUIT

    def features(self, _):
        self.ui.at = 1
        if self.given:
            return ui.SKIP
        ins, cat = self.ins, self.cat
        items = []
        for f, (title, needs, _) in ins.FEATURES.items():
            models = [m for m in cat["models"] if m["feature"] == f]
            size = sum(x["size"] for m in models for x in m["files"]) // 10**6
            detail = ["Needs: " + ", ".join(self.title(n) for n in needs)] if needs else []
            for m in models:
                detail.append("%s, %d MB, %s" % (m["name"], sum(x["size"] for x in m["files"]) // 10**6, m["licence"]))
                if m.get("noncommercial"):
                    detail.append(("For NON-COMMERCIAL use only: the next screen asks you to accept that.", "warn"))
            wsl = self.info["wsl"] and bool({"interp", "stereo3d"} & set(ins.with_needs([f])))
            items.append({"id": f, "label": title, "note": "%d MB" % size if size else "", "detail": detail,
                          "on": f in self.picked and not wsl, "locked": NOT_UNDER_WSL if wsl else ""})

        def follow(items, i):
            """A feature takes what it needs with it, and what needs it goes with it."""
            by_id = {it["id"]: it for it in items}
            me, moved = items[i], []
            others = ins.with_needs([me["id"]]) if me["on"] else self.needing(me["id"], list(by_id))
            for f in others:
                it = by_id[f]
                if f != me["id"] and it["on"] != me["on"] and not it["locked"]:
                    it["on"] = me["on"]
                    moved.append(self.title(f))
            return ("Ticked as well, because it is needed: %s" if me["on"] else "Unticked as well, because it needs this: %s") % ", ".join(moved) if moved else ""

        got = self.ui.checklist("What should this machine do for AtriHord?",
                                ["Sizes are the downloads; the plan shows the disk space."], items, follow)
        if got in (ui.BACK, ui.QUIT):
            return got
        self.picked = ins.with_needs(got)
        return ui.NEXT

    def licences(self, _):
        self.ui.at = 1
        asked = False
        for f in list(self.picked):
            if f not in self.picked or f in self.accepted:
                continue
            for m in self.ins.noncommercial(f, self.cat):
                asked = True
                got = self.ui.page("A licence to accept", [
                    ("%s is for NON-COMMERCIAL use only." % m["name"], "warn"), "",
                    "  Licence   %s" % m["licence"], "  Page      %s" % m["page"], "  Part of   %s" % self.title(f), "",
                    "Is your use non-commercial, and do you accept that?"],
                    [("no", "Leave it out"), ("yes", "Yes, I accept")])
                if got in (ui.BACK, ui.QUIT):
                    return got
                if got == "no":
                    gone = [f] + self.needing(f, self.picked)
                    self.picked = [p for p in self.picked if p not in gone]
                    self.left_out += [g for g in gone if g not in self.left_out]
                    break
            else:
                self.accepted.add(f)
        return ui.NEXT if asked else ui.SKIP

    def dll_file(self, _):
        self.ui.at = 2
        there = os.path.exists(os.path.join(self.args.prefix, "vidinterp/lsfg-vk.dll"))
        if "interp" not in self.picked or self.args.dll or there:
            return ui.SKIP

        def check(path):
            return "" if not path or os.path.isfile(os.path.expanduser(path)) else "There is no such file: " + path

        got = self.ui.ask_text("A file of yours for Smooth motion", [
            "Smooth motion works with lsfg-vk.dll, which comes with the paid app Lossless Scaling (Steam, beta branch "
            "\"lsfg-vk\"). AtriHord cannot ship it: copy yours to this machine and name it here.", "",
            "Without it %s, until you run this again with the file."
            % ("Smooth motion and 2D to 3D are installed but do not work" if "stereo3d" in self.picked
               else "Smooth motion is installed but does not work")],
            "Where is lsfg-vk.dll? (leave empty to add it later)", self.dll, check)
        if got in (ui.BACK, ui.QUIT):
            return got
        self.dll = os.path.abspath(os.path.expanduser(got)) if got else ""
        return ui.NEXT

    def server(self, _):
        self.ui.at = 2
        if self.args.listen or not self.fresh:
            return ui.SKIP
        ins = self.ins
        while True:
            got = self.ui.menu("Where does the AtriHord server run?", [], [
                ("same", "On this same machine", "The worker listens on 127.0.0.1: nothing outside this machine reaches it."),
                ("other", "On another machine", "The worker listens on one address of this machine, in your network or VPN, and "
                 "only answers with its token. The traffic is not encrypted: keep it inside a network you trust.")],
                "other" if self.listen and self.listen != "127.0.0.1" else "same")
            if got in (ui.BACK, ui.QUIT):
                return got
            if got == "same":
                self.listen = "127.0.0.1"
                return ui.NEXT

            def check(addr):
                try:
                    addr, public = ins.check_listen(addr)
                except ins.Stop as exc:
                    return str(exc).replace("--listen needs", "This needs").replace("--listen ", "")
                return ("%s is a public address: the token and your pictures would cross the internet unencrypted. Use a "
                        "private address, or a VPN between the two machines." % addr) if public else ""

            private = [a for a in ins.addresses() if not ins.ipaddress.ip_address(a).is_global]
            start = self.listen if self.listen and self.listen != "127.0.0.1" else private[0] if private else ""
            addr = self.ui.ask_text("Where does the AtriHord server run?", [
                "The worker listens on one address only, never on every network this machine is in."],
                "This machine's address, that the server can reach", start, check)
            if addr == ui.QUIT:
                return addr
            if addr != ui.BACK:
                self.listen = ins.check_listen(addr)[0]
                return ui.NEXT

    def when(self, _):
        self.ui.at = 2
        if self.args.hours or not self.fresh:
            return ui.SKIP
        ins = self.ins
        while True:
            got = self.ui.menu("When may it work through the library?", [
                "Tags, captions and faces for the whole library are long work. Upscaling, Smooth motion and single pictures "
                "you ask for work at any time, whatever you choose here."], [
                ("any", "At any time", ""),
                ("span", "Only in certain hours", "For example at night, when nobody uses the graphics card.")],
                "span" if self.hours and self.hours != "any" else "any")
            if got in (ui.BACK, ui.QUIT):
                return got
            if got == "any":
                self.hours = "any"
                return ui.NEXT

            def check(text):
                try:
                    ins.parse_hours(text)
                except ins.Stop:
                    return "Write a time span like 02:30-08:00."
                return "" if text != "any" else "Write a time span like 02:30-08:00."

            span = self.ui.ask_text("When may it work through the library?", [], "From when to when? (24 hours, like 02:30-08:00)",
                                    self.hours if self.hours and self.hours != "any" else "02:30-08:00", check)
            if span == ui.QUIT:
                return span
            if span != ui.BACK:
                self.hours = span
                return ui.NEXT

    def options(self):
        """The answers, as the options installer.py takes."""
        a, noncommercial = self.args, [f for f in self.picked if self.ins.noncommercial(f, self.cat) and f in self.accepted]
        out = ["--prefix", a.prefix, "--features", ",".join(self.picked) or "none"]
        if noncommercial:
            out += ["--accept-noncommercial", ",".join(noncommercial)]
        for name, value in (("listen", self.listen), ("hours", self.hours), ("dll", self.dll), ("port", a.port),
                            ("python", a.python), ("service", a.service), ("user", a.user if a.user != self.ins.SERVICE else None)):
            if value:
                out += ["--" + name, str(value)]
        return out + ["--" + f.replace("_", "-") for f in ("upgrade_packages", "no_apt", "skip_selftest", "ignore_selftest")
                      if getattr(a, f)]

    def command(self, *more):
        return self.base + self.options() + ["--plain"] + list(more)

    def plan(self, _):
        self.ui.at = 3
        self.ui.busy("The plan", "Looking at what is here and what is missing…")
        try:
            got = subprocess.run(self.command("--dry-run"), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, timeout=300)
            code, text = got.returncode, got.stdout.decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError) as exc:
            code, text = 1, "error: %s" % exc
        lines = [line.rstrip() for line in text.splitlines()]
        lines = [line for line in lines if line not in ("== The plan", "Dry run: nothing was changed.")]
        while lines and not lines[0]:
            lines.pop(0)
        while lines and not lines[-1]:
            lines.pop()
        if code:
            got = self.ui.page("This cannot be installed as chosen", [(line, "bad" if line.startswith("error") else "") for line in lines]
                               + ["", "Go back and choose differently, or leave and put it right first."],
                               [("back", "Back"), ("quit", "Quit")])
            return ui.QUIT if got in ("quit", ui.QUIT) else ui.BACK
        shown = [(line, "warn" if line.startswith("  NOTE") else "accent" if line.lstrip().startswith("sudo ") else "") for line in lines]
        left_out = [f for f in self.left_out if f not in self.picked]      # not one that was ticked again and accepted since
        if left_out:
            shown += ["", ("  Left out, because the licence was not accepted: %s" % "; ".join(self.title(f) for f in left_out), "warn")]
        shown += ["", "Nothing is changed before you choose Install."]
        if any(line.lstrip().startswith("sudo ") for line in lines):
            shown.append("sudo asks for your password on the next screen; it is not kept.")
        got = self.ui.page("The plan", shown, [("go", "Install"), ("back", "Back"), ("quit", "Quit")])
        if got == "go":
            return ui.NEXT
        return ui.QUIT if got in ("quit", ui.QUIT) else ui.BACK

    def install(self, _):
        self.ui.at = 4
        self.code, self.out = self.ui.run(
            "Installing", self.command("--yes"), partly={3: "Installed, but not everything works yet. The lines below say what."},
            note="This takes a while: the packages and models are several GB. You can leave it alone; it stops by itself "
                 "if something fails, and running it again goes on from there.",
            done="Finished. The address and the token for the server follow when you leave this screen.")
        return ui.NEXT
