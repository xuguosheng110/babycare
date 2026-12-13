"""Unit tests for SORT/ByteTrack-style person coasting, back-view torso pose
verification, anti-spam cry alerts + channel separation, and 8088 alert policy
& periodic static snapshot gallery APIs.
"""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

import numpy as np

from babycare.alerts.daily_digest import run_daily_digest
from babycare.alerts.engine import AlertEngine
from babycare.gate import intervals
from babycare.gate.perception import Perception, load_perception_config
from babycare.portal_v2 import PortalApp, make_handler


class _DummyBot:
    configured = True

    def __init__(self):
        self.sent = []

    def send_card(self, title, body, severity='info', lan_url=''):
        self.sent.append((severity, title, body))
        return {'ok': True, 'status': 'sent'}


class TrackerAndPoseTests(unittest.TestCase):
    def _frame(self):
        return np.full((360, 640, 3), 120, dtype=np.uint8)

    def test_confirmed_track_coasts_across_detector_dropout(self):
        """Once a person is confirmed, a 3s detector dropout keeps persons=1 with coasting=True,
        then cleanly expires past coast_s so Gate never flickers 1->0->EMPTY."""
        cfg = load_perception_config(None)
        cfg['pose']['enabled'] = False
        cfg['tracker']['coast_s'] = 4.5
        cfg['tracker']['max_miss_s'] = 6.0
        p = Perception(cfg, pose_fn=None)
        frame = self._frame()
        box = (200.0, 60.0, 420.0, 320.0, 0.85, 0)

        # Confirm track over 2 frames
        o1 = p.observe(10.0, frame, True, [box])
        self.assertEqual(o1.persons, 1)
        self.assertFalse(o1.tracks[0]['coasting'])
        o2 = p.observe(10.4, frame, True, [(204.0, 60.0, 424.0, 320.0, 0.85, 0)])
        self.assertEqual(o2.persons, 1)

        # Detector drops out for 3.0s -> track coasts smoothly instead of flickering to 0
        o3 = p.observe(13.4, frame, True, [])
        self.assertEqual(o3.persons, 1)
        self.assertEqual(len(o3.tracks), 1)
        self.assertTrue(o3.tracks[0]['coasting'])
        self.assertEqual(o3.tracks[0]['id'], o1.tracks[0]['id'])

        # Past coast_s (4.5s) -> track stops coasting and persons returns to 0
        o4 = p.observe(15.5, frame, True, [])
        self.assertEqual(o4.persons, 0)
        self.assertEqual(o4.tracks, ())

    def test_back_view_torso_keypoints_confirm_person_while_chair_rejected(self):
        """A person sitting with back turned (4 torso keypoints, 0 facial keypoints)
        must be confirmed, while an empty chair (0 keypoints) is rejected."""
        cfg = load_perception_config(None)
        cfg['pose']['enabled'] = True
        cfg['pose']['kp_thres'] = 0.45
        cfg['pose']['min_torso_kp'] = 4
        box = (200.0, 50.0, 440.0, 330.0, 0.80, 0)

        # Back-turned person: shoulders (5,6) + hips (11,12) visible, face (0..4) occluded
        kps_back = np.zeros((17, 3), dtype=np.float32)
        for idx in (5, 6, 11, 12):
            kps_back[idx] = [320.0, 180.0, 0.72]

        def pose_back(_f):
            return np.array([[200.0, 50.0, 440.0, 330.0]]), np.array([0.9]), np.stack([kps_back])

        def pose_empty(_f):
            return np.zeros((0, 4)), np.zeros(0), np.zeros((0, 17, 3))

        p_back = Perception(cfg, pose_fn=pose_back)
        p_back.observe(1.0, self._frame(), True, [box])
        o_back = p_back.observe(1.4, self._frame(), True, [box])
        self.assertEqual(o_back.persons, 1)

        # Empty chair: detector false-positive box, pose returns no valid keypoints
        p_chair = Perception(cfg, pose_fn=pose_empty)
        p_chair.observe(1.0, self._frame(), True, [box])
        o_chair = p_chair.observe(1.4, self._frame(), True, [box])
        self.assertEqual(o_chair.persons, 0)


class AlertThrottleAndChannelSeparationTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.data_root = os.path.join(self.td.name, 'data')
        self.run_dir = os.path.join(self.td.name, 'run')
        self.etc_dir = os.path.join(self.td.name, 'etc')
        os.makedirs(self.data_root, exist_ok=True)
        os.makedirs(self.run_dir, exist_ok=True)
        os.makedirs(self.etc_dir, exist_ok=True)

    def tearDown(self):
        self.td.cleanup()

    def _write_cry(self, is_open, open_since=None, score=0.42):
        with open(os.path.join(self.run_dir, 'cry-status.json'), 'w', encoding='utf-8') as f:
            json.dump({'open': is_open, 'open_since': open_since, 'last_score': score}, f)

    def test_cry_duration_wave_dedup_cooldown_and_hourly_cap(self):
        bot = _DummyBot()
        eng = AlertEngine(
            self.data_root, run_dir=self.run_dir, bot=bot, frame_probe=lambda: True,
            cfg={'cry_push_enabled': True, 'cry_min_duration_s': 3.0,
                 'cry_cooldown_s': 300.0, 'cry_max_per_hour': 2, 'min_free_gib': 0.0},
        )
        # Wave 1 starts at t=1000: at t=1001.5 (<3s) must NOT fire yet
        self._write_cry(True, open_since=1000.0)
        self.assertEqual(eng.check_once(now=1001.5), [])

        # At t=1004.0 (>=3s) fires once
        ev1 = eng.check_once(now=1004.0)
        self.assertEqual(len(ev1), 1)
        self.assertEqual(len(bot.sent), 1)

        # Still same wave at t=1050.0 -> wave dedup suppresses duplicate push
        self.assertEqual(eng.check_once(now=1050.0), [])

        # Wave ends then restarts within 300s cooldown (t=1150 < 1004+300) -> suppressed by cooldown
        self._write_cry(False)
        eng.check_once(now=1100.0)
        self._write_cry(True, open_since=1140.0)
        self.assertEqual(eng.check_once(now=1150.0), [])

        # Wave 2 after cooldown (t=1350 > 1004+300) -> fires (2/2 hourly cap)
        self._write_cry(False)
        eng.check_once(now=1330.0)
        self._write_cry(True, open_since=1345.0)
        ev2 = eng.check_once(now=1350.0)
        self.assertEqual(len(ev2), 1)
        self.assertEqual(len(bot.sent), 2)

        # Wave 3 after cooldown (t=1705 > 1350+300) still inside 1 hour -> blocked by cry_max_per_hour=2
        self._write_cry(False)
        eng.check_once(now=1690.0)
        self._write_cry(True, open_since=1700.0)
        self.assertEqual(eng.check_once(now=1705.0), [])
        self.assertEqual(len(bot.sent), 2)

    def test_cry_push_disabled_and_config_hot_reload(self):
        cfg_path = os.path.join(self.etc_dir, 'alerts.json')
        with open(cfg_path, 'w', encoding='utf-8') as f:
            json.dump({'cry_push_enabled': False, 'cry_cooldown_s': 600.0,
                       'cry_min_duration_s': 0.0, 'min_free_gib': 0.0}, f)
        bot = _DummyBot()
        eng = AlertEngine(
            self.data_root, run_dir=self.run_dir, bot=bot, frame_probe=lambda: True,
            cfg={'cry_push_enabled': True, 'cry_cooldown_s': 300.0, 'min_free_gib': 0.0}, cfg_path=cfg_path,
        )
        # Force mtime mismatch so hot-reload runs immediately
        eng._cfg_mtime = 0.0
        self._write_cry(True, open_since=100.0)
        ev = eng.check_once(now=105.0)
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]['feishu_status'], 'muted_by_policy')
        self.assertEqual(len(bot.sent), 0)
        self.assertEqual(eng.cfg['cry_cooldown_s'], 600.0)

    def test_daily_digest_isolated_from_realtime_alert_webhook(self):
        cfg_path = os.path.join(self.etc_dir, 'alerts.json')
        with open(cfg_path, 'w', encoding='utf-8') as f:
            json.dump({
                'feishu_webhook': 'https://example.invalid/realtime-alerts',
                'feishu_secret': 'realtime-secret',
                'digest_enabled': True,
                'digest_feishu_webhook': '',
                'digest_fallback_to_alerts': False,
            }, f)
        res = run_daily_digest(
            self.data_root, day_str='2026-12-13',
            alerts_cfg_path=cfg_path,
            cloud_cfg_path=os.path.join(self.etc_dir, 'missing-cloud.json'),
        )
        self.assertTrue(res['ok'])
        self.assertEqual(res['send_result']['status'], 'digest_channel_unconfigured')


class PortalAlertPolicyAndSnapshotsTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.data_root = os.path.join(self.td.name, 'data')
        self.run_dir = os.path.join(self.td.name, 'run')
        self.etc_dir = os.path.join(self.td.name, 'etc')
        os.makedirs(os.path.join(self.data_root, 'snapshots'), exist_ok=True)
        os.makedirs(self.run_dir, exist_ok=True)
        os.makedirs(self.etc_dir, exist_ok=True)
        with open(os.path.join(self.etc_dir, 'alerts.json'), 'w', encoding='utf-8') as f:
            json.dump({
                'feishu_webhook': 'https://example.invalid/secret-hook',
                'feishu_secret': 'top-secret-sign',
                'cry_push_enabled': True,
                'cry_cooldown_s': 300.0,
                'cry_max_per_hour': 6,
                'digest_enabled': True,
                'digest_feishu_webhook': '',
                'digest_fallback_to_alerts': False,
            }, f)

        # Create one periodic snapshot for today (UTC+8)
        now_cst = datetime.now(timezone(timedelta(hours=8)))
        self.day = now_cst.strftime('%Y-%m-%d')
        snap_ts = int(now_cst.timestamp())
        self.snap_name = f'{snap_ts}-STILL.jpg'
        with open(os.path.join(self.data_root, 'snapshots', self.snap_name), 'wb') as f:
            f.write(b'\xff\xd8\xff\xe0dummy-jpeg-bytes\xff\xd9')
        db = intervals.connect(os.path.join(self.data_root, 'babycare.sqlite'))
        intervals.add_snapshot(db, float(snap_ts), 'STILL', f'snapshots/{self.snap_name}')
        db.commit()
        db.close()

        self.app = PortalApp(self.data_root, run_dir=self.run_dir, etc_dir=self.etc_dir,
                             go2rtc_url='', live_rtsp='')
        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(self.app))
        self.port = self.srv.server_address[1]
        self.th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.app.live_hub.close()
        self.td.cleanup()

    def test_alert_policy_roundtrip_hides_and_preserves_secrets(self):
        with urllib.request.urlopen(f'http://127.0.0.1:{self.port}/api/alerts/policy') as r:
            raw = r.read().decode('utf-8')
            self.assertNotIn('secret-hook', raw)
            self.assertNotIn('top-secret-sign', raw)
            pol = json.loads(raw)
        self.assertTrue(pol['alerts_webhook_configured'])
        self.assertFalse(pol['digest_webhook_configured'])
        self.assertEqual(pol['cry_cooldown_s'], 300.0)

        req = urllib.request.Request(
            f'http://127.0.0.1:{self.port}/api/alerts/policy',
            data=json.dumps({'cry_push_enabled': False, 'cry_cooldown_s': 600}).encode('utf-8'),
            method='POST',
            headers={'Content-Type': 'application/json'},
        )
        with urllib.request.urlopen(req) as r:
            updated = json.loads(r.read().decode('utf-8'))
        self.assertTrue(updated['ok'])
        self.assertFalse(updated['cry_push_enabled'])
        self.assertEqual(updated['cry_cooldown_s'], 600.0)

        # Existing webhooks/secrets must remain untouched on disk
        with open(os.path.join(self.etc_dir, 'alerts.json'), encoding='utf-8') as f:
            saved = json.load(f)
        self.assertEqual(saved['feishu_webhook'], 'https://example.invalid/secret-hook')
        self.assertEqual(saved['feishu_secret'], 'top-secret-sign')

    def test_timeline_returns_periodic_static_snapshots(self):
        with urllib.request.urlopen(f'http://127.0.0.1:{self.port}/api/timeline?day={self.day}') as r:
            tl = json.loads(r.read().decode('utf-8'))
        snaps = tl.get('snapshots') or []
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]['file'], self.snap_name)
        self.assertEqual(snaps[0]['state'], 'STILL')
        with urllib.request.urlopen(f'http://127.0.0.1:{self.port}' + snaps[0]['url']) as r:
            self.assertEqual(r.status, 200)
            self.assertTrue(r.read().startswith(b'\xff\xd8'))


if __name__ == '__main__':
    unittest.main()
