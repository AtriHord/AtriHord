"""Which downloaded files do not belong to the profile they came from.

The idea the user asked for: a twitter account is one person posting one kind
of thing, so an account marked `cosplayer` should not be full of illustrations
and an account marked `anime` should not be full of photographs. Anything that
disagrees with its own profile is a candidate for deletion.

WHAT THE EVIDENCE ACTUALLY SUPPORTS
-----------------------------------
The classifier is the WD14 tagger's own vocabulary; there is no separate model.
Calibrating it against pixiv - which the user states never contains photographs
or cosplay, and which is therefore ground truth for "drawn" - gives:

    marker             twitter   youtube   pixiv (n=214)
    realistic           32.9%     21.2%     0.0%
    photo_background     9.3%     14.9%     0.0%
    lips                 8.9%      3.3%     0.0%
    cosplay             10.3%      4.0%     0.5%

So a photographic marker at p>=0.5 is a near-zero-false-positive detector of
"this is a photograph": 0 of 214 known illustrations carry one.

The reverse does NOT hold. Across 125 twitter profiles with enough tagged
files, the share of photographic files is a broad hump centred near 0.5, not
two clean peaks - plenty of real cosplay photos never earn a marker. Flagging
"no photographic marker" inside photo-shaped profiles would have queued 222 of
842 files, a quarter of them, which is not a review queue but a second library.

Therefore this module only ever flags on POSITIVE evidence:

  * a photograph inside a drawn-shaped profile        (strong: see above)
  * a drawing inside a photo-shaped profile           (rare but positive)
  * a file with no person in it at all - food, text cards, screenshots
    (positive markers, and 0% of pixiv carries them)

The absence of a marker is never, by itself, a reason to suggest deleting
something. That asymmetry is the whole design.

NOTHING HERE DELETES ANYTHING. The sweep writes rows with state 'pending' and
stops. A human decides in the review queue, and only then does the ordinary
trash-and-ban path run.

The one exception is AUTO_TRASH_REASONS: rules the user has explicitly said to
trust without review ("no subject" and "screenshot in a photo profile", since
2026-09-11). __init__.py trashes
their pending hits after each scan - still through the trash-and-ban path, so
every file stays restorable, and without writing labels.

The rules themselves are data: builtin_rules.py has those that come with the
module, rule_store.py what a person made of them, rules.py says what a rule is
and asks it. Here is what surrounds them: the shape of an account, the sweep,
the labels.
"""
from __future__ import annotations

import json
import time

import media_ai

from . import builtin_rules
from . import files
from . import rules

# Set by register(): the rules in force (rule_store.Store) and what the server knows of the files (files.World). Without a
# store the rules that come with the module hold.
STORE = None
WORLD = None

# Positive evidence that a picture was DRAWN. `blush` carries this set: 59.1%
# of 401 pixiv drawings against 0.2% of 2199 photographs, because a pink cheek
# is a thing an artist draws rather than a thing a camera sees. The others are
# the explicit hand-made vocabulary. Nudity tags separate the two corpora far
# more sharply and are deliberately NOT here: they describe subject matter, and
# a clothed illustration would fail them.
DRAWN_PROFILE_MARKERS = ("blush", "sketch", "monochrome", "greyscale",
                         "traditional_media", "comic", "4koma", "chibi")

MIN_MARKER_P = builtin_rules.MIN_MARKER_P
MIN_PROFILE_FILES = 8       # a shape needs enough files to be a shape
PHOTO_PROFILE_SHARE = 0.35  # photographic share at or above: a photo profile
ANIME_PROFILE_SHARE = 0.15  # photographic share must be at or below this...
DRAWN_PROFILE_SHARE = 0.40  # ...AND this much of it must look hand-drawn

KIND_PHOTO = "cosplayer"
KIND_ANIME = "anime"
KIND_MIXED = "mixed"


def profile_of(path: str):
    """(source, handle) for a path that belongs to an account, else None.

    Only sources that file by account have profiles - twitter writes
    `twitter/@handle/...`. pixiv files by numeric member id and is handled by
    its own rule, not by this one.
    """
    m = files.PROFILE_PATH.match(path or "")
    return (m.group("source"), m.group("handle")) if m else None


