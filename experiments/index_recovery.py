"""Kill only isolated fixture index writers before/after a real SQLite commit.

Synthetic CSV and placeholder files stay on the authorized data disk. Never
opens production databases, camera media, or recorder processes.
"""
import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import selectors
import signal
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from babycare.config import Config
from babycare.index import reconcile_session
from babycare.storage import check_storage, write_json

SID = '20261008T000000Z-0123456789'


def child(config, stage):
    import babycare.index as module
    original = sqlite3.connect

    class InterruptedConnection(sqlite3.Connection):
        commits = 0

        def commit(self):
            self.commits += 1
            if self.commits == 2:
                if stage == 'after':
                    super().commit()
                print('COMMIT_BOUNDARY', flush=True)
                # Only the parent of this fixture process can continue/kill it.
                signal.pause()
                raise RuntimeError('Fixture unexpectedly resumed')
            return super().commit()

    def connect(*args, **kwargs):
        result = original(*args, **kwargs, factory=InterruptedConnection)
        result.execute('PRAGMA cache_size=8')  # Force uncommitted pages into WAL.
        return result

    module.sqlite3.connect = connect
    reconcile_session(Config.load(config), SID)


def terminate_at_boundary(config, stage, database):
    p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--child-config',
                          str(config), '--stage', stage], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE)
    started = time.monotonic()
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(p.stdout, selectors.EVENT_READ)
            if not selector.select(timeout=30) or p.stdout.readline().strip() != b'COMMIT_BOUNDARY':
                raise RuntimeError('Fixture failed to reach requested commit boundary')
        wal = Path(str(database) + '-wal')
        wal_bytes = wal.stat().st_size if wal.exists() else 0
        if wal_bytes <= 32:
            raise RuntimeError('No WAL pages present at injected boundary')
        p.kill()
        code = p.wait(timeout=5)
        if code != -signal.SIGKILL:
            raise RuntimeError('Expected SIGKILL of fixture writer only')
        return {'boundary': stage, 'returncode': code, 'wal_bytes_before_kill': wal_bytes,
                'elapsed_s': time.monotonic()-started}
    finally:
        if p.poll() is None:
            p.kill(); p.wait(timeout=5)
        p.stdout.close(); p.stderr.close()


def state(database):
    with sqlite3.connect(database) as db:
        return {'rows': db.execute('SELECT COUNT(*) FROM segments').fetchone()[0],
                'summary_rows': json.loads(db.execute('SELECT summary_json FROM sessions').fetchone()[0])['segments'],
                'integrity': db.execute('PRAGMA integrity_check').fetchone()[0],
                'foreign_key_errors': len(db.execute('PRAGMA foreign_key_check').fetchall())}


def run(c, output):
    check_storage(c)
    root = Path(c.storage_root).resolve()
    if not output.resolve().is_relative_to(root / 'validation'):
        raise ValueError('Use a new validation directory on the data disk')
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    fixture = replace(c, storage_root=str(output/'sandbox'), device_id='synthetic-index-recovery')
    config = output/'fixture-config.json'
    # No camera URL, password reference, or original configuration is copied.
    clean = Config(storage_root=fixture.storage_root, device_id=fixture.device_id,
                   required_mount=c.required_mount, storage_uuid=c.storage_uuid, min_free_gib=c.min_free_gib)
    write_json(config, clean.__dict__)
    session = Path(clean.storage_root)/'continuous'/clean.device_id/SID
    session.mkdir(parents=True)
    csv = session/'segments.csv'
    csv.write_text('000000.mp4,0,60\n')
    (session/'000000.mp4').write_bytes(b'SYNTHETIC NONVIDEO STAT FIXTURE')
    reconcile_session(clean, SID)
    database = Path(clean.storage_root)/'index/media.sqlite3'
    csv.write_text(''.join(f'{i:06d}.mp4,{i*60},{(i+1)*60}\n' for i in range(2001)))
    before = terminate_at_boundary(config, 'before', database)
    before['reopened'] = state(database)
    assert before['reopened'] == {'rows':1,'summary_rows':1,'integrity':'ok','foreign_key_errors':0}
    resumed = reconcile_session(clean, SID)
    assert resumed['segments'] == 2001
    with csv.open('a') as f:
        f.write('002001.mp4,120060,120120\n')
    after = terminate_at_boundary(config, 'after', database)
    after['reopened'] = state(database)
    assert after['reopened'] == {'rows':2002,'summary_rows':2002,'integrity':'ok','foreign_key_errors':0}
    final = reconcile_session(clean, SID)
    assert final['segments'] == 2002 and state(database)['rows'] == 2002
    report = {'fixture': 'synthetic_metadata_only', 'sqlite_version': sqlite3.sqlite_version,
              'before_commit_kill': before, 'after_commit_kill': after,
              'resume_rows': resumed['segments'], 'idempotent_final_rows': final['segments'],
              'physical_power_loss_tested': False, 'production_process_interrupted': False,
              'code_sha256': {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in
                              (Path('babycare/index.py'), Path('experiments/index_recovery.py'))}}
    check_storage(c)
    write_json(output/'summary.json', report)
    print(json.dumps(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture-config')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--child-config')
    parser.add_argument('--stage', choices=('before','after'))
    args = parser.parse_args()
    if args.child_config:
        if not args.stage: parser.error('Child needs a boundary')
        child(args.child_config, args.stage)
    else:
        if not args.capture_config or not args.output: parser.error('Config and output required')
        run(Config.load(args.capture_config), args.output)


if __name__ == '__main__':
    main()
