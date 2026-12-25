#!/usr/bin/env python3
"""The full-screen console of the installers (vision/console_ui.py).

    python3 tests/vision/console_ui_check.py        a few seconds

The screens are drawn on the stand-in terminal (Scripted): keys are pressed once a screen shows a text, and what
the screen showed is looked at. That part runs anywhere. A command at work in its pane, and the real terminal
(raw keys, the alternate screen, giving the terminal back), need Linux or WSL: there a child gets a real pty.
The two installers' own screens are checked in install_check.py and tests/server_checks/install_wizard_check.py.
"""
import os
import sys
import time

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VISION = os.path.join(REPO, "vision")
sys.path.insert(0, VISION)
import console_ui as ui

FAILED = []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else "   -> %s" % (detail,)), flush=True)
    if not cond:
        FAILED.append(label)


def console(script, **kw):
    term = ui.Scripted(script, **kw)
    return term, ui.Console(term, "Title")


def screen(term, n=-1):
    return "\n".join(term.seen[n][1])


# ------------------------------------------------------------------ keys and output --
check("keys: arrows, paging, text and control keys",
      ui.parse_keys(b"\x1b[A\x1bOB\x1b[5~\x1b[6~ab \r\t\x7f\x03") == ["up", "down", "pgup", "pgdn", "a", "b", "space", "enter", "tab", "backspace", "ctrl-c"])
check("keys: a letter beyond ASCII is one key", ui.parse_keys("ä€".encode()) == ["ä", "€"])
check("keys: a sequence this does not know is no key, a lone escape is one", ui.parse_keys(b"\x1b[15~x") == ["x"] and ui.parse_keys(b"\x1b") == ["esc"])

o = ui.Output()
o.feed(b"== First\r\nhello\rHELP\x1b[K\r\n\x1b[1;32mgreen\x1b[0m\r\n10%\r50%\r100%\r\n== Sec")
o.feed(b"ond step\r\npassword: ")
check("output: steps are the lines that begin with ==", o.steps == ["First", "Second step"], o.steps)
check("output: a carriage return writes over the line, colours are dropped",
      o.text() == ["== First", "HELP", "green", "100%", "== Second step", "password:"], o.text())
o = ui.Output()
o.feed(b"a\x1b[3")
o.feed(b"1mb\xc3")
o.feed(b"\xa4\tc\r\n")
check("output: a colour code or a letter cut in two between reads is put together", o.text() == ["abä     c"], o.text())
o = ui.Output(keep=10)
o.feed(b"".join(b"line %d\r\n" % i for i in range(50)))
check("output: only the newest lines are kept", len(o.lines) <= 10 and o.text()[-1] == "line 49" and o.dropped == 41, (len(o.lines), o.dropped))
o = ui.Output()
o.feed(b"== One\r\nx\r\n== Done\r\n  Address  http://127.0.0.1:8410\r\n")
check("output: the last part is what follows the last step", o.last_part() == ["== Done", "  Address  http://127.0.0.1:8410"], o.last_part())

folded = [t for t, _ in ui.wrap(["  Folder     /a/very/long/path/that/does/not/fit/into/the/width/of/this/screen/at/all"], 40)]
check("text: a labelled line continues under its value", len(folded) > 1 and all(line.startswith(" " * 13) for line in folded[1:]), folded)
check("text: control characters go, wide characters take one cell", ui.clean("a\x07b\x1b[0m\u6f22") == "ab[0m?", ui.clean("a\x07b\x1b[0m\u6f22"))

# ------------------------------------------------------------------ screens --
term, c = console([("The plan", ["down", "down", "right"]), ("line 9", ["enter"])], cols=80, rows=20)
got = c.page("The plan", ["  Folder   /opt/x"] + ["  line %d" % i for i in range(30)], [("go", "Install"), ("back", "Back")])
check("page: scrolls, and enter gives the chosen button", got == "back" and "line 0" not in screen(term) and "[ Back ]" in screen(term), screen(term))
term, c = console([("The plan", ["q"]), ("Leave the installer?", ["enter"]), ("The plan", ["q"]), ("Leave the installer?", ["l"])])
got = c.page("The plan", ["text"], [("go", "Install")], changed="Nothing was changed so far.")
check("page: q asks first; Stay goes on, Leave quits", got == ui.QUIT and "Nothing was changed so far." in screen(term, 1), screen(term, 1))
term, c = console([("The plan", ["esc"])])
check("page: escape goes back", c.page("The plan", ["text"], [("go", "Install")]) == ui.BACK)
term, c = console([("The plan", ["esc", "enter"])])
check("page: ... but not from a screen that has no way back", c.page("The plan", ["text"], [("go", "Install")], back=False) == "go")

