#!/usr/bin/env python3
"""Browser check of watch together in the AtriHord main view: a host and a signed-in member on the real
media.html (stubbed library, real rooms - party_media_preview_server.py), in headless Chrome.

    python tests/ui/party_media_ui_check.py [--chrome PATH] [--server-python PATH]

The server needs Flask (--server-python names an interpreter that has it); ffmpeg and ffprobe on PATH.
Output follows the server harnesses: PASS/FAIL lines and ALL PASS."""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
from stereo3d_ui_check import find_chrome  # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome")
    ap.add_argument("--server-python", default=sys.executable)
    ap.add_argument("--timeout", type=int, default=200)
    args = ap.parse_args()
    chrome = find_chrome(args.chrome)
    if not chrome:
        print("FAIL no Chrome/Chromium found (pass --chrome PATH)")
        return 1
    state = tempfile.mkdtemp(prefix="party_media_")
    port = free_port()
    log = open(os.path.join(state, "server.log"), "w", encoding="utf-8")
    server = subprocess.Popen([args.server_python, "-B", os.path.join(HERE, "party_media_preview_server.py"),
                               str(port), state], stdout=log, stderr=subprocess.STDOUT)
    browser = None
    results, finished = [], False
    try:
        deadline = time.time() + 90                      # the first start makes the fixtures
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), 1).close()
                break
            except OSError:
                if server.poll() is not None or time.time() > deadline:
                    log.flush()
                    print("FAIL the preview server did not start:\n" + open(log.name, encoding="utf-8").read()[-2000:])
                    return 1
                time.sleep(0.3)
        browser = subprocess.Popen(
            [chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
             "--window-size=1300,900", "--autoplay-policy=no-user-gesture-required", "--mute-audio",
             "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
             f"--user-data-dir={os.path.join(state, 'chrome')}",
             f"http://localhost:{port}/tests/ui/party_media_check.html"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        path = os.path.join(state, "results.jsonl")
        deadline = time.time() + args.timeout
        while time.time() < deadline and not finished:
            time.sleep(0.5)
            if os.path.exists(path):
                with open(path, encoding="utf-8") as fh:
                    results = [json.loads(line) for line in fh if line.endswith("\n")]
                finished = any(r.get("done") for r in results)
    finally:
        for proc in (browser, server):
            if proc:
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
        log.close()
        shutil.rmtree(state, ignore_errors=True)
    passed = failed = 0
    for r in results:
        if "name" not in r:
            continue
        if r["ok"]:
            passed += 1
            print("PASS", r["name"])
        else:
            failed += 1
            print("FAIL", r["name"], "-", r["detail"][:600])
    if not finished:
        failed += 1
        print("FAIL the check did not finish within %d s" % args.timeout)
    print("%d pass, %d fail" % (passed, failed))
    if not failed:
        print("ALL PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
