#!/usr/bin/env python3
"""A full-screen console for the two installers: install.sh (install_wizard.py) and vision/install.sh
(vision/worker_wizard.py). Standard library only, Python 3.8 or newer, for the terminals people install from: an
SSH client, a terminal window, tmux, the Linux console.

It lives in vision/ because that folder is copied to the GPU machine by itself; the server's installer reads it
from here.

  Terminal   raw keys in, ANSI out, the alternate screen; Scripted is its stand-in for the checks
  Canvas     styled cells; only the rows that changed are written again
  Console    the screens: page(), menu(), checklist(), ask_text(), confirm(), run(), and walk() to go through them
  Output     what a command wrote, as lines

run() shows a command at work. The command gets a terminal of its own (a pty), so whatever it asks - sudo for the
password, a yes or no - shows in the pane and is answered there: the keys go to the command, and nothing that is
typed is kept here.

Nothing in this file decides or installs anything. The screens collect answers; the installers do the work with
them, exactly as they do without this.
"""
import codecs
import contextlib
import locale
import os
import re
import select
import signal
import subprocess
import sys
import textwrap
import time
import unicodedata

try:
    import fcntl
    import pty
    import struct
    import termios
except ImportError:                         # Windows: the checks still draw, on Scripted
    termios = None

BACK, QUIT, NEXT, SKIP = "<back>", "<quit>", "<next>", "<skip>"
MIN_COLS, MIN_ROWS = 72, 20
NO_CONSOLE = 98                             # exit code of a wizard that could not draw: go on with plain questions


class NoConsole(Exception):
    """There is no terminal here that this can draw on."""


# ------------------------------------------------------------------ keys --

KEYS = {b"\x1b[A": "up", b"\x1b[B": "down", b"\x1b[C": "right", b"\x1b[D": "left",
        b"\x1bOA": "up", b"\x1bOB": "down", b"\x1bOC": "right", b"\x1bOD": "left",
        b"\x1b[H": "home", b"\x1b[F": "end", b"\x1bOH": "home", b"\x1bOF": "end",
        b"\x1b[1~": "home", b"\x1b[7~": "home", b"\x1b[4~": "end", b"\x1b[8~": "end",
        b"\x1b[5~": "pgup", b"\x1b[6~": "pgdn", b"\x1b[3~": "delete", b"\x1b[Z": "backtab"}
PLAIN_KEYS = {b"\r": "enter", b"\n": "enter", b"\t": "tab", b"\x7f": "backspace", b"\x08": "backspace",
              b" ": "space", b"\x03": "ctrl-c", b"\x0c": "ctrl-l", b"\x15": "ctrl-u"}
ESCAPE = re.compile(rb"\x1b(\[[0-9;?]*[ -/]*[@-~]|O[@-~])")


def parse_keys(data):
    """What the terminal sent -> key names. A printable character is its own name."""
    keys, i = [], 0
    while i < len(data):
        one = data[i:i + 1]
        if one == b"\x1b":
            m = ESCAPE.match(data, i)
            if m:
                keys.append(KEYS.get(m.group(0), ""))       # a key this does not know is no key
                i = m.end()
            else:
                keys.append("esc")
                i += 1
        elif one in PLAIN_KEYS:
            keys.append(PLAIN_KEYS[one])
            i += 1
        elif one < b" ":
            i += 1
        else:
            lead = data[i]
            size = 1 if lead < 0x80 else 2 if lead < 0xE0 else 3 if lead < 0xF0 else 4
            keys.append(data[i:i + size].decode("utf-8", "replace"))
            i += size
    return [k for k in keys if k]


# ------------------------------------------------------------------ the terminal --

