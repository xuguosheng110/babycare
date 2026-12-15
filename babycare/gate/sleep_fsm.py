"""Sleep/wake heuristic over gate state + person evidence + cry activity.

v2 (2026-10-28) — fixes false ASLEEP on empty/office scenes:
  ASLEEP    — over a continuous window >= asleep_after_s: gate STILL, no cry,
              person detected in >= min_person_ratio of frames, and (when
              require_roi) the person box centre inside sleep_roi for
              >= min_roi_ratio of frames.  No ROI configured + require_roi →
              never ASLEEP (reason 'roi_not_configured').
  NO_PERSON — gate EMPTY held >= no_person_after_s.  Exits ASLEEP too
              (v1 bug: ASLEEP was sticky through EMPTY for hours).
  AWAKE     — ACTIVE or cry open/recent, held >= awake_after_s
  UNCERTAIN — otherwise
Never flips on a single frame: all thresholds are durations / window ratios.
"""
import json
import os

ASLEEP, AWAKE, UNCERTAIN, NO_PERSON = 'ASLEEP', 'AWAKE', 'UNCERTAIN', 'NO_PERSON'
DEFAULT_PATHS = (
    os.environ.get('BABYCARE_SLEEP_CONFIG'),
    '/etc/babycare/sleep.json',
)


