"""Primary and secondary servers: a secondary keeps copies of chosen parts of a primary's library, for when the
primary cannot be reached. Both sides are this module; a server can be both.

The secondary always asks, the primary never calls: a secondary may be behind a router, or asleep for weeks. It gets the
list of its selection, compares it with what it has, fetches and removes (secondary.py). While it is connected it keeps
one request open that the primary answers when something changes (/wait).

For the devices (header X-Replica-Key, a key of this module, never a session; read only but for /status):
  GET  /api/replica/hello
  GET  /api/replica/folders?root=&path=     to choose from
  POST /api/replica/manifest                {protocol, selections, stereo} -> lines of JSON (primary.manifest_lines)
  GET  /api/replica/file?root=&path=&variant=&version=[&part=]    range requests work; 409 = not that version any more
  GET  /api/replica/wait?since=&seconds=    {"mark"}
  PUT  /api/replica/status                  what the device says about itself, for the settings page
A reverse proxy with a sign-in has to let /api/replica/ through; the key is the access control there.

For the settings page (admins): /api/settings/replica and below.

Provided: replica.is_copy(root id), replica.leaves().
"""
import functools
import gzip
import io
import os
import socket
import threading

from flask import Response, g, jsonify, request, send_file

import module_host

from . import primary, secondary
from .common import KEY_HEADER, PROTOCOL, STEREO, ReplicaError, inside, safe_path
from .settings import DEFAULTS, FIELDS

# What this file uses of server.py (the exports where MODULES is made).
NAMES = ("CONFIG", "_is_hidden_or_partial", "ensure_root", "get_all_roots", "get_authenticated_user",
         "invalidate_media_caches", "is_admin", "load_users", "request_date_rescan", "require_admin", "roots_for_user", "set_favorites",
         "user_favorites")
require_admin = module_host.late_decorator(globals(), "require_admin")
routes = module_host.Routes()

CHANGES = primary.Changes()
DEVICES = LIBRARY = ENGINE = FEATURE = FILES_DIR = None         # set by register()
WAIT_MAX_S = 60
# Every open /wait is a thread of the server.
_waiting = threading.BoundedSemaphore(32)


def replica_settings():
    return dict(DEFAULTS, **(CONFIG.get("replica") or {}))


# ============================================================ for the devices
def device_route(fn):
    """The device's key, or 401. The account it belongs to must still be there: its rights are the device's."""
    @functools.wraps(fn)
    def view(*args, **kwargs):
        hit = DEVICES.by_key(request.headers.get(KEY_HEADER))
        user = hit and next((u for u in load_users() if u["username"] == hit[1]["user"]), None)
        if not user:
            return jsonify({"error": "Unknown key"}), 401
        g.replica_device, g.replica_user = hit[0], user
        return fn(*args, **kwargs)
    return view


def _own_roots(user):
    """The libraries the account sees. Copies of another primary are left out: they are not this server's."""
    return {r["id"]: r for r in roots_for_user(user) if not is_copy(r["id"])}


@routes.route("/api/replica/hello", methods=["GET"])
@device_route
def replica_hello():
    return jsonify({"protocol": PROTOCOL, "name": socket.gethostname(), "user": g.replica_user["username"]})


@routes.route("/api/replica/folders", methods=["GET"])
@device_route
def replica_folders():
    roots, root, path = _own_roots(g.replica_user), request.args.get("root", ""), request.args.get("path", "").strip("/")
    if not root:
        return jsonify({"folders": [{"root": rid, "path": "", "name": r["name"]} for rid, r in roots.items()]})
    if root not in roots or (path and not safe_path(path)):
        return jsonify({"error": "Not found"}), 404
    top = os.path.join(roots[root]["path"], *path.split("/")) if path else roots[root]["path"]
    try:
        with os.scandir(top) as it:
            names = sorted((d.name for d in it if d.is_dir() and safe_path(d.name)), key=str.casefold)
    except OSError:
        return jsonify({"error": "Not found"}), 404
    return jsonify({"folders": [{"root": root, "path": (path + "/" if path else "") + n, "name": n} for n in names]})


