"""The movie and series library behind watch.example.org (owner, 2026-11-29:
a movies- and series-focused sub-site, between the AtriHord main page and
Jellyfin).

Pure library code, no Flask: server.py says which folders are the watch
library (WatchConfig), walks them with scan() and serves what build() makes.

THE CATALOGUE (the contract other parts build on - artwork/metadata and the
track menus key on it):

  items   one per playable file: id, root, path, kind ("movie" | "episode" |
          "extra"), show_id, season, episode (and episode_end for a double
          episode), title, size, mtime, added, plus nfo fields when a .nfo
          says them. An "extra" (trailer, interview, behind the scenes) hangs
          off a show (show_id) or a movie (movie_id).
  shows   id, title, year, root, folder, seasons [{season, title, items}],
          extras, movies (the movies inside the show folder, e.g. "Violet
          Evergarden/The Movie"), added (newest episode), art slots.
  movies  the item ids of every movie, newest first; the item carries
          collection (the folder it is grouped in, e.g. "Indie") and show_id
          when it lives inside a show folder.

ART / METADATA SLOTS (filled by the metadata worker; this module only fills
what lies next to the media already): every show and movie has "art" {poster,
backdrop, logo, thumb} as {root, path} or None, "rating" None, "cast" [],
"genres" [], "plot" None, "external" {} (tmdb/imdb ids).

IDS are stable across rescans: "e" / "m" / "x" + 12 hex of sha1(root \0 path)
for an item, "s" + 12 hex of sha1(root \0 show folder) for a show. A merge
keeps the target's id; a renamed file is a new item (the tracks module keys
on the path too, so both sides agree).

DETECTION, per configured folder (hint "series", "movies" or "auto"):
  1. Folders named like extras (trailers, interviews, behind the scenes,
     extras, featurettes, deleted scenes, ...) hold extras of what is above.
  2. Season folders: "Season 2", "S02", "Staffel 2", "Specials" (= 0).
  3. Episode numbers from the file name: S01E02 / S1E2 / S01E02-E03, 1x02,
     "Episode 2" / "Ep 02" / "E02", and anime-style "Show - 02 [1080p]".
  4. A show is a first-level folder of a "series" folder, or (auto) any
     folder that holds season folders or at least two numbered episodes.
     A file in a show folder that is no episode (no number, not in a season
     folder) is a movie of that show. Anime-style files lying loose in a
     folder are grouped into a show by the name before the number.
  5. Everything else is a movie. A folder holding exactly one main video is
     that movie's own folder (its name is the title); otherwise the folder is
     the movie's collection.
  6. .nfo files (Kodi/Jellyfin: tvshow.nfo, <episode>.nfo, <movie>.nfo,
     movie.nfo) override title, year, season, episode and plot.
  7. Overrides (Overrides, set in the UI) are applied last and win.

OVERRIDES, keyed by "root:path" of a folder or file; a folder's applies to
everything below it, the deepest one wins per field:
  kind         "movie" | "series" | "ignore" | "auto" - "series" on a folder
               makes it a show of its own (also: split a show), "movie" makes
               every video below a movie, "ignore" drops it.
  show         a show id: the file or folder belongs to that show (merge).
  title        the title of the show (on its folder) or the item (on a file).
  season, episode   fix the numbers (files; season also on folders).
A rescan reads the same overrides, so they survive it.
"""
import hashlib
import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET

VIDEO_EXTS = {".mkv", ".mp4", ".m4v", ".webm", ".avi", ".mov", ".wmv", ".ts", ".m2ts", ".mpg", ".mpeg", ".ogv"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
HINTS = ("auto", "series", "movies")
OVERRIDE_KINDS = ("auto", "series", "movie", "ignore")

# Jellyfin's extras folder names (and a few common spellings).
EXTRA_DIRS = {
    "extras": "extra", "extra": "extra", "trailers": "trailer", "trailer": "trailer",
    "interviews": "interview", "interview": "interview", "behind the scenes": "behind the scenes",
    "featurettes": "featurette", "featurette": "featurette", "deleted scenes": "deleted scene",
    "scenes": "scene", "shorts": "short", "samples": "sample", "sample": "sample",
    "bonus": "extra", "other": "extra", "clips": "clip", "making of": "behind the scenes",
}
EXTRA_SUFFIX_RE = re.compile(r"-(trailer|sample|featurette|interview|behindthescenes|deleted|scene|short|other)$", re.I)

SEASON_DIR_RE = re.compile(r"^(?:season|staffel|series|saison|temporada|s)[\s._-]*(\d{1,3})(?:\b.*)?$", re.I)
SPECIALS_DIR_RE = re.compile(r"^(?:specials?|season[\s._-]*0+|extras?\s*episodes?)$", re.I)
SXXEYY_RE = re.compile(r"(?<![a-z0-9])s(\d{1,3})[\s._-]*e(\d{1,4})(?:[\s._-]*(?:-|e)[\s._-]*e?(\d{1,4}))?(?![0-9])", re.I)
NXNN_RE = re.compile(r"(?<![a-z0-9])(\d{1,2})x(\d{2,3})(?![0-9])", re.I)
EPISODE_WORD_RE = re.compile(r"(?<![a-z0-9])(?:(?:episode|folge|ep)[\s._-]*|e)(\d{1,4})(?![0-9])", re.I)
ANIME_RE = re.compile(r"^(?:\[[^\]]*\]\s*)?(?P<show>.+?)\s+-\s+(?P<ep>\d{1,4})(?:v\d)?(?=\s|\[|\(|$)")
YEAR_RE = re.compile(r"[\(\[.\s](19\d\d|20\d\d)[\)\].\s]?")
VIDEO_ID_RE = re.compile(r"\s*\[[A-Za-z0-9_-]{11}\]")
NOISE_RE = re.compile(r"[\[(][^\])]*(?:\d{3,4}p|x26[45]|hevc|bluray|web-?dl|webrip|remux|aac|flac|dts|10bit|"
                      r"hdr|uhd|4k|dual|multi|sub|dub)[^\])]*[\])]", re.I)
# Pipeline tails AtriHord itself adds to a file name (upscales, interpolation, re-encodes).
TOOL_TAIL_RE = re.compile(r"(?:_(?:W2xEX|RealESRGAN|ESRGAN|VFI|RIFE|upscaled?|interp|webm|mp4|mkv|\dx|x\d|\d+fps))+$", re.I)


def _h(*parts):
    return hashlib.sha1("\0".join(parts).encode("utf-8", "surrogatepass")).hexdigest()[:12]


def item_id(kind, root, path):
    return {"movie": "m", "episode": "e"}.get(kind, "x") + _h(root, path)


def show_id(root, folder):
    return "s" + _h(root, folder)


def key_of(root, path):
    return f"{root}:{path}"


def clean_title(name):
    """A readable title from a file or folder name."""
    t = os.path.splitext(name)[0] if os.path.splitext(name)[1].lower() in VIDEO_EXTS else name
    t = VIDEO_ID_RE.sub("", t)
    t = TOOL_TAIL_RE.sub("", t)
    t = VIDEO_ID_RE.sub("", t)
    t = NOISE_RE.sub("", t)
    t = re.sub(r"^\[[^\]]*\]\s*", "", t)          # [Group] prefix
    if " " not in t and t.count(".") >= 2:
        t = t.replace(".", " ")
    t = t.replace("_", " ")
    t = re.sub(r"\s*[｜|]\s*CINEMATIC.*$", "", t, flags=re.I)
    t = re.sub(r"\s{2,}", " ", t).strip(" -.")
    return t or name


def split_year(title):
    """("Gate", 2015) from "Gate (2015)"; the year only when it is a tail."""
    m = re.search(r"[\s(\[]*(19\d\d|20\d\d)[)\]]*\s*$", title)
    if m and m.start() > 0:
        return title[:m.start()].strip(" -.("), int(m.group(1))
    return title, None


def season_of_dir(name):
    if SPECIALS_DIR_RE.match(name.strip()):
        return 0
    m = SEASON_DIR_RE.match(name.strip())
    return int(m.group(1)) if m else None


def extra_of_dir(name):
    return EXTRA_DIRS.get(name.strip().lower())


def parse_episode(name):
    """{"season", "episode", "episode_end", "show", "title"} from a file name,
    or None when it carries no episode number. "show" is the text before the
    number (anime style), "title" what follows it."""
    stem = os.path.splitext(name)[0]
    stem_c = VIDEO_ID_RE.sub("", stem)
    m = SXXEYY_RE.search(stem_c)
    if m:
        end = int(m.group(3)) if m.group(3) else None
        return {"season": int(m.group(1)), "episode": int(m.group(2)),
                "episode_end": end if end and end > int(m.group(2)) else None,
                "show": clean_title(stem_c[:m.start()]) or None, "title": _ep_title(stem_c[m.end():])}
    m = NXNN_RE.search(stem_c)
    if m:
        return {"season": int(m.group(1)), "episode": int(m.group(2)), "episode_end": None,
                "show": clean_title(stem_c[:m.start()]) or None, "title": _ep_title(stem_c[m.end():])}
    m = ANIME_RE.match(stem_c)
    if m:
        return {"season": None, "episode": int(m.group("ep")), "episode_end": None,
                "show": clean_title(m.group("show")) or None, "title": _ep_title(stem_c[m.end():])}
    m = EPISODE_WORD_RE.search(stem_c)
    if m:
        return {"season": None, "episode": int(m.group(1)), "episode_end": None,
                "show": clean_title(stem_c[:m.start()]) or None, "title": _ep_title(stem_c[m.end():])}
    return None


def _ep_title(rest):
    t = clean_title(rest.strip(" -._")) if rest.strip(" -._") else ""
    return t if t and not re.fullmatch(r"[\W\d_]*", t) else None


# ---------------------------------------------------------------- .nfo ------

def read_nfo(path):
    """The fields of a Kodi/Jellyfin .nfo that matter here, or {}."""
    try:
        with open(path, "rb") as f:
            raw = f.read(512 * 1024)
        root = ET.fromstring(raw.decode("utf-8", "replace").strip().split("\n<!--")[0]
                             if raw.lstrip().startswith(b"<") else "<x/>")
    except Exception:
        return {}
    out = {"nfo_type": root.tag}

    def text(tag):
        el = root.find(tag)
        return el.text.strip() if el is not None and el.text and el.text.strip() else None

    for tag in ("title", "originaltitle", "sorttitle", "plot", "tagline", "premiered", "aired", "studio", "mpaa"):
        v = text(tag)
        if v:
            out[tag] = v
    for tag, conv in (("year", int), ("season", int), ("episode", int), ("rating", float), ("runtime", int)):
        v = text(tag)
        if v:
            try:
                out[tag] = conv(v)
            except ValueError:
                pass
    genres = [g.text.strip() for g in root.findall("genre") if g.text and g.text.strip()]
    if genres:
        out["genres"] = genres
    ids = {}
    for uid in root.findall("uniqueid"):
        if uid.text and uid.get("type"):
            ids[uid.get("type").lower()] = uid.text.strip()
    for tag in ("imdbid", "tmdbid", "tvdbid"):
        v = text(tag)
        if v:
            ids[tag[:-2]] = v
    if ids:
        out["external"] = ids
    cast = []
    for a in root.findall("actor")[:40]:
        name = (a.findtext("name") or "").strip()
        if name:
            cast.append({"name": name, "role": (a.findtext("role") or "").strip() or None})
    if cast:
        out["cast"] = cast
    return out


# ---------------------------------------------------------------- scan ------

def scan(root_id, root_path, folder):
    """Every file under one configured folder: {"videos": [(rel, size, mtime)],
    "files": set(rel of every other file)} - rel relative to the ROOT. Hidden
    (dot) entries and the AtriHord trash are skipped."""
    base = os.path.join(root_path, folder) if folder else root_path
    videos, files = [], set()
    if not os.path.isdir(base):
        return {"videos": videos, "files": files}
    stack = [base]
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            if e.name.startswith(".") or e.name in ("@eaDir", "#recycle", "lost+found"):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                    continue
                if not e.is_file():
                    continue
                rel = os.path.relpath(e.path, root_path).replace(os.sep, "/")
                if os.path.splitext(e.name)[1].lower() in VIDEO_EXTS:
                    st = e.stat()
                    videos.append((rel, st.st_size, int(st.st_mtime)))
                else:
                    files.add(rel)
            except OSError:
                continue
    return {"videos": videos, "files": files}


def _parent(p):
    return p.rsplit("/", 1)[0] if "/" in p else ""


def _base(p):
    return p.rsplit("/", 1)[-1]


def _stem(p):
    return os.path.splitext(p)[0]


def _art_for(files, folder=None, video=None):
    """Artwork lying next to the media: <video>-poster.jpg, <video>-thumb.jpg,
    <video>.jpg for a file; poster/folder/cover, fanart/backdrop, logo, thumb
    for a folder. {root-relative path} per slot."""
    art = {"poster": None, "backdrop": None, "logo": None, "thumb": None}
    names = {
        "poster": ("poster", "folder", "cover", "default"),
        "backdrop": ("fanart", "backdrop", "background", "landscape"),
        "logo": ("logo", "clearlogo"),
        "thumb": ("thumb",),
    }
    if video:
        stem = _stem(video)
        for slot, suffixes in (("poster", ("-poster", "-cover", "")), ("backdrop", ("-fanart", "-backdrop")),
                               ("thumb", ("-thumb",)), ("logo", ("-logo", "-clearlogo"))):
            for suf in suffixes:
                for ext in (".jpg", ".png", ".webp", ".jpeg"):
                    if stem + suf + ext in files:
                        art[slot] = stem + suf + ext
                        break
                if art[slot]:
                    break
    if folder is not None:
        prefix = folder + "/" if folder else ""
        for slot, stems in names.items():
            if art[slot]:
                continue
            for s in stems:
                for ext in (".jpg", ".png", ".webp", ".jpeg"):
                    if prefix + s + ext in files:
                        art[slot] = prefix + s + ext
                        break
                if art[slot]:
                    break
    return art


def _empty_meta():
    return {"rating": None, "cast": [], "genres": [], "plot": None, "external": {}}


# ---------------------------------------------------------------- build -----

def _override_chain(overrides, root, path):
    """The overrides on path and every folder above it, deepest last."""
    chain = []
    parts = path.split("/")
    for i in range(len(parts) + 1):
        p = "/".join(parts[:i])
        o = overrides.get(key_of(root, p))
        if o:
            chain.append((p, o))
    return chain


def _resolved(chain, field):
    for p, o in reversed(chain):
        if field in o and o[field] not in (None, ""):
            return p, o[field]
    return None, None


def build(folders, scans, overrides=None, nfo=read_nfo, root_paths=None, now=None):
    """The catalogue. folders: [{"root", "path", "hint"}]; scans: {(root, path):
    scan() result}; overrides: Overrides.all(); nfo(abs path) reads a .nfo;
    root_paths: {root id: absolute path} (for the .nfo files)."""
    overrides = overrides or {}
    root_paths = root_paths or {}
    items, shows = {}, {}
    seen = set()

    def nfo_at(root, rel):
        rp = root_paths.get(root)
        return nfo(os.path.join(rp, rel)) if rp else {}

    def ensure_show(root, folder, title, files, from_override=False):
        sid = show_id(root, folder)
        s = shows.get(sid)
        if s is None:
            meta = {}
            if folder + "/tvshow.nfo" in files:
                meta = nfo_at(root, folder + "/tvshow.nfo")
            t, year = split_year(title)
            s = shows[sid] = {
                "id": sid, "title": meta.get("title") or t, "year": meta.get("year") or year,
                "root": root, "folder": folder, "seasons": {}, "extras": [], "movies": [],
                "added": 0, "art": _art_for(files, folder=folder), **_empty_meta(),
                "manual": from_override,
            }
            for k in ("rating", "cast", "genres", "plot", "external", "sorttitle", "premiered", "studio"):
                if meta.get(k):
                    s[k] = meta[k]
        return s

    for fol in folders:
        root, base, hint = fol["root"], (fol.get("path") or "").strip("/"), fol.get("hint") or "auto"
        sc = scans.get((root, base)) or {"videos": [], "files": set()}
        files = sc["files"]
        prefix = base + "/" if base else ""
        # Which first-level folders (auto) look like shows.
        by_dir = {}
        for rel, _, _ in sc["videos"]:
            if not EXTRA_SUFFIX_RE.search(_stem(_base(rel))):     # a "-trailer" is no second movie
                by_dir.setdefault(_parent(rel), []).append(rel)
        for rel, size, mtime in sorted(sc["videos"]):
            if (root, rel) in seen:
                continue           # two configured folders overlap
            seen.add((root, rel))
            under = rel[len(prefix):] if rel.startswith(prefix) else rel
            parts = under.split("/")
            dirs, fname = parts[:-1], parts[-1]
            chain = _override_chain(overrides, root, rel)
            own = overrides.get(key_of(root, rel)) or {}
            _, okind = _resolved(chain, "kind")
            if okind == "ignore":
                continue
            ep = parse_episode(fname)

            # 1. The show folder (depth = how many of dirs it spans), if any.
            series_path = None
            for p, o in chain:
                if o.get("kind") == "series" and p != rel:
                    series_path = p             # the deepest wins: a split
            depth = None
            if okind == "movie":
                depth = None
            elif series_path is not None and (series_path == base or series_path.startswith(prefix)):
                depth = len([x for x in series_path[len(prefix):].split("/") if x]) if series_path != base else 0
            elif hint == "series" and dirs and not extra_of_dir(dirs[0]):
                depth = 1
            elif hint == "auto" and dirs:
                for i in range(len(dirs), 0, -1):
                    d = dirs[i - 1]
                    if season_of_dir(d) is not None or extra_of_dir(d):
                        continue
                    if _looks_like_show(prefix + "/".join(dirs[:i]), by_dir):
                        depth = i
                        break
            below = dirs[depth:] if depth is not None else dirs

            # 2. Season and extras folders below the show folder (or anywhere, for a movie).
            season_dir, extra_at, extra_kind = None, None, None
            for i, d in enumerate(below):
                if extra_of_dir(d):
                    extra_at, extra_kind = i, extra_of_dir(d)
                    break
                if depth is not None and season_of_dir(d) is not None:
                    season_dir = season_of_dir(d)
            m_suffix = EXTRA_SUFFIX_RE.search(_stem(fname))
            if m_suffix and not ep:
                extra_kind = extra_kind or m_suffix.group(1).lower()
            if own.get("kind") in ("movie", "series") or own.get("episode") is not None:
                extra_kind = None               # marked by hand: not an extra

            # 3. Which show.
            _, oshow = _resolved(chain, "show")
            sid = None
            if oshow:
                sid = oshow                     # merged into that show (checked after the loop)
            elif depth is not None:
                show_folder = (prefix + "/".join(dirs[:depth])).strip("/") if depth else base
                o = overrides.get(key_of(root, show_folder)) or {}
                sid = ensure_show(root, show_folder, o.get("title") or clean_title(_base(show_folder) or root),
                                  files, from_override=bool(o))["id"]
            elif ep and ep.get("show") and okind != "movie" and hint != "movies" and not extra_kind:
                # Loose anime-style / SxxEyy files: grouped by the show name in the file name.
                folder = (prefix + "/".join(dirs)).strip("/")
                s = ensure_show(root, folder + "#" + _fold(ep["show"]), ep["show"], files)
                s["folder"] = folder
                sid = s["id"]

            fnfo = nfo_at(root, _stem(rel) + ".nfo") if _stem(rel) + ".nfo" in files else {}
            otitle = own.get("title")
            _, oseason = _resolved(chain, "season")
            oepisode = own.get("episode")
            entry = {"root": root, "path": rel, "size": size, "mtime": mtime, "added": mtime,
                     "show_id": None, "season": None, "episode": None, "episode_end": None,
                     "movie_id": None, "collection": None, "extra_type": None, "plot": fnfo.get("plot"),
                     "art": _art_for(files, video=rel)}
            if extra_kind:
                entry.update(kind="extra", extra_type=extra_kind, title=otitle or clean_title(fname),
                             show_id=sid, season=season_dir)
                if extra_at is not None:
                    owner = prefix + "/".join(dirs[:len(dirs) - len(below) + extra_at])
                else:
                    owner = _parent(rel)
                entry["_extra_of_dir"] = owner.strip("/")
            elif sid and okind != "movie" and (ep or season_dir is not None or oepisode is not None
                                               or fnfo.get("episode") is not None or oshow):
                season = ep["season"] if ep and ep["season"] is not None else season_dir
                if fnfo.get("season") is not None:
                    season = fnfo["season"]
                if oseason is not None:
                    season = int(oseason)
                number = ep["episode"] if ep else None
                if fnfo.get("episode") is not None:
                    number = fnfo["episode"]
                if oepisode is not None:
                    number = int(oepisode)
                entry.update(kind="episode", show_id=sid, season=1 if season is None else season,
                             episode=number, episode_end=ep["episode_end"] if ep else None,
                             title=otitle or fnfo.get("title") or (ep and ep["title"]) or None)
            else:
                # A movie: of a show (inside its folder), in its own folder, or in a collection.
                parent_dirs, title_src, own_folder = dirs, fname, False
                if dirs and len(by_dir.get(_parent(rel), [])) == 1 and _similar(dirs[-1], fname) \
                        and not (sid and depth == len(dirs)):
                    # In a show's folder the file says more ("Violet Evergarden The Movie"
                    # in "The Movie/"); elsewhere the folder is the cleaner title.
                    parent_dirs, own_folder = dirs[:-1], True
                    title_src = fname if sid else dirs[-1]
                t, year = split_year(clean_title(title_src))
                if own_folder and not year:
                    year = split_year(clean_title(fname))[1]
                entry.update(kind="movie", title=otitle or t, year=year, show_id=sid,
                             collection=(clean_title(parent_dirs[-1]) if parent_dirs and not sid else None))
                entry.update(_empty_meta())
                if own_folder and not any(entry["art"].values()):
                    entry["art"] = _art_for(files, folder=_parent(rel))
                if not fnfo and _parent(rel) + "/movie.nfo" in files:
                    fnfo = nfo_at(root, _parent(rel) + "/movie.nfo")
                if fnfo.get("title") and not otitle:
                    entry["title"] = fnfo["title"]
                entry["year"] = fnfo.get("year") or entry["year"]
                for k in ("plot", "rating", "cast", "genres", "external"):
                    if fnfo.get(k):
                        entry[k] = fnfo[k]
            entry["id"] = item_id(entry["kind"], root, rel)
            items[entry["id"]] = entry

    # Extras belong to the movie in the folder they hang off, else to their
    # show; with neither they are watched as movies. A merge into a show that
    # does not exist (gone, or in a folder no longer configured) is undone.
    movie_by_dir = {}
    for it in items.values():
        if it["kind"] == "movie":
            movie_by_dir.setdefault((it["root"], _parent(it["path"])), it["id"])
    for old in list(items):
        it = items[old]
        if it.get("show_id") and it["show_id"] not in shows:
            it["show_id"] = None
        owner = it.pop("_extra_of_dir", None)
        if it["kind"] == "episode" and not it["show_id"]:
            it["kind"] = "movie"
        if it["kind"] == "extra":
            it["movie_id"] = movie_by_dir.get((it["root"], owner)) if owner is not None else None
            if it["movie_id"] or it["show_id"]:
                continue
            it["kind"] = "movie"
            it["collection"] = clean_title(_base(owner)) if owner else None
        if it["kind"] == "movie" and not old.startswith("m"):
            it.setdefault("year", None)
            for k, v in _empty_meta().items():
                it.setdefault(k, v)
            it["id"] = item_id("movie", it["root"], it["path"])
            items[it["id"]] = items.pop(old)

    # Seasons, extras, numbering gaps.
    for it in sorted(items.values(), key=lambda x: (x.get("season") or 0, x.get("episode") or 0, x["path"])):
        s = shows.get(it.get("show_id"))
        if not s:
            continue
        if it["kind"] == "episode":
            s["seasons"].setdefault(it["season"], []).append(it["id"])
            s["added"] = max(s["added"], it["added"])
        elif it["kind"] == "extra" and not it.get("movie_id"):   # a movie's own extras stay with it
            s["extras"].append(it["id"])
        elif it["kind"] == "movie":
            s["movies"].append(it["id"])
            s["added"] = max(s["added"], it["added"])
    for s in shows.values():
        seasons = []
        for n in sorted(s["seasons"]):
            ids = s["seasons"][n]
            # Episodes without a number get the next free one, in file order.
            used = {items[i]["episode"] for i in ids if items[i]["episode"] is not None}
            nxt = 1
            for i in ids:
                if items[i]["episode"] is None:
                    while nxt in used:
                        nxt += 1
                    items[i]["episode"], items[i]["episode_guessed"] = nxt, True
                    used.add(nxt)
            ids.sort(key=lambda i: (items[i]["episode"], items[i]["path"]))
            seasons.append({"season": n, "title": "Specials" if n == 0 else f"Season {n}", "items": ids})
        s["seasons"] = seasons
        s["episode_count"] = sum(len(x["items"]) for x in seasons)
    # A "show" that ended up with no episodes is not a show: its movies stand alone.
    for sid in [k for k, s in shows.items() if not s["episode_count"]]:
        s = shows.pop(sid)
        for i in s["movies"] + s["extras"]:
            items[i]["show_id"] = None
            if items[i]["kind"] == "extra":
                items[i]["kind"] = "movie"
    movies = sorted((i for i, it in items.items() if it["kind"] == "movie"),
                    key=lambda i: -items[i]["added"])
    return {
        "version": 1, "built": now or int(time.time()),
        "items": items, "shows": shows, "movies": movies,
        "folders": folders,
    }


def _looks_like_show(folder_rel, by_dir):
    seasons, numbered = False, 0
    pref = folder_rel + "/"
    for d, files in by_dir.items():
        if d != folder_rel and not d.startswith(pref):
            continue
        below = d[len(pref):] if d != folder_rel else ""
        if below and season_of_dir(below.split("/")[0]) is not None:
            seasons = True
        numbered += sum(1 for f in files if parse_episode(_base(f)))
    return seasons or numbered >= 2


def _many_below(folder_rel, by_dir):
    pref = folder_rel + "/"
    return sum(len(f) for d, f in by_dir.items() if d == folder_rel or d.startswith(pref)) > 1


def _fold(s):
    return re.sub(r"[^a-z0-9]+", "", clean_title(s).lower())


def _similar(folder, fname):
    a, b = _fold(folder), _fold(fname)
    if not a or not b:
        return False
    return a in b or b in a or a[:12] == b[:12]


# ---------------------------------------------------------------- views -----

def for_viewer(catalog, visible_roots, progress=None):
    """What one viewer sees: items in the roots they may see, the shows built
    from them, and their own progress (continue watching)."""
    items = {i: it for i, it in catalog["items"].items() if it["root"] in visible_roots}
    shows = {}
    for sid, s in catalog["shows"].items():
        if s["root"] not in visible_roots:
            continue
        shows[sid] = s
    progress = progress or {}
    mine = {i: p for i, p in progress.items() if i in items}
    return {
        "version": catalog["version"], "built": catalog["built"],
        "items": items, "shows": shows,
        "movies": [m for m in catalog["movies"] if m in items],
        "progress": mine,
        "continue": continue_watching(catalog, items, mine),
    }


def continue_watching(catalog, items, progress, limit=20):
    """Items to offer first: started and not finished, or the next episode of
    a show whose last watched one was finished. Newest activity first."""
    out = []
    seen_shows = set()
    for iid, p in sorted(progress.items(), key=lambda kv: -(kv[1].get("at") or 0)):
        it = items.get(iid)
        if not it:
            continue
        sid = it.get("show_id") if it["kind"] == "episode" else None
        if sid in seen_shows and sid:
            continue
        done = p.get("done") or (p.get("dur") and p.get("pos", 0) >= 0.92 * p["dur"])
        if not done and (p.get("pos") or 0) > 15:
            out.append({"id": iid, "pos": p.get("pos"), "dur": p.get("dur")})
            if sid:
                seen_shows.add(sid)
        elif done and sid:
            nxt = next_episode(catalog, iid)
            if nxt and nxt in items and not (progress.get(nxt) or {}).get("done"):
                out.append({"id": nxt, "pos": (progress.get(nxt) or {}).get("pos", 0), "dur": None, "next": True})
            seen_shows.add(sid)
        if len(out) >= limit:
            break
    return out


def next_episode(catalog, iid):
    it = catalog["items"].get(iid)
    s = catalog["shows"].get(it.get("show_id")) if it else None
    if not s:
        return None
    order = [i for season in s["seasons"] if season["season"] > 0 for i in season["items"]]
    if iid in order:
        k = order.index(iid)
        return order[k + 1] if k + 1 < len(order) else None
    return None


# ---------------------------------------------------------------- stores ----

class _JsonStore:
    def __init__(self, path, default):
        self.path = path
        self.lock = threading.Lock()
        self._default = default
        self._data = None

    def _load(self):
        if self._data is None:
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    self._data = json.load(f)
            except (OSError, ValueError):
                self._data = json.loads(json.dumps(self._default))
        return self._data

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)