def load_sleep_config(path=None):
    cfg = {
        'enabled': True,
        'asleep_after_s': 600.0,     # STILL+person(+ROI)+no-cry hold to enter ASLEEP
        'awake_after_s': 30.0,       # ACTIVE/cry hold to enter/leave to AWAKE
        'cry_recent_s': 60.0,        # cry_start within this counts as awake signal
        'no_person_after_s': 60.0,   # gate EMPTY hold → NO_PERSON (also exits ASLEEP)
        'unhealthy_reset_s': 10.0,   # consecutive unhealthy frames reset sleep/empty timers
        'min_person_ratio': 0.8,     # frames with a person / frames in the hold window
        'require_roi': True,         # ASLEEP only inside sleep_roi (crib/bed)
        'sleep_roi': None,           # [x1,y1,x2,y2] normalised 0..1
        'min_roi_ratio': 0.8,
        'status_path': '/run/babycare/sleep-status.json',
        'note': '待宝宝数据校准 — v2: person+ROI required, EMPTY→NO_PERSON',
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


def _in_roi(obs, roi):
    boxes = getattr(obs, 'boxes', None) or ()
    wh = getattr(obs, 'frame_wh', None)
    if not boxes or not wh or not roi:
        return False
    w, h = wh
    x1, y1, x2, y2 = roi
    for b in boxes:
        cx, cy = (b[0] + b[2]) / 2 / w, (b[1] + b[3]) / 2 / h
        if x1 <= cx <= x2 and y1 <= cy <= y2:
            return True
    return False


class SleepFSM:
    def __init__(self, cfg=None):
        base = load_sleep_config('/nonexistent')
        base.update(cfg or load_sleep_config())
        self.cfg = base
        self.state = UNCERTAIN
        self.since = None
        self._still_since = None
        self._awake_sig_since = None
        self._empty_since = None
        self._unhealthy_since = None
        self._last_healthy_t = None
        self._n = self._n_person = self._n_roi = 0   # counters over current STILL run
        self._last_cry_t = None
        self._cry_open = False
        self.gate_state = None
        self.reason = None
        self.stats = {'transitions': 0}

    @property
    def enabled(self):
        return bool(self.cfg.get('enabled'))

    def on_cry_start(self, t):
        self._last_cry_t = t
        self._cry_open = True

    def on_cry_end(self, t):
        self._cry_open = False

    def update(self, t, gate_state, obs=None):
        """Feed gate state (+ optional gate Obs with persons/boxes/frame_wh).

        Without obs there is no person evidence, so ASLEEP is never entered.
        Returns actions [('sleep_transition', old, new, t), ...]."""
        if not self.enabled:
            return []
        if self.since is None:
            self.since = t
            self.gate_state = gate_state
            return [('sleep_transition', None, self.state, t)]
        self.gate_state = gate_state
        c = self.cfg
        cry_recent = self._cry_open or (
            self._last_cry_t is not None and t - self._last_cry_t <= c['cry_recent_s'])

        # Guard against dead/frozen camera streams: unhealthy frames must NEVER
        # advance STILL->ASLEEP or EMPTY->NO_PERSON dwell timers!
        obs_unhealthy = (obs is not None and not getattr(obs, 'healthy', True))
        if obs_unhealthy:
            if self._unhealthy_since is None:
                self._unhealthy_since = t
            unhealthy_hold = t - self._unhealthy_since
            reset_s = float(c.get('unhealthy_reset_s', 10.0))
            if unhealthy_hold >= reset_s:
                self._still_since = None
                self._empty_since = None
                self._awake_sig_since = None
                self._n = self._n_person = self._n_roi = 0
                self.reason = 'stream_unhealthy'
                out = []
                if self.state != UNCERTAIN:
                    out.append(('sleep_transition', self.state, UNCERTAIN, t))
                    self.state = UNCERTAIN
                    self.since = t
                    self.stats['transitions'] += 1
                self._write_status(t, 0.0, 0.0, cry_recent, 0.0, 0.0)
                return out
            # Short unhealthy blip (< reset_s): freeze holds at last healthy timestamp
            t_eff = self._last_healthy_t if self._last_healthy_t is not None else t
            still_hold = max(0.0, t_eff - self._still_since) if self._still_since is not None else 0.0
            awake_hold = max(0.0, t_eff - self._awake_sig_since) if self._awake_sig_since is not None else 0.0
            person_ratio = self._n_person / self._n if self._n else 0.0
            roi_ratio = self._n_roi / self._n if self._n else 0.0
            self.reason = 'stream_unhealthy'
            self._write_status(t, still_hold, awake_hold, cry_recent, person_ratio, roi_ratio)
            return []
        else:
            self._unhealthy_since = None
            self._last_healthy_t = t

        still_ok = gate_state == 'STILL' and not cry_recent
        if still_ok:
            if self._still_since is None:
                self._still_since = t
                self._n = self._n_person = self._n_roi = 0
            if obs is not None and getattr(obs, 'healthy', True):
                self._n += 1
                if getattr(obs, 'persons', 0) > 0:
                    self._n_person += 1
                if _in_roi(obs, c.get('sleep_roi')):
                    self._n_roi += 1
        else:
            self._still_since = None
        still_hold = 0.0 if self._still_since is None else t - self._still_since
        person_ratio = self._n_person / self._n if self._n else 0.0
        roi_ratio = self._n_roi / self._n if self._n else 0.0

        awake_sig = gate_state == 'ACTIVE' or cry_recent
        if awake_sig:
            if self._awake_sig_since is None:
                self._awake_sig_since = t
        else:
            self._awake_sig_since = None
        awake_hold = 0.0 if self._awake_sig_since is None else t - self._awake_sig_since

        if gate_state == 'EMPTY':
            if self._empty_since is None:
                self._empty_since = t
        else:
            self._empty_since = None
        empty_hold = 0.0 if self._empty_since is None else t - self._empty_since

        # Why ASLEEP is (not) allowed — exposed in status for debugging.
        if still_hold < c['asleep_after_s']:
            reason = 'still_hold_short'
        elif person_ratio < c['min_person_ratio']:
            reason = 'no_person_evidence'
        elif c.get('require_roi') and not c.get('sleep_roi'):
            reason = 'roi_not_configured'
        elif c.get('require_roi') and roi_ratio < c['min_roi_ratio']:
            reason = 'person_outside_roi'
        else:
            reason = 'ok'
        self.reason = reason
        asleep_ok = reason == 'ok'

        new = self.state
        if empty_hold >= c['no_person_after_s']:
            new = NO_PERSON
        elif self.state == ASLEEP:
            if awake_hold >= c['awake_after_s']:
                new = AWAKE
            # else sticky ASLEEP (STILL/short EMPTY blips)
        elif asleep_ok:
            new = ASLEEP
        elif awake_hold >= c['awake_after_s']:
            new = AWAKE
        elif self.state == NO_PERSON and gate_state != 'EMPTY':
            new = UNCERTAIN
        elif self.state == AWAKE and not awake_sig and (not still_ok or (still_hold >= c['asleep_after_s'] and not asleep_ok)):
            new = UNCERTAIN

        out = []
        if new != self.state:
            out.append(('sleep_transition', self.state, new, t))
            self.state = new
            self.since = t
            self.stats['transitions'] += 1
        self._write_status(t, still_hold, awake_hold, cry_recent, person_ratio, roi_ratio)
        return out

    def _write_status(self, t, still_hold, awake_hold, cry_recent, person_ratio=0.0, roi_ratio=0.0):
        path = self.cfg.get('status_path') or '/run/babycare/sleep-status.json'
        try:
            payload = {
                'ts': t, 'state': self.state, 'since': self.since,
                'duration_s': round(t - self.since, 1) if self.since else 0.0,
                'gate_state': self.gate_state,
                'still_hold_s': round(still_hold, 1),
                'awake_hold_s': round(awake_hold, 1),
                'person_ratio': round(person_ratio, 3),
                'roi_ratio': round(roi_ratio, 3),
                'asleep_block_reason': self.reason,
                'cry_recent': bool(cry_recent),
                'cry_open': bool(self._cry_open),
                'transitions': self.stats['transitions'],
            }
            tmp = path + '.tmp'
            with open(tmp, 'w') as f:
                json.dump(payload, f)
            os.replace(tmp, path)
        except OSError:
            pass
