"""What the rule designer asks: what would this rule do to the library, why this file, and "from now on by itself".

A dry run reads and counts. It writes nothing, not even a suggestion; only store.save() and store.arm() change anything,
and what they change is the rule file.

The library is read once (Designer.library, a files.Library), kept while somebody is designing and let go after
IDLE_S. One question at a time: they share its columns, and a slider sends many.
"""
from __future__ import annotations

import json
import secrets
import threading
import time

import numpy as np

import media_ai

from . import files, media_review, rules, rule_store

IDLE_S = 20 * 60            # how long the library stays in memory after the last question
RECORDS_S = 5 * 60          # how old favourites and shares may be in a dry run. The automatic pass asks them itself.
RUN_VALID_S = 3600          # how long a dry run can be acted on
LIBRARY_VALID_S = 6 * 3600  # ... and how old the reading of the library behind it may be
RUNS_KEPT = 6
EDGE_MOST = 600             # files in a borderline list
BINS = 40
WORDS_MOST = 40


class Later(Exception):
    """The library is still being read."""


class Run:
    """One dry run: the lists of files, by their places in the library it was made on."""

    def __init__(self, rule, stamp, library):
        self.id, self.at = secrets.token_hex(6), time.time()
        self.rule, self.stamp, self.library = rule, stamp, library
        self.lists, self.status = {}, {}
        self.would_trash, self.looked = 0, False


def shuffled(ids):
    """An order that has nothing to do with the files and is the same every time: a sample that can be paged."""
    return np.argsort((ids.astype(np.uint64) * np.uint64(0x9E3779B97F4A7C15)) >> np.uint64(20), kind="stable")


def spread(numbers, whole):
    """The edges of the bars for these numbers: even steps, or even ratios where they span more than a hundredfold.
    The outermost hundredth on either side is put into the last bars."""
    low, high = (float(v) for v in np.quantile(numbers, (0.01, 0.99)))
    if high <= low:
        low, high = float(numbers.min()), float(numbers.max())
    if high <= low:
        high = low + 1
    if low > 0 and high / low > 100:
        return np.geomspace(low, high, BINS + 1)
    if whole and high - low < BINS:
        return np.arange(np.floor(low), np.ceil(high) + 2)
    return np.linspace(low, high, BINS + 1)


