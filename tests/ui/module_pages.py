"""Optional modules of this checkout for the preview and stub servers next to this file: installed from modules/<id>/
into a temp folder with module_manager, so nothing is written into the checkout.

For a server without a module server part (the VR viewer is browser-only):
    install("vr")
    file("vr", "vendor/three.module.min.js")   the installed file, or None
    page_html("media.html", html)              the page with its module slots filled
    install("vr", stubbed=("stereo3d",))       also modules with server code, whose requests the stub server answers
    page_html("media.html", html, without=("stereo3d",))      the same page on a server that lacks that module
    root_page("vr.html")                       the module page also served at /<name>, or None
SourceLayout is for the servers that serve the repo root: it shows the source folders under the installed URLs.
(party_module.py, for the Flask servers that load the party module, uses the same temp install.)
"""
import atexit
import os
import shutil
import sys
import tempfile
from urllib.parse import unquote

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
# Set by name: Windows may map .js to text/plain, and a browser refuses an ES module sent like that.
CONTENT_TYPES = {".js": "text/javascript", ".css": "text/css", ".webp": "image/webp",
                 ".html": "text/html; charset=utf-8"}
_host = None


def imports():
    """(module_host, module_manager) of this checkout."""
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    write_bytecode = sys.dont_write_bytecode
    sys.dont_write_bytecode = True                  # no __pycache__ in the checkout
    try:
        import module_host
        import module_manager
    finally:
        sys.dont_write_bytecode = write_bytecode
    return module_host, module_manager


def temp_install(module_ids, prefix):
    """Point module_manager at a new temp folder and install the named modules of this checkout into it; returns the
    folder. A module with server code is only in place after the host's load_all()."""
    mm = imports()[1]
    tmp = tempfile.mkdtemp(prefix=prefix)
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    mm.INSTALL_DIR = os.path.join(tmp, "web_files", "js", "modules")
    mm.PREVIOUS_DIR = os.path.join(mm.INSTALL_DIR, ".previous")
    mm.REMOVED_DIR = os.path.join(mm.INSTALL_DIR, ".removed")
    mm.SERVER_INSTALL_DIR = os.path.join(tmp, "server_modules")
    for mid in module_ids:
        mm.install_local(mid)
    return tmp


def install(*module_ids, stubbed=()):
    """Install browser-only modules for a server that has no Flask app to load server parts into. The server parts of
    the `stubbed` ones are put in place but never loaded: the caller answers their requests."""
    global _host
    tmp = temp_install(module_ids + tuple(stubbed), "module_pages_")
    module_host, mm = imports()
    if stubbed:
        mm.apply_pending()
    if mm.pending() or set(mm.server_installed()) - set(stubbed):
        raise RuntimeError("%s have server code: use a Flask server with party_module.load" % ", ".join(sorted(set(mm.pending()) | set(mm.server_installed()) - set(stubbed))))
    _host = module_host.Host(None, tmp, exports={}, cache_s=0)
    for mid in stubbed:
        _host.loaded[mid] = {"version": mm.server_installed()[mid]["version"], "error": None, "fingerprint": None}


def file(module_id, name):
    """Absolute path of an installed browser file of a module, e.g. ("vr", "vendor/three.module.min.js"); None if it
    does not exist or the name is not a plain relative path."""
    mm = imports()[1]
    parts = name.split("/")
    if not mm.ID_RE.match(module_id) or any(not p or p.startswith(".") or "\\" in p or ":" in p for p in parts):
        return None
    path = os.path.join(mm.INSTALL_DIR, module_id, *parts)
    return path if os.path.isfile(path) else None


def content_type(path):
    return CONTENT_TYPES.get(os.path.splitext(path)[1].lower(), "application/octet-stream")


def page_html(page_name, html, public=False, without=()):
    host = _host
    if without:                                     # a host on which these are not running puts nothing of them in
        host = imports()[0].Host(None, _host.base_dir, exports={}, cache_s=0)
        host.loaded = {mid: entry for mid, entry in _host.loaded.items() if mid not in without}
    return host.page_html(page_name, html, public=public)


def server_file(module_id, name):
    """modules/<module_id>/server/<name>.py of this checkout, imported on its own (one that needs no Flask)."""
    sys.path.insert(0, os.path.join(ROOT, "tests", "server_checks"))
    import module_part
    return module_part.submodule(os.path.join(ROOT, "server.py"), module_id, name)


def root_page(name):
    return _host.root_pages().get(name)


class SourceLayout:
    """Mix in before SimpleHTTPRequestHandler(directory=ROOT): /js/modules/<id>/<f> is modules/<id>/<f> and /js/<f>
    is web_files/js/<f>, the layout of an installed server, so a module's relative imports of core files resolve
    (modules/vr/stereo-screen.js imports "../../tracks-core.js"). Every other path is the repo's own."""
    extensions_map = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".webp": "image/webp",
                      ".html": "text/html", ".json": "application/json", ".png": "image/png", ".jpg": "image/jpeg",
                      ".svg": "image/svg+xml", "": "application/octet-stream"}

    def translate_path(self, path):
        bare = path.split("?", 1)[0].split("#", 1)[0]
        for url, folder in (("/js/modules/", "/modules/"), ("/js/", "/web_files/js/")):
            if bare.startswith(url):
                rest = bare[len(url):]
                if ".." in unquote(rest).replace("\\", "/").split("/"):
                    return os.path.join(self.directory, "no-such-file")
                return super().translate_path(folder + rest)
        return super().translate_path(path)
