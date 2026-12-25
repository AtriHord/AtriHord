"""The settings API of a STAGED server.py, run out of its AST in a Flask test
request, against temporary copies: config.json, indexer_config.json and the
usage/volume files are copied into a private temp dir, users.json is synthetic
(no real API tokens are copied). Nothing under /data2 is written.

  venv/bin/python settings_server_check.py /tmp/.../server.py
"""
import ast
import json
import os
import shutil
import sys
import tempfile

BASE = os.environ.get("ATRIHORD_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER = os.path.abspath(sys.argv[1])
sys.path.insert(0, BASE)
# The staged server's own modules come first: a new one (song_covers.py) is
# not on the live server yet, and a changed one must be read from the stage.
sys.path.insert(0, os.path.dirname(SERVER))
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import module_part  # noqa: E402

tmp = tempfile.mkdtemp(prefix="settings_check_")
for name in ("config.json", "indexer_config.json", "pipeline_usage.json", "download_volume.json"):
    if os.path.exists(os.path.join(BASE, name)):
        shutil.copy(os.path.join(BASE, name), os.path.join(tmp, name))
with open(os.path.join(tmp, "users.json"), "w") as fh:
    json.dump([{"username": "alice", "role": "admin", "prefs": {"advanced_mode": True}},
               {"username": "guest1", "role": "guest"}], fh)

tree = ast.parse(open(SERVER, encoding="utf-8").read())
defs = {}
ns = {"__name__": "harness", "__file__": os.path.join(BASE, "server.py")}
for node in tree.body:
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        try:
            exec(compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec"), ns)
        except Exception:
            pass
    elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
        defs[node.name] = node
    elif isinstance(node, ast.Assign):
        for t in node.targets:
            if isinstance(t, ast.Name):
                defs.setdefault(t.id, node)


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


# Every file the code under test could write points into the temp dir.
ns["CONFIG_FILE"] = os.path.join(tmp, "config.json")
ns["USERS_FILE"] = os.path.join(tmp, "users.json")
ns["INDEXER_CONFIG_FILE"] = os.path.join(tmp, "indexer_config.json")
ns["DOWNLOAD_VOLUME_FILE"] = os.path.join(tmp, "download_volume.json")
ns["get_authenticated_user"] = lambda: {"username": "alice", "role": "admin"}
ns["_gpu_changed"] = lambda: None                  # a new token asks the worker again; there is none here
ns["GPU"] = type("NoWorker", (), {"sync": staticmethod(lambda: None)})()
for name in ("_read_roots_unlocked", "_read_users_unlocked", "app", "get_settings", "put_settings", "settings_users",
             "migrate_user_tokens", "user_api_tokens", "public_token_info", "API_TOKEN_SCOPES",
             "API_TOKEN_LABEL_MAX", "settings_user_tokens", "settings_user_token_revoke", "settings_stats", "settings_dimensions_run"):
    load(name)
app = ns["app"]


def server_name(name):
    """What server.py exports to a module; nothing here calls more than the settings of one."""
    if name not in ns:
        try:
            load(name)
        except Exception:
            ns[name] = None
    return ns[name]


def call(fn, path, method="GET", body=None, args=()):
    with app.test_request_context(path, method=method, json=body):
        resp = resolve(lambda: ns[fn](*args))
    status = 200
    if isinstance(resp, tuple):
        resp, status = resp[0], resp[1]
    return status, resp.get_json()


ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail else ""))


#        without its module a feature has no section, no field and no way to save one
status, data = call("get_settings", "/api/settings")
ns["CONFIG"].setdefault("interpolation", {})["default_mbps"] = 40       # what somebody saved while the module was there
check("without the Smooth motion module: no section, no value", status == 200 and "interpolation" not in [s["id"] for s in data["schema"]]
      and not [k for k in data["values"] if k.startswith("interpolation.")])
status, out = call("put_settings", "/api/settings", "PUT", {"values": {"interpolation.enabled": False}})
check("... and its settings are refused", status == 400 and "interpolation.enabled" in out["errors"], out)
status, out = call("put_settings", "/api/settings", "PUT", {"values": {"trash_purge_days": 11}})
check("... saving others keeps what was set for it", status == 200
      and json.load(open(os.path.join(tmp, "config.json"), encoding="utf-8"))["interpolation"]["default_mbps"] == 40, out)
check("without the 2D to 3D module: no section, no value", status == 200 and "stereo3d" not in [s["id"] for s in data["schema"]]
      and not [k for k in data["values"] if k.startswith("stereo3d.")])
