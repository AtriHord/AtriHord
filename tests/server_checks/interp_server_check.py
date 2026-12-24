"""The player's frame-interpolation routes (/api/media/interp/config and
/api/media/interp/stream) of the module modules/interp, loaded the way the server
does (module_part.py) with what it needs out of a STAGED server.py's AST and the vision
worker replaced by a fake: config answers, the output rate (exact screen rates
?o= and the older ?m= multiplier, their ceilings and cache variant names),
upload once per key, the stream relay, and worker errors turned into answers.
Also the two routes of a shared link (/api/public/share/<token>/interp/...):
what a link covers, and that a visitor only ever gets what is cached. And
what the module adds to the server: its settings, what it does when the GPU
setting changes and what it says before it is removed.

  venv/bin/python interp_server_check.py /tmp/.../server.py
"""
import ast
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error

BASE = os.environ.get("ATRIHORD_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER = sys.argv[1]
sys.path.insert(0, BASE)
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import module_part  # noqa: E402

tree = ast.parse(open(SERVER, encoding="utf-8").read())
defs = {}
core = {"__name__": "harness", "__file__": os.path.join(BASE, "server.py")}
for node in tree.body:
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        try:
            exec(compile(ast.Module(body=[node], type_ignores=[]), SERVER, "exec"), core)
        except Exception:
            pass
    elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
        defs[node.name] = node
    elif isinstance(node, ast.Assign):
        for t in node.targets:
            if isinstance(t, ast.Name):
                defs.setdefault(t.id, node)


def resolve(thunk):
    for _ in range(300):
        try:
            return thunk()
        except NameError as exc:
            missing = getattr(exc, "name", None) or str(exc).split("'")[1]
            if missing in core or missing not in defs:
                raise
            load(missing)
    raise RuntimeError("names did not resolve")


def load(name):
    code = compile(ast.Module(body=[defs[name]], type_ignores=[]), SERVER, "exec")
    resolve(lambda: exec(code, core))


RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f" - {detail}" if detail and not ok else ""))


def server_name(name):
    """What server.py exports to the module: its own function, or nothing where a fake is put in below."""
    if name not in core:
        try:
            load(name)
        except Exception:
            core[name] = None
    return core[name]


core["CONFIG"] = {"interpolation": {"max_height": 2160}}      # a block from before a default was added
tmp = tempfile.mkdtemp(prefix="interp_check_")
part = module_part.load(SERVER, "interp", server_name, base_dir=tmp, config=core["CONFIG"])
app = part.app


class Names:
    """The module's names, else the server's; a fake goes to both, for server functions the module calls."""

    def __getitem__(self, name):
        return part.names[name] if name in part.names else core[name]

    def __setitem__(self, name, value):
        core[name] = value
        if name in part.names:
            part.names[name] = value


ns = Names()
check("the module's defaults fill the block of config.json, which wins",
      part.config["interpolation"] == ns["DEFAULTS"] and part.defaults["interpolation"] == ns["DEFAULTS"], part.config)
ns["GPU"] = ns["gpu_control"].Control(lambda: ns["CONFIG"], None, None)      # the default: on; gpu_setting_check.py has the rest
ns["DEFAULT_ROOT_ID"] = "downloads"
user = {"username": "alice", "role": "admin"}
ns["get_authenticated_user"] = lambda: user
ns["root_visible_to"] = lambda u, root: True
ns["vision_worker_address"] = lambda: ("http://worker:8410", "tok")
video = tempfile.NamedTemporaryFile(suffix=".webm", delete=False)
video.write(b"x" * 12345)
video.close()
ns["resolve_media_path"] = lambda root, rel: video.name
ns["classify_media_path"] = lambda p: "video"
FPS = {"value": 60}
ns["probe_media_details"] = lambda p: {"fps": FPS["value"]}


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


calls = []
worker = {"available": True, "cached": False, "stream_error": None}


