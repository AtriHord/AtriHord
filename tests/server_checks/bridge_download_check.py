"""The AtriBridge download route out of the music module's companion.py on a STAGED server.py's AST: the file name carries this server's https
address (the app reads its update server from it), and never one that is not a plain host name.

  venv/bin/python bridge_download_check.py /tmp/.../server.py     (via writeguard.py in run_all.sh)
"""
import json
import os
import shutil
import sys
import tempfile

from flask import Flask

SERVER = os.path.abspath(sys.argv[1])
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f" - {detail}" if detail and not ok else ""))


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import module_part  # noqa: E402

folder = tempfile.mkdtemp(prefix="bridge_download_check_")
app = Flask("bridge_check")
user = ["someone"]
ns = module_part.Names(SERVER, os.path.dirname(SERVER))
for name, value in {"app": app, "BASE_DIR": folder, "get_authenticated_user": lambda: user[0],
                    "login_redirect_for": lambda url: ("login", 302)}.items():
    ns[name] = value
ns.use_module("music", folder)
ns.load("external_base_url")
companion = ns.file("companion")
companion._bridge_files_dir, companion.BRIDGE_DOWNLOAD_URL = (lambda: folder), ""
with open(os.path.join(folder, "atribridge.exe"), "wb") as fh:
    fh.write(b"MZ test")
with open(os.path.join(folder, "latest.json"), "w", encoding="utf-8") as fh:
    json.dump({"version": "1.2.3"}, fh)


def name_for(host, proto="https"):
    r = app.test_client().get("/app/atribridge.exe", headers={"X-Forwarded-Host": host, "X-Forwarded-Proto": proto})
    return r.status_code, r.headers.get("Content-Disposition", "").rpartition("filename=")[2].strip('"')


for host, proto, want in (("music.example.org", "https", "atribridge-1.2.3@music.example.org.exe"),
                          ("H.example:8443", "https", "atribridge-1.2.3@h.example_8443.exe"),
                          ("music.example.org", "http", "atribridge-1.2.3.exe"),
                          ("bad_host/..", "https", "atribridge-1.2.3.exe")):
    got = name_for(host, proto)
    check(f"download over {proto} from {host}: {want}", got == (200, want), got)
user[0] = None
check("without a login: no file", app.test_client().get("/app/atribridge.exe").status_code == 302)
shutil.rmtree(folder)
print("ALL PASS" if all(RESULTS) else "SOME CHECKS FAILED")
sys.exit(0 if all(RESULTS) else 1)
