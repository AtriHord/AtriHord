"""The review queue: which downloaded files do not belong to the account they came from, and the automatic trash pass.

/api/media/review* (the queue and the pass), /api/media/training* and /api/media/labels* (the person's own answers, by
which the rules are measured) and /api/media/profiles* (what an account posts, and what its files are exempt from).
Every route is the admin's. The rules themselves are data (builtin_rules.py, rules.py); most look at the tags
that the indexer gets from the vision worker.

/api/media/rules* is the rule designer (designer.py): what the rules are, what one would do to the library, and which
may trash without a person (rule_store.py).

Nothing runs by itself: the pass starts after a scan, for the rules that are trusted to trash: in Settings, Image
processing, until the designer has saved once, and in the designer from then on.

Moved out of server.py as it was (SERVER_MODULES_PLAN.md, phase S7): the names of server.py it uses are NAMES below,
bound by register(); its routes are collected in `routes` and put on the module's blueprint there. The key
"auto_trash_reasons" of config.json is where it was before, and the tables (suggestions, labels, profiles) are the AI
store's (media_ai.py, in the core): they stay when the module goes.
"""
import json
import os
import threading
import time

from flask import Response, jsonify, request

import media_ai
import module_host

from . import designer as rule_designer
from . import files
from . import media_review
from . import rule_store
from . import rules

# What this file uses of server.py (the exports where MODULES is made).
NAMES = ("BASE_DIR", "CONFIG", "DELETE_BAN", "DELETE_RELEASE", "_favorites_data", "_favorites_lock",
         "_read_shares_unlocked", "build_entries_for", "get_authenticated_user", "media_dimensions_map",
         "path_allowed_by_share", "require_admin", "resolve_media_path", "root_visible_to", "roots_for_user",
         "share_root_of", "trash_resolved")
require_admin = module_host.late_decorator(globals(), "require_admin")
routes = module_host.Routes()
DESIGNER = None         # designer.Designer, made by register()

# The setting: a field in Settings, Image processing (core.settings).
# Rules whose pending suggestions are trashed without review. Everything else waits in the review queue.
DEFAULTS = {"auto_trash_reasons": ["no subject", "screenshot in a photo profile"]}
FIELDS = [
    {"key": "auto_trash_reasons", "type": "multi", "options": list(media_review.RULES),
     "label": "Rules that trash without review", "danger": True,
     "help": "Pending suggestions of these rules go straight to the trash with a ban (restorable from the trash). Every other rule waits in the review queue."},
]


def configured_reasons():
    """The rules that config.json trusts to trash without review, known rules only."""
    configured = CONFIG.get("auto_trash_reasons")
    if not isinstance(configured, list):
        return tuple(media_review.AUTO_TRASH_REASONS)
    return tuple(r for r in media_review.RULES if r in configured)


def auto_trash_reasons():
    """The rules that trash without review: the rule file's once there is one, else config.json's."""
    store = media_review.STORE
    store.state()                       # looks whether the file is there, or another one
    return store.trusted() if store.custom else configured_reasons()


def shown_reasons():
    """What the settings field shows: of the rules it offers, those that trash without review."""
    return [r for r in media_review.RULES if r in auto_trash_reasons()]


def check_settings(values):
    """Once the designer has saved, this field would be a way round the step that shows what a rule trashes."""
    if (media_review.STORE.state()["custom"] and "auto_trash_reasons" in values
            and set(values["auto_trash_reasons"] or ()) != set(shown_reasons())):
        return {"auto_trash_reasons": "The rules are kept in the rule designer now (media page, Rules): change it there."}
    return {}


# ---------------------------------------------------------------------------
# What the rules may know besides the AI index, and what they may never trash
# ---------------------------------------------------------------------------

def all_favourites():
    """{(root, path), ...} of every account."""
    with _favorites_lock:
        return {(root, path) for roots in _favorites_data().values() for root, paths in roots.items() for path in paths}


def shared_test():
    """A function (root, path) -> is it within a link that works now; None if there is no such link. An unreadable
    list of links raises: whoever asks because of it wants to trash something."""
    now = time.time()
    fixed, live = set(), []
    for share in _read_shares_unlocked():
        if share.get("revoked") or (share.get("expires_at") and now >= float(share["expires_at"])):
            continue
        if share["kind"] == "query":
            live.append(share)
        else:
            for item in share.get("items", []) if share["kind"] == "pool" else [share]:
                fixed.add((share_root_of(item), item["path"].strip("/")))
    if not fixed and not live:
        return None

    def test(root, path):
        end = len(path)
        while end > 0:                  # the file itself, then every folder it is in
            if (root, path[:end]) in fixed:
                return True
            end = path.rfind("/", 0, end)
        return (root, "") in fixed or any(path_allowed_by_share(share, path, root) for share in live)
    return test


