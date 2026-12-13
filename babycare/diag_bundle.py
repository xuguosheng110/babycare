"""Build a redacted diagnostics tar.gz for colleague trial support."""
import json
import glob
import os
import platform
import re
import sqlite3
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path

from . import feedback as fb

SECRET = re.compile(r'(?i)(pass(word)?|token|secret|key|credential|authorization)')
URL_USER = re.compile(r'(://)([^/@\s]+):([^/@\s]+)@')


def redact(obj):
    if isinstance(obj, dict):
        return {k: ('<redacted>' if SECRET.search(k) else redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if isinstance(obj, str):
        return URL_USER.sub(r'\1<redacted>@', obj)
    return obj


def _read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def _versions():
    out = {'uname': platform.uname()._asdict(), 'python': platform.python_version(), 'time': time.time()}
    try:
        out['git'] = subprocess.check_output(['git', 'rev-parse', 'HEAD'],
                                             cwd='/opt/babycare/app', text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.SubprocessError):
        out['git'] = None
    for cmd, key in ((['/opt/babycare/third_party/go2rtc/current/go2rtc', '-version'], 'go2rtc'),
                     (['ffmpeg', '-version'], 'ffmpeg')):
        try:
            out[key] = subprocess.check_output(cmd, text=True, stderr=subprocess.STDOUT).splitlines()[0]
        except (OSError, subprocess.SubprocessError):
            out[key] = None
    return out


def _self_check():
    checks = {}
    for p in ('/dev/video0', '/dev/snd'):
        checks[p] = os.path.exists(p)
    pixy = sorted(glob.glob('/dev/v4l/by-id/usb-EMEET_EMEET_PIXY_*-video-index0'))
    checks['pixy_by_id'] = {q: os.path.realpath(q) for q in pixy} or None
    for unit in ('cam-service', 'babycare-portal', 'babycare-go2rtc', 'babycare-audio',
                 'babycare-feedback', 'babycare-daily.timer'):
        try:
            checks[unit] = subprocess.check_output(['systemctl', 'is-active', unit],
                                                   text=True, stderr=subprocess.DEVNULL).strip()
        except subprocess.SubprocessError as e:
            checks[unit] = (e.output or str(e)).strip() if getattr(e, 'output', None) else 'unknown'
    return checks


def _config_summary(etc='/etc/babycare'):
    out = {}
    root = Path(etc)
    if not root.is_dir():
        return out
    for path in sorted(root.glob('*.json')) + sorted(root.glob('*.yaml')) + sorted(root.glob('*.yml')):
        try:
            text = path.read_text(errors='replace')
        except OSError:
            out[path.name] = '<unreadable>'
            continue
        try:
            data = json.loads(text)
            out[path.name] = redact(data)
        except ValueError:
            redacted = []
            for line in text.splitlines():
                if SECRET.search(line.split(':', 1)[0] if ':' in line else ''):
                    redacted.append(line.split(':', 1)[0] + ': <redacted>')
                else:
                    redacted.append(URL_USER.sub(r'\1<redacted>@', line))
            out[path.name] = '\n'.join(redacted)
    return out


def _journal(unit, lines=200):
    try:
        return subprocess.check_output(
            ['journalctl', '-u', unit, '-n', str(lines), '--no-pager', '-o', 'short-iso'],
            text=True, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ''


def build_bundle(out_path, db_path, data_root=None, include_clips=False, etc='/etc/babycare'):
    data_root = data_root or os.path.dirname(db_path)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / 'babycare-diag'
        root.mkdir()
        db = fb.connect(db_path)
        meta = {
            'created': time.time(),
            'versions': _versions(),
            'self_check': _self_check(),
            'stats': fb.stats(db),
            'pinned_clips': [{'event_id': e, 'path': p, 'start_ts': s, 'end_ts': en}
                             for e, p, s, en in fb.pinned_clips(db)],
            'recent_events': fb.list_recent(db, 100),
            'config_redacted': _config_summary(etc),
        }
        (root / 'manifest.json').write_text(json.dumps(meta, indent=1))
        for unit in ('babycare-go2rtc', 'babycare-audio', 'babycare-feedback', 'babycare-portal', 'cam-service'):
            text = _journal(unit)
            if text:
                (root / ('journal-%s.txt' % unit)).write_text(text)
        for status in ('/run/babycare/audio-status.json', '/run/babycare/gate-status.json'):
            if os.path.isfile(status):
                (root / Path(status).name).write_text(Path(status).read_text())
        if include_clips:
            clip_dir = root / 'clips'
            clip_dir.mkdir()
            for e, rel, *_ in fb.pinned_clips(db):
                src = Path(data_root) / rel
                if src.is_file() and src.stat().st_size <= 64 * 1024 * 1024:
                    dest = clip_dir / ('%s-%s' % (e, src.name))
                    dest.write_bytes(src.read_bytes())
        db.close()
        with tarfile.open(out_path, 'w:gz') as tar:
            tar.add(root, arcname='babycare-diag')
    return out_path
