"""W4 72-hour soak acceptance verifier for Babycare 2.0 pre-birth freeze.

Audits live board stability over the last ``--hours`` window (default 72 h):
  * Effective timeline coverage >= 99.0%
  * All required systemd services & timers active
  * Recording disk mounted with free space >= 50 GiB
  * Audio continuity usable_window_ratio >= 0.99
  * Zero unresolved critical camera/disk faults
  * Bounded gate process RSS (leak check)

Outputs a structured PASS / FAIL JSON report suitable for CLI or 8088 Portal.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from .gate import intervals

REQUIRED_UNITS = (
    'babycare-go2rtc.service',
    'babycare-audio.service',
    'babycare-gate.service',
    'babycare-portal.service',
    'babycare-panel.service',
    'babycare-alerts.service',
    'babycare-retention.timer',
    'babycare-ipc-watchdog.timer',
    'babycare-daily-digest.timer',
)


def _read_json(path):
    try:
        return json.loads(open(path, encoding='utf-8').read())
    except (OSError, json.JSONDecodeError, TypeError):
        return None


def _check_systemd(units=REQUIRED_UNITS):
    states = {}
    for u in units:
        try:
            r = subprocess.run(['systemctl', 'is-active', u], capture_output=True, text=True, timeout=3)
            states[u] = (r.stdout or '').strip() or 'unknown'
        except (OSError, subprocess.SubprocessError):
            states[u] = 'unavailable'
    return states


def _gate_rss_mb():
    try:
        r = subprocess.run(['ps', '-eo', 'rss,args'], capture_output=True, text=True, timeout=3)
        for line in r.stdout.splitlines():
            if 'babycare.gate.run' in line:
                parts = line.strip().split(None, 1)
                return round(int(parts[0]) / 1024.0, 1)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def compute_coverage(db, start_ts, end_ts):
    """Return fraction of [start_ts, end_ts] covered by intervals rows."""
    rows = db.execute(
        'SELECT start_ts, end_ts FROM intervals WHERE start_ts < ? AND (end_ts IS NULL OR end_ts > ?)',
        (end_ts, start_ts)
    ).fetchall()
    spans = []
    for s, e in rows:
        e = end_ts if e is None else e
        cs, ce = max(s, start_ts), min(e, end_ts)
        if ce > cs:
            spans.append((cs, ce))
    spans.sort()
    covered = 0.0
    prev_e = -1e18
    for s, e in spans:
        if e > prev_e:
            covered += e - max(s, prev_e)
            prev_e = e
    total = max(1.0, end_ts - start_ts)
    return round(min(100.0, covered * 100.0 / total), 2)


def run_soak_audit(data_root, *, run_dir='/run/babycare', hours=72.0, min_coverage_pct=99.0,
                   min_free_gib=50.0, max_rss_mb=400.0, now=None, check_services=True):
    t = time.time() if now is None else float(now)
    start_ts = t - float(hours) * 3600.0
    root = Path(data_root)
    db_path = root / 'babycare.sqlite'
    checks = []

    # 1. Coverage check
    cov_pct = 0.0
    fault_count = 0
    if db_path.is_file():
        db = intervals.connect(str(db_path))
        try:
            cov_pct = compute_coverage(db, start_ts, t)
            fault_count = db.execute(
                "SELECT COUNT(*) FROM alerts WHERE created_ts >= ? AND kind LIKE 'fault_%' AND ack_ts IS NULL",
                (start_ts,)
            ).fetchone()[0]
        finally:
            db.close()
    checks.append({
        'name': 'timeline_coverage',
        'pass': cov_pct >= float(min_coverage_pct),
        'value': f'{cov_pct}%',
        'target': f'>= {min_coverage_pct}% over {hours}h',
    })

    # 2. Disk check
    try:
        du = shutil.disk_usage(root)
        free_gib = round(du.free / (1024 ** 3), 1)
    except OSError:
        free_gib = 0.0
    checks.append({
        'name': 'disk_free_space',
        'pass': free_gib >= float(min_free_gib),
        'value': f'{free_gib} GiB',
        'target': f'>= {min_free_gib} GiB',
    })

    # 3. Audio continuity check
    audio = _read_json(Path(run_dir) / 'audio-status.json') or {}
    usable = float((audio.get('continuity') or {}).get('usable_window_ratio', 0.0))
    checks.append({
        'name': 'audio_continuity',
        'pass': usable >= 0.99,
        'value': round(usable, 4),
        'target': '>= 0.99',
    })

    # 4. Camera alignment check
    shift = _read_json(Path(run_dir) / 'camera-shift.json') or {}
    shifted = bool(shift.get('shifted', False))
    checks.append({
        'name': 'camera_alignment',
        'pass': not shifted,
        'value': 'shifted' if shifted else 'aligned',
        'target': 'aligned',
    })

    # 5. Unacked critical faults
    checks.append({
        'name': 'unacked_faults',
        'pass': fault_count == 0,
        'value': fault_count,
        'target': '0',
    })

    # 6. Services & RSS (on live Linux board)
    if check_services:
        svc = _check_systemd()
        all_active = all(v == 'active' for v in svc.values())
        checks.append({
            'name': 'systemd_units',
            'pass': all_active,
            'value': {k: v for k, v in svc.items() if v != 'active'} or 'all_9_active',
            'target': 'all active',
        })
        rss = _gate_rss_mb()
        checks.append({
            'name': 'gate_rss_memory',
            'pass': rss is not None and rss <= float(max_rss_mb),
            'value': f'{rss} MB' if rss is not None else 'not_running',
            'target': f'<= {max_rss_mb} MB',
        })

    passed = all(c['pass'] for c in checks)
    return {
        'verdict': 'PASS' if passed else 'FAIL',
        'passed': passed,
        'window_hours': hours,
        'checked_at': t,
        'checks': checks,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', default='/mnt/babycare-data/babycare/gate-clips')
    p.add_argument('--run-dir', default='/run/babycare')
    p.add_argument('--hours', type=float, default=72.0)
    p.add_argument('--no-systemd', action='store_true')
    a = p.parse_args(argv)
    rep = run_soak_audit(a.data_root, run_dir=a.run_dir, hours=a.hours, check_services=not a.no_systemd)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0 if rep['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