class Designer:
    def __init__(self, base_dir, world, store):
        self.base_dir, self.world, self.store = base_dir, world, store
        self.lock = threading.RLock()       # the library and the runs
        self.library, self.error = None, None
        self.reading = None                 # {"since", "stage"} while it is being read
        self.runs = {}
        self._timer = None
        self._records_at = 0.0
        self._accounts_changed = False
        self._state = threading.Lock()

    # ---- the library
    def read_library(self, again=False):
        """Start reading it in the background if it is not there; True if a reading runs now."""
        with self._state:
            if self.reading:
                return True
            if self.library is not None and not again:
                return False
            self.reading, self.error = {"since": time.time(), "stage": "accounts"}, None
        threading.Thread(target=self._read, daemon=True, name="review-library").start()
        return True

    def _read(self):
        try:
            conn = media_ai.connect(self.base_dir)
            shapes = media_review.profile_shapes(conn)
            self.reading["stage"] = "files"
            library = files.Library(conn, self.world, shapes)
            self.reading["stage"] = "tags"
            library.words = [tuple(r) for r in conn.execute(
                "SELECT tag, category, COUNT(*) FROM media_tags WHERE category != 'genre' GROUP BY category, tag")]
            library.words.sort(key=lambda w: (-w[2], w[0]))
            self.reading["stage"] = "rules"
            rules.Decision(self.store.all(), library)
            with self.lock:
                self.library, self._records_at, self._accounts_changed = library, time.time(), False
                self._rest_later()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
            print(f"[Warning] rule designer: the library was not read: {exc}")
        finally:
            self.reading = None

    def _rest_later(self):
        if self._timer is not None:
            self._timer.cancel()
        self._timer = threading.Timer(IDLE_S, self.forget)
        self._timer.daemon = True
        self._timer.start()

    def forget(self):
        with self.lock:
            self.library, self.runs = None, {}

    def accounts_changed(self):
        self._accounts_changed = True

    def ready(self, fresh=False):
        """The library, brought up to date where that is quick. Call with the lock held."""
        if self.library is None:
            self.read_library()
            raise Later()
        lib = self.library
        lib.conn = media_ai.connect(self.base_dir)      # this thread's own
        self._rest_later()
        records = fresh or time.time() - self._records_at > RECORDS_S
        lib.refresh(records)
        if records:
            self._records_at = time.time()
        if self._accounts_changed:
            self._accounts_changed = False
            lib.reshape(media_review.profile_shapes(lib.conn))
        return lib

    def status(self):
        lib, reading = self.library, self.reading
        return {"ready": lib is not None, "reading": bool(reading), "error": self.error,
                "stage": reading and reading["stage"], "since": reading and reading["since"],
                "read_at": lib and lib.at, "files": lib and int(lib.alive.sum()), "tagged": lib and int((lib.alive & lib.tagged).sum())}

    # ---- the dry run
    def preview(self, raw, place=None, others=None):
        with self.lock:
            lib = self.ready()
            ruleset, rule = self.store.draft(raw, place, others)
            verdict = rules.Verdict(rule, lib)
            lib.answered[rules.fingerprint(rule)] = verdict.yes
            run = Run(rule, rule_store.stamp(ruleset, rule["reason"]), lib)
            decision = rules.Decision(ruleset, lib)
            goes, reach = verdict.yes & lib.alive, verdict.reach() & lib.alive
            shielded = lib.flag("favourite", None)[0], lib.flag("shared", None)[0]
            mine = np.array([r["id"] == rule["id"] for r in decision.rules] + [False])[decision.winner]
            alike = np.array([r["reason"] == rule["reason"] and r["outcome"] != "keep" for r in decision.rules]
                             + [False])[decision.winner] & lib.alive
            open_ = ~lib.decided & ~shielded[0] & ~shielded[1]
            run.lists = {"goes": self._mixed(lib, goes), "stays": self._mixed(lib, reach & ~verdict.yes),
                         "trash": self._mixed(lib, alike & open_)}
            run.would_trash = len(run.lists["trash"])
            run.winner, run.order, run.shielded = decision.winner, decision.rules, shielded
            taken = {}
            others, counts = np.unique(decision.winner[goes & ~mine], return_counts=True)
            for i, n in zip(others.tolist(), counts.tolist()):
                taken[i] = n
            self.runs[run.id] = run
            for old in sorted(self.runs, key=lambda k: self.runs[k].at)[:-RUNS_KEPT]:
                del self.runs[old]
            own = goes & mine
            out = {
                "run": run.id, "read_at": lib.at, "rule": rule, "outcome": rule["outcome"],
                "files": int(lib.alive.sum()), "reach": int(reach.sum()), "goes": int(goes.sum()),
                "stays": int((reach & ~verdict.yes).sum()),
                "unknown": int((reach & ~verdict.yes & ~verdict.no).sum()),
                "own": int(own.sum()),
                "taken": [{"id": decision.rules[i]["id"], "name": decision.rules[i]["name"], "n": n,
                           "keeps": decision.rules[i]["outcome"] == "keep"} for i, n in taken.items()],
                "decided": int((own & lib.decided).sum()),
                "favourites": int((own & ~lib.decided & shielded[0]).sum()),
                "shared": int((own & ~lib.decided & ~shielded[0] & shielded[1]).sum()),
                "open": int((own & open_).sum()), "would_trash": run.would_trash,
                "conditions": [self._condition(lib, verdict, where, one, reach, run)
                               for where, one in rules.conditions(rule)],
                "answers": self._answers(lib.conn, lib.shapes, rule),
            }
            return out

    @staticmethod
    def _mixed(lib, wanted):
        at = np.flatnonzero(wanted)
        return at[shuffled(lib.ids[at])].astype(np.int32)

    def _condition(self, lib, verdict, where, one, reach, run):
        yes, no = verdict.answers[where]
        out = {"where": list(where), "met": int((yes & lib.alive).sum()), "not_met": int((no & lib.alive).sum()),
               "unknown": int((lib.alive & ~yes & ~no).sum())}
        if not rules.has_threshold(one):
            return out
        rests = verdict.rests_on(where) & lib.alive
        numbers, known = rules.values(lib, one)
        known = np.ones(lib.n, dtype=bool) if known is None else known
        mine, tag = numbers[rests & known], one["fact"] == "tag"
        around = numbers[reach & known & ((numbers > 0) if tag else True)]
        if tag:
            edges = np.linspace(0, 1, BINS + 1)
        elif len(around):
            edges = spread(around, rules.FACTS[one["fact"]].get("whole"))
        else:
            edges = np.array([0.0, 1.0])
        bars = lambda v: np.histogram(np.clip(v, edges[0], edges[-1]), edges)[0].tolist()  # noqa: E731
        ends = [one[k] for k in ("min", "max") if k in one]
        # Files that this condition decides, nearest to the threshold first, on both sides of it.
        near = np.flatnonzero(rests & known & ((numbers > 0) if tag else True))
        if len(near) and ends:
            far = np.min([np.abs(numbers[near] - e) for e in ends], axis=0)
            near = near[np.argsort(far, kind="stable")[:EDGE_MOST]]
        run.lists["edge:" + ".".join(str(w) for w in where)] = near.astype(np.int32)
        out.update(rests=int(rests.sum()), edges=[round(float(e), 4) for e in edges],
                   decided=bars(mine[mine > 0] if tag else mine), all=bars(around),
                   nothing=int((mine <= 0).sum()) if tag else 0, edge=len(near),
                   # Which side goes: a file that meets it, unless the condition is turned round or is an exception.
                   meeting_goes=(where[0] == "when") != bool(one.get("not")),
                   always=int((verdict.yes & lib.alive & ~rests).sum()))
        return out

    @staticmethod
    def _answers(conn, shapes, rule):
        """The rule against what the person answered so far (both queues): of the files that do not fit how many it
        finds, of those that fit how many it would take."""
        media_review.facts_column(conn)
        rows = conn.execute("SELECT root, path, verdict, tags, facts FROM labels WHERE verdict != 'unsure'").fetchall()
        out = {"bad": 0, "bad_found": 0, "good": 0, "good_taken": 0}
        if rows:
            yes = rules.Verdict(rule, files.Given(media_review.as_labelled(rows, shapes))).yes
            for row, hit in zip(rows, yes.tolist()):
                side = "bad" if row["verdict"] == media_review.VERDICT_NOT else "good"
                out[side] += 1
                out["bad_found" if side == "bad" else "good_taken"] += hit
        return out

    def run(self, run_id):
        run = self.runs.get(run_id)
        if run is None or run.library is not self.library:
            raise KeyError(run_id)
        return run

    def page(self, run_id, name, offset, limit):
        """[(media id, root, path, what becomes of it, the values the rule looks at)] of one list, and how many it has."""
        with self.lock:
            run = self.run(run_id)
            lib = self.ready()
            if name not in run.lists:
                raise rules.RuleError("there is no list %s" % name)
            at = run.lists[name][offset:offset + limit]
            if name == "trash" and offset == 0:
                run.looked = True
            few = files.Library(lib.conn, self.world, lib.shapes, lib.ids[at])
            place_of = {mid: i for i, mid in enumerate(few.ids.tolist())}
            verdict = rules.Verdict(run.rule, few)
            where = tuple(int(p) if p.isdigit() else p for p in name.partition(":")[2].split("."))
            one = dict(rules.conditions(run.rule)).get(where)
            out = []
            for place in at.tolist():
                here = place_of.get(int(lib.ids[place]))
                if here is None:
                    continue                    # gone to the trash since
                goes = bool(verdict.yes[here])
                shown = verdict.shown(one, here) if one else verdict.details(np.array([here]))[0] if goes else ""
                out.append((int(lib.ids[place]),) + few.names[here] + (self._becomes(run, lib, place, goes), shown, goes))
            return out, len(run.lists[name])

    @staticmethod
    def _becomes(run, lib, place, goes):
        if not goes:
            return {"what": "stays"}
        winner = run.order[run.winner[place]] if run.winner[place] >= 0 else None
        if winner is not None and winner["id"] != run.rule["id"]:
            return {"what": "kept" if winner["outcome"] == "keep" else "taken", "by": winner["name"]}
        if run.rule["outcome"] == "keep":
            return {"what": "keeps"}
        if lib.decided[place]:
            return {"what": "decided"}
        for i, what in enumerate(("favourite", "shared")):
            if run.shielded[i][place]:
                return {"what": what}
        return {"what": "goes"}

    # ---- one file
    def find(self, path):
        """The id of the file at this path, in whichever library has it; None if none has."""
        conn = media_ai.connect(self.base_dir)
        for root in {r[0] for r in conn.execute("SELECT DISTINCT root FROM media")}:
            row = conn.execute("SELECT id FROM media WHERE root = ? AND path = ? AND trashed IS NULL",
                               (root, path.strip().strip("/"))).fetchone()
            if row:
                return row[0]
        return None

    def explain(self, media_id, raw=None, place=None, others=None):
        conn = media_ai.connect(self.base_dir)
        with self.lock:
            shapes = self.library.shapes if self.library is not None and not self._accounts_changed else None
        lib = files.Library(conn, self.world, media_review.profile_shapes(conn) if shapes is None else shapes, [media_id])
        if not lib.n:
            return None
        ruleset, rule = self.store.draft(raw, place, others) if raw is not None else (self.store.all(), None)
        decision = rules.Decision(ruleset, lib)
        said = [dict(rules.Verdict(r, lib).explain(0), id=r["id"], name=r["name"], outcome=r["outcome"], rule=r)
                for r in decision.rules]
        state = conn.execute("SELECT state FROM suggestions WHERE media_id = ? AND state != 'pending'", (media_id,)).fetchone()
        winner = int(decision.winner[0])
        root, path = lib.names[0]
        return {"media_id": media_id, "root": root, "path": path, "tagged": bool(lib.tagged[0]),
                "account": {"name": lib.accounts[0] if lib.account[0] >= 0 else None,
                            "kind": lib.choice("account_kind")[1][lib.choice("account_kind")[0][0]]},
                "this": next((s for s in said if rule is not None and s["id"] == rule["id"]), None),
                "rules": said, "winner": said[winner] if winner >= 0 else None,
                "decided": state["state"] if state else None,
                "favourite": bool(lib.flag("favourite", None)[0][0]), "shared": bool(lib.flag("shared", None)[0][0])}

    # ---- from now on by itself
    def arm(self, rule_id, run_id, count, revision, by):
        """Let a rule trash its files without a person. Raises rule_store.Conflict with what has to happen first."""
        with self.lock:
            try:
                run = self.run(run_id)
            except KeyError:
                raise rule_store.Conflict("make a dry run first") from None
            if run.rule["id"] != rule_id:
                raise rule_store.Conflict("that dry run was of another rule")
            if time.time() - run.at > RUN_VALID_S:
                raise rule_store.Conflict("the dry run is too old, make another one")
            if time.time() - run.library.at > LIBRARY_VALID_S:
                raise rule_store.Conflict("the library was read too long ago, read it again")
            if not run.looked:
                raise rule_store.Conflict("look at the files that would go first")
            lib = self.ready(fresh=True)
            decision = rules.Decision(self.store.all(), lib)
            alike = np.array([r["reason"] == run.rule["reason"] and r["outcome"] != "keep" for r in decision.rules]
                             + [False])[decision.winner]
            now = int((alike & lib.alive & ~lib.decided & ~lib.flag("favourite", None)[0] & ~lib.flag("shared", None)[0]).sum())
            if not isinstance(count, int) or isinstance(count, bool) or count != run.would_trash or now > count:
                raise rule_store.Conflict("it would trash %d files now: look at them again" % now)
            self.store.arm(rule_id, revision, by, now, run.stamp)
            return now

    # ---- names to choose from
    def words(self, fact, query):
        """[{"name", "n", "more"?}]: tags, people, accounts, sources, libraries that contain the query, most files first."""
        query = query.strip().casefold()
        with self.lock:
            lib = self.ready()
            if fact == "tag":
                query = query.replace(" ", "_")
                hits = [{"name": tag, "n": n, "more": category if category != "general" else ""}
                        for tag, category, n in lib.words if query in tag]
                hits.sort(key=lambda h: (h["name"] != query, not h["name"].startswith(query)))
                return hits[:WORDS_MOST]
            if fact == "person":
                return [{"name": r["name"], "n": r["n"]} for r in lib.conn.execute(
                    "SELECT TRIM(name) AS name, SUM(face_count) AS n FROM clusters WHERE merged_into IS NULL"
                    " AND TRIM(COALESCE(name, '')) != '' GROUP BY TRIM(name) ORDER BY n DESC")
                    if query in r["name"].casefold()][:WORDS_MOST]
            if fact == "account":
                codes, names = lib.account[lib.account >= 0], lib.accounts
            elif fact in ("source", "library"):
                codes, names = lib.choice(fact)
            else:
                return []
            count = np.bincount(codes, minlength=len(names)) if len(names) else np.zeros(0, dtype=int)
            return [{"name": names[i], "n": int(count[i])} for i in np.argsort(-count, kind="stable").tolist()
                    if query in names[i].casefold() and names[i] and count[i]][:WORDS_MOST]


