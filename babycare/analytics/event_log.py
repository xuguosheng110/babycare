"""Append-only structured care & growth event log (SQLite + daily JSONL).

Every meaningful transition (sleep/wake, cry, caregiver visit start/end, away,
feeding, wet/dirty diaper, system fault) is written both to ``event_log`` in
``babycare.sqlite`` and to ``<out>/logs/events-YYYY-MM-DD.jsonl``. This creates
an immutable, human-auditable timeline that supports future re-aggregation,
weekly/monthly growth reports, and ML dataset curation.
"""
from datetime import datetime, timezone, timedelta
import json
import os
import time

LOCAL_TZ = timezone(timedelta(hours=8))


def _day_str(ts):
    return datetime.fromtimestamp(ts, LOCAL_TZ).strftime('%Y-%m-%d')


def _iso_local(ts):
    return datetime.fromtimestamp(ts, LOCAL_TZ).isoformat(timespec='seconds')


class StructuredEventLogger:
    """Dual sink writing structured events to SQLite ``event_log`` + daily JSONL."""

    def __init__(self, db, log_dir=None):
        self.db = db
        self.log_dir = log_dir
        if self.log_dir:
            os.makedirs(self.log_dir, exist_ok=True)

    def emit(self, category, event_type, ts=None, *, source='auto',
             subject=None, duration_s=None, payload=None, commit=True):
        """Record one structured event and return its row dict."""
        now = time.time() if ts is None else float(ts)
        payload_dict = payload if isinstance(payload, dict) else ({} if payload is None else {'value': payload})
        payload_json = json.dumps(payload_dict, ensure_ascii=False, separators=(',', ':'))
        rec = {
            'ts': round(now, 3),
            'iso_time': _iso_local(now),
            'day': _day_str(now),
            'category': category,        # sleep / cry / away / caregiver / care_log / system
            'event_type': event_type,    # sleep_start / wake / cry_start / visit_start / visit_end / diaper_wet / feed ...
            'source': source,            # auto_vision / auto_audio / auto_face / manual_parent / system
            'subject': subject or '',    # baby / 妈妈 / 爸爸 / 外婆 / camera ...
            'duration_s': round(float(duration_s), 2) if duration_s is not None else None,
            'payload': payload_dict,
        }
        if self.db is not None:
            self.db.execute(
                'INSERT INTO event_log(ts, day, category, event_type, source, subject, duration_s, payload_json) '
                'VALUES (?,?,?,?,?,?,?,?)',
                (rec['ts'], rec['day'], rec['category'], rec['event_type'],
                 rec['source'], rec['subject'], rec['duration_s'], payload_json))
            if commit:
                self.db.commit()
        if self.log_dir:
            path = os.path.join(self.log_dir, f"events-{rec['day']}.jsonl")
            with open(path, 'a', encoding='utf-8') as f:
                f.write(json.dumps(rec, ensure_ascii=False) + '\n')
        return rec
