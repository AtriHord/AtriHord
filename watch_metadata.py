"""Artwork and metadata for the watch site (watch.example.org): TMDb as the
main source, IMDb's free ratings dataset for the IMDb rating.

Pure library code, no Flask: server.py (the WATCH METADATA section) owns the
HTTP routes, the credentials file and the background job; this module knows
how to match, fetch, cache and overlay.

NOT Jellyfin: nothing here talks to it or reads its database (owner decision).

WHAT IS STORED, AND WHERE
  watch_metadata.json (MetaStore)
      records  {owner id: record}   owner id = a show id ("s" + 12 hex) or a
                                    movie item id ("m" + 12 hex) of the
                                    catalogue - never a path, so a rescan or
                                    a move keeps the metadata
      manual   {owner id: {"type": "tv"|"movie", "tmdb_id": n}}  admin matches
                                    (Fix dialog); they win over auto matching
                                    and survive rescans
      misses   {owner id: {"at": ts, "query": s}}  no confident match found;
                                    retried after MISS_RETRY_S
  <cache>/art/<owner id>/<file>   the images (ImageCache), served through the
                                    app; names carry a hash of the TMDb path,
                                    so a changed picture is a new file
  <cache>/imdb/title.ratings.tsv.gz   IMDb's dataset, refreshed every week

RECORD: tmdb_id, type, imdb_id, matched ("auto"|"manual"), score, title,
original_title, year, tagline, plot, genres[], rating_tmdb, votes_tmdb,
rating_imdb, votes_imdb, languages {original, spoken[]}, cast [{name, role,
voice, photo}], art {poster, backdrop, logo, banner} (file names), for a show
also tmdb_seasons {n: episode count}, seasons {n: {name, plot, poster}},
episodes {"s:e": {name, plot, still, air_date, runtime, rating}}, fetched.

overlay() merges a record into the catalogue view (for_viewer's answer):
art.<slot>_url, rating (IMDb if known, else TMDb), ratings, plot, genres,
cast, languages, external, and per episode the still (art.thumb_url), plot and
name. The catalogue itself is never changed.

ANIME NUMBERING: files are often numbered absolutely (a show in one "Season
1" folder with episode 25, 26, ...) while TMDb splits seasons. map_episode()
takes the file's (season, episode) and, when the episode number is beyond what
TMDb's season holds, walks TMDb's seasons by their episode counts.
"""
import difflib
import gzip
import hashlib
import json
import os
import re
import threading
import time

TMDB_API = "https://api.themoviedb.org/3"
TMDB_IMG = "https://image.tmdb.org/t/p/"
IMDB_RATINGS_URL = "https://datasets.imdbws.com/title.ratings.tsv.gz"

# Posters, backdrops, stills and season posters are kept at TMDb's original size
# (the master: it is what gets upscaled to 4K when it is smaller); the pages ask
# for a display width (ImageCache.variant), so a poster grid does not pull 2 MB
# files. Logos and cast photos are small by nature and stay as they are.
SIZES = {"poster": "original", "backdrop": "original", "logo": "w500", "banner": "w780",
         "still": "original", "profile": "w185", "season": "original", "preview": "w92"}
REC_VERSION = 2                    # 2: masters at original size (1: w500/w1280 copies)
UPSCALE_TARGET = 3840              # the longer side every poster/backdrop/still should reach
UPSCALE_SLOTS = ("poster", "backdrop")
VARIANT_WIDTHS = (200, 400, 800, 1280, 1920, 2560, 3840)
RECORD_MAX_AGE_S = 30 * 86400      # a record is fetched again after a month
MISS_RETRY_S = 7 * 86400
IMDB_MAX_AGE_S = 7 * 86400
ACCEPT_SCORE = 0.85                # auto matches below this are left to the admin
CAST_LIMIT = 30
MAX_IMAGE_BYTES = 12 * 1024 * 1024
FILE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
OWNER_RE = re.compile(r"^[sm][0-9a-f]{12}$")
IMDB_ID_RE = re.compile(r"^tt\d{5,10}$")
TMDB_PATH_RE = re.compile(r"^/[A-Za-z0-9_-]{5,60}\.(jpg|jpeg|png)$", re.I)


# ------------------------------------------------------------ transport -----

def default_http(url, params=None, headers=None, timeout=25):
    """(status, headers, body bytes). requests is imported late so the tests
    (which inject their own transport) need nothing installed."""
    import requests
    r = requests.get(url, params=params, headers=headers or {}, timeout=timeout)
    return r.status_code, dict(r.headers), r.content


def default_download(url, dest, timeout=120):
    """Stream a file to dest (via a .tmp); True when written."""
    import requests
    tmp = dest + ".tmp"
    with requests.get(url, stream=True, timeout=timeout) as r:
        if r.status_code != 200:
            return False
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
    os.replace(tmp, dest)
    return True


