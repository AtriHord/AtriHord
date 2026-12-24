"""Harness: watch together (the optional module modules/party: its rooms.py and its server part).

    python tests/server_checks/party_check.py <staged server.py>

The module's source is taken from modules/party next to the staged server.py, else in $LIVE_DIR, else in the
repo this file is in. Its server/rooms.py is imported by path and run on a fake clock. The server part is
installed by module_manager into temp folders and loaded by module_host (both from next to the staged file) on
a Flask app of its own, with what server.py exports to it faked on a temp folder; the real send_media_file,
security headers, CSRF guard and restart write counter are loaded out of the staged file's AST. Nothing of the
live server is touched.
"""
import ast
import atexit
import importlib.util
import json
import os
import re
import sys
import tempfile
import threading
import time
import traceback
from functools import wraps
from urllib.parse import quote

sys.dont_write_bytecode = True      # no __pycache__ beside the module's source or the staged files

SERVER = sys.argv[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(SERVER)))
import module_host  # noqa: E402
import module_manager as mm  # noqa: E402

PLACES = [os.path.dirname(os.path.abspath(SERVER))]
if os.environ.get("LIVE_DIR"):
    PLACES.append(os.environ["LIVE_DIR"])
PLACES.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
MODULES_SRC = next((os.path.join(d, "modules") for d in PLACES
                    if os.path.isdir(os.path.join(d, "modules", "party"))), None)
if MODULES_SRC is None:
    sys.exit("FAIL no modules/party in " + ", ".join(PLACES))
PARTY_SRC = os.path.join(MODULES_SRC, "party")
_spec = importlib.util.spec_from_file_location("party_rooms", os.path.join(PARTY_SRC, "server", "rooms.py"))
party = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = party
_spec.loader.exec_module(party)

# What server.py exports to the module (its NAMES); the fakes are made in server_namespace().
EXPORTS = ("app", "DEFAULT_ROOT_ID", "PUBLIC_URL", "external_base_url", "get_authenticated_user", "root_visible_to",
           "resolve_media_path", "classify_media_path", "probe_media_details", "_is_hidden_or_partial", "turn_of",
           "send_media_file", "get_file_thumbnail", "_tracks_list_response",
           "_tracks_sub_response", "_tracks_audio_response", "login_redirect_for")

SRC = open(SERVER, encoding="utf-8").read()
FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  ({detail})"))
    if not cond:
        FAILS.append(name)


def refused(name, code, fn):
    try:
        fn()
    except party.PartyError as exc:
        check(name, exc.code == code, exc.code)
    else:
        check(name, False, "not refused")


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def item(path, kind="video", duration=100.0, root="open"):
    return {"root": root, "path": path, "kind": kind, "duration": duration, "title": path}


def version(rooms, token):
    return rooms.snapshot(token)["version"]


def do(rooms, token, key, user, cmd, **args):
    return rooms.command(token, key, user, cmd, args, version(rooms, token))