def may_trash(conn, reason, media_ids, shapes):
    """(ids the automatic pass may trash for this reason, how many are protected, how many the rules of today do not
    give it any more). Protected: anybody's favourite, and what a working share link reaches."""
    table = files.Library(conn, media_review.WORLD, shapes or {}, media_ids)
    kept = table.flag("favourite", None)[0] | table.flag("shared", None)[0]
    wanted = [True] * table.n
    if shapes is not None:
        decision = rules.Decision(media_review.rules_in_force(), table)
        wanted = [i >= 0 and decision.rules[i]["reason"] == reason and decision.rules[i]["outcome"] == "trash"
                  for i in decision.winner.tolist()]
    go = {mid for mid, k, w, d in zip(table.ids.tolist(), kept.tolist(), wanted, table.decided.tolist())
          if w and not k and not d}
    return go, int(sum(1 for k, w in zip(kept.tolist(), wanted) if k and w)), wanted.count(False)


# ---------------------------------------------------------------------------
# The review queue
# ---------------------------------------------------------------------------
# Every route here PROPOSES. The sweep writes rows and stops; accepting one is
# a separate request from a person, and it then goes down the same trash-and-
# ban path as deleting by hand. Nothing in this file deletes on its own.

@routes.route("/api/media/profiles", methods=["GET"])
@require_admin
def media_profiles():
    """Accounts, what they look like, and what they have been marked as."""
    try:
        conn = media_ai.connect(BASE_DIR)
        shapes = media_review.profile_shapes(conn)
    except Exception as exc:
        print(f"[Warning] profiles unavailable: {exc}")
        return jsonify({"items": []})
    items = sorted(shapes.values(), key=lambda p: -p["files"])
    return jsonify({"items": items[:1000], "total": len(items)})


@routes.route("/api/media/profiles/<source>/<handle>", methods=["POST"])
@require_admin
def media_profile_mark(source, handle):
    """Mark an account, or clear the mark and fall back to what the files say."""
    body = request.get_json(silent=True) or {}
    kind = (body.get("kind") or "").strip().lower()
    if kind not in ("", media_review.KIND_PHOTO, media_review.KIND_ANIME,
                    media_review.KIND_MIXED):
        return jsonify({"error": "unknown kind"}), 400
    # Absent means "leave it alone", so marking a kind does not silently reset
    # exemptions set earlier, and setting an exemption does not clear the kind.
    raw_exempt = body.get("exempt")
    if raw_exempt is None and body.get("allow_sketch") is not None:
        # The older single-flag form, still accepted.
        raw_exempt = ["sketch"] if body.get("allow_sketch") else []
    conn = media_ai.connect(BASE_DIR)

    row = conn.execute("SELECT kind, exempt FROM profiles"
                       " WHERE source=? AND handle=?", (source, handle)).fetchone()
    now_kind = kind or (row["kind"] if row else "")
    if raw_exempt is None:
        now_exempt = media_review.parse_exempt(row["exempt"] if row else "")
    else:
        if isinstance(raw_exempt, str):
            raw_exempt = raw_exempt.split(",")
        unknown = [str(x) for x in raw_exempt
                   if str(x).strip() not in media_review.EXEMPT_KEYS]
        if unknown:
            return jsonify({"error": "unknown exemption(s): %s" % ", ".join(unknown),
                            "known": list(media_review.EXEMPT_KEYS)}), 400
        now_exempt = media_review.parse_exempt(",".join(str(x) for x in raw_exempt))

    # The row exists to carry EITHER a kind or an exemption. Deleting it when
    # the kind is cleared would throw the exemptions away with it.
    if not now_kind and not now_exempt:
        conn.execute("DELETE FROM profiles WHERE source=? AND handle=?",
                     (source, handle))
    else:
        conn.execute(
            "INSERT INTO profiles (source, handle, kind, exempt, updated_at)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT(source, handle)"
            " DO UPDATE SET kind=excluded.kind, exempt=excluded.exempt,"
            " updated_at=excluded.updated_at",
            (source, handle, now_kind, ",".join(sorted(now_exempt)), time.time()))
    conn.commit()
    DESIGNER.accounts_changed()
    return jsonify({"ok": True, "source": source, "handle": handle,
                    "kind": now_kind or None, "exempt": sorted(now_exempt)})


