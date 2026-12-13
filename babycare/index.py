"""One-shot transactional index of finalized continuous segment metadata.

This derived index never changes media, recorder state, or retention. File
presence and CSV continuity do not establish decoded or monitoring coverage.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import stat

from .config import Config
from .storage import StorageUnavailable, check_storage
from .timeline import parse_snapshot, summarize

APPLICATION_ID = 0x42434958
SCHEMA_VERSION = 1


def _inside(path, root):
    if path.is_symlink() or not path.resolve().is_relative_to(root):
        raise ValueError('Index or source escaped authorized data directory')
    return path


def _initialize(db):
    version = db.execute('PRAGMA user_version').fetchone()[0]
    app = db.execute('PRAGMA application_id').fetchone()[0]
    tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    if (app, version) == (APPLICATION_ID, SCHEMA_VERSION):
        return
    if app or version or tables:
        raise ValueError('Unrecognized index schema; refusing migration')
    db.execute('''CREATE TABLE sessions (
        device_id TEXT NOT NULL, session_id TEXT NOT NULL,
        prefix_bytes INTEGER NOT NULL, prefix_sha256 TEXT NOT NULL,
        observed_at TEXT NOT NULL, summary_json TEXT NOT NULL,
        PRIMARY KEY(device_id, session_id))''')
    db.execute('''CREATE TABLE segments (
        device_id TEXT NOT NULL, session_id TEXT NOT NULL, filename TEXT NOT NULL,
        start_s REAL NOT NULL, end_s REAL NOT NULL,
        baseline_size INTEGER, baseline_mtime_ns INTEGER,
        current_size INTEGER, current_mtime_ns INTEGER, file_state TEXT NOT NULL,
        observed_at TEXT NOT NULL,
        PRIMARY KEY(device_id, session_id, filename),
        FOREIGN KEY(device_id, session_id) REFERENCES sessions(device_id, session_id))''')
    db.execute(f'PRAGMA application_id={APPLICATION_ID}')
    db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')


def reconcile_session(c, session_id, database=None):
    if not c.storage_uuid:
        raise StorageUnavailable('Index requires an explicitly bound data disk UUID')
    check_storage(c)
    if not re.fullmatch(r'[0-9]{8}T[0-9]{6}Z-[a-f0-9]{10}', session_id):
        raise ValueError('Invalid session id')
    root = Path(c.storage_root).resolve()
    session = _inside(root / 'continuous' / c.device_id / session_id, root)
    source = _inside(session / 'segments.csv', session.resolve())
    with source.open('rb') as stream:
        data = stream.read(16 * 1024 * 1024 + 1)
    snapshot = parse_snapshot(data)
    complete_bytes = len(data) - snapshot['ignored_tail_bytes']
    observed = datetime.now(timezone.utc).isoformat()
    files = {}
    for row in snapshot['rows']:
        path = _inside(session / row['file'], session.resolve())
        try:
            st = path.stat()
        except FileNotFoundError:
            files[row['file']] = (None, None, 'missing')
        else:
            if not stat.S_ISREG(st.st_mode):
                raise ValueError('Finalized segment is not a regular file')
            files[row['file']] = (st.st_size, st.st_mtime_ns, 'present' if st.st_size else 'empty')
    index_root = _inside(root / 'index', root)
    path = Path(database) if database else index_root / 'media.sqlite3'
    _inside(path, index_root.resolve())
    for suffix in ('-wal', '-shm', '-journal'):
        _inside(Path(str(path) + suffix), index_root.resolve())
    check_storage(c)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    check_storage(c)
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    try:
        db.execute('PRAGMA foreign_keys=ON')
        # Validate identity before changing the journal mode of an existing DB.
        db.execute('BEGIN IMMEDIATE')
        _initialize(db)
        db.commit()
        if db.execute('PRAGMA journal_mode=WAL').fetchone()[0].lower() != 'wal':
            raise RuntimeError('SQLite WAL unavailable on this data volume')
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        old = db.execute('SELECT prefix_bytes, prefix_sha256 FROM sessions WHERE device_id=? AND session_id=?',
                         (c.device_id, session_id)).fetchone()
        if old and (complete_bytes < old[0] or hashlib.sha256(data[:old[0]]).hexdigest() != old[1]):
            raise ValueError('Finalized CSV prefix changed or shrank; index retained')
        previous = {r[0]: r[1:] for r in db.execute(
            'SELECT filename, baseline_size, baseline_mtime_ns FROM segments WHERE device_id=? AND session_id=?',
            (c.device_id, session_id))}
        result = summarize(snapshot['rows'])
        result.update(ignored_tail_bytes=snapshot['ignored_tail_bytes'], observed_at=observed,
                      snapshot_sha256=snapshot['snapshot_sha256'], source_prefix_sha256=snapshot['complete_prefix_sha256'],
                      event_detection_enabled=False, media_content_verified=False)
        db.execute('''INSERT INTO sessions VALUES(?,?,?,?,?,?)
            ON CONFLICT(device_id,session_id) DO UPDATE SET prefix_bytes=excluded.prefix_bytes,
            prefix_sha256=excluded.prefix_sha256, observed_at=excluded.observed_at, summary_json=excluded.summary_json''',
            (c.device_id, session_id, complete_bytes, snapshot['complete_prefix_sha256'], observed, '{}'))
        states = Counter()
        for row in snapshot['rows']:
            size, mtime, state = files[row['file']]
            baseline = previous.get(row['file'], (None, None))
            if baseline[0] is None and state == 'present':
                baseline = (size, mtime)
            elif state == 'present' and baseline != (size, mtime):
                state = 'changed'
            states[state] += 1
            db.execute('''INSERT INTO segments VALUES(?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(device_id,session_id,filename) DO UPDATE SET
                baseline_size=excluded.baseline_size, baseline_mtime_ns=excluded.baseline_mtime_ns,
                current_size=excluded.current_size, current_mtime_ns=excluded.current_mtime_ns,
                file_state=excluded.file_state, observed_at=excluded.observed_at''',
                (c.device_id, session_id, row['file'], row['start_s'], row['end_s'],
                 *baseline, size, mtime, state, observed))
        result['file_states'] = dict(states)
        db.execute('UPDATE sessions SET summary_json=? WHERE device_id=? AND session_id=?',
                   (json.dumps(result), c.device_id, session_id))
        check_storage(c)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--session-id', required=True)
    parser.add_argument('--database', type=Path, help='Optional SQLite path below storage_root/index')
    args = parser.parse_args()
    report = reconcile_session(Config.load(args.config), args.session_id, args.database)
    # No family session IDs, filenames or timelines in console output.
    print(json.dumps({k: report[k] for k in ('segments', 'file_states', 'ignored_tail_bytes',
                     'decoded_coverage_validated', 'wall_clock_coverage_validated')}))


if __name__ == '__main__':
    main()