status, out = call("put_settings", "/api/settings", "PUT", {"values": {"stereo3d.enabled": False}})
check("... and its settings are refused", status == 400 and "stereo3d.enabled" in out["errors"], out)
ns["CONFIG"].setdefault("live_upscale", {})["cache_days"] = 9
status, data = call("get_settings", "/api/settings")
check("without the Live upscaling module: no section, no value", status == 200 and "live_upscale" not in [s["id"] for s in data["schema"]]
      and not [k for k in data["values"] if k.startswith("live_upscale.")])
status, out = call("put_settings", "/api/settings", "PUT", {"values": {"live_upscale.enabled": False}})
check("... and its settings are refused", status == 400 and "live_upscale.enabled" in out["errors"], out)
status, out = call("put_settings", "/api/settings", "PUT", {"values": {"trash_purge_days": 12}})
check("... saving others keeps what was set for it", status == 200
      and json.load(open(os.path.join(tmp, "config.json"), encoding="utf-8"))["live_upscale"]["cache_days"] == 9, out)
ns["CONFIG"]["auto_trash_reasons"] = ["photo on pixiv"]
status, data = call("get_settings", "/api/settings")
check("without the review module: no field, no value", status == 200 and "auto_trash_reasons" not in data["values"]
      and "auto_trash_reasons" not in [f["key"] for s in data["schema"] for f in s["fields"]])
status, out = call("put_settings", "/api/settings", "PUT", {"values": {"auto_trash_reasons": ["no subject"]}})
check("... and it is refused", status == 400 and "auto_trash_reasons" in out["errors"], out)
status, out = call("put_settings", "/api/settings", "PUT", {"values": {"trash_purge_days": 13}})
check("... saving others keeps what was set for it", status == 200
      and json.load(open(os.path.join(tmp, "config.json"), encoding="utf-8"))["auto_trash_reasons"] == ["photo on pixiv"], out)
ns["CONFIG"]["youtube_playlist_sleep"]["threshold_count"] = 17
status, data = call("get_settings", "/api/settings")
section = next(s for s in data["schema"] if s["id"] == "downloads")
check("without the downloads module: its section has only what the library does with new files",
      [f["key"] for f in section["fields"]] == ["twitter_stitch.enabled", "image_dedup.enabled"]
      and not [k for k in data["values"] if k.startswith(("youtube_playlist_sleep", "pipeline_wait", "max_displayed"))], section)
status, out = call("put_settings", "/api/settings", "PUT", {"values": {"youtube_playlist_sleep.min_seconds": 3}})
check("... and its settings are refused", status == 400 and "youtube_playlist_sleep.min_seconds" in out["errors"], out)
status, out = call("put_settings", "/api/settings", "PUT", {"values": {"trash_purge_days": 13}})
check("... saving others keeps what was set for it", status == 200
      and json.load(open(os.path.join(tmp, "config.json"), encoding="utf-8"))["youtube_playlist_sleep"]["threshold_count"] == 17, out)
status, data = call("settings_stats", "/api/settings/stats")
check("... and the stats have no queue, but the rest", status == 200 and sorted(data) == [
    "dimensions", "server_time", "volume_1h_bytes", "volume_24h_bytes"], data)
parts = {}
for module in ("downloads", "interp", "music", "upscale", "stereo3d", "review"):
    parts[module] = module_part.load(
        SERVER, module, server_name, base_dir=tmp, app=app, config=ns["CONFIG"], schema=ns["SETTINGS_SCHEMA"],
        defaults=ns["DEFAULT_CONFIG"], readers=ns["SETTINGS_READERS"], checks=ns["SETTINGS_CHECKS"])
status, data = call("get_settings", "/api/settings")
ids = [s["id"] for s in data["schema"]]
#        vr_share is in the repo's server.py only until it is deployed; stereo3d (2D to 3D) is last
check("GET schema sections", status == 200 and [i for i in ids if i != "vr_share"] ==
      ["general", "shares", "downloads", "music", "image_processing", "vision_worker", "interpolation", "character_blacklist",
       "video_trim", "song_covers", "live_upscale", "stereo3d"], ids)
check("Live upscaling's saved cache time is used again, its other defaults are filled in", data["values"]["live_upscale.cache_days"] == 9
      and data["values"]["live_upscale.view_seconds"], {k: v for k, v in data["values"].items() if k.startswith("live_up")})
