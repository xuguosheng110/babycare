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


def _all_boxes_in_roi(boxes, frame_wh, sleep_roi):
    if not boxes or not frame_wh or not sleep_roi or len(sleep_roi) != 4:
        return False
    w, h = float(frame_wh[0]), float(frame_wh[1])
    if w <= 0 or h <= 0:
        return False
    rx1, ry1, rx2, ry2 = (float(v) for v in sleep_roi)
    for b in boxes:
        cx = (float(b[0]) + float(b[2])) * 0.5 / w
        cy = (float(b[1]) + float(b[3])) * 0.5 / h
        if not (rx1 <= cx <= rx2 and ry1 <= cy <= ry2):
            return False
    return True


class CaregiverInteractionTracker:
    def __init__(self, leave_grace_s=30.0, cry_match_window_s=180.0, reentry_merge_gap_s=120.0,
                 roi_solo_unseen_s=45.0):
        self.leave_grace_s = float(leave_grace_s)
        self.cry_match_window_s = float(cry_match_window_s)
        self.reentry_merge_gap_s = float(reentry_merge_gap_s)
        self.roi_solo_unseen_s = float(roi_solo_unseen_s)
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
                self.active[key]['last_face_ts'] = t
                continue
            # If the same caregiver briefly left and returned within reentry_merge_gap_s,
            # reopen/merge into their existing visit rather than double-counting visits,
            # while still crediting an unresponded cry wave to the returning caregiver!
            prev = self._recently_closed.pop(key, None)
            if prev is not None and (t - prev[0]) <= self.reentry_merge_gap_s:
                sess = prev[1]
                sess['last_seen_ts'] = t
                sess['last_face_ts'] = t
                reopen_kind = None
                reopen_lat = None
                if role != 'baby' and not self._cry_responded:
                    cry_ref = self._open_cry_ts or (
                        self._last_cry_ts if self._last_cry_ts is not None
                        and t - self._last_cry_ts <= self.cry_match_window_s else None)
                    if cry_ref is not None and t >= cry_ref:
                        reopen_lat = round(t - cry_ref, 2)
                        reopen_kind = 'cry_response'
                        sess['kind'] = reopen_kind
                        sess['cry_response_latency_s'] = reopen_lat
                        self._cry_responded = True
                        self.stats['cry_responses'] += 1
                self.active[key] = sess
                self.stats['sessions_merged'] += 1
                if reopen_kind is not None:
                    out.append(('interaction_reopen', sess['person_id'], sess['role'],
                                sess['start_ts'], reopen_kind, reopen_lat))
                else:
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
                'last_face_ts': t,
                'peak_persons': 1,
                'cry_response_latency_s': latency,
            }
            self.active[key] = sess
            self.stats['sessions_started'] += 1
            out.append(('interaction_start', sess))
        return out

    def tick(self, t, gate_state, *, persons=None, boxes=(), frame_wh=None, sleep_roi=None):
        """Keep sessions sticky while caregiver is present; close cleanly when adult departs.

        Handles two real-world crib scenarios:
          1. Whole frame becomes ``EMPTY`` -> close after ``leave_grace_s``.
          2. Baby stays asleep in crib (``STILL``, ``persons == 1``) while adult leaves ->
             if an adult session previously saw ``>= 2`` persons and count dropped back to ``<= 1``
             (or only 1 box remains strictly inside calibrated ``sleep_roi`` and adult face hasn't
             reappeared for ``roi_solo_unseen_s``), stop refreshing ``last_seen_ts`` so the adult
             visit closes after ``leave_grace_s`` instead of running for hours!
        """
        out = []
        only_in_crib = (
            persons is not None
            and int(persons) <= 1
            and _all_boxes_in_roi(boxes, frame_wh, sleep_roi)
        )
        for key in list(self.active):
            sess = self.active[key]
            is_adult = sess.get('role') != 'baby'
            if persons is not None:
                p_cnt = int(persons)
                if p_cnt > sess.get('peak_persons', 1):
                    sess['peak_persons'] = p_cnt
            else:
                p_cnt = None

            still_present = gate_state != 'EMPTY'
            if still_present and is_adult and p_cnt is not None:
                face_age = t - float(sess.get('last_face_ts', sess['start_ts']))
                if p_cnt == 0:
                    still_present = False
                elif sess.get('peak_persons', 1) >= 2 and p_cnt < 2 and face_age >= 5.0:
                    # Room dropped from adult+baby (2+) back to solo baby (1) -> adult departed
                    still_present = False
                elif only_in_crib and face_age >= self.roi_solo_unseen_s:
                    # Only 1 person box remains strictly inside crib ROI & adult face unseen
                    still_present = False

            if still_present:
                sess['last_seen_ts'] = t
                continue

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