def fake_urlopen(req, timeout=None):
    url = req.full_url
    calls.append((req.get_method(), url, dict(req.header_items())))
    if worker.get("down"):
        raise urllib.error.URLError("connection refused")
    if "/v1/interp/status" in url:
        body = {"available": worker["available"], "missing": [] if worker["available"] else ["lsfg-vk.dll"]}
        if "key=" in url:
            body["cached"] = worker["cached"]
        return FakeResponse(json.dumps(body).encode())
    if "/v1/interp/source/" in url:
        data = req.data.read()
        worker["uploaded"] = len(data)
        worker["cached"] = True
        return FakeResponse(b'{"bytes": %d}' % len(data))
    if "/v1/interp/stream/" in url:
        if worker["stream_error"]:
            code, body = worker["stream_error"]
            raise urllib.error.HTTPError(url, code, "err", {}, io.BytesIO(json.dumps(body).encode()))
        return FakeResponse(b"\x00\x00\x00\x18ftypmp42" + b"F" * 200000)
    if "/v1/interp/seg/" in url:
        if worker.get("seg_error"):
            code, body = worker["seg_error"]
            if worker.get("seg_error_once"):
                worker["seg_error"] = None
            raise urllib.error.HTTPError(url, code, "err", {}, io.BytesIO(json.dumps(body).encode()))
        r = FakeResponse(b'{"segments": 7}' if ".json" in url else b"\x00\x00\x00\x10moofSEGDATA")
        r.headers = {"Content-Type": "application/json" if ".json" in url else "video/mp4"}
        return r
    raise AssertionError("unexpected url " + url)


ns["urllib"].request.urlopen = fake_urlopen

# ---- config
with app.test_request_context("/api/media/interp/config"):
    r = ns["media_interp_config"]()
    d = r.get_json()
check("config: available with bitrates and default 20", d["available"] and d["default_mbps"] == 20
      and d["bitrates_mbps"] == [5, 10, 20, 40, 80, 0], d)
ns["_interp_worker"].update(at=0.0, status=None)
worker["down"] = True
with app.test_request_context("/api/media/interp/config"):
    d = ns["media_interp_config"]().get_json()
check("config: worker unreachable -> not available, says why", not d["available"] and "cannot be reached" in d["reason"], d)
worker["down"] = False
ns["_interp_worker"].update(at=0.0, status=None)
worker["available"] = False
with app.test_request_context("/api/media/interp/config"):
    d = ns["media_interp_config"]().get_json()
check("config: not installed -> names what is missing", "lsfg-vk.dll" in d["reason"], d)
worker["available"] = True
ns["_interp_worker"].update(at=0.0, status=None)

# ---- stream
ns["get_authenticated_user"] = lambda: None
with app.test_request_context("/api/media/interp/stream?path=a.webm&t=0&m=2&mbps=20"):
    r = ns["media_interp_stream"]()
check("stream: 401 without a login", (r[1] if isinstance(r, tuple) else r.status_code) == 401)
ns["get_authenticated_user"] = lambda: user

calls.clear()
with app.test_request_context("/api/media/interp/stream?root=downloads&path=a.webm&t=12.5&m=6&mbps=20"):
    r = ns["media_interp_stream"]()
    body = b"".join(r.response)
stream_calls = [c for c in calls if "/v1/interp/stream/" in c[1]]
check("stream: uploaded once with the whole file", worker.get("uploaded") == 12345, worker)
check("stream: 60 fps x6 capped to x4 by max_output_fps 240", stream_calls and "mult=4" in stream_calls[0][1], stream_calls)
check("stream: start and cap passed on", stream_calls and "start=12.500" in stream_calls[0][1] and "mbps=20" in stream_calls[0][1])
check("stream: token sent to the worker", stream_calls and stream_calls[0][2].get("Authorization") == "Bearer tok")
check("stream: body relayed as video/mp4", r.mimetype == "video/mp4" and len(body) == 200012 and body[4:8] == b"ftyp", (r.mimetype, len(body), body[:12]))
check("stream: X-Interp-Fps header (60 x4)", r.headers.get("X-Interp-Fps") == "240", dict(r.headers))

# ---- exact output rates (?o=): the screen's rate, whatever the ratio
def stream_rate(qs, fps=60):
    FPS["value"] = fps
    calls.clear()
    with app.test_request_context("/api/media/interp/stream?path=a.webm&t=0&mbps=20&" + qs):
        r = ns["media_interp_stream"]()
        if not isinstance(r, tuple):
            b"".join(r.response)
    FPS["value"] = 60
    sc = [c[1] for c in calls if "/v1/interp/stream/" in c[1]]
    return r, (sc[0] if sc else "")

