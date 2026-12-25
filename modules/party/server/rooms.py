"""Watch together: the rooms themselves - no Flask, no media library.

The module's server part (__init__.py next to this file) turns requests into calls on one Rooms object;
party.js of the module is the client. Plan: WATCH_TOGETHER_PLAN.md. Check: tests/server_checks/party_check.py.

A room belongs to one unit ("watch", "music", "gallery") and is reached only through its invite token.
It holds what is on (`now`), a queue, a clock {playing, pos, at, rate} in server time and three
room-wide permissions for signed-in members. Signed-out members only look. The host may do everything.

Starting together: when playback starts or jumps (play, seek, a new item), the clock's `at` is put in
the future and `wait` names that wait. Clients load, then report ready=<wait> in a heartbeat; once all
who can wait have, `at` becomes now + START_LEAD_S. Nobody has to act after GATE_MAX_S: `at` arrives.
Members that did not say they can wait (older pages) are never waited for.

Two counters:
  version  what is played: now, clock, queue, perms, host. Commands name the one they saw
           (expected_version) and are refused when it has moved on.
  seq      anything a client shows, members included; event streams wait on it.

A member has a public id (shown to everyone) and a key (known only to that client): requests are made
with the key, host commands about a member name the id.

The host is "absent" while none of their clients has an open event stream or has been heard from in the
last PRESENCE_GRACE_S. A room whose host has been absent for EXPIRY_S is gone. The times are wall-clock
and survive a snapshot, so server downtime counts; playback, by contrast, resumes where it was.
"""
import math
import secrets
import threading
import time

UNITS = ("watch", "music", "gallery")
UNIT_KINDS = {"watch": ("video",), "music": ("audio", "video"), "gallery": ("image", "video", "audio")}

EXPIRY_S = 3 * 3600
PRESENCE_GRACE_S = 30.0        # a polling client counts as connected this long after its last request
MEMBER_STALE_S = 120.0         # then it is taken off the member list
MAX_QUEUE = 500
MAX_ITEMS_PER_COMMAND = 100
MAX_MEMBERS = 64
MAX_VISITORS = 32              # of which signed out
MAX_STREAMS_PER_MEMBER = 4
OFFSET_STEP_S = 0.25           # a smaller change in a member's lag is not worth a push
GATE_MAX_S = 8.0               # the longest a start waits for a member that is still loading
START_LEAD_S = 0.4             # from "everyone is ready" to the start, so the word gets there in time

PERMS = ("control", "queue", "play_now")
DEFAULT_PERMS = {"control": False, "queue": False, "play_now": False}
MEMBER_STATES = ("playing", "paused", "buffering")
CLIENTS = ("flat", "vr")

# command -> permission a signed-in member needs ("host": only the host)
COMMAND_PERMS = {
    "play": "control", "pause": "control", "seek": "control", "next": "control",
    "play_now": "play_now",
    "enqueue": "queue", "move": "queue", "remove": "queue",
    "set_perms": "host", "set_host": "host", "kick": "host", "end": "host",
}


class PartyError(Exception):
    def __init__(self, code, message="", status=400):
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.status = status


def _gone():
    return PartyError("gone", "This room does not exist (any more).", 404)


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise PartyError("bad_request", name + " must be a number")
    return float(value)


def _make_entry(item, added_by):
    """A queue entry from what the server resolved: {root, path, kind, title, duration}."""
    duration = item.get("duration")
    if not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0 \
            or item.get("kind") == "image":
        duration = None
    return {"entry_id": secrets.token_hex(6), "root": item["root"], "path": item["path"],
            "kind": item["kind"], "title": str(item.get("title") or "")[:300],
            "duration": duration, "rotate": item.get("rotate") or 0, "added_by": added_by}


def position(room, now):
    """Where the room is in its current item, in seconds."""
    clock = room["clock"]
    pos = clock["pos"]
    if clock["playing"]:
        pos += max(0.0, now - clock["at"]) * clock["rate"]
    duration = (room["now"] or {}).get("duration")
    if duration:
        pos = min(pos, duration)
    return max(0.0, pos)