# --------------------------------------------------------------------------
# Reading the tags of one file
# --------------------------------------------------------------------------

def _tags_of(conn, media_id):
    return {r["tag"]: r["p"] or 0.0 for r in conn.execute(
        "SELECT tag, p FROM media_tags WHERE media_id = ?", (media_id,))}


# --------------------------------------------------------------------------
# Profile shapes
# --------------------------------------------------------------------------

def profile_shapes(conn, min_files=MIN_PROFILE_FILES):
    """{(source, handle): {...}} for every account with enough tagged files.

    The shape is measured from the files themselves rather than declared, so
    an unmarked profile still gets a suggestion when it is obviously one kind
    of thing. A mark the user has set overrides what the files say - they know
    which account is which and the tagger does not.
    """
    marks, exempt = {}, {}
    for r in conn.execute("SELECT source, handle, kind, exempt FROM profiles"):
        who = (r["source"], r["handle"])
        marks[who] = r["kind"]
        exempt[who] = parse_exempt(r["exempt"])
    drawn_list = ",".join("'%s'" % t for t in DRAWN_PROFILE_MARKERS)
    seen = {}
    for r in conn.execute(
            "SELECT m.id AS id, m.path AS path,"
            " (SELECT MAX(t.p) FROM media_tags t WHERE t.media_id = m.id"
            "  AND t.tag IN ('realistic','photo_background','lips',"
            "                'depth_of_field')) AS photo,"
            f" (SELECT MAX(t.p) FROM media_tags t WHERE t.media_id = m.id"
            f"  AND t.tag IN ({drawn_list})) AS drawn"
            " FROM media m WHERE m.tags IS NOT NULL AND m.tags != ''"
            "   AND m.trashed IS NULL"):
        who = profile_of(r["path"])
        if not who:
            continue
        entry = seen.setdefault(who, {"files": 0, "photo": 0, "drawn": 0})
        entry["files"] += 1
        if (r["photo"] or 0) >= MIN_MARKER_P:
            entry["photo"] += 1
        if (r["drawn"] or 0) >= MIN_MARKER_P:
            entry["drawn"] += 1

    shapes = {}
    for who, e in seen.items():
        share = e["photo"] / e["files"]
        drawn = e["drawn"] / e["files"]
        if e["files"] >= min_files:
            # BOTH shapes need evidence of their own. "Not photographic" is
            # not evidence of being drawn - that inference is what declared a
            # cosplayer's fifteen selfies an art account.
            if share >= PHOTO_PROFILE_SHARE:
                measured = KIND_PHOTO
            elif share <= ANIME_PROFILE_SHARE and drawn >= DRAWN_PROFILE_SHARE:
                measured = KIND_ANIME
            else:
                measured = KIND_MIXED
        else:
            measured = None
        shapes[who] = {
            "source": who[0], "handle": who[1],
            "files": e["files"], "photo_share": round(share, 3),
            "drawn_share": round(drawn, 3),
            "measured": measured, "mark": marks.get(who),
            "kind": marks.get(who) or measured,
            "exempt": sorted(exempt.get(who) or ()),
        }
    return shapes


# --------------------------------------------------------------------------
# The sweep
# --------------------------------------------------------------------------

# What an account can be excused from. The key is stable; the wording of the
# reason it suppresses is not, so the two are mapped explicitly rather than
# matched on the reason string.
# Rules trusted to act without a person looking, at the user's explicit
# request (2026-09-11: "I am confident in the no subject findings. You may
# auto-trash hits of that rule."). The evidence at that point: 2,803 review
# discards against 2 misfires, and a visual audit that found nobody in 153
# random discards. Every other rule stays propose-only. Auto-trashed files go
# through the ordinary trash + ban path and stay restorable until a trash
# batch is purged by hand.
# Added the same day on the same basis: "screenshot in a photo profile also
# looks ready for prod". Its record: 410 discards, 1 misfire (a cosplay video
# with a game HUD, since excluded by the overlay guard in judge), and the only
# keep outside the artefact batch was a BeReal holding the owner's photo - the
# user discarded 39 of 40 such screenshots.
AUTO_TRASH_REASONS = ("no subject", "screenshot in a photo profile")

