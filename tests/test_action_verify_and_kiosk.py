"""Unit tests for 3-layer Action Recognition Verification & 480x320 SPI Kiosk UI."""
from http.server import ThreadingHTTPServer
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.request

from babycare import action_verify
from babycare.cloud_ai.client import CloudAIClient
from babycare.gate import intervals
from babycare.portal_v2 import PortalApp, make_handler, today_str


class FakeResp:
    def __init__(self, obj):
        self.raw = json.dumps(obj).encode('utf-8')
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def read(self):
        return self.raw


class ActionVerifyAndKioskTests(unittest.TestCase):
    def test_candidate_detection_vlm_and_parent_confirm_syncs_care_log_and_pins(self):
        with tempfile.TemporaryDirectory() as d:
            clips_dir = os.path.join(d, 'clips')
            os.makedirs(clips_dir, exist_ok=True)
            db = intervals.connect(os.path.join(d, 'babycare.sqlite'))
            action_verify.ensure_schema(db)
            now = time.time()
            day = today_str(now)
            # Seed a 2.5h-ago feed + a 4-minute caregiver visit -> should propose feed_bottle candidate!
            intervals.add_care_log(db, 'feed_bottle', now - 9000, amount_ml=80, reviewer='妈妈')
            db.execute(
                'INSERT INTO caregiver_interactions(person_id, person_name, role, kind, start_ts, end_ts, duration_s) '
                'VALUES (1, "妈妈", "mom", "bedside", ?, ?, 240.0)',
                (now - 300, now - 60),
            )
            db.commit()

            cands = action_verify.list_action_candidates(db, clips_dir=clips_dir, day_str=day)
            self.assertEqual(cands['pending_count'], 1)
            cid = cands['candidates'][0]['cand_id']
            self.assertEqual(cands['candidates'][0]['suggested_action'], 'feed_bottle')

            # Layer 2: VLM verification with mock DeepSeek JSON response
            fake_cli = CloudAIClient(
                {'enabled': True, 'api_key': 'sk-test', 'blur_adult_faces': False},
                opener=lambda req, timeout=10: FakeResp({
                    'choices': [{'message': {'content': '{"action":"feed_bottle","confidence":0.91,"evidence":"照护者手持奶瓶怀抱喂奶"}'}}],
                    'usage': {'prompt_tokens': 200, 'completion_tokens': 40},
                }),
            )
            vres = action_verify.verify_candidate_vlm(
                db, fake_cli, cid, b'\xff\xd8\xff\xe0FAKEJPG', context_text='test', day_str=day, start_ts=now - 300
            )
            self.assertTrue(vres['ok'])
            self.assertEqual(vres['action'], 'feed_bottle')
            self.assertAlmostEqual(vres['confidence'], 0.91)

            # Layer 3: Parent confirms -> writes care_log + pins clip!
            cres = action_verify.confirm_action_candidate(
                db, cid, 'feed_bottle', day_str=day, start_ts=now - 300, amount_ml=90,
                clip_file='act-1.mp4', reviewer='爸爸', log_dir=os.path.join(d, 'logs')
            )
            self.assertTrue(cres['ok'])
            self.assertIsNotNone(cres['care_log_id'])
            self.assertTrue(cres['pinned'])

            # After confirmation, pending_count drops to 0 and verified_count is 1
            cands2 = action_verify.list_action_candidates(db, clips_dir=clips_dir, day_str=day)
            self.assertEqual(cands2['pending_count'], 0)
            self.assertEqual(cands2['verified_count'], 1)
            db.close()

    def test_kiosk_route_and_action_api_on_portal(self):
        with tempfile.TemporaryDirectory() as d:
            app = PortalApp(os.path.join(d, 'data'), run_dir=os.path.join(d, 'run'),
                            etc_dir=os.path.join(d, 'etc'), go2rtc_url='')
            srv = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(app))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/kiosk', timeout=5) as r:
                    self.assertEqual(r.status, 200)
                    body = r.read().decode('utf-8')
                    self.assertIn('Babycare 3.5寸触控看板', body)
                    self.assertIn('守护动态', body)
                    self.assertIn('系统日志', body)
                    self.assertIn('距上次喂奶', body)
                    self.assertIn('距上次换片', body)
                    self.assertIn('/api/action_candidates/confirm', body)
                    self.assertIn('/api/dev/logs', body)
                    self.assertNotIn('<video', body)
                    self.assertNotIn('/api/stream/', body)
                # Verify /api/status exposes 24h cross-midnight last_care summary
                db = intervals.connect(os.path.join(d, 'data', 'babycare.sqlite'))
                intervals.add_care_log(db, 'feed_bottle', time.time() - 7200, amount_ml=90, reviewer='妈妈')
                intervals.add_care_log(db, 'diaper_wet', time.time() - 3600, reviewer='爸爸')
                db.close()
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/status', timeout=5) as r:
                    st = json.loads(r.read())
                    self.assertIn('last_care', st)
                    self.assertEqual(st['last_care']['feed_kind'], 'feed_bottle')
                    self.assertEqual(st['last_care']['feed_ml'], 90)
                    self.assertEqual(st['last_care']['diaper_kind'], 'diaper_wet')
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/action_candidates', timeout=5) as r:
                    j = json.loads(r.read())
                    self.assertIn('candidates', j)
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/overlay', timeout=5) as r:
                    ov = json.loads(r.read())
                    self.assertIn('gate_state', ov)
                # Test shared MJPEG live stream yields valid multipart JPEG frame(s)
                app.live_hub._publish(b'\xff\xd8\xff\xe0' + (b'M' * 120) + b'\xff\xd9')
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/stream/live?fps=5', timeout=5) as r:
                    self.assertIn('multipart/x-mixed-replace', r.headers.get('Content-Type', ''))
                    chunk = r.read(128)
                    self.assertIn(b'--babycareframe', chunk)
                    self.assertIn(b'\xff\xd8', chunk)
            finally:
                app.live_hub.close()
                srv.shutdown()
                srv.server_close()


if __name__ == '__main__':
    unittest.main()