_review_sweep = {"running": False, "at": 0.0, "result": None}
_review_auto = {"running": False, "started": 0.0, "finished": 0.0, "total": 0,
                "done": 0, "trashed": 0, "missing": 0, "failed": 0,
                "batches": [], "by_reason": {}, "error": None}
AUTO_TRASH_CHUNK = 500


def auto_trash_pending():
    """Trash every pending suggestion of a rule the user trusts to act alone.

    See media_review.AUTO_TRASH_REASONS for which rules and why. It goes
    through trash_resolved - the same trash, ban and tombstone path as a review
    discard - so every file stays restorable, and each batch manifest names the
    rule instead of a person. No LABEL is written: a label is a person's
    judgement, and counting the rule's own actions as confirmations would let
    its precision grade itself. Chunks of AUTO_TRASH_CHUNK keep one trash batch
    to a size a restore can still be reasoned about.

    Left alone, and left in the queue for a person: anybody's favourite, and
    what a working share link reaches (may_trash). Once the owner has saved
    rules of their own, every file is asked about again first: a suggestion from before a
    change is not trashed on the strength of the rule as it was.
    """
    reasons = auto_trash_reasons()
    st = _review_auto
    for key in ("protected", "outdated"):   # only there when there were any
        st.pop(key, None)
    st.update({"running": True, "started": time.time(), "finished": 0.0, "total": 0,
               "done": 0, "trashed": 0, "missing": 0, "failed": 0,
               "batches": [], "by_reason": {}, "error": None})
    try:
        conn = media_ai.connect(BASE_DIR)
        shapes = media_review.profile_shapes(conn) if media_review.STORE.touched() else None
        holes = ",".join("?" * len(reasons))
        rows = conn.execute(
            "SELECT s.media_id, s.reason, m.root, m.path FROM suggestions s"
            " JOIN media m ON m.id = s.media_id"
            " WHERE s.state = 'pending' AND m.trashed IS NULL"
            f" AND s.reason IN ({holes})", list(reasons)).fetchall()
        st["total"] = len(rows)
        # One rule per trash batch, named in its manifest, so undoing what one
        # rule did is a list of batches rather than a search through mixed ones.
        work = []
        for reason in reasons:
            mine = [r for r in rows if r["reason"] == reason]
            work += [(reason, mine[i:i + AUTO_TRASH_CHUNK])
                     for i in range(0, len(mine), AUTO_TRASH_CHUNK)]
        for reason, chunk in work:
            user = {"username": "auto: " + reason}
            resolved, ids = [], {}
            go, protected, outdated = may_trash(conn, reason, [r["media_id"] for r in chunk], shapes)
            for key, n in (("protected", protected), ("outdated", outdated)):
                if n:
                    st[key] = st.get(key, 0) + n
            for r in chunk:
                if r["media_id"] not in go:
                    continue
                full = resolve_media_path(r["root"], r["path"])
                if not full or not os.path.exists(full):
                    st["missing"] += 1
                    continue
                resolved.append((r["root"], r["path"], full))
                ids[(r["root"], r["path"])] = r["media_id"]
            if resolved:
                batch, deleted, _notes, failed = trash_resolved(resolved, DELETE_BAN, user)
                st["batches"].append(batch)
                st["trashed"] += len(deleted)
                st["by_reason"][reason] = st["by_reason"].get(reason, 0) + len(deleted)
                st["failed"] += len(failed)
                now = time.time()
                conn.executemany(
                    "UPDATE suggestions SET state='deleted', decided_at=?"
                    " WHERE media_id=? AND state='pending'",
                    [(now, ids[(d["root"], d["path"])]) for d in deleted])
                conn.commit()
            st["done"] += len(chunk)
    except Exception as exc:
        st["error"] = str(exc)
        print(f"[Warning] auto-trash failed: {exc}")
    finally:
        st["running"] = False
        st["finished"] = time.time()


def start_auto_trash():
    """Start the pass in the background; False if one is running or no rule is trusted."""
    if _review_auto["running"] or not auto_trash_reasons():
        return False
    _review_auto["running"] = True        # claimed before the thread exists
    threading.Thread(target=auto_trash_pending, daemon=True, name="auto-trash").start()
    return True