check("Smooth motion's saved cap is used again, its other defaults are filled in", data["values"]["interpolation.default_mbps"] == 40
      and data["values"]["interpolation.max_output_fps"] == 240, {k: v for k, v in data["values"].items() if k.startswith("interp")})
for values, good in (({"interpolation.default_mbps": 7}, False), ({"interpolation.bitrates_mbps": [5, 10]}, False),
                     ({"interpolation.bitrates_mbps": [7, 40], "interpolation.default_mbps": 7}, True),
                     ({"interpolation.bitrates_mbps": [5, 10, 20, 40, 80, 0], "interpolation.default_mbps": 20}, True)):
    status, out = call("put_settings", "/api/settings", "PUT", {"values": values})
    check("the cap to start with must be one on offer: %s" % json.dumps(values), status == (200 if good else 400) and (
        good or out["errors"] == {"interpolation.default_mbps": "must be one of the caps above"}), out)
fields = [f["key"] for s in data["schema"] if s["id"] == "image_processing" for f in s["fields"]]
check("the rules that trash without review stand where they were, with what was saved", data["values"]["auto_trash_reasons"] == ["photo on pixiv"]
      and fields[fields.index("auto_trash_reasons") - 1:][:3] == ["indexer.prep_workers", "auto_trash_reasons", "dimensions_backfill.enabled"], fields)
#        a setting nobody can reach is a setting that was lost: everything in config.json has a field, but for
#        the GPU setting and the update channel (own sections and routes) and what only a restart can change (Configuration)
def leaves(node, prefix=""):
    for k, v in node.items():
        if isinstance(v, dict) and k != "pipeline_wait_seconds":
            yield from leaves(v, prefix + k + ".")
        else:
            yield prefix + k


in_page = {f["key"] for s in data["schema"] for f in s["fields"]}
lost = [k for k in leaves(json.load(open(os.path.join(tmp, "config.json"), encoding="utf-8")))
        if k not in in_page and not k.startswith(("gpu.", "core_update.")) and k != "ai_data_dir"]
check("every config.json setting has a field", not lost, lost)
lost = [k for k in ns["INDEXER_DEFAULTS"] if "indexer." + k not in in_page]
check("every indexer setting has a field", not lost, lost)
stored_token = "s3cret-worker-token"
status, out = call("put_settings", "/api/settings", "PUT", {"values": {"indexer.token": stored_token}})
check("the worker token is stored", status == 200 and json.load(open(os.path.join(tmp, "indexer_config.json")))["token"] == stored_token)
status, out = call("get_settings", "/api/settings")
check("... and never sent back", out["values"]["indexer.token"] == {"set": True} and stored_token not in json.dumps(out))
for bad in ("ftp://x", "http://u:p@h:1", "gpu-host:8410", "http://h:99999999", "http://h/?a=1"):
    status, out = call("put_settings", "/api/settings", "PUT", {"values": {"indexer.worker": bad}})
    check(f"worker address refused: {bad}", status == 400 and "indexer.worker" in out["errors"], out)
#        "song_covers" is the temporary cover-repair job: it goes out of this list with it
missing = [k for k, v in data["values"].items() if v is None]
check("every setting has a value", not missing, missing)
print("     sample:", {k: data["values"][k] for k in ("indexer.pipeline", "auto_trash_reasons",
                                                   "live_upscale.view_seconds", "dimensions_backfill.enabled")})
before_sites = dict(data["values"]["pipeline_wait_seconds"])

good = {"live_upscale.view_seconds": 7.5, "indexer.pass_budget_s": 900, "auto_trash_reasons": ["no subject"],
        "pipeline_wait_seconds": {"twitter": 9}, "live_upscale.photo_tags": ["realistic", "cosplay"],
        "dimensions_backfill.enabled": True, "shares.default_expiry_days": 30, "live_upscale.max_factor": 6}
status, data = call("put_settings", "/api/settings", "PUT", {"values": good})
check("PUT valid values", status == 200, data if status != 200 else "")
saved = json.load(open(os.path.join(tmp, "config.json")))
indexer = json.load(open(os.path.join(tmp, "indexer_config.json")))
check("config.json written", saved["live_upscale"]["view_seconds"] == 7.5 and saved["auto_trash_reasons"] == ["no subject"]
      and saved["dimensions_backfill"]["enabled"] is True and saved["shares"]["default_expiry_days"] == 30
      and saved["live_upscale"]["max_factor"] == 6)
sites_after = saved["pipeline_wait_seconds"]
check("per-site map merged, other sites kept", sites_after.get("twitter") == 9
      and all(sites_after.get(k) == v for k, v in before_sites.items() if k != "twitter"), sites_after)