class TmdbError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class TmdbClient:
    """TMDb v3. Auth: the read-only access token (Bearer) if given, else the
    API key as a parameter. Spaces requests (TMDb allows roughly 50/s; this
    keeps to ~20/s) and waits out a 429 (Retry-After)."""

    def __init__(self, api_key="", access_token="", language="en-US", http=None,
                 min_interval=0.05, sleep=time.sleep):
        self.api_key, self.access_token, self.language = api_key or "", access_token or "", language or "en-US"
        self.http = http or default_http
        self.min_interval = min_interval
        self._sleep = sleep
        self._last = 0.0
        self._lock = threading.Lock()

    @property
    def configured(self):
        return bool(self.api_key or self.access_token)

    def _pace(self):
        with self._lock:
            wait = self._last + self.min_interval - time.monotonic()
            if wait > 0:
                self._sleep(wait)
            self._last = time.monotonic()

    def get(self, path, **params):
        if not self.configured:
            raise TmdbError("TMDb credentials are not set", 401)
        headers = {"Accept": "application/json"}
        q = {k: v for k, v in params.items() if v not in (None, "")}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        else:
            q["api_key"] = self.api_key
        q.setdefault("language", self.language)
        for attempt in range(4):
            self._pace()
            status, hdrs, body = self.http(TMDB_API + path, q, headers)
            if status == 429:
                try:
                    wait = float({k.lower(): v for k, v in (hdrs or {}).items()}.get("retry-after", 2))
                except (TypeError, ValueError):
                    wait = 2.0
                self._sleep(min(max(wait, 0.5), 30))
                continue
            if status >= 500 and attempt < 3:
                self._sleep(1 + attempt)
                continue
            if status == 404:
                return None
            if status != 200:
                raise TmdbError(f"TMDb answered HTTP {status} for {path}", status)
            try:
                return json.loads(body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body)
            except ValueError as exc:
                raise TmdbError(f"TMDb sent unreadable data for {path}: {exc}", status)
        raise TmdbError(f"TMDb kept refusing {path}", 429)

    def image(self, size, path):
        """The bytes of one image or None."""
        if not TMDB_PATH_RE.match(path or ""):
            return None
        self._pace()
        status, hdrs, body = self.http(f"{TMDB_IMG}{size}{path}", None, {})
        if status != 200 or not body or len(body) > MAX_IMAGE_BYTES:
            return None
        if not (body[:3] == b"\xff\xd8\xff" or body[:8] == b"\x89PNG\r\n\x1a\n" or body[:4] == b"RIFF"):
            return None
        return bytes(body)


# ---------------------------------------------------------------- store -----

class MetaStore:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self._data = None

    def _load(self):
        if self._data is None:
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    self._data = json.load(f)
            except (OSError, ValueError):
                self._data = {}
            for k in ("records", "manual", "misses", "upscale_failed"):
                self._data.setdefault(k, {})
            self._data["version"] = 1
        return self._data

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False)
        os.replace(tmp, self.path)

    def records(self):
        with self.lock:
            return self._load()["records"]

    def record(self, owner):
        with self.lock:
            return self._load()["records"].get(owner)

    def put(self, owner, rec):
        with self.lock:
            d = self._load()
            d["records"][owner] = rec
            d["misses"].pop(owner, None)
            self._save()

    def miss(self, owner, query, now=None):
        with self.lock:
            d = self._load()
            d["misses"][owner] = {"at": now or time.time(), "query": query}
            self._save()

    def misses(self):
        with self.lock:
            return dict(self._load()["misses"])

    def upscale_failed(self):
        with self.lock:
            return dict(self._load()["upscale_failed"])

    def mark_upscale_failed(self, key, now=None):
        with self.lock:
            self._load()["upscale_failed"][key] = now or time.time()
            self._save()

    def manual(self, owner=None):
        with self.lock:
            m = self._load()["manual"]
            return m.get(owner) if owner else dict(m)

    def set_manual(self, owner, match, by=None):
        """match {"type", "tmdb_id"} or None (back to automatic)."""
        with self.lock:
            d = self._load()
            if match:
                d["manual"][owner] = {"type": match["type"], "tmdb_id": int(match["tmdb_id"]),
                                      "by": by, "at": time.time()}
            else:
                d["manual"].pop(owner, None)
            self._save()

    def drop(self, owner):
        with self.lock:
            d = self._load()
            d["records"].pop(owner, None)
            d["misses"].pop(owner, None)
            self._save()

    def save(self):
        with self.lock:
            self._load()
            self._save()


