"""Coarse action events from gate transitions (pending baby-data calibration).

* still_too_long — STILL dwell >= threshold (default 30 min)
* leaving — transition into EMPTY from STILL/ACTIVE (person was in frame → gone).
  Limitation: no geometric ROI yet; uses whole-frame person presence from YOLO.
"""
import json
import os

DEFAULT_PATHS = (
    os.environ.get('BABYCARE_ACTION_CONFIG'),
    '/etc/babycare/action.json',
)


def load_action_config(path=None):
    cfg = {
        'enabled': True,
        'still_too_long_s': 1800.0,   # 30 min
        'leaving_min_present_s': 5.0, # must have been non-EMPTY at least this long
        'status_path': '/run/babycare/action-status.json',
        'note': '待宝宝数据校准 — leaving=画面有人→无人，无精确 ROI',
    }
    paths = [path] if path else [p for p in DEFAULT_PATHS if p]
    for p in paths:
        try:
            data = json.loads(open(p).read())
        except (OSError, json.JSONDecodeError, TypeError):
            continue
        cfg.update({k: data[k] for k in cfg if k in data})
        if 'enabled' not in data:
            cfg['enabled'] = True
        return cfg
    return cfg


class ActionTracker:
    def __init__(self, cfg=None):
        self.cfg = cfg or load_action_config()
        self._still_since = None
        self._non_empty_since = None
        self._empty_since = None
        self._open_leave_eid = None
        self._still_long_fired = False
        self._unhealthy_since = None
        self._seq = 0
        self.stats = {'still_too_long': 0, 'leaving': 0}

    @property
    def enabled(self):
        return bool(self.cfg.get('enabled'))

    def on_gate_transition(self, old, new, t):
        """Gate transition; returns action tuples for persistence.

        Tracks true away/out-of-crib duration: ``leaving`` opens when transitioning
        into ``EMPTY`` (after having been present >= leaving_min_present_s) and closes
        when returning to ``STILL`` or ``ACTIVE`` so ``duration_s`` is actual away time.
        """
        if not self.enabled:
            return []
        out = []
        c = self.cfg
        if new in ('STILL', 'ACTIVE'):
            if self._open_leave_eid is not None:
                out.append(('action_end', 'leaving', self._open_leave_eid, t))
                self._open_leave_eid = None
                self._empty_since = None
            if new == 'STILL':
                self._still_since = t
                self._still_long_fired = False
            else:
                self._still_since = None
                self._still_long_fired = False
            if self._non_empty_since is None:
                self._non_empty_since = t
        elif new == 'EMPTY':
            # leaving: was present in frame, now empty -> start true away span
            if old in ('STILL', 'ACTIVE') and self._non_empty_since is not None:
                present_s = t - self._non_empty_since
                if present_s >= c['leaving_min_present_s']:
                    self._seq += 1
                    eid = 'leave-%d-%03d' % (int(t), self._seq)
                    self._open_leave_eid = eid
                    self._empty_since = t
                    out.append(('action_start', 'leaving', eid, t, None, None))
                    self.stats['leaving'] += 1
            self._still_since = None
            self._non_empty_since = None
            self._still_long_fired = False
        self._write_status(t)
        return out

    def tick(self, t, gate_state, healthy=True):
        """Periodic check while dwelling in STILL (pauses/resets on unhealthy camera frames)."""
        if not self.enabled:
            return []
        if not healthy:
            if self._unhealthy_since is None:
                self._unhealthy_since = t
            elif (t - self._unhealthy_since) >= float(self.cfg.get('unhealthy_reset_s', 10.0)):
                self._still_since = None
                self._still_long_fired = False
            self._write_status(t)
            return []
        self._unhealthy_since = None
        out = []
        if gate_state == 'STILL' and self._still_since is None and not self._still_long_fired:
            # Resume stillness dwell timer after camera outage recovery while still in STILL.
            self._still_since = t
        if gate_state == 'STILL' and self._still_since is not None and not self._still_long_fired:
            dwell = t - self._still_since
            if dwell >= self.cfg['still_too_long_s']:
                self._seq += 1
                eid = 'stilllong-%d-%03d' % (int(t), self._seq)
                out.append(('action_start', 'still_too_long', eid, self._still_since, None, dwell))
                self._still_long_fired = True
                self.stats['still_too_long'] += 1
        self._write_status(t)
        return out

    def _write_status(self, t):
        path = self.cfg.get('status_path') or '/run/babycare/action-status.json'
        try:
            payload = {
                'ts': t,
                'still_since': self._still_since,
                'non_empty_since': self._non_empty_since,
                'still_long_fired': self._still_long_fired,
                'stats': dict(self.stats),
                'note': self.cfg.get('note'),
            }
            tmp = path + '.tmp'
            with open(tmp, 'w') as f:
                json.dump(payload, f)
            os.replace(tmp, path)
        except OSError:
            pass
