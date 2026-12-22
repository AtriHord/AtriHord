/* Watch together: the room panel every unit shares (watch, music, gallery). Needs party.js and
 * party-qr.js loaded first, and css/party.css. Sets globalThis.AtriPartyUI.
 *
 *   const ui = AtriPartyUI.create({
 *     unit: "watch",              // "watch" | "music" | "gallery"
 *     adapter,                    // the party.js adapter (see party.js)
 *     client: "flat",
 *     labels: { start: "Watch together" },
 *     startWhat() -> {item?, queue?, pos?, playing?} | null,       // what "Start" hosts with
 *     renderEntry(entry, {where: "now" | "queue"}) -> {title?, sub?, image?},   // entry.root/path only if seen
 *     nowAction() -> {label, run} | null,   // an extra button under "Now playing" (e.g. back to the player)
 *     onEnter(party), onExit(reason),       // in a room / out of it again
 *     toast(text, kind),
 *   });
 *   ui.party ui.active ui.room ui.can(what)
 *   ui.button({className, label, icon})  ui.open() ui.close() ui.toggle() ui.isOpen
 *   ui.start(what?) ui.join(token) ui.leave()      // false when it failed (a message was shown)
 *   ui.resume()            // once, when the adapter is ready: ?party=<token> in the address, else this tab's room
 *   ui.actions(item)       // [{id, label, run}] "Play now in room" / "Add to room queue", only what is allowed
 *   ui.playNow(item, pos?) ui.enqueue(items)
 *   ui.on("change", fn)    // entered, left, or the room changed; returns unsubscribe
 *
 * The page owns its player and what it does while ui.active. The server advances the queue at the end of
 * an item: a page must not auto-advance by itself in a room. */
