"""Compact copy of the library's face embeddings, for searching all of them at once.

The AI index keeps each embedding (2 KB) in its own row of a database of many gigabytes, next
to boxes and frame numbers. Comparing one face with every other means reading all those rows,
which takes minutes on a hard disk. This copy holds only the numbers, one byte each, in one
file that is read from start to end: about 0.5 GB for a million faces. It is read in pieces
and never kept in the process; the system's file cache keeps it warm while there is room.

The database stays the truth. sync() compares its list of faces (an index-only read) with the
copy and fetches only what is new. Faces on video frames are listed but not copied, because
the search by image compares pictures.
"""
from __future__ import annotations
import glob, hashlib, os, threading, time
import numpy as np

DIM = 512
READ_ROWS = 16384             # rows compared at a time: 8 MB as bytes, 32 MB as floats
FETCH = 1000                  # faces per database read
COMPACT_MIN = 20000           # dropped rows before the file is rewritten ...
COMPACT_SHARE = .3            # ... and their share of it


def pack(vectors):
    """(int8 rows, float32 factor per row): row * factor is the unit vector, to about 0.002 in a score."""
    v = np.asarray(vectors, dtype=np.float32).reshape(-1, DIM)
    peak = np.abs(v).max(axis=1, keepdims=True)
    q = np.rint(v / np.maximum(peak, 1e-12) * 127).astype(np.int8)
    norm = np.linalg.norm(q.astype(np.float32), axis=1)
    return q, (1 / np.maximum(norm, 1e-12)).astype(np.float32)


