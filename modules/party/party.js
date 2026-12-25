/* Watch together - the client core every unit shares (watch, music, gallery; flat and VR). A classic
 * script that sets globalThis.AtriParty, so pages load it with <script> (their module slots) and the VR
 * modules with import "/js/modules/party/party.js". Server side: this module's server/ folder.
 *
 *   const party = AtriParty.create({ adapter, client: "flat" });   // or "vr"
 *   await party.start({ unit, item: {root, path, title?}, queue: [...], pos, playing });   // host: new room
 *   await party.join(token);                                        // everyone else (invite link /party/<token>)
 *   party.on("state", (room) => ...);       // now, queue, perms, clock changed
 *   party.on("members", (room) => ...);     // who is there, buffering / behind, host presence
 *   party.on("ended", (reason) => ...);     // "gone", "removed", "kicked", "full", "left"
 *   party.on("connection", (mode) => ...);  // "stream", "polling", "offline"
 *   party.on("blocked", () => ...);         // the browser refused to autoplay: offer a tap, then party.resync()
 *   party.on("error", (err) => ...);        // a command or load that failed
 *   party.resync()  party.reload()          // after an autoplay tap; after the player was closed and is back
 *   party.can("control" | "queue" | "play_now" | "host"), party.link, party.room, party.me, party.position()
 *   party.play() pause() seek(t) next() playNow(item | entryId) enqueue(items, index) move(id, to)
 *   party.remove(id) setPerms({...}) setHost(memberId) kick(memberId) end()   leave()
 *
 * The adapter is how a unit plugs its player in:
 *   load(entry, {url, position, playing})  show this entry (url: the room-scoped file URL); may be async
 *   element()                              the <video>/<audio> playing it, or null (an image, nothing yet)
 *   clear()                                optional: the room has nothing on
 *   onLocalAction(fn)                      optional: call fn({type: "play"|"pause"|"seek", pos}) when the
 *                                          USER does one of these - not for what party.js itself does (check
 *                                          party.applying if the events come from the element); may return an
 *                                          unsubscribe function. user: true on an action that comes from a control, not from an
 *                                          element event: it is then taken even while party.js is applying
 *                                          something itself. While the user drags a seek bar, call
 *                                          fn({type: "scrub"}) so the sync does not pull the player back
 *   position() seek(t) play() pause() setRate(r)   optional, for players whose element time is not the media
 *                                          time (a streamed copy); each defaults to the element itself
 *
 * VR in the same tab: while globalThis.ATRI_PARTY_VR is true (set and cleared by the VR pages, which join as
 * a member of their own), a flat instance keeps its player paused and otherwise leaves it alone.
 *
 * Sync: the position is never streamed. It is pos + (server_now - at) * rate; server_now comes from the
 * server time on every answer. More than 1 s off: seek. 0.25-1 s off: playbackRate 5 % up or down. A player
 * that is still loading is left alone, so that its buffer can grow.
 *
 * Starting together: while `at` lies ahead, the player stands paused at `pos`. With clock.wait set the room
 * waits for everyone: each client reports ready=<wait> in a heartbeat once it has loaded. */
