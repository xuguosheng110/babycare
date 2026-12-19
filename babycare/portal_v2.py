"""Babycare 2.0 Parent Daily Hub & Growth Analytics Portal (LAN :8088).

Replaces legacy read-only continuous/ portal and absorbs 8099 feedback UI into
one mobile-first LAN hub backed by the unified ``babycare.sqlite``:
  * Real-time status + live snapshot + disk/stream health
  * 3-second one-tap parent care logs (feed + ml, wet/dirty diaper, private mode)
  * Sessionized daily growth summary (sleep/wake/night-wake/away/cry/caregivers)
    with strict 100.0% time-budget closure & 7-day trend comparison
  * Unified timeline with Range-capable MP4 playback + verdict/pin + cry-reason tags
  * Offline-capable LAN SSE real-time alert stream (popup + chime <=2s)

Zero third-party dependencies beyond Python stdlib; strictly LAN-only.
"""
import argparse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import action_verify, feedback, wifi_manager
from .analytics import StructuredEventLogger, persist_daily_summary, summarize_day, summarize_range
from .audio.scenes import public_taxonomy
from .cloud_ai import CloudAIClient, load_cloud_ai_config
from .gate import intervals
from .live_stream import LiveStreamHub
from .ptz_guard import OnvifPtzClient, load_ptz_config
from .soak_audit import run_soak_audit
from .sysmon import BoardMonitor, read_dev_logs

