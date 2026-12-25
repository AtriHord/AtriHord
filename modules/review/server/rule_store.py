"""The rules in force: those that come with the module, and what the owner made of them in the rule designer.

    module_review_rules.json        next to server.py; written by a save in the designer, never by itself
    module_review_rules_good.json   a copy of the last one that was accepted

NO FILE: the built-in rules, and which of them trash by themselves is what config.json's auto_trash_reasons says. A
server on which nobody used the designer is as it was. With a file, the file is all that counts.

    {"version": 1, "revision": 7, "saved_at": ..., "saved_by": "ann",
     "rules": [{"id": "no-subject", "builtin": true, "enabled": true, "outcome": "trash"},
               {"id": "r-3f2a91", "name": "...", "enabled": true, "outcome": "suggest", "when": ..., "unless": ...}]}

A built-in rule has its conditions in the file only if they were changed: until then a later version's better ones apply.
One that the file does not name (a later version brought it) is there too, and suggests.

A file that is not well formed is refused whole, and what was in force stays: the rules in memory, or at start the copy.
With neither, the built-in rules suggest and nothing is trashed by itself. `problem` says what is wrong.
"""
from __future__ import annotations

import copy
import json
import os
import re
import secrets
import threading
import time

from . import builtin_rules
from . import rules
from .rules import RuleError

VERSION = 1
# {from version: function(data) -> data of the next version}. A file of an older version is read through these; it is
# written in the new form by the next save.
UPGRADES = {}
ID = re.compile(r"r-[0-9a-f]{6,16}$")
MAX_NAME = 80


class Conflict(Exception):
    """The rules are not (any more) as the person who asked saw them."""


def as_builtin(rule_id, enabled=True, outcome="suggest"):
    rule = copy.deepcopy(builtin_rules.BY_ID[rule_id])
    return dict({"name": rule["reason"]}, **rule, builtin=True, enabled=enabled, outcome=outcome)


def parse_rules(raw):
    """The clean list of rules from a file's or a request's, or RuleError. Its first `where` is the rule's place."""
    if not isinstance(raw, list):
        raise RuleError("the rules are a list")
    if len(raw) > rules.MAX_RULES + len(builtin_rules.RULES):
        raise RuleError("at most %d rules" % rules.MAX_RULES)
    out, ids, names = [], set(), {r["reason"].casefold(): r["id"] for r in builtin_rules.RULES}
    names.update((r["name"].casefold(), r["id"]) for r in builtin_rules.RULES if "name" in r)
    for place, item in enumerate(raw):
        try:
            rule = _parse(item)
        except RuleError as exc:
            raise RuleError(str(exc), [place] + exc.where) from None
        if rule["id"] in ids:
            raise RuleError("the rule %s is there twice" % rule["id"], [place])
        ids.add(rule["id"])
        if not rule["builtin"]:
            if names.setdefault(rule["name"].casefold(), rule["id"]) != rule["id"]:
                raise RuleError("another rule is called \"%s\"" % rule["name"], [place, "name"])
        out.append(rule)
    out += [as_builtin(r["id"]) for r in builtin_rules.RULES if r["id"] not in ids]
    # Two rules that say the same reason are one to the queue and to the automatic pass, which know it by that.
    for reason in {r["reason"] for r in out}:
        same = [r for r in out if r["reason"] == reason]
        if len({r["outcome"] for r in same if r["enabled"]}) > 1:
            raise RuleError("the rules that say \"%s\" need the same outcome" % reason, [out.index(same[-1]), "outcome"])
    return out


def _parse(item):
    allowed = {"id", "builtin", "enabled", "outcome", "name", "when", "unless", "armed"}
    if not isinstance(item, dict):
        raise RuleError("not a rule")
    extra = sorted(str(k) for k in set(item) - allowed)
    if extra:
        raise RuleError("unknown entry: %s" % ", ".join(extra))
    rule_id, builtin = item.get("id"), item.get("builtin", False)
    if builtin is True:
        if not isinstance(rule_id, str) or rule_id not in builtin_rules.BY_ID:
            raise RuleError("there is no built-in rule %s" % (rule_id,))
    elif builtin is not False or not isinstance(rule_id, str) or not ID.match(rule_id):
        raise RuleError("a rule needs an id of its own")
    if not isinstance(item.get("enabled", True), bool):
        raise RuleError("\"enabled\" is true or false", ["enabled"])
    if item.get("outcome") not in rules.OUTCOMES:
        raise RuleError("the outcome is one of %s" % ", ".join(rules.OUTCOMES), ["outcome"])
    if builtin:
        rule = as_builtin(rule_id, item.get("enabled", True), item["outcome"])
        if "when" in item:
            body = rules.check_body(item)
            if body != {k: rule[k] for k in ("when", "unless")}:
                rule.update(body, changed=True)
    else:
        name = item.get("name")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > MAX_NAME:
            raise RuleError("a name of at most %d characters is needed" % MAX_NAME, ["name"])
        name = " ".join(name.split())
        rule = dict({"id": rule_id, "name": name, "reason": name, "builtin": False,
                     "enabled": item.get("enabled", True), "outcome": item["outcome"]}, **rules.check_body(item))
    if isinstance(item.get("armed"), dict) and rule["outcome"] == "trash":
        rule["armed"] = {k: item["armed"][k] for k in ("at", "by", "count") if isinstance(item["armed"].get(k), (int, float, str))}
    return rule