class ImageCache:
    """art/<owner>/<file>. Files are named <label>-<tmdb path hash>.<ext>."""

    def __init__(self, root):
        self.root = root

    def dir(self, owner):
        if not OWNER_RE.match(owner):
            raise ValueError("bad owner id")
        return os.path.join(self.root, "art", owner)

    def path(self, owner, name):
        if not FILE_RE.match(name or ""):
            return None
        p = os.path.join(self.dir(owner), name)
        return p if os.path.isfile(p) else None

    def fetch(self, client, owner, label, size_key, tmdb_path):
        """Download one TMDb image unless it is cached; the file name or None."""
        if not tmdb_path or not TMDB_PATH_RE.match(tmdb_path):
            return None
        ext = tmdb_path.rsplit(".", 1)[1].lower().replace("jpeg", "jpg")
        name = f"{label}-{hashlib.sha1(tmdb_path.encode()).hexdigest()[:8]}{'o' if SIZES[size_key] == 'original' else ''}.{ext}"
        d = self.dir(owner)
        dest = os.path.join(d, name)
        if os.path.isfile(dest) and os.path.getsize(dest) > 0:
            return name
        data = client.image(SIZES[size_key], tmdb_path)
        if not data:
            return None
        os.makedirs(d, exist_ok=True)
        with open(dest + ".tmp", "wb") as f:
            f.write(data)
        os.replace(dest + ".tmp", dest)
        return name

    def prune(self, owner, keep):
        d = self.dir(owner)
        if not os.path.isdir(d):
            return
        stems = {k.rsplit(".", 1)[0] for k in keep}
        for n in os.listdir(d):
            # a kept file's upscaled copy (stem.up.ext) and display sizes (stem.w800.ext) stay
            if n not in keep and n.rsplit(".", 2)[0] not in stems:
                try:
                    os.remove(os.path.join(d, n))
                except OSError:
                    pass

    def best(self, owner, name):
        """The file to serve for a master: its upscaled copy when there is one."""
        p = self.path(owner, name)
        if not p:
            return None
        stem = name.rsplit(".", 1)[0]
        d = os.path.dirname(p)
        for n in sorted(os.listdir(d)):
            if n.startswith(stem + ".up.") and not n.endswith(".tmp") and os.path.getsize(os.path.join(d, n)) > 0:
                return os.path.join(d, n)
        return p

    def variant(self, owner, name, width):
        """A copy of the best file no wider than the next VARIANT_WIDTHS step
        >= width, made once and kept (stem.w<width>.ext); the best file itself
        when it is already that narrow (or cannot be read as an image)."""
        src = self.best(owner, name)
        if not src:
            return None
        want = next((w for w in VARIANT_WIDTHS if w >= int(width)), VARIANT_WIDTHS[-1])
        stem, ext = name.rsplit(".", 1)
        out_ext = "png" if ext.lower() == "png" else "jpg"
        dest = os.path.join(os.path.dirname(src), f"{stem}.w{want}.{out_ext}")
        if os.path.isfile(dest) and os.path.getmtime(dest) >= os.path.getmtime(src):
            return dest
        try:
            from PIL import Image
            with Image.open(src) as im:
                if im.width <= want:
                    return src
                im.load()
                h = max(1, round(im.height * want / im.width))
                im = im.resize((want, h), Image.LANCZOS)
                if out_ext == "jpg":
                    im = im.convert("RGB")
                im.save(dest + ".tmp", "PNG" if out_ext == "png" else "JPEG", **({} if out_ext == "png" else {"quality": 88}))
            os.replace(dest + ".tmp", dest)
            return dest
        except Exception:
            return src

    def clear(self, owner):
        self.prune(owner, set())


# ------------------------------------------------------------- IMDb data -----

class ImdbRatings:
    """IMDb's title.ratings.tsv.gz (free for non-commercial use; tconst,
    averageRating, numVotes). Downloaded to the cache at most once a week and
    only read to look up the ids the library has."""

    def __init__(self, cache_dir, download=default_download, max_age=IMDB_MAX_AGE_S):
        self.path = os.path.join(cache_dir, "imdb", "title.ratings.tsv.gz")
        self.download = download
        self.max_age = max_age

    def updated(self):
        try:
            return os.path.getmtime(self.path)
        except OSError:
            return None

    def refresh(self, now=None, force=False):
        """True when the file is fresh enough (downloaded now or before)."""
        now = now or time.time()
        age = self.updated()
        if age is not None and not force and now - age < self.max_age:
            return True
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        try:
            ok = self.download(IMDB_RATINGS_URL, self.path)
        except Exception:
            ok = False
        return bool(ok) or age is not None

    def lookup(self, ids):
        """{imdb id: (rating, votes)} for the ids in the dataset."""
        want = {i for i in ids if IMDB_ID_RE.match(i or "")}
        out = {}
        if not want or not os.path.isfile(self.path):
            return out
        try:
            with gzip.open(self.path, "rt", encoding="utf-8", errors="replace") as f:
                next(f, None)
                for line in f:
                    tc, _, rest = line.partition("\t")
                    if tc in want:
                        r, _, v = rest.rstrip("\n").partition("\t")
                        try:
                            out[tc] = (float(r), int(v))
                        except ValueError:
                            pass
                        if len(out) == len(want):
                            break
        except (OSError, EOFError):
            pass
        return out


# -------------------------------------------------------------- matching -----

def fold(s):
    return re.sub(r"[\W_]+", "", (s or "").lower(), flags=re.UNICODE)


def title_similarity(a, b):
    fa, fb = fold(a), fold(b)
    if not fa or not fb:
        return 0.0
    if fa == fb:
        return 1.0
    short, long_ = sorted((fa, fb), key=len)
    if short in long_ and len(short) / len(long_) >= 0.6:
        return 0.85
    r = difflib.SequenceMatcher(None, fa, fb).ratio()
    return r * 0.9 if r >= 0.85 else 0.0


