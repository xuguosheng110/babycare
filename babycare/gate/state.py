"""EMPTY / STILL / ACTIVE state machine over a sliding window of observations.

An observation is one sampled frame: ``healthy`` (usable picture), number of
persons (generic person class; never baby identity) and a motion score in
[0, 1] (fraction of changed pixels in the person region, or the whole frame
when nobody is detected). Decisions use window statistics with hysteresis and
minimum dwell times; unhealthy frames are ignored and a window with too few
healthy frames holds the current state (never turns "unknown" into EMPTY).

Actions returned by ``update``:
  ('transition', old, new, t)  -- also closes/opens an interval
  ('event_start', event_id, t) -- entering ACTIVE (recording uses pre-roll)
  ('event_end', event_id, t)   -- leaving ACTIVE
  ('snapshot', state, t)       -- periodic: EMPTY every 600 s, STILL every 60 s
"""
import logging
from collections import deque
from dataclasses import dataclass, field

EMPTY, STILL, ACTIVE = 'EMPTY', 'STILL', 'ACTIVE'
log = logging.getLogger('babycare.gate')


@dataclass
class GateConfig:
    window_s: float = 3.0            # sliding window length
    min_healthy: int = 3             # healthy frames needed in the window to decide
    present_on: float = 0.5          # person-frame ratio to count as present
    present_off: float = 0.1         # ratio at/below which the window counts as absent
    enter_present_s: float = 2.0     # present must hold this long to leave EMPTY
    empty_after_s: float = 30.0      # absent must hold this long to enter EMPTY
    active_on: float = 0.02          # mean motion to count as active
    active_off: float = 0.008        # mean motion at/below which the window is calm
    enter_active_s: float = 1.0      # active must hold this long to enter ACTIVE
    still_after_s: float = 10.0      # calm must hold this long to leave ACTIVE
    min_active_s: float = 5.0        # ACTIVE never shorter than this
    snapshot_empty_s: float = 600.0
    snapshot_still_s: float = 60.0
    # P1 fallback: ACTIVE held this long while trusted person boxes did not
    # move (max centre displacement / box diagonal < stuck_disp_frac over the
    # window) -> STILL, latched until displacement reappears. Needs Obs.max_disp.
    stuck_enabled: bool = True
    stuck_active_s: float = 1200.0
    stuck_disp_frac: float = 0.1


@dataclass
class Obs:
    t: float
    healthy: bool
    persons: int = 0
    motion: float = 0.0
    boxes: tuple = ()        # person boxes x1y1x2y2 (pixels), for sleep ROI
    frame_wh: tuple = None   # (w, h) of the frame the boxes refer to
    max_disp: float = None   # perception: trusted-box displacement over stuck window
    luma: float = None
    noise: float = None
    raw_persons: int = None  # detector boxes before tracking/pose filtering
    tracks: tuple = ()       # tracker metadata dicts ({id, box, coasting})


@dataclass
class Gate:
    cfg: GateConfig = field(default_factory=GateConfig)
    state: str = EMPTY
    since: float = None
    event_id: str = None
    event_seq: int = 0
    id_prefix: str = 'act'

    def __post_init__(self):
        self.win = deque()
        self._cond_since = {}        # condition name -> time it became continuously true
        self.last_snapshot = None
        self.stuck_latched = False
        self.stuck_events = 0

    def _hold(self, name, cond, t):
        """Seconds ``cond`` has been continuously true (0 when false)."""
        if not cond:
            self._cond_since.pop(name, None)
            return 0.0
        start = self._cond_since.setdefault(name, t)
        return t - start

    def stats(self):
        healthy = [o for o in self.win if o.healthy]
        if len(healthy) < self.cfg.min_healthy:
            return None
        present = sum(1 for o in healthy if o.persons > 0) / len(healthy)
        motion = sum(o.motion for o in healthy) / len(healthy)
        return present, motion

    def update(self, obs):
        c, t, out = self.cfg, obs.t, []
        if self.since is None:
            self.since = t
            out.append(('transition', None, self.state, t))
        self.win.append(obs)
        while self.win and self.win[0].t <= t - c.window_s:
            self.win.popleft()
        st = self.stats()
        if st is not None:
            present, motion = st
            is_present = present >= c.present_on
            is_absent = present <= c.present_off
            moved = obs.max_disp is not None and obs.max_disp >= c.stuck_disp_frac
            if self.stuck_latched and (moved or not is_present):
                self.stuck_latched = False
            is_active = is_present and motion >= c.active_on and not self.stuck_latched
            is_calm = motion <= c.active_off
            h_present = self._hold('present', is_present, t)
            h_absent = self._hold('absent', is_absent, t)
            h_active = self._hold('active', is_active, t)
            h_calm = self._hold('calm', is_calm or not is_present, t)
            dwell = t - self.since
            new = self.state
            if self.state == EMPTY:
                if h_present >= c.enter_present_s:
                    new = ACTIVE if h_active >= c.enter_active_s else STILL
            elif self.state == STILL:
                if h_absent >= c.empty_after_s:
                    new = EMPTY
                elif h_active >= c.enter_active_s:
                    new = ACTIVE
            elif self.state == ACTIVE:
                if (c.stuck_enabled and dwell >= c.stuck_active_s and obs.max_disp is not None
                        and obs.max_disp < c.stuck_disp_frac):
                    self.stuck_latched = True
                    self.stuck_events += 1
                    self._cond_since.pop('active', None)
                    log.warning('stuck ACTIVE fallback: %.0fs ACTIVE, person displacement %.3f < %.3f -> STILL',
                                dwell, obs.max_disp, c.stuck_disp_frac)
                    out.append(('diag', 'stuck_active', t, round(dwell, 1)))
                    new = STILL
                elif dwell >= c.min_active_s and h_calm >= c.still_after_s:
                    new = EMPTY if h_absent >= c.empty_after_s else STILL
            if new != self.state:
                out += self._transition(new, t)
        out += self._snapshot(t)
        return out

    def _transition(self, new, t):
        out = [('transition', self.state, new, t)]
        if self.state == ACTIVE:
            out.append(('event_end', self.event_id, t))
            self.event_id = None
        if new == ACTIVE:
            self.event_seq += 1
            self.event_id = '%s-%d-%03d' % (self.id_prefix, int(t), self.event_seq)
            # the motion began enter_active_s before confirmation
            out.append(('event_start', self.event_id, t - self.cfg.enter_active_s))
        self.state, self.since = new, t
        self.last_snapshot = None
        return out

    def _snapshot(self, t):
        period = {EMPTY: self.cfg.snapshot_empty_s, STILL: self.cfg.snapshot_still_s}.get(self.state)
        if period is None:
            return []
        if self.last_snapshot is None or t - self.last_snapshot >= period:
            self.last_snapshot = t
            return [('snapshot', self.state, t)]
        return []
