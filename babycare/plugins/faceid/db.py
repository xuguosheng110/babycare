"""Local face DB (sqlite, board only). persons / templates / role_events /
panel_audit. Features are float32 blobs; thumbs are small JPEGs."""
import os
import sqlite3
import threading
import time

import numpy as np

ROLES = (
    'baby', 'dad', 'mom',
    'grandma_maternal', 'grandpa_maternal',
    'grandma_paternal', 'grandpa_paternal',
    'nanny', 'parent', 'adult',
)
ROLE_LABEL = {
    'baby': '宝宝',
    'dad': '爸爸',
    'mom': '妈妈',
    'grandma_maternal': '外婆',
    'grandpa_maternal': '外公',
    'grandma_paternal': '奶奶',
    'grandpa_paternal': '爷爷',
    'nanny': '月嫂/保姆',
    'parent': '家长',
    'adult': '其他成人',
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS persons(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL,
  consent INTEGER NOT NULL DEFAULT 0, note TEXT DEFAULT '', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS templates(
  id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  feat BLOB NOT NULL, quality REAL, source TEXT, thumb BLOB, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS role_events(
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, kind TEXT NOT NULL, person_id INTEGER,
  role TEXT, sim REAL, hits INTEGER, box TEXT);
CREATE INDEX IF NOT EXISTS role_events_ts ON role_events(ts);
CREATE TABLE IF NOT EXISTS panel_audit(
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, ip TEXT, action TEXT NOT NULL, detail TEXT);
"""


class FaceDB:
    def __init__(self, path):
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, mode=0o700, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except PermissionError:
            pass
        new = not os.path.exists(path)
        self.c = sqlite3.connect(path, check_same_thread=False, timeout=5)
        if new:
            os.chmod(path, 0o600)
            st = os.stat(d)
            if hasattr(os, 'geteuid') and os.geteuid() == 0 and st.st_uid != 0:      # panel (root) creates, gate (babycare) writes
                os.chown(path, st.st_uid, st.st_gid)
        self.c.execute('PRAGMA foreign_keys=ON')
        # Rollback journal (not WAL): no persistent -wal/-shm files that would be
        # owned by whichever process (root panel / babycare gate) opened first.
        self.c.execute('PRAGMA journal_mode=DELETE')
        self.c.executescript(SCHEMA)
        self.lock = threading.RLock()
        self._cache = None
        self._data_ver = None

    # persons
    def add_person(self, name, role, consent=False, note=''):
        if role not in ROLES:
            raise ValueError('role must be one of %s' % (ROLES,))
        if not name or len(name) > 64:
            raise ValueError('bad name')
        with self.lock, self.c:
            cur = self.c.execute('INSERT INTO persons(name,role,consent,note,created) VALUES(?,?,?,?,?)',
                                 (name, role, int(bool(consent)), note, time.time()))
        return cur.lastrowid

    def update_person(self, pid, **kw):
        allowed = {k: v for k, v in kw.items() if k in ('name', 'role', 'consent', 'note')}
        if 'role' in allowed and allowed['role'] not in ROLES:
            raise ValueError('bad role')
        if not allowed:
            return
        with self.lock, self.c:
            self.c.execute('UPDATE persons SET %s WHERE id=?' % ','.join('%s=?' % k for k in allowed),
                           (*allowed.values(), pid))
        self._cache = None

    def delete_person(self, pid):
        with self.lock, self.c:
            self.c.execute('DELETE FROM templates WHERE person_id=?', (pid,))
            self.c.execute('DELETE FROM persons WHERE id=?', (pid,))
        self._cache = None

    def wipe(self):
        with self.lock, self.c:
            self.c.execute('DELETE FROM templates')
            self.c.execute('DELETE FROM persons')
            self.c.execute('DELETE FROM role_events')
        self.c.execute('VACUUM')
        self._cache = None

    def persons(self, baby_refresh_days=30):
        now = time.time()
        rows = self.c.execute(
            'SELECT p.id,p.name,p.role,p.consent,p.note,p.created,COUNT(t.id),MAX(t.created) '
            'FROM persons p LEFT JOIN templates t ON t.person_id=p.id GROUP BY p.id ORDER BY p.id').fetchall()
        out = []
        for pid, name, role, consent, note, created, n, last in rows:
            stale = role == 'baby' and (last is None or now - last > baby_refresh_days * 86400)
            out.append({'id': pid, 'name': name, 'role': role, 'role_label': ROLE_LABEL[role],
                        'consent': bool(consent), 'note': note, 'created': created, 'templates': n,
                        'last_enrolled': last, 'needs_refresh': stale})
        return out

    # templates
    def add_template(self, pid, feat, quality=None, source='', thumb=None):
        feat = np.asarray(feat, np.float32).reshape(128)
        with self.lock, self.c:
            if not self.c.execute('SELECT 1 FROM persons WHERE id=?', (pid,)).fetchone():
                raise KeyError('no such person')
            cur = self.c.execute('INSERT INTO templates(person_id,feat,quality,source,thumb,created) '
                                 'VALUES(?,?,?,?,?,?)', (pid, feat.tobytes(), quality, source, thumb, time.time()))
        self._cache = None
        return cur.lastrowid

    def templates(self, pid):
        return [{'id': i, 'quality': q, 'source': s, 'created': c} for i, q, s, c in self.c.execute(
            'SELECT id,quality,source,created FROM templates WHERE person_id=? ORDER BY id', (pid,))]

    def thumb(self, tid):
        r = self.c.execute('SELECT thumb FROM templates WHERE id=?', (tid,)).fetchone()
        return r[0] if r else None

    def delete_template(self, tid):
        with self.lock, self.c:
            self.c.execute('DELETE FROM templates WHERE id=?', (tid,))
        self._cache = None

    def person_name(self, pid):
        if pid is None:
            return None
        row = self.c.execute('SELECT name FROM persons WHERE id=?', (pid,)).fetchone()
        return row[0] if row else None

    def _matrix(self):
        with self.lock:
            ver = self.c.execute('PRAGMA data_version').fetchone()[0]
            if self._cache is None or ver != self._data_ver:
                rows = self.c.execute('SELECT t.person_id,t.feat,p.role FROM templates t JOIN persons p '
                                      'ON p.id=t.person_id').fetchall()
                if rows:
                    self._cache = (np.array([r[0] for r in rows]),
                                   np.stack([np.frombuffer(r[1], np.float32) for r in rows]),
                                   {r[0]: r[2] for r in rows})
                else:
                    self._cache = (np.zeros(0, int), np.zeros((0, 128), np.float32), {})
                self._data_ver = ver
            return self._cache

    def match(self, feat, thres=0.70, margin=0.03):
        """-> (person_id|None, role|None, top1 sim, top2-person sim). top1/top2
        are per-person maxima; a match needs top1>=thres and top1-top2>=margin."""
        ids, M, roles = self._matrix()
        if not len(ids):
            return None, None, 0.0, 0.0
        sims = M @ np.asarray(feat, np.float32).reshape(128)
        best = {}
        for pid, s in zip(ids.tolist(), sims.tolist()):
            best[pid] = max(best.get(pid, -1.0), s)
        ranked = sorted(best.items(), key=lambda kv: -kv[1])
        p1, s1 = ranked[0]
        s2 = ranked[1][1] if len(ranked) > 1 else -1.0
        if s1 >= thres and s1 - s2 >= margin:
            return p1, roles[p1], s1, s2
        return None, None, s1, s2

    # events / audit
    def add_event(self, ts, kind, person_id=None, role=None, sim=None, hits=None, box=None):
        with self.lock, self.c:
            self.c.execute('INSERT INTO role_events(ts,kind,person_id,role,sim,hits,box) VALUES(?,?,?,?,?,?,?)',
                           (ts, kind, person_id, role, sim, hits, None if box is None else
                            ','.join('%.0f' % v for v in box)))

    def events(self, since=0.0, limit=200):
        cols = ('id', 'ts', 'kind', 'person_id', 'role', 'sim', 'hits', 'box')
        return [dict(zip(cols, r)) for r in self.c.execute(
            'SELECT id,ts,kind,person_id,role,sim,hits,box FROM role_events WHERE ts>=? ORDER BY ts DESC LIMIT ?',
            (since, limit))]

    def prune_events(self, keep_s, now=None):
        with self.lock, self.c:
            self.c.execute('DELETE FROM role_events WHERE ts<?', ((now or time.time()) - keep_s,))

    def audit(self, ip, action, detail=''):
        with self.lock, self.c:
            self.c.execute('INSERT INTO panel_audit(ts,ip,action,detail) VALUES(?,?,?,?)',
                           (time.time(), ip, action, detail[:2000]))

    def audits(self, limit=100):
        return [dict(zip(('ts', 'ip', 'action', 'detail'), r)) for r in self.c.execute(
            'SELECT ts,ip,action,detail FROM panel_audit ORDER BY id DESC LIMIT ?', (limit,))]