@routes.route("/api/media/review/auto", methods=["GET", "POST"])
@require_admin
def media_review_auto():
    """Status of the automatic trash pass; POST starts one now."""
    started = start_auto_trash() if request.method == "POST" else False
    return jsonify(dict(_review_auto, started=started,
                        reasons=list(auto_trash_reasons())))


@routes.route("/api/media/review/scan", methods=["POST"])
@require_admin
def media_review_scan():
    """Re-read every tagged file and refresh the queue.

    Synchronous: it is a few seconds over a few thousand rows, and a
    background job here would need its own progress channel to say something
    the caller already knows.
    """
    if _review_sweep["running"]:
        return jsonify({"error": "a scan is already running"}), 409
    _review_sweep["running"] = True
    try:
        conn = media_ai.connect(BASE_DIR)
        result = media_review.sweep(conn)
    except Exception as exc:
        print(f"[Warning] review sweep failed: {exc}")
        return jsonify({"error": str(exc)}), 500
    finally:
        _review_sweep["running"] = False
    _review_sweep.update({"at": time.time(), "result": result})
    # Rules the user trusts to act alone are applied straight after the scan,
    # in the background - trashing thousands of files takes minutes.
    result = dict(result, auto_trash_started=start_auto_trash())
    return jsonify(result)


@routes.route("/api/media/review", methods=["GET"])
@require_admin
def media_review_queue():
    """What the sweep thinks does not belong, worst first."""
    user = get_authenticated_user()
    try:
        limit = min(500, max(1, int(request.args.get("limit", 100))))
    except ValueError:
        limit = 100
    state = (request.args.get("state") or "pending").strip().lower()
    if state not in ("pending", "kept", "deleted"):
        state = "pending"

    # KEYSET paging, not OFFSET. The queue shrinks while it is being worked -
    # deciding a batch removes those rows from `pending` - so the Nth row is
    # not the same row it was a moment ago, and an offset would step straight
    # over as many suggestions as had just been decided. Resuming from the last
    # row actually seen cannot skip anything, however much the list moved.
    after_score = request.args.get("after_score")
    after_id = request.args.get("after_id")
    # One rule at a time when the person asks for it: working through one kind
    # of suggestion in a row is quicker, and the answers more consistent, than
    # a queue that mixes food photos with sketches.
    reason = (request.args.get("reason") or "").strip()
    where = "s.state = ? AND m.trashed IS NULL"
    args = [state]
    if reason:
        where += " AND s.reason = ?"
        args.append(reason)
    if after_score is not None and after_id is not None:
        try:
            # Same tuple as the sort: score descending, then media_id ascending
            # to break ties, so "after" means strictly later in that order.
            args += [float(after_score), float(after_score), int(after_id)]
            where += " AND (COALESCE(s.score, 0) < ?" \
                     " OR (COALESCE(s.score, 0) = ? AND s.media_id > ?))"
        except (TypeError, ValueError):
            pass
    args.append(limit)

    conn = media_ai.connect(BASE_DIR)
    rows = conn.execute(
        "SELECT s.media_id, s.reason, s.detail, s.score, m.root, m.path"
        " FROM suggestions s JOIN media m ON m.id = s.media_id"
        f" WHERE {where}"
        " ORDER BY COALESCE(s.score, 0) DESC, s.media_id LIMIT ?", args).fetchall()

    allowed = {r["id"] for r in roots_for_user(user)}
    wanted = [(r["root"], r["path"], False) for r in rows if r["root"] in allowed]
    entries = {(e["root"], e["path"]): e for e in build_entries_for(wanted)}

    items = []
    for r in rows:
        entry = entries.get((r["root"], r["path"]))
        if not entry:
            continue
        items.append({**entry, "media_id": r["media_id"], "reason": r["reason"],
                      "detail": r["detail"], "score": r["score"],
                      "profile": (media_review.profile_of(r["path"]) or (None, None))[1]})

    counts = {r["state"]: r["n"] for r in conn.execute(
        "SELECT state, COUNT(*) AS n FROM suggestions GROUP BY state")}
    # Per-rule counts for the picker, over what the queue can actually show (a
    # trashed file is not in it). First page only: paging does not change
    # which rules have something waiting.
    reasons = None
    if after_id is None:
        reasons = [{"reason": r["reason"], "n": r["n"]} for r in conn.execute(
            "SELECT s.reason AS reason, COUNT(*) AS n FROM suggestions s"
            " JOIN media m ON m.id = s.media_id"
            " WHERE s.state = 'pending' AND m.trashed IS NULL"
            " GROUP BY s.reason ORDER BY n DESC")]
    try:
        stats = media_review.label_stats(conn)
    except Exception as exc:
        print(f"[Warning] label stats failed: {exc}")
        stats = {}
    last = rows[-1] if rows else None
    in_view = None
    if reasons is not None:
        in_view = sum(r["n"] for r in reasons if not reason or r["reason"] == reason)
    return jsonify({"items": items, "counts": counts, "state": state,
                    "reason": reason or None, "reasons": reasons,
                    "pending_in_view": in_view,
                    "stats": stats,
                    "has_more": len(rows) == limit,
                    "next_score": (last["score"] if last else None) or 0,
                    "next_id": last["media_id"] if last else None})


