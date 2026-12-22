"""Genre categories for the music page's search: the 100-odd
styles the genre model names, grouped into 6-15 categories that mean
something to a listener ("House / Electro House", "Soundtrack / Score"), so
a search can say "Category: Bass music" instead of ticking nine styles.

DERIVED, not typed in: the styles are clustered by where their songs sit on
the genre map (genre_map.py's 3D layout, which keeps the neighbourhoods the
model hears), so what lies next to each other on the map shares a category,
whatever Discogs' own parent genres say (79 % of the library is "Electronic").
Method: agglomerative clustering, Ward linkage, of the styles' centres, each
weighted by its number of songs - a style of three songs cannot pull a
cluster away from the big ones. The cut gives about 1.35 * sqrt(styles) clusters, within 6..15, so a library of three genres gets six categories and
a wide one fifteen.

STABLE across rebuilds: the map is warm-started, so styles move little, but
a clustering still reshuffles a border style now and then. build() takes the
previous result and gives each new cluster the id and name of the old
category it overlaps most (by songs), when that overlap is at least half of
the new cluster; a name is recomputed only for a cluster that has no
predecessor. Ids ("c1", "c2", ...) are never reused, so a saved search or
radio that names one keeps meaning the same thing.

Needs numpy only.
"""
import json
import os
import time

import numpy as np

VERSION = 1
FILE_NAME = "genre_categories.json"
MIN_CATEGORIES, MAX_CATEGORIES = 6, 15
K_FACTOR = 1.35             # categories ~ K_FACTOR * sqrt(styles)
NAME_STYLES = 2             # styles in a category's name
NAME_SHARE = 0.15           # a second style joins the name only when it holds this share of the category's songs
MIN_TRACKS = 1              # a style needs this many songs (as top style) to be clustered at all
KEEP_OVERLAP = 0.5          # share of a new cluster a predecessor must cover to hand over its id


def short(style):
    """'Electronic---Deep House' -> 'Deep House' (what the page calls a style)."""
    return style.split("---")[-1]


def style_centres(data):
    """(names, centres (n, 3), weights (n,)) of the styles that are some song's
    top style: the song-count-weighted mean of those songs' 3D positions."""
    styles = data.get("styles") or []
    sums, counts = {}, {}
    for t in data.get("tracks", []):
        if not t.get("s") or not t.get("p3"):
            continue
        idx = t["s"][0][0]
        sums[idx] = sums.get(idx, 0.0) + np.asarray(t["p3"], dtype=float)
        counts[idx] = counts.get(idx, 0) + 1
    keep = sorted(i for i, n in counts.items() if n >= MIN_TRACKS)
    names = [styles[i] for i in keep]
    centres = np.array([sums[i] / counts[i] for i in keep]) if keep else np.zeros((0, 3))
    weights = np.array([counts[i] for i in keep], dtype=float)
    return names, centres, weights


def ward(centres, weights):
    """Weighted Ward merges: [(a, b, cost)] with clusters numbered n, n+1, ...
    in merge order. O(n^3) on ~150 styles: milliseconds."""
    n = len(centres)
    pos = {i: centres[i].astype(float) for i in range(n)}
    mass = {i: float(weights[i]) for i in range(n)}
    alive = set(range(n))
    out = []
    nxt = n
    while len(alive) > 1:
        best = None
        ids = sorted(alive)
        for ai, a in enumerate(ids):
            for b in ids[ai + 1:]:
                d = pos[a] - pos[b]
                cost = mass[a] * mass[b] / (mass[a] + mass[b]) * float(d @ d)
                if best is None or cost < best[0]:
                    best = (cost, a, b)
        cost, a, b = best
        m = mass[a] + mass[b]
        pos[nxt] = (pos[a] * mass[a] + pos[b] * mass[b]) / m
        mass[nxt] = m
        alive -= {a, b}
        alive.add(nxt)
        out.append((a, b, cost))
        nxt += 1
    return out


def choose_k(n, lo=MIN_CATEGORIES, hi=MAX_CATEGORIES):
    """How many categories for n styles: about 1.35 * sqrt(n), inside lo..hi
    (130 styles: 15). Tried first: the cut where the merge cost jumps most -
    on the real library that moved between 7 and 11 on a hair's noise in the
    song positions, and a count that wobbles renames every category. Plain
    sqrt(n) (11 here) left four buckets of 800-1000 songs, one of them
    "Ambient / Soundtrack / Score"; the factor splits those without
    fragmenting the small styles."""
    return max(1, min(n, max(lo, min(hi, int(round(K_FACTOR * n ** 0.5))))))