def unit_checks():
    clock = Clock()
    rooms = party.Rooms(clock=clock)
    refused("signed out cannot start a room", "sign_in", lambda: rooms.create(None, "watch"))
    refused("unknown unit", "bad_unit", lambda: rooms.create("ann", "cinema"))
    refused("a song does not play on the watch page", "bad_kind",
            lambda: rooms.create("ann", "watch", item=item("a.mp3", "audio")))

    token, host_id, host_key = rooms.create("ann", "watch", item=item("m1.mp4"), playing=True, pos=10)
    bob_id, bob_key = rooms.join(token, "bob")
    anon_id, anon_key = rooms.join(token, None)
    s = rooms.snapshot(token)
    check("room: host, three members, defaults",
          s["host"] == "ann" and len(s["members"]) == 3 and s["perms"] == party.DEFAULT_PERMS
          and s["members"][anon_id]["name"] == "Visitor 1" and s["members"][host_id]["host"], s)
    check("no member keys in a snapshot", host_key not in json.dumps(s) and bob_key not in json.dumps(s))
    check("path hidden unless the viewer may see the root", "path" not in s["now"], s["now"])
    s = rooms.snapshot(token, can_see=lambda root: root == "open", key=bob_key)
    check("path given to a viewer who sees the root; you = own id",
          s["now"]["path"] == "m1.mp4" and s["you"] == bob_id, s)

    clock.t += 5
    check("position derived from the clock", abs(party.position(rooms.snapshot(token), clock.t) - 15) < 0.01)

    # ---- permissions
    for cmd in ("play", "pause", "seek", "next", "play_now", "enqueue", "move", "remove",
                "set_perms", "set_host", "kick", "end"):
        refused(f"signed out cannot {cmd}", "view_only",
                lambda c=cmd: do(rooms, token, anon_key, None, c))
    for cmd in ("pause", "seek", "play_now", "enqueue", "remove", "set_perms", "end", "kick"):
        refused(f"member cannot {cmd} by default", "not_allowed",
                lambda c=cmd: do(rooms, token, bob_key, "bob", c, pos=1))
    refused("another user cannot use a member's key", "not_member",
            lambda: do(rooms, token, host_key, "bob", "pause"))
    refused("signed out cannot use the host's key", "not_member",
            lambda: do(rooms, token, host_key, None, "pause"))
    do(rooms, token, host_key, "ann", "set_perms", control=True)
    do(rooms, token, bob_key, "bob", "pause")
    s = rooms.snapshot(token)
    check("control allowed: member pauses at the current position",
          not s["clock"]["playing"] and abs(s["clock"]["pos"] - 15) < 0.01, s["clock"])
    refused("control does not allow queueing", "not_allowed",
            lambda: do(rooms, token, bob_key, "bob", "enqueue", items=[item("x.mp4")]))
    refused("set_perms wants booleans", "bad_request",
            lambda: do(rooms, token, host_key, "ann", "set_perms", queue="yes"))
    refused("unknown command", "bad_command", lambda: do(rooms, token, host_key, "ann", "explode"))
    refused("a command must be a name", "bad_command", lambda: do(rooms, token, host_key, "ann", ["end"]))

    # ---- versions
    v = version(rooms, token)
    refused("stale expected_version", "conflict",
            lambda: rooms.command(token, host_key, "ann", "seek", {"pos": 5}, v - 1))
    refused("missing expected_version", "conflict",
            lambda: rooms.command(token, host_key, "ann", "seek", {"pos": 5}))
    seq = rooms.snapshot(token)["seq"]
    rooms.heartbeat(token, bob_key, "bob", state="buffering", offset_s=-2.5)
    s = rooms.snapshot(token)
    check("a heartbeat pushes (seq) but does not move the version",
          s["seq"] > seq and s["version"] == v and s["members"][bob_id]["state"] == "buffering"
          and s["members"][bob_id]["offset_s"] == -2.5, s)
    seq = s["seq"]
    rooms.heartbeat(token, bob_key, "bob", state="buffering", offset_s=-2.55)
    check("a tiny lag change is not pushed", rooms.snapshot(token)["seq"] == seq)
    refused("a lag must be a number", "bad_request",
            lambda: rooms.heartbeat(token, bob_key, "bob", offset_s=float("nan")))

    # ---- queue
    do(rooms, token, host_key, "ann", "enqueue", items=[item("q1.mp4", duration=50), item("q2.mp4", duration=60)])
    do(rooms, token, host_key, "ann", "enqueue", items=[item("q0.mp4", duration=30)], index=0)
    q = rooms.snapshot(token)["queue"]
    check("enqueue, also at an index", [e["title"] for e in q] == ["q0.mp4", "q1.mp4", "q2.mp4"], q)
    do(rooms, token, host_key, "ann", "move", entry_id=q[2]["entry_id"], to=0)
    do(rooms, token, host_key, "ann", "remove", entry_id=q[0]["entry_id"])
    q = rooms.snapshot(token)["queue"]
    check("move and remove", [e["title"] for e in q] == ["q2.mp4", "q1.mp4"], q)
    refused("removing a missing entry", "no_entry",
            lambda: do(rooms, token, host_key, "ann", "remove", entry_id="nope"))
    refused("wrong kind in the queue", "bad_kind",
            lambda: do(rooms, token, host_key, "ann", "enqueue", items=[item("a.jpg", "image", None)]))
    refused("a queue has a limit", "bad_request",
            lambda: do(rooms, token, host_key, "ann", "enqueue",
                       items=[item("n.mp4")] * (party.MAX_ITEMS_PER_COMMAND + 1)))

    playing_id = rooms.snapshot(token)["now"]["entry_id"]
    check("current and queued entries are playable",
          rooms.playable_entry(token, playing_id)["path"] == "m1.mp4"
          and rooms.playable_entry(token, q[1]["entry_id"])["path"] == "q1.mp4")
    refused("other ids are not", "no_entry", lambda: rooms.playable_entry(token, "nope"))

    # ---- end of item: the server advances
    do(rooms, token, host_key, "ann", "seek", pos=95)
    do(rooms, token, host_key, "ann", "play")
    v = version(rooms, token)
    clock.t += 8
    s = rooms.snapshot(token)
    check("end of item: next one from the queue, started where the last ended",
          s["now"]["title"] == "q2.mp4" and s["version"] == v + 1 and abs(party.position(s, clock.t) - 3) < 0.01, s)
    refused("the finished item is no longer served", "no_entry", lambda: rooms.playable_entry(token, playing_id))
    clock.t += 200
    rooms.tick()
    s = rooms.snapshot(token)
    check("end of the queue: paused at the end of the last item",
          s["now"]["title"] == "q1.mp4" and not s["clock"]["playing"] and s["clock"]["pos"] == 50 and not s["queue"], s)
    _, host_key = rooms.join(token, "ann")      # 200 s of silence took everyone off the list
    refused("next with an empty queue", "queue_empty", lambda: do(rooms, token, host_key, "ann", "next"))

    # a fresh room for the rest
    token, host_id, host_key = rooms.create("ann", "watch", item=item("m1.mp4"), playing=True)
    bob_id, bob_key = rooms.join(token, "bob")
    anon_id, anon_key = rooms.join(token, None)
    do(rooms, token, host_key, "ann", "pause", pos=100)
    do(rooms, token, host_key, "ann", "play")
    check("play on a finished item starts over", rooms.snapshot(token)["clock"]["pos"] == 0)
    do(rooms, token, host_key, "ann", "play_now", item=item("now.mp4"), pos=7)
    s = rooms.snapshot(token)
    check("play_now with a new item", s["now"]["title"] == "now.mp4" and s["clock"]["pos"] == 7
          and s["clock"]["playing"], s)
    do(rooms, token, host_key, "ann", "enqueue", items=[item("a.mp4"), item("b.mp4")])
    q = rooms.snapshot(token)["queue"]
    do(rooms, token, host_key, "ann", "play_now", entry_id=q[1]["entry_id"])
    s = rooms.snapshot(token)
    check("play_now with a queued entry takes it out of the queue",
          s["now"]["title"] == "b.mp4" and [e["title"] for e in s["queue"]] == ["a.mp4"], s)
    do(rooms, token, host_key, "ann", "next")
    check("next", rooms.snapshot(token)["now"]["title"] == "a.mp4")

    # ---- host hand-over and kick
    refused("only a signed-in member can host", "bad_request",
            lambda: do(rooms, token, host_key, "ann", "set_host", member_id=anon_id))
    other, _, _ = rooms.create("bob", "watch")
    refused("one room per host per unit also on hand-over", "already_hosting",
            lambda: do(rooms, token, host_key, "ann", "set_host", member_id=bob_id))
    music, _, _ = rooms.create("bob", "music")
    check("one room per host per unit, not across units", rooms.unit_of(other) == "watch"
          and rooms.unit_of(music) == "music")
    other2, _, _ = rooms.create("bob", "watch")
    refused("a new room ends the old one", "gone", lambda: rooms.snapshot(other))
    check("hosted_by lists own rooms", sorted(r["unit"] for r in rooms.hosted_by("bob")) == ["music", "watch"])
    rooms.command(other2, rooms.join(other2, "bob")[1], "bob", "end", {}, version(rooms, other2))
    refused("end", "gone", lambda: rooms.snapshot(other2))
    do(rooms, token, host_key, "ann", "set_host", member_id=bob_id)
    s = rooms.snapshot(token)
    check("host handed over", s["host"] == "bob" and s["host_absent_since"] is None, s)
    refused("the old host is a member now", "not_allowed",
            lambda: do(rooms, token, host_key, "ann", "end"))
    do(rooms, token, bob_key, "bob", "kick", member_id=host_id)
    refused("a kicked user cannot rejoin", "kicked", lambda: rooms.join(token, "ann"))
    refused("a kicked member's key is dead", "not_member", lambda: rooms.touch(token, host_key, "ann"))
    refused("the host cannot be removed", "bad_request",
            lambda: do(rooms, token, bob_key, "bob", "kick", member_id=bob_id))
    do(rooms, token, bob_key, "bob", "kick", member_id=anon_id)
    check("a visitor can be removed", anon_id not in rooms.snapshot(token)["members"])
    refused("and is not seated again with the old key", "kicked",
            lambda: rooms.join(token, None, key=anon_key))

    # ---- rejoin, limits
    token, host_id, host_key = rooms.create("ann", "music")
    check("rejoining with the key keeps the seat", rooms.join(token, "ann", key=host_key) == (host_id, host_key))
    check("a key does not carry to another identity", rooms.join(token, None, key=host_key)[0] != host_id)
    for _ in range(party.MAX_VISITORS - 1):
        rooms.join(token, None)
    refused("visitor limit", "full", lambda: rooms.join(token, None))
    check("signed-in members still fit", bool(rooms.join(token, "bob")))
    for _ in range(party.MAX_STREAMS_PER_MEMBER):
        rooms.stream_open(token, host_key, "ann")
    refused("stream limit per member", "too_many_streams", lambda: rooms.stream_open(token, host_key, "ann"))


