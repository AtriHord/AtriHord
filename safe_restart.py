#!/usr/bin/env python3
"""Restart the media server safely, from the host it runs on (no API key).

    python3 safe_restart.py [--timeout 1200] [--force] [--reason TEXT] [--by NAME]
    python3 safe_restart.py --status
    python3 safe_restart.py --cancel

Writes restart_request.json next to server.py and sends the service's MainPID
SIGUSR1. The server stops starting downloads, upscales and 3D jobs, waits for
what runs to finish (at most --timeout seconds; --force: not at all - running
downloads are then requeued and resume after the restart), and exits; systemd
(Restart=always) starts it again. This script prints what it is waiting on,
then waits for the new process to answer and prints how the restart ended.
Exit code 0: the new process is up; 1: it did not come back in time; 2: usage.

Over HTTP instead (admin or API key): GET/POST/DELETE /api/admin/restart.
"""
import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def main_pid(unit):
    try:
        out = subprocess.run(["systemctl", "show", unit, "-p", "MainPID", "--value"],
                             capture_output=True, text=True, timeout=10).stdout.strip()
        return int(out or 0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def server_pid(base):
    """The running server.py of this folder, whatever its service is called (Linux /proc)."""
    try:
        pids = [int(p) for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return 0
    want = os.path.realpath(os.path.join(base, "server.py"))
    for pid in sorted(pids):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                args = [os.fsdecode(a) for a in fh.read().split(b"\0")]
            if "python" not in os.path.basename(args[0]):
                continue
            cwd = os.readlink(f"/proc/{pid}/cwd")
            if any(os.path.basename(a) == "server.py" and os.path.realpath(os.path.join(cwd, a)) == want for a in args[1:3]):
                return pid
        except (OSError, IndexError):
            continue
    return 0


def read_status(base):
    try:
        with open(os.path.join(base, "restart_status.json"), encoding="utf-8") as fh:
            return json.load(fh) or {}
    except (OSError, ValueError):
        return {}


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            return True
    except OSError:
        return False


def describe(st):
    lines = [f"state: {st.get('state', '?')} (pid {st.get('pid', '?')})"]
    if st.get("seconds_left") is not None:
        lines[0] += f", {st['seconds_left']:.0f}s left"
    for w in st.get("waiting_on") or []:
        lines.append(f"  waiting on {w['what']} ({w['count']}): " + "; ".join(w["items"][:3])
                     + (" ..." if w["count"] > 3 else ""))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--timeout", type=float, default=None, help="seconds to wait for running work (default 1200)")
    ap.add_argument("--force", action="store_true", help="do not wait: requeue running downloads and restart now")
    ap.add_argument("--reason", default="")
    ap.add_argument("--by", default=os.environ.get("USER") or "safe_restart")
    ap.add_argument("--status", action="store_true", help="print the status and exit")
    ap.add_argument("--cancel", action="store_true", help="call a pending restart off")
    ap.add_argument("--no-wait", action="store_true", help="ask, then return without following it")
    ap.add_argument("--unit", default="atrihord")
    ap.add_argument("--pid", type=int, default=0, help="the server's pid (default: the unit's MainPID)")
    ap.add_argument("--base-dir", default=HERE, help="the server's folder (default: this script's)")
    ap.add_argument("--port", type=int, default=int(os.environ.get("MEDIA_PORT", "8000")))
    ap.add_argument("--come-back-s", type=float, default=180, help="how long the new process may take to answer")
    a = ap.parse_args()

    if a.status:
        print(json.dumps(read_status(a.base_dir), indent=1))
        return 0
    pid = a.pid or main_pid(a.unit) or server_pid(a.base_dir)
    if pid <= 0:
        print(f"no running process for {a.unit} (pass --pid)", file=sys.stderr)
        return 2
    if a.cancel:
        os.kill(pid, signal.SIGUSR2)
        time.sleep(1)
        print(describe(read_status(a.base_dir)))
        return 0

    req = {"by": a.by, "reason": a.reason, "force": a.force}
    if a.timeout is not None:
        req["timeout_s"] = a.timeout
    path = os.path.join(a.base_dir, "restart_request.json")
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(req, fh)
    os.replace(path + ".tmp", path)
    os.kill(pid, signal.SIGUSR1)
    print(f"restart asked of pid {pid}" + (" (force)" if a.force else ""), flush=True)
    if a.no_wait:
        return 0

    # Draining: follow the status file until the old process is gone.
    last = None
    deadline = None
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        except PermissionError:
            pass
        st = read_status(a.base_dir)
        if st.get("pid") == pid:
            if st.get("state") == "idle" and st.get("request", {}).get("cancelled_at"):
                print("restart was called off")
                return 0
            text = describe(st) if st.get("state") != "idle" else last   # idle: not seen the signal yet
            if text != last:
                print(text, flush=True)
                last = text
            if st.get("seconds_left") is not None:
                deadline = time.time() + st["seconds_left"] + 60
        if deadline and time.time() > deadline:
            print("the old process did not exit after its deadline - look at the journal", file=sys.stderr)
            return 1
        time.sleep(2)

    # Back: a new pid in the status file (written once the server is ready) and the port answering.
    print(f"pid {pid} exited; waiting for the new process", flush=True)
    until = time.time() + a.come_back_s
    while time.time() < until:
        st = read_status(a.base_dir)
        if st.get("pid") not in (None, pid) and port_open(a.port):
            lr = st.get("last_restart") or {}
            cut = lr.get("cut_off") or []
            print(f"up again as pid {st['pid']}: {lr.get('outcome', '?')}"
                  + (f" (cut off: {', '.join(cut)} - requeued where possible)" if cut else ""))
            return 0
        time.sleep(2)
    print(f"no new process answered on port {a.port} within {a.come_back_s:.0f}s", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
