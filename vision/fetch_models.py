#!/usr/bin/env python3
"""Fetches the vision worker's model files (models.json) into an install folder.

    python3 fetch_models.py --prefix DIR FEATURE ...      e.g. upscale tags
    python3 fetch_models.py --list

install.sh does this; by itself it is for adding one model by hand. Every file has a fixed address, size
and SHA-256. A download goes to <file>.part, is continued after an interruption, and gets its name only when
the hash is right: a file under its real name is complete. A file that is already there is never replaced.
Standard library only.
"""
import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
AGENT = "atrihord-vision-installer"
TRIES = 4


class FetchError(Exception):
    pass


def catalogue(path=None):
    with open(path or os.path.join(HERE, "models.json"), encoding="utf-8") as fh:
        return json.load(fh)


def models_for(features, cat=None):
    return [m for m in (cat or catalogue())["models"] if m["feature"] in features]


def inside(prefix, rel):
    """prefix/rel; a path that would leave the folder is an error."""
    root = os.path.abspath(prefix)
    path = os.path.abspath(os.path.join(root, rel))
    if os.path.commonpath([root, path]) != root or path == root:
        raise FetchError("%s is outside the install folder" % rel)
    return path


def result_files(model):
    """What has to be there for the model to count as installed."""
    return model.get("done") or [f["to"] for f in model["files"]]


def installed(prefix, model):
    return all(os.path.isfile(inside(prefix, r)) for r in result_files(model))


def bytes_to_fetch(prefix, models):
    total = 0
    for m in models:
        if not installed(prefix, m):
            total += sum(f["size"] for f in m["files"] if not os.path.isfile(inside(prefix, f["to"])))
    return total


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _stream(url, part, size, note):
    """One attempt: appends to `part` from where it ends."""
    have = os.path.getsize(part) if os.path.exists(part) else 0
    if have > size:
        os.remove(part)
        have = 0
    if have == size:
        return
    headers = {"User-Agent": AGENT}
    if have:
        headers["Range"] = "bytes=%d-" % have
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
        if have and r.status != 206:
            have = 0                                    # the server starts over, so do we
        shown = time.time()
        with open(part, "ab" if have else "wb") as fh:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                have += len(chunk)
                if have > size:
                    raise FetchError("%s sends more than the expected %d bytes" % (url, size))
                fh.write(chunk)
                if time.time() - shown > 10:
                    shown = time.time()
                    note("    %d of %d MB" % (have >> 20, size >> 20))
    if have < size:
        raise OSError("the connection ended after %d of %d bytes" % (have, size))


def fetch(entry, prefix, note=print, wait=3.0):
    """One file. True when it was downloaded, False when it was there."""
    target = inside(prefix, entry["to"])
    if os.path.isfile(target):
        return False
    os.makedirs(os.path.dirname(target), exist_ok=True)
    part = target + ".part"
    for attempt in range(1, TRIES + 1):
        try:
            _stream(entry["url"], part, entry["size"], note)
            break
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403, 404, 410):
                raise FetchError("%s answers %d: the file is not there any more" % (entry["url"], exc.code)) from exc
            error = exc
        except OSError as exc:                          # URLError and timeouts are OSErrors
            error = exc
        if attempt == TRIES:
            raise FetchError("%s: %s (run it again to go on from here)" % (entry["url"], error))
        time.sleep(wait * attempt)
    got = sha256(part)
    if got != entry["sha256"]:
        os.remove(part)
        raise FetchError("%s is not the expected file (SHA-256 %s..., expected %s...). It was deleted."
                         % (entry["url"], got[:12], entry["sha256"][:12]))
    os.replace(part, target)
    return True


def unzip(archive, target):
    """Into <target>.new first, then renamed: the folder is complete or not there."""
    new = target + ".new"
    os.makedirs(new, exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            name = os.path.basename(info.filename)      # flat, and nothing outside the folder
            if info.is_dir() or not name:
                continue
            with z.open(info) as src, open(os.path.join(new, name), "wb") as dst:
                for chunk in iter(lambda: src.read(1 << 20), b""):
                    dst.write(chunk)
    os.replace(new, target)


def fetch_model(model, prefix, note=print):
    """All files of one model. An "export" (the tagger) is left to the caller: it needs torch."""
    if installed(prefix, model):
        note("  %s: there" % model["name"])
        return False
    note("  %s (%d MB, %s)" % (model["name"], sum(f["size"] for f in model["files"]) // 10**6, model["licence"]))
    for entry in model["files"]:
        fetch(entry, prefix, note)
    if model.get("unzip"):
        archive = inside(prefix, model["unzip"]["file"])
        unzip(archive, inside(prefix, model["unzip"]["to"]))
        os.remove(archive)
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--prefix")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("features", nargs="*")
    args = ap.parse_args()
    cat = catalogue()
    if args.list or not args.features:
        for m in cat["models"]:
            print("%-18s %-34s %5d MB  %s" % (m["feature"], m["name"], sum(f["size"] for f in m["files"]) // 10**6,
                                              m["licence"]))
        return 0
    unknown = set(args.features) - {m["feature"] for m in cat["models"]}
    if unknown or not args.prefix:
        ap.error("unknown feature: %s" % ", ".join(sorted(unknown)) if unknown else "--prefix is needed")
    for m in models_for(args.features, cat):
        fetch_model(m, args.prefix)
        if m.get("export") and not installed(args.prefix, m):
            print("  -> now export it: vision/tagger/export_timm_tagger.py %s %s --check"
                  % (inside(args.prefix, m["export"]["from"]), inside(args.prefix, m["export"]["to"])))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FetchError as exc:
        sys.exit("error: %s" % exc)