def _year_of(r):
    d = r.get("first_air_date") or r.get("release_date") or ""
    return int(d[:4]) if d[:4].isdigit() else None


def score_result(result, names, year):
    """How well a TMDb search result fits the catalogue's title(s) and year."""
    cands = [result.get(k) for k in ("name", "title", "original_name", "original_title") if result.get(k)]
    sim = max((title_similarity(n, c) for n in names for c in cands), default=0.0)
    if sim <= 0:
        return 0.0
    ry = _year_of(result)
    adj = 0.0
    if year and ry:
        d = abs(int(year) - ry)
        adj = 0.15 if d == 0 else 0.1 if d == 1 else -0.4
    return sim + adj + min(result.get("popularity") or 0, 50) / 2000.0


def best_match(results, names, year, accept=ACCEPT_SCORE):
    best, best_score = None, 0.0
    for r in results or []:
        s = score_result(r, names, year)
        if s > best_score:
            best, best_score = r, s
    return (best, best_score) if best and best_score >= accept else (None, best_score)


def search(client, kind, query, year=None):
    """TMDb search results for the Fix dialog and the matcher: kind "tv" | "movie"."""
    if kind == "tv":
        data = client.get("/search/tv", query=query, first_air_date_year=year)
    else:
        data = client.get("/search/movie", query=query, year=year)
    return (data or {}).get("results") or []


def find_by_external(client, imdb_id):
    """(kind, tmdb id) for an IMDb id, or None."""
    data = client.get(f"/find/{imdb_id}", external_source="imdb_id") or {}
    for key, kind in (("tv_results", "tv"), ("movie_results", "movie")):
        if data.get(key):
            return kind, data[key][0]["id"]
    return None


def parse_match_input(text):
    """What an admin types: "tt1234567", "tmdb:603", "tv/1399", "movie/603" or
    a TMDb URL -> {"imdb": id} or {"tmdb_id": n, "type": t|None}; None if unusable."""
    t = (text or "").strip()
    m = re.search(r"tt\d{5,10}", t)
    if m:
        return {"imdb": m.group(0)}
    m = re.search(r"(movie|tv)/(\d+)", t)
    if m:
        return {"type": m.group(1), "tmdb_id": int(m.group(2))}
    m = re.fullmatch(r"(?:tmdb[:\s]*)?(\d{1,9})", t, re.I)
    if m:
        return {"type": None, "tmdb_id": int(m.group(1))}
    return None


# ------------------------------------------------------- episode numbering --

def file_counts(eps):
    """{season: highest episode number} of a show's files (season > 0)."""
    out = {}
    for se, ep in eps:
        if se and se > 0 and ep:
            out[se] = max(out.get(se, 0), ep)
    return out


def map_episode(counts, season, episode, files=None):
    """(tmdb season, tmdb episode) for a file's (season, episode); counts is
    {tmdb season number: episode count}. Direct when TMDb's season holds that
    number; otherwise the number is read as continuing from the earlier
    seasons (a season folder that keeps counting) or as absolute (the whole
    show numbered 1..N), and walked through the seasons by their counts.
    files = file_counts() of the show: when TMDb has fewer seasons than the
    files (one TMDb season of 24 split into two folders of 12), the earlier
    folders' episodes are added as the offset."""
    if season is None or episode is None:
        return None
    counts = {int(k): int(v) for k, v in counts.items()}
    if season == 0:
        return (0, episode) if 1 <= episode <= counts.get(0, 0) else None
    here = counts.get(season, 0)
    if 1 <= episode <= here:
        return (season, episode)
    before = sum(v for k, v in counts.items() if 0 < k < season)
    if before and 1 <= episode - before <= here:
        return (season, episode - before)
    if season == 1 or season not in counts:
        left = episode
        if season > 1 and files:
            left += sum(v for k, v in files.items() if 0 < k < season)
        for n in sorted(k for k in counts if k > 0):
            if left <= counts[n]:
                return (n, left)
            left -= counts[n]
    return None


def key(season, episode):
    return f"{season}:{episode}"


# ----------------------------------------------------------------- fetch ----

def _pick_image(images, order, want_png=False):
    """The best image of a TMDb list: preferred languages first (order, None =
    textless), then votes; PNG first when want_png."""
    best, best_rank = None, None
    for im in images or []:
        p = im.get("file_path") or ""
        if p.lower().endswith(".svg") or not TMDB_PATH_RE.match(p):
            continue
        lang = im.get("iso_639_1")
        lr = order.index(lang) if lang in order else len(order)
        png = 0 if (want_png and p.lower().endswith(".png")) else 1
        rank = (png, lr, -(im.get("vote_average") or 0), -(im.get("vote_count") or 0))
        if best_rank is None or rank < best_rank:
            best, best_rank = p, rank
    return best