class Terminal:
    """The real one. Raises NoConsole where a full screen cannot be drawn."""

    def __init__(self):
        if termios is None or not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise NoConsole("this is not a terminal")
        if os.environ.get("TERM", "") in ("", "dumb", "unknown"):
            raise NoConsole("this terminal cannot place text (TERM=%s)" % (os.environ.get("TERM") or "not set"))
        self.fd_in, self.fd_out = sys.stdin.fileno(), sys.stdout.fileno()
        cols, rows = self.size()
        if cols < MIN_COLS or rows < MIN_ROWS:
            raise NoConsole("the window is %d x %d, smaller than %d x %d" % (cols, rows, MIN_COLS, MIN_ROWS))
        self.utf8 = (locale.getpreferredencoding(False) or "").lower().replace("-", "") == "utf8"
        self.color = not os.environ.get("NO_COLOR")
        self.saved, self.resized, self.keys, self.handlers = None, False, [], {}

    def size(self):
        try:
            got = os.get_terminal_size(self.fd_out)
            return got.columns, got.lines
        except OSError:
            return 80, 24

    def enter(self):
        self.saved = termios.tcgetattr(self.fd_in)
        raw = termios.tcgetattr(self.fd_in)
        raw[0] &= ~(termios.IXON | termios.ICRNL | termios.INLCR | termios.IGNCR)
        raw[3] &= ~(termios.ICANON | termios.ECHO | termios.ISIG | termios.IEXTEN)     # Ctrl-C comes as a key
        raw[6][termios.VMIN], raw[6][termios.VTIME] = 1, 0
        termios.tcsetattr(self.fd_in, termios.TCSADRAIN, raw)
        self.handlers = {signal.SIGWINCH: signal.signal(signal.SIGWINCH, self._resized)}
        for sig in (signal.SIGTERM, signal.SIGHUP):         # leave() must run, or the shell is left without echo
            self.handlers[sig] = signal.signal(sig, self._ended)
        self.write("\x1b[?1049h\x1b[?25l\x1b[2J")

    def leave(self):
        if self.saved is None:
            return
        self.write("\x1b[0m\x1b[?25h\x1b[?1049l")
        termios.tcsetattr(self.fd_in, termios.TCSADRAIN, self.saved)
        self.saved = None
        for sig, old in self.handlers.items():
            signal.signal(sig, old if old is not None else signal.SIG_DFL)

    def _resized(self, *_):
        self.resized = True

    def _ended(self, sig, _frame):
        raise SystemExit(128 + sig)

    def write(self, text):
        data = text.encode("utf-8" if self.utf8 else "ascii", "replace")
        while data:
            data = data[os.write(self.fd_out, data):]

    def drawn(self, rows):
        pass

    def read_bytes(self, timeout=None):
        """What was typed, b"" when nothing was within timeout seconds (None waits)."""
        try:
            if not select.select([self.fd_in], [], [], timeout)[0]:
                return b""
            data = os.read(self.fd_in, 1024)
            if data == b"\x1b" and select.select([self.fd_in], [], [], 0.05)[0]:   # the rest of an arrow key
                data += os.read(self.fd_in, 1024)
        except InterruptedError:
            return b""
        except OSError:
            data = b""
        if not data:
            raise SystemExit(129)                   # the terminal is gone: nobody is left to ask
        return data

    def read_key(self, timeout=None):
        """The next key; "resize" when the window changed; None when timeout passed."""
        end = None if timeout is None else time.time() + timeout
        while True:
            if self.resized:
                self.resized = False
                return "resize"
            if self.keys:
                return self.keys.pop(0)
            left = 0.25 if end is None else min(0.25, end - time.time())
            if left <= 0:
                return None
            self.keys = parse_keys(self.read_bytes(left))


class Scripted:
    """The stand-in terminal of the checks. script is a list of (text, keys): once the screen shows the text, the
    keys are pressed - a list of key names for a screen, text (or bytes) that is typed to a command that runs. A
    screen that waits for a key nobody presses fails the check instead of hanging."""

    def __init__(self, script, cols=100, rows=30, utf8=True, color=True, patience=60):
        self.script, self.cols, self.rows, self.utf8, self.color = list(script), cols, rows, utf8, color
        self.keys, self.screen, self.seen, self.writes = [], [], [], []
        self.resized, self.entered, self.left = False, 0, 0
        self.until, self.pipe = time.time() + patience, None

    def size(self):
        return self.cols, self.rows

    def enter(self):
        self.entered += 1

    def leave(self):
        self.left += 1

    def write(self, text):
        self.writes = (self.writes + [text])[-200:]

    @property
    def fd_in(self):
        if self.pipe is None:
            self.pipe = os.pipe()
        return self.pipe[0]

    def stuck(self, why):
        want = " It waits for %r." % (self.script[0][0],) if self.script else ""
        raise AssertionError("%s.%s The screen:\n%s" % (why, want, "\n".join(self.screen)))

    def drawn(self, rows):
        self.screen = rows
        if time.time() > self.until:
            self.stuck("the screen took too long")
        if self.script and self.script[0][0] in "\n".join(rows):
            text, keys = self.script.pop(0)
            self.seen.append((text, list(rows)))
            if isinstance(keys, (bytes, str)):
                self.fd_in                          # makes the pipe
                os.write(self.pipe[1], keys if isinstance(keys, bytes) else keys.encode())
            else:
                self.keys += list(keys)

    def read_bytes(self, timeout=None):
        if not select.select([self.fd_in], [], [], 0.05 if timeout is None else timeout)[0]:
            return b""
        return os.read(self.fd_in, 1024)

    def read_key(self, timeout=None):
        if self.keys:
            return self.keys.pop(0)
        if timeout is None:
            self.stuck("a screen waits for a key that the script does not press")
        time.sleep(min(timeout, 0.01))
        return None