check("indexer_config.json written, worker untouched", indexer.get("pass_budget_s") == 900 and indexer.get("worker"),
      {k: indexer.get(k) for k in ("pass_budget_s", "worker", "pipeline")})
check("auto_trash_reasons() follows config", parts["review"].names["auto_trash_reasons"]() == ("no subject",))

load("_gpu_save")
# install.sh writes the folder of the AI index into config.json, also while a server runs that knows nothing of it yet.
conf = os.path.join(tmp, "config.json")
for folder in ("/fast/ai", None):
    there = json.load(open(conf, encoding="utf-8"))
    there.pop("ai_data_dir", None)
    if folder:
        there["ai_data_dir"] = folder
    with open(conf, "w", encoding="utf-8") as fh:
        json.dump(there, fh)
    for way in ("a setting", "the GPU setting"):
        if way == "a setting":
            call("put_settings", "/api/settings", "PUT", {"values": {"live_upscale.view_seconds": 7.5}})
        else:
            resolve(lambda: ns["_gpu_save"](ns["CONFIG"].get("gpu")))
        check("saving %s keeps what install.sh wrote meanwhile (AI index: %s)" % (way, folder or "back in the app folder"),
              json.load(open(conf, encoding="utf-8")).get("ai_data_dir") == folder)

snapshot = open(os.path.join(tmp, "config.json")).read()
bad = {"live_upscale.view_seconds": 0, "indexer.pipeline": ["tags", "tags"], "youtube_playlist_sleep.min_seconds": 500,
       "youtube_playlist_sleep.max_seconds": 100, "bogus": 1, "live_upscale.photo_tags": ["ok_tag", "bad tag<b>"],
       "max_recent_media_items": "lots", "live_upscale.max_factor": 1, "auto_trash_reasons": ["delete everything"],
       "shares.default_expiry_days": -1}
status, data = call("put_settings", "/api/settings", "PUT", {"values": bad})
errors = (data or {}).get("errors", {})
check("PUT invalid values rejected", status == 400, status)
expected = {"live_upscale.view_seconds", "indexer.pipeline", "youtube_playlist_sleep.max_seconds", "bogus",
            "live_upscale.photo_tags", "max_recent_media_items", "live_upscale.max_factor", "auto_trash_reasons",
            "shares.default_expiry_days"}
check("each bad value named", expected <= set(errors), sorted(set(expected) - set(errors)))
for key in sorted(errors):
    print("     %-38s %s" % (key, errors[key]))
check("nothing written on rejection (all or nothing)", open(os.path.join(tmp, "config.json")).read() == snapshot)

status, data = call("settings_users", "/api/settings/users")
check("GET users", status == 200 and [u["username"] for u in data["users"]] == ["alice", "guest1"]
      and data["groups"]["admin"] and data["roots"], (status, data))
status, data = call("settings_user_tokens", "/api/settings/users/guest1/tokens", "POST", {"label": "phone"}, args=("guest1",))
users = json.load(open(os.path.join(tmp, "users.json")))
check("POST token issues one", status == 200 and len(data.get("token", "")) > 30
      and users[1]["api_tokens"][0]["token"] == data.get("token"))
status, data = call("settings_user_token_revoke", "/api/settings/users/guest1/tokens/x", "DELETE",
                    args=("guest1", data.get("id")))
users = json.load(open(os.path.join(tmp, "users.json")))
check("DELETE token revokes it", status == 200 and not users[1]["api_tokens"])
status, _ = call("settings_user_tokens", "/api/settings/users/nobody/tokens", "POST", {"label": "x"}, args=("nobody",))
check("unknown user is 404", status == 404)

ns["MODULES"] = parts["downloads"].host
status, data = call("settings_stats", "/api/settings/stats")
check("GET stats", status == 200 and "pipelines" in data and "volume_24h_bytes" in data and "dimensions" in data
      and "signed_in" in (data.get("youtube_cookies") or {}) and data["task_statuses"] == {}
      # weekly_usage comes from the copy of the live pipeline_usage.json, so only its kind is known here
      and {k: v for k, v in data["pipelines"]["youtube"].items() if k != "weekly_usage"}
      == {"queued": 0, "rate_mbps": 0.0, "session_total_mb": 0.0}
      and isinstance(data["pipelines"]["youtube"].get("weekly_usage"), (int, float)),
      data if status != 200 else sorted(data))

shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if ok else "SOME CHECKS FAILED")
