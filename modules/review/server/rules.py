"""What a rule is, whether one is well formed, and what it says about a table of files.

A rule is plain data (plans/rules.md):

    {"id", "name", "enabled", "outcome": "keep" | "suggest" | "trash",
     "when":   {"match": "all" | "any", "of": [condition or one group of conditions, ...]},
     "unless": [{"match": ..., "of": [condition, ...]}, ...]}

It applies to a file when `when` holds and none of the `unless` groups does. A condition is {"fact": ..., ...}, turned
round by "not": true; FACTS below says what each kind takes.

UNKNOWN IS NOT "NO". A file nobody has counted the faces of does not have 0 faces. Every answer is one of yes, no and
unknown, unknown stays unknown through "not" and through the groups, and a rule applies only where the answer is a
certain yes: an unknown condition never discards a file and an unknown exception always spares it.

There is one evaluator, for the scan, the dry run, the "why" of one file and the label statistics. It works on a table
of files (files.py), a column at a time.
"""
from __future__ import annotations

import hashlib
import json
import math

import numpy as np

OUTCOMES = ("keep", "suggest", "trash")
MATCHES = ("all", "any")
MAX_RULES, MAX_CONDITIONS, MAX_GROUPS, MAX_NAMES, MAX_TEXT = 100, 60, 12, 200, 200
MARKER_P = 0.5              # below this the tagger is guessing: what "at least 2 of these tags" counts from

KINDS = ("cosplayer", "anime", "mixed", "none")
LEVELS = ("general", "sensitive", "nudity", "sex")

# type: tag     {"tags": {name: weight}, "min", "count"?}: the highest score x weight among them reaches min, and at
#               least `count` of them are over MARKER_P
#       number  {"min"?, "max"?}, both included
#       choice  {"in": [one of the options, ...]}
#       names   {"in": [free text, ...]}: any of them
#       flag    nothing more: it is so
# group "where" says which files a rule is about at all (its reach); the others say what is looked for in them.
FACTS = {
    "library": {"type": "choice", "group": "where", "label": "Library"},
    "source": {"type": "choice", "group": "where", "label": "Source (first folder)"},
    "account": {"type": "names", "group": "where", "label": "Account"},
    "account_kind": {"type": "choice", "group": "where", "label": "What the account posts", "options": KINDS},
    "excused": {"type": "choice", "group": "where", "label": "Account excused from",
                "options": ("sketch", "meme", "screenshot", "promo")},
    "folder": {"type": "names", "group": "where", "label": "Folder"},
    "media": {"type": "choice", "group": "where", "label": "Picture or video", "options": ("image", "video")},
    "tag": {"type": "tag", "group": "picture", "label": "Tag"},
    "rating": {"type": "choice", "group": "picture", "label": "Content level", "options": LEVELS},
    "faces": {"type": "number", "group": "picture", "label": "Number of faces", "whole": True},
    "person": {"type": "names", "group": "picture", "label": "Person"},
    "text": {"type": "names", "group": "picture", "label": "Text in the picture"},
    "text_length": {"type": "number", "group": "picture", "label": "Amount of text", "unit": "characters", "whole": True},
    "width": {"type": "number", "group": "file", "label": "Width", "unit": "px", "whole": True},
    "height": {"type": "number", "group": "file", "label": "Height", "unit": "px", "whole": True},
    "short_side": {"type": "number", "group": "file", "label": "Shorter side", "unit": "px", "whole": True},
    "shape": {"type": "number", "group": "file", "label": "Width ÷ height"},
    "duration": {"type": "number", "group": "file", "label": "Length", "unit": "s"},
    "size_mb": {"type": "number", "group": "file", "label": "File size", "unit": "MB"},
    "age_days": {"type": "number", "group": "file", "label": "Age", "unit": "days", "whole": True},
    "name": {"type": "names", "group": "file", "label": "File name"},
    "copies": {"type": "number", "group": "record", "label": "Other names of the same file", "whole": True},
    "favourite": {"type": "flag", "group": "record", "label": "Somebody's favourite"},
    "shared": {"type": "flag", "group": "record", "label": "In a share link"},
}


class RuleError(ValueError):
    """A rule that cannot be used, and where in it: ("when", 0, 2) is the third condition of the first group."""

    def __init__(self, message, where=()):
        super().__init__(message)
        self.where = list(where)


# ---------------------------------------------------------------- is it a rule

def _need(ok, message, where):
    if not ok:
        raise RuleError(message, where)


def _number(value, where, low=None, high=None, what="a number"):
    _need(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value),
          "%s is needed" % what, where)
    _need((low is None or value >= low) and (high is None or value <= high),
          "must be between %s and %s" % (low, high), where)
    return value