term, c = console([("Where", ["down"]), ("(*) On another", ["enter"])])
got = c.menu("Where does it run?", [], [("same", "On this machine", "Only this machine."), ("other", "On another", "One address. " * 12)], "same")
check("menu: the arrows choose, enter takes it", got == "other" and "( ) On this machine" in screen(term) and screen(term).count("One address.") == 12, screen(term))

items = [{"id": "a", "label": "Alpha", "note": "12 MB", "detail": ["About alpha."], "on": True},
         {"id": "b", "label": "Beta", "note": "", "detail": ["About beta."], "on": False},
         {"id": "c", "label": "Gamma", "note": "", "detail": [], "on": False, "locked": "Not on this machine."}]


def follow(items, i):
    if items[i]["id"] == "b" and items[i]["on"]:
        items[0]["on"] = True
        return "Ticked as well: Alpha"
    return ""


term, c = console([("Tick", ["space", "down", "space"]), ("Ticked as well: Alpha", ["down", "space"]), ("Not on this machine.", ["enter"])])
got = c.checklist("Which?", ["Tick what you want."], items, follow)
check("checklist: space ticks, a tick can take others with it and says so, a locked row stays",
      got == ["a", "b"] and "[x] Alpha" in screen(term, 1) and "[x] Beta" in screen(term, 1) and "[-] Gamma" in screen(term, 2), screen(term, 2))
check("checklist: the row under the cursor is described below the list", "About alpha." in screen(term, 0) and "About beta." in screen(term, 1), screen(term, 1))
many = [{"id": str(i), "label": "Row %d" % i, "note": "", "detail": [], "on": False} for i in range(40)]
term, c = console([("Row 0", ["end"]), ("Row 39", ["space", "enter"])], rows=24)
check("checklist: a list longer than the screen scrolls with the cursor", c.checklist("Which?", [], many) == ["39"] and "Row 0 " not in screen(term), screen(term))

term, c = console([("address", list("192.0.2.300") + ["enter"]), ("not an address", ["backspace"] * 3 + ["5", "enter"])])
got = c.ask_text("Where?", ["One address only."], "This machine's address", "", lambda v: "" if v == "192.0.2.5" else "not an address: " + v)
check("text: what is wrong is said and can be corrected", got == "192.0.2.5" and "> 192.0.2.300" in screen(term), screen(term))
term, c = console([("Where?", ["ctrl-u", "x", "space", "y", "enter"])])
check("text: ctrl-u clears what was there", c.ask_text("Where?", [], "Path", "old") == "x y")
term, c = console([("Where?", ["q", "esc"])])
check("text: q is a letter here, escape goes back", c.ask_text("Where?", [], "Path", "") == ui.BACK and "> q" in "\n".join(term.screen), term.screen)

term, c = console([("Sure?", ["enter"])])
check("confirm: enter takes the careful answer", c.confirm(["Sure?"], yes="Do it", no="Leave it") is False)
term, c = console([("Sure?", ["left", "enter"])])
check("confirm: the arrows change it", c.confirm(["Sure?"], yes="Do it", no="Leave it") is True)

seen = []


def step(name, answers):
    def run(_):
        seen.append(name)
        return answers.pop(0)
    return run


term, c = console([])
done = c.walk([step("a", [ui.NEXT, ui.NEXT]), step("b", [ui.SKIP] * 3), step("c", [ui.BACK, ui.NEXT]), step("d", [ui.NEXT])], None)
check("walk: back skips a screen that has nothing to ask, and goes on from there", done and seen == ["a", "b", "c", "b", "a", "b", "c", "d"], seen)
seen = []
check("walk: back from the first screen stays there; quitting ends it",
      c.walk([step("a", [ui.BACK, ui.NEXT]), step("b", [ui.QUIT])], None) is False and seen == ["a", "a", "b"], seen)

term, c = console([("text", ["down"]), ("text", ["enter"])], cols=100, rows=30)
c.trail, c.at = ["This machine", "Modules", "Plan", "Install"], 1
c.page("Heading", ["text"] * 60, [("ok", "OK")])
first, second = len(term.writes[0]), len(term.writes[1])
check("drawing: the stages are along the top, with the one that is on", "This machine · Modules · Plan · Install" in screen(term) and "Step 2 of 4" in screen(term), screen(term))
check("drawing: after a key only the rows that changed are written again", 0 < second < first / 4, (first, second))
term, c = console([("text", ["enter"])], cols=72, rows=20, utf8=False)
c.trail, c.at = ["This machine", "Modules, a long name", "The plan in full", "Installing it all"], 2
c.page("Heading", ["text"], [("ok", "OK")])
check("drawing: without UTF-8 only ASCII is written", all(ord(ch) < 128 for w in term.writes for ch in w))
check("drawing: stages that do not fit give way to the one that is on", "The plan in full" in screen(term) and "Installing it all" not in screen(term), screen(term))