class Rooms:
    """All rooms of the server. Every public method takes the lock; wait() blocks on it."""

    def __init__(self, clock=time.time):
        self._clock = clock
        self._cv = threading.Condition(threading.RLock())
        self._rooms = {}                      # invite token -> room
        self.epoch = secrets.token_hex(4)     # new per process: clients then forget the seq they had
        self.closing = False
        self.dirty = False                    # something worth writing to disk changed

    # ------------------------------------------------------------------ internals (lock held)
    def _changed(self, room, state=True, save=True):
        room["seq"] += 1
        if state:
            room["version"] += 1
            room.pop("before_release", None)
        if save:
            self.dirty = True
        self._cv.notify_all()

    def _drop(self, token):
        if self._rooms.pop(token, None) is not None:
            self.dirty = True
            self._cv.notify_all()

    def _host_present(self, room, now):
        return any(m["user"] == room["host"] and (m["streams"] > 0 or now - m["last_seen"] <= PRESENCE_GRACE_S)
                   for m in room["members"].values())

    def _presence(self, room, now):
        """Starts or stops the host-absence timer."""
        if self._host_present(room, now):
            if room["host_absent_since"] is not None:
                room["host_absent_since"] = None
                self._changed(room, state=False)
        elif room["host_absent_since"] is None:
            seen = [m["last_seen"] for m in room["members"].values() if m["user"] == room["host"]]
            room["host_absent_since"] = min(now, max(seen)) if seen else now
            self._changed(room, state=False)

    def _can_wait(self, room, now):
        return [m for m in room["members"].values()
                if m.get("gate") and (m["streams"] > 0 or now - m["last_seen"] <= PRESENCE_GRACE_S)]

    def _gate(self, room, now):
        """The clock has just been set to play: hold it until the members have loaded."""
        if (room["now"] or {}).get("kind") in (None, "image") or not self._can_wait(room, now):
            return
        room["clock"] = dict(room["clock"], at=now + GATE_MAX_S, wait=secrets.token_hex(4))

    def _release(self, room, now):
        """Everyone is here."""
        clock = {k: v for k, v in room["clock"].items() if k != "wait"}
        room["clock"] = dict(clock, at=min(clock["at"], now + START_LEAD_S), lead=True)
        seen = room["version"]
        self._changed(room)
        # Nothing anyone chose has changed: a command sent just before this is still good.
        room["before_release"] = seen

    def _check_gate(self, room, now):
        wait = room["clock"].get("wait")
        if wait is None:
            return
        if now >= room["clock"]["at"]:                # timed out: it is playing already
            del room["clock"]["wait"]
        elif all(m.get("ready") == wait for m in self._can_wait(room, now)):
            self._release(room, now)

    def _advance(self, room, now):
        """End of item: the server moves on by itself, so a room runs on while the host's tab sleeps."""
        while True:
            clock, current = room["clock"], room["now"]
            if not current or not clock["playing"] or not current.get("duration"):
                return
            left = (current["duration"] - clock["pos"]) / clock["rate"]
            ends = clock["at"] + left
            if now < ends:
                return
            if room["queue"]:
                room["now"] = room["queue"].pop(0)
                room["clock"] = {"playing": True, "pos": 0.0, "at": ends, "rate": clock["rate"]}
                if now - ends < GATE_MAX_S:           # not when catching up on a long absence
                    self._gate(room, now)
                self._changed(room)
            else:
                room["clock"] = {"playing": False, "pos": current["duration"], "at": now, "rate": clock["rate"]}
                self._changed(room)
                return

    def _room(self, token):
        """The live room, brought up to date; raises PartyError("gone")."""
        room = self._rooms.get(token)
        if room is None:
            raise _gone()
        now = self._clock()
        since = room["host_absent_since"]
        if since is not None and now - since >= EXPIRY_S and not self._host_present(room, now):
            self._drop(token)
            raise _gone()
        self._advance(room, now)
        self._check_gate(room, now)
        return room

    def _member_by_key(self, room, key):
        for mid, member in room["members"].items():
            if key and secrets.compare_digest(member["key"].encode(), str(key).encode()):
                return mid, member
        return None, None

    def _member(self, room, key, user):
        """The member this key belongs to, as long as the caller is still the same person."""
        mid, member = self._member_by_key(room, key)
        if member is None or member["user"] != user:
            raise PartyError("not_member", "You are not in this room.", 403)
        return mid, member

    def _prune(self, room, now):
        stale = [mid for mid, m in room["members"].items()
                 if m["streams"] <= 0 and now - max(m["last_seen"], m.get("restored_at", 0)) > MEMBER_STALE_S]
        for mid in stale:
            del room["members"][mid]
        if stale:
            self._changed(room, state=False)

    def _add_member(self, room, user, client):
        now = self._clock()
        if len(room["members"]) >= MAX_MEMBERS or \
                (user is None and sum(m["user"] is None for m in room["members"].values()) >= MAX_VISITORS):
            self._prune(room, now)
            if len(room["members"]) >= MAX_MEMBERS or \
                    (user is None and sum(m["user"] is None for m in room["members"].values()) >= MAX_VISITORS):
                raise PartyError("full", "This room is full.", 429)
        mid = secrets.token_hex(4)
        if user is None:
            room["visitors"] += 1
            name = "Visitor %d" % room["visitors"]
        else:
            name = user
        room["members"][mid] = {"key": secrets.token_urlsafe(18), "user": user, "name": name,
                                "client": client if client in CLIENTS else "flat", "joined": now,
                                "last_seen": now, "state": "paused", "offset_s": None, "streams": 0}
        return mid, room["members"][mid]

    def _find_queued(self, room, entry_id):
        for index, entry in enumerate(room["queue"]):
            if entry["entry_id"] == entry_id:
                return index
        raise PartyError("no_entry", "That item is not in the queue (any more).", 404)

    # ------------------------------------------------------------------ rooms and members
    def create(self, user, unit, client="flat", item=None, queue=(), playing=False, pos=0.0, gate=False):
        """A new room hosted by `user`; the one they had for this unit ends. Items are already resolved
        and checked by the caller. Returns (token, member id, member key)."""
        if unit not in UNITS:
            raise PartyError("bad_unit", "unknown unit")
        if not user:
            raise PartyError("sign_in", "Sign in to start a room.", 401)
        pos = max(0.0, _number(pos, "pos"))
        queue = list(queue)
        if len(queue) > MAX_QUEUE:
            raise PartyError("queue_full", "The queue holds at most %d items" % MAX_QUEUE)
        for it in ([item] if item else []) + queue:
            if it["kind"] not in UNIT_KINDS[unit]:
                raise PartyError("bad_kind", "This kind of item does not play here.")
        now = self._clock()
        with self._cv:
            for old in [t for t, r in self._rooms.items() if r["host"] == user and r["unit"] == unit]:
                self._drop(old)
            token = secrets.token_urlsafe(18)
            room = {"id": secrets.token_hex(4), "unit": unit, "host": user, "created": now,
                    "version": 1, "seq": 1, "perms": dict(DEFAULT_PERMS),
                    "now": _make_entry(item, user) if item else None,
                    "queue": [_make_entry(it, user) for it in queue],
                    "clock": {"playing": bool(playing and item), "pos": pos if item else 0.0, "at": now,
                              "rate": 1.0},
                    "members": {}, "visitors": 0, "banned": [], "removed_keys": [], "host_absent_since": None}
            self._rooms[token] = room
            mid, member = self._add_member(room, user, client)
            member["gate"] = gate is True
            self.dirty = True
            return token, mid, member["key"]

    def hosted_by(self, user):
        with self._cv:
            out = []
            for token in list(self._rooms):
                try:
                    room = self._room(token)
                except PartyError:
                    continue
                if room["host"] == user:
                    out.append({"token": token, "unit": room["unit"], "id": room["id"], "created": room["created"],
                                "title": (room["now"] or {}).get("title") or ""})
            return out

    def unit_of(self, token):
        with self._cv:
            return self._room(token)["unit"]

    def join(self, token, user, client="flat", key=None, gate=False):
        """(member id, key). A client that still holds its key (reload, reconnect) keeps its place."""
        with self._cv:
            room = self._room(token)
            # A removed client comes back with its old key: it is told so instead of getting a new seat.
            # (A signed-out one that opens the link afresh has no key and cannot be told apart.)
            if (user is not None and user in room["banned"]) or (key and str(key) in room["removed_keys"]):
                raise PartyError("kicked", "The host removed you from this room.", 403)
            mid, member = self._member_by_key(room, key)
            if member is not None and member["user"] == user:
                member["last_seen"] = self._clock()
                member["gate"] = gate is True
                if client in CLIENTS:
                    member["client"] = client
                self._presence(room, member["last_seen"])
                return mid, member["key"]
            mid, member = self._add_member(room, user, client)
            member["gate"] = gate is True
            self._changed(room, state=False)
            self._presence(room, member["last_seen"])
            return mid, member["key"]

    def leave(self, token, key, user):
        with self._cv:
            room = self._room(token)
            mid, member = self._member(room, key, user)
            del room["members"][mid]
            self._changed(room, state=False)
            self._check_gate(room, self._clock())
            if member["user"] == room["host"] and room["host_absent_since"] is None \
                    and not self._host_present(room, self._clock()):
                room["host_absent_since"] = self._clock()

    def touch(self, token, key, user):
        """A request from a member (polling counts as being there)."""
        with self._cv:
            room = self._room(token)
            _, member = self._member(room, key, user)
            member["last_seen"] = self._clock()
            self._presence(room, member["last_seen"])

    def heartbeat(self, token, key, user, state=None, offset_s=None, client=None, gate=None, ready=None):
        with self._cv:
            room = self._room(token)
            _, member = self._member(room, key, user)
            member["last_seen"] = self._clock()
            if isinstance(gate, bool):
                member["gate"] = gate
            if isinstance(ready, str):
                member["ready"] = ready[:16]
            differs = False
            if state in MEMBER_STATES and state != member["state"]:
                member["state"], differs = state, True
            if client in CLIENTS and client != member["client"]:
                member["client"], differs = client, True
            if offset_s is not None:
                offset_s = round(max(-86400.0, min(86400.0, _number(offset_s, "offset_s"))), 2)
            before = member["offset_s"]
            if (offset_s is None) != (before is None) or \
                    (offset_s is not None and abs(offset_s - before) >= OFFSET_STEP_S):
                member["offset_s"], differs = offset_s, True
            if differs:
                self._changed(room, state=False, save=False)
            self._presence(room, member["last_seen"])
            self._check_gate(room, member["last_seen"])
            return {"seq": room["seq"], "version": room["version"]}

    # ------------------------------------------------------------------ event streams
    def stream_open(self, token, key, user):
        with self._cv:
            room = self._room(token)
            _, member = self._member(room, key, user)
            if member["streams"] >= MAX_STREAMS_PER_MEMBER:
                raise PartyError("too_many_streams", "Too many open connections.", 429)
            member["streams"] += 1
            member["last_seen"] = self._clock()
            self._presence(room, member["last_seen"])

    def stream_close(self, token, key):
        with self._cv:
            room = self._rooms.get(token)
            if room is None:
                return
            _, member = self._member_by_key(room, key)
            if member is None:
                return
            member["streams"] = max(0, member["streams"] - 1)
            member["last_seen"] = now = self._clock()
            # The grace period runs from here; tick() starts the timer when it is over.
            if member["streams"] == 0 and member["user"] != room["host"]:
                self._presence(room, now)

    def stream_alive(self, token, key):
        """A keepalive went through: the client is there."""
        with self._cv:
            room = self._rooms.get(token)
            if room is not None:
                _, member = self._member_by_key(room, key)
                if member is not None:
                    member["last_seen"] = self._clock()

    def wait(self, token, key, seen_seq, timeout):
        """Blocks until the room's seq is no longer `seen_seq`, the member or room is gone, the server is
        closing, or `timeout` seconds passed. Returns "changed", "idle", "gone", "removed" or "closing"."""
        deadline = time.monotonic() + timeout
        with self._cv:
            while True:
                if self.closing:
                    return "closing"
                try:
                    room = self._room(token)
                except PartyError:
                    return "gone"
                if self._member_by_key(room, key)[1] is None:
                    return "removed"
                if room["seq"] != seen_seq:
                    return "changed"
                left = deadline - time.monotonic()
                if left <= 0:
                    return "idle"
                self._cv.wait(left)

    # ------------------------------------------------------------------ what clients see
    def snapshot(self, token, can_see=None, key=None):
        """The room as one viewer gets it. Where a file lives (root, path) is told only to someone who can
        see that root (can_see(root)); everyone else plays it by entry id."""
        with self._cv:
            room = self._room(token)
            mid = self._member_by_key(room, key)[0] if key else None

            def entry(e):
                if e is None:
                    return None
                out = {k: e[k] for k in ("entry_id", "kind", "title", "duration", "added_by")}
                out["rotate"] = e.get("rotate") or 0
                if can_see is not None and can_see(e["root"]):
                    out["root"], out["path"] = e["root"], e["path"]
                return out

            now = self._clock()
            absent = room["host_absent_since"]
            return {
                "id": room["id"], "unit": room["unit"], "host": room["host"], "created": room["created"],
                "version": room["version"], "seq": room["seq"], "epoch": self.epoch,
                "perms": dict(room["perms"]), "now": entry(room["now"]), "clock": dict(room["clock"]),
                "queue": [entry(e) for e in room["queue"]],
                "members": {i: {"name": m["name"], "user": m["user"], "client": m["client"], "state": m["state"],
                                "offset_s": m["offset_s"], "host": m["user"] == room["host"],
                                "connected": m["streams"] > 0 or now - m["last_seen"] <= PRESENCE_GRACE_S}
                            for i, m in room["members"].items()},
                "you": mid,
                "host_absent_since": absent,
                "expires_at": None if absent is None else absent + EXPIRY_S,
            }

    def playable_entry(self, token, entry_id):
        """The current or a queued entry with this id - the only files a room hands out."""
        with self._cv:
            room = self._room(token)
            for e in ([room["now"]] if room["now"] else []) + room["queue"]:
                if e["entry_id"] == entry_id:
                    return dict(e)
        raise PartyError("no_entry", "That item is not in the room.", 404)

    # ------------------------------------------------------------------ commands
    def authorize(self, token, key, user, cmd):
        """Raises unless this member may send `cmd`. The server asks before it looks at any file."""
        need = COMMAND_PERMS.get(cmd) if isinstance(cmd, str) else None
        if need is None:
            raise PartyError("bad_command", "unknown command")
        with self._cv:
            room = self._room(token)
            mid, member = self._member(room, key, user)
            if member["user"] is None:
                raise PartyError("view_only", "Sign in to control a room.", 403)
            if member["user"] != room["host"] and (need == "host" or not room["perms"][need]):
                raise PartyError("not_allowed", "The host has not allowed this.", 403)
            return mid, member, room

    def command(self, token, key, user, cmd, args=None, expected_version=None):
        """Applies one command. `args` per command:
            play {pos?}   pause {pos?}   seek {pos}   next {}
            play_now {item | entry_id (a queued one), pos?}
            enqueue {items, index?}   move {entry_id, to}   remove {entry_id}
            set_perms {control?, queue?, play_now?}   set_host {member_id}   kick {member_id}   end {}
        `item(s)` are resolved and checked by the caller. Returns False when the room ended."""
        args = args or {}
        with self._cv:
            mid, member, room = self.authorize(token, key, user, cmd)
            member["last_seen"] = self._clock()
            if expected_version != room["version"] and                     (expected_version is None or expected_version != room.get("before_release")):
                raise PartyError("conflict", "The room changed in the meantime.", 409)
            now = self._clock()
            clock = room["clock"]
            current = room["now"]

            def set_clock(playing, pos):
                duration = (room["now"] or {}).get("duration")
                if duration:
                    pos = min(pos, duration)
                room["clock"] = {"playing": playing, "pos": max(0.0, pos), "at": now, "rate": clock["rate"]}

            def start(entry, pos=0.0):
                room["now"] = entry
                set_clock(True, pos)
                self._gate(room, now)

            def want_pos(default):
                return default if args.get("pos") is None else _number(args["pos"], "pos")

            def check_kind(item):
                if item["kind"] not in UNIT_KINDS[room["unit"]]:
                    raise PartyError("bad_kind", "This kind of item does not play here.")

            if cmd in ("play", "pause", "seek"):
                if current is None:
                    if cmd == "play" and room["queue"]:
                        start(room["queue"].pop(0))
                    else:
                        raise PartyError("nothing_on", "Nothing is playing.", 409)
                elif cmd == "play":
                    pos = want_pos(position(room, now))
                    if current["duration"] and args.get("pos") is None and pos >= current["duration"]:
                        pos = 0.0
                    waiting = clock.get("wait") is not None
                    set_clock(True, pos)
                    if waiting:                       # play again while waiting: start now
                        room["clock"].update(at=now + START_LEAD_S, lead=True)
                    elif not clock["playing"]:
                        self._gate(room, now)
                elif cmd == "pause":
                    set_clock(False, want_pos(position(room, now)))
                else:
                    set_clock(clock["playing"], _number(args.get("pos"), "pos"))
                    if clock["playing"]:
                        self._gate(room, now)
            elif cmd == "next":
                if not room["queue"]:
                    raise PartyError("queue_empty", "The queue is empty.", 409)
                start(room["queue"].pop(0))
            elif cmd == "play_now":
                pos = max(0.0, want_pos(0.0))
                if args.get("item"):
                    check_kind(args["item"])
                    start(_make_entry(args["item"], member["user"]), pos)
                else:
                    start(room["queue"].pop(self._find_queued(room, args.get("entry_id"))), pos)
            elif cmd == "enqueue":
                items = args.get("items") or []
                if not items or len(items) > MAX_ITEMS_PER_COMMAND:
                    raise PartyError("bad_request", "1 to %d items" % MAX_ITEMS_PER_COMMAND)
                if len(room["queue"]) + len(items) > MAX_QUEUE:
                    raise PartyError("queue_full", "The queue holds at most %d items" % MAX_QUEUE)
                for item in items:
                    check_kind(item)
                index = args.get("index")
                index = len(room["queue"]) if index is None else \
                    max(0, min(len(room["queue"]), int(_number(index, "index"))))
                room["queue"][index:index] = [_make_entry(it, member["user"]) for it in items]
            elif cmd == "move":
                source = self._find_queued(room, args.get("entry_id"))
                to = int(_number(args.get("to"), "to"))
                entry = room["queue"].pop(source)
                room["queue"].insert(max(0, min(len(room["queue"]), to)), entry)
            elif cmd == "remove":
                room["queue"].pop(self._find_queued(room, args.get("entry_id")))
            elif cmd == "set_perms":
                updates = {k: args[k] for k in PERMS if k in args}
                if not updates or any(not isinstance(v, bool) for v in updates.values()):
                    raise PartyError("bad_request", "control, queue, play_now: true or false")
                room["perms"].update(updates)
            elif cmd in ("set_host", "kick"):
                target = room["members"].get(str(args.get("member_id")))
                if target is None:
                    raise PartyError("no_member", "No such member.", 404)
                if cmd == "set_host":
                    if target["user"] is None:
                        raise PartyError("bad_request", "Only a signed-in member can host.")
                    if target["user"] == room["host"]:
                        return True
                    if any(r is not room and r["host"] == target["user"] and r["unit"] == room["unit"]
                           for r in self._rooms.values()):
                        raise PartyError("already_hosting", "%s already hosts a room here." % target["user"], 409)
                    room["host"] = target["user"]
                    room["host_absent_since"] = None      # the timer starts afresh for the new host
                else:
                    if target["user"] == room["host"]:
                        raise PartyError("bad_request", "The host cannot be removed.")
                    if target["user"] is not None:
                        room["banned"].append(target["user"])
                        gone = [i for i, m in room["members"].items() if m["user"] == target["user"]]
                    else:
                        gone = [str(args["member_id"])]
                    for other in gone:
                        room["removed_keys"].append(room["members"].pop(other)["key"])
                    del room["removed_keys"][:-200]
            elif cmd == "end":
                self._drop(token)
                return False
            self._changed(room)
            self._presence(room, now)
            self._advance(room, now)
            return True

    # ------------------------------------------------------------------ upkeep
    def tick(self):
        """Once a second: advance rooms, run the host-absence timers, forget silent members."""
        with self._cv:
            for token in list(self._rooms):
                try:
                    room = self._room(token)
                except PartyError:
                    continue
                now = self._clock()
                self._presence(room, now)
                self._prune(room, now)

    def count(self):
        with self._cv:
            return len(self._rooms)

    def close(self):
        """The server is going down: every wait() returns so the event streams end."""
        with self._cv:
            self.closing = True
            self._cv.notify_all()

    # ------------------------------------------------------------------ snapshot / restore
    def export(self):
        """Everything needed to bring the rooms back, JSON-ready. Positions are taken at this moment and a
        host who is here is noted as gone from now - whoever reads this back was not running in between."""
        with self._cv:
            now = self._clock()
            rooms = {}
            for token, room in self._rooms.items():
                self._advance(room, now)
                rooms[token] = dict(
                    room,
                    perms=dict(room["perms"]),
                    queue=[dict(e) for e in room["queue"]],
                    now=dict(room["now"]) if room["now"] else None,
                    banned=list(room["banned"]),
                    removed_keys=list(room["removed_keys"]),
                    clock={"playing": room["clock"]["playing"], "pos": position(room, now), "at": now,
                           "rate": room["clock"]["rate"]},
                    members={i: {k: v for k, v in m.items() if k not in ("streams", "restored_at")}
                             for i, m in room["members"].items()},
                    host_absent_since=now if room["host_absent_since"] is None else room["host_absent_since"])
            self.dirty = False
            return {"saved_at": now, "rooms": rooms}

    def restore(self, data):
        """Loads what export() wrote. Rooms whose host has been gone too long are left out; a broken record
        is skipped. Returns how many rooms are back."""
        with self._cv:
            now = self._clock()
            for token, room in ((data or {}).get("rooms") or {}).items():
                try:
                    since = float(room["host_absent_since"])
                    if now - since >= EXPIRY_S or room["unit"] not in UNITS:
                        continue
                    room = dict(room, host_absent_since=since)
                    room["clock"] = {"playing": bool(room["clock"]["playing"]), "pos": float(room["clock"]["pos"]),
                                     "at": now, "rate": float(room["clock"]["rate"]) or 1.0}
                    room["members"] = {i: dict(m, streams=0, restored_at=now, last_seen=float(m["last_seen"]),
                                               key=str(m["key"]))
                                       for i, m in room["members"].items()}
                    for field in ("id", "host", "created", "version", "seq", "perms", "now", "queue",
                                  "visitors", "banned", "removed_keys"):
                        room[field]
                    self._rooms[str(token)] = room
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue
            return len(self._rooms)