def _names(value, where, what="a list of names"):
    _need(isinstance(value, list) and value, "%s is needed" % what, where)
    _need(len(value) <= MAX_NAMES, "at most %d names" % MAX_NAMES, where)
    out = []
    for item in value:
        _need(isinstance(item, str) and item.strip() and len(item) <= MAX_TEXT, "an empty or overlong name", where)
        if item.strip() not in out:
            out.append(item.strip())
    return out


def _keys(raw, allowed, where):
    _need(isinstance(raw, dict), "not an object", where)
    extra = sorted(str(k) for k in set(raw) - set(allowed))
    _need(not extra, "unknown entry: %s" % ", ".join(extra), where)


def check_condition(raw, where):
    """A clean copy of one condition."""
    _need(isinstance(raw, dict), "not a condition", where)
    fact = raw.get("fact")
    _need(isinstance(fact, str) and fact in FACTS, "unknown fact: %s" % (fact,), where)
    kind = FACTS[fact]["type"]
    _keys(raw, {"fact", "not"} | {"tag": {"tags", "min", "count"}, "number": {"min", "max"}, "choice": {"in"},
                                 "names": {"in"}, "flag": set()}[kind], where)
    out = {"fact": fact}
    if kind == "tag":
        tags = raw.get("tags")
        if isinstance(tags, list):
            tags = dict.fromkeys(_names(tags, where, "at least one tag"), 1)
        _need(isinstance(tags, dict) and tags, "at least one tag is needed", where)
        _names(list(tags), where)
        out["tags"] = {t.strip(): _number(w, where, 0.01, 1, "a weight") for t, w in tags.items()}
        out["min"] = _number(raw.get("min"), where, 0.01, 1, "a threshold")
        count = raw.get("count", 1)
        _need(isinstance(count, int) and not isinstance(count, bool) and 1 <= count <= len(out["tags"]),
              "the number of tags wanted must be between 1 and %d" % len(out["tags"]), where)
        if count > 1:
            out["count"] = count
    elif kind == "number":
        ends = {k: _number(raw[k], where) for k in ("min", "max") if raw.get(k) is not None}
        _need(ends, "a smallest or a largest value is needed", where)
        _need(ends.get("min", -math.inf) <= ends.get("max", math.inf), "the smallest value is above the largest", where)
        out.update(ends)
    elif kind in ("choice", "names"):
        out["in"] = _names(raw.get("in"), where)
        known = FACTS[fact].get("options")
        if kind == "choice" and known:
            strange = [n for n in out["in"] if n not in known]
            _need(not strange, "there is no %s" % ", ".join(strange), where)
        if fact == "folder":
            out["in"] = [n.replace("\\", "/").strip("/") for n in out["in"]]
            _need(all(out["in"]), "the whole library is not a folder", where)
    _need(isinstance(raw.get("not", False), bool), "\"not\" is true or false", where)
    if raw.get("not"):
        out["not"] = True
    return out


def check_group(raw, where, nested):
    _keys(raw, ("match", "of"), where)
    _need(raw.get("match") in MATCHES, "match is \"all\" or \"any\"", where)
    _need(isinstance(raw.get("of"), list) and raw["of"], "at least one condition is needed", where)
    out = []
    for i, item in enumerate(raw["of"]):
        at = where + (i,)
        if isinstance(item, dict) and "of" in item:
            _need(nested, "a group inside a group inside a group", at)
            out.append(check_group(item, at, False))
        else:
            out.append(check_condition(item, at))
    return {"match": raw["match"], "of": out}


def check_body(raw):
    """The clean {"when", "unless"} of a rule."""
    _need(isinstance(raw, dict), "not a rule", ())
    unless = raw.get("unless") or []
    _need(isinstance(unless, list) and len(unless) <= MAX_GROUPS, "at most %d exceptions" % MAX_GROUPS, ("unless",))
    body = {"when": check_group(raw.get("when"), ("when",), True),
            "unless": [check_group(g, ("unless", i), False) for i, g in enumerate(unless)]}
    _need(sum(1 for _ in conditions(body)) <= MAX_CONDITIONS, "at most %d conditions" % MAX_CONDITIONS, ())
    return body


def conditions(rule):
    """(where it is, the condition) for each of a rule: ("when", 1), ("when", 0, 2), ("unless", 0, 1)."""
    for i, item in enumerate(rule["when"]["of"]):
        if "of" in item:
            for j, one in enumerate(item["of"]):
                yield ("when", i, j), one
        else:
            yield ("when", i), item
    for g, group in enumerate(rule.get("unless") or ()):
        for j, one in enumerate(group["of"]):
            yield ("unless", g, j), one