@routes.route("/api/media/review/decide", methods=["POST"])
@require_admin
def media_review_decide():
    """Keep or delete reviewed files. Deleting goes through the ordinary
    trash, including the ban that keeps a file from coming back."""
    user = get_authenticated_user()
    body = request.get_json(silent=True) or {}
    ids = [int(i) for i in (body.get("media_ids") or []) if str(i).isdigit()]
    decision = (body.get("decision") or "").strip().lower()
    mode = DELETE_BAN if body.get("mode", "ban") == "ban" else DELETE_RELEASE
    if not ids:
        return jsonify({"error": "nothing to decide on"}), 400
    if decision not in ("keep", "keep_anyway", "delete"):
        return jsonify(
            {"error": "decision must be keep, keep_anyway or delete"}), 400

    conn = media_ai.connect(BASE_DIR)
    holes = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT id, root, path FROM media WHERE id IN ({holes})", ids).fetchall()

    # A durable label for every decision, in both branches. `suggestions` is
    # queue state - it tracks what still needs looking at - while `labels` is
    # the record of what was judged, and that has to outlive the file.
    shapes = {}
    try:
        shapes = media_review.profile_shapes(conn)
    except Exception:
        pass

    facts = media_review.facts_of(conn, ids)

    def label_all(verdict, acted, only=None):
        for r in rows:
            if only is not None and (r["root"], r["path"]) not in only:
                continue
            try:
                media_review.record_label(
                    conn, r["id"], r["path"], r["root"], "review", verdict,
                    acted=acted, by=user["username"], shapes=shapes, facts=facts.get(r["id"]))
            except Exception as exc:
                print(f"[Warning] label not recorded for {r['path']}: {exc}")

    if decision in ("keep", "keep_anyway"):
        # Both leave the file alone; they differ in what they say about the
        # RULE. "keep" means the suggestion was wrong. "keep_anyway" means it
        # was right and the file is wanted regardless - which is a correct
        # flag, and must not be recorded as a false positive or the next
        # classifier learns to stop finding these.
        label_all(media_review.VERDICT_BELONGS if decision == "keep"
                  else media_review.VERDICT_NOT, "kept")
        conn.executemany(
            "UPDATE suggestions SET state='kept', decided_at=? WHERE media_id=?",
            [(time.time(), i) for i in ids])
        conn.commit()
        return jsonify({"kept": len(ids), "decision": decision,
                        "stats": media_review.label_stats(conn)})

    resolved, failed = [], []
    for r in rows:
        if not root_visible_to(user, r["root"]):
            failed.append({"path": r["path"], "error": "forbidden"})
            continue
        full = resolve_media_path(r["root"], r["path"])
        if not full or not os.path.exists(full):
            failed.append({"path": r["path"], "error": "not found"})
            continue
        resolved.append((r["root"], r["path"], full))

    done_paths = {(r[0], r[1]) for r in resolved}
    # BEFORE the files move: record_label reads the file's tags, and the row
    # is about to be marked trashed.
    label_all(media_review.VERDICT_NOT, "deleted", only=done_paths)

    batch, deleted, notes, more_failed = trash_resolved(resolved, mode, user)
    failed.extend(more_failed)
    done = {(d["root"], d["path"]) for d in deleted}
    conn.executemany(
        "UPDATE suggestions SET state='deleted', decided_at=? WHERE media_id=?",
        [(time.time(), r["id"]) for r in rows if (r["root"], r["path"]) in done])
    conn.commit()
    return jsonify({"batch": batch, "deleted": len(deleted), "failed": failed,
                    "mode": mode})


