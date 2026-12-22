"""Several named API tokens per user, in a STAGED server.py: the move of the
old single api_token into the list as "legacy", X-API-Key against any of a
user's tokens, the "read" scope, last_used, the settings routes, api_token.py
and the token lookup of pixiv_follow_sync.py. Run out of the AST in Flask test
requests against a synthetic users.json in a temp dir (no real token is read
or printed). Nothing under /data2 is written.

  venv/bin/python api_tokens_check.py /tmp/.../server.py
"""
import ast
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types

BASE = os.environ.get("ATRIHORD_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER = os.path.abspath(sys.argv[1])
STAGE = os.path.dirname(SERVER)
sys.path.insert(0, BASE)
sys.path.insert(0, STAGE)

tmp = tempfile.mkdtemp(prefix="api_tokens_check_")
USERS = os.path.join(tmp, "users.json")
OLD = "old-single-token-" + "x" * 30


def write_users(users):
    with open(USERS, "w") as fh:
        json.dump(users, fh)


def read_users():
    return json.load(open(USERS))


def fresh():
    write_users([{"username": "alice", "role": "admin", "api_token": OLD},
                 {"username": "guest1", "role": "guest"}])


def ast_defs(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    defs = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            defs[node.name] = node
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    defs.setdefault(t.id, node)
    return tree, defs


tree, defs = ast_defs(SERVER)
ns = {"__name__": "harness", "__file__": os.path.join(BASE, "server.py")}
for node in tree.body:
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        try:
            exec(compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec"), ns)
        except Exception:
            pass


def resolve(thunk):
    for _ in range(400):
        try:
            return thunk()
        except NameError as exc:
            missing = getattr(exc, "name", None) or str(exc).split("'")[1]
            if missing in ns or missing not in defs:
                raise
            load(missing)
    raise RuntimeError("names did not resolve")


def load(name):
    code = compile(ast.Module(body=[defs[name]], type_ignores=[]), SERVER, "exec")
    resolve(lambda: exec(code, ns))


ns["USERS_FILE"] = USERS
ns["get_authenticated_user"] = lambda: {"username": "alice", "role": "admin"}
for name in ("users_lock", "_read_users_unlocked", "_write_users_unlocked", "load_users", "app",
             "API_TOKEN_SCOPES", "API_TOKEN_LABEL_MAX", "API_TOKEN_LAST_USED_EVERY_S", "_api_token_touched",
             "migrate_user_tokens", "user_api_tokens", "public_token_info", "migrate_users_file_tokens",
             "_touch_api_token", "get_api_token_user", "settings_users", "settings_user_tokens",
             "settings_user_token_revoke"):
    load(name)
app = ns["app"]

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail else ""))


def who(key, method="GET"):
    headers = {"X-API-Key": key} if key is not None else {}
    with app.test_request_context("/api/music/library", method=method, headers=headers):
        u = ns["get_api_token_user"]()
    return u["username"] if u else None


def call(fn, path, method="GET", body=None, args=()):
    with app.test_request_context(path, method=method, json=body):
        resp = resolve(lambda: ns[fn](*args))
    status = 200
    if isinstance(resp, tuple):
        resp, status = resp[0], resp[1]
    return status, resp.get_json()


# --- the old single token, before and after the move -------------------
fresh()
check("unmigrated legacy token still accepted", who(OLD) == "alice")
check("wrong token refused", who(OLD + "x") is None and who("") is None and who(None) is None)
status, data = call("settings_users", "/api/settings/users")
alice = data["users"][0]
check("GET users lists the legacy token without its secret",
      status == 200 and alice["has_token"] and [t["label"] for t in alice["tokens"]] == ["legacy"]
      and OLD not in json.dumps(data), alice)

moved = ns["migrate_users_file_tokens"]()
users = read_users()
check("start-up migration moves api_token into api_tokens as legacy, value unchanged",
      moved == 1 and "api_token" not in users[0]
      and [(t["label"], t["token"], t["scope"]) for t in users[0]["api_tokens"]] == [("legacy", OLD, "full")],
      users[0])
check("migration is idempotent", ns["migrate_users_file_tokens"]() == 0 and read_users() == users)
check("legacy token accepted after migration", who(OLD) == "alice")

# --- more tokens --------------------------------------------------------
status, phone = call("settings_user_tokens", "/api/settings/users/alice/tokens", "POST",
                     {"label": "phone"}, args=("alice",))
check("POST issues a second token, secret returned once", status == 200 and len(phone.get("token", "")) > 30
      and phone["label"] == "phone" and phone["scope"] == "full" and phone["created"], phone.get("label"))
status, radio = call("settings_user_tokens", "/api/settings/users/alice/tokens", "POST",
                     {"label": "racing radio", "scope": "read"}, args=("alice",))
check("POST issues a read-scoped token", status == 200 and radio["scope"] == "read")
check("every token of the user is accepted",
      who(OLD) == who(phone["token"]) == who(radio["token"]) == "alice")
status, _ = call("settings_user_tokens", "/api/settings/users/alice/tokens", "POST", {"label": "Phone"}, args=("alice",))
check("a label the user already has is refused (409)", status == 409)
status, _ = call("settings_user_tokens", "/api/settings/users/alice/tokens", "POST", {"label": "x", "scope": "root"},
                 args=("alice",))
status2, _ = call("settings_user_tokens", "/api/settings/users/alice/tokens", "POST", {"label": " "}, args=("alice",))
check("bad scope and empty label are 400", status == 400 and status2 == 400)
status, data = call("settings_user_tokens", "/api/settings/users/alice/tokens", args=("alice",))
check("GET tokens lists labels and no secrets",
      status == 200 and [t["label"] for t in data["tokens"]] == ["legacy", "phone", "racing radio"]
      and all("token" not in t for t in data["tokens"])
      and phone["token"] not in json.dumps(data) and OLD not in json.dumps(data))

# --- scope and last_used ------------------------------------------------
check("read token: GET allowed", who(radio["token"], "GET") == "alice" and who(radio["token"], "HEAD") == "alice")
check("read token: POST/DELETE refused", who(radio["token"], "POST") is None and who(radio["token"], "DELETE") is None)
check("full token: POST allowed", who(phone["token"], "POST") == "alice")
by_label = {t["label"]: t for t in read_users()[0]["api_tokens"]}
check("last_used written on use", by_label["phone"]["last_used"] and by_label["racing radio"]["last_used"])
stamp = by_label["phone"]["last_used"]
before = open(USERS).read()
who(phone["token"])
check("last_used written at most once a minute (no rewrite on the next request)",
      open(USERS).read() == before and read_users()[0]["api_tokens"][1]["last_used"] == stamp)

# --- revoke -------------------------------------------------------------
status, data = call("settings_user_token_revoke", "/api/settings/users/alice/tokens/x", "DELETE",
                    args=("alice", phone["id"]))
check("DELETE revokes one token", status == 200 and data["label"] == "phone")
check("revoked token refused, the others still work",
      who(phone["token"]) is None and who(OLD) == "alice" and who(radio["token"]) == "alice")
status, _ = call("settings_user_token_revoke", "/api/settings/users/alice/tokens/x", "DELETE",
                 args=("alice", "nope"))
check("unknown token id is 404", status == 404)
status, _ = call("settings_user_tokens", "/api/settings/users/nobody/tokens", "POST", {"label": "x"}, args=("nobody",))
check("unknown user is 404", status == 404)
fresh()
status, data = call("settings_user_token_revoke", "/api/settings/users/alice/tokens/legacy", "DELETE",
                    args=("alice", "legacy"))
check("an unmigrated legacy token can be revoked by its listed id",
      status == 200 and who(OLD) is None and not read_users()[0].get("api_tokens") and "api_token" not in read_users()[0])

# --- api_token.py -------------------------------------------------------
cli_path = os.path.join(STAGE, "api_token.py")
if not os.path.exists(cli_path):
    cli_path = os.path.join(BASE, "api_token.py")
spec = importlib.util.spec_from_file_location("api_token_staged", cli_path)
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
from pathlib import Path  # noqa: E402
cli.USERS_FILE = Path(USERS)
fresh()
import contextlib  # noqa: E402
import io  # noqa: E402


def run(fn, **kw):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fn(types.SimpleNamespace(**kw))
    return code, out.getvalue() + err.getvalue()


code, out = run(cli.cmd_issue, user="alice", label="radio", scope="read", replace=False)
toks = read_users()[0]["api_tokens"]
check("cli issue keeps the old token as legacy and adds a new one",
      code == 0 and [(t["label"], t["scope"]) for t in toks] == [("legacy", "full"), ("radio", "read")]
      and toks[0]["token"] == OLD and toks[1]["token"] in out)
code, out = run(cli.cmd_issue, user="alice", label="radio", scope="full", replace=False)
check("cli issue refuses an existing label", code == 1 and len(read_users()[0]["api_tokens"]) == 2)
old_radio = read_users()[0]["api_tokens"][1]["token"]
code, out = run(cli.cmd_issue, user="alice", label="radio", scope="full", replace=True)
toks = read_users()[0]["api_tokens"]
check("cli issue --replace replaces only that label",
      code == 0 and len(toks) == 2 and toks[1]["token"] != old_radio and toks[0]["token"] == OLD)
code, out = run(cli.cmd_list, user="alice")
check("cli list shows labels, never a secret",
      code == 0 and "legacy" in out and "radio" in out and OLD not in out and toks[1]["token"] not in out, out)
code, out = run(cli.cmd_revoke, user="alice", label="radio")
check("cli revoke removes one label", code == 0 and [t["label"] for t in read_users()[0]["api_tokens"]] == ["legacy"])
code, _ = run(cli.cmd_revoke, user="alice", label="radio")
check("cli revoke of a missing label fails", code == 1)

# --- pixiv_follow_sync.py reads its token from users.json ----------------
pix_path = os.path.join(STAGE, "pixiv_follow_sync.py")
if not os.path.exists(pix_path):
    pix_path = os.path.join(BASE, "pixiv_follow_sync.py")
ptree, pdefs = ast_defs(pix_path)
pns = {"json": json, "USERS_FILE": USERS}
exec(compile(ast.Module(body=[pdefs["ServerError"], pdefs["Server"]], type_ignores=[]), pix_path, "exec"), pns)
srv = pns["Server"]("http://x", "alice", users_file=USERS)
fresh()
check("pixiv sync: old single token", srv._token() == OLD)
ns["migrate_users_file_tokens"]()
check("pixiv sync: migrated legacy token", srv._token() == OLD)
users = read_users()
users[0]["api_tokens"].insert(0, {"id": "r", "label": "radio", "token": "read-only", "scope": "read"})
users[0]["api_tokens"].append({"id": "p", "label": "pixiv-sync", "token": "pixiv-one", "scope": "full"})
write_users(users)
check("pixiv sync: prefers pixiv-sync, never a read token", srv._token() == "pixiv-one")
users[0]["api_tokens"] = [users[0]["api_tokens"][0]]
write_users(users)
try:
    srv._token()
    check("pixiv sync: only a read token is an error", False)
except pns["ServerError"]:
    check("pixiv sync: only a read token is an error", True)

shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if ok else "SOME CHECKS FAILED")
