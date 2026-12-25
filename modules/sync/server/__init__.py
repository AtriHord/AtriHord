"""The library's sync with pixiv: new works of the followed artists, whole galleries of those of whom next to nothing is
here, and the artists' tags of the works in the library. (Nothing else is synced with a platform on a schedule.)

    follow.py         what to download next: the follow list, the feed, one artist after the other
    tags.py           the artists' tags for the character search, at a human pace
    limits.py         every schedule and limit of both
    runner.py         the two threads: switches, safe restart, errors, status
    pixiv.py          the requests, and pixiv_helper.py, the process that makes them with PixivUtil2's Python
    downloads.py      the download queue: this module decides what to fetch and when, the downloads module fetches it

Both jobs are off until somebody switches them on (Settings, Pixiv sync). They were systemd units of their own before
(atrihord-pixiv-follow, atrihord-pixiv-tags): those have to be switched off first, and a job refuses to work while
one of them runs. The files next to server.py are the ones the units had: pixiv_follow_sync.json, .settings.json and
.pause, pixiv_tags.sqlite3, pixiv_tag_sync.pause, pixiv_tag_priority.json.
"""
import os

from flask import jsonify

import module_host

from . import settings
from .runner import Runner

# What this module uses of server.py (the exports where MODULES is made).
NAMES = ("CONFIG", "require_admin")
routes = module_host.Routes()
require_admin = module_host.late_decorator(globals(), "require_admin")

DEFAULTS = {"follow": False, "backfill": False, "tags": False}
FIELDS = [
    {"key": "pixiv_sync.follow", "type": "bool", "label": "Download new works of the artists I follow",
     "help": "Reads pixiv's page of new works and checks the artists one after the other. Leaves out artists who still "
             "wait for their whole gallery (below), also while that is off."},
    {"key": "pixiv_sync.backfill", "type": "bool", "label": "Download whole galleries of followed artists",
     "help": "Of those with few files here, one after the other with long pauses. This takes months and a lot of space."},
    {"key": "pixiv_sync.tags", "type": "bool", "label": "Read the artists' tags for works in the library",
     "help": "For the character search, where the tagger named no character."},
]                               # how often and how much: settings.py

_runner = None                  # made by register()


def switch(name):
    """One of DEFAULTS as it is set now."""
    values = CONFIG.get("pixiv_sync")
    return isinstance(values, dict) and values.get(name) is True


def page():
    """What is set besides the switches; what was never saved is missing (settings.py)."""
    values = CONFIG.get("pixiv_sync")
    return {name: values[name] for name in settings.NAMES if name in values} if isinstance(values, dict) else {}


def shown():
    return settings.shown(page(), _runner.settings_file())


def problems(new):
    """What is wrong with values about to be saved, under the keys they came with."""
    mine = {key.split(".", 1)[1]: value for key, value in new.items() if key.startswith("pixiv_sync.")}
    return {"pixiv_sync." + name: text for name, text in settings.problems(mine, shown()).items()}


@routes.route("/api/settings/pixiv-sync", methods=["GET"])
@require_admin
def pixiv_sync_status():
    """What the jobs are doing. Only reads what the threads last said."""
    return jsonify(_runner.status())


def leaves():
    """Said before the module is removed: what stays, and where."""
    path = os.path.join(_runner.base_dir, "pixiv_tags.sqlite3")
    size = " (%d MB)" % round(os.path.getsize(path) / 1e6) if os.path.exists(path) else ""
    return "What was downloaded stays, and so does the state of the sync in %s: pixiv_follow_sync.json and " \
           "pixiv_tags.sqlite3%s." % (_runner.base_dir, size)


def media_index():
    import media_ai
    return media_ai.store_path(_runner.base_dir)


def register(core):
    global _runner
    core.bind(globals(), NAMES)
    # Without a default in config.json: `read` says what holds.
    core.settings({"id": "pixiv_sync", "title": "Pixiv sync"}, FIELDS + settings.FIELDS, defaults={"pixiv_sync": DEFAULTS},
                  after="downloads", check=problems,
                  read={"pixiv_sync." + name: lambda name=name: shown()[name] for name in settings.NAMES})
    _runner = Runner(core.base_dir, switch, core.get, core.hold_while_draining, media_index,
                     log=lambda text: print(text, flush=True), page=page)
    core.on("settings.changed", lambda changed: any(k.startswith("pixiv_sync.") for k in changed) and _runner.changed())
    core.restart_probe("pixiv sync", _runner.busy)
    core.on_shutdown(_runner.stop)
    core.on_start(_runner.start)
    core.provide("sync.leaves", leaves)
    routes.attach(core.blueprint())