def _cast(data, kind):
    """[{name, role, voice, photo path, id}] in billing order."""
    out = []
    if kind == "tv":
        for c in (data.get("aggregate_credits") or {}).get("cast") or []:
            roles = sorted(c.get("roles") or [], key=lambda r: -(r.get("episode_count") or 0))
            role = roles[0].get("character") if roles else None
            out.append((c.get("order", 9999), c, role))
    else:
        for c in (data.get("credits") or {}).get("cast") or []:
            out.append((c.get("order", 9999), c, c.get("character")))
    out.sort(key=lambda x: x[0])
    res = []
    for _, c, role in out[:CAST_LIMIT]:
        role = (role or "").strip()
        voice = bool(re.search(r"\(voice\)|\(voices\)|\bvoice\b", role, re.I))
        role = re.sub(r"\s*\((?:voice|voices|uncredited)[^)]*\)", "", role, flags=re.I).strip()
        res.append({"name": c.get("name"), "role": role or None, "voice": voice,
                    "photo_path": c.get("profile_path"), "id": c.get("id")})
    return res


def _detail_params(kind):
    if kind == "tv":
        return {"append_to_response": "aggregate_credits,external_ids,images", "include_image_language": "en,ja,null"}
    return {"append_to_response": "credits,external_ids,images", "include_image_language": "en,ja,null"}


def fetch_record(client, cache, owner, kind, tmdb_id, episodes_wanted=None, old=None, now=None):
    """Everything for one show or movie: details, art (cached), cast, and for a
    show the episodes in episodes_wanted ({(season, episode)} of the catalogue
    as TMDb numbers are found via map_episode). Returns the record."""
    now = now or time.time()
    d = client.get(f"/{kind}/{tmdb_id}", **_detail_params(kind))
    if not d:
        raise TmdbError(f"TMDb has no {kind} {tmdb_id}", 404)
    orig = d.get("original_language")
    order = ["en", orig, None]
    imgs = d.get("images") or {}
    rec = {
        "tmdb_id": int(tmdb_id), "type": kind,
        "imdb_id": (d.get("external_ids") or {}).get("imdb_id") or d.get("imdb_id") or None,
        "title": d.get("name") or d.get("title"),
        "original_title": d.get("original_name") or d.get("original_title"),
        "year": _year_of(d), "tagline": d.get("tagline") or None,
        "plot": (d.get("overview") or "").strip() or None,
        "genres": [g["name"] for g in d.get("genres") or [] if g.get("name")],
        "rating_tmdb": round(d["vote_average"], 1) if d.get("vote_average") else None,
        "votes_tmdb": d.get("vote_count") or 0,
        "rating_imdb": (old or {}).get("rating_imdb"), "votes_imdb": (old or {}).get("votes_imdb"),
        "languages": {"original": orig,
                      "spoken": [l["iso_639_1"] for l in d.get("spoken_languages") or [] if l.get("iso_639_1")]},
        "fetched": now, "v": REC_VERSION,
    }
    keep = set()
    art = {}
    pp = _pick_image(imgs.get("posters"), order) or d.get("poster_path")
    art["poster"] = cache.fetch(client, owner, "poster", "poster", pp)
    # 16:9 backdrops for fullscreen backgrounds: the textless ones first.
    bp = _pick_image(imgs.get("backdrops"), [None, "en", orig]) or d.get("backdrop_path")
    art["backdrop"] = cache.fetch(client, owner, "backdrop", "backdrop", bp)
    lp = _pick_image(imgs.get("logos"), order, want_png=True)
    art["logo"] = cache.fetch(client, owner, "logo", "logo", lp)
    # TMDb has no banners (wide title strips are a fanart.tv thing): the slot stays empty.
    art["banner"] = None
    rec["art"] = {k: v for k, v in art.items() if v}
    keep.update(rec["art"].values())
    cast = []
    for c in _cast(d, kind):
        photo = cache.fetch(client, owner, f"cast{c['id']}", "profile", c.get("photo_path")) if c.get("photo_path") else None
        if photo:
            keep.add(photo)
        cast.append({"name": c["name"], "role": c["role"], "voice": c["voice"], "photo": photo})
    rec["cast"] = cast
    if kind == "tv":
        counts = {int(s["season_number"]): int(s.get("episode_count") or 0)
                  for s in d.get("seasons") or [] if s.get("season_number") is not None}
        rec["tmdb_seasons"] = {str(k): v for k, v in counts.items()}
        rec["seasons"], rec["episodes"] = {}, {}
        for s in d.get("seasons") or []:
            n = s.get("season_number")
            if n is None:
                continue
            sp = cache.fetch(client, owner, f"season{n}", "season", s.get("poster_path")) if s.get("poster_path") else None
            if sp:
                keep.add(sp)
            rec["seasons"][str(n)] = {"name": s.get("name"), "plot": (s.get("overview") or "").strip() or None, "poster": sp}
        wanted = set()
        fc = file_counts(episodes_wanted or [])
        for se, ep in episodes_wanted or []:
            m = map_episode(counts, se, ep, fc)
            if m:
                wanted.add(m)
        for n in sorted({m[0] for m in wanted}):
            sd = client.get(f"/tv/{tmdb_id}/season/{n}") or {}
            for e in sd.get("episodes") or []:
                num = e.get("episode_number")
                if (n, num) not in wanted:
                    continue
                still = cache.fetch(client, owner, f"still{n}x{num}", "still", e.get("still_path")) if e.get("still_path") else None
                if still:
                    keep.add(still)
                rec["episodes"][key(n, num)] = {
                    "name": e.get("name"), "plot": (e.get("overview") or "").strip() or None, "still": still,
                    "air_date": e.get("air_date") or None, "runtime": e.get("runtime") or None,
                    "rating": round(e["vote_average"], 1) if e.get("vote_average") else None}
    cache.prune(owner, keep)
    return rec