@routes.route("/api/media/training", methods=["GET"])
@require_admin
def media_training_queue():
    """A random sample to judge blind.

    The response deliberately does NOT say whether the rules flagged a file,
    what reason they gave or what they scored. A label cast while looking at
    the machine's opinion is a vote on that opinion, and the whole point of
    this queue is a judgement the rules did not influence.
    """
    user = get_authenticated_user()
    try:
        limit = min(100, max(1, int(request.args.get("limit", 24))))
    except ValueError:
        limit = 24

    conn = media_ai.connect(BASE_DIR)
    try:
        rows = media_review.sample_for_training(conn, limit)
    except Exception as exc:
        print(f"[Warning] training sample failed: {exc}")
        rows = []

    allowed = {r["id"] for r in roots_for_user(user)}
    wanted = [(r["root"], r["path"], False) for r in rows if r["root"] in allowed]
    entries = {(e["root"], e["path"]): e for e in build_entries_for(wanted)}

    # Other files from the same account, as the reference to judge against.
    # Fetched per profile rather than per file so a batch of 24 costs one
    # query per distinct account, and the same strip is reused across a
    # profile's several files in the sample.
    wanted_profiles = {}
    for r in rows:
        who = media_review.profile_of(r["path"])
        if who:
            wanted_profiles.setdefault(who, []).append(r["path"])
    siblings = {}
    for who, own in wanted_profiles.items():
        prefix = f"{who[0]}/{who[1]}/"
        try:
            near = conn.execute(
                "SELECT root, path FROM media WHERE path LIKE ? AND trashed IS NULL"
                " ORDER BY RANDOM() LIMIT 12", (prefix + "%",)).fetchall()
        except Exception:
            near = []
        picked = [(n["root"], n["path"], False) for n in near
                  if n["path"] not in own and n["root"] in allowed][:4]
        siblings[who] = [{"root": e["root"], "path": e["path"],
                          "mtime": e["mtime"], "type": e.get("type")}
                         for e in build_entries_for(picked)]

    items = []
    for r in rows:
        entry = entries.get((r["root"], r["path"]))
        if not entry:
            continue
        who = media_review.profile_of(r["path"])
        items.append({**entry, "media_id": r["id"],
                      "profile": who[1] if who else None,
                      "siblings": siblings.get(who, [])})

    try:
        stats = media_review.label_stats(conn)
    except Exception as exc:
        print(f"[Warning] label stats failed: {exc}")
        stats = {}
    return jsonify({"items": items, "stats": stats})


@routes.route("/api/media/training/decide", methods=["POST"])
@require_admin
def media_training_decide():
    """Record a blind judgement. This queue LABELS; it does not delete.

    A file judged not to belong is left exactly where it is - the training
    sample has to stay a random sample of the library, and quietly deleting
    from it would make the next sample a sample of what survived previous
    rounds of judgement.
    """
    user = get_authenticated_user()
    body = request.get_json(silent=True) or {}

    # A batch, because the page stages answers and sends them together - one
    # request per click made a slip permanent before it was visible. The
    # single-answer form is still accepted.
    batch = body.get("decisions")
    if batch is None:
        batch = [{"media_id": body.get("media_id"),
                  "verdict": body.get("verdict")}]
    if not isinstance(batch, list) or not batch:
        return jsonify({"error": "nothing to record"}), 400

    verdicts = (media_review.VERDICT_BELONGS, media_review.VERDICT_NOT,
                media_review.VERDICT_UNSURE)
    wanted = {}
    for item in batch:
        verdict = (str(item.get("verdict") or "")).strip().lower()
        if verdict not in verdicts:
            return jsonify({"error": f"unknown verdict: {verdict}"}), 400
        try:
            wanted[int(item.get("media_id"))] = verdict
        except (TypeError, ValueError):
            return jsonify({"error": "media_id required"}), 400

    conn = media_ai.connect(BASE_DIR)
    holes = ",".join("?" * len(wanted))
    rows = conn.execute(
        f"SELECT id, root, path FROM media WHERE id IN ({holes})",
        list(wanted)).fetchall()
    if not rows:
        return jsonify({"error": "no such file"}), 404
    try:
        shapes = media_review.profile_shapes(conn)
    except Exception:
        shapes = {}

    facts = media_review.facts_of(conn, list(wanted))
    recorded, refused = 0, []
    for row in rows:
        if not root_visible_to(user, row["root"]):
            refused.append(row["path"])
            continue
        media_review.record_label(conn, row["id"], row["path"], row["root"],
                                  "training", wanted[row["id"]], acted="none",
                                  by=user["username"], shapes=shapes, facts=facts.get(row["id"]))
        recorded += 1
    if refused:
        return jsonify({"error": "Forbidden", "paths": refused}), 403
    return jsonify({"ok": True, "recorded": recorded,
                    "stats": media_review.label_stats(conn)})