log = logging.getLogger('babycare.portal_v2')
HERE = os.path.dirname(os.path.abspath(__file__))
LOCAL_TZ = timezone(timedelta(hours=8))
LAN_NETS = [ipaddress.ip_network(n) for n in
            ('127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '::1/128')]
DAY_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
SAFE_FILE_RE = re.compile(r'^[A-Za-z0-9._-]{1,160}$')
MAX_BODY = 256 << 10

VALID_CARE_KINDS = (
    'feed_bottle', 'feed_breast', 'feed',
    'diaper_wet', 'diaper_dirty', 'diaper_both',
    'private', 'happy_moment', 'note',
)


def is_lan(ip_str):
    try:
        addr = ipaddress.ip_address(ip_str)
        if getattr(addr, 'ipv4_mapped', None):
            addr = addr.ipv4_mapped
        return any(addr in net for net in LAN_NETS)
    except ValueError:
        return False


def today_str(now_ts=None):
    ts = time.time() if now_ts is None else float(now_ts)
    return datetime.fromtimestamp(ts, LOCAL_TZ).strftime('%Y-%m-%d')


def byte_range(header, size):
    if size <= 0:
        raise ValueError('Empty file')
    if not header:
        return 0, size - 1
    m = re.fullmatch(r'bytes=([0-9]*)-([0-9]*)', header.strip())
    if not m or not any(m.groups()):
        raise ValueError('Invalid Range header')
    left, right = m.groups()
    if not left:
        n = int(right)
        if n <= 0:
            raise ValueError('Invalid suffix range')
        return max(0, size - n), size - 1
    start = int(left)
    end = min(int(right), size - 1) if right else size - 1
    if start >= size or start > end:
        raise ValueError('Unsatisfiable range')
    return start, end


def _read_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError, TypeError):
        return None


class PortalApp:
    """Thread-safe controller owning unified SQLite access, status, timeline & SSE."""

    def __init__(self, data_root, run_dir='/run/babycare', etc_dir='/etc/babycare',
                 go2rtc_url='http://127.0.0.1:1984/api/frame.jpeg?src=ipc_sub',
                 live_rtsp='rtsp://127.0.0.1:8554/ipc_sub'):
        self.data_root = Path(data_root).resolve()
        self.clips_dir = self.data_root / 'clips'
        self.cont_dir = self.data_root / 'continuous'
        self.snaps_dir = self.data_root / 'snapshots'
        self.logs_dir = self.data_root / 'logs'
        self.db_path = self.data_root / 'babycare.sqlite'
        self.run_dir = Path(run_dir)
        self.etc_dir = Path(etc_dir)
        self.go2rtc_url = go2rtc_url
        u = urllib.parse.urlsplit(go2rtc_url or '')
        self.go2rtc_base = f'{u.scheme}://{u.netloc}' if (u.scheme and u.netloc) else ''
        self.live_rtsp = live_rtsp if go2rtc_url else ''
        self.lock = threading.RLock()
        self.muted_until = 0.0
        self.cloud_ai = CloudAIClient(load_cloud_ai_config(str(self.etc_dir / 'cloud-ai.json')))
        self.sysmon = BoardMonitor(self.data_root)
        self.live_hub = LiveStreamHub(
            rtsp_url=self.live_rtsp, fps=20, idle_stop_s=10.0,
            fallback_fetch=lambda: self.get_live_snapshot(use_hub=False)[0],
        )

        os.makedirs(self.data_root, exist_ok=True)
        os.makedirs(self.clips_dir, exist_ok=True)
        os.makedirs(self.cont_dir, exist_ok=True)
        os.makedirs(self.snaps_dir, exist_ok=True)
        os.makedirs(self.logs_dir, exist_ok=True)
        self._init_db()

    def _connect(self):
        db = intervals.connect(str(self.db_path))
        db.execute('PRAGMA foreign_keys = ON')
        db.executescript(feedback.SCHEMA)
        action_verify.ensure_schema(db)
        return db

    def _init_db(self):
        with self.lock:
            db = self._connect()
            db.close()

    def get_status(self):
        now = time.time()
        audio = _read_json(self.run_dir / 'audio-status.json')
        cry = _read_json(self.run_dir / 'cry-status.json')
        sleep = _read_json(self.run_dir / 'sleep-status.json')
        action = _read_json(self.run_dir / 'action-status.json')
        shift = _read_json(self.run_dir / 'camera-shift.json')
        face_st = _read_json(self.run_dir / 'face-status.json')
        dosod_st = _read_json(self.run_dir / 'dosod-status.json')
        active_prof = _read_json(self.etc_dir / 'active-profile.json')

        with self.lock:
            db = self._connect()
            try:
                gate_row = db.execute(
                    'SELECT state, start_ts FROM intervals ORDER BY interval_id DESC LIMIT 1'
                ).fetchone()
                open_alerts = db.execute(
                    'SELECT COUNT(*) FROM alerts WHERE ack_ts IS NULL'
                ).fetchone()[0]
                priv_row = db.execute(
                    'SELECT ts FROM care_logs WHERE is_private=1 ORDER BY ts DESC LIMIT 1'
                ).fetchone()
                feed_row = db.execute(
                    "SELECT ts, kind, amount_ml FROM care_logs "
                    "WHERE kind IN ('feed_bottle','feed_breast','feed') AND ts >= ? "
                    "ORDER BY ts DESC LIMIT 1",
                    (now - 86400.0,),
                ).fetchone()
                diaper_row = db.execute(
                    "SELECT ts, kind FROM care_logs "
                    "WHERE kind IN ('diaper_wet','diaper_dirty','diaper_both') AND ts >= ? "
                    "ORDER BY ts DESC LIMIT 1",
                    (now - 86400.0,),
                ).fetchone()
            finally:
                db.close()

        try:
            du = shutil.disk_usage(self.data_root)
            disk = {
                'path': str(self.data_root),
                'total_gib': round(du.total / (1024 ** 3), 1),
                'free_gib': round(du.free / (1024 ** 3), 1),
                'used_pct': round((du.used * 100.0) / du.total, 1) if du.total else 0.0,
                'low_space': du.free < 50 * (1024 ** 3),
            }
        except OSError:
            disk = None

        audio_fresh = bool(audio and (now - float(audio.get('updated', 0))) < 25.0)
        sleep_fresh = bool(sleep and (now - float(sleep.get('ts', 0))) < 30.0)
        private_active = bool(priv_row and (now - float(priv_row[0])) < 1800.0)

        sleep_cfg = _read_json(self.etc_dir / 'sleep.json') or {}
        sleep_roi_configured = bool(sleep_cfg.get('sleep_roi'))

        return {
            'ts': now,
            'day': today_str(now),
            'gate_state': gate_row[0] if gate_row else 'UNKNOWN',
            'gate_since': gate_row[1] if gate_row else None,
            'sleep': sleep,
            'sleep_roi_configured': sleep_roi_configured,
            'cry': cry,
            'audio': audio,
            'action': action,
            'camera_shift': shift,
            'faceid': face_st,
            'dosod': dosod_st,
            'health': {
                'audio_online': audio_fresh,
                'gate_online': sleep_fresh,
                'disk': disk,
            },
            'active_profile': (active_prof or {}).get('active', 'default'),
            'open_alerts': open_alerts,
            'muted_until': self.muted_until if self.muted_until > now else 0.0,
            'private_mode_active': private_active,
            'last_care': {
                'feed_ts': float(feed_row[0]) if feed_row else None,
                'feed_kind': feed_row[1] if feed_row else None,
                'feed_ml': feed_row[2] if feed_row else None,
                'diaper_ts': float(diaper_row[0]) if diaper_row else None,
                'diaper_kind': diaper_row[1] if diaper_row else None,
            },
        }

    def get_summary(self, day_str=None):
        day = day_str if (day_str and DAY_RE.fullmatch(day_str)) else today_str()
        with self.lock:
            db = self._connect()
            try:
                rep = summarize_day(db, day)
                persist_daily_summary(db, rep)
                return rep
            finally:
                db.close()

    def get_trend(self, days=7, end_day=None):
        n = max(1, min(int(days), 31))
        end = end_day if (end_day and DAY_RE.fullmatch(end_day)) else today_str()
        end_dt = datetime.strptime(end, '%Y-%m-%d')
        start = (end_dt - timedelta(days=n - 1)).strftime('%Y-%m-%d')
        with self.lock:
            db = self._connect()
            try:
                rows = summarize_range(db, start, end)
            finally:
                db.close()
        compact = []
        for r in rows:
            compact.append({
                'day': r['day'],
                'sleep_count': r['sleep']['sleep_count'],
                'total_sleep_h': round(r['sleep']['total_sleep_s'] / 3600.0, 2),
                'longest_sleep_h': round(r['sleep']['longest_sleep_s'] / 3600.0, 2),
                'wake_count': r['sleep']['wake_count'],
                'night_wake_count': r['sleep']['night_wake_count'],
                'away_count': r['away']['away_count'],
                'total_away_min': round(r['away']['total_away_s'] / 60.0, 1),
                'cry_count': r['cry']['cry_count'],
                'feed_count': r['care']['feed_count'],
                'feed_ml_total': r['care']['feed_ml_total'],
                'diaper_wet_count': r['care']['diaper_wet_count'],
                'diaper_dirty_count': r['care']['diaper_dirty_count'],
                'caregiver_visits': r['caregivers']['total_caregiver_visits'],
                'coverage_pct': r['time_budget']['coverage_pct'],
            })
        return {'start': start, 'end': end, 'days': compact}

    def add_care_log(self, body):
        kind = str(body.get('kind') or '').strip()
        if kind not in VALID_CARE_KINDS:
            raise ValueError(f'Unsupported kind: {kind}')
        now = time.time()
        ts = float(body['ts']) if body.get('ts') is not None else now
        amount_ml = float(body['amount_ml']) if body.get('amount_ml') not in (None, '') else None
        if amount_ml is not None and not (0 <= amount_ml <= 1000):
            raise ValueError('amount_ml out of range')
        note = str(body.get('note') or '').strip()[:300]
        is_private = bool(body.get('is_private') or kind == 'private')
        reviewer = str(body.get('reviewer') or '家长').strip()[:48]

        with self.lock:
            db = self._connect()
            try:
                # ±60s accidental double-tap guard (unless force=True; allows historical backfill!)
                if not body.get('force'):
                    recent = db.execute(
                        'SELECT log_id, ts FROM care_logs WHERE kind=? AND ts>=? AND ts<=? ORDER BY ts DESC LIMIT 1',
                        (kind, ts - 60.0, ts + 60.0)
                    ).fetchone()
                    if recent:
                        return {'ok': False, 'duplicate': True, 'existing_id': recent[0],
                                'message': '60 秒内已记录过同类型打点，已自动防重'}
                lid = intervals.add_care_log(
                    db, kind, ts, amount_ml=amount_ml, note=note,
                    is_private=is_private, reviewer=reviewer, created_ts=now)
                evlog = StructuredEventLogger(db, log_dir=str(self.logs_dir))
                evlog.emit('care_log', kind, ts, source='manual_parent', subject=reviewer,
                           payload={'log_id': lid, 'amount_ml': amount_ml, 'note': note, 'is_private': is_private})
                return {'ok': True, 'log_id': lid, 'kind': kind, 'ts': ts, 'amount_ml': amount_ml}
            finally:
                db.close()

    def delete_care_log(self, log_id):
        with self.lock:
            db = self._connect()
            try:
                cur = db.execute('DELETE FROM care_logs WHERE log_id=?', (int(log_id),))
                db.commit()
                return {'ok': cur.rowcount > 0, 'deleted': cur.rowcount}
            finally:
                db.close()

    def submit_feedback(self, body):
        """Record verdict (correct/false_positive/missed) or cry_reason & auto-pin clip."""
        event_id = str(body.get('event_id') or '').strip()
        verdict = str(body.get('verdict') or 'correct').strip()
        kind = str(body.get('kind') or 'clip').strip()[:32]
        note = str(body.get('note') or '').strip()[:300]
        cry_reason = str(body.get('cry_reason') or '').strip()[:32]
        reviewer = str(body.get('reviewer') or '家长').strip()[:48]
        clip_file = str(body.get('clip_file') or '').strip()
        start_ts = float(body.get('start_ts') or time.time())
        end_ts = float(body.get('end_ts') or start_ts)

        if not event_id:
            event_id = f'manual-{int(start_ts)}'
        if verdict not in feedback.VERDICTS:
            raise ValueError(f'Invalid verdict: {verdict}')
        full_note = f'[{cry_reason}] {note}'.strip() if cry_reason else note

        with self.lock:
            db = self._connect()
            try:
                existing_ev = db.execute('SELECT kind FROM events WHERE event_id=?', (event_id,)).fetchone()
                if existing_ev is None:
                    feedback.add_event(db, event_id, kind, start_ts,
                                       source='reviewer' if verdict == 'missed' else 'pipeline',
                                       end_ts=end_ts)
                elif kind and kind != 'clip' and existing_ev[0] != kind:
                    db.execute('UPDATE events SET kind=? WHERE event_id=?', (kind, event_id))
                if clip_file and SAFE_FILE_RE.fullmatch(clip_file):
                    feedback.attach_clip(db, event_id, f'clips/{clip_file}', start_ts, end_ts, pinned=1)
                feedback.mark(db, event_id, verdict, note=full_note, reviewer=reviewer)
                evlog = StructuredEventLogger(db, log_dir=str(self.logs_dir))
                evlog.emit('feedback', verdict, time.time(), source='manual_parent', subject=reviewer,
                           payload={'event_id': event_id, 'kind': kind, 'cry_reason': cry_reason,
                                    'note': note, 'clip_file': clip_file, 'pinned': True})
                db.commit()
                return {'ok': True, 'event_id': event_id, 'verdict': verdict, 'pinned': True}
            finally:
                db.close()

    def get_history_days(self, limit=60):
        """Return available archived dates (>= 2020-01-01) with per-day activity counts."""
        buckets = {}

        def _slot(d):
            if not d or not DAY_RE.fullmatch(d) or d < '2020-01-01':
                return None
            return buckets.setdefault(d, {
                'day': d, 'events': 0, 'clips': 0, 'snapshots': 0, 'care_logs': 0, 'cries': 0,
            })

        _slot(today_str())
        with self.lock:
            db = self._connect()
            try:
                for d, cnt in db.execute(
                    "SELECT day, COUNT(*) FROM event_log WHERE day >= '2020-01-01' GROUP BY day"
                ):
                    s = _slot(d)
                    if s:
                        s['events'] += int(cnt)
                for ts, in db.execute('SELECT ts FROM care_logs WHERE ts >= 1577836800'):
                    s = _slot(today_str(float(ts)))
                    if s:
                        s['care_logs'] += 1
                for ts, in db.execute('SELECT start_ts FROM cry_events WHERE start_ts >= 1577836800'):
                    s = _slot(today_str(float(ts)))
                    if s:
                        s['cries'] += 1
                for ts, in db.execute('SELECT ts FROM snapshots WHERE ts >= 1577836800'):
                    s = _slot(today_str(float(ts)))
                    if s:
                        s['snapshots'] += 1
            finally:
                db.close()

        if self.clips_dir.is_dir():
            for jp in self.clips_dir.glob('*.json'):
                meta = _read_json(jp)
                if not meta or not meta.get('file'):
                    continue
                act = meta.get('actual') or [meta.get('start')]
                if not act or act[0] is None or float(act[0]) < 1577836800:
                    continue
                s = _slot(today_str(float(act[0])))
                if s:
                    s['clips'] += 1

        days = sorted(buckets.values(), key=lambda x: x['day'], reverse=True)[:max(1, int(limit))]
        for row in days:
            row['has_data'] = bool(
                row['events'] or row['clips'] or row['snapshots'] or row['care_logs'] or row['cries']
            )
        return {'today': today_str(), 'total_days': len(days), 'days': days}

    def get_timeline(self, day_str=None, limit=400):
        day = day_str if (day_str and DAY_RE.fullmatch(day_str)) else today_str()
        dt0 = datetime.strptime(day, '%Y-%m-%d').replace(tzinfo=LOCAL_TZ)
        win_s, win_e = dt0.timestamp(), (dt0 + timedelta(days=1)).timestamp()
        core_items = []
        sound_items = []

        with self.lock:
            db = self._connect()
            try:
                # Feedback verdict map
                verdicts = {}
                for eid, _, v in feedback.latest_verdicts(db):
                    verdicts[eid] = v
                pinned_paths = {r[1] for r in feedback.pinned_clips(db)}

                # 1. Manual care logs (never truncated by noisy sound logs)
                for lid, kind, ts, ml, note, priv, rev in db.execute(
                    'SELECT log_id, kind, ts, amount_ml, note, is_private, reviewer '
                    'FROM care_logs WHERE ts >= ? AND ts < ? ORDER BY ts DESC', (win_s, win_e)
                ):
                    core_items.append({
                        'type': 'care_log', 'id': lid, 'kind': kind, 'ts': ts,
                        'amount_ml': ml, 'note': note, 'is_private': bool(priv), 'reviewer': rev,
                    })

                # 2. Cry events
                for cid, eid, s, e, dur, sc in db.execute(
                    'SELECT cry_id, event_id, start_ts, end_ts, duration_s, trigger_score '
                    'FROM cry_events WHERE start_ts >= ? AND start_ts < ? ORDER BY start_ts DESC', (win_s, win_e)
                ):
                    core_items.append({
                        'type': 'cry', 'id': cid, 'event_id': eid, 'ts': s, 'end_ts': e,
                        'duration_s': round(dur, 1) if dur else None,
                        'score': round(sc, 3) if sc else None,
                        'verdict': verdicts.get(eid),
                    })

                # 3. Caregiver interactions
                for iid, pid, name, role, kind, s, e, dur, lat in db.execute(
                    'SELECT interaction_id, person_id, person_name, role, kind, start_ts, end_ts, duration_s, cry_response_latency_s '
                    'FROM caregiver_interactions WHERE start_ts >= ? AND start_ts < ? ORDER BY start_ts DESC', (win_s, win_e)
                ):
                    core_items.append({
                        'type': 'caregiver', 'id': iid, 'person_id': pid, 'person_name': name or role,
                        'role': role, 'kind': kind, 'ts': s, 'end_ts': e,
                        'duration_s': round(dur, 1) if dur else None,
                        'cry_response_latency_s': lat,
                    })

                # 4. Sleep transitions (valid spans >= 60s)
                for sid, st, s, e, dur in db.execute(
                    'SELECT sleep_id, state, start_ts, end_ts, duration_s '
                    'FROM sleep_intervals WHERE start_ts >= ? AND start_ts < ? ORDER BY start_ts DESC', (win_s, win_e)
                ):
                    if dur is not None and dur < 60.0:
                        continue
                    core_items.append({
                        'type': 'sleep', 'id': sid, 'state': st, 'ts': s, 'end_ts': e,
                        'duration_s': round(dur, 1) if dur else None,
                    })

                # 5a. Sound scenes queried independently (capped so they never push clips/cares off timeline!)
                for lid, ts, etype, subj, pjson in db.execute(
                    'SELECT log_id, ts, event_type, subject, payload_json '
                    'FROM event_log WHERE day=? AND category="sound" ORDER BY ts DESC LIMIT 120',
                    (day,),
                ):
                    pl = json.loads(pjson) if pjson else {}
                    sound_items.append({
                        'type': 'sound',
                        'id': lid,
                        'scene': etype,
                        'zh': pl.get('zh') or etype,
                        'icon': pl.get('icon') or '🎙️',
                        'top_zh': pl.get('top_zh') or subj or '',
                        'top_label': pl.get('top_label') or '',
                        'score': pl.get('score'),
                        'ts': ts,
                    })

                # 5b. Raw structured event_log tail (up to 400 rows)
                raw_logs = []
                for lid, ts, cat, etype, src, subj, dur, pjson in db.execute(
                    'SELECT log_id, ts, category, event_type, source, subject, duration_s, payload_json '
                    'FROM event_log WHERE day=? ORDER BY ts DESC LIMIT ?', (day, min(max(limit, 300), 500))
                ):
                    pl = json.loads(pjson) if pjson else {}
                    raw_logs.append({
                        'log_id': lid, 'ts': ts, 'category': cat, 'event_type': etype,
                        'source': src, 'subject': subj, 'duration_s': dur,
                        'payload': pl,
                    })
            finally:
                db.close()

        # 6. Recorded MP4 clips under clips/ matching this day
        clips = []
        if self.clips_dir.is_dir():
            for jp in sorted(self.clips_dir.glob('*.json'), reverse=True):
                meta = _read_json(jp)
                if not meta or not meta.get('file'):
                    continue
                actual = meta.get('actual') or [meta.get('start'), meta.get('end')]
                if not actual or actual[0] is None:
                    continue
                s = float(actual[0])
                e = float(actual[1]) if len(actual) > 1 and actual[1] is not None else s
                if not (win_s <= s < win_e):
                    continue
                fname = meta['file']
                if not SAFE_FILE_RE.fullmatch(fname) or not (self.clips_dir / fname).is_file():
                    continue
                eids = meta.get('event_ids') if isinstance(meta.get('event_ids'), list) else []
                eid = meta.get('event_id') or (eids[0] if eids else None) or jp.stem
                clips.append({
                    'type': 'clip',
                    'event_id': eid,
                    'file': fname,
                    'url': '/media/' + urllib.parse.quote(fname),
                    'ts': s,
                    'end_ts': e,
                    'duration_s': meta.get('duration_s'),
                    'verdict': verdicts.get(eid),
                    'pinned': f'clips/{fname}' in pinned_paths,
                })

        # Preserve ALL core items (care_logs, cries, caregivers, sleep) and clips unconditionally;
        # fill only remaining budget up to `limit` with newest sound_items so early care logs are never dropped!
        must_keep = list(core_items) + list(clips)
        sound_budget = max(0, int(limit) - len(must_keep))
        items = must_keep + sound_items[:sound_budget]
        items.sort(key=lambda x: x.get('ts') or 0.0, reverse=True)
        snaps = self.get_day_snapshots(day)
        cont = self.get_continuous_segments(day)
        return {
            'day': day,
            'items': items,
            'clips': clips[:300],
            'snapshots': snaps,
            'continuous': cont,
            'event_logs': raw_logs,
            'counts': {
                'clips': len(clips),
                'snapshots': len(snaps),
                'continuous': len(cont),
                'sound': len(sound_items),
                'raw_logs': len(raw_logs),
            },
        }

    def get_day_snapshots(self, day_str=None, limit=300):
        """List static periodic JPEG snapshots captured for a given day (timelapse audit trail)."""
        day = day_str if (day_str and DAY_RE.fullmatch(day_str)) else today_str()
        win_s = datetime.strptime(day, '%Y-%m-%d').replace(tzinfo=timezone(timedelta(hours=8))).timestamp()
        win_e = win_s + 86400.0
        seen = set()
        snaps = []
        with self.lock:
            db = self._connect()
            try:
                rows = db.execute(
                    'SELECT ts, state, path FROM snapshots WHERE ts >= ? AND ts < ? ORDER BY ts DESC LIMIT ?',
                    (win_s, win_e, limit),
                ).fetchall()
            finally:
                db.close()
        for ts, state, rel_path in rows:
            fname = os.path.basename(str(rel_path or ''))
            if not fname or fname in seen or not SAFE_FILE_RE.fullmatch(fname):
                continue
            p = self.snaps_dir / fname
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_size <= 0:
                continue
            seen.add(fname)
            snaps.append({
                'file': fname,
                'ts': float(ts),
                'state': str(state or 'STILL'),
                'size_kb': round(st.st_size / 1024.0, 1),
                'url': '/snapshots/' + urllib.parse.quote(fname),
            })
        if self.snaps_dir.is_dir() and len(snaps) < limit:
            for p in sorted(self.snaps_dir.glob('*.jpg'), reverse=True):
                if len(snaps) >= limit:
                    break
                if p.name in seen or not SAFE_FILE_RE.fullmatch(p.name):
                    continue
                m = re.fullmatch(r'(\d+)-([A-Z]+)\.jpg', p.name)
                if not m:
                    continue
                ts = float(int(m.group(1)))
                if not (win_s <= ts < win_e):
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_size <= 0:
                    continue
                seen.add(p.name)
                snaps.append({
                    'file': p.name,
                    'ts': ts,
                    'state': m.group(2),
                    'size_kb': round(st.st_size / 1024.0, 1),
                    'url': '/snapshots/' + urllib.parse.quote(p.name),
                })
        snaps.sort(key=lambda x: x['ts'], reverse=True)
        return snaps[:limit]

    def get_continuous_segments(self, day_str=None):
        """List 24/7 continuous lossless 10-min archive segments for a given day."""
        day = day_str if (day_str and DAY_RE.fullmatch(day_str)) else today_str()
        prefix = 'cont-' + day.replace('-', '') + '-'
        segs = []
        if self.cont_dir.is_dir():
            for p in sorted(self.cont_dir.glob(prefix + '*.mp4'), reverse=True):
                if not SAFE_FILE_RE.fullmatch(p.name):
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_size <= 0:
                    continue
                hhmmss = p.stem.split('-')[-1]
                label = f'{hhmmss[:2]}:{hhmmss[2:4]}:{hhmmss[4:6]}' if len(hhmmss) == 6 else p.stem
                segs.append({
                    'file': p.name,
                    'time_label': label,
                    'size_mib': round(st.st_size / (1024 * 1024), 1),
                    'mtime': st.st_mtime,
                    'url': '/continuous/' + urllib.parse.quote(p.name),
                })
        return segs

    def get_live_snapshot(self, use_hub=True):
        """Return instant cached live JPEG from active hub, else go2rtc, else saved snapshot."""
        if use_hub and hasattr(self, 'live_hub'):
            cached = self.live_hub.latest_frame(max_age_s=2.5)
            if cached:
                return cached, 'live_hub'
        if self.go2rtc_url:
            try:
                with urllib.request.urlopen(self.go2rtc_url, timeout=2.5) as r:
                    data = r.read()
                    if data and data[:2] == b'\xff\xd8':
                        return data, 'live'
            except Exception:
                pass
        if self.snaps_dir.is_dir():
            snaps = sorted(self.snaps_dir.glob('*.jpg'), key=lambda p: p.stat().st_mtime, reverse=True)
            if snaps:
                return snaps[0].read_bytes(), snaps[0].name
        return None, None

    def get_alerts(self, limit=30):
        with self.lock:
            db = self._connect()
            try:
                rows = db.execute(
                    'SELECT alert_id, kind, severity, event_id, title, body, created_ts, ack_ts, muted_until_ts '
                    'FROM alerts ORDER BY created_ts DESC LIMIT ?', (limit,)
                ).fetchall()
                return [
                    dict(zip(('alert_id', 'kind', 'severity', 'event_id', 'title', 'body',
                              'created_ts', 'ack_ts', 'muted_until_ts'), r))
                    for r in rows
                ]
            finally:
                db.close()

    def ack_alert(self, alert_id=None):
        now = time.time()
        with self.lock:
            db = self._connect()
            try:
                if alert_id is None:
                    db.execute('UPDATE alerts SET ack_ts=? WHERE ack_ts IS NULL', (now,))
                else:
                    db.execute('UPDATE alerts SET ack_ts=? WHERE alert_id=?', (now, int(alert_id)))
                db.commit()
                return {'ok': True, 'ack_ts': now}
            finally:
                db.close()

    def mute_alerts(self, minutes=15):
        mins = max(0, min(int(minutes), 180))
        self.muted_until = time.time() + mins * 60.0 if mins > 0 else 0.0
        return {'ok': True, 'muted_until': self.muted_until, 'minutes': mins}

    def get_alert_policy(self):
        """Return non-secret alert throttling & digest-separation policy from alerts.json."""
        from .alerts.engine import load_alerts_config
        cfg = load_alerts_config(str(self.etc_dir / 'alerts.json'))
        return {
            'cry_push_enabled': bool(cfg.get('cry_push_enabled', True)),
            'cry_min_duration_s': float(cfg.get('cry_min_duration_s', 0.0)),
            'cry_cooldown_s': float(cfg.get('cry_cooldown_s', 300.0)),
            'cry_max_per_hour': int(cfg.get('cry_max_per_hour', 6)),
            'digest_enabled': bool(cfg.get('digest_enabled', True)),
            'digest_fallback_to_alerts': bool(cfg.get('digest_fallback_to_alerts', False)),
            'alerts_webhook_configured': bool(cfg.get('feishu_webhook')),
            'digest_webhook_configured': bool(cfg.get('digest_feishu_webhook')),
        }

    def update_alert_policy(self, body):
        """Persist non-secret alert frequency & channel separation settings to alerts.json."""
        if not isinstance(body, dict):
            raise ValueError('JSON object required')
        path = self.etc_dir / 'alerts.json'
        cur = _read_json(path) or {}
        if 'cry_push_enabled' in body:
            cur['cry_push_enabled'] = bool(body['cry_push_enabled'])
        if 'cry_cooldown_s' in body:
            cur['cry_cooldown_s'] = round(max(30.0, min(3600.0, float(body['cry_cooldown_s']))), 1)
        if 'cry_min_duration_s' in body:
            cur['cry_min_duration_s'] = round(max(0.0, min(120.0, float(body['cry_min_duration_s']))), 1)
        if 'cry_max_per_hour' in body:
            cur['cry_max_per_hour'] = max(1, min(60, int(body['cry_max_per_hour'])))
        if 'digest_enabled' in body:
            cur['digest_enabled'] = bool(body['digest_enabled'])
        if 'digest_fallback_to_alerts' in body:
            cur['digest_fallback_to_alerts'] = bool(body['digest_fallback_to_alerts'])
        os.makedirs(str(self.etc_dir), exist_ok=True)
        payload = json.dumps(cur, ensure_ascii=False, indent=2) + '\n'
        tmp = str(path) + '.tmp'
        try:
            with open(tmp, 'w', encoding='utf-8') as f:
                f.write(payload)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, str(path))
        except PermissionError:
            # Parent /etc/babycare may be root-owned while alerts.json is babycare-writable
            with open(str(path), 'w', encoding='utf-8') as f:
                f.write(payload)
        return {'ok': True, **self.get_alert_policy()}

    def get_ai_daily_report(self, day_str=None):
        day = day_str if (day_str and DAY_RE.fullmatch(day_str)) else today_str()
        eid = f'daily-report-{day}'
        with self.lock:
            db = self._connect()
            try:
                row = db.execute(
                    'SELECT review_id, model, summary, cost_cny, status, created_ts '
                    'FROM vlm_reviews WHERE event_id=? AND status="ok" ORDER BY created_ts DESC LIMIT 1',
                    (eid,)
                ).fetchone()
                spent = self.cloud_ai.today_spent_cny(db)
            finally:
                db.close()
        resolved_mdl = (
            self.cloud_ai._resolved_model
            or (row[1] if row else None)
            or self.cloud_ai.cfg.get('model')
        )
        return {
            'day': day,
            'enabled': self.cloud_ai.enabled,
            'provider': self.cloud_ai.cfg.get('provider'),
            'model': resolved_mdl,
            'configured_model': self.cloud_ai.cfg.get('model'),
            'auto_latest_model': bool(self.cloud_ai.cfg.get('auto_latest_model') or str(self.cloud_ai.cfg.get('model') or '').lower() in ('auto', 'latest')),
            'spent_cny': spent,
            'budget_cny': self.cloud_ai.cfg.get('daily_budget_cny', 20.0),
            'report': dict(zip(('review_id', 'model', 'summary', 'cost_cny', 'status', 'created_ts'), row)) if row else None,
        }

    def generate_ai_daily_report(self, day_str=None):
        day = day_str if (day_str and DAY_RE.fullmatch(day_str)) else today_str()
        summary = self.get_summary(day)
        trend = self.get_trend(days=7, end_day=day)
        with self.lock:
            db = self._connect()
            try:
                return self.cloud_ai.generate_daily_report(db, summary, trend=trend, log_dir=str(self.logs_dir))
            finally:
                db.close()

    def lock_camera_home(self, ptz_client=None):
        """Save current PTZ position as ONVIF home preset AND capture visual reference frame."""
        ptz_cfg = load_ptz_config(str(self.etc_dir / 'ptz.json'))
        ref_path = ptz_cfg.get('ref_frame_path') or str(self.data_root / 'camera-ref.jpg')
        jpg, src = self.get_live_snapshot()
        ref_saved = False
        if jpg:
            try:
                os.makedirs(os.path.dirname(ref_path), exist_ok=True)
                tmp = ref_path + '.tmp'
                with open(tmp, 'wb') as f:
                    f.write(jpg)
                os.replace(tmp, ref_path)
                ref_saved = True
            except OSError as e:
                log.warning('Could not write camera-ref.jpg: %s', e)
        ptz_res = {'ok': False, 'reason': 'ptz_not_configured'}
        cli = ptz_client or OnvifPtzClient.from_config(ptz_cfg)
        if cli is not None:
            try:
                ptz_res = cli.set_preset(
                    token=ptz_cfg.get('home_preset_token', '1'),
                    name=ptz_cfg.get('home_preset_name', 'babycare_crib'))
            except Exception as e:
                ptz_res = {'ok': False, 'error': str(e)}
        with self.lock:
            db = self._connect()
            try:
                StructuredEventLogger(db, log_dir=str(self.logs_dir)).emit(
                    'camera', 'lock_home', source='manual_parent',
                    payload={'ref_saved': ref_saved, 'ptz': ptz_res})
            finally:
                db.close()
        return {'ok': bool(ref_saved or ptz_res.get('ok')), 'ref_saved': ref_saved, 'ptz': ptz_res}

    def goto_camera_home(self, ptz_client=None):
        """Command ONVIF PTZ back to saved crib home preset."""
        ptz_cfg = load_ptz_config(str(self.etc_dir / 'ptz.json'))
        cli = ptz_client or OnvifPtzClient.from_config(ptz_cfg)
        if cli is None:
            return {'ok': False, 'error': 'ONVIF PTZ 凭据未配置'}
        try:
            res = cli.goto_preset(token=ptz_cfg.get('home_preset_token', '1'))
            with self.lock:
                db = self._connect()
                try:
                    StructuredEventLogger(db, log_dir=str(self.logs_dir)).emit(
                        'camera', 'manual_goto_home', source='manual_parent', payload=res)
                finally:
                    db.close()
            return res
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    def _wifi_helper(self, req, timeout=30.0):
        """Invoke wifi_manager via root watchdog Unix socket (/run/babycare-wifi/wifi.sock),
        compatible with NoNewPrivileges=yes; falls back to direct local call in tests."""
        for sock_path in (str(self.run_dir / 'wifi.sock'), wifi_manager.DEFAULT_SOCK_PATH):
            res = wifi_manager.rpc_call(req, sock_path=sock_path, timeout=timeout)
            if res is not None:
                return res
        cfg = wifi_manager.load_wifi_ap_config(str(self.etc_dir / 'wifi-ap.json'))
        return wifi_manager.handle_rpc_request(req, cfg=cfg)

    def get_wifi_status(self):
        cfg = wifi_manager.load_wifi_ap_config(str(self.etc_dir / 'wifi-ap.json'))
        for st_p in (self.run_dir / 'wifi-status.json', Path(wifi_manager.DEFAULT_STATUS_PATH)):
            cached = _read_json(st_p)
            if cached and (time.time() - float(cached.get('ts') or 0)) < 12.0:
                return cached
        return wifi_manager.get_wifi_status(cfg)

    def scan_wifi(self):
        return self._wifi_helper({'cmd': 'scan'}, timeout=16.0)

    def start_wifi_ap(self):
        return self._wifi_helper({'cmd': 'ap-start'}, timeout=35.0)

    def stop_wifi_ap(self):
        return self._wifi_helper({'cmd': 'ap-stop'}, timeout=35.0)

    def connect_wifi(self, body):
        ssid = str(body.get('ssid') or '').strip()
        pwd = str(body.get('password') or '')
        if not ssid:
            raise ValueError('ssid required')
        return self._wifi_helper({'cmd': 'connect', 'ssid': ssid, 'password': pwd}, timeout=65.0)

    def get_soak_audit(self, hours=72.0):
        return run_soak_audit(str(self.data_root), run_dir=str(self.run_dir), hours=float(hours))

    def get_system_metrics(self):
        res = self.sysmon.sample()
        res['live_viewers'] = self.live_hub.active_viewers if hasattr(self, 'live_hub') else 0
        return res

    def get_overlay_state(self):
        return _read_json(self.run_dir / 'overlay-state.json') or {
            'ts': 0, 'frame_wh': [640, 360], 'gate_state': 'UNKNOWN',
            'sleep_state': 'UNKNOWN', 'motion': 0.0, 'persons': 0,
            'boxes': [], 'sleep_roi': None, 'faces': [], 'props': [],
        }

    def get_audio_scenes(self, day_str=None):
        """Return live multi-scheme YAMNet telemetry + daily persisted sound-scene counts."""
        day = day_str if (day_str and DAY_RE.fullmatch(day_str)) else today_str()
        live = _read_json(self.run_dir / 'cry-status.json') or {}
        tax = public_taxonomy()
        daily_counts = {k: {'count': 0, 'last_ts': None, 'last_zh': '', 'last_score': None} for k in tax['scenes']}
        recent_events = []

        with self.lock:
            db = self._connect()
            try:
                for lid, ts, etype, subj, pjson in db.execute(
                    'SELECT log_id, ts, event_type, subject, payload_json '
                    'FROM event_log WHERE day=? AND category="sound" ORDER BY ts DESC LIMIT 200',
                    (day,),
                ):
                    pl = json.loads(pjson) if pjson else {}
                    slot = daily_counts.setdefault(etype, {'count': 0, 'last_ts': None, 'last_zh': '', 'last_score': None})
                    slot['count'] += 1
                    if slot['last_ts'] is None:
                        slot['last_ts'] = ts
                        slot['last_zh'] = pl.get('top_zh') or subj or ''
                        slot['last_score'] = pl.get('score')
                    if len(recent_events) < 25:
                        recent_events.append({
                            'id': lid,
                            'ts': ts,
                            'scene': etype,
                            'zh': pl.get('zh') or etype,
                            'icon': pl.get('icon') or '🎙️',
                            'top_zh': pl.get('top_zh') or subj or '',
                            'top_label': pl.get('top_label') or '',
                            'score': pl.get('score'),
                        })
                # Also count today's cry_events for baby_distress summary card
                win_s = datetime.strptime(day, '%Y-%m-%d').replace(tzinfo=timezone(timedelta(hours=8))).timestamp()
                win_e = win_s + 86400.0
                cry_rows = db.execute(
                    'SELECT start_ts, trigger_score FROM cry_events WHERE start_ts >= ? AND start_ts < ? ORDER BY start_ts DESC',
                    (win_s, win_e),
                ).fetchall()
                daily_counts['baby_distress']['count'] = len(cry_rows)
                if cry_rows:
                    daily_counts['baby_distress']['last_ts'] = cry_rows[0][0]
                    daily_counts['baby_distress']['last_zh'] = '哭声波次'
                    daily_counts['baby_distress']['last_score'] = round(float(cry_rows[0][1] or 0.0), 3)
            finally:
                db.close()

        return {
            'day': day,
            'live': {
                'ts': live.get('ts'),
                'active_scheme': live.get('active_scheme', 'max_baby_crying'),
                'open': bool(live.get('open')),
                'last_score': live.get('last_score'),
                'noise_floor_db': live.get('noise_floor_db'),
                'invoke_ms_p50': live.get('invoke_ms_p50'),
                'windows': live.get('windows', 0),
                'skipped_quiet': live.get('skipped_quiet', 0),
                'scheme_scores': live.get('scheme_scores') or {},
                'scheme_fires': live.get('scheme_fires') or {},
                'top_labels': live.get('top_labels') or [],
                'scenes': live.get('scenes') or {},
                'recent_scenes': live.get('recent_scenes') or [],
            },
            'daily': daily_counts,
            'recent_events': recent_events,
            'taxonomy': tax,
        }

    def get_dev_logs(self, unit='all', level='all', lines=150, query='', since='24h ago'):
        res = read_dev_logs(unit=unit, level=level, lines=lines, query=query, since=since)
        res['faults'] = self.get_alerts(limit=25)
        return res

    def get_action_candidates(self, day_str=None):
        day = day_str if (day_str and DAY_RE.fullmatch(day_str)) else today_str()
        with self.lock:
            db = self._connect()
            try:
                return action_verify.list_action_candidates(db, clips_dir=self.clips_dir, day_str=day)
            finally:
                db.close()

    @staticmethod
    def _extract_clip_frame(clip_path: Path):
        """Extract a representative keyframe (~40% into clip, past pre-roll) as JPEG bytes."""
        try:
            import cv2
            cap = cv2.VideoCapture(str(clip_path))
            if not cap.isOpened():
                return None
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if total > 5:
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * 0.4))
            ok, frame = cap.read()
            if not ok or frame is None:
                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, frame = cap.read()
            cap.release()
            if not ok or frame is None:
                return None
            ok_enc, enc = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
            return enc.tobytes() if ok_enc else None
        except Exception:
            return None

    def _get_candidate_frame(self, cand_id, start_ts=None, clip_file=''):
        """Resolve the truthful JPEG frame for VLM verification.

        * ``live-*`` -> current live camera frame
        * Historical candidate -> prefer frame extracted from overlapping MP4 clip,
          then nearest saved snapshot within ±120s of ``start_ts``; fall back to live
          only if the candidate occurred within the last 90 seconds.
        """
        if str(cand_id).startswith('live-'):
            jpg, _ = self.get_live_snapshot()
            return jpg, 'live'

        ts_f = float(start_ts) if start_ts not in (None, '') else None
        cfile = str(clip_file or '').strip()
        if not cfile and ts_f is not None:
            cfile = action_verify._find_overlapping_clip(self.clips_dir, ts_f, ts_f) or ''
        if cfile and SAFE_FILE_RE.fullmatch(os.path.basename(cfile)):
            cpath = self.clips_dir / os.path.basename(cfile)
            if cpath.is_file():
                jpg = self._extract_clip_frame(cpath)
                if jpg:
                    return jpg, f'clip:{os.path.basename(cfile)}'

        if ts_f is not None:
            with self.lock:
                db = self._connect()
                try:
                    row = db.execute(
                        'SELECT ts, path FROM snapshots WHERE ts >= ? AND ts <= ? '
                        'ORDER BY ABS(ts - ?) ASC LIMIT 1',
                        (ts_f - 120.0, ts_f + 120.0, ts_f),
                    ).fetchone()
                finally:
                    db.close()
            if row and row[1]:
                rel = str(row[1]).replace('\\', '/')
                spath = (self.data_root / rel).resolve()
                try:
                    if spath.is_relative_to(self.data_root.resolve()) and spath.is_file():
                        return spath.read_bytes(), f'snapshot:{os.path.basename(rel)}'
                except ValueError:
                    pass

        if ts_f is None or abs(time.time() - ts_f) <= 90.0:
            jpg, _ = self.get_live_snapshot()
            return jpg, 'live_fallback'
        return None, 'no_historical_frame'

    def verify_action_candidate_vlm(self, body):
        cand_id = str(body.get('cand_id') or '').strip()
        if not cand_id:
            raise ValueError('cand_id required')
        jpg, frame_src = self._get_candidate_frame(
            cand_id,
            start_ts=body.get('start_ts'),
            clip_file=body.get('clip_file') or '',
        )
        if not jpg:
            return {
                'ok': False,
                'status': frame_src or 'no_snapshot',
                'error': '该历史时段未留存可复核的录像或抓拍帧',
            }
        # Auto-detect faces locally with YuNet if available so adult faces are blurred fail-closed
        face_boxes = []
        try:
            import cv2
            import numpy as np
            from .plugins.faceid import load_faceid_config
            from .plugins.faceid.detect import FaceDetector
            fcfg = load_faceid_config(str(self.etc_dir / 'faceid.json'))
            if os.path.isfile(fcfg.get('detect_model', '')):
                det = FaceDetector(fcfg['detect_model'], 0.55, max_side=640)
                img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
                if img is not None:
                    face_boxes = [f.box for f in det.detect(img)]
        except Exception:
            pass
        with self.lock:
            db = self._connect()
            try:
                res = action_verify.verify_candidate_vlm(
                    db, self.cloud_ai, cand_id, jpg,
                    context_text=str(body.get('context') or ''),
                    adult_face_boxes=face_boxes,
                    day_str=body.get('day'),
                    start_ts=body.get('start_ts'),
                    source_kind=str(body.get('source_kind') or 'candidate'),
                    log_dir=str(self.logs_dir),
                )
                if isinstance(res, dict):
                    res['frame_source'] = frame_src
                return res
            finally:
                db.close()

    def confirm_action_candidate(self, body):
        cand_id = str(body.get('cand_id') or '').strip()
        verified_action = str(body.get('verified_action') or '').strip()
        if not cand_id or not verified_action:
            raise ValueError('cand_id and verified_action required')
        with self.lock:
            db = self._connect()
            try:
                return action_verify.confirm_action_candidate(
                    db, cand_id, verified_action,
                    day_str=body.get('day'),
                    source_kind=str(body.get('source_kind') or 'candidate'),
                    start_ts=body.get('start_ts'),
                    end_ts=body.get('end_ts'),
                    amount_ml=body.get('amount_ml'),
                    note=str(body.get('note') or ''),
                    reviewer=str(body.get('reviewer') or '家长'),
                    clip_file=str(body.get('clip_file') or ''),
                    log_dir=str(self.logs_dir),
                )
            finally:
                db.close()

    def export_growth_report(self, fmt='csv', days=7, end_day=None):
        """Export multi-day structured growth summary as Excel-ready CSV (UTF-8 BOM) or Markdown."""
        tr = self.get_trend(days=days, end_day=end_day)
        rows = tr['days']
        start, end = tr['start'], tr['end']
        if fmt == 'md':
            tot_sleep = sum(r['total_sleep_h'] for r in rows)
            tot_feeds = sum(r['feed_count'] for r in rows)
            tot_ml = sum(r['feed_ml_total'] for r in rows)
            tot_wet = sum(r['diaper_wet_count'] for r in rows)
            tot_dirty = sum(r['diaper_dirty_count'] for r in rows)
            tot_night = sum(r['night_wake_count'] for r in rows)
            n = max(1, len(rows))
            lines = [
                f'# Babycare 成长与照护随访报表（{start} 至 {end}）',
                '',
                f'- 周期天数：{len(rows)} 天（日均睡眠 {tot_sleep / n:.2f} 小时，日均奶量 {tot_ml / n:.0f} ml，累计喂奶 {tot_feeds} 次，夜醒 {tot_night} 次，尿湿 {tot_wet} 次 / 大便 {tot_dirty} 次）',
                '- 说明：本报表由本地 Babycare 2.0 防抖归并统计自动生成，供家庭复盘与儿保随访参考，不构成医疗诊断。',
                '',
                '| 日期 | 睡眠(次/h) | 最长连睡(h) | 醒/夜醒 | 喂奶(次/ml) | 尿湿/大便 | 离开(次/分) | 哭闹(次) | 家人来访 | 覆盖率 |',
                '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |',
            ]
            for r in rows:
                lines.append(
                    f"| {r['day']} | {r['sleep_count']}次 / {r['total_sleep_h']}h | {r['longest_sleep_h']}h | "
                    f"{r['wake_count']} / {r['night_wake_count']} | {r['feed_count']}次 / {int(round(r['feed_ml_total']))}ml | "
                    f"{r['diaper_wet_count']} / {r['diaper_dirty_count']} | {r['away_count']}次 / {r['total_away_min']}m | "
                    f"{r['cry_count']} | {r['caregiver_visits']} | {r['coverage_pct']}% |"
                )
            body = ('\n'.join(lines) + '\n').encode('utf-8')
            return body, 'text/markdown; charset=utf-8', f'babycare-growth-{start}_to_{end}.md'
        # Default: UTF-8 BOM CSV for direct Windows/macOS Excel opening
        header = '日期,睡眠次数,总睡眠(h),最长连睡(h),醒来次数,夜醒次数,喂奶次数,累计奶量(ml),尿湿次数,大便次数,离开次数,离开时长(分),哭闹次数,家人来访次数,覆盖率(%)'
        csv_lines = [header]
        for r in rows:
            csv_lines.append(','.join(str(x) for x in (
                r['day'], r['sleep_count'], r['total_sleep_h'], r['longest_sleep_h'],
                r['wake_count'], r['night_wake_count'], r['feed_count'], int(round(r['feed_ml_total'])),
                r['diaper_wet_count'], r['diaper_dirty_count'], r['away_count'], r['total_away_min'],
                r['cry_count'], r['caregiver_visits'], r['coverage_pct'],
            )))
        body = ('\ufeff' + '\r\n'.join(csv_lines) + '\r\n').encode('utf-8')
        return body, 'text/csv; charset=utf-8', f'babycare-growth-{start}_to_{end}.csv'