r, url = stream_rate("o=144")
check("stream o=144 on 60 fps: fps=144 to the worker, no mult", "&fps=144&" in url and "mult=" not in url, url)
check("stream o=144: X-Interp-Fps 144", r.headers.get("X-Interp-Fps") == "144", dict(r.headers))
r, url = stream_rate("o=120", fps=25)
check("stream o=120 on 25 fps: fps=120 (x4.8)", "&fps=120&" in url, url)
r, url = stream_rate("o=100", fps=25)
check("stream o=100 on 25 fps: a whole 4x goes as mult=4", "&mult=4&" in url, url)
# probe_media_details rounds to 2 decimals: 24000/1001 is 23.98, 30000/1001 29.97.
r, url = stream_rate("o=119.88", fps=23.98)
check("stream o=119.88 on 23.98 fps: decimals kept", "&fps=119.88&" in url, url)
r, url = stream_rate("o=59.94", fps=29.97)
check("stream o=59.94 on 29.97 fps: a whole 2x goes as mult=2", "&mult=2&" in url, url)
r, url = stream_rate("o=abc")
check("stream o=abc -> 400", isinstance(r, tuple) and r[1] == 400, r)
r, url = stream_rate("o=nan")
check("stream o=nan -> 400", isinstance(r, tuple) and r[1] == 400, r)
r, url = stream_rate("o=60", fps=59.94)
check("stream o=60 on 59.94 fps -> 400 (x1.001 is not worth it)", isinstance(r, tuple) and r[1] == 400
      and "highest frame rate" in r[0].get_json()["error"], r)

calls.clear()
with app.test_request_context("/api/media/interp/stream?path=a.webm&t=0&m=2&mbps=0"):
    r = ns["media_interp_stream"]()
    b"".join(r.response)
check("stream: second request does not upload again", not any("/v1/interp/source/" in c[1] for c in calls), calls)
check("stream: Max = mbps 0", any("mbps=0" in c[1] for c in calls if "/v1/interp/stream/" in c[1]))

calls.clear()
with app.test_request_context("/api/media/interp/stream?path=a.webm&t=3&m=2&mbps=20&loop=1"):
    r = ns["media_interp_stream"]()
    b"".join(r.response)
check("stream: loop=1 passed to the worker", any("loop=1" in c[1] for c in calls if "/v1/interp/stream/" in c[1]), calls)
calls.clear()
with app.test_request_context("/api/media/interp/stream?path=a.webm&t=3&m=2&mbps=20"):
    r = ns["media_interp_stream"]()
    b"".join(r.response)
check("stream: no loop param -> loop=0", any("loop=0" in c[1] for c in calls if "/v1/interp/stream/" in c[1]), calls)

FPS["value"] = 144
with app.test_request_context("/api/media/interp/stream?path=a.webm&t=0&m=2&mbps=20"):
    r = ns["media_interp_stream"]()
check("stream: 144 fps video -> 400 (240 cap leaves no 2x)", isinstance(r, tuple) and r[1] == 400, r)
FPS["value"] = 60

worker["stream_error"] = (503, {"error": "the GPU is busy with another interpolated stream", "busy": True})
with app.test_request_context("/api/media/interp/stream?path=a.webm&t=0&m=2&mbps=20"):
    r = ns["media_interp_stream"]()
check("stream: worker busy -> 503 with busy flag", isinstance(r, tuple) and r[1] == 503 and r[0].get_json()["busy"], r)
worker["stream_error"] = (500, {"error": "boom"})
with app.test_request_context("/api/media/interp/stream?path=a.webm&t=0&m=2&mbps=20"):
    r = ns["media_interp_stream"]()
check("stream: worker error -> 502 with its message", isinstance(r, tuple) and r[1] == 502
      and "boom" in r[0].get_json()["error"], r)
worker["stream_error"] = None

# ---- segment cache route
worker.update(cached=False, uploaded=None)
calls.clear()
with app.test_request_context("/api/media/interp/seg?path=a.webm&m=6&mbps=20&name=meta.json&from=3"):
    r = ns["media_interp_segment"]()
seg_calls = [c for c in calls if "/v1/interp/seg/" in c[1]]
check("seg: meta.json uploads the source first", worker.get("uploaded") == 12345, worker)
check("seg: variant m4 (60 fps x6 capped by 240), h2160, r20", seg_calls
      and "/m4_h2160_r20/meta.json" in seg_calls[0][1], seg_calls)