@routes.route("/api/media/labels/mine", methods=["GET"])
@require_admin
def media_labels_mine():
    """Your own answers, for checking. Suspicious ones first, then newest.

    The suspicion check is internal-consistency only - the same post answered
    two ways, near-identical pictures answered two ways, a lone odd answer in
    an otherwise consistent account. Deliberately NOT "the rules disagree with
    you": the rules are what these labels measure, and grading the labels by
    them would be circular.
    """
    user = get_authenticated_user()
    # Disagreement is the default because it is the only view with a job:
    # the rest of the panel just lists answers back, while this one is where
    # the rules are wrong and where a learned rule gets its training signal.
    verdict = (request.args.get("verdict") or "disagree").strip().lower()
    if verdict not in ("belongs", "not_belongs", "unsure", "all", "disagree"):
        verdict = "disagree"
    try:
        limit = min(300, max(1, int(request.args.get("limit", 60))))
    except ValueError:
        limit = 60

    conn = media_ai.connect(BASE_DIR)
    try:
        suspects = {x["label_id"]: x for x in media_review.suspect_labels(conn, 300)}
    except Exception as exc:
        print(f"[Warning] suspect labels failed: {exc}")
        suspects = {}

    media_review.facts_column(conn)
    sql = ("SELECT id, root, path, profile, verdict, tags, facts, decided_at FROM labels"
           " WHERE queue = 'training'")
    args = []
    if verdict not in ("all", "disagree"):
        sql += " AND verdict = ?"
        args.append(verdict)
    elif verdict == "disagree":
        sql += " AND verdict != 'unsure'"
    sql += " ORDER BY decided_at DESC"
    if verdict != "disagree":
        sql += " LIMIT ?"
        args.append(limit)
    rows = conn.execute(sql, args).fetchall()

    # What the tagger would say about each, judged on the snapshot taken when
    # the answer was given but with today's rules.
    try:
        shapes = media_review.profile_shapes(conn)
    except Exception:
        shapes = {}
    opinions = dict(zip((r["id"] for r in rows), media_review.judge_many(media_review.as_labelled(rows, shapes))))

    if verdict == "disagree":
        # A disagreement in either direction: something the rules missed, or
        # something they flagged that the user kept.
        rows = [r for r in rows
                if bool(opinions.get(r["id"]))
                != (r["verdict"] == media_review.VERDICT_NOT)][:limit]

    allowed = {r["id"] for r in roots_for_user(user)}
    wanted = [(r["root"], r["path"], False) for r in rows if r["root"] in allowed]
    entries = {(e["root"], e["path"]): e for e in build_entries_for(wanted)}

    # The account strip again - the same reference the answer was given
    # against, so a re-check is made on the same evidence.
    strips = {}
    for r in rows:
        who = media_review.profile_of(r["path"])
        if not who or who in strips:
            continue
        try:
            near = conn.execute(
                "SELECT root, path FROM media WHERE path LIKE ? AND trashed IS NULL"
                " ORDER BY RANDOM() LIMIT 10", (f"{who[0]}/{who[1]}/%",)).fetchall()
        except Exception:
            near = []
        picked = [(n["root"], n["path"], False) for n in near
                  if n["path"] != r["path"] and n["root"] in allowed][:4]
        strips[who] = [{"root": e["root"], "path": e["path"], "mtime": e["mtime"]}
                       for e in build_entries_for(picked)]

    items = []
    for r in rows:
        entry = entries.get((r["root"], r["path"]))
        if not entry:
            continue
        who = media_review.profile_of(r["path"])
        sus = suspects.get(r["id"])
        rule = opinions.get(r["id"])
        if rule and r["verdict"] != media_review.VERDICT_NOT:
            disagreement = "the tagger flagged this (%s) and you kept it" % rule[0]
        elif not rule and r["verdict"] == media_review.VERDICT_NOT:
            disagreement = "the tagger saw nothing wrong with this"
        else:
            disagreement = None
        items.append({**entry, "label_id": r["id"], "verdict": r["verdict"],
                      "profile": r["profile"], "siblings": strips.get(who, []),
                      "suspect": sus["why"] if sus else None,
                      "suspect_weight": sus["weight"] if sus else 0,
                      "rule_said": rule[0] if rule else None,
                      "decided_at": r["decided_at"],
                      "disagreement": disagreement})
    if verdict == "disagree":
        # The rules' false positives first: they are far rarer than the misses
        # and each one is a rule to reconsider, where a miss is just another
        # example for the pile. Suspicion weight is irrelevant here - it grades
        # answers against each other, not against the rules.
        items.sort(key=lambda i: (0 if i.get("rule_said") else 1,
                                  -i.get("decided_at", 0)))
    else:
        # Suspicious first, then most recent - a slip is likeliest in what was
        # just done, and likelier still in what the checks picked out.
        items.sort(key=lambda i: -i["suspect_weight"])

    counts = {r["verdict"]: r["n"] for r in conn.execute(
        "SELECT verdict, COUNT(*) AS n FROM labels WHERE queue='training'"
        " GROUP BY verdict")}

    # How many disagreements exist in total, counted over every label rather
    # than this page, so the header can say it without a second request.
    missed = kept = 0
    try:
        for r, flagged in zip(*media_review.judged_labels(conn, shapes)):
            if r["verdict"] == media_review.VERDICT_NOT and not flagged:
                missed += 1
            elif r["verdict"] != media_review.VERDICT_NOT and flagged:
                kept += 1
    except Exception as exc:
        print(f"[Warning] disagreement count failed: {exc}")

    return jsonify({"items": items, "counts": counts, "verdict": verdict,
                    "suspect_total": len(suspects),
                    "missed": missed, "kept_over_rule": kept})