def gate_checks():
    """Starting together: playback waits for the members that said they can wait."""
    clock = Clock()
    rooms = party.Rooms(clock=clock)
    token, _, host = rooms.create("ann", "watch", item=item("m1.mp4"), gate=True)
    _, bob = rooms.join(token, "bob", gate=True)
    _, old = rooms.join(token, "cat")                      # an older page: never waited for
    now_clock = lambda: rooms.snapshot(token)["clock"]
    pos = lambda: party.position(rooms.snapshot(token), clock.t)
    beat = lambda key, user, wait: rooms.heartbeat(token, key, user, gate=True, ready=wait)

    do(rooms, token, host, "ann", "play")
    c = now_clock()
    check("play waits: start in the future, wait named",
          c["playing"] and c.get("wait") and c["at"] == clock.t + party.GATE_MAX_S, c)
    clock.t += 2
    check("the position holds while waiting", pos() == 0, pos())
    wait, ver = c["wait"], version(rooms, token)
    beat(host, "ann", wait)
    check("one of two ready: still waiting", now_clock().get("wait") == wait, now_clock())
    beat(bob, "bob", "other")
    check("ready for another wait does not count", now_clock().get("wait") == wait, now_clock())
    beat(bob, "bob", wait)
    c = now_clock()
    check("all ready: starts after the lead, version moves",
          "wait" not in c and c.get("lead") and abs(c["at"] - clock.t - party.START_LEAD_S) < 1e-6
          and version(rooms, token) > ver, c)
    rooms.command(token, host, "ann", "enqueue", {"items": [item("m9.mp4")]}, ver)
    check("a command sent just before the start is still accepted", len(rooms.snapshot(token)["queue"]) == 1)
    refused("... but an older one is not after that", "conflict",
            lambda: rooms.command(token, host, "ann", "pause", {}, ver))
    do(rooms, token, host, "ann", "remove", entry_id=rooms.snapshot(token)["queue"][0]["entry_id"])
    clock.t += party.START_LEAD_S + 3
    check("... and runs from there", abs(pos() - 3) < 1e-6, pos())

    do(rooms, token, host, "ann", "seek", pos=50)
    c = now_clock()
    check("a seek while playing waits again", c.get("wait") and c["wait"] != wait and c["pos"] == 50, c)
    clock.t += party.GATE_MAX_S + 1
    check("nobody ready: it starts at the time limit", "wait" not in now_clock() and abs(pos() - 51) < 1e-6,
          (now_clock(), pos()))

    do(rooms, token, host, "ann", "pause")
    check("pause does not wait", "wait" not in now_clock() and not now_clock()["playing"], now_clock())
    do(rooms, token, host, "ann", "seek", pos=10)
    check("a seek while paused does not wait", "wait" not in now_clock(), now_clock())
    do(rooms, token, host, "ann", "play")
    do(rooms, token, host, "ann", "play")
    c = now_clock()
    check("play again while waiting starts now",
          "wait" not in c and abs(c["at"] - clock.t - party.START_LEAD_S) < 1e-6, c)
    do(rooms, token, host, "ann", "pause")
    do(rooms, token, host, "ann", "play")
    beat(host, "ann", now_clock()["wait"])
    rooms.leave(token, bob, "bob")
    check("the one waited for leaves: starts", "wait" not in now_clock(), now_clock())

    do(rooms, token, host, "ann", "play_now", item=item("p.jpg", "video"))
    check("a new item waits", bool(now_clock().get("wait")), now_clock())
    do(rooms, token, host, "ann", "enqueue", items=[item("m2.mp4")])
    rooms.stream_open(token, host, "ann")                  # still connected when the item ends
    clock.t += party.GATE_MAX_S + 100.5
    c = now_clock()
    check("the next queued item waits too", c.get("wait") and pos() == 0, c)

    plain = party.Rooms(clock=clock)
    t2, _, k2 = plain.create("ann", "watch", item=item("m1.mp4"))
    do(plain, t2, k2, "ann", "play")
    c = plain.snapshot(t2)["clock"]
    check("no member that can wait: starts at once", "wait" not in c and c["at"] == clock.t, c)
    t3, _, k3 = plain.create("bea", "gallery", item=item("a.jpg", "image"), gate=True)
    do(plain, t3, k3, "bea", "play")
    check("a picture never waits", "wait" not in plain.snapshot(t3)["clock"])