# ------------------------------------------------------------------ job -----

def targets(catalog):
    """[(owner id, kind, title, year, external, titles to match, episodes)]
    from a catalogue: every show and every movie (an extra is no movie)."""
    out = []
    items = catalog["items"]
    for sid, s in catalog["shows"].items():
        eps = [(items[i].get("season"), items[i].get("episode"))
               for season in s["seasons"] for i in season["items"] if i in items]
        out.append((sid, "tv", s["title"], s.get("year"), s.get("external") or {}, [s["title"]], eps))
    for mid in catalog["movies"]:
        it = items.get(mid)
        if not it or it.get("kind") != "movie":
            continue
        names = [it.get("title") or ""]
        show = catalog["shows"].get(it.get("show_id"))
        if show:     # "Violet Evergarden/The Movie": the show's name helps the search
            names.insert(0, f"{show['title']} {it.get('title') or ''}".strip())
        out.append((mid, "movie", it.get("title") or "", it.get("year"), it.get("external") or {}, names, []))
    return out


def _needs(rec, miss, manual, kind, eps, now, force):
    if force or (rec and rec.get("v", 1) < REC_VERSION):
        return True
    if manual and (not rec or rec.get("tmdb_id") != manual["tmdb_id"] or rec.get("type") != manual["type"]):
        return True
    if rec:
        if now - rec.get("fetched", 0) > RECORD_MAX_AGE_S:
            return True
        if kind == "tv" and now - rec.get("fetched", 0) > 86400:
            counts = rec.get("tmdb_seasons") or {}
            fc = file_counts(eps)
            for se, ep in eps:
                m = map_episode(counts, se, ep, fc)
                if m and key(*m) not in rec.get("episodes", {}):
                    return True
        return False
    if miss and now - miss.get("at", 0) < MISS_RETRY_S:
        return False
    return True


def match_one(client, kind, title, year, external, names, manual=None):
    """(tmdb id, kind, "auto"|"manual", score) or None."""
    if manual:
        return manual["tmdb_id"], manual["type"], "manual", 1.0
    ext = external or {}
    if ext.get("tmdb") and str(ext["tmdb"]).isdigit():
        return int(ext["tmdb"]), kind, "nfo", 1.0
    if ext.get("imdb") and IMDB_ID_RE.match(str(ext["imdb"])):
        f = find_by_external(client, ext["imdb"])
        if f and f[0] == kind:
            return f[1], kind, "nfo", 1.0
    for q in names:
        q = (q or "").strip()
        if not q:
            continue
        res = search(client, kind, q, year)
        if not res and year:
            res = search(client, kind, q)
        r, score = best_match(res, [n for n in names if n] + [title], year)
        if r:
            return r["id"], kind, "auto", round(score, 2)
    return None


def apply_imdb(store, imdb):
    """Fill rating_imdb/votes_imdb of every record with an imdb_id."""
    recs = store.records()
    ids = {r["imdb_id"] for r in recs.values() if r.get("imdb_id")}
    found = imdb.lookup(ids)
    changed = 0
    for r in recs.values():
        v = found.get(r.get("imdb_id"))
        if v and (r.get("rating_imdb"), r.get("votes_imdb")) != v:
            r["rating_imdb"], r["votes_imdb"] = v
            changed += 1
    if changed:
        store.save()
    return changed