@routes.route("/api/replica/manifest", methods=["POST"])
@device_route
def replica_manifest():
    body = request.get_json(silent=True) or {}
    selections = body.get("selections")
    if body.get("protocol") != PROTOCOL or not isinstance(selections, list) or len(selections) > 1000:
        return jsonify({"error": "This primary does not understand the question"}), 400
    mark = CHANGES.mark()               # before the walk: what changes during it is asked for again
    listing = primary.Listing(LIBRARY, g.replica_user, bool(body.get("stereo")))
    names = {rid: r["name"] for rid, r in _own_roots(g.replica_user).items()}
    lines = primary.manifest_lines(listing, selections, {"protocol": PROTOCOL, "mark": mark, "names": names})
    if "gzip" not in request.headers.get("Accept-Encoding", ""):
        return Response(lines, mimetype="application/x-ndjson")

    def packed():
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=5) as gz:
            for line in lines:
                gz.write(line.encode())
                if buf.tell() > 1 << 16:
                    yield buf.getvalue()
                    buf.seek(0)
                    buf.truncate()
        yield buf.getvalue()
    return Response(packed(), mimetype="application/x-ndjson", headers={"Content-Encoding": "gzip"})


@routes.route("/api/replica/file", methods=["GET"])
@device_route
def replica_file():
    root, path = request.args.get("root", ""), request.args.get("path", "")
    variant, part = request.args.get("variant", ""), request.args.get("part", "")
    top = _own_roots(g.replica_user).get(root)
    full = inside(top["path"], path) if top else None
    if not full:
        return jsonify({"error": "Not found"}), 404
    listing = primary.Listing(LIBRARY, g.replica_user, variant == STEREO)
    entry = next((e for e in listing.file(root, top["path"], path) if e.variant == variant), None)
    if entry is None:
        return jsonify({"error": "Not found"}), 404
    if entry.version != request.args.get("version"):
        return jsonify({"error": "The file has changed"}), 409
    if variant == STEREO:
        if part not in [n for n, _ in entry.parts]:
            return jsonify({"error": "Not found"}), 404
        full = os.path.join(listing.stereo[(root, path)]["folder"], part)
    return send_file(full, mimetype="application/octet-stream", conditional=True, max_age=0)


@routes.route("/api/replica/wait", methods=["GET"])
@device_route
def replica_wait():
    seconds = max(1, min(request.args.get("seconds", WAIT_MAX_S, type=int), WAIT_MAX_S))
    if not _waiting.acquire(blocking=False):
        return jsonify({"error": "Too many secondaries are waiting"}), 503
    try:
        return jsonify({"mark": CHANGES.wait(request.args.get("since", ""), seconds)})
    finally:
        _waiting.release()


@routes.route("/api/replica/status", methods=["PUT"])
@device_route
def replica_status():
    body = request.get_json(silent=True) or {}
    DEVICES.report(g.replica_device, {k: int(body[k]) for k in ("files", "bytes", "no_room", "problems")
                                      if isinstance(body.get(k), (int, float))})
    return jsonify({"ok": True})


