"""The optional party module (modules/party, watch together) for the preview servers next to this file: installed
from this checkout into a temp folder and loaded the way server.py loads it, so nothing is written into the checkout.
Browser-only modules (the VR viewer) can be installed beside it.
"""
import os
import sys

import module_pages

ROOT = module_pages.ROOT
module_file = module_pages.file                     # (module_id, relative_name): any installed module's browser file


def load(app, base_dir, exports, restart=None, also=(), stubbed=()):
    """Install modules/party of this checkout into a temp folder and load it into `app` the way server.py does.
    `also`: browser-only modules to install beside it, e.g. ("vr",). `stubbed`: modules whose server part is put in place
    but not loaded: their pages and scripts are there, the caller answers their requests.
    Returns (host, module): the module_host.Host and the loaded module object (PARTY, party_start, ... are its attributes)."""
    module_pages.temp_install(("party",) + tuple(also), "party_module_")
    module_host, mm = module_pages.imports()
    host = module_host.Host(app, base_dir, exports=exports, restart=restart, cache_s=0)
    host.load_all()
    for mid in stubbed:
        mm.install_local(mid)
    mm.apply_pending()
    for mid in stubbed:
        host.loaded[mid] = {"version": mm.server_installed()[mid]["version"], "error": None, "fingerprint": None}
    if not host.running("party"):
        error = host.loaded.get("party", {}).get("error") or host.notes.get("party") or "it was not found"
        raise RuntimeError("the party module did not load: %s" % error)
    return host, sys.modules["atri_module_party"]


def page_html(host, path):
    """The text of an HTML file with its module slots filled."""
    with open(path, encoding="utf-8") as fh:
        return host.page_html(os.path.basename(path), fh.read())


def installed_file(name):
    """Absolute path of an installed browser file of the module, e.g. "party.js"; None if it does not exist."""
    import module_manager as mm
    if os.path.basename(name) != name or name.startswith("."):
        return None
    path = os.path.join(mm.INSTALL_DIR, "party", name)
    return path if os.path.isfile(path) else None