def for_file(rule):
    """What of a rule is written: a built-in one's conditions only if they were changed."""
    keep = ["id", "enabled", "outcome"] + (["builtin"] if rule["builtin"] else ["name"])
    if not rule["builtin"] or rule.get("changed"):
        keep += ["when", "unless"]
    if rule.get("armed"):
        keep.append("armed")
    return {k: rule[k] for k in keep}


def read_file(data):
    """(revision, saved_at, saved_by, rules) of a file's content, whatever version it is of."""
    if not isinstance(data, dict) or not isinstance(data.get("version"), int) or isinstance(data["version"], bool):
        raise RuleError("not a rule file")
    if data["version"] > VERSION:
        raise RuleError("the file is of version %d, this module knows up to %d" % (data["version"], VERSION))
    while data["version"] < VERSION:
        if data["version"] not in UPGRADES:
            raise RuleError("there is no way from version %d" % data["version"])
        data = dict(UPGRADES[data["version"]](copy.deepcopy(data)), version=data["version"] + 1)
    revision = data.get("revision")
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        raise RuleError("the revision is missing")
    return revision, data.get("saved_at"), data.get("saved_by"), parse_rules(data.get("rules"))


def ahead_of(ruleset, rule):
    """What a file has to get past before this rule is asked: the conditions of the keep rules and of the rules in front."""
    out = set()
    for other in ruleset:
        if other["id"] == rule["id"]:
            continue
        if other["enabled"] and (other["outcome"] == "keep" or ruleset.index(other) < ruleset.index(rule)):
            out.add(rules.fingerprint(other))
    return out


def stamp(ruleset, reason):
    """Everything that decides which files the rules of this reason get, in one word."""
    mine = [r for r in ruleset if r["reason"] == reason and r["enabled"]]
    return "|".join(sorted(rules.fingerprint(r) + ":" + ",".join(sorted(ahead_of(ruleset, r))) for r in mine))


