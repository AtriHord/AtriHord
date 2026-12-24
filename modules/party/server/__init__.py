"""Watch together: rooms joined by invite link (rooms.py; client party.js, both in this module).
  POST /api/party                   signed in: {unit, client, item?, queue?, pos?, playing?} -> a new room
  GET  /api/party                   signed in: the rooms the caller hosts
  POST /api/party/<token>/join      {client, key?} -> {member_id, key, room}; signed out = view only
  GET  /api/party/<token>?m=<key>   the room as it is now (also the polling fallback)
  GET  /api/party/<token>/events?m= server-sent events: state, members, ping, bye
  POST /api/party/<token>/command   {key, cmd, args, expected_version}
  POST /api/party/<token>/heartbeat {key, state, offset_s, client, gate, ready}  (see rooms.py: starting together)
  POST /api/party/<token>/leave     {key}
  GET  /api/party/<token>/file?entry=   the current or a queued item, to anyone holding the invite link
  GET  /api/party/<token>/cover?entry=&s=       its picture: a song's cover (96/300/600/screen), else a thumbnail
  GET  /api/party/<token>/tracks?entry=         a video's audio and subtitle tracks, then
  GET  /api/party/<token>/tracks/sub?entry=&id=  and tracks/audio?entry=&n=&t= - as /api/media/tracks*
  GET  /party/<token>                   the invite link: signed in -> the unit's page with ?party=<token>,
                                        signed out -> party.html (view only), ended -> party_gone.html (404).
                                        ?signin=1 sends a signed-out visitor to the sign-in and back.
/party/<token> and /api/party/<token>/* are open without a session at the proxy (atri-sso bypass); the
invite token is the access control. /api/party itself (start, list) is not.
An item sent by a client is {root, path, title?}; only a signed-in member who can see the root can add it.

Moved out of server.py as it was (SERVER_MODULES_PLAN.md, phase S2): the names of server.py it uses are NAMES below,
bound by register(); its routes are collected in `routes` and put on the module's blueprint there.
"""
import atexit
import json
import os
import threading
import time
from functools import wraps
from urllib.parse import quote

from flask import Response, jsonify, redirect, request, send_from_directory

import module_host

from . import rooms as party

# What this file uses of server.py (the exports where MODULES is made).
NAMES = ("app", "DEFAULT_ROOT_ID", "PUBLIC_URL", "external_base_url", "get_authenticated_user", "root_visible_to",
         "resolve_media_path", "classify_media_path", "probe_media_details", "_is_hidden_or_partial", "turn_of",
         "send_media_file", "get_file_thumbnail", "_tracks_list_response", "_tracks_sub_response",
         "_tracks_audio_response", "login_redirect_for")
routes = module_host.Routes()

PARTY_FILE = None               # party_rooms.json next to server.py; set by register()
WEB_DIR = None                  # this module's browser files (party.html, party_gone.html); set by register()
FEATURE = None                  # core.get: what other modules offer; set by register()
_site_url = _page_there = None  # core.site_url, core.page_there; set by register()
PARTY = party.Rooms()
PARTY_KEEPALIVE_S = 15.0        # a ping this often: proxies keep the stream open, a dead client is noticed
PARTY_SAVE_EVERY_S = 30.0       # rooms are rewritten at least this often, so "saved_at" stays recent
# The same as add_security_headers puts on library files: a room file must never run script here.
PARTY_FILE_CSP = "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'"
PARTY_UNIT_PAGES = {"watch": "/watch.html", "music": "/music.html", "gallery": "/media.html"}
# Each other-language audio stream is an ffmpeg for as long as it plays, and these are open to link holders.
PARTY_AUDIO_STREAMS = 12
_party_audio_slots = threading.BoundedSemaphore(PARTY_AUDIO_STREAMS)
_party_save_lock = threading.Lock()


def _party_save():
    with _party_save_lock:
        try:
            data = PARTY.export()
            tmp = PARTY_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            try:
                os.chmod(tmp, 0o600)        # holds invite tokens and member keys
            except OSError:
                pass
            os.replace(tmp, PARTY_FILE)
        except (OSError, ValueError, TypeError) as exc:
            print(f"[Warning] watch together rooms not saved: {exc}", flush=True)


