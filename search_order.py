"""Every match of a word search in the AI index, most relevant first.

The word index answers with media ids, and turning an id into its file used to mean
reading the file's row, captions and all, off a hard disk. So a search stopped at its best
5,000 matches - before the filters: "girl" with Videos showed 1,700 of 29,000 videos.

Order keeps one number per id instead: where the file is in the search index's rows
(server.py get_media_index). (root, path) pairs are compared by their 64-bit hash, so
the table is about 25 MB for 1.5 million files and is built in some seconds from an SQLite
index alone. It belongs to one build of the rows; while the table for newer rows is being
made, the last one answers, together with the rows it was made for.
"""
import threading
import time

import numpy as np

NEW_IDS_MAX = 5000      # files indexed after the table was built, looked up one by one
KEEP = 4                # searches remembered: every further page asks for the same one
KEEP_S = 60


class Table:
    def __init__(self, rows, conn):
        self.rows = rows
        hashes = np.fromiter((hash((r[0], r[1])) for r in rows), np.int64, len(rows))
        self.order = np.argsort(hashes, kind="stable").astype(np.int32)
        self.hashes = hashes[self.order]
        # Read first: whatever is added during the scan counts as new (positions()).
        self.max_id = int(conn.execute("SELECT COALESCE(MAX(id), 0) FROM media").fetchone()[0])
        trashed = {r[0] for r in conn.execute("SELECT id FROM media WHERE trashed IS NOT NULL")}
        ids, keys = [], []
        for media_id, root, path in conn.execute("SELECT id, root, path FROM media"):
            if media_id <= self.max_id and media_id not in trashed:
                ids.append(media_id)
                keys.append(hash((root, path)))
        ids = np.array(ids, np.int64)
        self.where = np.full(self.max_id + 1, -1, np.int32)
        if len(ids):
            self.where[ids] = self.find(np.array(keys, np.int64))

    def find(self, keys):
        """The row number of each hash, -1 for a file the rows do not have."""
        if not len(self.hashes) or not len(keys):
            return np.full(len(keys), -1, np.int32)
        at = np.minimum(np.searchsorted(self.hashes, keys), len(self.hashes) - 1)
        return np.where(self.hashes[at] == keys, self.order[at], -1).astype(np.int32)

    def positions(self, ids, conn):
        """Row numbers of the media ids, in their order; ids without a row are left out."""
        ids = np.asarray(ids, np.int64)
        out = np.full(len(ids), -1, np.int32)
        known = ids <= self.max_id
        out[known] = self.where[ids[known]]
        new = np.flatnonzero(~known)[:NEW_IDS_MAX]
        for i in new:
            row = conn.execute("SELECT root, path FROM media WHERE id = ? AND trashed IS NULL",
                               (int(ids[i]),)).fetchone()
            if row is not None:
                out[i] = self.of_paths([(row[0], row[1])])[0]
        return out[out >= 0]

    def of_paths(self, pairs):
        return self.find(np.array([hash((r, p)) for r, p in pairs], np.int64))


class Order:
    def __init__(self, connect):
        self.connect = connect
        self.lock = threading.Lock()
        self.build_lock = threading.Lock()
        self.table = None
        self.building = False
        self.recent = {}            # key -> (time, table, positions)

    def _build(self, rows):
        with self.build_lock:
            table = self.table
            if table is None or table.rows is not rows:
                t0 = time.time()
                table = Table(rows, self.connect())
                with self.lock:
                    self.table = table
                    self.recent.clear()
                print(f"[Info] search order: {len(rows)} rows in {time.time() - t0:.1f}s", flush=True)
            return table

    def _refresh(self, rows):
        try:
            self._build(rows)
        except Exception as exc:
            print(f"[Warning] search order not rebuilt: {exc}", flush=True)
        finally:
            with self.lock:
                self.building = False

    def table_for(self, rows):
        """The table of these rows, or the last one while theirs is made behind it. Only
        the very first caller waits."""
        with self.lock:
            table = self.table
            if table is not None and table.rows is rows:
                return table
            start = table is not None and not self.building
            if start:
                self.building = True
        if table is None:
            return self._build(rows)
        if start:
            threading.Thread(target=self._refresh, args=(rows,), daemon=True, name="search-order").start()
        return table

    def rows(self, index_rows, key, ranked_ids, more_paths=None):
        """The index rows of a search, best first.

        ranked_ids() gives the media ids in order; more_paths(count) further (root, path)
        pairs to append. Both are asked once per `key` and KEEP_S."""
        table = self.table_for(index_rows)
        with self.lock:
            hit = self.recent.get(key)
        if hit and hit[1] is table and time.time() - hit[0] < KEEP_S:
            found = hit[2]
        else:
            ids = ranked_ids()
            found = table.positions(ids, self.connect())
            extra = more_paths(len(ids)) if more_paths else None
            if extra:
                extra = table.of_paths(extra)
                have = set(found.tolist())
                extra = [p for p in dict.fromkeys(extra.tolist()) if p >= 0 and p not in have]
                found = np.concatenate([found, np.array(extra, np.int32)])
            with self.lock:
                self.recent.pop(key, None)
                self.recent[key] = (time.time(), table, found)
                while len(self.recent) > KEEP:
                    del self.recent[next(iter(self.recent))]
        rows = table.rows
        return [rows[i] for i in found.tolist()]
