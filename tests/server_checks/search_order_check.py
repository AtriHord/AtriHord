"""Word search in the AI index: every match is there (no limit before the filters), most relevant
first, name hits before them; new, trashed and hidden files; the table behind it across index builds.

Synthetic library of 13,000 files.   venv/bin/python search_order_check.py <server.py>
"""
import ast
import os
import shutil
import sys
import tempfile
import threading
import time

BASE = os.environ.get("ATRIHORD_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER = sys.argv[1]
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(SERVER)))
tmp = tempfile.mkdtemp(prefix="search_order_check_")
os.environ["MEDIA_AI_DIR"] = os.path.join(tmp, "ai")
os.makedirs(os.environ["MEDIA_AI_DIR"])
import media_ai                     # noqa: E402

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + label + (f"  ({detail})" if detail != "" and not cond else ""), flush=True)


tree = ast.parse(open(SERVER, encoding="utf-8").read())
defs, ns = {}, {"__name__": "harness", "__file__": os.path.join(BASE, "server.py")}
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


def names_in(code):
    out = set(code.co_names)
    for const in code.co_consts:
        if hasattr(const, "co_names"):
            out |= names_in(const)
    return out


def load(name, seen=None):
    """Runs one definition of server.py after everything it names."""
    seen = set() if seen is None else seen
    if name in ns or name in seen or name not in defs:
        return ns.get(name)
    seen.add(name)
    code = compile(ast.Module(body=[defs[name]], type_ignores=[]), SERVER, "exec")
    for used in names_in(code):
        load(used, seen)
    exec(code, ns)
    return ns[name]


ns.update(BASE_DIR=tmp, DEFAULT_ROOT_ID="a", app=__import__("flask").Flask("check"))
visible = {"ids": ["a", "b"]}
ns["require_admin"] = lambda f: f
ns["get_authenticated_user"] = lambda: {"username": "ann", "role": "admin"}
ns["roots_for_user"] = lambda user: [{"id": r} for r in visible["ids"]]
ns["attach_media_dimensions"] = lambda *a, **k: None
ns["attach_favorites"] = lambda entries, user: entries
ns["build_entries_for"] = lambda rows: [{"root": r[0], "path": r[1], "name": r[1].rsplit("/", 1)[-1]} for r in rows]

conn = media_ai.connect(tmp)
rows = [("a", "clips", True), ("a", "dance_folder", True)]


def add(root, path, caption, trashed=None, indexed=True):
    mid = conn.execute("INSERT INTO media(root,path,size,kind,caption,trashed) VALUES(?,?,1,'image',?,?)",
                       (root, path, caption, trashed)).lastrowid
    if indexed:
        rows.append((root, path, False))
    return mid


# 9,000 pictures where the word is prominent, 4,000 videos where it is one of many words.
for i in range(9000):
    add("a", f"p/{i:05d}.jpg", "dance dance")
for i in range(4000):
    add("b" if i % 4 == 0 else "a", f"clips/long/way/down/{i:05d}.mp4", "a woman in a hall with many other people who dance there")
best = add("a", "clips/long/way/down/further/still/than/all/others/best.mp4", "dance")
add("a", "p/gone.mp4", "dance", trashed=1.0, indexed=False)
add("a", "p/not_on_disk.mp4", "dance", indexed=False)
add("a", "p/dance.jpg", "nothing of the kind")
conn.commit()
index = {"rows": rows}
ns["get_media_index"] = lambda: index["rows"]


def search(q, mode="context", kind="", offset=0, limit=100):
    with ns["app"].test_request_context(f"/api/media/search?q={q}&mode={mode}&kind={kind}&offset={offset}&limit={limit}"):
        data = load("search_media")().get_json()
    return data, [i["path"] for i in data["items"]]


try:
    data, page = search("dance", kind="video")
    check("every video with the word is there, not only those among the best 5,000 matches", data["total"] == 4001, data["total"])
    check("the most relevant one first, however long its path", page and page[0].endswith("best.mp4"), page[:1])
    data, page = search("dance")
    check("without a filter: all matches", data["total"] == 13001, data["total"])
    check("neither trashed files nor files that are not on the disk", not {"p/gone.mp4", "p/not_on_disk.mp4"} & set(page))
    everything = []
    while len(everything) < 4001:
        got = search("dance", kind="video", offset=len(everything))[1]
        if not got:
            break
        everything += got
    check("paging walks through all of them, each once", len(everything) == len(set(everything)) == 4001, len(everything))
    data, page = search("dance", mode="all")
    check("in All, what the name says comes first: folder and file", set(page[:2]) == {"dance_folder", "p/dance.jpg"}, page[:3])
    check("... then the content, and nothing twice", data["total"] == 13003 and page[2] == "p/00000.jpg" and len(set(page)) == len(page), (data["total"], page[:4]))
    visible["ids"] = ["b"]
    data, page = search("dance")
    check("a viewer who may see one library gets that one's files only", data["total"] == 1000, data["total"])
    visible["ids"] = ["a", "b"]
    data, page = search("woman hall")
    check("several words must all match", data["total"] == 4000, data["total"])
    check("no match: nothing", search("zebra")[0]["total"] == 0)

    order = ns.get("search_order_service") and ns["search_order_service"]()
    if order:
        mid = add("a", "clips/new.mp4", "zeppelin")
        conn.commit()
        order.recent.clear()
        first = order.table
        check("a file newer than table and library index is not shown yet", first.positions([mid], conn).tolist() == [])
        index["rows"] = list(rows)                  # a new walk of the library
        search("zeppelin")
        for _ in range(500):
            if order.table is not first:
                break
            time.sleep(.01)
        check("a new library index gets a table of its own, made behind the search", order.table.rows is index["rows"])
        check("... and the new file is in it", search("zeppelin")[1] == ["clips/new.mp4"])
        late = conn.execute("INSERT INTO media(root,path,size,kind,caption) VALUES('a','clips/late.mp4',1,'video','airship')").lastrowid
        conn.commit()
        index["rows"] = index["rows"] + [("a", "clips/late.mp4", False)]
        search("airship")
        for _ in range(500):
            if not order.building:
                break
            time.sleep(.01)
        order.table.max_id = late - 1               # as if it had been indexed after the table
        order.recent.clear()
        check("an id the table does not know is looked up", search("airship")[1] == ["clips/late.mp4"])
        found = []
        threads = [threading.Thread(target=lambda: found.append(len(order.rows(index["rows"], ("x", "y"), lambda: [late]))))
                   for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        check("searches at the same time get the same answer", found == [1] * 8, found)
finally:
    conn.close()
    shutil.rmtree(tmp, ignore_errors=True)
print("ALL PASS" if ok else "SOME CHECKS FAILED")
sys.exit(0 if ok else 1)