term, c = console([])
try:
    c.page("Heading", ["text"], [("ok", "OK")])
    stuck = ""
except AssertionError as exc:
    stuck = str(exc)
check("the stand-in fails a screen that waits for a key nobody presses, and shows it", "waits for a key" in stuck and "Heading" in stuck, stuck)

if ui.termios is None:
    try:
        ui.Terminal()
        refused = False
    except ui.NoConsole:
        refused = True
    check("without termios there is no console", refused)
    print("SKIP a command at work and the real terminal: they need Linux (WSL will do)")
    print("ALL PASS (without the Linux part)" if not FAILED else "%d FAILED: %s" % (len(FAILED), "; ".join(FAILED)))
    sys.exit(bool(FAILED))

# ------------------------------------------------------------------ a command at work (Linux) --
import pty
import select
import termios

PY = sys.executable


def at_work(script, code, **kw):
    term, c = console(script, patience=40)
    started = time.time()
    rc, out = c.run("Installing", [PY, "-c", code], **kw)
    return term, rc, out, time.time() - started


term, rc, out, _ = at_work([("Finished.", b"\r")], "print('== One'); print('working'); print('== Two'); print('  Address  x')")
check("run: the steps tick off, the output is shown, enter leaves", rc == 0 and out.steps == ["One", "Two"] and "ok  One" in screen(term) and "ok  Two" in screen(term)
      and "working" in screen(term) and out.last_part() == ["== Two", "  Address  x"], screen(term))

term, rc, out, _ = at_work([("Go on? [y/N]", b"y\r"), ("Finished.", b"\r")],
                           "print('== Asking'); a = input('Go on? [y/N] '); print('you said: ' + a)")
check("run: a question of the command is answered in the pane", rc == 0 and "you said: y" in out.text(), out.text())
check("run: ... and while it runs the keys are said to go to the installer", "keys go to the installer" in screen(term, 0), screen(term, 0))
rows = [row.strip() for row in screen(term).splitlines()]
check("run: once it is over, the line under the result says to press ENTER",
      rows[rows.index("Finished.") + 1] == "Press ENTER to continue." and "Press ENTER" not in screen(term, 0), screen(term))
boxed = [row.strip() for row in screen(term).splitlines()]
check("run: what the command writes is in a box, with no caption",
      any(r.startswith("┌─") and r.endswith("─┐") for r in boxed) and any(r.startswith("└─") and r.endswith("─┘") for r in boxed)
      and any(r.startswith("│ you said: y") and r.endswith("│") for r in boxed) and "installer says" not in screen(term), screen(term))
term, rc, out, _ = at_work([("Finished.", b"\r")], "print(); print('== One'); print('done')")
boxed = [row.strip() for row in screen(term).splitlines()]
check("run: ... which does not begin with an empty line", boxed[[r[:2] for r in boxed].index("┌─") + 1].startswith("│ == One"), screen(term))

term, rc, out, _ = at_work([("password for tester:", b"kept-nowhere\r"), ("Finished.", b"\r")],
                           "import getpass; p = getpass.getpass('[sudo] password for tester: '); print('got %d characters' % len(p))")
shown = "\n".join("\n".join(rows) for _, rows in term.seen) + "\n".join(out.text())
check("run: a password goes to the command and shows nowhere", rc == 0 and "got 12 characters" in out.text() and "kept-nowhere" not in shown, out.text())
check("run: ... and the screen says that it is a password and where it goes", "type your password" in screen(term, 0), screen(term, 0))

term, rc, out, _ = at_work([("exit code 3", b"\r")], "import sys; print('== One'); print('it broke'); sys.exit(3)")
check("run: a command that fails says so, with its exit code", rc == 3 and "It ended with an error (exit code 3)" in screen(term) and "it broke" in screen(term), screen(term))
check("run: ... and the step it failed in is not ticked off", "!!  One" in screen(term) and "ok  One" not in screen(term), screen(term))
check("run: ... and it says to press ENTER there too", "Press ENTER to continue." in screen(term), screen(term))
term, rc, out, _ = at_work([("something is left", b"\r")], "import sys; print('== One'); sys.exit(3)", partly={3: "Installed, something is left."})
check("run: an exit code that means 'done, with something left' is not called an error", rc == 3 and "error" not in screen(term) and "ok  One" in screen(term), screen(term))

term, rc, out, _ = at_work([("sleeping", b"\x03"), ("Stop the install?", ["s"]), ("Stopped (exit code", b"\r")],
                           "import time; print('== Waiting'); print('sleeping', flush=True); time.sleep(60)")
check("run: ctrl-c asks, then stops the command as a key press in its terminal would", rc != 0 and "Stop it" in screen(term, 1), (rc, screen(term, 1)))
check("run: ... which is called stopped, not an error", "error" not in screen(term) and "--  Waiting" in screen(term), screen(term))