# The rules that the settings page offers as rules that may trash without review, by what the queue calls them (8 of
# the 10: it always was so). The rule designer has every rule; once it has saved, that field only shows. The defaults are
# AUTO_TRASH_REASONS above.
RULES = ("no subject", "screenshot in a photo profile", "reaction meme",
         "official or promotional art", "photo in a drawn profile",
         "sketch in an art profile", "drawing in a photo profile", "photo on pixiv")

EXEMPT_SKETCH = "sketch"
EXEMPT_MEME = "meme"
EXEMPT_SCREENSHOT = "screenshot"
EXEMPT_PROMO = "promo"
EXEMPT_KEYS = (EXEMPT_SKETCH, EXEMPT_MEME, EXEMPT_SCREENSHOT, EXEMPT_PROMO)
EXEMPT_LABELS = {
    EXEMPT_SKETCH: "rough black-and-white work is this artist's output",
    EXEMPT_MEME: "this account posts anime and game-render memes on purpose"
                 " (photo memes are still flagged)",
    EXEMPT_SCREENSHOT: "this account posts game captures on purpose",
    EXEMPT_PROMO: "this account posts official art on purpose",
}


def parse_exempt(raw):
    """'sketch,meme' -> {'sketch', 'meme'}, ignoring anything unrecognised."""
    if not raw:
        return set()
    return {p.strip() for p in str(raw).split(",")
            if p.strip() in EXEMPT_KEYS}


def rules_in_force():
    """The rules that are switched on, in their order."""
    if STORE is not None:
        return STORE.enabled()
    return [dict(r, outcome="suggest") for r in builtin_rules.RULES]


def judge_many(given, ruleset=None):
    """(reason, detail, score) or None for each of [{"path", "tags", "kind", "exempt"?, "facts"?}, ...]: what the rules
    say about files as they are described here. `kind` is what the profile is expected to contain."""
    out = [None] * len(given)
    if given:
        decision = rules.Decision(rules_in_force() if ruleset is None else ruleset, files.Given(given))
        for place, rule, detail, score in decision.findings():
            out[place] = (rule["reason"], detail, score)
    return out


def judge(path: str, tags: dict, kind: str, exempt=()):
    """judge_many for one file. `exempt` is the set of rules this account is excused from - see EXEMPT_KEYS. Some
    artists publish rough black-and-white work deliberately; some accounts exist to post captioned game-render memes. In
    each case the picture is exactly what the rule fires on and exactly what the account is for, and no tag separates
    "posted on purpose" from "escaped". Only a person knows, so it is recorded per account rather than inferred."""
    return judge_many([{"path": path, "tags": tags, "kind": kind, "exempt": exempt}])[0]


def sweep(conn):
    """Look at every file and record what does not fit. Returns counts.

    Only ever writes rows with state 'pending'. A file already decided on is
    left alone - re-suggesting something the user kept would make the queue
    impossible to finish.

    With rules of the owner's own, a suggestion that no rule makes any more is
    taken back: it was made by a rule that has changed since. Without them it
    stays until a person decides, as it always did.
    """
    shapes = profile_shapes(conn)
    library = files.Library(conn, WORLD, shapes)
    found, now = 0, time.time()
    rows = []
    for place, rule, detail, score in rules.Decision(rules_in_force(), library).findings():
        if not library.decided[place]:
            rows.append((int(library.ids[place]), rule["reason"], detail, score, now))
    # In the order of the index, as they always were written.
    rows.sort()
    for row in rows:
        conn.execute(
            "INSERT INTO suggestions (media_id, reason, detail, score, state,"
            " created_at) VALUES (?, ?, ?, ?, 'pending', ?)"
            " ON CONFLICT(media_id) DO UPDATE SET reason=excluded.reason,"
            " detail=excluded.detail, score=excluded.score,"
            " created_at=excluded.created_at WHERE suggestions.state='pending'", row)
        found += 1
    if STORE is not None and STORE.custom:
        conn.execute("DELETE FROM suggestions WHERE state = 'pending' AND created_at < ?", (now,))
    conn.commit()
    return {"looked": int(library.tagged.sum()) + library.music, "suggested": found,
            "profiles": sum(1 for s in shapes.values() if s["kind"])}


