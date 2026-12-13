"""Bounded independent metadata indexing pass; never controls the recorder."""
import argparse
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import re
import sqlite3
import time

from .config import Config
from .index import reconcile_session
from .storage import StorageUnavailable, check_storage, write_json

SESSION = re.compile(r'[0-9]{8}T[0-9]{6}Z-[a-f0-9]{10}')


def run_once(capture_config, state_dir, max_sessions=4, budget_s=40):
    if type(max_sessions) is not int or not 1 <= max_sessions <= 20 or not 1 <= budget_s <= 40:
        raise ValueError('Invalid bounded index pass settings')
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state_dir/'worker.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Index worker already active') from None
        previous = {}
        status_file = state_dir/'status.json'
        if status_file.exists():
            previous = json.loads(status_file.read_text())
        result = {'schema_version':1, 'updated_at':datetime.now(timezone.utc).isoformat(),
                  'state':'starting', 'cursor':previous.get('cursor'), 'sessions':[],
                  'monitoring_validated':False, 'content_validation_enabled':False,
                  'event_detection_enabled':False}
        write_json(status_file,result)  # A killed pass must not leave a fresh healthy status.
        started = time.monotonic()
        try:
            c = Config.load(capture_config)
            if not c.storage_uuid:
                raise StorageUnavailable('Unbound data disk')
            check_storage(c)
            root = Path(c.storage_root).resolve()
            directory = root/'continuous'/c.device_id
            if directory.is_symlink() or not directory.resolve().is_relative_to(root):
                raise ValueError('Invalid session directory')
            names = []
            if directory.exists():
                for discovered, p in enumerate(directory.iterdir()):
                    if discovered >= 4096:
                        raise ValueError('Session discovery limit reached')
                    if p.is_symlink():
                        raise ValueError('Symlink session rejected')
                    if p.is_dir() and SESSION.fullmatch(p.name): names.append(p.name)
            names.sort()
            cursor = result['cursor']
            ordered = [n for n in names if not cursor or n > cursor] + [n for n in names if cursor and n <= cursor]
            result['discovered_sessions'] = len(names)
            for name in ordered[:max_sessions]:
                if time.monotonic()-started >= budget_s: break
                check_storage(c)
                entry = {'session_id':name}
                try:
                    if not (directory/name/'segments.csv').exists():
                        entry.update(state='pending',code='segment_list_not_ready')
                    else:
                        report = reconcile_session(c,name)
                        entry.update(state='indexed',segments=report['segments'],
                                     file_states=report['file_states'],gaps=len(report['gaps']),
                                     overlaps=len(report['overlaps']),ignored_tail_bytes=report['ignored_tail_bytes'])
                except StorageUnavailable:
                    raise
                except (ValueError, OSError, sqlite3.Error):
                    entry.update(state='failed',code='session_reconcile_failed')
                result['sessions'].append(entry)
                result['cursor'] = name
            def healthy(e):
                return (e['state']=='indexed' and e['segments']>0 and not e['gaps'] and not e['overlaps']
                        and not any(n for state,n in e['file_states'].items() if state!='present'))
            result['state'] = ('no_sessions' if not names else
                               'indexed_unverified' if result['sessions'] and all(healthy(e) for e in result['sessions'])
                               else 'degraded')
            result['remaining_sessions_in_cycle'] = len(names)-len(result['sessions'])
        except StorageUnavailable:
            result.update(state='waiting_storage',code='disk_unavailable_or_unbound')
        except (ValueError, OSError, sqlite3.Error):
            result.update(state='failed',code='index_pass_failed')
        result['elapsed_s'] = time.monotonic()-started
        result['updated_at'] = datetime.now(timezone.utc).isoformat()
        write_json(status_file,result)
        return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture-config',required=True)
    parser.add_argument('--state-dir',required=True)
    parser.add_argument('--max-sessions',type=int,default=4)
    args=parser.parse_args()
    report=run_once(args.capture_config,args.state_dir,args.max_sessions)
    print(json.dumps({k:report[k] for k in ('state','updated_at','elapsed_s','monitoring_validated')}))


if __name__=='__main__': main()