def run(catalog, store, client, cache, imdb=None, only=None, force=False, now=None, progress=None, stop=None):
    """One pass: match and fetch what is new, changed or stale; then IMDb
    ratings. only = a set of owner ids. Returns counts."""
    now = now or time.time()
    stats = {"matched": 0, "unmatched": 0, "fetched": 0, "skipped": 0, "errors": 0, "error": None}
    todo = [t for t in targets(catalog) if not only or t[0] in only]
    for n, (owner, kind, title, year, external, names, eps) in enumerate(todo):
        if stop and stop():
            break
        if progress:
            progress(n, len(todo), title)
        manual = store.manual(owner)
        if manual and manual["type"] != kind:
            manual = None
        rec = store.record(owner)
        if not _needs(rec, store.misses().get(owner), manual, kind, eps, now, force):
            stats["skipped"] += 1
            continue
        try:
            m = None
            if (rec and not manual and not force and rec.get("matched") == "manual"):
                m = (rec["tmdb_id"], rec["type"], "manual", 1.0)
            elif rec and not manual and not force and rec.get("tmdb_id"):
                m = (rec["tmdb_id"], rec["type"], rec.get("matched", "auto"), rec.get("score", 1.0))
            if m is None:
                m = match_one(client, kind, title, year, external, names, manual)
            if m is None:
                store.miss(owner, names[0] if names else title, now)
                stats["unmatched"] += 1
                continue
            if rec and (rec.get("tmdb_id"), rec.get("type")) != (m[0], m[1]):
                cache.clear(owner)
                rec = None
            new = fetch_record(client, cache, owner, m[1], m[0], eps, rec, now)
            new["matched"], new["score"] = m[2], m[3]
            store.put(owner, new)
            stats["matched"] += 1
            stats["fetched"] += 1
        except TmdbError as exc:
            stats["errors"] += 1
            stats["error"] = str(exc)
            if exc.status in (401, 403):
                break           # bad credentials: no point asking for the rest
        except OSError as exc:
            stats["errors"] += 1
            stats["error"] = str(exc)
    if imdb is not None and not (stop and stop()):
        try:
            if imdb.refresh(now):
                apply_imdb(store, imdb)
        except Exception as exc:  # never lose the TMDb work over the ratings file
            stats["error"] = stats["error"] or f"IMDb ratings: {exc}"
    return stats


# --------------------------------------------------------------- upscaling ---
# Owner, 2026-11-29: artwork that is not at least 4K (3840 px) on its longer side
# is upscaled automatically, once, by the existing Real-ESRGAN pipeline of the
# vision worker (the server passes it in as upscale_fn). The master stays; the
# upscaled copy (stem.up.ext) is served in its place. One image at a time and
# the anime model for all anime first, then the photo model, so the worker does
# not load and unload models in turn; and
# nothing while interactive upscales are queued (busy_fn).
UPSCALE_RETRY_S = 3600     # a failure (worker restarting, memory watchdog) is tried again after an hour
_size_cache = {}


def image_size(path):
    """(width, height) from the file header, cached per file version."""
    try:
        key = (path, os.path.getmtime(path))
    except OSError:
        return None
    if key not in _size_cache:
        try:
            from PIL import Image
            with Image.open(path) as im:
                _size_cache[key] = im.size
        except Exception:
            _size_cache[key] = None
        if len(_size_cache) > 20000:
            _size_cache.clear()
    return _size_cache[key]


def upscale_kind(rec):
    """"anime" for animation, "photo" for live action (TMDb's genres: the
    artwork is not in the AI index the file-based choose_upscale_model reads)."""
    return "anime" if "Animation" in (rec.get("genres") or []) else "photo"


def _art_names(rec):
    names = [rec["art"][s] for s in UPSCALE_SLOTS if (rec.get("art") or {}).get(s)]
    names += [s["poster"] for s in (rec.get("seasons") or {}).values() if s.get("poster")]
    names += [e["still"] for e in (rec.get("episodes") or {}).values() if e.get("still")]
    return names


def pending_upscales(store, cache, now=None):
    """[(owner, name, kind, (w, h))] of master images under UPSCALE_TARGET with
    no upscaled copy and no failure in the last day."""
    now = now or time.time()
    failed = store.upscale_failed()
    out, done = [], 0
    for owner, rec in store.records().items():
        if rec.get("v", 1) < REC_VERSION:
            continue                    # still the small copies: fetched at original size first
        kind = upscale_kind(rec)
        for name in _art_names(rec):
            p = cache.path(owner, name)
            if not p:
                continue
            best = cache.best(owner, name)
            if best != p:
                done += 1
                continue
            size = image_size(p)
            if not size:
                continue
            if max(size) >= UPSCALE_TARGET:
                done += 1
                continue
            if now - failed.get(f"{owner}/{name}", 0) < UPSCALE_RETRY_S:
                continue
            out.append((owner, name, kind, size))
    out.sort(key=lambda x: (x[2] != "anime", x[0], x[1]))
    return out, done


def run_upscales(store, cache, upscale_fn, busy_fn, state, stop=None, batch=40, pause=2.0, sleep=time.sleep, now=None):
    """One batch. upscale_fn(src path, kind, (w, h), (target w, target h)) ->
    path of the upscaled file (it is moved next to the master)."""
    import shutil
    todo, done = pending_upscales(store, cache, now)
    state.update(total=len(todo) + done, done=done, failed=state.get("failed", 0), running=True, waiting=False, current=None)
    for owner, name, kind, (w, h) in todo[:batch]:
        if stop and stop():
            break
        if busy_fn():
            state["waiting"] = True      # interactive upscales first; the next pass continues
            break
        s = UPSCALE_TARGET / max(w, h)
        state["current"] = f"{owner}/{name}"
        try:
            produced = upscale_fn(cache.path(owner, name), kind, (w, h), (round(w * s), round(h * s)))
            ext = os.path.splitext(produced)[1].lower() or ".webp"
            dest = os.path.join(cache.dir(owner), f"{name.rsplit('.', 1)[0]}.up{ext}")
            shutil.move(produced, dest + ".tmp")
            os.replace(dest + ".tmp", dest)
            state["done"] += 1
        except Exception as exc:
            store.mark_upscale_failed(f"{owner}/{name}", now)
            state["failed"] = state.get("failed", 0) + 1
            state["error"] = str(exc)[:200]
        sleep(pause)
    state.update(running=False, current=None)
    return state