# --------------------------------------------------------------------------
# Labels
# --------------------------------------------------------------------------

VERDICT_BELONGS = "belongs"
VERDICT_NOT = "not_belongs"
VERDICT_UNSURE = "unsure"


_facts_column = set()           # the databases whose labels are known to have it


def facts_column(conn):
    """The column labels.facts: what was known of a file besides its tags, when it was labelled. A rule about lengths or
    faces can be measured only against answers that recorded them."""
    where = conn.execute("PRAGMA database_list").fetchone()[2]
    if where not in _facts_column:
        media_ai._add_column(conn, "labels", "facts", "TEXT")
        _facts_column.add(where)


def facts_of(conn, ids):
    """{media id: what a label keeps of it}. Never in the way of an answer: what cannot be read is not recorded."""
    out = {}
    try:
        for i in range(0, len(ids), files.FEW):
            out.update(files.Library(conn, WORLD, {}, ids[i:i + files.FEW]).facts())
    except Exception as exc:
        print(f"[Warning] facts not recorded with the labels: {exc}")
    return out


def record_label(conn, media_id, path, root, queue, verdict, acted=None,
                 by=None, shapes=None, facts=None):
    """Write down one judgement, with everything it needs to outlive the file.

    The tag vector is snapshotted rather than referenced: a re-sweep can
    change a file's tags, and a training example whose features moved after
    the fact is worse than no example. `facts` (facts_of) likewise.
    """
    facts_column(conn)
    tags = _tags_of(conn, media_id) if media_id else {}
    who = profile_of(path)
    kind = None
    if who and shapes is not None:
        kind = (shapes.get(who) or {}).get("kind")
    row = conn.execute("SELECT reason, score FROM suggestions WHERE media_id = ?",
                       (media_id,)).fetchone() if media_id else None
    conn.execute(
        "INSERT INTO labels (queue, root, path, media_id, profile, profile_kind,"
        " reason, score, flagged, verdict, acted, tags, decided_at, decided_by, facts)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (queue, root, path, media_id, who[1] if who else None, kind,
         row["reason"] if row else None, row["score"] if row else None,
         1 if row else 0, verdict, acted, json.dumps(tags, sort_keys=True),
         time.time(), by, json.dumps(facts, sort_keys=True) if facts else None))
    conn.commit()


def as_labelled(rows, shapes):
    """What judge_many takes, for rows of labels with root, path, tags and facts: the tags as they were when the answer
    was given, the account as it is now."""
    given = []
    for r in rows:
        who = profile_of(r["path"])
        given.append({"path": r["path"], "tags": _vec(r), "kind": (shapes.get(who) or {}).get("kind") if who else None,
                      "facts": _vec(r, "facts"), "root": r["root"]})
    return given


def judged_labels(conn, shapes):
    """(the blind answers that say something, what the rules of today say about each)."""
    facts_column(conn)
    rows = conn.execute("SELECT id, root, path, verdict, tags, facts FROM labels"
                        " WHERE queue = 'training' AND verdict != 'unsure'").fetchall()
    return rows, judge_many(as_labelled(rows, shapes))


def sample_for_training(conn, limit=24):
    """Random tagged files from the population the rules scan.

    NOT filtered by whether the rules flagged them - filtering would throw
    away the flagged half and make recall unmeasurable, which is the one
    number this queue exists to produce. Only files already labelled are
    excluded, so the same judgement is not asked for twice.
    """
    return conn.execute(
        "SELECT m.id AS id, m.root AS root, m.path AS path"
        " FROM media m"
        " WHERE m.tags IS NOT NULL AND m.tags != '' AND m.trashed IS NULL"
        "   AND m.path LIKE '%/@%/%'"
        "   AND NOT EXISTS (SELECT 1 FROM labels l WHERE l.path = m.path)"
        " ORDER BY RANDOM() LIMIT ?", (limit,)).fetchall()