check("seg: meta.json passes ?from=", seg_calls and seg_calls[0][1].endswith("?from=3"), seg_calls)
check("seg: meta.json not cached by the browser", r.headers.get("Cache-Control") == "no-store")
calls.clear()
with app.test_request_context("/api/media/interp/seg?path=a.webm&m=2&mbps=0&name=seg_00042.m4s"):
    r = ns["media_interp_segment"]()
check("seg: segment relayed as video/mp4, cacheable",
      r.mimetype == "video/mp4" and b"moof" in r.get_data() and "max-age" in r.headers.get("Cache-Control", ""))
check("seg: Max cap is r0, no from= on segments",
      any(c[1].endswith("/m2_h2160_r0/seg_00042.m4s") for c in calls), calls)
check("seg: a segment request does not re-check the upload",
      not any("/v1/interp/status" in c[1] or "/source/" in c[1] for c in calls), calls)

def seg_variant(qs, fps=60):
    FPS["value"] = fps
    ns["_interp_fps_cache"].clear()
    calls.clear()
    with app.test_request_context("/api/media/interp/seg?path=a.webm&mbps=20&name=seg_00003.m4s&" + qs):
        r = ns["media_interp_segment"]()
    FPS["value"] = 60
    ns["_interp_fps_cache"].clear()
    sc = [c[1] for c in calls if "/v1/interp/seg/" in c[1]]
    return r, (sc[0].split("/")[-2] if sc else None)

for qs, fps, want, why in (
        ("o=120", 60, "m2_h2160_r20", "a whole 2x keeps the old cache name"),
        ("o=144", 60, "f144_h2160_r20", "x2.4"),
        ("o=120", 25, "f120_h2160_r20", "x4.8"),
        ("o=100", 25, "m4_h2160_r20", "a whole 4x keeps the old cache name"),
        ("o=300", 60, "m4_h2160_r20", "capped by max_output_fps 240 = 4x"),
        ("o=100", 23.98, "f100_h2160_r20", "x4.17"),
        ("o=120", 23.98, "f120_h2160_r20", "x5.004, not a whole 5x"),
        ("o=82.5", 25, "f82.5_h2160_r20", "a half-rate screen rate"),
        ("o=240", 10, "f160_h2160_r20", "capped at 16x the video"),
        ("o=120", 10, "f120_h2160_r20", "x12, not a whole 2-8"),
        ("m=3", 25, "m3_h2160_r20", "an old player's ?m= still works")):
    r, v = seg_variant(qs, fps)
    check(f"seg {qs} on {fps} fps -> {want} ({why})", v == want, (v, r))
for qs, fps in (("o=144", 144), ("o=60", 59.94), ("o=5", 4), ("o=x", 60)):
    r, v = seg_variant(qs, fps)
    check(f"seg {qs} on {fps} fps -> 400", isinstance(r, tuple) and r[1] == 400 and v is None, (v, r))

worker.update(seg_error=(404, {"error": "source not uploaded", "upload": True}), seg_error_once=True,
              cached=False, uploaded=None)
with app.test_request_context("/api/media/interp/seg?path=a.webm&m=2&mbps=20&name=seg_00001.m4s"):
    r = ns["media_interp_segment"]()
check("seg: worker evicted the source -> uploaded again and served",
      worker.get("uploaded") == 12345 and r.mimetype == "video/mp4", (worker, r))
worker.update(seg_error=(503, {"error": "still being made", "pending": True}), seg_error_once=False)
with app.test_request_context("/api/media/interp/seg?path=a.webm&m=2&mbps=20&name=seg_00002.m4s"):
    r = ns["media_interp_segment"]()
check("seg: still being made -> 503 pending with Retry-After",
      isinstance(r, tuple) and r[1] == 503 and r[0].get_json()["pending"] and r[2].get("Retry-After") == "1", r)
worker.update(seg_error=None)
with app.test_request_context("/api/media/interp/seg?path=a.webm&m=2&mbps=20&name=../../etc/passwd"):
    r = ns["media_interp_segment"]()
check("seg: file names other than the cache's refused", isinstance(r, tuple) and r[1] == 400, r)
ns["get_authenticated_user"] = lambda: None
with app.test_request_context("/api/media/interp/seg?path=a.webm&m=2&mbps=20&name=init.mp4"):
    r = ns["media_interp_segment"]()
check("seg: 401 without a login", (r[1] if isinstance(r, tuple) else r.status_code) == 401)
ns["get_authenticated_user"] = lambda: user