def expiry_checks():
    clock = Clock()
    rooms = party.Rooms(clock=clock)
    token, _, host_key = rooms.create("ann", "watch", item=item("m1.mp4", duration=100000), playing=True)
    _, bob_key = rooms.join(token, "bob")
    rooms.stream_open(token, host_key, "ann")
    clock.t += 10 * 3600
    rooms.tick()
    check("an open stream keeps the host present", rooms.snapshot(token)["host_absent_since"] is None)
    rooms.stream_close(token, host_key)
    left = clock.t
    clock.t += party.PRESENCE_GRACE_S + 1
    rooms.tick()
    s = rooms.snapshot(token)
    check("host gone: timer from when they were last there",
          s["host_absent_since"] == left and s["expires_at"] == left + party.EXPIRY_S, s)
    clock.t += party.MEMBER_STALE_S
    rooms.tick()
    check("silent members leave the list", rooms.snapshot(token)["members"] == {})
    clock.t = left + party.EXPIRY_S - 5
    _, host_key = rooms.join(token, "ann")
    check("host back in time: timer reset", rooms.snapshot(token)["host_absent_since"] is None)
    rooms.leave(token, host_key, "ann")
    left = clock.t
    check("host leaving starts the timer at once", rooms.snapshot(token)["host_absent_since"] == left)
    clock.t = left + party.EXPIRY_S - 1
    _, bob_key = rooms.join(token, "bob")
    check("still there just before 3 h", bool(rooms.snapshot(token)))
    clock.t = left + party.EXPIRY_S
    refused("gone 3 h after the host left, members notwithstanding", "gone", lambda: rooms.snapshot(token))
    check("wait() reports gone", rooms.wait(token, bob_key, 0, 0.1) == "gone")

    # ---- polling counts as presence
    token, _, host_key = rooms.create("ann", "watch")
    for _ in range(20):
        clock.t += party.PRESENCE_GRACE_S - 1
        rooms.touch(token, host_key, "ann")
        rooms.tick()
    check("a polling host is present", rooms.snapshot(token)["host_absent_since"] is None)

    # ---- snapshot / restore
    clock = Clock()
    rooms = party.Rooms(clock=clock)
    token, host_id, host_key = rooms.create("ann", "watch", item=item("m1.mp4", duration=1000), playing=True)
    rooms.stream_open(token, host_key, "ann")
    idle_token, _, idle_key = rooms.create("bob", "watch")
    rooms.leave(idle_token, idle_key, "bob")
    idle_left = clock.t
    clock.t += 40
    rooms.stream_alive(token, host_key)
    data = json.loads(json.dumps(rooms.export()))
    saved = clock.t
    check("export: host who is here counts as gone from now",
          data["rooms"][token]["host_absent_since"] == saved
          and data["rooms"][idle_token]["host_absent_since"] == idle_left, data)

    clock.t += 600
    back = party.Rooms(clock=clock)
    check("both rooms restored", back.restore(data) == 2)
    s = back.snapshot(token)
    check("playback resumes where it was; downtime counts as host absence",
          abs(party.position(s, clock.t) - 40) < 0.01 and s["clock"]["playing"]
          and s["host_absent_since"] == saved and s["epoch"] != rooms.epoch, s)
    back.touch(token, host_key, "ann")
    check("the host's key still works after a restart; return resets the timer",
          back.snapshot(token)["host_absent_since"] is None)
    clock.t = idle_left + party.EXPIRY_S
    late = party.Rooms(clock=clock)
    late.restore(data)
    refused("a room whose 3 h ran out during the downtime is not restored", "gone",
            lambda: late.snapshot(idle_token))
    clock.t = saved + 2
    quick = party.Rooms(clock=clock)
    quick.restore(data)
    quick.tick()
    check("restored members are not dropped before they can reconnect",
          host_id in quick.snapshot(token)["members"])
    check("a broken record is skipped", party.Rooms(clock=clock).restore(
        {"rooms": {"x": {"unit": "watch"}, "y": None}}) == 0)

    # ---- waiting
    rooms = party.Rooms()
    token, _, key = rooms.create("ann", "watch", item=item("m1.mp4"))
    seq = rooms.snapshot(token)["seq"]
    check("wait times out", rooms.wait(token, key, seq, 0.05) == "idle")
    got = []
    t = threading.Thread(target=lambda: got.append(rooms.wait(token, key, seq, 5)), daemon=True)
    t.start()
    time.sleep(0.1)
    do(rooms, token, key, "ann", "play")
    t.join(2)
    check("a command wakes the streams", got == ["changed"], got)
    seq = rooms.snapshot(token)["seq"]
    t = threading.Thread(target=lambda: got.append(rooms.wait(token, key, seq, 5)), daemon=True)
    t.start()
    time.sleep(0.1)
    rooms.close()
    t.join(2)
    check("closing ends the waits", got[-1] == "closing", got)


# ---------------------------------------------------------------------------------- the module's server part