class WatchConfig(_JsonStore):
    """Which folders are the watch library: [{"root", "path", "hint"}]."""

    def __init__(self, path):
        super().__init__(path, {"folders": []})

    def folders(self):
        with self.lock:
            return [dict(f) for f in self._load().get("folders", [])]

    def set_folders(self, folders, valid_root):
        clean, seen = [], set()
        for f in folders or []:
            root = str(f.get("root") or "").strip()
            path = str(f.get("path") or "").strip().strip("/").replace("\\", "/")
            hint = f.get("hint") if f.get("hint") in HINTS else "auto"
            if not root or not valid_root(root, path) or ".." in path.split("/"):
                raise ValueError(f"not a folder of a library: {root}:{path}")
            if (root, path) in seen:
                continue
            seen.add((root, path))
            clean.append({"root": root, "path": path, "hint": hint})
        with self.lock:
            self._load()["folders"] = clean
            self._save()
        return clean


class Overrides(_JsonStore):
    """Manual corrections, keyed by "root:path" (see the module docstring)."""

    FIELDS = ("kind", "show", "title", "season", "episode")

    def __init__(self, path):
        super().__init__(path, {"overrides": {}})

    def all(self):
        with self.lock:
            return {k: dict(v) for k, v in self._load().get("overrides", {}).items()}

    def set(self, root, path, fields, by=None):
        """Merges fields into the override of root:path; a field set to None
        or "" is removed, and an override left empty is dropped."""
        path = (path or "").strip("/").replace("\\", "/")
        if ".." in path.split("/"):
            raise ValueError("bad path")
        clean = {}
        for k, v in (fields or {}).items():
            if k not in self.FIELDS:
                raise ValueError(f"unknown field {k}")
            if v in (None, ""):
                clean[k] = None
            elif k == "kind":
                if v not in OVERRIDE_KINDS:
                    raise ValueError("kind must be one of " + ", ".join(OVERRIDE_KINDS))
                clean[k] = v
            elif k in ("season", "episode"):
                n = int(v)
                if not 0 <= n <= 9999:
                    raise ValueError(f"{k} out of range")
                clean[k] = n
            elif k == "show":
                if not re.fullmatch(r"s[0-9a-f]{12}", str(v)):
                    raise ValueError("show must be a show id")
                clean[k] = v
            else:
                clean[k] = str(v)[:300]
        key = key_of(root, path)
        with self.lock:
            data = self._load().setdefault("overrides", {})
            cur = data.get(key, {})
            for k, v in clean.items():
                if v is None or (k == "kind" and v == "auto"):
                    cur.pop(k, None)
                else:
                    cur[k] = v
            cur = {k: v for k, v in cur.items() if not k.startswith("_")}
            if cur:
                if by:
                    cur["_by"], cur["_at"] = by, int(time.time())
                data[key] = cur
            else:
                data.pop(key, None)
            self._save()
            return data.get(key)