def _party_load():
    try:
        with open(PARTY_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return
    except (OSError, ValueError) as exc:
        print(f"[Warning] watch together rooms not loaded: {exc}", flush=True)
        return
    count = PARTY.restore(data)
    if count:
        print(f"[Info] watch together: {count} room(s) restored", flush=True)


def _party_loop():
    saved = time.time()
    while not PARTY.closing:
        time.sleep(1.0)
        try:
            PARTY.tick()
            if PARTY.dirty or (PARTY.count() and time.time() - saved >= PARTY_SAVE_EVERY_S):
                saved = time.time()
                _party_save()
        except Exception as exc:  # noqa: BLE001 - the upkeep thread must not die
            print(f"[Warning] watch together upkeep: {exc}", flush=True)


def _party_shutdown():
    PARTY.close()               # ends the event streams; clients reconnect to the next process
    _party_save()


def party_start():
    """Only the real server runs this (core.on_start): it reads and writes party_rooms.json."""
    _party_load()
    threading.Thread(target=_party_loop, daemon=True, name="party").start()
    atexit.register(_party_save)        # a plain SIGTERM ends through sys.exit


def _party_who():
    """(user record or None, name or None)."""
    user = get_authenticated_user()
    return user, (user["username"] if user else None)


def _party_can_see(user):
    return (lambda root: root_visible_to(user, root)) if user else None


def _party_link(token):
    """The invite: on the address of the site the room is on, when that has one of its own (Settings)."""
    try:
        own = _site_url(PARTY.unit_of(token))
    except party.PartyError:
        own = ""
    return f"{own or PUBLIC_URL or external_base_url()}/party/{token}"


def _party_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _party_json(payload, status=200):
    resp = jsonify(dict(payload, server_time=time.time()))
    resp.headers["Cache-Control"] = "no-store"
    return resp, status


def _party_errors(view_fn):
    @wraps(view_fn)
    def wrapper(*args, **kwargs):
        try:
            return view_fn(*args, **kwargs)
        except party.PartyError as exc:
            return _party_json({"error": exc.code, "message": exc.message}, exc.status)
    return wrapper


def _party_item(user, item):
    """A client's {root, path, title?} as a checked entry, or PartyError."""
    if not isinstance(item, dict) or not isinstance(item.get("path"), str):
        raise party.PartyError("bad_item", "An item needs a path.")
    root_id = str(item.get("root") or "").strip() or DEFAULT_ROOT_ID
    if not root_visible_to(user, root_id):
        raise party.PartyError("forbidden", "You cannot see this folder.", 403)
    rel = item["path"].replace("\\", "/").strip("/")
    parts = rel.split("/")
    file_path = resolve_media_path(root_id, rel)
    if (not file_path or any(p in ("", "..") or p.startswith(".") for p in parts)
            or _is_hidden_or_partial(parts[-1]) or not os.path.isfile(file_path)):
        raise party.PartyError("no_file", "No such file.", 404)
    kind = classify_media_path(file_path)
    if kind not in ("image", "video", "audio"):
        raise party.PartyError("bad_kind", "This kind of file cannot be played.")
    duration = probe_media_details(file_path).get("duration") if kind != "image" else None
    title = item.get("title") if isinstance(item.get("title"), str) else ""
    # A sideways video is shown turned: players that never see the path need to be told.
    return {"root": root_id, "path": rel, "kind": kind, "duration": duration,
            "rotate": turn_of(root_id, rel)[0] if kind != "audio" else 0,
            "title": title.strip() or os.path.splitext(parts[-1])[0]}


def _party_items(user, items):
    if not isinstance(items, list) or len(items) > party.MAX_ITEMS_PER_COMMAND:
        raise party.PartyError("bad_request", "At most %d items at a time" % party.MAX_ITEMS_PER_COMMAND)
    return [_party_item(user, it) for it in items]


@routes.route("/api/party", methods=["GET", "POST"])
@_party_errors
def party_rooms():
    user, name = _party_who()
    if not user:
        return _party_json({"error": "Unauthorized"}, 401)
    if request.method == "GET":
        return _party_json({"rooms": [dict(r, link=_party_link(r["token"])) for r in PARTY.hosted_by(name)]})
    data = _party_body()
    item = _party_item(user, data["item"]) if data.get("item") else None
    queue_items = _party_items(user, data.get("queue") or [])
    token, member_id, key = PARTY.create(name, data.get("unit"), client=data.get("client"), gate=data.get("gate"), item=item,
                                         queue=queue_items, playing=bool(data.get("playing")),
                                         pos=data.get("pos") or 0.0)
    return _party_json({"token": token, "member_id": member_id, "key": key, "link": _party_link(token),
                        "room": PARTY.snapshot(token, _party_can_see(user), key)}, 201)


@routes.route("/api/party/<token>", methods=["GET"])
@_party_errors
def party_snapshot(token):
    user, name = _party_who()
    key = request.args.get("m") or None
    if key:
        PARTY.touch(token, key, name)
    return _party_json({"room": PARTY.snapshot(token, _party_can_see(user), key), "link": _party_link(token)})


@routes.route("/api/party/<token>/join", methods=["POST"])
@_party_errors
def party_join(token):
    user, name = _party_who()
    data = _party_body()
    member_id, key = PARTY.join(token, name, client=data.get("client"), key=data.get("key"), gate=data.get("gate"))
    return _party_json({"token": token, "member_id": member_id, "key": key, "link": _party_link(token),
                        "signed_in": bool(user), "room": PARTY.snapshot(token, _party_can_see(user), key)})


@routes.route("/api/party/<token>/leave", methods=["POST"])
@_party_errors
def party_leave(token):
    _, name = _party_who()
    PARTY.leave(token, _party_body().get("key"), name)
    return _party_json({"left": True})


@routes.route("/api/party/<token>/heartbeat", methods=["POST"])
@_party_errors
def party_heartbeat(token):
    _, name = _party_who()
    data = _party_body()
    return _party_json(PARTY.heartbeat(token, data.get("key"), name, state=data.get("state"),
                                       offset_s=data.get("offset_s"), client=data.get("client"),
                                       gate=data.get("gate"), ready=data.get("ready")))


@routes.route("/api/party/<token>/command", methods=["POST"])
@_party_errors
def party_command(token):
    user, name = _party_who()
    data = _party_body()
    key, cmd = data.get("key"), data.get("cmd")
    args = dict(data["args"]) if isinstance(data.get("args"), dict) else {}
    # The permission first: nobody gets files looked at (or probed) who may not add them.
    PARTY.authorize(token, key, name, cmd)
    if cmd == "play_now" and args.get("item"):
        args["item"] = _party_item(user, args["item"])
    elif cmd == "enqueue":
        args["items"] = _party_items(user, args.get("items"))
    try:
        alive = PARTY.command(token, key, name, cmd, args, data.get("expected_version"))
    except party.PartyError as exc:
        if exc.code != "conflict":
            raise
        return _party_json({"error": exc.code, "message": exc.message,
                            "room": PARTY.snapshot(token, _party_can_see(user), key)}, 409)
    if not alive:
        return _party_json({"ended": True})
    return _party_json({"room": PARTY.snapshot(token, _party_can_see(user), key)})


def _party_event(event, payload):
    return f"event: {event}\ndata: {json.dumps(dict(payload, server_time=time.time()))}\n\n"


def _party_stream(token, key, name, can_see):
    """The event stream of one client. A GET, so a pending safe restart does not wait for it."""
    try:
        PARTY.stream_open(token, key, name)
    except party.PartyError as exc:
        yield _party_event("bye", {"reason": exc.code})
        return
    try:
        yield "retry: 2000\n\n"
        seq, version = None, None
        while True:
            what = PARTY.wait(token, key, seq, PARTY_KEEPALIVE_S)
            if what == "closing":
                return                      # no "bye": the client reconnects
            if what in ("gone", "removed"):
                yield _party_event("bye", {"reason": what})
                return
            if what == "idle":
                yield _party_event("ping", {})
                PARTY.stream_alive(token, key)
                continue
            try:
                room = PARTY.snapshot(token, can_see, key)
            except party.PartyError:
                continue                    # ended just now: wait() says so
            seq = room["seq"]
            if room["version"] != version:
                version = room["version"]
                yield _party_event("state", {"room": room})
            else:
                yield _party_event("members", {k: room[k] for k in (
                    "seq", "epoch", "version", "host", "members", "host_absent_since", "expires_at")})
    finally:
        PARTY.stream_close(token, key)


@routes.route("/api/party/<token>/events", methods=["GET"])
@_party_errors
def party_events(token):
    user, name = _party_who()
    key = request.args.get("m") or ""
    PARTY.touch(token, key, name)           # a proper status for a wrong token or key
    return Response(_party_stream(token, key, name, _party_can_see(user)), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _party_entry_file(token):
    """(entry, file path) of ?entry=, which has to be on or queued in the live room."""
    entry = PARTY.playable_entry(token, request.args.get("entry", ""))
    file_path = resolve_media_path(entry["root"], entry["path"])
    if not file_path or not os.path.isfile(file_path):
        raise party.PartyError("no_file", "No such file.", 404)
    return entry, file_path


@routes.route("/api/party/<token>/file", methods=["GET"])
@_party_errors
def party_file(token):
    """Like a public share link: the invite token is the access control, and only what is on or queued in
    the live room is served."""
    _, file_path = _party_entry_file(token)
    resp = app.make_response(send_media_file(file_path))
    resp.headers["Content-Security-Policy"] = PARTY_FILE_CSP
    resp.headers["Cache-Control"] = "private, no-cache"     # an ended room stops serving at once
    return resp


@routes.route("/api/party/<token>/cover", methods=["GET"])
@_party_errors
def party_cover(token):
    entry, file_path = _party_entry_file(token)
    song_cover = FEATURE("music.cover_response") if classify_media_path(file_path) == "audio" else None
    if song_cover is not None:                  # without the music module a song has the gallery's thumbnail
        return song_cover(entry["root"], entry["path"], request.args.get("s"))
    cover = get_file_thumbnail(file_path, turn_of(entry["root"], entry["path"])[0])
    if not cover:
        return _party_json({"error": "no_cover"}, 404)
    resp = app.response_class(cover[1], mimetype=cover[0])
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


def _party_video(token):
    _, file_path = _party_entry_file(token)
    if classify_media_path(file_path) != "video":
        raise party.PartyError("bad_kind", "Not a video.")
    return file_path


@routes.route("/api/party/<token>/tracks", methods=["GET"])
@_party_errors
def party_tracks(token):
    return _tracks_list_response(_party_video(token))


@routes.route("/api/party/<token>/tracks/sub", methods=["GET"])
@_party_errors
def party_tracks_sub(token):
    return _tracks_sub_response(_party_video(token))


@routes.route("/api/party/<token>/tracks/audio", methods=["GET"])
@_party_errors
def party_tracks_audio(token):
    file_path = _party_video(token)
    if not _party_audio_slots.acquire(blocking=False):
        return _party_json({"error": "busy", "message": "Too many audio streams at once."}, 429)
    try:
        resp = app.make_response(_tracks_audio_response(file_path))
    except Exception:
        _party_audio_slots.release()
        raise
    resp.call_on_close(_party_audio_slots.release)
    return resp


def _party_page(name, status=200):
    resp = send_from_directory(WEB_DIR, name)
    resp.status_code = status
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Referrer-Policy"] = "no-referrer"      # the address is the invite
    return resp


@routes.route("/party/<token>", methods=["GET"])
def party_invite(token):
    user = get_authenticated_user()
    try:
        unit = PARTY.unit_of(token)
    except party.PartyError:
        return _party_page("party_gone.html", 404)
    # The watch and the music page are modules: without the page a room of its kind is still seen and heard here.
    if user and _page_there(PARTY_UNIT_PAGES[unit].lstrip("/")):
        return redirect(f"{PARTY_UNIT_PAGES[unit]}?party={quote(token, safe='')}")
    if request.args.get("signin") and not user:
        return login_redirect_for(_party_link(token))
    return _party_page("party.html")


def register(core):
    global FEATURE, PARTY_FILE, WEB_DIR, _site_url, _page_there
    core.bind(globals(), NAMES)
    FEATURE = core.get
    _site_url = getattr(core, "site_url", None) or (lambda name: "")              # an older server knows neither, and
    _page_there = getattr(core, "page_there", None) or (lambda name: True)        # has both pages
    PARTY_FILE = os.path.join(core.base_dir, "party_rooms.json")
    WEB_DIR = core.web_path()
    routes.attach(core.blueprint())
    core.on_restart_exit("watch together rooms", _party_shutdown)
    core.on_start(party_start)
