"""A real server started on what install_storage.py wrote uses those folders: a copy of the checkout is told two
places (--bulk-dir, --fast-dir), started, and asked. Linux only.

  venv/bin/python storage_server_check.py [server.py]
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

if os.name != "posix":
    print("SKIP needs Linux (WSL will do)")
    sys.exit(0)

REPO = os.path.dirname(os.path.abspath(sys.argv[1])) if len(sys.argv) > 1 else \
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
import install_storage as st  # noqa: E402

FAILED = []


def check(name, ok, detail=""):
    print("%s %s%s" % ("PASS" if ok else "FAIL", name, "" if ok else "   -> %s" % (detail,)))
    if not ok:
        FAILED.append(name)


TMP = tempfile.mkdtemp(prefix="storage_server_check_")
APP, BULK, FAST = (os.path.join(TMP, n) for n in ("app", "bulk", "fast"))
shutil.copytree(REPO, APP, symlinks=True, ignore=shutil.ignore_patterns(
    ".git", "venv", "downloads", "server_modules", "__pycache__", "config.json", "atrihord.env", "ai_data"))

changes, _lines, refused = st.review(APP, st.chosen({"--bulk-dir": BULK, "--fast-dir": FAST}, [], APP), [], st.drives())
check("the two places are accepted", not refused and len(changes) == 4, (refused, changes))
st.apply(APP, changes)

from PIL import Image  # noqa: E402
os.makedirs(os.path.join(BULK, "library", "mine"))
Image.new("RGB", (640, 480), (200, 40, 40)).save(os.path.join(BULK, "library", "mine", "red.jpg"))

with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORT = s.getsockname()[1]
env = {k: v for k, v in os.environ.items() if not k.startswith(("MEDIA_", "PYTHONPATH"))}
env.update(MEDIA_PORT=str(PORT), MEDIA_SINGLE_USER="me")
log = open(os.path.join(TMP, "server.log"), "w")
server = subprocess.Popen([sys.executable, "-u", "server.py"], cwd=APP, env=env, stdout=log, stderr=subprocess.STDOUT)


def get(path):
    with urllib.request.urlopen("http://127.0.0.1:%d%s" % (PORT, path), timeout=20) as answer:
        return answer.read()


try:
    until = time.time() + 60
    while True:
        try:
            get("/api/me")
            break
        except OSError:
            if time.time() > until or server.poll() is not None:
                raise SystemExit("the server did not come up:\n" + open(log.name).read()[-3000:])
            time.sleep(0.3)
    shown = {i["name"]: i["value"] for i in json.loads(get("/api/settings/environment"))["items"]}
    check("Settings > Configuration shows the folders",
          shown.get("MEDIA_LIBRARY_DIR") == os.path.realpath(BULK + "/library") and shown.get("MEDIA_CACHE_DIR") == BULK + "/cache"
          and shown.get("MEDIA_PREVIEW_DIR") == FAST + "/previews" and shown.get("ai_data_dir") == FAST + "/ai_data", shown)
    check("a file in the library's folder is served", get("/downloads/mine/red.jpg")[:2] == b"\xff\xd8")
    check("... and has a thumbnail", len(get("/api/media/thumbnail?path=mine/red.jpg")) > 100)
    check("... which is written under the fast folder", any(f for _r, _d, f in os.walk(FAST + "/previews")), os.listdir(FAST))
    check("the server's download folders are made in the library's folder", len(os.listdir(BULK + "/library")) > 1, os.listdir(BULK + "/library"))
    check("the big rebuildable files go under the cache folder", os.path.isdir(BULK + "/cache/video_trim") and not os.path.exists(os.path.join(APP, "video_trim_cache")),
          os.listdir(BULK + "/cache"))
    check("nothing for them appears in the app folder", not [n for n in ("media_thumb_cache", "media_ugoira_cache", "ai_data") if os.path.exists(os.path.join(APP, n))],
          os.listdir(APP))
    import media_indexer  # noqa: E402
    root = media_indexer.resolve_roots(APP, None)[0][1]
    check("the indexer, which looks in web_files/downloads, finds the same files", os.path.exists(os.path.join(root, "mine", "red.jpg")), root)
    sys.path.insert(0, APP)
    import media_ai  # noqa: E402
    check("... and keeps its database in the chosen folder", media_ai.store_dir(APP) == FAST + "/ai_data", media_ai.store_dir(APP))
finally:
    server.terminate()                              # the server this check started
    server.wait(timeout=30)
    log.close()

os.rename(BULK + "/library", BULK + "/away")
stopped = subprocess.run([sys.executable, "-u", "server.py"], cwd=APP, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
said = stopped.stdout.decode()
check("the library's drive is not there: the server says so and stops, without a traceback",
      stopped.returncode != 0 and "Is its drive mounted?" in said and BULK + "/library" in said and "Traceback" not in said, said[-1500:])

shutil.rmtree(TMP, ignore_errors=True)
print("\n%s" % ("ALL PASS" if not FAILED else "%d FAILED: %s" % (len(FAILED), ", ".join(FAILED))))
sys.exit(1 if FAILED else 0)