class Progress(_JsonStore):
    """Where each account is in each item: {user: {item id: {pos, dur, at, done}}}."""

    MAX_PER_USER = 3000

    def __init__(self, path):
        super().__init__(path, {"users": {}})

    def of(self, user):
        with self.lock:
            return {k: dict(v) for k, v in self._load().get("users", {}).get(user, {}).items()}

    def set(self, user, iid, pos, dur=None, done=None):
        if not re.fullmatch(r"[mex][0-9a-f]{12}", iid or ""):
            raise ValueError("bad item id")
        pos = max(0.0, float(pos or 0))
        dur = float(dur) if dur else None
        with self.lock:
            mine = self._load().setdefault("users", {}).setdefault(user, {})
            rec = mine.get(iid, {})
            rec.update(pos=round(pos, 1), at=int(time.time()))
            if dur:
                rec["dur"] = round(dur, 1)
            if done is not None:
                rec["done"] = bool(done)
            elif dur and pos >= 0.92 * dur:
                rec["done"] = True
            mine[iid] = rec
            if len(mine) > self.MAX_PER_USER:
                for k, _ in sorted(mine.items(), key=lambda kv: kv[1].get("at") or 0)[:len(mine) - self.MAX_PER_USER]:
                    mine.pop(k, None)
            self._save()
            return rec