def make_handler(app: PortalApp):
    html_bytes = Path(os.path.join(HERE, 'portal_v2.html')).read_bytes()
    kiosk_path = Path(os.path.join(HERE, 'kiosk.html'))
    kiosk_bytes = kiosk_path.read_bytes() if kiosk_path.is_file() else b'<h1>kiosk.html missing</h1>'
    wifi_path = Path(os.path.join(HERE, 'wifi_portal.html'))
    wifi_bytes = wifi_path.read_bytes() if wifi_path.is_file() else b'<h1>wifi_portal.html missing</h1>'

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, fmt, *args):
            log.info('%s %s', self.client_address[0], fmt % args)

        def _check_lan(self):
            if not is_lan(self.client_address[0]):
                self._json(403, {'ok': False, 'error': 'LAN access only'})
                return False
            return True

        def _json(self, code, obj):
            data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _bytes(self, code, ctype, data, extra_headers=None):
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(data)))
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _read_body_json(self):
            ln = int(self.headers.get('Content-Length') or 0)
            if ln <= 0 or ln > MAX_BODY:
                raise ValueError('Invalid body length')
            raw = self.rfile.read(ln)
            return json.loads(raw.decode('utf-8'))

        def _serve_file_range(self, root_dir: Path, filename: str, ctype: str):
            if not SAFE_FILE_RE.fullmatch(filename):
                self._json(400, {'ok': False, 'error': 'Invalid filename'})
                return
            p = root_dir / filename
            if p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(root_dir.resolve()):
                self._json(404, {'ok': False, 'error': 'Not found'})
                return
            st = p.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_size <= 0:
                self._json(404, {'ok': False, 'error': 'Empty file'})
                return
            rng = self.headers.get('Range')
            try:
                start, end = byte_range(rng, st.st_size)
            except ValueError as e:
                self._json(416, {'ok': False, 'error': str(e)})
                return
            length = end - start + 1
            self.send_response(206 if rng else 200)
            self.send_header('Content-Type', ctype)
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Content-Length', str(length))
            if rng:
                self.send_header('Content-Range', f'bytes {start}-{end}/{st.st_size}')
            self.end_headers()
            with p.open('rb') as f:
                f.seek(start)
                rem = length
                while rem > 0:
                    chunk = f.read(min(65536, rem))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    rem -= len(chunk)

        def _handle_mjpeg_live(self, fps=15.0):
            boundary = b'babycareframe'
            self.send_response(200)
            self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=babycareframe')
            self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate')
            self.send_header('Pragma', 'no-cache')
            self.send_header('Connection', 'close')
            self.end_headers()
            try:
                for jpg in app.live_hub.iter_frames(target_fps=fps):
                    hdr = (
                        b'--' + boundary + b'\r\n'
                        b'Content-Type: image/jpeg\r\n'
                        b'Content-Length: ' + str(len(jpg)).encode('ascii') + b'\r\n\r\n'
                    )
                    self.wfile.write(hdr)
                    self.wfile.write(jpg)
                    self.wfile.write(b'\r\n')
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        def _handle_fmp4_passthrough(self, src='ipc_sub'):
            """Zero-transcode native-FPS H.264 fMP4 proxy from loopback go2rtc."""
            allowed = ('ipc_sub', 'ipc_main', 'pixy', 'pixy_h264')
            stream_name = src if src in allowed else 'ipc_sub'
            if not app.go2rtc_base:
                self._json(503, {'ok': False, 'error': 'go2rtc not configured'})
                return
            url = f'{app.go2rtc_base}/api/stream.mp4?src={urllib.parse.quote(stream_name)}'
            try:
                req = urllib.request.Request(url, headers={'User-Agent': 'babycare-portal'})
                resp = urllib.request.urlopen(req, timeout=8)
            except Exception as e:
                self._json(502, {'ok': False, 'error': f'upstream stream failed: {e}'})
                return
            ctype = resp.headers.get('Content-Type') or 'video/mp4'
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Cache-Control', 'no-store, no-cache')
            self.send_header('Connection', 'close')
            self.end_headers()
            try:
                while True:
                    chunk = resp.read(16384)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                try:
                    resp.close()
                except Exception:
                    pass

        def _handle_webrtc_proxy(self, src='ipc_sub'):
            """Zero-transcode WebRTC SDP signaling proxy to loopback go2rtc."""
            allowed = ('ipc_sub', 'ipc_main', 'pixy', 'pixy_h264')
            stream_name = src if src in allowed else 'ipc_sub'
            if not app.go2rtc_base:
                self._json(503, {'ok': False, 'error': 'go2rtc not configured'})
                return
            ln = int(self.headers.get('Content-Length') or 0)
            if ln <= 0 or ln > MAX_BODY:
                self._json(400, {'ok': False, 'error': 'Invalid SDP payload'})
                return
            offer = self.rfile.read(ln)
            url = f'{app.go2rtc_base}/api/webrtc?src={urllib.parse.quote(stream_name)}'
            ctype = self.headers.get('Content-Type') or 'application/sdp'
            try:
                req = urllib.request.Request(url, data=offer, method='POST',
                                             headers={'Content-Type': ctype, 'User-Agent': 'babycare-portal'})
                with urllib.request.urlopen(req, timeout=8) as r:
                    ans = r.read()
                    ans_ct = r.headers.get('Content-Type') or 'application/sdp'
                    self._bytes(r.status, ans_ct, ans, {'Cache-Control': 'no-store'})
            except urllib.error.HTTPError as e:
                err_b = e.read()
                self._bytes(e.code, 'text/plain; charset=utf-8', err_b, {'Cache-Control': 'no-store'})
            except Exception as e:
                self._json(502, {'ok': False, 'error': f'webrtc proxy error: {e}'})

        def _handle_sse(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.send_header('Connection', 'keep-alive')
            self.end_headers()
            last_cry_open = False
            try:
                for _ in range(180):  # ~4.5 min stream cycle, EventSource auto-reconnects
                    st = app.get_status()
                    cry = st.get('cry') or {}
                    cry_open = bool(cry.get('open'))
                    ev = {
                        'ts': st['ts'],
                        'gate_state': st['gate_state'],
                        'sleep_state': (st.get('sleep') or {}).get('state'),
                        'cry_open': cry_open,
                        'open_alerts': st['open_alerts'],
                        'muted': st['muted_until'] > st['ts'],
                        'disk_low': bool((st['health'].get('disk') or {}).get('low_space')),
                        'audio_online': st['health']['audio_online'],
                        'gate_online': st['health']['gate_online'],
                        'trigger_chime': (cry_open and not last_cry_open) and (st['muted_until'] <= st['ts']),
                    }
                    last_cry_open = cry_open
                    payload = f'event: status\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n'.encode('utf-8')
                    self.wfile.write(payload)
                    self.wfile.flush()
                    time.sleep(1.5)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        def do_GET(self):
            if not self._check_lan():
                return
            u = urllib.parse.urlsplit(self.path)
            path = u.path
            qs = urllib.parse.parse_qs(u.query)
            try:
                if path in ('/', '/index.html'):
                    self._bytes(200, 'text/html; charset=utf-8', html_bytes, {'Cache-Control': 'no-cache'})
                elif path in ('/kiosk', '/kiosk.html'):
                    self._bytes(200, 'text/html; charset=utf-8', kiosk_bytes, {'Cache-Control': 'no-cache'})
                elif path in ('/wifi', '/wifi.html'):
                    self._bytes(200, 'text/html; charset=utf-8', wifi_bytes, {'Cache-Control': 'no-cache'})
                elif path in ('/hotspot-detect.html', '/generate_204', '/connecttest.txt'):
                    wst = app.get_wifi_status()
                    if wst.get('ap_active'):
                        target = wst.get('wifi_portal_url') or '/wifi'
                        self.send_response(302)
                        self.send_header('Location', target)
                        self.send_header('Content-Length', '0')
                        self.end_headers()
                    else:
                        self.send_response(204)
                        self.send_header('Content-Length', '0')
                        self.end_headers()
                elif path == '/api/wifi/status':
                    self._json(200, app.get_wifi_status())
                elif path == '/api/wifi/scan':
                    self._json(200, app.scan_wifi())
                elif path == '/api/status':
                    self._json(200, app.get_status())
                elif path == '/api/summary':
                    self._json(200, app.get_summary((qs.get('day') or [None])[0]))
                elif path == '/api/trend':
                    days = int((qs.get('days') or ['7'])[0])
                    end = (qs.get('end') or [None])[0]
                    self._json(200, app.get_trend(days=days, end_day=end))
                elif path == '/api/history/days':
                    lim = int((qs.get('limit') or ['60'])[0])
                    self._json(200, app.get_history_days(limit=lim))
                elif path == '/api/timeline':
                    self._json(200, app.get_timeline((qs.get('day') or [None])[0]))
                elif path == '/api/alerts':
                    self._json(200, {'alerts': app.get_alerts(), 'muted_until': app.muted_until})
                elif path == '/api/alerts/policy':
                    self._json(200, app.get_alert_policy())
                elif path == '/api/ai/daily_report':
                    self._json(200, app.get_ai_daily_report((qs.get('day') or [None])[0]))
                elif path == '/api/soak_audit':
                    hrs = float((qs.get('hours') or ['72'])[0])
                    self._json(200, app.get_soak_audit(hours=hrs))
                elif path == '/api/system':
                    self._json(200, app.get_system_metrics())
                elif path == '/api/dev/logs':
                    unit = (qs.get('unit') or ['all'])[0]
                    level = (qs.get('level') or ['all'])[0]
                    lines = int((qs.get('lines') or ['150'])[0])
                    q = (qs.get('q') or [''])[0]
                    since = (qs.get('since') or ['24h ago'])[0]
                    self._json(200, app.get_dev_logs(unit=unit, level=level, lines=lines, query=q, since=since))
                elif path == '/api/action_candidates':
                    self._json(200, app.get_action_candidates((qs.get('day') or [None])[0]))
                elif path == '/api/audio/scenes':
                    self._json(200, app.get_audio_scenes((qs.get('day') or [None])[0]))
                elif path == '/api/dev/logs/download':
                    unit = (qs.get('unit') or ['all'])[0]
                    level = (qs.get('level') or ['all'])[0]
                    lines = int((qs.get('lines') or ['400'])[0])
                    q = (qs.get('q') or [''])[0]
                    since = (qs.get('since') or ['24h ago'])[0]
                    res = app.get_dev_logs(unit=unit, level=level, lines=lines, query=q, since=since)
                    txt = '\n'.join(item['text'] for item in res.get('lines', [])) + '\n'
                    fname = f"babycare-devlog-{res.get('unit', 'all')}-{today_str()}.log"
                    self._bytes(200, 'text/plain; charset=utf-8', txt.encode('utf-8'), {
                        'Cache-Control': 'no-store',
                        'Content-Disposition': f'attachment; filename="{fname}"',
                    })
                elif path == '/api/export':
                    fmt = ((qs.get('format') or ['csv'])[0]).lower()
                    if fmt not in ('csv', 'md'):
                        self._json(400, {'ok': False, 'error': 'format must be csv or md'})
                        return
                    days = int((qs.get('days') or ['7'])[0])
                    end = (qs.get('end') or [None])[0]
                    data, ctype, fname = app.export_growth_report(fmt=fmt, days=days, end_day=end)
                    self._bytes(200, ctype, data, {
                        'Cache-Control': 'no-store',
                        'Content-Disposition': f'attachment; filename="{fname}"',
                    })
                elif path == '/api/alerts/stream':
                    self._handle_sse()
                elif path == '/api/stream/live':
                    fps = float((qs.get('fps') or ['15'])[0])
                    self._handle_mjpeg_live(fps=fps)
                elif path == '/api/stream/mp4':
                    src = (qs.get('src') or ['ipc_sub'])[0]
                    self._handle_fmp4_passthrough(src=src)
                elif path == '/api/overlay':
                    self._json(200, app.get_overlay_state())
                elif path == '/api/snapshot/live':
                    jpg, src = app.get_live_snapshot()
                    if not jpg:
                        self._json(503, {'ok': False, 'error': 'No snapshot available'})
                    else:
                        self._bytes(200, 'image/jpeg', jpg,
                                    {'Cache-Control': 'no-store', 'X-Snapshot-Source': src or ''})
                elif path.startswith('/media/'):
                    fname = urllib.parse.unquote(path[len('/media/'):])
                    self._serve_file_range(app.clips_dir, fname, 'video/mp4')
                elif path.startswith('/continuous/'):
                    fname = urllib.parse.unquote(path[len('/continuous/'):])
                    self._serve_file_range(app.cont_dir, fname, 'video/mp4')
                elif path.startswith('/snapshots/'):
                    fname = urllib.parse.unquote(path[len('/snapshots/'):])
                    self._serve_file_range(app.snaps_dir, fname, 'image/jpeg')
                else:
                    self._json(404, {'ok': False, 'error': 'Not found'})
            except Exception as e:
                log.exception('GET %s failed', path)
                self._json(500, {'ok': False, 'error': str(e)})

        def do_POST(self):
            if not self._check_lan():
                return
            u = urllib.parse.urlsplit(self.path)
            path = u.path
            qs = urllib.parse.parse_qs(u.query)
            if path == '/api/webrtc':
                self._handle_webrtc_proxy(src=(qs.get('src') or ['ipc_sub'])[0])
                return
            try:
                body = self._read_body_json()
                if path == '/api/care_log':
                    res = app.add_care_log(body)
                    self._json(200 if res.get('ok') else 409, res)
                elif path == '/api/feedback':
                    self._json(200, app.submit_feedback(body))
                elif path == '/api/alerts/ack':
                    self._json(200, app.ack_alert(body.get('alert_id')))
                elif path == '/api/alerts/mute':
                    self._json(200, app.mute_alerts(body.get('minutes', 15)))
                elif path == '/api/alerts/policy':
                    self._json(200, app.update_alert_policy(body))
                elif path == '/api/ai/daily_report/generate':
                    res = app.generate_ai_daily_report(body.get('day'))
                    self._json(200 if res.get('ok') else 400, res)
                elif path == '/api/camera/lock_home':
                    res = app.lock_camera_home()
                    self._json(200 if res.get('ok') else 500, res)
                elif path == '/api/camera/goto_home':
                    res = app.goto_camera_home()
                    self._json(200 if res.get('ok') else 500, res)
                elif path == '/api/action_candidates/verify_vlm':
                    res = app.verify_action_candidate_vlm(body)
                    self._json(200 if res.get('ok') else 400, res)
                elif path == '/api/action_candidates/confirm':
                    res = app.confirm_action_candidate(body)
                    self._json(200, res)
                elif path == '/api/wifi/connect':
                    res = app.connect_wifi(body)
                    self._json(200 if res.get('ok') else 400, res)
                elif path == '/api/wifi/ap/start':
                    res = app.start_wifi_ap()
                    self._json(200 if res.get('ok') else 500, res)
                elif path == '/api/wifi/ap/stop':
                    res = app.stop_wifi_ap()
                    self._json(200 if res.get('ok') else 500, res)
                else:
                    self._json(404, {'ok': False, 'error': 'Not found'})
            except (ValueError, json.JSONDecodeError) as e:
                self._json(400, {'ok': False, 'error': str(e)})
            except Exception as e:
                log.exception('POST %s failed', path)
                self._json(500, {'ok': False, 'error': str(e)})

        def do_DELETE(self):
            if not self._check_lan():
                return
            path = urllib.parse.urlsplit(self.path).path
            m = re.fullmatch(r'/api/care_log/(\d+)', path)
            if not m:
                self._json(404, {'ok': False, 'error': 'Not found'})
                return
            try:
                self._json(200, app.delete_care_log(int(m.group(1))))
            except Exception as e:
                self._json(500, {'ok': False, 'error': str(e)})

    return Handler


class _PortalHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    block_on_close = False


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--host', default='0.0.0.0')
    p.add_argument('--port', type=int, default=8088)
    p.add_argument('--data-root', default='/mnt/babycare-data/babycare/gate-clips')
    p.add_argument('--run-dir', default='/run/babycare')
    p.add_argument('--etc-dir', default='/etc/babycare')
    p.add_argument('--go2rtc-url', default='http://127.0.0.1:1984/api/frame.jpeg?src=ipc_sub')
    p.add_argument('--live-rtsp', default='rtsp://127.0.0.1:8554/ipc_sub')
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(levelname)s %(message)s')
    app = PortalApp(a.data_root, run_dir=a.run_dir, etc_dir=a.etc_dir,
                    go2rtc_url=a.go2rtc_url, live_rtsp=a.live_rtsp)
    srv = _PortalHTTPServer((a.host, a.port), make_handler(app))

    def _on_term(_signum, _frame):
        app.live_hub.close()
        threading.Thread(target=srv.shutdown, daemon=True).start()

    try:
        signal.signal(signal.SIGTERM, _on_term)
    except (ValueError, OSError):
        pass

    log.info('Babycare 2.0 Parent Hub listening on http://%s:%d (data=%s)', a.host, a.port, a.data_root)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.live_hub.close()
        srv.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
