"""The one process that talks to pixiv for the sync module. Not part of the server: pixiv.py starts it with
PixivUtil2's own Python, because curl_cffi (a browser's way of connecting, so that pixiv sees the same client as
PixivUtil2) is installed there, and because a crash inside that library then ends this process and not the server.

    <PixivUtil2's python> -I -u pixiv_helper.py <PixivUtil2/config.ini>

It knows no schedule, no state and no library. One JSON object per line:

    out, once      {"ready": true}   or   {"missing": "why nothing can be asked"}, and it ends
    in             {"n": 1, "job": "follow", "url": "https://www.pixiv.net/ajax/...", "timeout": 60}
    out            {"n": 1, "status": 200, "text": "what pixiv said"}
    in             {"n": 2, "job": "follow", "account": true}
    out            {"n": 2, "account": "12345"}
    out, instead   {"n": 1, "kind": "session" | "other", "error": "why"}

The session cookie is read here, from PixivUtil2's config.ini and again before every request (PixivUtil2 writes a
refreshed one back); it appears in no answer, argument or message. Each job has a session of its own. The process ends
when its input closes, so none is left behind by a server that was killed.

Standard library and curl_cffi only: nothing of AtriHord can be imported here.
"""
import configparser
import json
import os
import re
import sys

ALLOWED = re.compile(r"https://www\.pixiv\.net/ajax/[A-Za-z0-9_/]+(\?[A-Za-z0-9_=&%\[\].-]*)?")


class Refused(Exception):
    def __init__(self, kind, text):
        super().__init__(text)
        self.kind = kind


def cookie_now(config_path):
    cfg = configparser.RawConfigParser(strict=False)
    try:
        cfg.read(config_path, encoding="utf-8")
    except (configparser.Error, OSError, ValueError) as exc:
        # The parser's own message quotes the line it stumbled over, which may be the cookie's.
        raise Refused("session", "PixivUtil2/config.ini cannot be read (%s)" % type(exc).__name__)
    cookie = cfg.get("Authentication", "cookie", fallback="").strip()
    if not cookie:
        raise Refused("session", "no pixiv cookie in PixivUtil2/config.ini")
    return cookie, cfg.get("Authentication", "userAgentImpersonation", fallback="").strip() or "firefox135"


def account(config_path):
    uid = cookie_now(config_path)[0].split("_")[0]
    if not uid.isdigit():
        raise Refused("session", "the pixiv cookie does not name an account")
    return uid


def fetch(requests, sessions, config_path, job, url, timeout):
    if not isinstance(url, str) or not ALLOWED.fullmatch(url):
        raise Refused("other", "not an address this may ask")
    cookie, impersonate = cookie_now(config_path)
    session, used = sessions.get(job, (None, None))
    if session is None or used != cookie:
        session = requests.Session(impersonate=impersonate)
        session.cookies.set("PHPSESSID", cookie, domain=".pixiv.net")
        sessions[job] = (session, cookie)
    try:
        r = session.get(url, headers={"Referer": "https://www.pixiv.net/"}, timeout=timeout)
        return r.status_code, r.content.decode("utf-8", "replace")
    except Exception as exc:
        raise Refused("other", ("%s: %s" % (type(exc).__name__, exc)).replace(cookie, "***"))


def main(config_path):
    # What a library prints must not end up between the answers: they get the real output, everybody else stderr.
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)

    def say(answer):
        out.write(json.dumps(answer).encode("ascii") + b"\n")
        out.flush()

    try:
        from curl_cffi import requests
    except Exception as exc:
        say({"missing": "curl_cffi is not installed in PixivUtil2's Python (%s: %s)" % (type(exc).__name__, exc)})
        return 1
    say({"ready": True})
    sessions = {}
    for line in sys.stdin.buffer:
        ask = json.loads(line)
        try:
            if ask.get("account"):
                answer = {"account": account(config_path)}
            else:
                status, text = fetch(requests, sessions, config_path, ask.get("job"), ask.get("url"),
                                     ask.get("timeout"))
                answer = {"status": status, "text": text}
        except Refused as exc:
            answer = {"kind": exc.kind, "error": str(exc)}
        say(dict(answer, n=ask.get("n")))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1]))
    except (BrokenPipeError, KeyboardInterrupt):        # the server is gone, or Ctrl-C in its terminal
        os._exit(0)