class FaceVectors:
    def __init__(self, folder, connect):
        self.folder = folder; self.connect = connect
        self.lock = threading.Lock()          # the arrays below, replaced as a whole
        self.sync_lock = threading.Lock()     # one sync at a time
        self.synced = threading.Event(); self.error = None
        self.state = None                     # (file, face ids, media ids, factors); -1 = dropped row
        self.skipped = (np.zeros(0, np.int64), np.zeros(0, np.int64))   # known, nothing to compare
        self.tail = ''                        # fingerprint of the file with the highest face number

    # -- files ---------------------------------------------------------------
    def _meta(self): return os.path.join(self.folder, 'face_vectors.npz')

    def _load(self):
        try:
            with np.load(self._meta(), allow_pickle=False) as z:
                name = str(z['vectors']); ids, media, factor = z['ids'], z['media'], z['factor']
                skipped = (z['skip_ids'], z['skip_media']); tail = str(z['tail'])
            path = os.path.join(self.folder, os.path.basename(name))
            if not len(ids) == len(media) == len(factor) or os.path.getsize(path) < len(ids) * DIM:
                raise ValueError('the copy is incomplete')
            self.tail = tail
        except Exception:                     # missing, cut short or damaged: built again
            return None, (np.zeros(0, np.int64), np.zeros(0, np.int64))
        return (path, ids, media, factor), skipped

    def _save(self, state, skipped):
        temp = self._meta() + '.tmp'
        with open(temp, 'wb') as fh:
            np.savez(fh, vectors=os.path.basename(state[0]), ids=state[1], media=state[2], factor=state[3],
                     skip_ids=skipped[0], skip_media=skipped[1], tail=self.tail)
            fh.flush(); os.fsync(fh.fileno())
        os.replace(temp, self._meta())
        for old in glob.glob(os.path.join(self.folder, 'face_vectors.*.i8')):
            if os.path.basename(old) != os.path.basename(state[0]):
                try: os.remove(old)
                except OSError: pass          # still being read (Windows): goes next time

    # -- keeping up with the database ----------------------------------------
    def _listed(self, conn):
        ids, media = [], []
        cur = conn.execute('SELECT id,media_id FROM faces INDEXED BY faces_media')
        while True:
            rows = cur.fetchmany(20000)
            if not rows: break
            part = np.array([tuple(r) for r in rows], dtype=np.int64)
            ids.append(part[:, 0]); media.append(part[:, 1])
        if not ids: return np.zeros(0, np.int64), np.zeros(0, np.int64)
        ids, media = np.concatenate(ids), np.concatenate(media)
        order = np.argsort(ids)
        return ids[order], media[order]

    @staticmethod
    def _tail(conn, media_id):
        h = hashlib.sha256(str(media_id).encode())
        for row in conn.execute('SELECT id,embedding FROM faces WHERE media_id=? ORDER BY id', (int(media_id),)):
            h.update(b'%d:' % row[0] + (row[1] or b''))
        return h.hexdigest()

    @staticmethod
    def _present(ids, media, all_ids, all_media):
        """Which of (ids, media) the database still lists."""
        if not len(all_ids): return np.zeros(len(ids), bool)
        at = np.searchsorted(all_ids, ids).clip(0, len(all_ids) - 1)
        return (all_ids[at] == ids) & (all_media[at] == media)

    def sync(self):
        """Brings the copy up to date. False when another thread is already doing it."""
        if not self.sync_lock.acquire(False): return False
        try:
            self._sync(); self.error = None
            return True
        except Exception as e:
            self.error = str(e)[:160]; raise
        finally:
            self.sync_lock.release(); self.synced.set()

    def _sync(self):
        os.makedirs(self.folder, exist_ok=True)
        conn = self.connect(); state, skipped = self.state, self.skipped
        if state is None: state, skipped = self._load()
        if state is not None:
            with self.lock: self.state, self.skipped = state, skipped   # usable while it catches up
        else:
            state = (os.path.join(self.folder, 'face_vectors.%d.i8' % time.time_ns()),
                     np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0, np.float32))
        path, ids, media, factor = state
        all_ids, all_media = self._listed(conn)
        keep = self._present(ids, media, all_ids, all_media)
        keep_skip = self._present(skipped[0], skipped[1], all_ids, all_media)
        # sqlite hands the highest face numbers out again once they are deleted: a file whose
        # faces were the last ones and were found anew has the same numbers for other values.
        top = max([int(a.max()) for a in (ids, skipped[0]) if len(a)], default=None)
        if top is not None:
            last = np.concatenate([media[ids == top], skipped[1][skipped[0] == top]])
            if self._tail(conn, last[0]) == self.tail: last = last[:0]     # untouched
            keep &= ~np.isin(media, last); keep_skip &= ~np.isin(skipped[1], last)
        known = np.concatenate([ids[keep], skipped[0][keep_skip]])
        missing = all_ids[~np.isin(all_ids, known)]
        dropped = int((~keep & (ids >= 0)).sum())
        if not len(missing) and not dropped and keep_skip.all() and self.state is not None: return
        ids = np.where(keep, ids, -1); media = np.where(keep, media, -1)
        new_ids, new_media, new_factor = [ids], [media], [factor]
        skip_ids, skip_media = [skipped[0][keep_skip]], [skipped[1][keep_skip]]
        with open(path, 'r+b' if os.path.exists(path) else 'w+b') as fh:
            fh.seek(len(ids) * DIM)           # over whatever an interrupted run left behind
            for start in range(0, len(missing), FETCH):
                want = missing[start:start + FETCH]; low, high = int(want[0]), int(want[-1])
                sql = 'SELECT id,media_id,embedding,frame_ts FROM faces WHERE id '
                if high - low < 4 * len(want): rows = conn.execute(sql + 'BETWEEN ? AND ?', (low, high)).fetchall()
                else: rows = conn.execute(sql + 'IN (%s)' % ','.join(map(str, want.tolist()))).fetchall()
                wanted = set(want.tolist()); take, vectors = [], []
                for row in rows:
                    if row[0] not in wanted: continue
                    v = np.frombuffer(row[2], '<f4') if row[2] and len(row[2]) == DIM * 4 and row[3] is None else None
                    if v is None or not np.isfinite(v).all() or np.linalg.norm(v) < 1e-8:
                        skip_ids.append(np.array([row[0]], np.int64)); skip_media.append(np.array([row[1]], np.int64))
                    else: take.append((row[0], row[1])); vectors.append(v)
                if take:
                    packed, scale = pack(np.stack(vectors)); fh.write(packed.tobytes())
                    pairs = np.array(take, np.int64)
                    new_ids.append(pairs[:, 0]); new_media.append(pairs[:, 1]); new_factor.append(scale)
                if len(missing) > FETCH: time.sleep(.01)   # a first build must not hold up the server
            fh.flush(); os.fsync(fh.fileno())
        state = (path, np.concatenate(new_ids), np.concatenate(new_media), np.concatenate(new_factor))
        skipped = (np.concatenate(skip_ids), np.concatenate(skip_media))
        dead = int((state[1] < 0).sum())
        if dead > COMPACT_MIN and dead > COMPACT_SHARE * len(state[1]): state = self._compact(state)
        self.tail = self._tail(conn, all_media[-1]) if len(all_media) else ''
        self._save(state, skipped)
        with self.lock: self.state, self.skipped = state, skipped

    def _compact(self, state):
        path = os.path.join(self.folder, 'face_vectors.%d.i8' % time.time_ns())
        with open(path, 'wb') as out:
            for start, rows in self._read(state): out.write(rows[state[1][start:start + len(rows)] >= 0].tobytes())
            out.flush(); os.fsync(out.fileno())
        live = state[1] >= 0
        return path, state[1][live], state[2][live], state[3][live]

    # -- searching -----------------------------------------------------------
    @staticmethod
    def _read(state):
        total = len(state[1]); buffer = bytearray(READ_ROWS * DIM)
        with open(state[0], 'rb', buffering=0) as fh:
            start = 0
            while start < total:
                size = min(READ_ROWS, total - start) * DIM; view = memoryview(buffer)[:size]; got = 0
                while got < size:
                    n = fh.readinto(view[got:])
                    if not n: raise OSError('the copy of the face data is cut short')
                    got += n
                yield start, np.frombuffer(view, np.int8).reshape(-1, DIM)
                start += size // DIM

    def matches(self, query, same=(), floor=.55):
        """{media id: best likeness} of pictures with a face at least `floor` like one of the
        unit vectors in `query`. Face numbers in `same` are known to be that person: .99."""
        with self.lock: state = self.state
        if state is None: return None
        query = np.asarray(query, np.float32).reshape(-1, DIM).T
        best = np.empty(len(state[1]), np.float32)
        for start, rows in self._read(state):
            best[start:start + len(rows)] = (rows.astype(np.float32) @ query).max(axis=1)
        best *= state[3]
        if len(same): best = np.where(np.isin(state[1], np.asarray(same, np.int64)), np.maximum(best, .99), best)
        found = {}
        for i in np.nonzero((best >= floor) & (state[1] >= 0))[0]:
            m = int(state[2][i]); found[m] = max(found.get(m, -1.), float(best[i]))
        return found
