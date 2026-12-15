"""Regression tests for the 2026-12-16 joint RDK X5 hardware + code audits
(Antigravity + ChatGPT independent verification findings).
"""
import array
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

from babycare import action_verify
from babycare.alerts.daily_digest import run_daily_digest
from babycare.alerts.engine import AlertEngine
from babycare.analytics import StructuredEventLogger, summarize_day
from babycare.audio.pcm_client import PcmSocketClient
from babycare.capture.clips import ClipPlanner
from babycare.gate import intervals
from babycare.gate.action_events import ActionTracker
from babycare.gate.perception import Perception, DEFAULTS as PERC_DEFAULTS
from babycare.gate.sleep_fsm import ASLEEP, AWAKE, UNCERTAIN, SleepFSM
from babycare.gate.state import Obs
from babycare.plugins.dosod import DosodActionSupplement, DosodDet, COCO80_NAMES
from babycare.portal_v2 import today_str


class AuditRegressions20261216Tests(unittest.TestCase):
    def test_p0_rtc_clock_jump_never_writes_negative_or_multiyear_intervals(self):
        with tempfile.TemporaryDirectory() as d:
            db = intervals.connect(os.path.join(d, 'babycare.sqlite'))
            # Simulate normal 2026 running interval, then cold-boot without RTC (2000-01-01 = 946684829),
            # then NTP jump forward back to 2026!
            intervals.sleep_apply(db, [('sleep_transition', None, AWAKE, 1797266300.0)])
            intervals.sleep_apply(db, [('sleep_transition', None, UNCERTAIN, 946684829.0)])
            intervals.sleep_apply(db, [('sleep_transition', UNCERTAIN, AWAKE, 1797346545.0)])
            rows = db.execute('SELECT state, start_ts, end_ts, duration_s FROM sleep_intervals ORDER BY sleep_id').fetchall()
            # Row 1 closed at backward jump: capped at 0s (never -8.5e8s!)
            self.assertEqual(rows[0][3], 0.0)
            # Row 2 closed at +27y forward jump: capped at 0s (never +8.5e8s!)
            self.assertEqual(rows[1][3], 0.0)

            # Even if a legacy database ALREADY had a corrupted 27-year row, summarize_day ignores it!
            db.execute(
                'INSERT INTO sleep_intervals(state, start_ts, end_ts, duration_s) VALUES (?,?,?,?)',
                ('UNCERTAIN', 946684835.0, 1797346545.0, 850661710.0),
            )
            db.commit()
            s = summarize_day(db, '2026-12-14', now_ts=1797264000.0)
            self.assertEqual(s['time_budget']['unknown_pct'], 0.0)
            self.assertEqual(s['time_budget']['offline_pct'], 100.0)
            db.close()

    def test_p0_clip_matching_prefers_event_id_and_never_links_disjoint_mp4(self):
        with tempfile.TemporaryDirectory() as d:
            cdir = Path(d)
            # Clip 1 covers [8.25, 40.25] for cry-1; Clip 2 covers [34.25, 69.25] for cry-2
            for name, evs, act in [
                ('cry-1-p01', ['cry-1'], [8.25, 40.25]),
                ('cry-2-p01', ['cry-2'], [34.25, 69.25]),
            ]:
                (cdir / f'{name}.mp4').write_bytes(b'fake')
                (cdir / f'{name}.json').write_text(json.dumps({
                    'clip': name, 'file': f'{name}.mp4', 'event_ids': evs, 'actual': act,
                }), encoding='utf-8')
            # Event [14.91, 24.46] MUST match cry-1-p01, NOT cry-2-p01 (legacy +/-30s bug!)
            self.assertEqual(
                action_verify._find_overlapping_clip(cdir, 14.91, 24.46, event_id='cry-1'),
                'cry-1-p01.mp4',
            )
            self.assertEqual(
                action_verify._find_overlapping_clip(cdir, 14.91, 24.46),
                'cry-1-p01.mp4',
            )
            # Disjoint event at [90.0, 95.0] MUST return None, NEVER cry-2-p01!
            self.assertIsNone(action_verify._find_overlapping_clip(cdir, 90.0, 95.0))

    def test_p0_pcm_client_fresh_window_refuses_frozen_stall_buffer(self):
        c = PcmSocketClient('/tmp/no-sock', rate=16000, capacity_s=4.0)
        with c._lock:
            c._buf = array.array('h', [100] * 16000)
            c._samples_rx = 16000
            c._last_rx_mono = time.monotonic()
        # First fresh read succeeds
        self.assertIsNotNone(c.fresh_window_bytes(15600, min_new_samples=4000, max_age_s=2.5))
        # Second read with NO new bytes arriving (stalled socket!) MUST return None!
        self.assertIsNone(c.fresh_window_bytes(15600, min_new_samples=4000, max_age_s=2.5))
        # After 8000 fresh samples arrive, read succeeds again
        with c._lock:
            c._buf.extend([200] * 8000)
            c._samples_rx += 8000
            c._last_rx_mono = time.monotonic()
        self.assertIsNotNone(c.fresh_window_bytes(15600, min_new_samples=4000, max_age_s=2.5))

    def test_p0_unhealthy_frames_never_trigger_asleep_or_still_too_long(self):
        fsm = SleepFSM({
            'enabled': True, 'asleep_after_s': 60.0, 'awake_after_s': 10.0,
            'no_person_after_s': 30.0, 'unhealthy_reset_s': 10.0,
            'require_roi': True, 'sleep_roi': [0.1, 0.1, 0.9, 0.9],
            'status_path': '/tmp/sleep-unhealthy-test.json',
        })
        act = ActionTracker({
            'enabled': True, 'still_too_long_s': 60.0, 'leaving_min_present_s': 5.0,
            'unhealthy_reset_s': 10.0, 'status_path': '/tmp/action-unhealthy-test.json',
        })
        fsm.update(0.0, 'STILL', Obs(0.0, True, 1, 0.0, ((200, 100, 400, 300),), (640, 360)))
        act.on_gate_transition(None, 'STILL', 0.0)
        for t in range(1, 20):
            fsm.update(float(t), 'STILL', Obs(float(t), True, 1, 0.0, ((200, 100, 400, 300),), (640, 360)))
            self.assertEqual(act.tick(float(t), 'STILL', healthy=True), [])
        # Camera dies -> 200 seconds of unhealthy frames!
        for t in range(20, 220):
            fsm.update(float(t), 'STILL', Obs(float(t), False))
            self.assertEqual(act.tick(float(t), 'STILL', healthy=False), [])
        self.assertNotEqual(fsm.state, ASLEEP)
        self.assertEqual(fsm.state, UNCERTAIN)
        self.assertEqual(fsm.reason, 'stream_unhealthy')
        self.assertEqual(act.stats['still_too_long'], 0)

    def test_p0_alerts_respects_disabled_stale_cry_missing_hb_and_local_first_db(self):
        with tempfile.TemporaryDirectory() as d:
            run_dir = Path(d) / 'run'
            data_dir = Path(d) / 'data'
            run_dir.mkdir()
            data_dir.mkdir()

            # 1. enabled=False emits nothing even when cry is open
            (run_dir / 'cry-status.json').write_text(json.dumps({'open': True, 'last_score': 0.9, 'ts': 2000.0}))
            eng_off = AlertEngine(data_dir, run_dir=run_dir, cfg={'enabled': False, 'min_free_gib': 0}, frame_probe=lambda: True)
            self.assertEqual(eng_off.check_once(now=2000.0), [])

            # 2. Stale cry-status.json (1000s old) must NOT fire cry alert
            (run_dir / 'cry-status.json').write_text(json.dumps({'open': True, 'last_score': 0.9, 'ts': 1000.0}))
            (run_dir / 'audio-status.json').write_text(json.dumps({'updated': 2000.0}))
            (run_dir / 'sleep-status.json').write_text(json.dumps({'ts': 2000.0}))
            eng = AlertEngine(data_dir, run_dir=run_dir, cfg={'heartbeat_stall_s': 45.0, 'min_free_gib': 0}, frame_probe=lambda: True)
            self.assertEqual(eng.check_once(now=2000.0), [])

            # 3. Missing heartbeat file fires fault after stall_s grace
            (run_dir / 'sleep-status.json').unlink()
            self.assertEqual(eng.check_once(now=2010.0), [])  # grace start
            em = eng.check_once(now=2060.0)                  # 50s > 45s stall
            self.assertTrue(any(e['kind'] == 'fault_gate' for e in em))

            # 4. Local-first SQLite write occurs BEFORE outbound Feishu HTTP returns!
            db_rows_seen_during_send = []

            class _SlowBot:
                configured = True

                def send_card(self, title, body, severity='high', lan_url=''):
                    chk = intervals.connect(str(data_dir / 'babycare.sqlite'))
                    cnt = chk.execute("SELECT count(*) FROM alerts WHERE kind='cry'").fetchone()[0]
                    chk.close()
                    db_rows_seen_during_send.append((cnt, lan_url))
                    return {'ok': True, 'status': 'sent'}

            (run_dir / 'cry-status.json').write_text(json.dumps({'open': True, 'last_score': 0.85, 'ts': 2100.0}))
            (run_dir / 'sleep-status.json').write_text(json.dumps({'ts': 2100.0}))
            (run_dir / 'audio-status.json').write_text(json.dumps({'updated': 2100.0}))
            eng2 = AlertEngine(data_dir, run_dir=run_dir, cfg={
                'cry_min_duration_s': 0.0, 'min_free_gib': 0, 'lan_portal_url': 'auto',
            }, bot=_SlowBot(), frame_probe=lambda: True)
            eng2.check_once(now=2100.0)
            self.assertEqual(len(db_rows_seen_during_send), 1)
            self.assertEqual(db_rows_seen_during_send[0][0], 1)  # Already committed BEFORE Feishu returned!
            self.assertTrue(db_rows_seen_during_send[0][1].startswith('http://'))

    def test_p1_daily_digest_skips_cloud_ai_when_channel_unconfigured(self):
        with tempfile.TemporaryDirectory() as d:
            cfg_p = os.path.join(d, 'alerts.json')
            with open(cfg_p, 'w') as f:
                json.dump({'digest_enabled': True, 'digest_feishu_webhook': '', 'digest_fallback_to_alerts': False}, f)
            called = []

            class _BoomCloud:
                enabled = True
                def generate_daily_report(self, *a, **kw):
                    called.append(True)
                    return {'ok': True, 'summary': 'should not run'}

            res = run_daily_digest(d, day_str='2026-12-16', alerts_cfg_path=cfg_p, cloud_client=_BoomCloud())
            self.assertEqual(res['send_result']['status'], 'digest_channel_unconfigured')
            self.assertEqual(called, [])  # Zero DeepSeek API tokens wasted!

    def test_p1_concurrent_clip_events_do_not_cut_motion_clip_short(self):
        p = ClipPlanner(pre_roll_s=10.0, post_roll_s=15.0, max_s=600.0)
        c = p.event_start(100.0, 'act-1')
        p.event_start(105.0, 'cry-1')
        p.event_end(110.0, event_id='cry-1')       # cry ends while motion act-1 is still active!
        self.assertIsNone(c.end)                   # MUST stay open!
        self.assertEqual(p.tick(130.0), [])
        p.event_end(165.0, event_id='act-1')       # now both ended
        self.assertEqual(c.end, 180.0)             # 165 + 15s post-roll!
        self.assertEqual(p.tick(180.0), [c])

    def test_p1_dosod_vocab_coverage_accurate_copy_and_no_standalone_cup(self):
        class _Coco80Det:
            model_path = 'dosod_s.bin'
            num_classes = 80
            vocab = COCO80_NAMES
            last_infer_ms = 25.0
            def detect(self, frame, **kw):
                return [DosodDet(41, 'cup', 0.65, (200.0, 150.0, 250.0, 210.0),
                                 'feeding_prop', '水杯', '🍼', 'feed_bottle')]

        sup = DosodActionSupplement(_Coco80Det(), {'min_hits': 2, 'interval_s': 0.5, 'recheck_enabled': False})
        snap = sup.status_snapshot(10.0)
        self.assertIn('feeding_prop', snap['supported_groups'])
        self.assertIn('diaper_prop', snap['unsupported_groups'])
        fr = np.zeros((360, 640, 3), dtype=np.uint8)
        sup.process(10.0, fr, [(180, 100, 380, 320)])
        evs = sup.process(11.0, fr, [(180, 100, 380, 320)])
        self.assertEqual(len(evs), 1)
        self.assertIn('20 秒内检出 2 次', evs[0]['evidence'])
        self.assertNotIn('连续', evs[0]['evidence'])

        # Generic 'cup' alone must NOT spawn a standalone feeding candidate!
        with tempfile.TemporaryDirectory() as d:
            db = intervals.connect(os.path.join(d, 'b.sqlite'))
            action_verify.ensure_schema(db)
            evlog = StructuredEventLogger(db, log_dir=os.path.join(d, 'logs'))
            now = time.time()
            evlog.emit('prop', 'feeding_prop', now - 60, source='auto_dosod', subject='水杯', payload={
                'group': 'feeding_prop', 'label': 'cup', 'label_zh': '水杯', 'icon': '🍼',
                'score': 0.65, 'hits': 2, 'near_person': True, 'in_crib': False,
                'suggested_action': 'feed_bottle', 'evidence': 'DOSOD cup',
            })
            cands = action_verify.list_action_candidates(db, day_str=today_str(now))
            self.assertEqual(cands['candidates'], [])
            db.close()

    def test_p1_lowlight_pose_relaxes_kp_threshold(self):
        # Dark frame (mean luma 30 < 70) with soft keypoint confidence 0.30 (below day 0.45, above dark 0.25)
        kps = np.zeros((1, 17, 3), dtype=np.float32)
        kps[0, 0, 2] = 0.30   # nose
        kps[0, 5, 2] = 0.30   # left shoulder
        pbox = np.array([[100.0, 80.0, 260.0, 280.0]], dtype=np.float32)
        perc = Perception(PERC_DEFAULTS, pose_fn=lambda fr: (pbox, np.array([0.8]), kps))
        dark_frame = np.full((360, 640, 3), 30, dtype=np.uint8)
        o1 = perc.observe(1.0, dark_frame, True, [(100.0, 80.0, 260.0, 280.0)])
        o2 = perc.observe(2.0, dark_frame, True, [(100.0, 80.0, 260.0, 280.0)])
        self.assertEqual(o2.persons, 1)  # Trusted under dark_kp_thres=0.25!


if __name__ == '__main__':
    unittest.main()