def fingerprint(rule):
    """What the rule catches, in twelve letters: the same for the same conditions, whatever it is called."""
    text = json.dumps([rule["when"], rule.get("unless") or []], sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------- what it says about files
#
# An answer for n files is a pair of boolean arrays (certainly yes, certainly no); unknown is neither.

def _pair(yes, known):
    if known is None:
        return yes, ~yes
    return yes & known, ~yes & known


def _all(answers):
    yes, no = answers[0]
    for y, n in answers[1:]:
        yes, no = yes & y, no | n
    return yes, no


def _any(answers):
    yes, no = answers[0]
    for y, n in answers[1:]:
        yes, no = yes | y, no & n
    return yes, no


def _combine(match, answers):
    return (_all if match == "all" else _any)(answers)


def tag_values(table, condition):
    """(value, how many of the tags are over MARKER_P) for every file."""
    value = np.zeros(table.n)
    count = np.zeros(table.n, dtype=np.int16)
    for name, weight in condition["tags"].items():
        at, p = table.tag(name)
        if len(at):
            value[at] = np.maximum(value[at], p * weight)
            count[at] += p >= MARKER_P
    return value, count


def values(table, condition):
    """(numbers, known) of a condition with a threshold: what its slider moves along."""
    if condition["fact"] == "tag":
        return tag_values(table, condition)[0], table.tagged
    return table.number(condition["fact"])


def has_threshold(condition):
    return FACTS[condition["fact"]]["type"] in ("tag", "number")


def answer(table, condition):
    fact, kind = condition["fact"], FACTS[condition["fact"]]["type"]
    if kind == "tag":
        value, count = tag_values(table, condition)
        yes, no = _pair((value >= condition["min"]) & (count >= condition.get("count", 1) if "count" in condition
                                                       else True), table.tagged)
    elif kind == "number":
        value, known = table.number(fact)
        yes, no = _pair((value >= condition.get("min", -math.inf)) & (value <= condition.get("max", math.inf)), known)
    elif kind == "flag":
        yes, no = _pair(*table.flag(fact, None))
    elif fact in ("excused",) or kind == "names":
        yes, no = _any([_pair(*table.flag(fact, name)) for name in condition["in"]])
    else:
        codes, names = table.choice(fact)
        wanted = [i for i, name in enumerate(names) if name in condition["in"]]
        yes, no = _pair(np.isin(codes, wanted), codes >= 0)
    return (no, yes) if condition.get("not") else (yes, no)


class Verdict:
    """One rule over one table. The answers of its conditions are kept, so "what if this one were different" costs
    nothing: that is what a slider's distribution, the borderline list and "which condition decided" are made of."""

    def __init__(self, rule, table):
        self.rule, self.table = rule, table
        self.answers = {where: answer(table, one) for where, one in conditions(rule)}
        self.yes, self.no = self.result()

    def result(self, flip=None):
        """(yes, no); flip = (where, bool): as if that condition were met, or not met, by every file."""
        def one(where):
            if flip and flip[0] == where:
                everywhere = np.full(self.table.n, flip[1])
                return everywhere, ~everywhere
            return self.answers[where]
        top = []
        for i, item in enumerate(self.rule["when"]["of"]):
            top.append(_combine(item["match"], [one(("when", i, j)) for j in range(len(item["of"]))])
                       if "of" in item else one(("when", i)))
        yes, no = _combine(self.rule["when"]["match"], top)
        for g, group in enumerate(self.rule.get("unless") or ()):
            y, n = _combine(group["match"], [one(("unless", g, j)) for j in range(len(group["of"]))])
            yes, no = yes & n, no | y
        return yes, no

    def rests_on(self, where):
        """The files whose fate this one condition decides: met, the rule says one thing, not met, the other."""
        return self.result((where, True))[0] ^ self.result((where, False))[0]

    def reach(self):
        """The files the rule is about at all: those that meet its "where" conditions."""
        yes = np.ones(self.table.n, dtype=bool)
        if self.rule["when"]["match"] == "all":
            for i, item in enumerate(self.rule["when"]["of"]):
                parts = item["of"] if "of" in item else [item]
                if all(FACTS[c["fact"]]["group"] == "where" for c in parts):
                    yes &= _combine(item["match"], [self.answers[("when", i, j)] for j in range(len(parts))])[0] \
                        if "of" in item else self.answers[("when", i)][0]
        return yes

    def scores(self, at):
        """How sure the rule is, for the files at these places: the value of its first tag condition that holds.
        1 for a rule that looks at no tag."""
        out = np.ones(len(at))
        open_ = np.ones(len(at), dtype=bool)
        for where, one in conditions(self.rule):
            if where[0] == "when" and one["fact"] == "tag" and not one.get("not") and open_.any():
                holds = self.answers[where][0][at] & open_
                out[holds] = tag_values(self.table, one)[0][at][holds]
                open_ &= ~holds
        return out

    def details(self, at):
        """The line under the reason, for the files at these places."""
        say = self.rule.get("say")
        if say:
            if not say.get("tags"):
                return [say["text"]] * len(at)
            found = [[] for _ in at]
            for name in say["tags"]:
                column = np.zeros(self.table.n)
                places, p = self.table.tag(name)
                column[places] = p
                for i, value in enumerate(column[at].tolist()):
                    if value >= MARKER_P:
                        found[i].append((name, value))
            if not say.get("as_listed"):
                found = [sorted(f, key=lambda hit: -hit[1]) for f in found]
            return ["%s (%s)" % (say["text"], ", ".join(name for name, _ in f[:say["most"]])) for f in found]
        lines = [[] for _ in at]
        for where, one in conditions(self.rule):
            if where[0] != "when" or FACTS[one["fact"]]["group"] == "where":
                continue
            met = self.answers[where][0][at]
            for i in np.flatnonzero(met).tolist():
                if len(lines[i]) < 3:
                    lines[i].append(self.shown(one, int(at[i])))
        return ["; ".join(line) for line in lines]

    def shown(self, condition, place):
        """What this file has where the condition looks: "no_humans 0.97", "Length 3.2 s"."""
        fact = condition["fact"]
        spec = FACTS[fact]
        if spec["type"] == "tag":
            found = []
            for name in condition["tags"]:
                places, p = self.table.tag(name)
                i = np.searchsorted(places, place)
                if i < len(places) and places[i] == place and p[i] > 0:
                    found.append((name, float(p[i])))
            found.sort(key=lambda hit: -hit[1])
            return ", ".join("%s %.2f" % hit for hit in found[:3]) or "none of these tags"
        if spec["type"] == "number":
            number, known = self.table.number(fact)
            if known is not None and not known[place]:
                return "%s: not known" % spec["label"]
            text = "%d" % number[place] if spec.get("whole") else "%.2f" % number[place]
            return "%s %s" % (spec["label"], text) + (" " + spec["unit"] if spec.get("unit") else "")
        if spec["type"] == "choice" and fact != "excused":
            codes, names = self.table.choice(fact)
            return "%s: %s" % (spec["label"], names[codes[place]] if codes[place] >= 0 else "not known")
        hits, unknown = [], False
        for name in condition.get("in") or [None]:
            yes, known = self.table.flag(fact, name)
            unknown |= known is not None and not known[place]
            if yes[place]:
                hits.append(name or "yes")
        return "%s: %s" % (spec["label"], ", ".join(hits) if hits else "not known" if unknown else "no")

    def explain(self, place):
        """What each condition says about one file, and which of them decided."""
        yes = bool(self.yes[place])
        rows, alone = [], []
        for where, one in conditions(self.rule):
            y, n = self.answers[where]
            rows.append({"where": list(where), "shown": self.shown(one, place),
                         "met": True if y[place] else False if n[place] else None})
            if self.rests_on(where)[place]:
                alone.append(list(where))
        return {"applies": yes, "unknown": not yes and not bool(self.no[place]), "conditions": rows, "decided": alone}


def applies(rule, table):
    """Verdict(rule, table).yes, from the table's memory if it has one."""
    key = fingerprint(rule)
    if key not in table.answered:
        table.answered[key] = Verdict(rule, table).yes
    return table.answered[key]


def in_turn(ruleset):
    """The rules that are switched on, as they are asked: those that keep, then the others in their order."""
    on = [r for r in ruleset if r.get("enabled", True)]
    return [r for r in on if r["outcome"] == "keep"] + [r for r in on if r["outcome"] != "keep"]


class Decision:
    """Every file against a list of rules: the first that applies decides. winner: its place in `rules`, or -1."""

    def __init__(self, ruleset, table):
        self.rules, self.table = in_turn(ruleset), table
        self.winner = np.full(table.n, -1, dtype=np.int16)
        for i, rule in enumerate(self.rules):
            self.winner[(self.winner < 0) & applies(rule, table)] = i

    def findings(self):
        """(place, rule, detail, score) of every file that a rule wants gone, a rule at a time."""
        for i, rule in enumerate(self.rules):
            at = np.flatnonzero(self.winner == i)
            if len(at) and rule["outcome"] != "keep":
                verdict = Verdict(rule, self.table)
                for place, detail, score in zip(at.tolist(), verdict.details(at), verdict.scores(at).tolist()):
                    yield place, rule, detail, score