(function (root) {
  "use strict";

  const PAGES = { watch: "/watch.html", music: "/music.html", gallery: "/media.html" };
  const END_TEXT = {
    gone: "The room has ended.", kicked: "The host removed you from this room.",
    removed: "You were disconnected from the room.", full: "The room is full.",
  };
  const PERM_TEXT = [
    ["control", "Play, pause and seek"],
    ["queue", "Add to and reorder the queue"],
    ["play_now", "Play something right away"],
  ];
  const ICON = {
    people: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2.5 20c0-3.3 2.9-5.5 6.500-5.500s6.500 2.200 6.500 5.500M16 4.300a3.500 3.500 0 0 1 0 6.400M18 14.800c2.100.8 3.500 2.600 3.500 5.200",
    close: "M6 6l12 12M18 6L6 18",
    play: "M8 5v14l11-7z",
    pause: "M7 5h4v14H7zM13 5h4v14h-4z",
    next: "M6 5l9 7-9 7zM17 5h2v14h-2z",
  };

  // ------------------------------------------------------------------------------------ pure helpers
  const pad = (n) => String(n).padStart(2, "0");

  function clockText(seconds) {
    const t = Math.max(0, Math.floor(seconds || 0));
    const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60);
    return h ? h + ":" + pad(m) + ":" + pad(t % 60) : m + ":" + pad(t % 60);
  }

  /* What a member's line says next to the name: {text, kind} - kind "ok" | "warn" | "idle". */
  function memberBadge(member, room) {
    if (!member.connected) return { text: "away", kind: "idle" };
    if (member.state === "buffering") return { text: "buffering", kind: "warn" };
    const off = member.offset_s;
    if (off !== null && off !== undefined && Math.abs(off) >= 1) {
      return { text: Math.round(Math.abs(off)) + " s " + (off < 0 ? "behind" : "ahead"), kind: "warn" };
    }
    if (room.now && room.now.kind !== "image" && room.clock.playing && member.state === "paused") {
      return { text: "paused", kind: "idle" };
    }
    return { text: "in sync", kind: "ok" };
  }

  /* The line under the invite link. `now` is server time. */
  function expiryText(room, now) {
    if (room.expires_at === null || room.expires_at === undefined) {
      return "The link works until the host has been away for 3 hours.";
    }
    const left = Math.max(0, room.expires_at - now);
    const h = Math.floor(left / 3600), m = Math.ceil((left % 3600) / 60);
    return "The host is away: the room ends in " + (h ? h + " h " : "") + m + " min unless they come back.";
  }

  // ------------------------------------------------------------------------------------ DOM helpers
  function h(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : String(value));
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child.nodeType ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function icon(name) {
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const p = document.createElementNS(NS, "path");
    p.setAttribute("d", ICON[name]);
    svg.append(p);
    return svg;
  }

  function session(key, value) {
    try {
      if (value === undefined) return root.sessionStorage.getItem(key);
      if (value === null) root.sessionStorage.removeItem(key);
      else root.sessionStorage.setItem(key, value);
    } catch (e) { /* private mode */ }
    return null;
  }

  // ------------------------------------------------------------------------------------ the panel
  function create(options) {
    const opt = options || {};
    const unit = opt.unit;
    if (!PAGES[unit]) throw new Error("AtriPartyUI needs a unit: watch, music or gallery");
    const words = Object.assign({ start: unit === "music" ? "Listen together" : "Watch together" }, opt.labels);
    const party = opt.party || root.AtriParty.create({ adapter: opt.adapter, client: opt.client || "flat" });
    const storeKey = "party:current:" + unit;
    const listeners = new Set();
    const buttons = new Set();
    let active = false, opened = false, busy = false, showQr = false, dragging = null;
    let hosted = [], signatures = {}, ticker = null, endedNote = "";

    // ---------------------------------------------------------------- skeleton
    const sec = {};
    for (const name of ["head", "now", "queue", "members", "perms", "invite", "foot", "idle"]) {
      sec[name] = h("section", { class: "party-sec party-sec-" + name });
    }
    const body = h("div", { class: "party-body" }, sec.idle, sec.now, sec.queue, sec.members, sec.perms, sec.invite);
    const panel = h("aside", { class: "party-panel", role: "dialog", "aria-label": words.start, hidden: true, tabindex: "-1" },
      sec.head, body, sec.foot);
    const chip = h("button", { type: "button", class: "party-chip", hidden: true, onclick: () => open() });
    const gate = h("div", { class: "party-gate", hidden: true },
      h("button", { type: "button", class: "party-btn party-btn-primary", onclick: () => { gate.hidden = true; party.resync(); } },
        icon("play"), "Join playback"),
      h("p", { text: "The browser waits for a click before it plays." }));
    const toasts = h("div", { class: "party-toast", role: "status", hidden: true });
    const box = h("div", { class: "party-root" }, panel, chip, gate, toasts);
    const home = () => opt.container || document.body;
    home().append(box);

    // Only what is inside the fullscreen element is drawn.
    function follow() {
      const full = document.fullscreenElement;
      const target = full && !/^(VIDEO|AUDIO|IMG|CANVAS|IFRAME)$/.test(full.tagName) ? full : home();
      if (box.parentNode !== target) target.append(box);
    }
    document.addEventListener("fullscreenchange", follow);
    // A page's keyboard shortcuts (space, arrows) must not fire from inside the panel.
    box.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && opened) close();
      e.stopPropagation();
    });
    // Nor its click handlers: a player closes or toggles on a click that bubbles up to it.
    for (const type of ["click", "dblclick", "pointerdown", "mousedown"]) box.addEventListener(type, (e) => e.stopPropagation());

    function toast(text, kind) {
      if (opt.toast) { opt.toast(text, kind || "ok"); return; }
      toasts.textContent = text;
      toasts.className = "party-toast is-" + (kind || "ok");
      toasts.hidden = false;
      clearTimeout(toast.timer);
      toast.timer = setTimeout(() => { toasts.hidden = true; }, 4000);
    }

    const run = (promise, done) => Promise.resolve(promise).then((ok) => {
      if (ok === false) toast("The room changed in the meantime. Try again.", "error");
      else if (done) toast(done);
      return ok !== false;
    }, (e) => { toast(e.message || "That did not work.", "error"); return false; });

    // ---------------------------------------------------------------- entries
    function entryView(entry, where) {
      const seen = entry.root !== undefined && entry.path !== undefined;
      const own = (opt.renderEntry && opt.renderEntry(entry, { where })) || {};
      const sub = own.sub !== undefined ? own.sub
        : [entry.duration ? clockText(entry.duration) : null, entry.added_by ? "added by " + entry.added_by : null]
          .filter(Boolean).join(" · ");
      const image = own.image !== undefined ? own.image : seen
        ? "/api/media/thumbnail?root=" + encodeURIComponent(entry.root) + "&path=" + encodeURIComponent(entry.path)
      // Not a folder this viewer sees: the room's own picture of the entry.
      : party.token ? "/api/party/" + encodeURIComponent(party.token) + "/cover?entry=" + encodeURIComponent(entry.entry_id) : null;
      const art = h("span", { class: "party-art" });
      if (image) {
        const img = h("img", { src: image, alt: "", loading: "lazy" });
        img.addEventListener("error", () => img.remove());
        art.append(img);
      }
      return [art, h("span", { class: "party-entry-text" },
        h("span", { class: "party-entry-title", text: own.title || entry.title }),
        sub ? h("span", { class: "party-entry-sub", text: sub }) : null)];
    }

    // ---------------------------------------------------------------- sections
    /* Redraws a section only when what it shows changed: rebuilding it under a pointer or the keyboard
     * focus on every heartbeat would take both away. */
    function draw(name, signature, build) {
      const text = JSON.stringify(signature);
      if (signatures[name] === text) return;
      signatures[name] = text;
      const nodes = build();
      sec[name].replaceChildren(...[nodes].flat(Infinity).filter(Boolean));
      sec[name].hidden = !sec[name].childNodes.length;
    }

    function drawHead(room) {
      draw("head", [active, room && room.host, party.connection], () => [
        h("div", { class: "party-head-text" },
          h("h2", { text: words.start }),
          active && room ? h("span", { class: "party-sub", text: "Hosted by " + room.host
            + (party.connection === "offline" ? " · reconnecting…" : "") }) : null),
        h("button", { type: "button", class: "party-icon-btn", "aria-label": "Close the panel", title: "Close", onclick: close }, icon("close")),
      ]);
    }

    function drawIdle() {
      draw("idle", [active, busy, hosted, endedNote], () => {
        if (active) return [];
        const mine = hosted.filter((r) => r.unit === unit);
        return [
          endedNote ? h("p", { class: "party-note", text: endedNote }) : null,
          h("p", { class: "party-help", text: "Start a room and send its invite link. Whoever opens it follows along in sync; you decide what signed-in members may do." }),
          mine.map((r) => h("div", { class: "party-hosted" },
            h("span", { class: "party-help", text: "You already host a room" + (r.title ? ": " + r.title : "") }),
            h("button", { type: "button", class: "party-btn", disabled: busy, onclick: () => join(r.token) }, "Rejoin it"))),
          h("button", { type: "button", class: "party-btn party-btn-primary", disabled: busy, onclick: () => start() },
            mine.length ? "Start a new room (ends the old one)" : "Start a room"),
        ];
      });
    }

    function drawNow(room) {
      const extra = active && opt.nowAction ? opt.nowAction() : null;
      draw("now", [active, room && room.now, room && room.clock.playing, room && room.queue.length > 0,
        party.can("control"), extra && extra.label], () => {
        if (!active || !room) return [];
        if (!room.now) {
          return [h("h3", { text: "Now playing" }), h("p", { class: "party-help", text: "Nothing yet." }),
            party.can("control") && room.queue.length
              ? h("button", { type: "button", class: "party-btn", onclick: () => run(party.play()) }, icon("play"), "Start the queue") : null];
        }
        const timed = room.now.kind !== "image";
        const control = party.can("control");
        return [
          h("h3", { text: "Now playing" }),
          h("div", { class: "party-entry is-now" }, entryView(room.now, "now")),
          h("div", { class: "party-transport" },
            control && timed ? h("button", { type: "button", class: "party-icon-btn party-toggle",
              "aria-label": room.clock.playing ? "Pause for everyone" : "Play for everyone",
              title: room.clock.playing ? "Pause for everyone" : "Play for everyone",
              onclick: () => run(room.clock.playing ? party.pause() : party.play()) },
            icon(room.clock.playing ? "pause" : "play")) : null,
            control && room.queue.length ? h("button", { type: "button", class: "party-icon-btn party-next", "aria-label": "Next", title: "Next in the queue",
              onclick: () => run(party.next()) }, icon("next")) : null,
            timed ? h("span", { class: "party-time" }) : null,
            extra ? h("button", { type: "button", class: "party-btn party-now-action", onclick: () => extra.run() }, extra.label) : null),
        ];
      });
      const time = sec.now.querySelector(".party-time");
      if (time && room && room.now) {
        time.textContent = clockText(party.position()) + (room.now.duration ? " / " + clockText(room.now.duration) : "")
          + (!room.clock.playing ? " · paused" : party.waiting() ? " · waiting for everyone" : "");
      }
    }

    function drawQueue(room) {
      if (dragging) return;
      const may = party.can("queue"), jump = party.can("play_now");
      draw("queue", [active, room && room.queue, may, jump], () => {
        if (!active || !room) return [];
        const list = h("ol", { class: "party-queue" }, room.queue.map((entry, index) => {
          const row = h("li", { class: "party-entry", "data-entry": entry.entry_id },
            may ? h("button", { type: "button", class: "party-grip", "aria-label": "Move " + entry.title + " (drag, or arrow keys)", title: "Drag to reorder" }, "⠿") : null,
            entryView(entry, "queue"),
            jump ? h("button", { type: "button", class: "party-icon-btn party-jump", "aria-label": "Play " + entry.title + " now", title: "Play now",
              onclick: () => run(party.playNow(entry.entry_id)) }, icon("play")) : null,
            may ? h("button", { type: "button", class: "party-icon-btn party-remove", "aria-label": "Remove " + entry.title, title: "Remove",
              onclick: () => run(party.remove(entry.entry_id)) }, icon("close")) : null);
          const grip = row.querySelector(".party-grip");
          if (grip) {
            grip.addEventListener("pointerdown", (e) => dragStart(e, row));
            grip.addEventListener("keydown", (e) => {
              const to = e.key === "ArrowUp" ? index - 1 : e.key === "ArrowDown" ? index + 1 : null;
              if (to === null) return;
              e.preventDefault();
              if (to < 0 || to >= room.queue.length) return;
              run(party.move(entry.entry_id, to)).then(() => {
                const again = sec.queue.querySelector('[data-entry="' + entry.entry_id + '"] .party-grip');
                if (again) again.focus();
              });
            });
          }
          return row;
        }));
        return [
          h("h3", { text: "Queue" + (room.queue.length ? " (" + room.queue.length + ")" : "") }),
          room.queue.length ? list : h("p", { class: "party-help", text: may ? "Empty. Add items from the library." : "Empty." }),
        ];
      });
    }

    // Reordering by pointer, not by HTML drag and drop: that one does not work with a finger.
    function dragStart(event, row) {
      if (event.button !== 0 || dragging) return;
      event.preventDefault();
      const list = row.parentNode;
      const from = [...list.children].indexOf(row);
      dragging = row;
      row.classList.add("is-dragged");
      const move = (e) => {
        const others = [...list.children].filter((n) => n !== row);
        const before = others.find((n) => {
          const r = n.getBoundingClientRect();
          return e.clientY < r.top + r.height / 2;
        });
        if (before !== row.nextSibling) list.insertBefore(row, before || null);
      };
      const done = (e) => {
        document.removeEventListener("pointermove", move, true);
        document.removeEventListener("pointerup", done, true);
        document.removeEventListener("pointercancel", done, true);
        const to = [...list.children].indexOf(row);
        row.classList.remove("is-dragged");
        dragging = null;
        signatures.queue = null;             // redraw from the room, whatever the answer
        if (e.type === "pointerup" && to !== from && to >= 0) run(party.move(row.dataset.entry, to)).then(render);
        else render();
      };
      document.addEventListener("pointermove", move, true);
      document.addEventListener("pointerup", done, true);
      document.addEventListener("pointercancel", done, true);
    }

    function drawMembers(room) {
      const host = party.can("host");
      const rows = active && room ? Object.entries(room.members).map(([id, m]) => {
        const badge = memberBadge(m, room);
        return { id, name: m.name, you: id === party.me, host: m.host, vr: m.client === "vr", signedIn: !!m.user, badge };
      }).sort((a, b) => (b.host - a.host) || a.name.localeCompare(b.name)) : [];
      draw("members", [rows, host], () => {
        if (!rows.length) return [];
        return [
          h("h3", { text: "Here (" + rows.length + ")" }),
          h("ul", { class: "party-members" }, rows.map((m) => h("li", { "data-member": m.id },
            h("span", { class: "party-name" }, m.name,
              m.you ? h("span", { class: "party-tag", text: "you" }) : null,
              m.host ? h("span", { class: "party-tag", text: "host" }) : null,
              m.vr ? h("span", { class: "party-tag", text: "VR" }) : null,
              m.signedIn ? null : h("span", { class: "party-tag", text: "view only" })),
            h("span", { class: "party-badge is-" + m.badge.kind, text: m.badge.text }),
            host && !m.you && !m.host && m.signedIn ? h("button", { type: "button", class: "party-link-btn party-make-host", title: "Hand the room over",
              onclick: () => run(party.setHost(m.id), m.name + " hosts the room now") }, "Make host") : null,
            host && !m.you && !m.host ? h("button", { type: "button", class: "party-link-btn party-kick", title: "Remove from the room",
              onclick: () => run(party.kick(m.id)) }, "Remove") : null))),
        ];
      });
    }

    function drawPerms(room) {
      draw("perms", [active, party.can("host"), room && room.perms, party.can("control"), party.can("queue"), party.can("play_now")], () => {
        if (!active || !room) return [];
        if (party.can("host")) {
          return [h("h3", { text: "Signed-in members may" }), PERM_TEXT.map(([key, text]) => {
            const input = h("input", { type: "checkbox", "data-perm": key });
            input.checked = !!room.perms[key];
            input.addEventListener("change", () => run(party.setPerms({ [key]: input.checked })).then((ok) => {
              if (!ok) input.checked = !input.checked;
            }));
            return h("label", { class: "party-check" }, input, text);
          })];
        }
        const mine = PERM_TEXT.filter(([key]) => party.can(key)).map(([, text]) => text.toLowerCase());
        return [h("p", { class: "party-help", text: mine.length ? "You may: " + mine.join(", ") + "." : "You are watching along; the host has the controls." })];
      });
    }

    function drawInvite(room) {
      draw("invite", [active, party.link, showQr, room && room.expires_at !== null,
        room && room.expires_at ? Math.ceil((room.expires_at - Date.now() / 1000) / 60) : 0], () => {
        if (!active || !room || !party.link) return [];
        const input = h("input", { type: "text", readonly: true, value: party.link, "aria-label": "Invite link" });
        input.addEventListener("focus", () => input.select());
        let code = null;
        if (showQr && root.AtriQR) {
          try { code = h("div", { class: "party-qr" }, root.AtriQR.svg(party.link)); } catch (e) { console.warn("party: QR", e); }
        }
        return [
          h("h3", { text: "Invite link" }),
          h("div", { class: "party-linkrow" }, input,
            h("button", { type: "button", class: "party-btn party-copy", onclick: () => copy(party.link, input) }, "Copy"),
            root.AtriQR ? h("button", { type: "button", class: "party-btn party-qr-toggle", "aria-pressed": String(showQr),
              onclick: () => { showQr = !showQr; render(); } }, "QR") : null),
          code,
          h("p", { class: "party-help party-expiry" + (room.expires_at ? " is-warn" : ""), text: expiryText(room, Date.now() / 1000) }),
        ];
      });
    }

    async function copy(text, input) {
      try {
        await root.navigator.clipboard.writeText(text);
      } catch (e) {                          // no clipboard over plain http
        input.select();
        if (!document.execCommand("copy")) { toast("Select the link and copy it.", "error"); return; }
      }
      toast("Link copied");
    }

    function drawFoot(room) {
      draw("foot", [active, party.can("host")], () => {
        if (!active || !room) return [];
        const host = party.can("host");
        return [
          h("button", { type: "button", class: "party-btn party-leave", title: host ? "The room stays open for 3 hours" : "",
            onclick: () => leave() }, "Leave"),
          host ? h("button", { type: "button", class: "party-btn party-end", onclick: (e) => {
            const btn = e.currentTarget;
            if (!btn.dataset.sure) {                 // a second click, no dialog over a fullscreen player
              btn.dataset.sure = "1";
              btn.textContent = "End it for everyone?";
              setTimeout(() => { delete btn.dataset.sure; btn.textContent = "End room"; }, 4000);
              return;
            }
            run(party.end());
          } }, "End room") : null,
        ];
      });
    }

    function drawChip(room) {
      const late = active && room ? Object.values(room.members).filter((m) => memberBadge(m, room).kind === "warn").length : 0;
      const count = active && room ? Object.keys(room.members).length : 0;
      chip.hidden = !active || opened;
      const signature = JSON.stringify([count, late]);
      if (signatures.chip !== signature) {
        signatures.chip = signature;
        chip.replaceChildren(...[icon("people"), h("span", { text: String(count) }),
          late ? h("span", { class: "party-badge is-warn", text: late + " behind" }) : null].filter(Boolean));
        chip.setAttribute("aria-label", words.start + ": " + count + " here" + (late ? ", " + late + " behind" : ""));
      }
      for (const btn of buttons) {
        btn.classList.toggle("is-live", active);
        const n = btn.querySelector(".party-count");
        if (n) { n.textContent = active ? String(count) : ""; n.hidden = !active; }
        btn.setAttribute("aria-pressed", String(opened));
      }
    }

    function render() {
      const room = party.room;
      drawChip(room);
      if (!active) gate.hidden = true;
      if (!opened) return;
      drawHead(room);
      drawIdle();
      drawNow(room);
      drawQueue(room);
      drawMembers(room);
      drawPerms(room);
      drawInvite(room);
      drawFoot(room);
    }

    function changed() {
      render();
      for (const fn of listeners) {
        try { fn(party.room); } catch (e) { console.error(e); }
      }
    }

    // ---------------------------------------------------------------- opening and joining
    function open() {
      follow();
      opened = true;
      panel.hidden = false;
      signatures = {};
      render();
      panel.focus({ preventScroll: true });
      clearInterval(ticker);
      ticker = setInterval(render, 1000);
      if (!active) party.hosted().then((rooms) => { hosted = rooms; render(); }, () => {});
    }

    function close() {
      opened = false;
      panel.hidden = true;
      clearInterval(ticker);
      render();
    }

    function entered() {
      if (!party.token) return false;
      endedNote = "";
      if (party.room.unit !== unit) {                 // a link of another unit: its own page takes over
        const url = PAGES[party.room.unit] + "?party=" + encodeURIComponent(party.token);
        root.location.assign(url);
        return false;
      }
      active = true;
      session(storeKey, party.token);
      if (opt.onEnter) opt.onEnter(party);
      changed();
      return true;
    }

    async function enter(action) {
      if (busy) return false;
      busy = true;
      render();
      try {
        if (active) await leave();
        await action();
        return entered();
      } catch (e) {
        const text = END_TEXT[e.code] || (e.status === 401 ? "Sign in to start a room." : e.message) || "The room could not be reached.";
        toast(text, "error");
        return false;
      } finally {
        busy = false;
        render();
      }
    }

    async function start(what) {
      const chosen = what || (opt.startWhat && opt.startWhat()) || {};
      const ok = await enter(() => party.start(Object.assign({ unit }, chosen)));
      if (ok) open();
      return ok;
    }

    const join = (token) => enter(() => party.join(token));
    const leave = () => party.leave();

    async function resume() {
      const url = new URL(root.location.href);
      const invited = url.searchParams.get("party");
      if (invited) {
        url.searchParams.delete("party");
        root.history.replaceState(root.history.state, "", url.pathname + url.search + url.hash);
        const ok = await join(invited);
        if (ok) open();
        return ok;
      }
      const token = session(storeKey);
      if (!token) return false;
      try {
        await party.join(token);
      } catch (e) {
        session(storeKey, null);
        return false;
      }
      return entered();
    }

    party.on("state", () => { if (active) changed(); });
    party.on("members", () => { if (active) render(); });
    party.on("connection", () => { if (active) render(); });
    party.on("blocked", () => { follow(); gate.hidden = false; });
    // A command's error (it has a status) is reported by whoever sent the command.
    party.on("error", (e) => { if (!e.status) toast(e.message || "The room could not play this.", "error"); });
    party.on("ended", (reason) => {
      session(storeKey, null);
      if (!active) return;
      active = false;
      gate.hidden = true;
      hosted = [];
      endedNote = END_TEXT[reason] || "";
      if (endedNote) toast(endedNote, reason === "gone" ? "ok" : "error");
      if (opt.onExit) opt.onExit(reason);
      changed();
    });

    // ---------------------------------------------------------------- for the page
    const playNow = (item, pos) => run(party.playNow(plain(item), pos), "Playing in the room");
    const enqueue = (items) => run(party.enqueue([].concat(items).map(plain)), "Added to the room queue");
    const plain = (item) => ({ root: item.root, path: item.path, title: item.title });

    return {
      party,
      get active() { return active; },
      get room() { return party.room; },
      get isOpen() { return opened; },
      can: (what) => active && party.can(what),
      open, close,
      toggle: () => (opened ? close() : open()),
      start, join, leave, resume,
      playNow, enqueue,
      actions(item) {
        if (!active || !item || !item.path) return [];
        const out = [];
        if (party.can("play_now")) out.push({ id: "play_now", label: "Play now in room", run: () => playNow(item) });
        if (party.can("queue")) out.push({ id: "enqueue", label: "Add to room queue", run: () => enqueue(item) });
        return out;
      },
      button(how) {
        const o = how || {};
        const btn = h("button", { type: "button", class: "party-open " + (o.className || ""), title: o.label || words.start,
          "aria-label": o.label || words.start },
        o.icon === false ? null : icon("people"),
        o.label === "" ? null : h("span", { class: "party-open-label", text: o.label || words.start }),
        h("span", { class: "party-count", hidden: true }));
        btn.addEventListener("click", (e) => { e.stopPropagation(); if (opened) close(); else open(); });
        for (const old of buttons) if (!old.isConnected && old !== btn) buttons.delete(old);
        buttons.add(btn);
        render();
        return btn;
      },
      on(name, fn) {
        if (name !== "change") throw new Error("unknown event " + name);
        listeners.add(fn);
        return () => listeners.delete(fn);
      },
    };
  }

  root.AtriPartyUI = { create, memberBadge, expiryText, clockText };
})(typeof globalThis !== "undefined" ? globalThis : this);
