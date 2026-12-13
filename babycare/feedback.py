"""Colleague trial feedback: per-event verdicts, retained clips, FP statistics.

Reserved for v1 (W1 ships the data layer only, no UI). Every alert/event the
pipeline emits gets an ``events`` row; a reviewer marks it ``correct``,
``false_positive`` or ``missed`` (a missed event is created by the reviewer at
the time it happened). Marking an event pins its clip(s) so retention never
deletes them, and the diagnostics bundle lists them.
"""
import sqlite3
import time

VERDICTS = ('correct', 'false_positive', 'missed')

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  event_id      TEXT PRIMARY KEY,
  kind          TEXT NOT NULL,              -- cry / enter / leave / still / fault ...
  source        TEXT NOT NULL,              -- 'pipeline' or 'reviewer' (for missed)
  start_ts      REAL NOT NULL,              -- unix seconds
  end_ts        REAL,
  score         REAL,
  model_version TEXT,
  config_hash   TEXT,
  created_ts    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS event_clips (
  event_id  TEXT NOT NULL REFERENCES events(event_id),
  path      TEXT NOT NULL,                  -- relative to data root
  start_ts  REAL NOT NULL,
  end_ts    REAL NOT NULL,
  pinned    INTEGER NOT NULL DEFAULT 0,      -- 1 = exempt from retention
  PRIMARY KEY (event_id, path)
);
CREATE TABLE IF NOT EXISTS feedback (
  feedback_id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id    TEXT NOT NULL REFERENCES events(event_id),
  verdict     TEXT NOT NULL CHECK (verdict IN ('correct','false_positive','missed')),
  note        TEXT NOT NULL DEFAULT '',
  reviewer    TEXT NOT NULL DEFAULT '',
  created_ts  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS feedback_event ON feedback(event_id);
"""


def connect(path):
    db = sqlite3.connect(path)
    db.execute('PRAGMA foreign_keys = ON')
    db.executescript(SCHEMA)
    return db


def add_event(db, event_id, kind, start_ts, source='pipeline', end_ts=None, score=None,
              model_version=None, config_hash=None, now=None):
    db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)',
               (event_id, kind, source, start_ts, end_ts, score, model_version, config_hash,
                time.time() if now is None else now))


def mark(db, event_id, verdict, note='', reviewer='', now=None):
    """Record a verdict (latest wins) and pin the event's clips."""
    if verdict not in VERDICTS:
        raise ValueError('verdict must be one of %s' % (VERDICTS,))
    if db.execute('SELECT 1 FROM events WHERE event_id=?', (event_id,)).fetchone() is None:
        raise KeyError(event_id)
    db.execute('INSERT INTO feedback (event_id, verdict, note, reviewer, created_ts) VALUES (?,?,?,?,?)',
               (event_id, verdict, note, reviewer, time.time() if now is None else now))
    db.execute('UPDATE event_clips SET pinned=1 WHERE event_id=?', (event_id,))


def latest_verdicts(db):
    rows = db.execute("""SELECT e.event_id, e.kind, f.verdict FROM events e
                         JOIN feedback f ON f.feedback_id = (
                           SELECT MAX(feedback_id) FROM feedback WHERE event_id = e.event_id)""")
    return rows.fetchall()


def stats(db):
    """Per-kind counts and false-positive rate over reviewed pipeline alerts."""
    out = {}
    for _, kind, verdict in latest_verdicts(db):
        k = out.setdefault(kind, {'correct': 0, 'false_positive': 0, 'missed': 0})
        k[verdict] += 1
    for k in out.values():
        alerts = k['correct'] + k['false_positive']
        k['false_positive_rate'] = round(k['false_positive'] / alerts, 4) if alerts else None
        k['recall'] = round(k['correct'] / (k['correct'] + k['missed']), 4) if k['correct'] + k['missed'] else None
    return out


def pinned_clips(db):
    return db.execute('SELECT event_id, path, start_ts, end_ts FROM event_clips WHERE pinned=1 '
                      'ORDER BY start_ts').fetchall()


def attach_clip(db, event_id, path, start_ts, end_ts, pinned=0):
    db.execute('INSERT OR REPLACE INTO event_clips VALUES (?,?,?,?,?)',
               (event_id, path, start_ts, end_ts, int(pinned)))


def list_recent(db, limit=50):
    """Newest events with their latest verdict (or None) and clip paths."""
    rows = db.execute("""
        SELECT e.event_id, e.kind, e.source, e.start_ts, e.end_ts, e.score,
               (SELECT verdict FROM feedback WHERE event_id=e.event_id
                ORDER BY feedback_id DESC LIMIT 1),
               (SELECT note FROM feedback WHERE event_id=e.event_id
                ORDER BY feedback_id DESC LIMIT 1)
        FROM events e ORDER BY e.start_ts DESC LIMIT ?
    """, (limit,)).fetchall()
    clips = {}
    for eid, path, s, e, pinned in db.execute(
            'SELECT event_id, path, start_ts, end_ts, pinned FROM event_clips'):
        clips.setdefault(eid, []).append({'path': path, 'start_ts': s, 'end_ts': e, 'pinned': pinned})
    out = []
    for eid, kind, source, start, end, score, verdict, note in rows:
        out.append({'event_id': eid, 'kind': kind, 'source': source, 'start_ts': start,
                    'end_ts': end, 'score': score, 'verdict': verdict, 'note': note or '',
                    'clips': clips.get(eid, [])})
    return out


def report_missed(db, event_id, kind, start_ts, note='', reviewer='', end_ts=None, now=None):
    """Create a reviewer-sourced missed event and mark it in one step."""
    add_event(db, event_id, kind, start_ts, source='reviewer', end_ts=end_ts, now=now)
    mark(db, event_id, 'missed', note=note, reviewer=reviewer, now=now)
