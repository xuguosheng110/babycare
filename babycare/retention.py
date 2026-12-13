"""Automated storage retention for Babycare 2.0 (60d clips / 30d snaps / 50 GiB guard).

Never deletes clips pinned in ``babycare.sqlite`` (``event_clips.pinned = 1``).
Safe to run from systemd timer; supports ``--dry-run`` for auditing.
"""
import argparse
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import time

from . import feedback
from .analytics import StructuredEventLogger
from .gate import intervals

log = logging.getLogger('babycare.retention')


def _pinned_basenames(db):
    db.executescript(feedback.SCHEMA)
    rows = db.execute('SELECT path FROM event_clips WHERE pinned=1').fetchall()
    return {os.path.basename(r[0]) for r in rows if r and r[0]}


def _unlink(path: Path, dry_run: bool):
    try:
        sz = path.stat().st_size
    except OSError:
        return 0
    if not dry_run:
        try:
            path.unlink()
        except OSError:
            return 0
    return sz


def run_retention(data_root, *, clip_days=60.0, snap_days=30.0, log_days=365.0,
                  continuous_days=14.0, min_free_gib=50.0, dry_run=False, now=None, free_bytes_fn=None):
    root = Path(data_root).resolve()
    clips_dir = root / 'clips'
    cont_dir = root / 'continuous'
    snaps_dir = root / 'snapshots'
    logs_dir = root / 'logs'
    db_path = root / 'babycare.sqlite'
    t = time.time() if now is None else float(now)

    pinned = set()
    db = None
    if db_path.is_file():
        db = intervals.connect(str(db_path))
        pinned = _pinned_basenames(db)

    stats = {
        'dry_run': bool(dry_run),
        'pinned_protected': len(pinned),
        'deleted_clips': 0,
        'deleted_continuous': 0,
        'deleted_snaps': 0,
        'deleted_logs': 0,
        'freed_bytes': 0,
        'low_space_evictions': 0,
    }

    try:
        # 1. Age-based clip expiry (skip pinned!)
        clip_cutoff = t - float(clip_days) * 86400.0
        remaining_clips = []
        if clips_dir.is_dir():
            for p in sorted(clips_dir.glob('*.mp4'), key=lambda x: x.stat().st_mtime):
                if p.name in pinned:
                    continue
                mtime = p.stat().st_mtime
                if mtime < clip_cutoff:
                    stats['freed_bytes'] += _unlink(p, dry_run)
                    jp = p.with_suffix('.json')
                    if jp.is_file():
                        stats['freed_bytes'] += _unlink(jp, dry_run)
                    stats['deleted_clips'] += 1
                else:
                    remaining_clips.append((mtime, p))

        # 1b. Age-based 24/7 continuous rolling archive expiry (default 14 days)
        cont_cutoff = t - float(continuous_days) * 86400.0
        remaining_cont = []
        if cont_dir.is_dir():
            for p in sorted(cont_dir.glob('cont-*.mp4'), key=lambda x: x.stat().st_mtime):
                mtime = p.stat().st_mtime
                # Never unlink the actively-written newest segment (< 15 min old)
                if (t - mtime) < 900.0:
                    continue
                if mtime < cont_cutoff:
                    stats['freed_bytes'] += _unlink(p, dry_run)
                    stats['deleted_continuous'] += 1
                else:
                    remaining_cont.append((mtime, p))

        # 2. Age-based snapshot expiry
        snap_cutoff = t - float(snap_days) * 86400.0
        remaining_snaps = []
        if snaps_dir.is_dir():
            for p in sorted(snaps_dir.glob('*.jpg'), key=lambda x: x.stat().st_mtime):
                mtime = p.stat().st_mtime
                if mtime < snap_cutoff:
                    stats['freed_bytes'] += _unlink(p, dry_run)
                    stats['deleted_snaps'] += 1
                else:
                    remaining_snaps.append((mtime, p))

        # 3. Age-based JSONL log expiry (default 365 days)
        log_cutoff = t - float(log_days) * 86400.0
        if logs_dir.is_dir():
            for p in sorted(logs_dir.glob('events-*.jsonl'), key=lambda x: x.stat().st_mtime):
                if p.stat().st_mtime < log_cutoff:
                    stats['freed_bytes'] += _unlink(p, dry_run)
                    stats['deleted_logs'] += 1

        # 4. Low-space watermark eviction (oldest unpinned first until free >= min_free_gib)
        min_bytes = int(float(min_free_gib) * (1024 ** 3))

        def _free_bytes():
            if free_bytes_fn is not None:
                return int(free_bytes_fn()) + (stats['freed_bytes'] if dry_run else 0)
            return shutil.disk_usage(root).free + (stats['freed_bytes'] if dry_run else 0)

        if _free_bytes() < min_bytes:
            # Evict oldest continuous archive segments FIRST, then unpinned clips/snaps
            candidates = (
                [(0, m, 'cont', p) for m, p in remaining_cont] +
                [(1, m, 'clip', p) for m, p in remaining_clips] +
                [(1, m, 'snap', p) for m, p in remaining_snaps]
            )
            candidates.sort(key=lambda x: (x[0], x[1]))
            for _, _, kind, p in candidates:
                if _free_bytes() >= min_bytes:
                    break
                stats['freed_bytes'] += _unlink(p, dry_run)
                if kind == 'cont':
                    stats['deleted_continuous'] += 1
                elif kind == 'clip':
                    jp = p.with_suffix('.json')
                    if jp.is_file():
                        stats['freed_bytes'] += _unlink(jp, dry_run)
                    stats['deleted_clips'] += 1
                else:
                    stats['deleted_snaps'] += 1
                stats['low_space_evictions'] += 1

        stats['free_gib_after'] = round(_free_bytes() / (1024 ** 3), 2)
        if db is not None and not dry_run and (
            stats['deleted_clips'] or stats['deleted_continuous'] or stats['deleted_snaps'] or stats['deleted_logs']
        ):
            StructuredEventLogger(db, log_dir=str(logs_dir)).emit(
                'system', 'retention_run', t, source='system', payload=stats)
    finally:
        if db is not None:
            db.close()

    return stats


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', default='/mnt/babycare-data/babycare/gate-clips')
    p.add_argument('--clip-days', type=float, default=60.0)
    p.add_argument('--continuous-days', type=float, default=14.0)
    p.add_argument('--snap-days', type=float, default=30.0)
    p.add_argument('--log-days', type=float, default=365.0)
    p.add_argument('--min-free-gib', type=float, default=50.0)
    p.add_argument('--dry-run', action='store_true')
    a = p.parse_args(argv)
    res = run_retention(a.data_root, clip_days=a.clip_days, continuous_days=a.continuous_days,
                        snap_days=a.snap_days, log_days=a.log_days,
                        min_free_gib=a.min_free_gib, dry_run=a.dry_run)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
