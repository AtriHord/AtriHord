#!/usr/bin/env python3
"""Static server for the VR background preview pages (tests/ui/vr_env_preview.html, vr_scenes_check.html).

    py tests/ui/vr_preview_server.py [port]        # default 8781, bound to 127.0.0.1, serves the repo root

/js/modules/vr/<f> is modules/vr/<f> and /js/<f> is web_files/js/<f>, the layout of an installed server.

Besides files it accepts one write: PUT /__scene_preview/<name> stores the body as modules/vr/<name>, for names of
the form scene_<a-z0-9_>.webp only. The preview page uses it to regenerate the Scenes picker's preview pictures
(window.savePreviews() or the P key). Nothing else can be written, and nothing outside that folder."""
import os
import re
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import module_pages

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
TARGET = os.path.join(ROOT, "modules", "vr")
NAME = re.compile(r"^scene_[a-z0-9_]{1,80}\.webp$")
MAX_BYTES = 400_000


class Handler(module_pages.SourceLayout, SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")          # the pages are edited while they are open
        super().end_headers()

    def do_PUT(self):
        prefix = "/__scene_preview/"
        name = self.path[len(prefix):] if self.path.startswith(prefix) else ""
        length = int(self.headers.get("Content-Length") or 0)
        if not NAME.match(name) or not 0 < length <= MAX_BYTES:
            self.send_error(400, "bad name or size")
            return
        body = self.rfile.read(length)
        if body[:4] != b"RIFF" or body[8:12] != b"WEBP":
            self.send_error(400, "not a webp file")
            return
        tmp = os.path.join(TARGET, name + ".tmp")
        with open(tmp, "wb") as f:
            f.write(body)
        os.replace(tmp, os.path.join(TARGET, name))
        self.send_response(204)
        self.end_headers()

    def log_message(self, fmt, *args):
        if self.command == "PUT":
            super().log_message(fmt, *args)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8781
    ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, directory=ROOT)).serve_forever()
