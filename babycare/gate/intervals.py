"""``intervals`` table: how long the gate spent in each state, plus snapshots.

Lives in the same SQLite file as ``babycare.feedback`` (events/feedback).
"""
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS intervals (
  interval_id INTEGER PRIMARY KEY AUTOINCREMENT,
  state       TEXT NOT NULL CHECK (state IN ('EMPTY','STILL','ACTIVE')),
  start_ts    REAL NOT NULL,
  end_ts      REAL,                     -- NULL while open
  duration_s  REAL,
  event_id    TEXT                      -- ACTIVE intervals: the recording event
);
CREATE INDEX IF NOT EXISTS intervals_start ON intervals(start_ts);
CREATE TABLE IF NOT EXISTS snapshots (
  ts     REAL NOT NULL,
  state  TEXT NOT NULL,
  path   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cry_events (
  cry_id     INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id   TEXT NOT NULL,
  start_ts   REAL NOT NULL,
  end_ts     REAL,
  duration_s REAL,
  trigger_score REAL,
  source     TEXT NOT NULL DEFAULT 'yamnet'
);
CREATE INDEX IF NOT EXISTS cry_events_start ON cry_events(start_ts);
CREATE TABLE IF NOT EXISTS sleep_intervals (
  sleep_id   INTEGER PRIMARY KEY AUTOINCREMENT,
  state      TEXT NOT NULL CHECK (state IN ('ASLEEP','AWAKE','UNCERTAIN','NO_PERSON')),
  start_ts   REAL NOT NULL,
  end_ts     REAL,
  duration_s REAL
);
CREATE INDEX IF NOT EXISTS sleep_intervals_start ON sleep_intervals(start_ts);
CREATE TABLE IF NOT EXISTS action_events (
  action_id  INTEGER PRIMARY KEY AUTOINCREMENT,
  kind       TEXT NOT NULL,
  event_id   TEXT NOT NULL,
  start_ts   REAL NOT NULL,
  end_ts     REAL,
  duration_s REAL,
  note       TEXT
);
CREATE INDEX IF NOT EXISTS action_events_start ON action_events(start_ts);
CREATE TABLE IF NOT EXISTS caregiver_interactions (
  interaction_id          INTEGER PRIMARY KEY AUTOINCREMENT,
  person_id               INTEGER,
  person_name             TEXT,
  role                    TEXT NOT NULL,
  kind                    TEXT NOT NULL,
  start_ts                REAL NOT NULL,
  end_ts                  REAL,
  duration_s              REAL,
  cry_response_latency_s  REAL
);
CREATE INDEX IF NOT EXISTS caregiver_interactions_start ON caregiver_interactions(start_ts);
CREATE TABLE IF NOT EXISTS event_log (
  log_id       INTEGER PRIMARY KEY AUTOINCREMENT,
  ts           REAL NOT NULL,
  day          TEXT NOT NULL,
  category     TEXT NOT NULL,
  event_type   TEXT NOT NULL,
  source       TEXT NOT NULL,
  subject      TEXT NOT NULL DEFAULT '',
  duration_s   REAL,
  payload_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS event_log_day_cat ON event_log(day, category);
CREATE INDEX IF NOT EXISTS event_log_ts ON event_log(ts);
CREATE TABLE IF NOT EXISTS care_logs (
  log_id     INTEGER PRIMARY KEY AUTOINCREMENT,
  kind       TEXT NOT NULL,              -- feed_bottle/feed_breast/diaper_wet/diaper_dirty/diaper_both/private/note
  ts         REAL NOT NULL,
  amount_ml  REAL,
  note       TEXT NOT NULL DEFAULT '',
  is_private INTEGER NOT NULL DEFAULT 0,
  reviewer   TEXT NOT NULL DEFAULT '',
  created_ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS care_logs_ts ON care_logs(ts);
CREATE TABLE IF NOT EXISTS daily_summary (
  day                TEXT PRIMARY KEY,
  sleep_count        INTEGER NOT NULL DEFAULT 0,
  total_sleep_s      REAL NOT NULL DEFAULT 0,
  longest_sleep_s    REAL NOT NULL DEFAULT 0,
  wake_count         INTEGER NOT NULL DEFAULT 0,
  night_wake_count   INTEGER NOT NULL DEFAULT 0,
  away_count         INTEGER NOT NULL DEFAULT 0,
  total_away_s       REAL NOT NULL DEFAULT 0,
  cry_count          INTEGER NOT NULL DEFAULT 0,
  total_cry_s        REAL NOT NULL DEFAULT 0,
  feed_count         INTEGER NOT NULL DEFAULT 0,
  feed_ml_total      REAL NOT NULL DEFAULT 0,
  diaper_wet_count   INTEGER NOT NULL DEFAULT 0,
  diaper_dirty_count INTEGER NOT NULL DEFAULT 0,
  caregiver_json     TEXT NOT NULL DEFAULT '{}',
  budget_json        TEXT NOT NULL DEFAULT '{}',
  updated_ts         REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
  alert_id       INTEGER PRIMARY KEY AUTOINCREMENT,
  kind           TEXT NOT NULL,
  severity       TEXT NOT NULL DEFAULT 'high',
  event_id       TEXT,
  title          TEXT NOT NULL,
  body           TEXT NOT NULL DEFAULT '',
  created_ts     REAL NOT NULL,
  ack_ts         REAL,
  muted_until_ts REAL,
  feishu_status  TEXT NOT NULL DEFAULT 'pending'
);
CREATE INDEX IF NOT EXISTS alerts_created ON alerts(created_ts);
CREATE TABLE IF NOT EXISTS vlm_reviews (
  review_id  INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id   TEXT,
  model      TEXT NOT NULL,
  prompt_ver TEXT NOT NULL DEFAULT 'v1',
  verdict    TEXT,
  summary    TEXT NOT NULL DEFAULT '',
  cost_cny   REAL NOT NULL DEFAULT 0.0,
  status     TEXT NOT NULL DEFAULT 'pending',
  created_ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS vlm_reviews_created ON vlm_reviews(created_ts);
"""


def connect(path):
    db = sqlite3.connect(path, timeout=5.0)
    db.execute('PRAGMA journal_mode=WAL')
    db.execute('PRAGMA busy_timeout=5000')
    db.executescript(SCHEMA)
    _migrate_sleep_states(db)
    return db


def _migrate_sleep_states(db):
    """v2: allow NO_PERSON in sleep_intervals (SQLite can't ALTER a CHECK)."""
    row = db.execute("SELECT sql FROM sqlite_master WHERE name='sleep_intervals'").fetchone()
    if not row or 'NO_PERSON' in row[0]:
        return
    db.executescript("""
BEGIN;
ALTER TABLE sleep_intervals RENAME TO sleep_intervals_v1;
CREATE TABLE sleep_intervals (
  sleep_id   INTEGER PRIMARY KEY AUTOINCREMENT,
  state      TEXT NOT NULL CHECK (state IN ('ASLEEP','AWAKE','UNCERTAIN','NO_PERSON')),
  start_ts   REAL NOT NULL,
  end_ts     REAL,
  duration_s REAL
);
INSERT INTO sleep_intervals SELECT * FROM sleep_intervals_v1;
DROP TABLE sleep_intervals_v1;
CREATE INDEX IF NOT EXISTS sleep_intervals_start ON sleep_intervals(start_ts);
COMMIT;
""")


MAX_SANE_INTERVAL_S = 86400.0 * 7  # guard against RTC/NTP multi-year clock jumps


def _safe_close(db, table, t, extra_where='', params=()):
    """Close open rows without ever writing negative or multi-year clock-jump durations."""
    where = 'end_ts IS NULL' + (f' AND {extra_where}' if extra_where else '')
    rows = db.execute(f'SELECT rowid, start_ts FROM {table} WHERE {where}', params).fetchall()
    for rid, s in rows:
        dur = float(t) - float(s)
        if dur < 0.0 or dur > MAX_SANE_INTERVAL_S:
            # Backward RTC reset (2000-01-01) or giant forward NTP jump: cap cleanly at 0s
            db.execute(f'UPDATE {table} SET end_ts=?, duration_s=0.0 WHERE rowid=?', (s, rid))
        else:
            db.execute(f'UPDATE {table} SET end_ts=?, duration_s=? WHERE rowid=?', (t, dur, rid))


def close_open(db, t):
    """Close all open runtime interval rows on clean shutdown or replay end."""
    _safe_close(db, 'intervals', t)
    _safe_close(db, 'sleep_intervals', t)
    _safe_close(db, 'cry_events', t)
    _safe_close(db, 'action_events', t)
    _safe_close(db, 'caregiver_interactions', t)


def apply(db, actions):
    """Persist gate actions; returns snapshot requests [(state, t)]."""
    snaps = []
    for a in actions:
        if a[0] == 'transition':
            _, old, new, t = a
            _safe_close(db, 'intervals', t)
            db.execute('INSERT INTO intervals(state, start_ts) VALUES (?,?)', (new, t))
        elif a[0] == 'event_start':
            db.execute('UPDATE intervals SET event_id=? WHERE end_ts IS NULL', (a[1],))
        elif a[0] == 'snapshot':
            snaps.append((a[1], a[2]))
    db.commit()
    return snaps


def add_snapshot(db, t, state, path):
    db.execute('INSERT INTO snapshots VALUES (?,?,?)', (t, state, path))
    db.commit()


def totals(db, since=None, until=None):
    """Seconds per state, open interval counted up to ``until``."""
    q = 'SELECT state, start_ts, end_ts FROM intervals'
    out = {'EMPTY': 0.0, 'STILL': 0.0, 'ACTIVE': 0.0}
    for state, s, e in db.execute(q):
        e = until if e is None else e
        if e is None:
            continue
        if since is not None:
            s = max(s, since)
        if until is not None:
            e = min(e, until)
        if e > s:
            out[state] += e - s
    return out


def cry_start(db, event_id, t, score=None):
    db.execute('INSERT INTO cry_events(event_id, start_ts, trigger_score) VALUES (?,?,?)',
               (event_id, t, score))
    db.commit()


def cry_end(db, event_id, t):
    _safe_close(db, 'cry_events', t, extra_where='event_id=?', params=(event_id,))
    db.commit()


def cry_totals(db, since=None, until=None):
    q = 'SELECT start_ts, end_ts FROM cry_events'
    total, n = 0.0, 0
    for s, e in db.execute(q):
        if e is None:
            continue
        if since is not None:
            s = max(s, since)
        if until is not None:
            e = min(e, until)
        if e > s:
            total += e - s
            n += 1
    return {'count': n, 'duration_s': total}


def sleep_apply(db, actions):
    """Persist sleep_transition actions."""
    for a in actions:
        if a[0] != 'sleep_transition':
            continue
        _, old, new, t = a
        # Always close dangling rows safely (guarding against cold-boot RTC clock jumps).
        _safe_close(db, 'sleep_intervals', t)
        db.execute('INSERT INTO sleep_intervals(state, start_ts) VALUES (?,?)', (new, t))
    db.commit()


def action_apply(db, actions):
    """Persist action_start / action_end."""
    for a in actions:
        if a[0] == 'action_start':
            _, kind, eid, t0, t1, dur = a
            dur_val = float(dur) if dur is not None else (
                max(0.0, float(t1) - float(t0)) if t1 is not None else None
            )
            db.execute(
                'INSERT INTO action_events(kind, event_id, start_ts, end_ts, duration_s, note) '
                'VALUES (?,?,?,?,?,?)',
                (kind, eid, t0, t1, dur_val,
                 'whole-frame person→empty' if kind == 'leaving' else None))
        elif a[0] == 'action_end':
            _, kind, eid, t = a
            _safe_close(db, 'action_events', t, extra_where='event_id=?', params=(eid,))
    db.commit()


def interaction_apply(db, actions):
    """Persist caregiver_interactions start/end events."""
    if not actions:
        return
    for a in actions:
        if a[0] == 'interaction_start':
            s = a[1]
            db.execute(
                'INSERT INTO caregiver_interactions'
                '(person_id, person_name, role, kind, start_ts, cry_response_latency_s) '
                'VALUES (?,?,?,?,?,?)',
                (s['person_id'], s['person_name'], s['role'], s['kind'],
                 s['start_ts'], s['cry_response_latency_s']))
        elif a[0] == 'interaction_reopen':
            pid, role, start_ts = a[1], a[2], a[3]
            ikind = a[4] if len(a) > 4 else None
            latency = a[5] if len(a) > 5 else None
            if pid is not None:
                where_sql, wparams = 'person_id=? AND role=? AND start_ts=?', (pid, role, start_ts)
            else:
                where_sql, wparams = 'person_id IS NULL AND role=? AND start_ts=?', (role, start_ts)
            if ikind is not None:
                db.execute(
                    f'UPDATE caregiver_interactions SET end_ts=NULL, duration_s=NULL, '
                    f'kind=?, cry_response_latency_s=? WHERE {where_sql}',
                    (ikind, latency) + wparams)
            else:
                db.execute(
                    f'UPDATE caregiver_interactions SET end_ts=NULL, duration_s=NULL WHERE {where_sql}',
                    wparams)
        elif a[0] == 'interaction_end':
            _, pid, role, start_ts, end_ts = a
            if pid is not None:
                _safe_close(db, 'caregiver_interactions', end_ts,
                            extra_where='person_id=? AND role=? AND start_ts=?',
                            params=(pid, role, start_ts))
            else:
                _safe_close(db, 'caregiver_interactions', end_ts,
                            extra_where='person_id IS NULL AND role=? AND start_ts=?',
                            params=(role, start_ts))
    db.commit()


def add_care_log(db, kind, ts, amount_ml=None, note='', is_private=False, reviewer='', created_ts=None):
    import time as _t
    cur = db.execute(
        'INSERT INTO care_logs(kind, ts, amount_ml, note, is_private, reviewer, created_ts) '
        'VALUES (?,?,?,?,?,?,?)',
        (kind, float(ts), float(amount_ml) if amount_ml is not None else None,
         note or '', int(bool(is_private)), reviewer or '',
         _t.time() if created_ts is None else float(created_ts)))
    db.commit()
    return cur.lastrowid
