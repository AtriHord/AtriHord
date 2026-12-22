"""BPM of every song of the music page, measured in the background, so a search can say "BPM 120-130" - for a party, or for Beat Saber.

The beat tracking is beat_tempo.py's, the code beatsaber_gen.py fits its
level grids with. It runs in a child process of the server (`python
music_tempo.py serve`, one line in per file, one JSON line out): librosa and
numba stay out of the server's memory, import once per child instead of once
per song, and a crash or a stuck file costs one child, not the server. Niced.

What is stored per file version (device, inode, size, mtime - a song's hard
links in playlists are measured once, like music_loudness.LoudnessCache):
[bpm, confidence 0..1, tempo changes 0/1, lowest bpm, highest bpm]. A file
with no steady beat (ambient, speech) and a failed run store [None]: they
are not tried again until the file changes or TEMPO_VERSION is raised.
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import threading

import music_loudness

TEMPO_VERSION = 1            # part of every key: a change to the analysis re-measures everything
ANALYSE_SECONDS = 300        # the first five minutes: a two-hour mix is not analysed whole
MEASURE_TIMEOUT_S = 240      # per file, then its child is killed


def available():
    """True when this Python can run the analysis (librosa installed)."""
    import importlib.util
    return importlib.util.find_spec("librosa") is not None and importlib.util.find_spec("numpy") is not None


class TempoCache(music_loudness.LoudnessCache):
    """The analysis results by file version, persisted (same file format and
    thread safety as the loudness cache; only the key differs)."""

    @staticmethod
    def key(st):
        return "t%d:%d:%d:%d:%d" % (TEMPO_VERSION, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def row_of(result):
    """The stored form of beat_tempo.tempo_of()'s answer."""
    if not result:
        return [None]
    return [round(float(result["bpm"]), 1), round(float(result["conf"]), 2), 1 if result["changes"] else 0,
            round(float(result["lo"]), 1), round(float(result["hi"]), 1)]


class _Child:
    def __init__(self, python):
        cmd = [python, "-u", os.path.abspath(__file__), "serve"]
        if shutil.which("nice"):
            cmd = ["nice", "-n", "15"] + cmd
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, bufsize=1,
                                     cwd=os.path.dirname(os.path.abspath(__file__)))

    def ask(self, path):
        """The answer for one file (a dict or None), or raises on a dead child / timeout."""
        timer = threading.Timer(MEASURE_TIMEOUT_S, self.kill)
        timer.start()
        try:
            self.proc.stdin.write(json.dumps({"path": path}) + "\n")
            line = self.proc.stdout.readline()
        finally:
            timer.cancel()
        if not line:
            raise RuntimeError("tempo child ended")
        reply = json.loads(line)
        if reply.get("error"):
            raise RuntimeError(reply["error"])
        return reply.get("tempo")

    def kill(self):
        try:
            self.proc.kill()
        except OSError:
            pass


class Pool:
    """`workers` children, each analysing one file at a time; measure() is
    what music_loudness.Measurer calls from its own worker threads."""

    def __init__(self, workers=1, python=None):
        self.python = python or sys.executable
        self.free = queue.Queue()
        for _ in range(workers):
            self.free.put(None)             # None: no child yet, started on first use

    def measure(self, path):
        child = self.free.get()
        try:
            if child is None or child.proc.poll() is not None:
                child = _Child(self.python)
            return row_of(child.ask(path))
        except (OSError, ValueError, RuntimeError):
            if child is not None:
                child.kill()
            child = None
            return [None]
        finally:
            self.free.put(child)


def make_measurer(cache, workers=1, on_batch=None, python=None):
    pool = Pool(workers, python)
    return music_loudness.Measurer(cache, workers=workers, batch=100, on_batch=on_batch,
                                   measure_fn=pool.measure)


def plan(measured):
    """{root: {path: [bpm, conf, changes, lo, hi]}} for {(root, path): row},
    leaving out files with no tempo."""
    out = {}
    for (root, path), row in measured.items():
        if row and row[0] is not None:
            out.setdefault(root, {})[path] = row
    return out


def _serve():
    import beat_tempo
    for line in sys.stdin:
        try:
            path = json.loads(line)["path"]
            tempo = beat_tempo.tempo_of(path, max_seconds=ANALYSE_SECONDS)
            print(json.dumps({"tempo": tempo}), flush=True)
        except Exception as exc:
            print(json.dumps({"error": str(exc)[:200]}), flush=True)


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "serve":
        _serve()
    elif len(sys.argv) >= 3 and sys.argv[1] == "one":
        import beat_tempo
        print(json.dumps(beat_tempo.tempo_of(sys.argv[2], max_seconds=ANALYSE_SECONDS)))
    else:
        sys.exit("usage: music_tempo.py serve | one <file>")