def register(routes, require_admin, json_route, who, entries_for, visible_roots, designer):
    """The routes. Everything is the admin's."""
    from flask import jsonify, request
    store = designer.store

    def refused(exc):
        return jsonify({"error": str(exc), "where": getattr(exc, "where", [])}), 400

    def asked(view):
        """The answers all of them share: the library is still being read, the rule is none, the rules have changed."""
        def call(*args, **kwargs):
            try:
                return view(*args, **kwargs)
            except Later:
                return jsonify(dict(designer.status(), reading=True)), 202
            except rules.RuleError as exc:
                return refused(exc)
            except rule_store.Conflict as exc:
                return jsonify({"error": str(exc), "revision": store.state()["revision"]}), 409
        call.__name__ = view.__name__
        return require_admin(call)

    def body():
        got = request.get_json(silent=True)
        return got if isinstance(got, dict) else {}

    def about(want):
        """What a dry run and a "why" are asked with: {"rule", "place"}, or {"id", "rules"} for a list being edited."""
        return (want.get("id"), None, want.get("rules")) if "rules" in want else (want.get("rule"), want.get("place"), None)

    def listing():
        """The rules with what the queue and the person's answers say of each."""
        conn = media_ai.connect(designer.base_dir)
        waiting = {r["reason"]: r["n"] for r in conn.execute(
            "SELECT s.reason, COUNT(*) AS n FROM suggestions s JOIN media m ON m.id = s.media_id"
            " WHERE s.state = 'pending' AND m.trashed IS NULL GROUP BY s.reason")}
        record = {}
        for r in conn.execute("SELECT reason, verdict, COUNT(*) AS n FROM labels WHERE queue = 'review' AND reason IS NOT NULL"
                              " AND verdict != 'unsure' GROUP BY reason, verdict"):
            record.setdefault(r["reason"], {})["right" if r["verdict"] == media_review.VERDICT_NOT else "wrong"] = r["n"]
        out = []
        for r in store.all():
            mine = record.get(r["reason"], {})
            out.append(dict(r, waiting=waiting.get(r["reason"], 0), right=mine.get("right", 0), wrong=mine.get("wrong", 0)))
            if r.get("changed"):
                was = rule_store.as_builtin(r["id"])
                out[-1]["original"] = {"when": was["when"], "unless": was["unless"]}
        return out

    @routes.route(json_route, methods=["GET"])
    @asked
    def media_rules():
        return jsonify(dict(store.state(), rules=listing(), facts=rules.FACTS, library=designer.status()))

    @routes.route(json_route, methods=["PUT"])
    @asked
    def media_rules_save():
        want = body()
        disarmed = store.save(want.get("rules"), want.get("revision"), who())
        return jsonify(dict(store.state(), rules=listing(), disarmed=disarmed))

    @routes.route(json_route + "/preview", methods=["POST"])
    @asked
    def media_rules_preview():
        return jsonify(designer.preview(*about(body())))

    @routes.route(json_route + "/preview/<run_id>/files", methods=["GET"])
    @asked
    def media_rules_files(run_id):
        try:
            offset = max(0, int(request.args.get("offset", 0)))
            limit = min(200, max(1, int(request.args.get("limit", 40))))
        except ValueError:
            return jsonify({"error": "offset and limit are numbers"}), 400
        try:
            rows, total = designer.page(run_id, request.args.get("list") or "goes", offset, limit)
        except KeyError:
            return jsonify({"error": "that dry run is gone, make another one"}), 410
        allowed = visible_roots()
        entries = {(e["root"], e["path"]): e for e in entries_for([(r[1], r[2], False) for r in rows if r[1] in allowed])}
        items = [{**entries[(root, path)], "media_id": mid, "becomes": becomes, "shown": shown, "goes": goes,
                  "profile": (media_review.profile_of(path) or (None, None))[1]}
                 for mid, root, path, becomes, shown, goes in rows if (root, path) in entries]
        return jsonify({"items": items, "total": total, "offset": offset, "limit": limit, "has_more": offset + limit < total})

    @routes.route(json_route + "/explain", methods=["POST"])
    @asked
    def media_rules_explain():
        want = body()
        mid = want.get("media_id")
        if mid is None and isinstance(want.get("path"), str):       # asked for by hand: a path, or the end of an address
            row = designer.find(want["path"])
            mid = row if row is not None else 0
        if not isinstance(mid, int) or isinstance(mid, bool):
            return jsonify({"error": "media_id required"}), 400
        out = designer.explain(mid, *about(want))
        if out is None or out["root"] not in visible_roots():
            return jsonify({"error": "no such file"}), 404
        return jsonify(out)

    @routes.route(json_route + "/vocabulary", methods=["GET"])
    @asked
    def media_rules_vocabulary():
        return jsonify({"items": designer.words(request.args.get("fact") or "tag", request.args.get("q") or "")})

    @routes.route(json_route + "/library", methods=["GET", "POST"])
    @asked
    def media_rules_library():
        if request.method == "POST":
            designer.read_library(again=True)
        return jsonify(designer.status())

    @routes.route(json_route + "/<rule_id>/arm", methods=["POST"])
    @asked
    def media_rules_arm(rule_id):
        want = body()
        count = designer.arm(rule_id, want.get("run"), want.get("count"), want.get("revision"), who())
        return jsonify(dict(store.state(), rules=listing(), count=count))