# ------------------------------------------------------------------ drawing --

STYLES = {"": "", "bold": "1", "dim": "2", "sel": "7", "head": "1", "title": "1;36", "ok": "32", "warn": "33",
          "bad": "1;31", "accent": "36", "bar": "7", "now": "1;7", "key": "1"}
NO_COLOR = {"title": "1", "ok": "", "warn": "1", "bad": "1", "accent": ""}
ASCII = {"─": "-", "↑": "^", "↓": "v", "←": "<", "→": ">", "…": ".", "·": "-", "│": "|", "┌": "+", "┐": "+", "└": "+", "┘": "+"}


def clean(text):
    """One line that takes as many cells as it has characters."""
    out = []
    for ch in str(text).replace("\t", "    "):
        kind = unicodedata.category(ch)
        if kind[0] == "C" or kind in ("Mn", "Me"):
            continue
        out.append("?" if unicodedata.east_asian_width(ch) in ("W", "F") else ch)
    return "".join(out)


LABEL = re.compile(r"\s+\S+(?: \S+)*? {2,}(?=\S)")       # "  Folder     /opt/x": what follows hangs under the value


def wrap(lines, width):
    """Lines (text, or (text, style)) folded to width, each as (text, style). An indented line stays indented,
    and one that begins with a label hangs under what follows the label."""
    out = []
    for line in lines:
        text, style = line if isinstance(line, tuple) else (line, "")
        text = clean(text).rstrip()
        label = LABEL.match(text)
        hang = len(label.group(0)) if label else len(text) - len(text.lstrip())
        folded = textwrap.wrap(text, max(8, width), subsequent_indent=" " * (hang if hang < width // 2 else 0),
                               break_long_words=True, break_on_hyphens=False, drop_whitespace=True) or [""]
        out += [(part, style) for part in folded]
    return out


class Canvas:
    def __init__(self, cols, rows):
        self.cols, self.rows = cols, rows
        self.cells = [[(" ", "")] * cols for _ in range(rows)]

    def put(self, x, y, text, style="", width=None):
        if not 0 <= y < self.rows:
            return
        text = clean(text)
        if width is not None:
            text = text[:max(0, width)].ljust(max(0, width))
        row = self.cells[y]
        for i, ch in enumerate(text):
            if 0 <= x + i < self.cols:
                row[x + i] = (ch, style)

    def text(self):
        return ["".join(ch for ch, _ in row).rstrip() for row in self.cells]


class Output:
    """What a command wrote, as lines: a carriage return writes over the line, colours and cursor codes are dropped.
    A line that begins with "== " is a step of the installer."""

    TOKEN = re.compile(r"\x1b\[([0-9;?]*)[ -/]*([@-~])|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[^\[\]]|[\x00-\x1f\x7f]|[^\x00-\x1f\x7f]+")
    HALF = re.compile(r"\x1b(\[[0-9;?]*[ -/]*|\][^\x07\x1b]*\x1b?)?$")

    def __init__(self, keep=5000):
        self.lines, self.col, self.steps, self.keep, self.dropped = [""], 0, [], keep, 0
        self.decoder, self.rest = codecs.getincrementaldecoder("utf-8")("replace"), ""

    def feed(self, data):
        text = self.rest + self.decoder.decode(data)
        half = self.HALF.search(text)
        self.rest = half.group(0) if half else ""
        if half:
            text = text[:half.start()]
        for m in self.TOKEN.finditer(text):
            tok = m.group(0)
            if tok == "\n":
                if self.lines[-1].startswith("== "):
                    self.steps.append(self.lines[-1][3:].strip())
                self.lines.append("")
                self.col = 0
                if len(self.lines) > self.keep:
                    self.dropped += len(self.lines) - self.keep
                    del self.lines[:len(self.lines) - self.keep]
            elif tok == "\r":
                self.col = 0
            elif tok == "\b":
                self.col = max(0, self.col - 1)
            elif tok == "\t":
                self._write(" " * (8 - self.col % 8))
            elif tok[0] == "\x1b":
                if m.group(2) == "K":                       # erase in line
                    line, how = self.lines[-1], m.group(1) or "0"
                    self.lines[-1] = line[:self.col] if how == "0" else "" if how == "2" else " " * self.col + line[self.col:]
            elif tok >= " " and tok != "\x7f":
                self._write(tok)

    def _write(self, text):
        line = self.lines[-1].ljust(self.col)
        self.lines[-1] = line[:self.col] + text + line[self.col + len(text):]
        self.col += len(text)

    def text(self):
        """The lines, without the empty one a finished output ends in."""
        return [line.rstrip() for line in (self.lines[:-1] if not self.lines[-1] else self.lines)]

    def last_part(self):
        """From the last step on: what the installer said at its end."""
        lines = self.text()
        starts = [i for i, line in enumerate(lines) if line.startswith("== ")]
        return lines[starts[-1]:] if starts else lines[-30:]


# ------------------------------------------------------------------ the screens --

class Console:
    """The screens. Use it as `with Console(term, "title") as ui:`; the terminal is given back at the end, also
    after an error."""

    def __init__(self, term, title):
        self.term, self.title = term, title
        self.trail, self.at = [], 0                 # the stages along the top, and the one that is on
        self.shown = None
        self.spin = 0

    def __enter__(self):
        self.term.enter()
        self.shown = None
        return self

    def __exit__(self, *exc):
        self.term.leave()

    @contextlib.contextmanager
    def suspended(self):
        """The plain terminal for a moment, for something that talks line by line."""
        self.term.leave()
        try:
            yield
        finally:
            self.term.enter()
            self.shown = None

    # -- drawing

    def glyphs(self, text):
        return text if self.term.utf8 else "".join(ASCII.get(ch, ch if ord(ch) < 128 else "?") for ch in text)

    def code(self, style):
        if not self.term.color and style in NO_COLOR:
            return NO_COLOR[style]
        return STYLES.get(style, "")

    def flush(self, canvas):
        rows = []
        for row in canvas.cells:
            parts, last = [], None
            for ch, style in row:
                if style != last:
                    code = self.code(style)
                    parts.append("\x1b[0;%sm" % code if code else "\x1b[0m")
                    last = style
                parts.append(ch)
            rows.append("".join(parts) + "\x1b[0m")
        whole = self.shown is None or len(self.shown) != len(rows)
        out = ["\x1b[?25l\x1b[2J"] if whole else []
        for y, row in enumerate(rows):
            if whole or self.shown[y] != row:
                out.append("\x1b[%d;1H%s" % (y + 1, row))
        if out:
            self.term.write(self.glyphs("".join(out)))
        self.shown = rows
        self.term.drawn(canvas.text())

    def frame(self, heading, keys):
        """The title, the stages, the heading and the keys. -> (canvas, x, y, width, height) of what is left."""
        cols, rows = self.term.size()
        c = Canvas(cols, rows)
        c.put(0, 0, "", "bar", cols)
        c.put(1, 0, self.title, "bar")
        if self.trail:
            c.put(max(len(self.title) + 3, cols - 16), 0, ("Step %d of %d" % (self.at + 1, len(self.trail))).rjust(15), "bar")
            x = 2
            if sum(len(n) + 3 for n in self.trail) + 2 <= cols:
                for i, name in enumerate(self.trail):
                    c.put(x, 1, name, "now" if i == self.at else "ok" if i < self.at else "dim")
                    x += len(name)
                    if i + 1 < len(self.trail):
                        c.put(x, 1, " · ", "dim")
                        x += 3
            else:
                c.put(x, 1, self.trail[self.at], "now")
        c.put(0, 2, "─" * cols, "dim")
        c.put(2, 4, heading, "head", cols - 4)
        c.put(0, rows - 2, "─" * cols, "dim")
        x = 1
        for key, what in keys:
            if x + len(key) + len(what) + 2 > cols:
                break
            c.put(x, rows - 1, key, "key")
            c.put(x + len(key) + 1, rows - 1, what, "dim")
            x += len(key) + len(what) + 4
        width = min(cols - 4, 104)
        return c, 2, 6, width, rows - 9

    def key(self, timeout=None):
        key = self.term.read_key(timeout)
        if key in ("resize", "ctrl-l"):
            self.shown = None
            return "resize"
        return key

    def leaving(self, changed):
        """q or Ctrl-C: asks, and says what state things are in."""
        return self.confirm(["Leave the installer?", "", changed], yes="Leave", no="Stay")

    # -- screens

    def confirm(self, lines, yes="Yes", no="No", default=False):
        on = default
        while True:
            c, x, y, w, h = self.frame("", [("←→", "choose"), ("enter", "confirm")])
            body = wrap(lines, min(w, 76) - 4)
            box_w = min(w, 76)
            bx, by = x + max(0, (w - box_w) // 2), y + max(0, (h - len(body) - 4) // 2)
            for i in range(len(body) + 4):
                c.put(bx, by + i, "", "sel" if i == 0 else "", box_w)
            c.put(bx, by, " Please confirm", "sel", box_w)
            for i, (text, style) in enumerate(body):
                c.put(bx + 2, by + 2 + i, text, style or ("bold" if i == 0 else ""))
            bx2 = bx + 2
            for label, mine in ((yes, True), (no, False)):
                c.put(bx2, by + len(body) + 3, "[ %s ]" % label, "sel" if on == mine else "")
                bx2 += len(label) + 6
            self.flush(c)
            key = self.key()
            if key in ("left", "right", "tab", "backtab", "up", "down"):
                on = not on
            elif key == "enter":
                return on
            elif key in ("esc", "ctrl-c"):
                return False
            elif key and key.lower() == yes[:1].lower():
                return True
            elif key and key.lower() == no[:1].lower():
                return False

    def page(self, heading, lines, buttons, back=True, changed="Nothing was changed.", default=0):
        """Text to read, scrolled with the arrows, and buttons [(key, label)]. -> the button's key, BACK or QUIT."""
        top, on = 0, default
        while True:
            keys = [("↑↓", "scroll"), ("←→", "choose"), ("enter", "confirm")] + ([("esc", "back")] if back else []) + [("q", "quit")]
            c, x, y, w, h = self.frame(heading, keys)
            body = wrap(lines, w)
            view = max(1, h - 2)
            top = max(0, min(top, len(body) - view))
            for i, (text, style) in enumerate(body[top:top + view]):
                c.put(x, y + i, text, style)
            if len(body) > view:
                more = "↑ %d  ↓ %d" % (top, max(0, len(body) - view - top))
                c.put(x + w - len(more), y + h - 1, more, "dim")
            bx = x
            for i, (_, label) in enumerate(buttons):
                c.put(bx, y + h - 1, "[ %s ]" % label, "sel" if i == on else "")
                bx += len(label) + 6
            self.flush(c)
            key = self.key()
            if key == "up":
                top -= 1
            elif key == "down":
                top += 1
            elif key == "pgup":
                top -= view - 1
            elif key in ("pgdn", "space"):
                top += view - 1
            elif key == "home":
                top = 0
            elif key == "end":
                top = len(body)
            elif key in ("right", "tab"):
                on = (on + 1) % len(buttons)
            elif key in ("left", "backtab"):
                on = (on - 1) % len(buttons)
            elif key == "enter":
                return buttons[on][0]
            elif key == "esc" and back:
                return BACK
            elif key in ("q", "ctrl-c") and self.leaving(changed):
                return QUIT

    def menu(self, heading, lines, options, default=None, back=True, changed="Nothing was changed."):
        """One of several: options are (key, label, hint). -> the key, BACK or QUIT."""
        on = max(0, [o[0] for o in options].index(default)) if default in [o[0] for o in options] else 0
        while True:
            keys = [("↑↓", "choose"), ("enter", "confirm")] + ([("esc", "back")] if back else []) + [("q", "quit")]
            c, x, y, w, h = self.frame(heading, keys)
            row = y
            for text, style in wrap(lines, w):
                c.put(x, row, text, style)
                row += 1
            row += 1 if lines else 0
            for i, (_, label, hint) in enumerate(options):
                c.put(x, row, "%s %s" % ("(*)" if i == on else "( )", label), "sel" if i == on else "", w if i == on else None)
                row += 1
                for text, _ in wrap([hint] if hint else [], w - 6):
                    c.put(x + 4, row, text, "dim")
                    row += 1
                row += 1
            self.flush(c)
            key = self.key()
            if key in ("up", "backtab"):
                on = (on - 1) % len(options)
            elif key in ("down", "tab"):
                on = (on + 1) % len(options)
            elif key == "enter":
                return options[on][0]
            elif key == "esc" and back:
                return BACK
            elif key in ("q", "ctrl-c") and self.leaving(changed):
                return QUIT

    def checklist(self, heading, lines, items, changed_item=None, back=True, changed="Nothing was changed."):
        """Several of many. items are dicts: id, label, note (short, at the right), detail (lines), on, locked (why
        it cannot be changed, or nothing). changed_item(items, i) runs after a tick and may tick others; what it
        returns is shown as a note. -> the ids that are on, BACK or QUIT."""
        at, top, said = 0, 0, ""
        while True:
            keys = [("↑↓", "move"), ("space", "tick"), ("enter", "continue")] + ([("esc", "back")] if back else []) + [("q", "quit")]
            c, x, y, w, h = self.frame(heading, keys)
            row = y
            for text, style in wrap(lines, w):
                c.put(x, row, text, style)
                row += 1
            row += 1 if lines else 0
            detail_h = max(4, min(8, h // 3))
            view = max(1, y + h - row - detail_h - 1)
            top = max(0, min(top, len(items) - view, at))
            if at >= top + view:
                top = at - view + 1
            notes = max([len(clean(it.get("note") or "")) for it in items] + [0])
            for i, it in enumerate(items[top:top + view], top):
                mark = "[-]" if it.get("locked") and not it["on"] else "[x]" if it["on"] else "[ ]"
                style = "sel" if i == at else "dim" if it.get("locked") else ""
                c.put(x, row, "%s %s" % (mark, it["label"]), style, w)
                if it.get("note"):
                    c.put(x + w - notes - 1, row, clean(it["note"]).rjust(notes), style or "dim")
                row += 1
            if len(items) > view:
                more = "↑ %d  ↓ %d" % (top, max(0, len(items) - view - top))
                c.put(x + w - len(more), row, more, "dim")
            row = y + h - detail_h
            c.put(x, row, ("─ %s " % items[at]["label"]).ljust(w, "─"), "dim")
            detail = list(items[at].get("detail") or [])
            if items[at].get("locked"):
                detail.insert(0, (items[at]["locked"], "warn"))
            if said:
                detail.insert(0, (said, "warn"))
            for i, (text, style) in enumerate(wrap(detail, w)[:detail_h - 1]):
                c.put(x, row + 1 + i, text, style)
            self.flush(c)
            key = self.key()
            if key == "up":
                at, said = (at - 1) % len(items), ""
            elif key == "down":
                at, said = (at + 1) % len(items), ""
            elif key == "pgup":
                at, said = max(0, at - view), ""
            elif key == "pgdn":
                at, said = min(len(items) - 1, at + view), ""
            elif key == "home":
                at, said = 0, ""
            elif key == "end":
                at, said = len(items) - 1, ""
            elif key == "space":
                if items[at].get("locked"):
                    said = ""
                else:
                    items[at]["on"] = not items[at]["on"]
                    said = (changed_item(items, at) if changed_item else "") or ""
            elif key == "enter":
                return [it["id"] for it in items if it["on"]]
            elif key == "esc" and back:
                return BACK
            elif key in ("q", "ctrl-c") and self.leaving(changed):
                return QUIT

    def ask_text(self, heading, lines, label, default="", check=None, back=True, changed="Nothing was changed."):
        """One line of text. check(text) says what is wrong with it, or nothing. -> the text, BACK or QUIT."""
        value, wrong = default, ""
        while True:
            keys = [("enter", "continue"), ("ctrl-u", "clear")] + ([("esc", "back")] if back else []) + [("ctrl-c", "quit")]
            c, x, y, w, h = self.frame(heading, keys)
            row = y
            for text, style in wrap(lines, w):
                c.put(x, row, text, style)
                row += 1
            row += 1 if lines else 0
            c.put(x, row, label, "bold")
            room = w - 4
            c.put(x, row + 1, "> " + value[-room:], "accent")
            c.put(x + 2 + len(clean(value[-room:])), row + 1, " ", "sel")
            for i, (text, _) in enumerate(wrap([wrong] if wrong else [], w)):
                c.put(x, row + 3 + i, text, "bad")
            self.flush(c)
            key = self.key()
            if key == "enter":
                wrong = (check(value.strip()) if check else "") or ""
                if not wrong:
                    return value.strip()
            elif key == "backspace":
                value, wrong = value[:-1], ""
            elif key == "ctrl-u":
                value, wrong = "", ""
            elif key == "space":
                value += " "
            elif key == "esc" and back:
                return BACK
            elif key == "ctrl-c" and self.leaving(changed):
                return QUIT
            elif key and len(key) == 1 and len(value) < 300:
                value, wrong = value + key, ""

    def busy(self, heading, text):
        """A screen to look at while something short is worked out."""
        c, x, y, w, h = self.frame(heading, [])
        for i, (line, style) in enumerate(wrap([text], w)):
            c.put(x, y + i, line, style or "dim")
        self.flush(c)

    def walk(self, steps, state):
        """Goes through screens: each is step(state) -> NEXT, BACK, QUIT, or SKIP when it has nothing to ask.
        -> False when the person left."""
        i, way = 0, 1
        while i < len(steps):
            got = steps[i](state)
            if got == QUIT:
                return False
            if got == BACK:
                way = -1
            elif got == NEXT:
                way = 1
            i += way
            if i < 0:                               # back from the first screen there is: it stays
                i, way = 0, 1
        return True

    # -- a command at work

    def run(self, heading, argv, cwd=None, env=None, note="", done="Finished.", partly=None):
        """Runs argv in a pane, with a terminal of its own, until it ends and the person has pressed enter.
        -> (exit code, Output). Keys go to the command; PgUp and PgDn scroll; Ctrl-C asks whether to stop it.
        partly: {exit code: what to say} for codes that mean done, with something left over."""
        if termios is None:
            raise NoConsole("this needs Linux")
        out, scroll, started = Output(), 0, time.time()
        master, slave = pty.openpty()
        child_env = dict(os.environ if env is None else env)
        child_env.update(TERM="dumb", NO_COLOR="1", PYTHONUNBUFFERED="1")

        def size_pane():
            cols, rows = self.term.size()
            try:
                fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", max(5, rows - 18), max(20, min(cols - 4, 104) - 4), 0, 0))
            except OSError:
                pass

        size_pane()
        proc = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, cwd=cwd, env=child_env,
                                start_new_session=True, preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
        os.close(slave)
        code, ended, stopping, last_draw = None, None, 0, 0

        def hang_up():
            nonlocal master
            if master is not None:
                os.close(master)                    # the command's terminal is gone: the kernel hangs it up
                master = None

        try:
            while True:
                fds = [self.term.fd_in] + ([master] if master is not None else [])
                try:
                    ready = select.select(fds, [], [], 0.2)[0]
                except InterruptedError:
                    ready = []
                if master is not None and master in ready:
                    try:
                        data = os.read(master, 65536)
                    except OSError:
                        data = b""
                    if data:
                        out.feed(data)
                    else:
                        hang_up()
                if code is None and proc.poll() is not None:
                    ended = ended or time.time()
                    # what it left in the pipe is read first; something it started may hold the terminal open for ever
                    if master is None or (master not in ready and time.time() - ended > 0.3):
                        code = proc.returncode
                        hang_up()
                if stopping and code is None and time.time() - stopping > 8:
                    hang_up()
                    try:
                        proc.wait(5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                if self.term.fd_in in ready:
                    data = self.term.read_bytes(0)
                    keys = parse_keys(data)
                    if keys == ["pgup"]:
                        scroll += 5
                    elif keys == ["pgdn"]:
                        scroll = max(0, scroll - 5)
                    elif keys == ["ctrl-l"]:
                        self.shown = None
                    elif code is not None:
                        if "enter" in keys:
                            return code, out
                        scroll = max(0, scroll + sum({"up": 1, "down": -1, "home": 10**6, "end": -10**6}.get(k, 0) for k in keys))
                    elif "ctrl-c" in keys:
                        if stopping:
                            stopping = time.time() - 9          # asked twice: do not wait for it any longer
                        elif self.confirm(["Stop the install?", "", "What is done so far stays. Running the installer again goes on from there."],
                                          yes="Stop it", no="Go on"):
                            stopping = time.time()
                            if master is not None:
                                os.write(master, b"\x03")
                        self.shown = None
                    elif master is not None and data:
                        os.write(master, data)
                if self.term.resized:
                    self.term.resized, self.shown = False, None
                    size_pane()
                if ready or time.time() - last_draw > 0.2:
                    last_draw = time.time()
                    self.spin += 1
                    scroll = self._draw_run(heading, out, code, scroll, started if code is None else None, note, done,
                                            stopping, self._wants_secret(master) if code is None else False, partly or {})
        finally:
            hang_up()
            if proc.poll() is None:
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()

    @staticmethod
    def _wants_secret(master):
        """Is the command reading a line without showing it, as sudo does for a password?"""
        if master is None:
            return False
        try:
            flags = termios.tcgetattr(master)[3]
        except (OSError, termios.error):
            return False
        return bool(flags & termios.ICANON) and not flags & termios.ECHO

    def _draw_run(self, heading, out, code, scroll, started, note, done, stopping, secret, partly):
        if code is None and secret:
            keys = [("type", "your password, then enter: it goes to sudo and is not kept here")]
        elif code is None:
            keys = [("keys", "go to the installer"), ("PgUp PgDn", "scroll"), ("ctrl-c", "stop")]
        else:
            keys = [("enter", "continue"), ("↑↓ PgUp PgDn", "scroll")]
        c, x, y, w, h = self.frame(heading, keys)
        row = y
        if note:
            for text, style in wrap([note], w):
                c.put(x, row, text, style or "dim")
                row += 1
            row += 1
        steps = out.steps[-4:]
        if len(out.steps) > len(steps):
            c.put(x, row, "… %d steps before this" % (len(out.steps) - len(steps)), "dim")
            row += 1
        for i, name in enumerate(steps):
            last = i == len(steps) - 1
            if last and code is None:
                c.put(x, row, " %s  " % "|/-\\"[self.spin % 4], "accent")
                c.put(x + 4, row, name, "bold", w - 4)
            elif last and code != 0 and code not in partly:
                c.put(x, row, "--  " if stopping else "!!  ", "warn" if stopping else "bad")     # where it ended
                c.put(x + 4, row, name, "bold", w - 4)
            else:
                c.put(x, row, "ok  ", "ok")
                c.put(x + 4, row, name, "", w - 4)
            row += 1
        if code is None:
            status, style = ("Stopping…" if stopping else "Working…"), ("warn" if stopping else "dim")
            if started is not None:
                spent = int(time.time() - started)
                status += "  %d:%02d" % (spent // 60, spent % 60)
        elif code == 0:
            status, style = done, "ok"
        elif code in partly:
            status, style = partly[code], "warn"
        elif stopping:
            status, style = "Stopped (exit code %d). What was done so far stays." % code, "warn"
        else:
            status, style = "It ended with an error (exit code %d). The lines below say why." % code, "bad"
        c.put(x, row, status, style, w)
        if code is not None:                        # it is over, however it ended: say how to go on
            row += 1
            c.put(x, row, "Press ENTER to continue.", "bold", w)
        row += 2
        # what the command writes, in a box of its own
        top, bottom, inner = row, y + h - 1, max(1, w - 4)
        if bottom - top < 3:
            bottom = y + h                          # a window too low for it: the box stays open at the bottom
        c.put(x, top, "┌" + "─" * (w - 2) + "┐", "dim")
        for r in range(top + 1, min(bottom, y + h)):
            c.put(x, r, "│", "dim")
            c.put(x + w - 1, r, "│", "dim")
        if bottom < y + h:
            c.put(x, bottom, "└" + "─" * (w - 2) + "┘", "dim")
        row += 1
        view = max(1, bottom - row)
        lines, need, tail = out.lines if out.lines[-1] or code is None else out.lines[:-1], view + scroll, []
        for line in reversed(lines):                # only as much of the end as the pane shows
            tail[:0] = [text for text, _ in wrap([line], inner)]
            if len(tail) >= need:
                break
        while len(tail) > 1 and not tail[0].strip() and len(tail) <= view:
            tail.pop(0)                             # no empty line at the top of the box while all of it fits
        scroll = max(0, min(scroll, len(tail) - view))
        shown = tail[max(0, len(tail) - view - scroll):len(tail) - scroll if scroll else None]
        for i, text in enumerate(shown):
            c.put(x + 2, row + i, text)
        if code is None and not scroll and shown:
            c.put(x + 2 + min(inner - 1, len(shown[-1])), row + len(shown) - 1, " ", "sel")      # where typing goes
        if scroll:
            c.put(x + w - 18, top, " ↓ %d more " % scroll, "warn")
        self.flush(c)
        return scroll