# ============================================================ the settings page
def failing(fn):
    """What went wrong with the other server, as a message for the page."""
    @functools.wraps(fn)
    def view(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (ReplicaError, secondary.Unreachable) as exc:
            text = str(exc)
            return jsonify({"error": text[:1].upper() + text[1:]}), 400
        except secondary.Changed:
            return jsonify({"error": "That is not there on the primary any more"}), 404
    return view


@routes.route("/api/settings/replica", methods=["GET"])
@require_admin
def replica_overview():
    c = ENGINE.connection
    return jsonify({"primary": {"address": c.data["address"], "name": c.data.get("name")} if c.connected else None,
                    "folders": c.folders, "only_favorites": bool(replica_settings()["only_favorites"]), "status": dict(ENGINE.status, **ENGINE.store.totals()),
                    "progress": ENGINE.progress, "account": replica_account(), "devices": DEVICES.listing()})


@routes.route("/api/settings/replica/primary", methods=["PUT", "DELETE"])
@require_admin
@failing
def replica_connect():
    if request.method == "DELETE":
        ENGINE.connection.save(address=None, key=None, name=None)
        return jsonify({"ok": True})
    body = request.get_json(silent=True) or {}
    address, key = str(body.get("address") or "").strip().rstrip("/"), str(body.get("key") or "").strip()
    if not address.startswith(("http://", "https://")):
        address = "http://" + address
    if not key:
        raise ReplicaError("The key is missing")
    hello = secondary.Client(address, key).hello()
    ENGINE.connection.save(address=address, key=key, name=hello["name"])
    ENGINE.compare_now()
    return jsonify({"ok": True, "name": hello["name"]})


@routes.route("/api/settings/replica/compare", methods=["POST"])
@require_admin
def replica_compare():
    ENGINE.compare_now()
    return jsonify({"ok": True})


@routes.route("/api/settings/replica/browse", methods=["GET"])
@require_admin
@failing
def replica_browse():
    c = ENGINE.connection
    if not c.connected:
        raise ReplicaError("No primary is connected")
    return jsonify(secondary.Client(c.data["address"], c.data["key"]).folders(request.args.get("root", ""),
                                                                               request.args.get("path", "")))


@routes.route("/api/settings/replica/folders", methods=["PUT"])
@require_admin
@failing
def replica_choose():
    """{root, path, name, on}"""
    body = request.get_json(silent=True) or {}
    root, path = str(body.get("root") or ""), str(body.get("path") or "").strip("/")
    if not root or (path and not safe_path(path)):
        raise ReplicaError("That folder cannot be chosen")
    folders = [f for f in ENGINE.connection.folders if (f["root"], f["path"]) != (root, path)]
    if body.get("on"):
        folders.append({"root": root, "path": path, "name": str(body.get("name") or path or root)[:300]})
    ENGINE.connection.save(folders=folders)
    ENGINE.compare_now()
    return jsonify({"folders": folders})


@routes.route("/api/settings/replica/devices", methods=["POST"])
@require_admin
@failing
def replica_device_add():
    did, key = DEVICES.add((request.get_json(silent=True) or {}).get("label"), get_authenticated_user()["username"])
    return jsonify({"id": did, "key": key})


@routes.route("/api/settings/replica/devices/<did>", methods=["DELETE"])
@require_admin
def replica_device_remove(did):
    return (jsonify({"ok": True}) if DEVICES.remove(did) else (jsonify({"error": "Not found"}), 404))


# ============================================================ wiring
def is_copy(root_id):
    return str(root_id or "").startswith(secondary.ROOT_PREFIX)


def replica_account():
    """The account of this server that gets the primary's favourites, or None while there is none."""
    users, wanted = load_users(), replica_settings()["account"].casefold()
    if wanted:
        return next((u["username"] for u in users if u["username"].casefold() == wanted), None)
    return next((u["username"] for u in users if is_admin(u)), None) or os.environ.get("MEDIA_SINGLE_USER", "").strip() or None


def _settings_saved(changed):
    if any(k.startswith("replica.") for k in changed):
        ENGINE.compare_now()


def _leaves():
    """Said before the module is removed: what stays on the disk."""
    t = ENGINE.store.totals()
    if not t["files"]:
        return ""
    return "The copies are kept: %d files, %.1f GB in %s." % (t["files"], t["bytes"] / secondary.GB, ENGINE.base())


def register(core):
    global DEVICES, LIBRARY, ENGINE, FEATURE, FILES_DIR
    core.bind(globals(), NAMES)
    FEATURE, FILES_DIR = core.get, core.data_path("files")
    LIBRARY = primary.Library(lambda user: {rid: r["path"] for rid, r in _own_roots(user).items()},
                              lambda user: user_favorites(user["username"]), _is_hidden_or_partial,
                              lambda: (FEATURE("stereo3d.finished") or dict)())
    DEVICES = primary.Devices(core.data_path("devices.json"))

    server = secondary.Server()
    server.settings = replica_settings
    server.folder = lambda: replica_settings()["folder"] or FILES_DIR
    server.ensure_root, server.set_favorites = ensure_root, set_favorites
    server.account, server.library_changed = replica_account, invalidate_media_caches
    server.date_rescan = request_date_rescan
    server.hold, server.log = core.hold_while_draining, core.log
    ENGINE = secondary.Engine(secondary.Store(core.data_path("state.sqlite")),
                              secondary.Connection(core.data_path("primary.json")), server)

    def start():
        # The other modules are all there by now.
        server.stereo_put, server.stereo_drop, server.stereo_has = (
            FEATURE("stereo3d.put_copy"), FEATURE("stereo3d.drop_copy"), FEATURE("stereo3d.has_copy"))
        threading.Thread(target=ENGINE.run, daemon=True, name="replica").start()

    routes.attach(core.blueprint())
    core.settings({"id": "replica", "title": "Secondary servers"}, FIELDS, defaults={"replica": DEFAULTS})
    core.provide("replica.is_copy", is_copy)
    core.provide("replica.leaves", _leaves)
    for event in ("favorite.changed", "download.finished", "library.changed"):
        core.on(event, CHANGES.bump)
    core.on("settings.changed", _settings_saved)
    core.on_start(start)
    core.on_shutdown(ENGINE.stop)