def cut(merges, n, k):
    """Cluster number (0..k-1) of each of the n leaves after merges until k clusters are left."""
    parent = list(range(n + len(merges)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for step, (a, b, _cost) in enumerate(merges[:n - k]):
        parent[a] = parent[b] = n + step
    roots = {}
    return [roots.setdefault(find(i), len(roots)) for i in range(n)]


def category_name(members, counts):
    """The names of the NAME_STYLES biggest member styles, 'House / Electro House'
    - the second only when it is a real part of the category (NAME_SHARE of
    its songs), so a category of 564 Electro House and three Italodance is
    just 'Electro House'."""
    total = sum(counts[s] for s in members) or 1
    top = sorted(members, key=lambda s: (-counts[s], s))
    top = top[:1] + [s for s in top[1:NAME_STYLES] if counts[s] / total >= NAME_SHARE]
    seen, out = set(), []
    for s in top:
        n = short(s)
        if n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return " / ".join(out)


def build(data, previous=None):
    """The categories of a genre map (genre_map.py's map): {version, built,
    categories: [{id, name, styles: [full style], count}], style_category:
    {full style: id}, next_id}. Songs per category count top styles only."""
    names, centres, weights = style_centres(data)
    previous = previous if previous and previous.get("version") == VERSION else None
    next_id = (previous or {}).get("next_id", 1)
    if not names:
        return {"version": VERSION, "built": time.time(), "categories": [], "style_category": {},
                "next_id": next_id}
    counts = {n: int(w) for n, w in zip(names, weights)}
    if len(names) == 1:
        groups = [list(range(1))]
    else:
        merges = ward(centres, weights)
        k = choose_k(len(names))
        label = cut(merges, len(names), k)
        groups = [[i for i, g in enumerate(label) if g == c] for c in range(max(label) + 1)]
    clusters = [[names[i] for i in g] for g in groups]
    old = {c["id"]: c for c in (previous or {}).get("categories", [])}
    # Each old category is offered to the new cluster it shares the most songs with.
    pairs = []
    for ci, members in enumerate(clusters):
        total = sum(counts[s] for s in members) or 1
        for oid, oc in old.items():
            shared = sum(counts[s] for s in members if s in set(oc["styles"]))
            if shared and shared / total >= KEEP_OVERLAP:
                pairs.append((shared, ci, oid))
    pairs.sort(reverse=True)
    given, used = {}, set()
    for _shared, ci, oid in pairs:
        if ci not in given and oid not in used:
            given[ci] = oid
            used.add(oid)
    cats = []
    for ci, members in enumerate(clusters):
        if ci in given:
            cid, name = given[ci], old[given[ci]]["name"]
            fresh = category_name(members, counts)
            # The old name stays while it still describes the category (every style it names is
            # still a member and the first is still the biggest); a split-off or reshaped one is renamed.
            shorts = {short(m) for m in members}
            first = fresh.split(" / ")[0]
            if not (name.split(" / ")[0] == first and all(part.split(" (")[0] in shorts for part in name.split(" / "))):
                name = fresh
        else:
            cid, name = "c%d" % next_id, category_name(members, counts)
            next_id += 1
        cats.append({"id": cid, "name": name, "styles": sorted(members),
                     "count": sum(counts[s] for s in members)})
    # Two categories may not share a name (a sibling listed twice would be unreadable).
    taken = {}
    for c in sorted(cats, key=lambda c: -c["count"]):
        base = c["name"]
        if base in taken:
            c["name"] = "%s (%s)" % (base, short(max(c["styles"], key=lambda s: counts[s])))
        taken[c["name"]] = True
    cats.sort(key=lambda c: -c["count"])
    return {"version": VERSION, "built": time.time(), "categories": cats,
            "style_category": {s: c["id"] for c in cats for s in c["styles"]}, "next_id": next_id,
            "map_built": data.get("built"), "map_count": data.get("count")}


def path_of(base_dir):
    return os.path.join(base_dir, FILE_NAME)


def load(base_dir):
    try:
        with open(path_of(base_dir), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if data.get("version") == VERSION else None
    except (OSError, ValueError):
        return None


def save(base_dir, result):
    tmp = path_of(base_dir) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path_of(base_dir))


def lookup(result):
    """{short style name: category id} - the page's genre names carry no parent
    ('Phonk', not 'Electronic---Phonk'). A name two parents share goes to the
    category holding more of it, which build() has no way to say, so the
    first (biggest) category listing it wins."""
    out = {}
    for c in (result or {}).get("categories", []):
        for s in c["styles"]:
            out.setdefault(short(s), c["id"])
    return out