ns["interp_settings"] = lambda: {**ns["DEFAULTS"], "enabled": False}
with app.test_request_context("/api/media/interp/stream?path=a.webm&t=0&m=2&mbps=20"):
    r = ns["media_interp_stream"]()
check("stream: disabled on the server -> 403", isinstance(r, tuple) and r[1] == 403, r)

# ---- "Download smooth motion": a rendition cached in full comes from the cache alone
ns["interp_settings"] = lambda: dict(ns["DEFAULTS"])
ns["classify_media_path"] = lambda p: "video"
probe = {"fps": 30.0, "audio_codec": "aac"}
ns["probe_media_details"] = lambda p: dict(probe)
cache = {"variant": "m4_h2160_r20", "segments": 3, "complete": True, "gone": None}
asked = []


def cache_urlopen(req, timeout=None):
    url = req.full_url
    asked.append(url)
    if "/v1/interp/variants/" in url:
        return FakeResponse(json.dumps([{k: cache[k] for k in ("variant", "segments", "complete")}]).encode())
    if "/v1/interp/cached/" in url:
        name = url.rsplit("/", 1)[1]
        if name == cache["gone"]:
            raise urllib.error.HTTPError(url, 404, "err", {}, io.BytesIO(b'{"error": "not cached"}'))
        r = FakeResponse({"end.json": b'{"last_segment": 2}', "meta.json": b'{"audio_codec": "mp4a.40.2"}'}
                         .get(name, name.encode() + b"|"))
        r.headers = {}
        return r
    raise AssertionError("a download must not reach " + url)


ns["urllib"].request.urlopen = cache_urlopen


def interp_get(route, qs="o=120&mbps=20"):
    with app.test_request_context(f"/api/media/interp/x?path=My%20clip.webm&{qs}&download=1"):
        r = ns[route]()
        if isinstance(r, tuple):
            return r[1], r[0], None
        return r.status_code, r, (None if r.is_json else b"".join(r.response))


status, r, _ = interp_get("media_interp_complete")
d = r.get_json()
check("complete: every segment there -> offered, with the file name",
      status == 200 and d["complete"] and d["name"] == "My clip.smooth-120fps.mp4", d)
cache["segments"] = 2
check("complete: end.json but a gap -> not offered",
      interp_get("media_interp_complete")[1].get_json()["complete"] is False)
made = []
real_open, real_stream = ns["interp_open_rendition"], ns["interp_segment_stream"]
ns["interp_open_rendition"] = lambda key, variant, path: made.append(variant) or (3, b"made-init|")
ns["interp_segment_stream"] = lambda *a, **kw: iter([b"made-segments|"])
status, r, body = interp_get("media_interp_download")
check("download: with a gap -> the missing parts are generated",
      status == 200 and made == ["m4_h2160_r20"] and body == b"made-init|made-segments|", (status, made, body))
ns["interp_open_rendition"], ns["interp_segment_stream"] = real_open, real_stream
cache.update(segments=3, complete=False)
check("complete: no run has reached the end -> not offered",
      interp_get("media_interp_complete")[1].get_json()["complete"] is False)
cache["complete"] = True
check("complete: another bandwidth cap is another rendition",
      interp_get("media_interp_complete", "o=120&mbps=40")[1].get_json()["complete"] is False)
status, r, body = interp_get("media_interp_download")
check("download: init.mp4 then every segment in order",
      body == b"init.mp4|seg_00000.m4s|seg_00001.m4s|seg_00002.m4s|", body)
check("download: an attachment with that name",
      r.headers["Content-Disposition"].startswith("attachment") and "smooth-120fps" in
      r.headers["Content-Disposition"], r.headers.get("Content-Disposition"))
cache["gone"] = "seg_00001.m4s"
try:
    interp_get("media_interp_download")
    broke = False
except OSError:
    broke = True
check("download: a segment gone midway breaks the response, no short file", broke)
cache["gone"] = None
ns["root_visible_to"] = lambda u, root: False
check("download: a hidden root -> 403", interp_get("media_interp_download")[0] == 403
      and interp_get("media_interp_complete")[0] == 403)
ns["root_visible_to"] = lambda u, root: True
ns["get_authenticated_user"] = lambda: None
check("download: 401 without a login", interp_get("media_interp_download")[0] == 401)
ns["get_authenticated_user"] = lambda: user

