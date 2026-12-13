"""Caregiver & family member interaction tracker (dad / mom / grandma / nanny).

Closes BUG-06 by consuming ``FacePlugin.process()`` locked events and combining
them with gate presence + cry state:
  * Track Identity Sticky: once a family member is recognized, their active
    interaction stays alive while people remain in frame (even if they turn
    away, bend over the crib, or dim lighting hides their face), avoiding
    redundant face BPU runs and fragmented records.
  * Cry Response Latency: if a cry is open (or started recently) when a family
    member arrives, records ``cry_response_latency_s``.
"""
import time


class CaregiverInteractionTracker:
    def __init__(self, leave_grace_s=30.0, cry_match_window_s=180.0, reentry_merge_gap_s=120.0):
        self.leave_grace_s = float(leave_grace_s)
        self.cry_match_window_s = float(cry_match_window_s)
        self.reentry_merge_gap_s = float(reentry_merge_gap_s)
        self.active = {}          # person_key -> session dict
        self._recently_closed = {}  # person_key -> (closed_ts, sess)
        self._open_cry_ts = None
        self._last_cry_ts = None
        self._cry_responded = False
        self.stats = {'sessions_started': 0, 'sessions_closed': 0, 'sessions_merged': 0, 'cry_responses': 0}

    def on_cry_start(self, t):
        self._open_cry_ts = t
        self._last_cry_ts = t
        self._cry_responded = False

    def on_cry_end(self, t):
        self._open_cry_ts = None

    def active_roles(self):
        return {s['role'] for s in self.active.values() if s.get('role')}

    def has_known_adult(self):
        return any(s['role'] != 'baby' for s in self.active.values())

    def on_face_events(self, t, events):
        """Consume newly locked events from FacePlugin.process()."""
        out = []
        for ev in events or ():
            kind = ev.get('kind')
            if kind not in ('known_adult', 'baby'):
                continue
            pid = ev.get('person_id')
            role = ev.get('role') or kind
            name = ev.get('person_name') or role
            key = f'p:{pid}' if pid is not None else f'r:{role}'
            if key in self.active:
                self.active[key]['last_seen_ts'] = t
                continue
            # If the same caregiver briefly left and returned within reentry_merge_gap_s,
            # reopen/merge into their existing visit rather than double-counting visits.
            prev = self._recently_closed.pop(key, None)
            if prev is not None and (t - prev[0]) <= self.reentry_merge_gap_s:
                sess = prev[1]
                sess['last_seen_ts'] = t
                self.active[key] = sess
                self.stats['sessions_merged'] += 1
                out.append(('interaction_reopen', sess['person_id'], sess['role'], sess['start_ts']))
                continue
            latency = None
            ikind = 'bedside_care' if role != 'baby' else 'baby_seen'
            if role != 'baby' and not self._cry_responded:
                cry_ref = self._open_cry_ts or (
                    self._last_cry_ts if self._last_cry_ts is not None
                    and t - self._last_cry_ts <= self.cry_match_window_s else None)
                if cry_ref is not None and t >= cry_ref:
                    latency = round(t - cry_ref, 2)
                    ikind = 'cry_response'
                    self._cry_responded = True
                    self.stats['cry_responses'] += 1
            sess = {
                'key': key,
                'person_id': pid,
                'person_name': name,
                'role': role,
                'kind': ikind,
                'start_ts': t,
                'last_seen_ts': t,
                'cry_response_latency_s': latency,
            }
            self.active[key] = sess
            self.stats['sessions_started'] += 1
            out.append(('interaction_start', sess))
        return out

    def tick(self, t, gate_state):
        """Keep sessions sticky while room is occupied; close after EMPTY grace."""
        out = []
        if gate_state != 'EMPTY':
            for sess in self.active.values():
                sess['last_seen_ts'] = t
            return out
        for key in list(self.active):
            sess = self.active[key]
            if t - sess['last_seen_ts'] >= self.leave_grace_s:
                del self.active[key]
                self._recently_closed[key] = (t, sess)
                self.stats['sessions_closed'] += 1
                out.append(('interaction_end', sess['person_id'], sess['role'], sess['start_ts'], t))
        return out

    def close_all(self, t=None):
        now = time.time() if t is None else t
        out = []
        for key in list(self.active):
            sess = self.active.pop(key)
            self.stats['sessions_closed'] += 1
            out.append(('interaction_end', sess['person_id'], sess['role'], sess['start_ts'], now))
        return out