term, rc, out, _ = at_work([("sleeping", b"\x03"), ("Stop the install?", ["enter"]), ("woke up", b""), ("Finished.", b"\r")],
                           "import time; print('sleeping', flush=True); time.sleep(1.5); print('woke up')")
check("run: ... and goes on when the answer is no", rc == 0 and "woke up" in out.text(), (rc, out.text()))

term, rc, out, took = at_work([("Finished.", b"\r")],
                              "import subprocess, sys; subprocess.Popen(['sleep', '30']); print('started one that stays')")
check("run: something the command left running does not keep the screen waiting", rc == 0 and took < 10, took)

term, rc, out, _ = at_work([("Finished.", b"\r")], "import os; print(os.environ.get('TERM'), os.isatty(0), os.isatty(1), os.ttyname(0) == os.ttyname(1))")
check("run: the command has a terminal of its own, a plain one", out.text() == ["dumb True True True"], out.text())

long = "for i in range(200): print('line %d' % i)"
term, rc, out, _ = at_work([("line 199", b"\x1b[5~"), ("more", b"\x1b[6~"), ("Finished.", b"\r")], long)
check("run: PgUp scrolls the output back and says how far", rc == 0 and "line 199" not in screen(term, 1) and "more" in screen(term, 1), screen(term, 1))


# ------------------------------------------------------------------ the real terminal (Linux) --
def in_terminal(code, keys, cols=100, rows=30, env=None):
    """Runs code in a real pty; keys is a list of (text to wait for, bytes to type). -> (exit code, all it wrote)."""
    pid, fd = pty.fork()
    if not pid:
        os.environ.update(env or {"TERM": "xterm-256color", "LANG": "C.UTF-8"})
        os.execv(PY, [PY, "-B", "-c", code])
    import fcntl
    import struct
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    text, keys, until = "", list(keys), time.time() + 30
    while time.time() < until:
        if select.select([fd], [], [], 0.2)[0]:
            try:
                got = os.read(fd, 65536)
            except OSError:
                break
            if not got:
                break
            text += got.decode("utf-8", "replace")
        if keys and keys[0][0] in text:
            os.write(fd, keys.pop(0)[1])
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), text


HEAD = "import sys, time; sys.path.insert(0, %r); import console_ui as ui\ntime.sleep(0.3)\n" % VISION
rc, text = in_terminal(HEAD + "t = ui.Terminal()\nc = ui.Console(t, 'Title')\nwith c:\n    got = c.menu('Pick one', [], [('a', 'Alpha', ''), ('b', 'Beta', '')])\n"
                              "import termios\nprint('GOT', got, bool(termios.tcgetattr(0)[3] & termios.ECHO))", [("Pick one", b"\x1b[B\r")])
check("terminal: real keys work, on the alternate screen, and the terminal is given back with its echo",
      rc == 0 and "GOT b True" in text and "\x1b[?1049h" in text and "\x1b[?1049l" in text and text.index("\x1b[?1049l") < text.index("GOT b"), text[-300:])
rc, text = in_terminal(HEAD + "t = ui.Terminal()\nc = ui.Console(t, 'Title')\ntry:\n    with c:\n        raise RuntimeError('broke')\nexcept RuntimeError:\n    pass\n"
                              "import termios\nprint('ECHO', bool(termios.tcgetattr(0)[3] & termios.ECHO))", [])
check("terminal: ... also after an error inside a screen", rc == 0 and "ECHO True" in text and text.rindex("\x1b[?1049l") < text.index("ECHO True"), text[-200:])
rc, text = in_terminal(HEAD + "try:\n    ui.Terminal()\n    print('DREW')\nexcept ui.NoConsole as e:\n    print('NO:', e)", [], cols=60, rows=15)
check("terminal: a window too small for it is no console", "NO: the window is 60 x 15" in text, text)
rc, text = in_terminal(HEAD + "try:\n    ui.Terminal()\n    print('DREW')\nexcept ui.NoConsole as e:\n    print('NO:', e)", [], env={"TERM": "dumb"})
check("terminal: neither is one that cannot place text", "NO: this terminal cannot place text (TERM=dumb)" in text, text)
rc, text = in_terminal(HEAD + "t = ui.Terminal()\nc = ui.Console(t, 'Title')\nwith c:\n    got = c.page('Read this', ['text'], [('ok', 'OK')])\nprint('GOT', got)",
                       [("Read this", b"\x03"), ("Leave the installer?", b"l")])
check("terminal: ctrl-c is a key that asks, not the end of the program", rc == 0 and "GOT <quit>" in text, text[-200:])

print("ALL PASS" if not FAILED else "%d FAILED: %s" % (len(FAILED), "; ".join(FAILED)))
sys.exit(bool(FAILED))