(function (root) {
  "use strict";

  const SEEK_ABOVE_S = 1;
  const NUDGE_ABOVE_S = 0.25;
  const NUDGE_DONE_S = 0.08;     // a running nudge goes on until this close, so it does not flicker
  const NUDGE = 0.05;
  const SYNC_MS = 500;
  const HEARTBEAT_MS = 4000;
  const POLL_MS = 2000;
  const RETRY_STREAM_MS = 30000;
  const SILENT_MS = 40000;       // the server pings every 15 s
  const SEEK_SETTLE_MS = 1500;   // no second correction seek while the first one is still buffering
  const SCRUB_HOLD_MS = 4000;    // a dragged seek bar that is never let go stops holding the sync off
  const READY_AHEAD_S = 3;       // loaded this far past the start: ready
  const READY_ENOUGH_MS = 2500;  // some browsers load little while paused: after this, "can play" will do
  const STALL_SEEK_S = 10;       // a loading player this far behind is moved all the same
  const HOLD_AIM_S = 0.1;        // how exactly a held player stands on the start position
  // Safe to send again on top of the newer state after a version conflict; "next" is not: it would skip two.
  const RETRY = new Set(["pause", "seek", "enqueue", "remove", "move", "set_perms", "kick", "set_host", "end"]);

  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

  /* Where the room is, in seconds, at server time `now`. */
  function roomPosition(room, now) {
    if (!room || !room.now) return 0;
    const c = room.clock;
    let pos = c.pos + (c.playing ? Math.max(0, now - c.at) * c.rate : 0);
    if (room.now.duration) pos = Math.min(pos, room.now.duration);
    return Math.max(0, pos);
  }

  /* Has the room's start not come yet, at server time `now`? Only for a start the server put ahead
   * (wait, lead): otherwise a slightly slow estimate of server time would pause a running player. */
  function holding(room, now) {
    return !!(room && room.now && room.clock.playing && (room.clock.wait || room.clock.lead)
      && now < room.clock.at - 0.02);
  }

  /* Loaded enough to start at once. `waited` is how long this client has been loading for this start. */
  function loadedEnough(el, waited) {
    if (el.seeking || el.readyState < 3) return false;
    if (el.readyState >= 4 || waited >= READY_ENOUGH_MS) return true;
    const ranges = el.buffered, t = el.currentTime;
    for (let i = 0; ranges && i < ranges.length; i++) {
      if (ranges.start(i) <= t + 0.1 && ranges.end(i) >= t) {
        return ranges.end(i) - t >= READY_AHEAD_S || ranges.end(i) >= el.duration - 0.1;
      }
    }
    return false;
  }

  /* What to do about a player that is `diff` seconds ahead of the room (negative: behind). */
  function correction(diff, nudging) {
    const off = Math.abs(diff);
    if (off > SEEK_ABOVE_S) return { seek: true, factor: 1 };
    if (off > NUDGE_ABOVE_S || (nudging && off > NUDGE_DONE_S)) return { seek: false, factor: diff > 0 ? 1 - NUDGE : 1 + NUDGE };
    return { seek: false, factor: 1 };
  }

  /* Estimate of server time minus local time. An answer to a request tells it to within half the round trip,
   * so the quickest recent one wins; a pushed event only says it to within its delivery time. */
  function clockSync(localNow) {
    const samples = [];
    let pushed = null;
    return {
      request(sentAt, receivedAt, serverTime) {
        if (!Number.isFinite(serverTime)) return;
        samples.push({ rtt: receivedAt - sentAt, offset: serverTime - (sentAt + receivedAt) / 2 });
        if (samples.length > 8) samples.shift();
      },
      push(serverTime) {
        if (Number.isFinite(serverTime)) pushed = serverTime - localNow();
      },
      offset() {
        if (samples.length) return samples.reduce((a, b) => (b.rtt < a.rtt ? b : a)).offset;
        return pushed === null ? 0 : pushed;
      },
      now() { return localNow() + this.offset(); },
    };
  }

  function create(options) {
    const opt = options || {};
    const adapter = opt.adapter;
    if (!adapter || typeof adapter.load !== "function" || typeof adapter.element !== "function") {
      throw new Error("AtriParty needs an adapter with load() and element()");
    }
    const client = opt.client === "vr" ? "vr" : "flat";
    const base = opt.base || "";
    const doFetch = opt.fetch || ((...a) => root.fetch(...a));
    const Source = opt.EventSource === undefined ? root.EventSource : opt.EventSource;
    const store = opt.storage === undefined ? safeStorage() : opt.storage;
    const localNow = opt.now || (() => Date.now() / 1000);
    const clock = clockSync(localNow);
    const listeners = {};

    let token = null, key = null, memberId = null, link = null, room = null;
    let generation = 0;                 // bumped on every join and leave: late answers of the old one are dropped
    let stream = null, streamErrors = 0, mode = "offline", lastHeard = 0;
    let timers = [], pollTimer = null, retryTimer = null;
    let loaded = null, loading = false, nudging = false, seekedAt = 0, blocked = false, reported = null;
    let unsubscribe = null, chain = Promise.resolve(), heldUntil = 0;
    let waitId = null, waitSince = 0, readyFor = null, holdTimer = null;

    const api = {
      applying: false,
      get token() { return token; },
      get link() { return link; },
      get room() { return room; },
      get me() { return memberId; },
      get connection() { return mode; },
      on(name, fn) {
        (listeners[name] = listeners[name] || new Set()).add(fn);
        return () => listeners[name].delete(fn);
      },
    };

    function emit(name, value) {
      for (const fn of listeners[name] || []) {
        try { fn(value); } catch (e) { console.error(e); }
      }
    }

    // ------------------------------------------------------------------------------------ requests
    const roomUrl = (tail) => base + "/api/party/" + encodeURIComponent(token) + (tail || "");

    async function request(url, body) {
      const sentAt = localNow();
      const res = await doFetch(url, body === undefined ? { credentials: "same-origin", cache: "no-store" } : {
        method: "POST", credentials: "same-origin", cache: "no-store",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      const receivedAt = localNow();
      let data = {};
      try { data = await res.json(); } catch (e) { /* an error page of a proxy */ }
      clock.request(sentAt, receivedAt, data.server_time);
      if (!res.ok) {
        const err = new Error(data.message || data.error || "HTTP " + res.status);
        err.status = res.status;
        err.code = data.error || "http_" + res.status;
        err.room = data.room;
        throw err;
      }
      return data;
    }

    // ------------------------------------------------------------------------------------ state
    /* A whole room from the server. Answers can overtake each other: an older seq of the same server
     * process is dropped. */
    function apply(next) {
      if (!next) return;
      if (room && next.epoch === room.epoch && next.seq < room.seq) return;
      const changed = !room || next.epoch !== room.epoch || next.version !== room.version;
      room = next;
      if (next.you) memberId = next.you;
      if (changed) { emit("state", room); sync(); }
      emit("members", room);
    }

    function applyMembers(msg) {
      if (!room || (msg.epoch === room.epoch && msg.seq < room.seq)) return;
      if (msg.epoch !== room.epoch || msg.version !== room.version) { refresh(); return; }
      Object.assign(room, { seq: msg.seq, members: msg.members, host: msg.host,
        host_absent_since: msg.host_absent_since, expires_at: msg.expires_at });
      emit("members", room);
    }

    async function refresh() {
      const gen = generation;
      try {
        const data = await request(roomUrl("?m=" + encodeURIComponent(key)));
        if (gen !== generation) return;
        link = data.link || link;
        apply(data.room);
        if (mode === "offline") setMode("polling");
      } catch (e) {
        if (gen === generation) failed(e);
      }
    }

    /* A request for the room failed: some answers mean the room is over for us. */
    function failed(err) {
      if (err.code === "gone") return finish("gone");
      if (err.code === "kicked") return finish("kicked");
      if (err.code === "not_member") return rejoin();
      if (!err.status) setMode("offline");      // no answer at all
      return undefined;
    }

    /* We were taken off the member list (long asleep) - or signed in or out. Take a new seat. */
    let rejoining = false;
    async function rejoin() {
      if (rejoining || !token) return;
      rejoining = true;
      const gen = generation;
      try {
        const data = await request(roomUrl("/join"), { client, key, gate: true });
        if (gen !== generation) return;
        seat(data);
        openStream();
      } catch (e) {
        if (gen === generation && e.status) finish(["gone", "kicked", "full"].includes(e.code) ? e.code : "removed");
      } finally {
        rejoining = false;
      }
    }

    // ------------------------------------------------------------------------------------ transport
    function setMode(next) {
      if (mode === next) return;
      mode = next;
      emit("connection", mode);
    }

    function closeStream() {
      if (stream) stream.close();
      stream = null;
    }

    function openStream() {
      closeStream();
      if (!Source) { startPolling(); return; }
      const gen = generation;
      const source = new Source(roomUrl("/events?m=" + encodeURIComponent(key)));
      stream = source;
      lastHeard = Date.now();
      const on = (name, fn) => source.addEventListener(name, (ev) => {
        if (gen !== generation || source !== stream) return;
        lastHeard = Date.now();
        streamErrors = 0;
        let msg;
        try { msg = JSON.parse(ev.data); } catch (e) { return; }
        clock.push(msg.server_time);
        stopPolling();
        setMode("stream");
        fn(msg);
      });
      on("state", (msg) => apply(msg.room));
      on("members", applyMembers);
      on("ping", () => {});
      on("bye", (msg) => {
        closeStream();
        if (msg.reason === "gone") finish("gone");
        else if (msg.reason === "removed" || msg.reason === "not_member") rejoin();
        else startPolling();
      });
      source.addEventListener("error", () => {
        if (gen !== generation || source !== stream) return;
        streamErrors += 1;
        // EventSource retries a dropped connection itself, but gives up (CLOSED) on a refused one.
        if (source.readyState === 2 || streamErrors >= 3) { closeStream(); startPolling(); }
      });
    }

    function startPolling() {
      if (!token) return;
      if (!pollTimer) {
        setMode("polling");
        refresh();
        pollTimer = setInterval(refresh, POLL_MS);
      }
      if (!retryTimer && Source) {
        retryTimer = setTimeout(() => { retryTimer = null; if (token && !stream) { streamErrors = 0; openStream(); } }, RETRY_STREAM_MS);
      }
    }

    function stopPolling() {
      clearInterval(pollTimer);
      clearTimeout(retryTimer);
      pollTimer = retryTimer = null;
    }

    // ------------------------------------------------------------------------------------ the player
    const player = {
      position(el) { return adapter.position ? adapter.position() : el.currentTime; },
      seek(el, t) { if (adapter.seek) adapter.seek(t); else el.currentTime = t; },
      play() { return adapter.play ? adapter.play() : adapter.element().play(); },
      pause(el) { if (adapter.pause) adapter.pause(); else el.pause(); },
      rate(el, r) {
        if (adapter.setRate) adapter.setRate(r);
        else if (Math.abs(el.playbackRate - r) > 0.001) el.playbackRate = r;
      },
    };

    function quietly(fn) {
      api.applying = true;
      try { return fn(); } finally {
        // media events fire after the call returns
        setTimeout(() => { api.applying = false; }, 0);
      }
    }

    api.fileUrl = (entryId) => roomUrl("/file?entry=" + encodeURIComponent(entryId));
    api.position = () => roomPosition(room, clock.now());
    /* Playback is held until everyone has loaded. */
    api.waiting = () => !!(room && room.clock.wait && holding(room, clock.now()));

    /* VR runs in this tab: the flat player must not play the same thing a second time. */
    const held = () => client !== "vr" && !!root.ATRI_PARTY_VR;

    /* Tells the room, once per wait, that it need not wait for us (any more). */
    function ready(id) {
      if (!id || readyFor === id) return;
      readyFor = id;
      heartbeat();
    }

    /* Looks again at the start moment, and often while still loading: the 500 ms tick is too coarse. */
    function lookAgain(id) {
      clearTimeout(holdTimer);
      const left = (room.clock.at - clock.now()) * 1000;
      if (left > 0) holdTimer = setTimeout(sync, id && readyFor !== id ? Math.min(left, 100) : left);
    }

    function sync() {
      if (!token || !room) return;
      const wait = holding(room, clock.now()) ? room.clock.wait || null : null;
      if (wait !== waitId) { waitId = wait; waitSince = Date.now(); }
      if (held()) {
        ready(wait);
        // No load or clear, and `loaded` stays: an entry that changed meanwhile is loaded afterwards.
        const playingEl = adapter.element();
        nudging = false;
        if (playingEl && !playingEl.paused) quietly(() => player.pause(playingEl));
        return;
      }
      if (loading || Date.now() < heldUntil) return;
      const entry = room.now;
      if (!entry) {
        if (loaded !== null) { loaded = null; if (adapter.clear) quietly(() => adapter.clear()); }
        ready(wait);
        return;
      }
      if (entry.entry_id !== loaded) { load(entry); return; }
      const el = adapter.element();
      if (!el || entry.kind === "image") { ready(wait); return; }      // nothing here that has to load
      if (holding(room, clock.now())) {
        nudging = false;
        if (el.readyState >= 1) {
          quietly(() => {
            player.rate(el, room.clock.rate);
            if (!el.paused) player.pause(el);
            if (Math.abs(player.position(el) - room.clock.pos) > HOLD_AIM_S && !el.seeking) player.seek(el, room.clock.pos);
          });
        }
        if (blocked || loadedEnough(el, Date.now() - waitSince)) ready(wait);
        lookAgain(wait);
        return;
      }
      if (el.readyState < 1) return;
      const target = api.position();
      const ended = !!entry.duration && target >= entry.duration - 0.05;
      const diff = player.position(el) - target;
      if (room.clock.playing && !ended) {
        if (el.paused) {
          if (blocked || el.ended) {
            if (el.ended && diff < -SEEK_ABOVE_S) quietly(() => player.seek(el, target));
            return;
          }
          // A small gap is closed by the faster rate: jumping would cost more time than it gains.
          if (Math.abs(diff) > SEEK_ABOVE_S) quietly(() => player.seek(el, target));
          start();
          return;
        }
        if (el.seeking || Date.now() - seekedAt < SEEK_SETTLE_MS) return;
        if (el.readyState < 3 && diff > -STALL_SEEK_S) return;        // loading: a jump would start it over
        const fix = correction(diff, nudging);
        nudging = fix.factor !== 1;
        if (fix.seek) {
          seekedAt = Date.now();
          quietly(() => player.seek(el, target));
        }
        quietly(() => player.rate(el, room.clock.rate * fix.factor));
      } else {
        nudging = false;
        quietly(() => {
          player.rate(el, room.clock.rate);
          if (!el.paused) player.pause(el);
          if (Math.abs(diff) > NUDGE_ABOVE_S && !el.seeking) player.seek(el, target);
        });
      }
    }

    function start() {
      let result;
      try { result = quietly(() => player.play()); } catch (e) { result = Promise.reject(e); }
      Promise.resolve(result).catch((e) => {
        if (e && e.name === "NotAllowedError" && !blocked) { blocked = true; emit("blocked"); }
      });
    }

    async function load(entry) {
      const gen = generation;
      loading = true;
      loaded = entry.entry_id;
      nudging = false;
      seekedAt = 0;
      try {
        api.applying = true;
        await adapter.load(entry, { url: api.fileUrl(entry.entry_id), position: api.position(),
          playing: room.clock.playing && !holding(room, clock.now()) });
      } catch (e) {
        if (gen === generation) emit("error", e);
      } finally {
        api.applying = false;
        loading = false;
      }
      if (gen === generation) sync();
    }

    /* After a tap that lets the browser play: catch up with the room. */
    api.resync = () => { blocked = false; seekedAt = 0; sync(); };

    /* The page took its player down and has it back (or wants it): load what is on again. */
    api.reload = () => { loaded = null; sync(); };

    function status() {
      if (held()) return { state: "paused", offset_s: null };
      const el = adapter.element();
      if (!room || !room.now || room.now.kind === "image") {
        return { state: room && room.clock.playing ? "playing" : "paused", offset_s: null };
      }
      // No player (closed to browse the library): not watching along.
      if (!el) return { state: loading ? "buffering" : "paused", offset_s: null };
      const starting = holding(room, clock.now());
      const waiting = loading || el.readyState < 1 || (!el.paused && el.readyState < 3)
        || (starting && !!room.clock.wait && readyFor !== room.clock.wait);
      // Standing ready for the start is not "paused": nobody has to tap anything.
      const state = waiting ? "buffering" : starting && !blocked ? "playing" : el.paused ? "paused" : "playing";
      const offset = el.readyState < 1 ? null : Math.round((player.position(el) - api.position()) * 100) / 100;
      return { state, offset_s: offset };
    }

    async function heartbeat() {
      if (!token || !room) return;
      const gen = generation;
      const mine = status();
      reported = mine.state;
      try {
        const data = await request(roomUrl("/heartbeat"),
          Object.assign({ key, client, gate: true }, readyFor ? { ready: readyFor } : {}, mine));
        // A push that got lost on the way shows up as a newer version here.
        if (gen === generation && room && data.version > room.version) refresh();
      } catch (e) {
        if (gen === generation) failed(e);
      }
    }

    function tick() {
      sync();
      if (room && status().state !== reported) heartbeat();
      if (stream && Date.now() - lastHeard > SILENT_MS) { closeStream(); startPolling(); }
    }

    // ------------------------------------------------------------------------------------ joining
    function seat(data) {
      key = data.key;
      memberId = data.member_id;
      link = data.link || link;
      if (store) store.set(token, key);
      apply(data.room);
    }

    function stop() {
      generation += 1;
      timers.forEach(clearInterval);
      timers = [];
      closeStream();
      stopPolling();
      if (unsubscribe) unsubscribe();
      unsubscribe = null;
      token = key = memberId = link = room = null;
      loaded = null;
      loading = nudging = blocked = false;
      heldUntil = 0;
      clearTimeout(holdTimer);
      waitId = readyFor = null;
      reported = null;
    }

    function finish(reason) {
      if (!token) return;
      if (store && reason !== "removed") store.set(token, null);
      stop();
      setMode("offline");
      emit("ended", reason);
    }

    function enter(nextToken, data) {
      token = nextToken;
      seat(data);
      if (adapter.onLocalAction) unsubscribe = adapter.onLocalAction(localAction) || null;
      timers = [setInterval(tick, SYNC_MS), setInterval(heartbeat, HEARTBEAT_MS)];
      openStream();
      sync();
    }

    api.join = async (nextToken) => {
      if (token) await api.leave();
      const gen = ++generation;
      const sentKey = store ? store.get(nextToken) : null;
      token = nextToken;
      let data;
      try {
        data = await request(roomUrl("/join"), { client, key: sentKey, gate: true });
      } catch (e) {
        if (gen === generation) token = null;
        throw e;
      }
      if (gen === generation) enter(nextToken, data);
      return room;
    };

    api.start = async (what) => {
      if (token) await api.leave();
      const gen = ++generation;
      const data = await request(base + "/api/party", Object.assign({ client, gate: true }, what));
      if (gen === generation) enter(data.token, data);
      return room;
    };

    /* The rooms this account hosts (for a second device of the host): [{token, unit, link, title}]. */
    api.hosted = async () => (await request(base + "/api/party")).rooms;

    api.leave = async () => {
      if (!token) return;
      const url = roomUrl("/leave"), body = { key };
      finish("left");
      try { await request(url, body); } catch (e) { /* the server forgets silent members by itself */ }
    };

    // ------------------------------------------------------------------------------------ commands
    api.can = (what) => {
      const m = room && memberId && room.members[memberId];
      if (!m || !m.user) return false;
      if (m.user === room.host) return true;
      return what !== "host" && !!room.perms[what];
    };

    async function send(cmd, args, again) {
      if (!token || !room) throw new Error("not in a room");
      const gen = generation;
      try {
        const data = await request(roomUrl("/command"), { key, cmd, args, expected_version: room.version });
        if (gen !== generation) return false;
        if (data.ended) finish("gone"); else apply(data.room);
        return true;
      } catch (e) {
        if (gen !== generation) return false;
        if (e.code === "conflict") {
          apply(e.room);
          if (!again && RETRY.has(cmd)) return send(cmd, args, true);
          return false;
        }
        failed(e);
        emit("error", e);
        throw e;
      }
    }

    /* One at a time, so each is sent against the version the one before produced. */
    function command(cmd, args) {
      const result = chain.then(() => send(cmd, args || {}, false));
      chain = result.catch(() => {});
      return result;
    }

    api.command = command;
    api.play = (pos) => { blocked = false; return command("play", pos === undefined ? {} : { pos }); };
    api.pause = (pos) => command("pause", pos === undefined ? {} : { pos });
    api.seek = (pos) => command("seek", { pos });
    api.next = () => command("next");
    api.playNow = (what, pos) => command("play_now", Object.assign(
      typeof what === "string" ? { entry_id: what } : { item: what }, pos === undefined ? {} : { pos }));
    api.enqueue = (items, index) => command("enqueue", Object.assign({ items: [].concat(items) }, index === undefined ? {} : { index }));
    api.move = (entryId, to) => command("move", { entry_id: entryId, to });
    api.remove = (entryId) => command("remove", { entry_id: entryId });
    api.setPerms = (perms) => command("set_perms", perms);
    api.setHost = (id) => command("set_host", { member_id: id });
    api.kick = (id) => command("kick", { member_id: id });
    api.end = () => command("end");

    /* The user touched the player. With the right to control it becomes a command; without, the next sync
     * puts the player back. Pressing play also lifts an autoplay block. */
    function localAction(action) {
      if (!action || held() || (api.applying && !action.user) || loading || !room || !room.now) return;
      if (action.type === "scrub") { heldUntil = Date.now() + SCRUB_HOLD_MS; return; }
      heldUntil = 0;
      if (action.type === "play") blocked = false;
      seekedAt = 0;
      if (!api.can("control")) { sync(); return; }
      const pos = Number.isFinite(action.pos) ? action.pos : undefined;
      let sent = null;
      // Play again while the room waits for others: start now.
      if (action.type === "play" && (!room.clock.playing || (room.clock.wait && holding(room, clock.now())))) sent = api.play(pos);
      else if (action.type === "pause" && room.clock.playing) sent = api.pause(pos);
      else if (action.type === "seek" && pos !== undefined) sent = api.seek(pos);
      else sync();
      if (sent) {
        seekedAt = Date.now();          // do not pull the player back while the command is on its way
        sent.catch(() => {}).finally(() => { seekedAt = 0; });
      }
    }

    return api;
  }

  /* The member key survives a reload of this tab, so a reload keeps the same seat. */
  function safeStorage() {
    return {
      get(t) { try { return root.sessionStorage.getItem("party:" + t); } catch (e) { return null; } },
      set(t, v) {
        try {
          if (v === null) root.sessionStorage.removeItem("party:" + t);
          else root.sessionStorage.setItem("party:" + t, v);
        } catch (e) { /* private mode */ }
      },
    };
  }

  root.AtriParty = { create, roomPosition, correction, clockSync, holding, loadedEnough };
})(typeof globalThis !== "undefined" ? globalThis : this);