# --------------------------------------------------------------- overlay ----

ART_ROUTE = "/api/watch/art/"


def _art_url(owner, name):
    return f"{ART_ROUTE}{owner}/{name}" if name else None


def _merge_common(obj, rec, owner):
    art = dict(obj.get("art") or {})
    for slot in ("poster", "backdrop", "logo", "banner"):
        u = _art_url(owner, (rec.get("art") or {}).get(slot))
        if u:
            art[slot + "_url"] = u
    obj["art"] = art
    if not obj.get("plot") and rec.get("plot"):
        obj["plot"] = rec["plot"]
    if not obj.get("genres") and rec.get("genres"):
        obj["genres"] = list(rec["genres"])
    imdb, tmdb = rec.get("rating_imdb"), rec.get("rating_tmdb")
    if imdb or tmdb:
        obj["rating"] = imdb or tmdb
        obj["ratings"] = {"imdb": imdb, "imdb_votes": rec.get("votes_imdb"), "tmdb": tmdb,
                          "tmdb_votes": rec.get("votes_tmdb")}
    if rec.get("cast"):
        obj["cast"] = [{"name": c["name"], "role": c.get("role"), "voice": bool(c.get("voice")),
                        **({"photo": _art_url(owner, c["photo"])} if c.get("photo") else {})}
                       for c in rec["cast"]]
    ext = dict(obj.get("external") or {})
    ext["tmdb"] = rec.get("tmdb_id")
    if rec.get("imdb_id"):
        ext["imdb"] = rec["imdb_id"]
    obj["external"] = ext
    obj["languages"] = rec.get("languages") or {}
    if rec.get("tagline"):
        obj["tagline"] = rec["tagline"]
    obj["tmdb"] = {"id": rec.get("tmdb_id"), "type": rec.get("type"), "title": rec.get("title"),
                   "year": rec.get("year"), "matched": rec.get("matched")}
    if not obj.get("year") and rec.get("year"):
        obj["year"] = rec["year"]


def overlay(view, store):
    """A copy of a for_viewer() view with the records merged in; only the
    shows and items that have a record are copied."""
    recs = store.records()
    if not recs:
        return view
    out = dict(view)
    shows, items = dict(view["shows"]), dict(view["items"])
    for sid, s in view["shows"].items():
        rec = recs.get(sid)
        if not rec:
            continue
        s2 = dict(s)
        _merge_common(s2, rec, sid)
        counts = rec.get("tmdb_seasons") or {}
        fc = file_counts([(view["items"][i].get("season"), view["items"][i].get("episode"))
                          for season in s["seasons"] for i in season["items"] if i in view["items"]])
        seasons = []
        for season in s["seasons"]:
            sm = (rec.get("seasons") or {}).get(str(season["season"])) or {}
            sn = dict(season)
            if sm.get("poster"):
                sn["poster_url"] = _art_url(sid, sm["poster"])
            if sm.get("plot"):
                sn["plot"] = sm["plot"]
            seasons.append(sn)
            for iid in season["items"]:
                it = view["items"].get(iid)
                if not it:
                    continue
                m = map_episode(counts, it.get("season"), it.get("episode"), fc)
                ep = (rec.get("episodes") or {}).get(key(*m)) if m else None
                if not ep:
                    continue
                it2 = dict(it)
                art = dict(it.get("art") or {})
                if ep.get("still"):
                    art["thumb_url"] = _art_url(sid, ep["still"])
                it2["art"] = art
                if not it2.get("plot") and ep.get("plot"):
                    it2["plot"] = ep["plot"]
                if not it2.get("title") and ep.get("name"):
                    it2["title"] = ep["name"]
                if ep.get("name"):
                    it2["ep_name"] = ep["name"]
                if ep.get("air_date"):
                    it2["air_date"] = ep["air_date"]
                if ep.get("runtime"):
                    it2["runtime_min"] = ep["runtime"]
                items[iid] = it2
        s2["seasons"] = seasons
        shows[sid] = s2
    for iid, it in view["items"].items():
        rec = recs.get(iid)
        if rec and it.get("kind") == "movie":
            it2 = dict(it)
            _merge_common(it2, rec, iid)
            items[iid] = it2
    out["shows"], out["items"] = shows, items
    return out


def summary(store, catalog):
    """Counts for the settings card: how many shows/movies are matched."""
    recs, misses = store.records(), store.misses()
    tg = targets(catalog) if catalog else []
    ids = {t[0] for t in tg}
    return {"total": len(tg), "matched": sum(1 for i in ids if i in recs),
            "unmatched": sum(1 for i in ids if i not in recs and i in misses),
            "pending": sum(1 for i in ids if i not in recs and i not in misses)}


def mask(secret):
    s = secret or ""
    if not s:
        return ""
    return s[:3] + "•" * 8 + s[-3:] if len(s) > 10 else "•" * 8