class Store:
    def __init__(self, path, trusted):
        """trusted(): the reasons config.json trusts, for a server without a rule file."""
        self.path, self.good_path = path, path[:-len(".json")] + "_good.json"
        self._trusted = trusted
        self._lock = threading.RLock()
        self._seen = ()                 # the file as it was when last read: (mtime, size); None = there is none
        self._rules = None
        self.custom, self.problem = False, None
        self.revision, self.saved_at, self.saved_by = 0, None, None

    # ---- reading
    def _stat(self):
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            return None
        return st.st_mtime_ns, st.st_size

    def _load(self):
        """Look at the file again if it is not the one last looked at."""
        seen = self._stat()
        if seen == self._seen:
            return
        first, self._seen = self._seen == (), seen
        if seen is None:
            self._rules, self.custom, self.problem = None, False, None
            self.revision, self.saved_at, self.saved_by = 0, None, None
            return
        try:
            self._take(self.path)
            self.problem = None
        except (OSError, ValueError) as exc:
            self.problem = "%s is not used: %s" % (os.path.basename(self.path), exc)
            print("[Warning] review rules: " + self.problem)
            if first:                           # at start: what was accepted last. Later: what is in force
                self.custom = True
                try:
                    self._take(self.good_path)
                except (OSError, ValueError):
                    self._rules = [as_builtin(r["id"]) for r in builtin_rules.RULES]
                    self.problem += ". There is no copy of the last good one either, so nothing is trashed automatically."
            return
        try:
            self._write(self.good_path, self._read(self.path))
        except OSError as exc:
            print("[Warning] review rules: no copy kept: %s" % exc)

    @staticmethod
    def _read(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def _take(self, path):
        revision, saved_at, saved_by, found = read_file(self._read(path))
        self._rules, self.custom = found, True
        self.revision, self.saved_at, self.saved_by = revision, saved_at, saved_by

    @staticmethod
    def _write(path, data):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, indent=1, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)

    def all(self):
        """Every rule in its order, each with everything about it."""
        with self._lock:
            self._load()
            if self.custom:
                return copy.deepcopy(self._rules)
            trusted = self._trusted()
            return [as_builtin(r["id"], outcome="trash" if r["reason"] in trusted else "suggest") for r in builtin_rules.RULES]

    def enabled(self):
        return [r for r in self.all() if r["enabled"]]

    def trusted(self):
        """The reasons whose files are trashed without a person, in the order of the rules."""
        return tuple(dict.fromkeys(r["reason"] for r in self.enabled() if r["outcome"] == "trash"))

    def touched(self):
        """Has the owner ever saved rules of their own? Also when the file has been deleted since: what those rules
        suggested may still wait in the queue."""
        with self._lock:
            self._load()
            return self.custom or os.path.exists(self.good_path)

    def state(self):
        with self._lock:
            self._load()
            return {"revision": self.revision, "custom": self.custom, "problem": self.problem,
                    "saved_at": self.saved_at, "saved_by": self.saved_by}

    # ---- changing
    def draft(self, raw, place=None, others=None):
        """(the rules with this one as it is being edited in its place, the clean rule itself); nothing is saved.
        others: the whole list as it is being edited, this one in it (raw is its id then); else the rules in force."""
        if others is not None:
            ruleset = parse_rules(others)
            rule = next((r for r in ruleset if r["id"] == raw), None)
            if rule is None:
                raise RuleError("the rule is not in the list")
            rule["enabled"] = True
            return ruleset, rule
        ruleset = self.all()
        item = dict(raw) if isinstance(raw, dict) else raw
        if isinstance(item, dict):
            item.setdefault("id", "r-000000")
            item.setdefault("name", "new rule")
            item.setdefault("builtin", False)
            item.pop("armed", None)
        rule = _parse(item)
        rule["enabled"] = True
        at = next((i for i, r in enumerate(ruleset) if r["id"] == rule["id"]), None)
        if at is not None:
            del ruleset[at]
        if isinstance(place, int) and not isinstance(place, bool):
            at = max(0, min(place, len(ruleset)))
        ruleset.insert(len(ruleset) if at is None else at, rule)
        return ruleset, rule

    def save(self, raw, revision, by):
        """Put a list of rules in force. Returns the names of the rules that trashed by themselves and do not any more:
        a rule is trusted for what it was seen to catch, so whatever could make it catch more takes the trust away."""
        with self._lock:
            before = self.all()
            if revision != self.revision:
                raise Conflict("the rules were changed meanwhile")
            after = parse_rules(raw)
            lost = []
            was = {r["id"]: r for r in before}
            for rule in after:
                old = was.get(rule["id"])
                if rule["outcome"] != "trash":
                    continue
                if old is None or old["outcome"] != "trash":
                    raise RuleError("\"%s\" can only be made to trash by itself in a step of its own" % rule["name"],
                                    [after.index(rule), "outcome"])
                if (rules.fingerprint(rule) != rules.fingerprint(old) or rule["reason"] != old["reason"]
                        or not (rule["enabled"] and old["enabled"]) or ahead_of(before, old) - ahead_of(after, rule)):
                    lost.append(rule)
                elif old.get("armed"):
                    rule["armed"] = old["armed"]
            reasons = {r["reason"] for r in lost}
            for rule in after:
                if rule["reason"] in reasons:
                    rule["outcome"] = "suggest"
                    rule.pop("armed", None)
            self._put(after, by)
            return sorted(reasons)

    def arm(self, rule_id, revision, by, count, expected):
        """Let the rule, and those that say the same reason, trash by themselves. `expected` is the stamp() of what the
        person looked at."""
        with self._lock:
            ruleset = self.all()
            if revision != self.revision:
                raise Conflict("the rules were changed meanwhile")
            rule = next((r for r in ruleset if r["id"] == rule_id), None)
            if rule is None or not rule["enabled"]:
                raise RuleError("there is no such rule, or it is switched off")
            if rule["outcome"] == "keep":
                raise RuleError("a rule that keeps files cannot trash them")
            if stamp(ruleset, rule["reason"]) != expected:
                raise Conflict("the rules are not as they were when you looked")
            for r in ruleset:
                if r["reason"] == rule["reason"] and r["enabled"]:
                    r["outcome"] = "trash"
                    r["armed"] = {"at": time.time(), "by": by, "count": count}
            self._put(ruleset, by)

    def _put(self, ruleset, by):
        data = {"version": VERSION, "revision": self.revision + 1, "saved_at": time.time(), "saved_by": by,
                "rules": [for_file(r) for r in ruleset]}
        read_file(data)                         # what is written can be read
        self._write(self.path, data)
        self._seen = None                       # look at it, whatever its time and size
        self._load()
        if self.problem:
            raise OSError(self.problem)

    @staticmethod
    def new_id():
        return "r-" + secrets.token_hex(4)