def server_namespace(tmp):
    """A Flask app of its own with server.py's real helpers on it, and fakes for the rest of what it exports."""
    from flask import Flask, Response, jsonify, redirect, request, send_file, send_from_directory

    media = os.path.join(tmp, "media")
    hidden = os.path.join(tmp, "private")
    os.makedirs(os.path.join(media, ".secret"))
    os.makedirs(hidden)
    for path, body in ((os.path.join(media, "clip.mp4"), b"0123456789" * 100),
                       (os.path.join(media, "song.mp3"), b"mp3"),
                       (os.path.join(media, "page.html"), b"<script>1</script>"),
                       (os.path.join(media, ".secret", "x.mp4"), b"x"),
                       (os.path.join(hidden, "admin.mp4"), b"admin only")):
        with open(path, "wb") as fh:
            fh.write(body)
    roots = {"downloads": media, "private": hidden}
    users = {"ann": {"username": "ann", "role": "admin"}, "gus": {"username": "gus", "role": "guest"}}

    def get_authenticated_user():
        return users.get(request.headers.get("Remote-User", ""))

    def root_visible_to(user, root_id):
        return root_id in roots and (user is None or user["role"] == "admin" or root_id != "private")

    def resolve_media_path(root_id, rel):
        base = roots.get(root_id or "downloads")
        if not base:
            return None
        target = os.path.abspath(os.path.join(base, (rel or "").strip("/")))
        return target if target == base or target.startswith(base + os.sep) else None

    def classify_media_path(path):
        return {".mp4": "video", ".mp3": "audio", ".jpg": "image"}.get(os.path.splitext(path)[1], "other")

    probed = []

    def probe_media_details(path):
        probed.append(path)
        return {"duration": 120.0}

    exit_hooks = []

    class Restart:
        def on_exit(self, name, fn):
            exit_hooks.append((name, fn))

    # what the entry's picture and tracks call into, as fakes that say what they got
    asked = []

    def music_cover_response(root_id, rel_path, want):
        asked.append(("song cover", root_id, rel_path, want))
        return Response(b"cover", mimetype="image/webp")

    def get_file_thumbnail(path, turn=0):
        asked.append(("thumbnail", path, turn))
        return ("image/jpeg", b"thumb")

    def tracks_response(what):
        def answer(path):
            asked.append((what, path))
            if what == "audio" and request.args.get("n") == "9":
                return jsonify({"error": "no such audio track"}), 404
            return Response(iter([what.encode()]), mimetype="text/plain")
        return answer

    app = Flask("party_check")
    ns = {"__name__": "party_helpers", "app": app, "os": os, "json": json, "time": time, "threading": threading,
          "wraps": wraps, "Response": Response, "jsonify": jsonify, "request": request, "redirect": redirect,
          "send_file": send_file, "send_from_directory": send_from_directory,
          "DEFAULT_ROOT_ID": "downloads", "PUBLIC_URL": "https://media.example.org", "RESTART": Restart(),
          "external_base_url": lambda: "http://localhost", "get_authenticated_user": get_authenticated_user,
          "root_visible_to": root_visible_to, "resolve_media_path": resolve_media_path,
          "classify_media_path": classify_media_path, "probe_media_details": probe_media_details,
          "_is_hidden_or_partial": lambda n: n.startswith(".") or n.endswith(".part"),
          "turn_of": lambda root, rel: (90 if rel == "clip.mp4" else 0, 0, None),
          "quote": quote, "asked": asked, "music_cover_response": music_cover_response,
          "get_file_thumbnail": get_file_thumbnail, "_tracks_list_response": tracks_response("list"),
          "_tracks_sub_response": tracks_response("sub"), "_tracks_audio_response": tracks_response("audio"),
          "login_redirect_for": lambda url: redirect("https://auth.example.org/?rd=" + quote(url, safe="")),
          "playable_media_path": lambda p: (p, None), "_restart_writes": {"n": 0},
          "_restart_writes_lock": threading.Lock()}
    wanted = {"send_media_file", "reject_cross_site_writes", "add_security_headers", "_restart_count_write",
              "_restart_uncount_write"}
    nodes = [n for n in ast.parse(SRC).body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    check("server helpers found", {n.name for n in nodes} == wanted, [n.name for n in nodes])
    exec(compile(ast.Module(body=nodes, type_ignores=[]), SERVER, "exec"), ns)
    return ns, probed, exit_hooks


def load_party(ns, base_dir):
    """What server.py does at its end, with every module folder under base_dir: put the module in place and load
    its server part onto ns["app"]. The first call for a base_dir installs it (it waits, having server code); a
    later one is the next process, which finds it in place. Returns the host and the module object."""
    mm.INSTALL_DIR = os.path.join(base_dir, "web", "js", "modules")
    mm.PREVIOUS_DIR = os.path.join(mm.INSTALL_DIR, ".previous")
    mm.REMOVED_DIR = os.path.join(mm.INSTALL_DIR, ".removed")
    mm.SERVER_INSTALL_DIR = os.path.join(base_dir, "server_modules")
    if not mm.server_installed().get("party"):
        mm.install_local("party", source_dir=MODULES_SRC)
    for name in [n for n in sys.modules if n.split(".")[0] == "atri_module_party"]:
        del sys.modules[name]                   # a new process imports it afresh
    log = []
    host = module_host.Host(ns["app"], base_dir, exports={n: ns[n] for n in EXPORTS}, restart=ns["RESTART"],
                            log=log.append, cache_s=0)
    host.provided["music.cover_response"] = ns["music_cover_response"]        # the music page's
    host.load_all()
    check("the module is installed and running", host.running("party"), log)
    return host, sys.modules["atri_module_party"]


def events(resp):
    """(event, data) from a streaming test response, one at a time."""
    it = iter(resp.response)
    while True:
        try:
            chunk = next(it)
        except StopIteration:
            return
        chunk = chunk.decode() if isinstance(chunk, bytes) else chunk
        fields = dict(line.split(": ", 1) for line in chunk.strip().split("\n") if ": " in line)
        if "event" in fields:
            yield fields["event"], json.loads(fields["data"])


def server_checks(tmp):
    ns, probed, exit_hooks = server_namespace(tmp)
    app = ns["app"]
    host, module = load_party(ns, tmp)
    module.PARTY_KEEPALIVE_S = 0.2
    ann = {"Remote-User": "ann"}
    gus = {"Remote-User": "gus"}
    c = app.test_client()

    r = c.post("/api/party", json={"unit": "watch"})
    check("create needs a sign-in", r.status_code == 401, r.status_code)
    r = c.post("/api/party", json={"unit": "watch"}, headers=dict(ann, Origin="https://evil.example"))
    check("cross-site create refused", r.status_code == 403, r.status_code)
    r = c.post("/api/party", headers=gus, json={"unit": "watch", "item": {"root": "private", "path": "admin.mp4"}})
    check("a guest cannot pull a hidden root in", r.status_code == 403, (r.status_code, r.data))
    for bad in ("../private/admin.mp4", ".secret/x.mp4", "missing.mp4"):
        r = c.post("/api/party", headers=ann, json={"unit": "watch", "item": {"path": bad}})
        check(f"item {bad} refused", r.status_code == 404, (r.status_code, r.data))
    r = c.post("/api/party", headers=ann, json={"unit": "watch", "item": {"path": "page.html"}})
    check("only media files", r.status_code == 400 and r.get_json()["error"] == "bad_kind", r.data)

    r = c.post("/api/party", headers=ann, json={
        "unit": "watch", "client": "flat", "item": {"root": "private", "path": "admin.mp4"},
        "queue": [{"path": "clip.mp4", "title": "Clip"}], "playing": True, "pos": 3})
    d = r.get_json()
    check("room created", r.status_code == 201 and d["link"] == "https://media.example.org/party/" + d["token"]
          and d["room"]["now"]["duration"] == 120.0 and d["room"]["now"]["path"] == "admin.mp4"
          and d["server_time"] and r.headers["Cache-Control"] == "no-store", d)
    token, hkey = d["token"], d["key"]
    base = "/api/party/" + token
    check("own rooms listed", c.get("/api/party", headers=ann).get_json()["rooms"][0]["token"] == token)
    check("others see no list", c.get("/api/party", headers=gus).get_json()["rooms"] == []
          and c.get("/api/party").status_code == 401)

    check("wrong token", c.get("/api/party/nope").status_code == 404
          and c.post("/api/party/nope/join", json={}).status_code == 404
          and c.get("/api/party/nope/file?entry=x").status_code == 404)
    v = c.post(base + "/join", json={"client": "flat"}).get_json()
    check("signed out joins view-only", v["signed_in"] is False and "path" not in v["room"]["now"]
          and v["room"]["now"]["title"] == "admin", v)
    vkey = v["key"]
    g = c.post(base + "/join", headers=gus, json={"client": "vr"}).get_json()
    gkey = g["key"]
    check("a guest sees the entry but not where it lives; sees paths of own roots",
          "path" not in g["room"]["now"] and g["room"]["queue"][0]["path"] == "clip.mp4", g["room"])

    now_id = g["room"]["now"]["entry_id"]
    r = c.get(base + "/file?entry=" + now_id)
    check("file served to a link holder, hidden root included", r.status_code == 200 and r.data == b"admin only",
          r.status_code)
    csp = r.headers.get("Content-Security-Policy", "")
    check("file has the library files' security headers",
          csp.startswith("sandbox;") and r.headers["X-Content-Type-Options"] == "nosniff"
          and r.headers["Cache-Control"] == "private, no-cache" and csp == module.PARTY_FILE_CSP
          and '"%s"' % module.PARTY_FILE_CSP in SRC, dict(r.headers))
    r.close()
    qid = g["room"]["queue"][0]["entry_id"]
    r = c.get(base + "/file?entry=" + qid, headers={"Range": "bytes=0-3"})
    check("queued entry served, with ranges", r.status_code == 206 and r.data == b"0123", (r.status_code, r.data))
    r.close()
    check("no other file", c.get(base + "/file?entry=zz").status_code == 404
          and c.get(base + "/file?path=clip.mp4").status_code == 404)

    ver = g["room"]["version"]
    r = c.post(base + "/command", json={"key": vkey, "cmd": "pause", "expected_version": ver})
    check("signed out cannot command", r.status_code == 403 and r.get_json()["error"] == "view_only", r.data)
    before = len(probed)
    r = c.post(base + "/command", headers=gus, json={"key": gkey, "cmd": "enqueue", "expected_version": ver,
                                                     "args": {"items": [{"path": "song.mp3"}]}})
    check("no permission: refused before any file is looked at", r.status_code == 403 and len(probed) == before,
          (r.data, probed))
    r = c.post(base + "/command", headers=ann, json={"key": hkey, "cmd": "set_perms", "expected_version": ver,
                                                     "args": {"queue": True, "play_now": True}})
    check("host sets permissions", r.status_code == 200 and r.get_json()["room"]["perms"]["queue"], r.data)
    r = c.post(base + "/command", headers=gus, json={"key": gkey, "cmd": "enqueue", "expected_version": ver,
                                                     "args": {"items": [{"path": "clip.mp4"}]}})
    check("stale version answers 409 with the room", r.status_code == 409 and r.get_json()["room"]["version"] > ver,
          r.data)
    ver = r.get_json()["room"]["version"]
    r = c.post(base + "/command", headers=gus, json={
        "key": gkey, "cmd": "play_now", "expected_version": ver,
        "args": {"item": {"root": "private", "path": "admin.mp4"}}})
    check("play_now cannot pull a hidden root in either", r.status_code == 403
          and r.get_json()["error"] == "forbidden", r.data)
    r = c.post(base + "/command", headers=gus, json={"key": gkey, "cmd": "enqueue", "expected_version": ver,
                                                     "args": {"items": [{"path": "clip.mp4"}]}})
    check("allowed member queues", r.status_code == 200 and len(r.get_json()["room"]["queue"]) == 2, r.data)

    r = c.post(base + "/heartbeat", json={"key": vkey, "state": "buffering", "offset_s": -4})
    check("heartbeat from a visitor", r.status_code == 200 and r.get_json()["server_time"], r.data)
    d = c.get(base + "?m=" + vkey).get_json()
    check("snapshot for polling", d["room"]["members"][d["room"]["you"]]["state"] == "buffering", d)
    check("snapshot with a wrong key", c.get(base + "?m=wrong").status_code == 403)

    # ---- event stream
    check("stream with a wrong key", c.get(base + "/events?m=wrong").status_code == 403)
    resp = c.get(base + "/events?m=" + vkey)
    check("event stream headers", resp.mimetype == "text/event-stream"
          and resp.headers["X-Accel-Buffering"] == "no" and resp.headers["Cache-Control"] == "no-store",
          dict(resp.headers))
    ev = events(resp)
    name, data = next(ev)
    check("first event: the full room, with server time",
          name == "state" and data["server_time"] and "path" not in data["room"]["now"], (name, data))
    check("an open event stream does not count as a write", ns["_restart_writes"]["n"] == 0, ns["_restart_writes"])
    name, data = next(ev)
    while name == "members":
        name, data = next(ev)
    check("quiet room: ping", name == "ping" and data["server_time"], (name, data))
    c.post(base + "/heartbeat", headers=gus, json={"key": gkey, "state": "playing"})
    name, data = next(ev)
    while name == "ping":
        name, data = next(ev)
    check("member change: members event", name == "members" and "members" in data, (name, data))
    ver = data["version"]
    c.post(base + "/command", headers=ann, json={"key": hkey, "cmd": "seek", "args": {"pos": 30},
                                                 "expected_version": ver})
    name, data = next(ev)
    while name != "state":
        name, data = next(ev)
    check("a command is pushed", data["room"]["clock"]["pos"] == 30, data)
    vid = data["room"]["you"]
    c.post(base + "/command", headers=ann, json={"key": hkey, "cmd": "kick", "args": {"member_id": vid},
                                                 "expected_version": data["room"]["version"]})
    left = [x for x in ev]
    check("a removed member's stream ends with bye", left and left[-1][0] == "bye"
          and left[-1][1]["reason"] == "removed", left)
    resp.close()

    # ---- leave, shutdown, restore
    check("leave", c.post(base + "/leave", headers=gus, json={"key": gkey}).status_code == 200
          and c.post(base + "/heartbeat", headers=gus, json={"key": gkey}).status_code == 403)
    upkeep = lambda: [t for t in threading.enumerate() if t.name == "party"]
    check("nothing runs before the server starts", not upkeep(), upkeep())
    host.start()
    atexit.unregister(module._party_save)       # the temp folder is gone by then
    started = upkeep()
    check("the server's start runs party_start", len(started) == 1, started)
    check("registered with the safe restart", [n for n, _ in exit_hooks] == ["watch together rooms"], exit_hooks)
    resp = c.get(base + "/events?m=" + hkey, headers=ann)
    ev = events(resp)
    next(ev)
    ended = []
    t = threading.Thread(target=lambda: ended.append(list(ev)), daemon=True)
    t.start()
    time.sleep(0.1)
    exit_hooks[0][1]()
    t.join(3)
    check("shutdown ends the streams without a bye",
          ended and not any(n == "bye" for n, _ in ended[0]), ended)
    resp.close()
    with open(module.PARTY_FILE, encoding="utf-8") as fh:
        saved = json.load(fh)
    check("rooms written on shutdown", token in saved["rooms"], saved)
    for t in started:
        t.join(3)                               # it ends with the shutdown; gone before the temp folder is
    ns2, _, _ = server_namespace(os.path.join(tmp, "second"))
    _, module2 = load_party(ns2, tmp)           # the same base_dir: it reads the same party_rooms.json
    module2._party_load()
    r = ns2["app"].test_client().get("/api/party/" + token)
    check("the next process has the room", r.status_code == 200 and r.get_json()["room"]["clock"]["pos"] >= 30,
          r.data)


def invite_checks(tmp):
    """The invite link's page, and what a signed-out holder gets about the room's entries."""
    ns, _, _ = server_namespace(tmp)
    app, asked = ns["app"], ns["asked"]
    host, module = load_party(ns, tmp)
    # the two pages, replaced in the installed (temp) copy by ones that say which was sent
    for name in ("party.html", "party_gone.html"):
        with open(os.path.join(mm.INSTALL_DIR, "party", name), "w", encoding="utf-8") as fh:
            fh.write("<!-- %s -->" % name)
    for name in ("watch.html", "music.html", "media.html"):
        with open(os.path.join(tmp, "web", name), "w", encoding="utf-8") as fh:
            fh.write(name)
    ann = {"Remote-User": "ann"}
    c = app.test_client()

    def page(resp, name):
        data = resp.data
        resp.close()
        return name.encode() in data

    r = c.get("/party/nope")
    check("unknown link: the expired page", r.status_code == 404 and r.headers["Cache-Control"] == "no-store"
          and page(r, "party_gone.html"), r.status_code)
    r = c.get("/party/nope", headers=ann)
    check("unknown link, signed in: the expired page too", r.status_code == 404 and page(r, "party_gone.html"),
          r.status_code)

    made = {}
    for unit, home in (("watch", "/watch.html"), ("music", "/music.html"), ("gallery", "/media.html")):
        d = c.post("/api/party", headers=ann, json={"unit": unit, "item": {"path": "clip.mp4"}}).get_json()
        made[unit] = d
        r = c.get("/party/" + d["token"], headers=ann)
        check(f"signed in: sent to the {unit} page with the room",
              r.status_code == 302 and r.headers["Location"].endswith(home + "?party=" + d["token"]),
              (r.status_code, r.headers.get("Location")))
    os.remove(os.path.join(tmp, "web", "watch.html"))
    link = "/party/" + made["watch"]["token"]
    for query in ("", "?signin=1"):
        r = c.get(link + query, headers=ann)
        check("the watch page is not on this server: signed in, the room is shown here" + query, r.status_code == 200 and page(r, "party.html"),
              (r.status_code, r.headers.get("Location")))
    check("... the others are still sent to theirs", c.get("/party/" + made["music"]["token"], headers=ann).status_code == 302)
    kept, module._site_url = module._site_url, lambda unit: {"watch": "https://films.example.net"}.get(unit, "")
    links = [c.get("/api/party/" + made[unit]["token"], headers=ann).get_json()["link"] for unit in ("watch", "music")]
    check("an invite is on the site's own address when it has one", links == ["https://films.example.net" + link,
          "https://media.example.org/party/" + made["music"]["token"]], links)
    module._site_url = kept
    check("... else on the main one", c.get("/api/party/" + made["watch"]["token"], headers=ann).get_json()["link"] == "https://media.example.org" + link)
    token = made["gallery"]["token"]
    r = c.get("/party/" + token)
    check("signed out: the view-only page, the invite not passed on",
          r.status_code == 200 and r.headers["Referrer-Policy"] == "no-referrer"
          and r.headers["Cache-Control"] == "no-store" and page(r, "party.html"), (r.status_code, r.headers))
    r = c.get("/party/" + token + "?signin=1")
    check("sign in comes back to the link", r.status_code == 302
          and r.headers["Location"].startswith("https://auth.example.org/")
          and quote("https://media.example.org/party/" + token, safe="") in r.headers["Location"], r.headers)

    d = made["gallery"]
    base, hkey = "/api/party/" + token, d["key"]
    r = c.post(base + "/command", headers=ann, json={
        "key": hkey, "cmd": "enqueue", "expected_version": d["room"]["version"],
        "args": {"items": [{"path": "song.mp3"}]}})
    v = c.post(base + "/join", json={}).get_json()["room"]
    video, song = v["now"], v["queue"][0]
    check("a turned video says so, without saying where it is",
          video["rotate"] == 90 and song["rotate"] == 0 and "path" not in video, v["now"])

    del asked[:]
    r = c.get(base + "/cover?entry=" + song["entry_id"] + "&s=96")
    check("a song's cover", r.status_code == 200 and r.data == b"cover"
          and asked == [("song cover", "downloads", "song.mp3", "96")], (r.status_code, asked))
    r.close()
    del asked[:]
    song_cover = host.provided.pop("music.cover_response")
    r = c.get(base + "/cover?entry=" + song["entry_id"] + "&s=96")
    check("... without the music module, its thumbnail", r.status_code == 200 and r.data == b"thumb"
          and [a[0] for a in asked] == ["thumbnail"], (r.status_code, asked))
    r.close()
    host.provided["music.cover_response"] = song_cover
    del asked[:]
    r = c.get(base + "/cover?entry=" + video["entry_id"])
    check("a video's thumbnail, turned, not cached by others",
          r.data == b"thumb" and asked[0][0] == "thumbnail" and asked[0][2] == 90
          and r.headers["Cache-Control"].startswith("private"), (r.data, asked))
    check("no cover or tracks for something not in the room",
          all(c.get(base + path + "?entry=zz").status_code == 404
              for path in ("/cover", "/tracks", "/tracks/sub", "/tracks/audio")))
    check("nor under a wrong link",
          all(c.get("/api/party/nope" + path + "?entry=" + video["entry_id"]).status_code == 404
              for path in ("/cover", "/tracks", "/tracks/sub", "/tracks/audio")))
    check("tracks are for videos", c.get(base + "/tracks?entry=" + song["entry_id"]).status_code == 400)
    del asked[:]
    for path, what in (("/tracks", "list"), ("/tracks/sub", "sub"), ("/tracks/audio", "audio")):
        r = c.get(base + path + "?entry=" + video["entry_id"] + "&path=../../private/admin.mp4")
        check(f"{path}: the room's file, whatever else is asked",
              r.status_code == 200 and asked[-1][0] == what and asked[-1][1].endswith("clip.mp4")
              and "private" not in asked[-1][1], (r.status_code, asked[-1:]))
        r.close()

    url = base + "/tracks/audio?entry=" + video["entry_id"]
    open_ones = [c.get(url) for _ in range(module.PARTY_AUDIO_STREAMS)]
    r = c.get(url)
    check("audio streams are capped", r.status_code == 429, r.status_code)
    for resp in open_ones:
        resp.close()
    r = c.get(url)
    check("a closed stream frees its place", r.status_code == 200, r.status_code)
    r.close()
    for _ in range(module.PARTY_AUDIO_STREAMS + 1):
        c.get(url + "&n=9").close()
    r = c.get(url)
    check("a refused request holds no place", r.status_code == 200, r.status_code)
    r.close()

    ver = c.get(base + "?m=" + hkey, headers=ann).get_json()["room"]["version"]
    c.post(base + "/command", headers=ann, json={"key": hkey, "cmd": "end", "expected_version": ver})
    r = c.get("/party/" + token)
    check("an ended room: the expired page, and nothing served",
          r.status_code == 404 and page(r, "party_gone.html")
          and c.get(base + "/cover?entry=" + video["entry_id"]).status_code == 404, r.status_code)


def asset_checks():
    """Everything the signed-out pages load is open to them (only /api/public/ and /api/party/ are open without
    a session): the module's own files through its "public" list, the rest through PUBLIC_SHARE_ASSETS. The
    signed-in pages take the module's files through their slots."""
    with open(os.path.join(PARTY_SRC, "module.json"), encoding="utf-8") as fh:
        manifest = json.load(fh)
    public = manifest.get("public", [])
    allowed = None
    for node in ast.parse(SRC).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "PUBLIC_SHARE_ASSETS":
            allowed = ast.literal_eval(node.value)
    prefix, own = "/api/public/assets/", "/api/public/assets/js/modules/party/"
    loads = {}
    for name in ("party.html", "party_gone.html"):
        with open(os.path.join(PARTY_SRC, name), encoding="utf-8") as fh:
            loads[name] = re.findall(r'<(?:script|link)[^>]*?(?:src|href)="([^"]+)"', fh.read())
    every = [u for refs in loads.values() for u in refs]
    mine = {u[len(own):] for u in every if u.startswith(own)}
    check("the module's public list is exactly what the two pages load of it", mine and mine == set(public),
          (sorted(mine), public))
    others = [u[len(prefix):] for u in every if u.startswith(prefix) and not u.startswith(own)]
    check("the other public assets of the two pages are on the server's list",
          others and all(u in allowed for u in others), others)
    pages = ("media.html", "music.html", "watch.html")
    check("module.json puts the module into the three pages", set(manifest.get("pages", {})) == set(pages),
          manifest.get("pages"))

    web = os.path.join(os.path.dirname(os.path.abspath(SERVER)), "web_files")
    if not os.path.isdir(web):
        print("SKIP asset checks: no web_files next to the staged server.py")
        return

    def exists(url):
        if url.startswith(own):
            rel = url[len(own):]
            return rel in public and os.path.isfile(os.path.join(PARTY_SRC, rel))
        rel = url[len(prefix):]
        return url.startswith(prefix) and rel in allowed and os.path.isfile(os.path.join(web, rel))

    for name, refs in loads.items():
        bad = [u for u in refs if not exists(u)]
        check(f"{name} loads only public assets that exist", refs and not bad, bad or refs)
    for page in pages:
        path = os.path.join(web, page)
        if not os.path.isfile(path):            # the page of a module
            path = os.path.join(MODULES_SRC, page[:-len(".html")], page)
        with open(path, encoding="utf-8") as fh:
            html = fh.read()
        check(f"{page} has no party tags of its own", "/js/party" not in html and "/css/party" not in html)
        slots = manifest.get("pages", {}).get(page, {})
        check(f"{page} has the slots the module fills",
              "<!--modules:head-->" in html
              and ("<!--modules:before-->" in html or "<!--modules:after-->" in html)
              and all("<!--modules:%s-->" % slot in html for slot in slots), sorted(slots))


try:
    unit_checks()
    expiry_checks()
    gate_checks()
    with tempfile.TemporaryDirectory() as tmpdir:
        server_checks(os.path.realpath(tmpdir))
    with tempfile.TemporaryDirectory() as tmpdir:
        invite_checks(os.path.realpath(tmpdir))
    asset_checks()
except Exception:
    traceback.print_exc()
    FAILS.append("exception")
    print("FAIL exception")

print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
sys.exit(1 if FAILS else 0)
