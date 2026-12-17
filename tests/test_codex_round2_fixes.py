"""Regression tests for all Round-2 reliability, analytics, HOI & acceptance fixes (Cases A-N + Group-Vote + Pose-Wrist Zoom)."""
from contextlib import closing
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from babycare import action_verify, feedback
from babycare.analytics.event_log import StructuredEventLogger
from babycare.analytics.sessions import day_bounds, summarize_day, summarize_range
from babycare.gate import intervals
from babycare.gate.action_events import ActionTracker, load_action_config
from babycare.gate.interactions import CaregiverInteractionTracker
from babycare.gate.state import Gate, Obs
from babycare.plugins.dosod import DosodActionSupplement, DosodDet
from babycare.portal_v2 import PortalApp


def _face(pid, role, name=None):
    return {
        'kind': 'baby' if role == 'baby' else 'known_adult',
        'person_id': pid,
        'person_name': name or role,
        'role': role,
        'sim': 0.91,
    }


class CodexRound2ReliabilityTests(unittest.TestCase):
    DAY = '2026-12-15'

    def setUp(self):
        self.s, self.e = day_bounds(self.DAY)
        self.t = self.s + 36000.0  # 10:00

    def test_A_backfill_and_forced_distinct_logs_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            app = PortalApp(p / 'bf', run_dir=p / 'bf', etc_dir=p / 'bf', go2rtc_url='', live_rtsp='')
            r12 = app.add_care_log({'kind': 'feed_bottle', 'ts': self.s + 43200, 'amount_ml': 90})
            r08 = app.add_care_log({'kind': 'feed_bottle', 'ts': self.s + 28800, 'amount_ml': 110})
            self.assertTrue(r12['ok'])
            self.assertTrue(r08['ok'])
            care = app.get_summary(self.DAY)['care']
            self.assertEqual(care['feed_count'], 2)
            self.assertAlmostEqual(care['feed_ml_total'], 200.0)

            # Duplicate within +-60s without force is still rejected
            rdup = app.add_care_log({'kind': 'feed_bottle', 'ts': self.s + 28820, 'amount_ml': 110})
            self.assertFalse(rdup['ok'])
            self.assertTrue(rdup.get('duplicate'))

            # Forced distinct amount_ml supplemental feed within 60s must NOT be collapsed!
            app2 = PortalApp(p / 'fc', run_dir=p / 'fc', etc_dir=p / 'fc', go2rtc_url='', live_rtsp='')
            a1 = app2.add_care_log({'kind': 'feed_bottle', 'ts': self.t, 'amount_ml': 20})
            a2 = app2.add_care_log({'kind': 'feed_bottle', 'ts': self.t + 10, 'amount_ml': 40, 'force': True})
            self.assertTrue(a1['ok'] and a2['ok'])
            care2 = app2.get_summary(self.DAY)['care']
            self.assertEqual(care2['feed_count'], 2)
            self.assertAlmostEqual(care2['feed_ml_total'], 60.0)

    def test_B_confirm_retry_change_and_ignore_are_clean(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            app = PortalApp(p, run_dir=p, etc_dir=p, go2rtc_url='', live_rtsp='')
            with closing(app._connect()) as db:
                intervals.cry_start(db, 'cry-0001', self.t, 0.88)
                intervals.cry_end(db, 'cry-0001', self.t + 10)
            (app.clips_dir / 'fixture.mp4').write_bytes(b'fake-mp4')
            base = {'cand_id': 'cry-1', 'start_ts': self.t, 'clip_file': 'fixture.mp4'}

            # 1. Confirm feed_bottle 90ml
            app.confirm_action_candidate({**base, 'verified_action': 'feed_bottle', 'amount_ml': 90})
            # 2. Retry same confirmation -> idempotent (still 1 row, 90ml)
            app.confirm_action_candidate({**base, 'verified_action': 'feed_bottle', 'amount_ml': 90})
            with closing(app._connect()) as db:
                rows = db.execute('SELECT kind, amount_ml FROM care_logs').fetchall()
                pins = db.execute('SELECT end_ts - start_ts FROM event_clips WHERE pinned=1').fetchall()
                self.assertEqual(rows, [('feed_bottle', 90.0)])
                self.assertEqual(pins, [(10.0,)])

            # 3. Change to diaper_wet -> old feed row deleted, feedback updated to diaper_wet
            app.confirm_action_candidate({**base, 'verified_action': 'diaper_wet', 'amount_ml': None})
            with closing(app._connect()) as db:
                rows = db.execute('SELECT kind, amount_ml FROM care_logs').fetchall()
                verdicts = feedback.latest_verdicts(db)
                self.assertEqual(rows, [('diaper_wet', None)])
                self.assertEqual(verdicts, [('actv-cry-1', 'diaper_wet', 'correct')])

            # 4. Change to ignored -> care_logs empty, care_log_id NULL, unpinned, verdict false_positive
            app.confirm_action_candidate({**base, 'verified_action': 'ignored', 'amount_ml': None})
            with closing(app._connect()) as db:
                self.assertEqual(db.execute('SELECT * FROM care_logs').fetchall(), [])
                actv = db.execute('SELECT verified_action, care_log_id FROM action_verifications').fetchall()
                self.assertEqual(actv, [('ignored', None)])
                self.assertEqual(db.execute('SELECT * FROM event_clips WHERE pinned=1').fetchall(), [])
                self.assertEqual(feedback.latest_verdicts(db), [('actv-cry-1', 'diaper_wet', 'false_positive')])

    def test_C_and_D_no_awake_wake_and_cross_midnight_sleep(self):
        # Case C: ASLEEP followed only by NO_PERSON (0s AWAKE) must NOT count as formal wake
        with closing(intervals.connect(':memory:')) as db:
            db.execute('INSERT INTO sleep_intervals(state,start_ts,end_ts,duration_s) VALUES (?,?,?,?)',
                       ('ASLEEP', self.s, self.s + 600, 600))
            db.execute('INSERT INTO sleep_intervals(state,start_ts,end_ts,duration_s) VALUES (?,?,?,?)',
                       ('NO_PERSON', self.s + 600, self.s + 1800, 1200))
            rep = summarize_day(db, self.DAY, now_ts=self.s + 1800)
            self.assertEqual(rep['sleep']['sleep_count'], 1)
            self.assertEqual(rep['sleep']['wake_count'], 0)
            self.assertEqual(rep['sleep']['night_wake_count'], 0)

        # Case D: 12-min continuous ASLEEP across midnight (6m + 6m) must NOT be dropped
        with closing(intervals.connect(':memory:')) as db:
            db.execute('INSERT INTO sleep_intervals(state,start_ts,end_ts,duration_s) VALUES (?,?,?,?)',
                       ('ASLEEP', self.e - 360, self.e + 360, 720))
            days = summarize_range(db, self.DAY, '2026-12-16')
            self.assertEqual(days[0]['sleep']['sleep_count'], 1)
            self.assertAlmostEqual(days[0]['sleep']['total_sleep_s'], 360.0)
            self.assertEqual(days[0]['sleep']['wake_count'], 0)
            self.assertEqual(days[1]['sleep']['sleep_count'], 1)
            self.assertAlmostEqual(days[1]['sleep']['total_sleep_s'], 360.0)
            self.assertEqual(days[1]['sleep']['wake_count'], 0)

    def test_E_F_G_caregiver_interactions_isolation_and_cry_reopen(self):
        # Case E: baby_seen must NEVER generate a caregiver_visit candidate
        with closing(intervals.connect(':memory:')) as db:
            tr = CaregiverInteractionTracker()
            intervals.interaction_apply(db, tr.on_face_events(self.t, [_face(2, 'baby', 'Baby')]))
            intervals.interaction_apply(db, tr.close_all(self.t + 200))
            cands = action_verify.list_action_candidates(db, day_str=self.DAY)['candidates']
            self.assertEqual(cands, [])

        # Case F: two carers sharing role='nanny' closing only person_id=1 must leave person_id=2 open
        with closing(intervals.connect(':memory:')) as db:
            tr = CaregiverInteractionTracker()
            intervals.interaction_apply(db, tr.on_face_events(self.t, [_face(1, 'nanny', 'A'), _face(2, 'nanny', 'B')]))
            tr.on_face_events(self.t + 29, [_face(2, 'nanny', 'B')])
            closed = tr.tick(self.t + 31, 'STILL', persons=0)
            intervals.interaction_apply(db, closed)
            rows = db.execute('SELECT person_id, duration_s FROM caregiver_interactions ORDER BY person_id').fetchall()
            self.assertEqual(rows[0][0], 1)
            self.assertIsNotNone(rows[0][1])
            self.assertEqual(rows[1], (2, None))

        # Case G: returning caregiver (reopened within reentry_merge_gap_s) receives cry_response credit
        with closing(intervals.connect(':memory:')) as db:
            tr = CaregiverInteractionTracker()
            intervals.interaction_apply(db, tr.on_face_events(self.t, [_face(1, 'mom')]))
            intervals.interaction_apply(db, tr.tick(self.t + 31, 'EMPTY', persons=0))
            tr.on_cry_start(self.t + 50)
            intervals.interaction_apply(db, tr.on_face_events(self.t + 55, [_face(1, 'mom')]))
            intervals.interaction_apply(db, tr.on_face_events(self.t + 90, [_face(2, 'dad')]))
            rows = db.execute(
                'SELECT role, kind, cry_response_latency_s FROM caregiver_interactions ORDER BY person_id'
            ).fetchall()
            self.assertEqual(rows, [('mom', 'cry_response', 5.0), ('dad', 'bedside_care', None)])

    def test_H_L_N_still_too_long_duration_and_outage_resume(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = load_action_config('/nonexistent')
            cfg['status_path'] = str(Path(d) / 'action.json')
            # Case H: duration persisted even when end_ts is None
            with closing(intervals.connect(':memory:')) as db:
                tr = ActionTracker(cfg)
                tr.on_gate_transition('EMPTY', 'STILL', self.t)
                act = tr.tick(self.t + 1800, 'STILL')
                intervals.action_apply(db, act)
                stored = db.execute('SELECT end_ts, duration_s FROM action_events').fetchall()
                self.assertEqual(stored, [(None, 1800.0)])

            # Case L: resumes stillness dwell after >= 10s camera outage while still in STILL
            tr2 = ActionTracker(cfg)
            tr2.on_gate_transition('EMPTY', 'STILL', self.t)
            tr2.tick(self.t + 1, 'STILL', False)
            tr2.tick(self.t + 12, 'STILL', False)
            tr2.tick(self.t + 13, 'STILL', True)
            evs = tr2.tick(self.t + 1815, 'STILL', True)
            self.assertEqual(len(evs), 1)
            self.assertEqual(evs[0][1], 'still_too_long')

            # Case N: full Gate + ActionTracker 3 fps outage recovery
            g = Gate()
            tr3 = ActionTracker(cfg)
            alerts = []
            for i in range(1830 * 3):
                dt = i / 3.0
                healthy = not (10.0 <= dt < 22.0)
                obs = Obs(self.t + dt, healthy, 1 if healthy else 0, 0.0)
                for a in g.update(obs):
                    if a[0] == 'transition':
                        tr3.on_gate_transition(*a[1:])
                alerts += [a[1] for a in tr3.tick(self.t + dt, g.state, healthy=healthy)]
            self.assertEqual(alerts, ['still_too_long'])

    def test_I_J_K_M_interleaved_props_timeline_feedback_and_shutdown(self):
        # Case I: interleaved feeding -> diaper -> feeding merges into 1 feeding + 1 diaper
        with closing(intervals.connect(':memory:')) as db:
            ev = StructuredEventLogger(db)
            for off, grp, lbl in [(0, 'feeding_prop', 'bottle'), (30, 'diaper_prop', 'diaper'), (60, 'feeding_prop', 'bottle')]:
                ev.emit('prop', grp, self.t + off, source='auto_dosod', payload={'label': lbl, 'near_person': True, 'score': 0.85})
            cands = action_verify.list_action_candidates(db, day_str=self.DAY)['candidates']
            self.assertEqual(sorted(c['suggested_action'] for c in cands), ['diaper_wet', 'feed_bottle'])

        # Case J: early care_log is NEVER truncated by newer sound & cry rows
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            app = PortalApp(p / 'tl', run_dir=p / 'tl', etc_dir=p / 'tl', go2rtc_url='', live_rtsp='')
            app.add_care_log({'kind': 'feed_bottle', 'ts': self.t, 'amount_ml': 90})
            with closing(app._connect()) as db:
                ev = StructuredEventLogger(db)
                for i in range(120):
                    ev.emit('sound', 'home_activity', self.t + 100 + i)
                for i in range(280):
                    intervals.cry_start(db, f'e{i}', self.t + 300 + 40 * i, 0.66)
                    intervals.cry_end(db, f'e{i}', self.t + 310 + 40 * i)
            tl = app.get_timeline(self.DAY)
            self.assertEqual(sum(1 for x in tl['items'] if x['type'] == 'care_log'), 1)
            self.assertEqual(len(tl['items']), 400)

            # Case K: clip metadata event_ids maps to cry-123 & upgrades events.kind from clip -> cry
            app_k = PortalApp(p / 'fb', run_dir=p / 'fb', etc_dir=p / 'fb', go2rtc_url='', live_rtsp='')
            (app_k.clips_dir / 'fixture.mp4').write_bytes(b'fake-mp4')
            (app_k.clips_dir / 'fixture.json').write_text(
                json.dumps({'file': 'fixture.mp4', 'actual': [self.t - 5, self.t + 16], 'event_ids': ['cry-123']}),
                encoding='utf-8',
            )
            with closing(app_k._connect()) as db:
                intervals.cry_start(db, 'cry-123', self.t, 0.72)
                intervals.cry_end(db, 'cry-123', self.t + 5)
            clip_obj = app_k.get_timeline(self.DAY)['clips'][0]
            self.assertEqual(clip_obj['event_id'], 'cry-123')
            app_k.submit_feedback({'event_id': clip_obj['event_id'], 'kind': 'clip', 'verdict': 'correct',
                                   'clip_file': 'fixture.mp4', 'start_ts': self.t - 5, 'end_ts': self.t + 16})
            app_k.submit_feedback({'event_id': clip_obj['event_id'], 'kind': 'cry', 'verdict': 'correct',
                                   'clip_file': 'fixture.mp4', 'start_ts': self.t - 5, 'end_ts': self.t + 16, 'cry_reason': 'hungry'})
            with closing(app_k._connect()) as db:
                self.assertEqual(feedback.latest_verdicts(db), [('cry-123', 'cry', 'correct')])
            cry_verdicts = [i.get('verdict') for i in app_k.get_timeline(self.DAY)['items'] if i['type'] == 'cry']
            self.assertEqual(cry_verdicts, ['correct'])

        # Case M: close_open closes sleep_intervals on shutdown so downtime stays offline, NOT sleep!
        with closing(intervals.connect(':memory:')) as db:
            intervals.apply(db, [('transition', None, 'STILL', self.s)])
            intervals.sleep_apply(db, [('sleep_transition', None, 'UNCERTAIN', self.s),
                                       ('sleep_transition', 'UNCERTAIN', 'ASLEEP', self.s + 600)])
            intervals.close_open(db, self.s + 1200)
            db.commit()
            intervals.apply(db, [('transition', None, 'EMPTY', self.s + 4800)])
            intervals.sleep_apply(db, [('sleep_transition', None, 'UNCERTAIN', self.s + 4800)])
            rep = summarize_day(db, self.DAY, now_ts=self.s + 4800)
            self.assertAlmostEqual(rep['sleep']['total_sleep_s'], 600.0)
            self.assertGreater(rep['time_budget']['offline_pct'], 70.0)

    def test_dosod_cross_label_vote_blocked_and_pose_wrist_zoom_rescues_48px(self):
        class _ScriptDet:
            score_threshold = 0.28
            last_infer_ms = 20.0

            def __init__(self, fn):
                self.fn = fn
                self.calls = []

            def detect(self, frame, *, score_threshold=None):
                h, w = frame.shape[:2]
                self.calls.append((w, h))
                return self.fn(w, h, len(self.calls))

        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        pbox = (100.0, 40.0, 520.0, 350.0)

        # 1. baby bottle + bib must NEVER combine into 2 hits!
        bottle = DosodDet(0, 'baby bottle', 0.72, (160.0, 140.0, 210.0, 220.0),
                          group='feeding_prop', label_zh='奶瓶', icon='🍼', suggested_action='feed_bottle')
        bib = DosodDet(4, 'bib', 0.70, (420.0, 160.0, 480.0, 240.0),
                       group='feeding_prop', label_zh='口水巾', icon='🍼', suggested_action='feed_bottle')
        det_mix = _ScriptDet(lambda w, h, n: [bottle] if n == 1 else [bib])
        sup_mix = DosodActionSupplement(det_mix, {'interval_s': 0.5, 'min_hits': 2, 'recheck_enabled': False})
        self.assertEqual(sup_mix.process(10.0, frame, person_boxes=[pbox]), [])
        self.assertEqual(sup_mix.process(11.0, frame, person_boxes=[pbox]), [])
        self.assertEqual(sup_mix.stats['confirmed_events'], 0)

        # 2. Pose-guided wrist zoom rescues tiny 48px Pigeon bottle even when Stage-1 returns []!
        def _wrist_rescue(w, h, n):
            if w == 640 and h == 360:
                return []  # Stage-1 missed tiny 48px bottle completely!
            # Stage-2 zoomed around wrist -> detects bottle cleanly!
            return [DosodDet(0, 'baby bottle', 0.74, (85.0, 75.0, 125.0, 135.0),
                             group='feeding_prop', label_zh='奶瓶', icon='🍼', suggested_action='feed_bottle')]

        det_wz = _ScriptDet(_wrist_rescue)
        sup_wz = DosodActionSupplement(det_wz, {'interval_s': 0.5, 'min_hits': 2, 'recheck_enabled': True, 'recheck_cooldown_s': 0.4})
        tracks = ({'id': 1, 'box': list(pbox), 'coasting': False, 'wrists': [[210.0, 190.0, 0.98]]},)
        self.assertEqual(sup_wz.process(10.0, frame, person_boxes=[pbox], person_tracks=tracks), [])
        evs = sup_wz.process(10.6, frame, person_boxes=[pbox], person_tracks=tracks)
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0]['recheck_mode'], 'pose_wrist_zoom')
        self.assertTrue(evs[0]['rechecked'])
        self.assertTrue(evs[0]['handheld'])

        # 3. Blind pose_wrist_zoom must reject weak 0.34 baby-fist FP (< recheck_blind_min_score=0.38)!
        def _weak_fist(w, h, n):
            if w == 640 and h == 360:
                return []
            return [DosodDet(0, 'baby bottle', 0.34, (85.0, 75.0, 125.0, 135.0),
                             group='feeding_prop', label_zh='奶瓶', icon='🍼', suggested_action='feed_bottle')]

        det_fp = _ScriptDet(_weak_fist)
        sup_fp = DosodActionSupplement(det_fp, {'interval_s': 0.5, 'min_hits': 1, 'recheck_enabled': True, 'recheck_cooldown_s': 0.4})
        self.assertEqual(sup_fp.process(10.0, frame, person_boxes=[pbox], person_tracks=tracks), [])

        # 4. Standalone passive props (thermometer, low-score worn diaper 0.52) must NOT spam action cards!
        with closing(intervals.connect(':memory:')) as db:
            ev = StructuredEventLogger(db)
            ev.emit('prop', 'diaper_prop', self.t, source='auto_dosod',
                    payload={'label': 'thermometer', 'near_person': True, 'score': 0.72})
            ev.emit('prop', 'diaper_prop', self.t + 30, source='auto_dosod',
                    payload={'label': 'diaper', 'near_person': True, 'score': 0.52})
            cands = action_verify.list_action_candidates(db, day_str=self.DAY)['candidates']
            self.assertEqual(cands, [])


if __name__ == '__main__':
    unittest.main()