@routes.route("/api/media/labels/<int:label_id>", methods=["POST"])
@require_admin
def media_label_change(label_id):
    """Change an answer, or withdraw it entirely."""
    body = request.get_json(silent=True) or {}
    conn = media_ai.connect(BASE_DIR)
    if body.get("delete"):
        # Withdrawn rather than corrected: the file goes back into the pool to
        # be asked about again, which is the right outcome for a misclick on
        # something the user could not actually judge.
        conn.execute("DELETE FROM labels WHERE id = ?", (label_id,))
        conn.commit()
        return jsonify({"ok": True, "deleted": label_id})

    verdict = (body.get("verdict") or "").strip().lower()
    if verdict not in (media_review.VERDICT_BELONGS, media_review.VERDICT_NOT,
                       media_review.VERDICT_UNSURE):
        return jsonify({"error": "unknown verdict"}), 400
    conn.execute("UPDATE labels SET verdict = ?, decided_at = ? WHERE id = ?",
                 (verdict, time.time(), label_id))
    conn.commit()
    return jsonify({"ok": True, "id": label_id, "verdict": verdict,
                    "stats": media_review.label_stats(conn)})


@routes.route("/api/media/labels/stats", methods=["GET"])
@require_admin
def media_label_stats():
    """How the rules are actually doing, measured against the blind labels."""
    return jsonify(media_review.label_stats(media_ai.connect(BASE_DIR)))


@routes.route("/api/media/labels/export", methods=["GET"])
@require_admin
def media_label_export():
    """The whole label set as JSON lines - a training corpus you can take away.

    Each line is self-contained: path, profile, the tag vector as it stood
    when the judgement was made, what the rules said at the time, and the
    verdict. Nothing here needs the database it came from.
    """
    conn = media_ai.connect(BASE_DIR)
    def stream():
        for r in conn.execute(
                "SELECT queue, root, path, profile, profile_kind, reason, score,"
                " flagged, verdict, acted, tags, decided_at, decided_by"
                " FROM labels ORDER BY decided_at"):
            row = dict(r)
            row["tags"] = json.loads(row["tags"] or "{}")
            yield json.dumps(row, ensure_ascii=False) + "\n"
    return Response(stream(), mimetype="application/x-ndjson", headers={
        "Content-Disposition": 'attachment; filename="media-labels.jsonl"'})


def register(core):
    global DESIGNER
    core.bind(globals(), NAMES)
    media_review.STORE = rule_store.Store(core.data_path("rules.json"), configured_reasons)
    media_review.WORLD = files.World(BASE_DIR, media_dimensions_map, all_favourites, shared_test)
    DESIGNER = rule_designer.Designer(BASE_DIR, media_review.WORLD, media_review.STORE)
    rule_designer.register(routes, require_admin, "/api/media/rules", lambda: get_authenticated_user()["username"],
                           build_entries_for, lambda: {r["id"] for r in roots_for_user(get_authenticated_user())}, DESIGNER)
    routes.attach(core.blueprint())
    core.settings("image_processing", FIELDS, defaults=DEFAULTS, after="indexer.prep_workers",
                  read={"auto_trash_reasons": shown_reasons}, check=check_settings)