def label_stats(conn):
    """What the labels say about the rules.

    Two precisions, and they are not the same number:

      review_precision - over the review queue, where every file was flagged,
        so "was the flag correct" is exactly what a verdict answers. This is
        the one that accumulates quickly, because that queue is worked.
      precision / recall - over the blind random sample only. Recall CANNOT
        come from the review queue: it never shows an unflagged file, so a
        recall computed there is always 1.0 and always meaningless.

    A file kept anyway counts as a CORRECT flag in both. The rule spotted a
    mismatch; the user simply wants the file. Scoring that as a miss would
    train the next classifier to stop finding them.
    """
    out = {"review": {}, "training": {}, "precision": None, "recall": None,
           "precision_n": 0, "recall_n": 0}
    for r in conn.execute(
            "SELECT queue, verdict, COUNT(*) AS n FROM labels GROUP BY queue, verdict"):
        out.setdefault(r["queue"], {})[r["verdict"]] = r["n"]

    # Judged with TODAY'S rules on the tag snapshot stored with each label,
    # NOT with the `flagged` column. That column is frozen at the moment the
    # answer was given, so every label written before a rule existed says
    # "not flagged" for ever - which reported precision 1.00 and recall 0.07
    # when the truth was 0.75 and 0.31. The column stays as history; it is no
    # longer what the numbers are built on.
    shapes = profile_shapes(conn)
    t = {}
    for row, said in zip(*judged_labels(conn, shapes)):
        key = ("f" if said else "u") + ("n" if row["verdict"] == VERDICT_NOT else "b")
        t[key] = t.get(key, 0) + 1
    # The review queue's own precision: every file there was flagged, so the
    # verdict alone says whether the flag was right.
    r = {row["verdict"]: row["n"] for row in conn.execute(
        "SELECT verdict, COUNT(*) AS n FROM labels"
        " WHERE queue = 'review' AND verdict != 'unsure' GROUP BY verdict")}
    right, wrong = r.get("not_belongs", 0), r.get("belongs", 0)
    if right + wrong:
        out["review_precision"] = round(right / (right + wrong), 3)
        out["review_precision_n"] = right + wrong
    else:
        out["review_precision"] = None
        out["review_precision_n"] = 0
    out["kept_anyway"] = conn.execute(
        "SELECT COUNT(*) AS n FROM labels WHERE queue='review'"
        " AND verdict='not_belongs' AND acted='kept'").fetchone()["n"]

    tp, fp, fn = t.get("fn", 0), t.get("fb", 0), t.get("un", 0)
    if tp + fp:
        out["precision"] = round(tp / (tp + fp), 3)
        out["precision_n"] = tp + fp
    if tp + fn:
        out["recall"] = round(tp / (tp + fn), 3)
        out["recall_n"] = tp + fn
    out["confusion"] = {"flagged_and_wrong": tp, "flagged_but_fine": fp,
                        "missed": fn, "correctly_left_alone": t.get("ub", 0)}
    return out


# --------------------------------------------------------------------------
# Finding likely slips in the labels themselves
# --------------------------------------------------------------------------
#
# There is no ground truth to check labels against - if there were, none of
# this would be needed. What there IS is internal consistency: the same picture
# answered two ways, two near-identical pictures answered two ways, or a single
# odd answer in an account answered consistently otherwise.
#
# Deliberately NOT "the rules disagree with you". The rules are the thing being
# measured; using them to grade the labels would make the measurement circular
# and would quietly train the labels towards the rules' own blind spots.

SUSPECT_SIMILARITY = 0.92     # cosine over the tag vector
SUSPECT_MIN_ACCOUNT = 5       # labels in an account before an odd one out counts


def _vec(row, column="tags"):
    try:
        return json.loads(row[column] or "{}")
    except (ValueError, TypeError):
        return {}


