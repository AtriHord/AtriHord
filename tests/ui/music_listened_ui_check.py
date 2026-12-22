#!/usr/bin/env python3
"""Browser check of the music page's "Top songs" page (its listen-time
chart).

  python tests/ui/music_listened_ui_check.py [--chrome PATH]

Serves the real web_files/ with the fake API of music_search_harness.py: its
/api/music/listened answers different top songs per ?days= range, and
/api/music/history answers a few plays. History is the plays; a "Top" tab
leads to its own page #/top. Headless Chrome loads music.html#/history (a
single Top tab, no chart), music.html#/top, music.html#/top?days=7 and a
range that does not exist, and the DOM is read back and checked: the tab, the
chart and its total, the range switch (which range the page asked the store
for), the ranks, the times, a song that has left the library (still listed,
not playable), and that the plays stay on History. Nothing here touches a live
server; needs only Python and Chrome/Chromium - no node, no playwright.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import music_search_harness as H  # noqa: E402

passed = 0
failed = 0


def check(label, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("PASS", label, flush=True)
    else:
        failed += 1
        print("FAIL", label, "-", str(detail)[:400], flush=True)


def find_chrome(explicit):
    cands = [explicit, os.environ.get("CHROME"), r"C:\Program Files\Google\Chrome\Application\chrome.exe",
             r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
             r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]
    cands += [shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge")]
    return next((c for c in cands if c and os.path.isfile(c)), None)


def dump_dom(chrome, url, profile, budget=15000):
    """The page after its fetches settled. --virtual-time-budget lets the
    timers and the XHRs of the page run, which --dump-dom alone does not."""
    out = subprocess.run(
        [chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
         "--window-size=1300,900", f"--virtual-time-budget={budget}", "--dump-dom",
         f"--user-data-dir={profile}", url],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    return out.stdout or ""


def top_section(dom):
    """The <section class="mu-shelf mu-chart"> block of the page (the shelves do
    not nest, so the next <section> ends it)."""
    i = dom.find('class="mu-shelf mu-chart"')
    if i < 0:
        return ""
    start = dom.rfind("<section", 0, i)
    end = dom.find("</section>", i)
    return dom[start:end + len("</section>") if end > 0 else None]


def rows(section):
    return re.findall(r'<li class="mu-track[^"]*"[^>]*>.*?</li>', section, re.S)


def fetch_json(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}") as r:
        return json.load(r)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome")
    args = ap.parse_args()
    chrome = find_chrome(args.chrome)
    if not chrome:
        print("FAIL no Chrome/Chromium found (pass --chrome PATH)")
        return 1
    server = ThreadingHTTPServer(("127.0.0.1", 0), H.Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}/music.html"
    profile = tempfile.mkdtemp(prefix="ui_listened_chrome_")
    try:
        # ---- history: one Top tab, no chart ----------------------------------
        dom = dump_dom(chrome, base + "#/history", profile)
        check("History page links to the Top page from a single tab",
              dom.count('href="#/top"') == 1 and ">Top</a>" in dom, dom[:300])
        check("... the tab row marks History as current",
              re.search(r'aria-current="page"[^>]*>\s*History\s*</a>', dom) is not None, dom[:1200])
        check("... and carries no chart of its own", not top_section(dom))
        check("... while the plays are still there", 'class="mu-tracks mu-hist"' in dom and "mu-day" in dom)

        # ---- the Top page, all time ------------------------------------------
        dom = dump_dom(chrome, base + "#/top", profile)
        check("Top page names itself", re.search(r'<h1[^>]*>\s*Top songs\s*</h1>', dom) is not None, dom[:300])
        sec = top_section(dom)
        check("Top page shows the chart", bool(sec), dom[:300])
        check("... as a stacked block, not the page's flex top bar",
              'class="mu-shelf mu-top"' not in dom and 'class="mu-shelf mu-chart"' in dom)
        check("... with its total", "2 hr 3 min in total" in sec)
        check("... the range switch on All time, left of the total",
              re.search(r'aria-current="page"[^>]*>\s*All time', sec) is not None
              and sec.find("mu-top-range") < sec.find("mu-top-sub"), sec[:800])
        check("... the Top tab marks itself current",
              re.search(r'aria-current="page"[^>]*>\s*Top\s*</a>', dom) is not None, dom[:1200])
        rs = rows(sec)
        check("... one row per song the store named (3)", len(rs) == 3, rs)
        check("... ranked 1..3", all(f'<span class="mu-n">{n}</span>' in rs[n - 1] for n in (1, 2, 3)), rs)
        check("... the times listened", "1 hr 30 min" in rs[0] and "33 min" in rs[1] and "1 hr 7 min" in rs[2], rs)
        known = rs[0]
        check("... a song of the library plays (play button and its ref on the row)",
              "mu-track-play" in known and 'data-song="' in known, known[:500])
        gone = next((r for r in rs if "mu-top-gone" in r), "")
        check("... a song that left the library is still listed with its kept name",
              "Lost Song" in gone and "Nobody" in gone, gone[:500])
        check("... but it has nothing to play", bool(gone) and "mu-track-play" not in gone, gone[:500])

        # ---- last 7 days -------------------------------------------------------
        dom = dump_dom(chrome, base + "#/top?days=7", profile, budget=12000)
        sec = top_section(dom)
        check("Last 7 days: its own numbers", "15 min in total" in sec, sec[:500])
        check("Last 7 days: the switch marks it",
              re.search(r'aria-current="page"[^>]*>\s*Last 7 days', sec) is not None, sec[:800])
        asked = fetch_json(port, "/__listened")
        check("... and the page asked the store for days=7 and the top 20",
              asked and asked[-1] == {"days": 7, "limit": "20"}, asked)

        # ---- a range that does not exist --------------------------------------
        dom = dump_dom(chrome, base + "#/top?days=99", profile, budget=12000)
        sec = top_section(dom)
        check("An unknown range falls back to all time",
              "2 hr 3 min in total" in sec and re.search(r'aria-current="page"[^>]*>\s*All time', sec) is not None,
              sec[:800])
        asked = fetch_json(port, "/__listened")
        check("... and is asked for as all time", asked[-1]["days"] == 0, asked[-1:])
    finally:
        server.shutdown()
        shutil.rmtree(profile, ignore_errors=True)
    print(("ALL PASS (%d checks)" % passed) if not failed else "FAILED (%d pass, %d fail)" % (passed, failed))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
