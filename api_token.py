#!/usr/bin/env python3
"""Mint, list and revoke web-dl API tokens.

An API token is the credential for things that cannot hold a browser session:
the phone's share-to-disk shortcut, scripts, cron. Clients send it as

    X-API-Key: <token>

which server.py checks in get_authenticated_user() alongside the session
cookie. A token carries the same role as the user it belongs to, so a token on
a guest account can browse media and nothing more.

A user can hold several tokens, one per client, each with a label. The
old single token of a user moves into the list as "legacy", value unchanged.
Scope "read" limits a token to GET requests.

Run it on the server, next to users.json:

    python3 api_token.py list   [--user root]
    python3 api_token.py issue  --user root --label phone [--scope read] [--replace]
    python3 api_token.py revoke --user root --label phone

The token is printed once, at issue time; list never shows it. It is stored
verbatim in users.json (mode 0600) rather than hashed: a script on the server
may read its token from this file, and the file is readable by the service
account only.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import tempfile
import time
from pathlib import Path

USERS_FILE = Path(__file__).resolve().parent / "users.json"
SCOPES = ("full", "read")


def read_users() -> list:
    return json.loads(USERS_FILE.read_text(encoding="utf-8"))


def write_users(users: list) -> None:
    """Atomic replace, so a crash or a concurrent read never sees half a file.

    The server writes this file too, under its own lock, which this process
    cannot share. Token changes are rare and hand-run, so the practical advice
    is simply not to mint a token in the same second someone is editing users
    in the UI."""
    fd, tmp = tempfile.mkstemp(dir=str(USERS_FILE.parent), prefix=".users-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(users, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, USERS_FILE)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def find(users: list, username: str) -> dict | None:
    for u in users:
        if u["username"].lower() == username.lower():
            return u
    return None


def migrate(user: dict) -> bool:
    """The old single api_token -> api_tokens [{label "legacy"}], value
    unchanged. Same rule as migrate_user_tokens() in server.py."""
    old = user.pop("api_token", None)
    if not old:
        return False
    tokens = user.setdefault("api_tokens", [])
    if not any(t.get("token") == old for t in tokens):
        label, n = "legacy", 2
        while any(t.get("label") == label for t in tokens):
            label, n = f"legacy-{n}", n + 1
        tokens.append({"id": secrets.token_hex(6), "label": label, "token": str(old),
                       "scope": "full", "created": None, "last_used": None})
    return True


def when(ts) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "-"


def cmd_list(args) -> int:
    users = read_users()
    if args.user and find(users, args.user) is None:
        print(f"no such user: {args.user}", file=sys.stderr)
        return 1
    for u in users:
        if args.user and u["username"].lower() != args.user.lower():
            continue
        migrate(u)   # for display only; not written
        tokens = u.get("api_tokens") or []
        print(f"{u['username']} (role {u.get('role', 'admin')}): "
              f"{len(tokens)} token{'' if len(tokens) == 1 else 's'}")
        for t in tokens:
            print(f"    {t.get('label', '?'):<20} scope={t.get('scope') or 'full':<5} "
                  f"created={when(t.get('created')):<16} last used={when(t.get('last_used'))}")
    return 0


def cmd_issue(args) -> int:
    if args.scope not in SCOPES:
        print(f"scope must be one of {', '.join(SCOPES)}", file=sys.stderr)
        return 1
    label = args.label.strip()
    if not label or len(label) > 40:
        print("the label must be 1-40 characters", file=sys.stderr)
        return 1
    users = read_users()
    user = find(users, args.user)
    if user is None:
        print(f"no such user: {args.user}", file=sys.stderr)
        return 1
    migrate(user)
    tokens = user.setdefault("api_tokens", [])
    same = [t for t in tokens if (t.get("label") or "").lower() == label.lower()]
    if same and not args.replace:
        print(f"{user['username']} already has a token called {label!r}; "
              f"pass --replace to replace it, or pick another label.", file=sys.stderr)
        return 1
    for t in same:
        tokens.remove(t)
    token = secrets.token_urlsafe(32)
    tokens.append({"id": secrets.token_hex(6), "label": label, "token": token, "scope": args.scope,
                   "created": time.time(), "last_used": None})
    write_users(users)
    print(f"{'Replaced' if same else 'Issued'} API token {label!r} ({args.scope}) for "
          f"{user['username']} (role {user.get('role', 'admin')}).")
    print("Shown once -- store it now:\n")
    print(f"    {token}\n")
    print("Use it as a header:\n")
    print(f'    X-API-Key: {token}\n')
    print("Takes effect immediately; the server re-reads users.json per request.")
    return 0


def cmd_revoke(args) -> int:
    users = read_users()
    user = find(users, args.user)
    if user is None:
        print(f"no such user: {args.user}", file=sys.stderr)
        return 1
    migrate(user)
    tokens = user.get("api_tokens") or []
    gone = [t for t in tokens if (t.get("label") or "").lower() == args.label.strip().lower()]
    if not gone:
        print(f"{user['username']} has no token called {args.label!r}; nothing to do.")
        return 1
    for t in gone:
        tokens.remove(t)
    write_users(users)
    print(f"Revoked the API token {args.label!r} of {user['username']}. Effective immediately.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("list", help="show each account's tokens (never the secrets)")
    sp.add_argument("--user")
    sp.set_defaults(fn=cmd_list)
    sp = sub.add_parser("issue", help="create a token")
    sp.add_argument("--user", required=True)
    sp.add_argument("--label", required=True, help="what uses it, e.g. phone, racing-radio")
    sp.add_argument("--scope", default="full", help="full (default) or read: GET requests only")
    sp.add_argument("--replace", action="store_true", help="replace a token with the same label")
    sp.set_defaults(fn=cmd_issue)
    sp = sub.add_parser("revoke", help="delete a token")
    sp.add_argument("--user", required=True)
    sp.add_argument("--label", required=True)
    sp.set_defaults(fn=cmd_revoke)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