# ---- shared links (/api/public/share/<token>/interp/...): nobody is signed in, and a visitor gets only what is
# cached already. Which paths a link covers is decided by the server's own code; the share itself is made up.
for n in ("share_hidden_name", "share_root_of", "path_allowed_by_share"):
    load(n)
check("the server's own path rule is what the module asks", ns["_share_cached_source"] is core["_share_cached_source"]
      and core["_share_cached_source"].__code__.co_filename == SERVER)
ns["get_authenticated_user"] = lambda: None
ns["find_share"] = {"tok": {"kind": "folder", "path": "shared", "root": "clips"}}.get
ns["resolve_media_path"] = lambda root, rel: video.name if rel.endswith(".webm") else None
share_asked = []
share_worker = {"error": None}


def share_urlopen(req, timeout=None):
    share_asked.append((req.get_method(), req.full_url, dict(req.header_items())))
    if share_worker["error"]:
        raise share_worker["error"]
    r = FakeResponse(b"CACHED")
    r.headers = {"Content-Type": "application/json; charset=utf-8" if ".json" in req.full_url else "video/mp4"}
    return r


ns["urllib"].request.urlopen = share_urlopen


def share_get(route, token="tok", **args):
    """(status, response, what the worker was asked) of one share route."""
    share_asked.clear()
    with app.test_request_context(f"/api/public/share/{token}/interp/x", query_string=args):
        r = ns[route](token)
    return (r[1], r[0], list(share_asked)) if isinstance(r, tuple) else (r.status_code, r, list(share_asked))


def share_seg(token="tok", **args):
    return share_get("public_share_interp_segment", token,
                     **{"path": "shared/a.webm", "o": "120", "mbps": "20", "name": "seg_00003.m4s", **args})


status, r, sent = share_get("public_share_interp_config")
check("share config: the caps and the ceiling, marked cache_only, without a login or the worker",
      status == 200 and not sent and r.get_json() == {
          "enabled": True, "available": True, "cache_only": True, "bitrates_mbps": [5, 10, 20, 40, 80, 0],
          "default_mbps": 20, "max_output_fps": 240}, (status, r.get_json(), sent))
check("share config: unknown link -> 404", share_get("public_share_interp_config", "nope")[0] == 404)

status, r, sent = share_seg()
check("share seg: a cached segment, as video/mp4, kept by nobody", status == 200 and r.get_data() == b"CACHED"
      and r.mimetype == "video/mp4" and r.headers.get("Cache-Control") == "private, no-store", (status, dict(r.headers)))
check("share seg: one GET with the token, to the cache only (nothing uploaded, nothing made)",
      len(sent) == 1 and sent[0][0] == "GET" and "/v1/interp/cached/" in sent[0][1]
      and sent[0][2].get("Authorization") == "Bearer tok", sent)
shared_url = sent[0][1] if sent else ""
check("share seg: 30 fps at o=120, cap 20 -> m4_h2160_r20", shared_url.endswith("/m4_h2160_r20/seg_00003.m4s"), shared_url)
ns["get_authenticated_user"] = lambda: user
ns["_interp_fps_cache"].clear()       # it still holds a frame rate from the checks above
share_asked.clear()
with app.test_request_context("/api/media/interp/seg?root=clips&path=shared/a.webm&o=120&mbps=20&name=seg_00003.m4s"):
    ns["media_interp_segment"]()
ns["get_authenticated_user"] = lambda: None
check("share seg: the same key and variant as the library's player, so its cache is found",
      shared_url and [c[1].replace("/seg/", "/cached/") for c in share_asked] == [shared_url], (share_asked, shared_url))
status, r, sent = share_seg(name="meta.json", mbps="0", o="100")
check("share seg: meta.json as JSON; no cap is r0, x3.33 is f100", status == 200 and r.mimetype == "application/json"
      and sent[0][1].endswith("/f100_h2160_r0/meta.json"), (status, sent))