def _cosine(a, b):
    keys = set(a) & set(b)
    if not keys:
        return 0.0
    dot = sum(a[k] * b[k] for k in keys)
    na = sum(v * v for v in a.values()) ** 0.5
    nb = sum(v * v for v in b.values()) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def _post_of(path):
    """The tweet a file came from: everything files as <post id>_<n>.<ext>."""
    name = path.rsplit("/", 1)[-1]
    stem = name.rsplit(".", 1)[0]
    return (path.rsplit("/", 1)[0], stem.rsplit("_", 1)[0]) if "_" in stem else None


def suspect_labels(conn, limit=60):
    """Labels worth a second look, most suspicious first.

    Each entry says what makes it suspicious and names the label it disagrees
    with, so the pair can be shown together - one of the two is wrong and only
    a person can say which.
    """
    rows = [dict(r) for r in conn.execute(
        "SELECT id, path, profile, verdict, tags, decided_at FROM labels"
        " WHERE verdict != 'unsure' ORDER BY id")]
    for r in rows:
        r["vec"] = _vec(r)

    out = []
    seen_pairs = set()

    # 1. The same post, answered both ways. Images in one tweet are almost
    #    always the same kind of thing, so this is the strongest signal.
    by_post = {}
    for r in rows:
        key = _post_of(r["path"])
        if key:
            by_post.setdefault(key, []).append(r)
    for key, group in by_post.items():
        verdicts = {g["verdict"] for g in group}
        if len(verdicts) > 1:
            minority = min(verdicts, key=lambda v: sum(1 for g in group if g["verdict"] == v))
            for g in group:
                if g["verdict"] == minority:
                    other = next(x for x in group if x["verdict"] != minority)
                    out.append({"label_id": g["id"], "path": g["path"],
                                "verdict": g["verdict"], "profile": g["profile"],
                                "why": "same post, answered both ways",
                                "against_path": other["path"],
                                "against_verdict": other["verdict"],
                                "weight": 1.0})

    # 2. Near-identical pictures answered differently.
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            if a["verdict"] == b["verdict"]:
                continue
            pair = (a["id"], b["id"])
            if pair in seen_pairs:
                continue
            sim = _cosine(a["vec"], b["vec"])
            if sim < SUSPECT_SIMILARITY:
                continue
            seen_pairs.add(pair)
            for one, two in ((a, b), (b, a)):
                out.append({"label_id": one["id"], "path": one["path"],
                            "verdict": one["verdict"], "profile": one["profile"],
                            "why": "nearly identical to a file you answered the other way",
                            "against_path": two["path"],
                            "against_verdict": two["verdict"],
                            "weight": round(sim, 3)})

    # 3. The odd answer out in an account answered consistently otherwise.
    by_profile = {}
    for r in rows:
        if r["profile"]:
            by_profile.setdefault(r["profile"], []).append(r)
    for handle, group in by_profile.items():
        if len(group) < SUSPECT_MIN_ACCOUNT:
            continue
        counts = {}
        for g in group:
            counts[g["verdict"]] = counts.get(g["verdict"], 0) + 1
        if len(counts) < 2:
            continue
        minority = min(counts, key=counts.get)
        if counts[minority] != 1:
            continue                     # two of a kind is a pattern, not a slip
        odd = next(g for g in group if g["verdict"] == minority)
        other = next(g for g in group if g["verdict"] != minority)
        out.append({"label_id": odd["id"], "path": odd["path"],
                    "verdict": odd["verdict"], "profile": odd["profile"],
                    "why": "the only file in %s you answered this way (%d others the other way)"
                           % (handle, len(group) - 1),
                    "against_path": other["path"],
                    "against_verdict": other["verdict"],
                    "weight": 0.5 + min(0.4, len(group) / 50.0)})

    best = {}
    for o in out:
        if o["label_id"] not in best or o["weight"] > best[o["label_id"]]["weight"]:
            best[o["label_id"]] = o
    return sorted(best.values(), key=lambda o: -o["weight"])[:limit]