for why, want, token, args in (
        ("unknown link", 404, "nope", {}),
        ("a file outside the shared folder", 403, "tok", {"path": "private/a.webm"}),
        ("a folder whose name only starts the same", 403, "tok", {"path": "shared2/a.webm"}),
        ("out of the folder with ..", 403, "tok", {"path": "shared/../private/a.webm"}),
        ("the same path in another library", 403, "tok", {"root": "downloads"}),
        ("no path", 403, "tok", {"path": ""}),
        ("a file that is gone", 404, "tok", {"path": "shared/gone.mp4"}),
        ("a file name the cache does not have", 400, "tok", {"name": "../../etc/passwd"}),
        ("no file name", 400, "tok", {"name": ""}),
        ("mbps=nan", 400, "tok", {"mbps": "nan"}), ("mbps=-1", 400, "tok", {"mbps": "-1"}),
        ("mbps=1001", 400, "tok", {"mbps": "1001"}), ("mbps=x", 400, "tok", {"mbps": "x"}),
        ("o=x", 400, "tok", {"o": "x"}), ("o=30 on 30 fps", 400, "tok", {"o": "30"})):
    status, r, sent = share_seg(token, **args)
    check(f"share seg: {why} -> {want}, the worker is not asked", status == want and not sent and r.is_json, (status, sent))
ns["classify_media_path"] = lambda p: "image"
status, r, sent = share_seg()
check("share seg: not a video -> 400, the worker is not asked", status == 400 and not sent, (status, sent))
ns["classify_media_path"] = lambda p: "video"

for code in (404, 503):
    share_worker["error"] = urllib.error.HTTPError("http://worker", code, "err", {}, io.BytesIO(b'{"error": "x", "upload": true}'))
    status, r, sent = share_seg()
    check(f"share seg: the worker says {code} -> {code}, asked once, nothing uploaded", status == code and len(sent) == 1
          and r.get_json() == {"error": "Cached rendition unavailable"}, (status, sent))
share_worker["error"] = urllib.error.URLError("connection refused")
status, r, sent = share_seg()
check("share seg: worker away -> 502, and its address is not told", status == 502
      and r.get_json() == {"error": "Cached rendition unavailable"}, (status, r.get_json()))

# ---- what the server gets of the module
rules = {str(r) for r in app.url_map.iter_rules()}
check("the seven routes are on the server's app, at their old addresses", rules >= {
    "/api/media/interp/" + n for n in ("config", "stream", "seg", "complete", "download")} | {
    "/api/public/share/<token>/interp/" + n for n in ("config", "seg")}, rules)
ns["get_authenticated_user"] = lambda: None
check("... and ask for a login there", app.test_client().get("/api/media/interp/stream?path=a.webm&m=2").status_code == 401)
check("its settings section goes behind the vision worker's", [s["id"] for s in part.schema] == ["interpolation"]
      and part.host.exports is not None and {f["key"].split(".")[1] for f in part.schema[0]["fields"]} == set(ns["DEFAULTS"]), part.schema)
ns["_interp_worker"].update(at=1e12, status={"available": True})
part.host.emit("gpu.changed")
check("a changed GPU setting: the worker is asked afresh", ns["_interp_worker"] == {"at": 0.0, "status": None}, ns["_interp_worker"])
queue = os.path.join(tmp, "interp_redo.json")
leaves = part.host.get("interp.leaves")
check("nothing waits: removing it only says what the vision worker keeps", "vision worker" in leaves() and queue not in leaves(), leaves())
cut_calls = []
ns["_interp_redo_variants"] = lambda key: cut_calls.append(key) or [{"variant": "m4_h2160_r20", "segments": 3, "complete": True}]
redo = part.host.get("interp.redo_after_cut")
ns["interp_settings"] = lambda: {**ns["DEFAULTS"], "enabled": False}
check("a cut while Smooth motion is off: nothing is asked, nothing queued",
      redo("downloads", "a.webm", {"size": 5, "mtime": 7.9}) is False and not cut_calls and not os.path.exists(queue))
ns["interp_settings"] = lambda: dict(ns["DEFAULTS"])
check("a cut: the version before is looked up and a job kept next to server.py",
      redo("downloads", "a.webm", {"size": 5, "mtime": 7.9}) is True and os.path.isfile(queue)
      and cut_calls == [ns["interp_key_for"]("downloads", "a.webm", 5, 7)], cut_calls)
check("... which the cutter's status shows, and the removal names", part.host.get("interp.redo_status")()["queued"] == 1
      and queue in leaves() and "1 waiting" in leaves(), (part.host.get("interp.redo_status")(), leaves()))
check("no thread of the module runs before the server starts it",
      "interp-redo" not in [t.name for t in threading.enumerate()])

os.unlink(video.name)
shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if all(RESULTS) else f"{RESULTS.count(False)} FAILED")
