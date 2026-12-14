"""End-to-end HTTP & API unit tests for Babycare 2.0 Parent Hub (portal_v2 :8088)."""
from http.server import ThreadingHTTPServer
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from babycare.portal_v2 import PortalApp, is_lan, make_handler, today_str


class PortalV2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, 'gate-clips')
        self.run_dir = os.path.join(self.tmp.name, 'run')
        self.etc_dir = os.path.join(self.tmp.name, 'etc')
        os.makedirs(self.run_dir, exist_ok=True)
        os.makedirs(self.etc_dir, exist_ok=True)
        now = time.time()
        with open(os.path.join(self.run_dir, 'audio-status.json'), 'w') as f:
            json.dump({'updated': now, 'rate': 16000, 'xruns': 0}, f)
        with open(os.path.join(self.run_dir, 'sleep-status.json'), 'w') as f:
            json.dump({'ts': now, 'state': 'ASLEEP', 'gate_state': 'STILL'}, f)
        with open(os.path.join(self.run_dir, 'cry-status.json'), 'w') as f:
            json.dump({'ts': now, 'open': False, 'skipped_quiet': 42, 'noise_floor_db': -68.2}, f)

        self.app = PortalApp(self.root, run_dir=self.run_dir, etc_dir=self.etc_dir, go2rtc_url='')
        # Seed one sample MP4 clip + metadata + snapshot
        clip_bytes = b'0123456789ABCDEF' * 10
        with open(os.path.join(self.root, 'clips', 'act-1.mp4'), 'wb') as f:
            f.write(clip_bytes)
        with open(os.path.join(self.root, 'clips', 'act-1.json'), 'w') as f:
            json.dump({'event_id': 'act-1', 'file': 'act-1.mp4',
                       'actual': [now - 30, now - 10], 'duration_s': 20.0}, f)
        with open(os.path.join(self.root, 'snapshots', 'latest.jpg'), 'wb') as f:
            f.write(b'\xff\xd8\xff\xe0FAKEJPEG')

        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(self.app))
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def _req(self, path, method='GET', body=None, headers=None):
        data = json.dumps(body).encode('utf-8') if body is not None else None
        hdrs = dict(headers or {})
        if data is not None:
            hdrs['Content-Type'] = 'application/json'
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_lan_filter(self):
        self.assertTrue(is_lan('127.0.0.1'))
        self.assertTrue(is_lan('192.168.1.100'))
        self.assertTrue(is_lan('10.0.0.5'))
        self.assertFalse(is_lan('8.8.8.8'))
        self.assertFalse(is_lan('114.55.104.117'))

    def test_home_status_care_logs_dedup_summary_trend_feedback_and_range_media(self):
        # 1. HTML homepage
        code, _, raw = self._req('/')
        self.assertEqual(code, 200)
        self.assertIn('Babycare 2.0', raw.decode('utf-8'))

        # 2. Live status + snapshot fallback
        code, _, raw = self._req('/api/status')
        self.assertEqual(code, 200)
        st = json.loads(raw)
        self.assertTrue(st['health']['audio_online'])
        self.assertTrue(st['health']['gate_online'])
        self.assertEqual(st['cry']['skipped_quiet'], 42)

        code, _, jpg = self._req('/api/snapshot/live')
        self.assertEqual(code, 200)
        self.assertTrue(jpg.startswith(b'\xff\xd8'))

        # 3. 3-second care logs + 60s duplicate tap protection + undo
        code, _, raw = self._req('/api/care_log', 'POST', {'kind': 'feed_bottle', 'amount_ml': 90, 'note': '很香'})
        self.assertEqual(code, 200)
        lid = json.loads(raw)['log_id']
        code2, _, raw2 = self._req('/api/care_log', 'POST', {'kind': 'feed_bottle', 'amount_ml': 90})
        self.assertEqual(code2, 409)
        self.assertTrue(json.loads(raw2)['duplicate'])
        code3, _, _ = self._req('/api/care_log', 'POST', {'kind': 'diaper_wet'})
        self.assertEqual(code3, 200)

        # 4. Summary & strict 100.0% closure + 7-day trend
        day = today_str()
        code, _, raw = self._req(f'/api/summary?day={day}')
        self.assertEqual(code, 200)
        s = json.loads(raw)
        self.assertEqual(s['care']['feed_count'], 1)
        self.assertAlmostEqual(s['care']['feed_ml_total'], 90.0)
        self.assertEqual(s['care']['diaper_wet_count'], 1)
        tb = s['time_budget']
        self.assertAlmostEqual(
            tb['sleep_pct'] + tb['awake_pct'] + tb['away_pct'] + tb['unknown_pct'] + tb['offline_pct'],
            100.0, places=1)

        code, _, raw = self._req(f'/api/trend?days=7&end={day}')
        self.assertEqual(code, 200)
        self.assertEqual(len(json.loads(raw)['days']), 7)

        # 5. Feedback + cry reason + auto-pin clip & timeline verification
        code, _, raw = self._req('/api/feedback', 'POST', {
            'event_id': 'act-1', 'kind': 'cry', 'verdict': 'correct',
            'cry_reason': '饿了', 'clip_file': 'act-1.mp4',
        })
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(raw)['pinned'])

        code, _, raw = self._req(f'/api/timeline?day={day}')
        self.assertEqual(code, 200)
        tl = json.loads(raw)
        self.assertEqual(len(tl['clips']), 1)
        self.assertTrue(tl['clips'][0]['pinned'])
        self.assertEqual(tl['clips'][0]['verdict'], 'correct')
        self.assertGreaterEqual(len(tl['event_logs']), 3)

        # 6. Range 206 streaming for MP4 clips + traversal rejection
        code, hdrs, part = self._req('/media/act-1.mp4', headers={'Range': 'bytes=0-15'})
        self.assertEqual(code, 206)
        self.assertEqual(part, b'0123456789ABCDEF')
        code_bad, _, _ = self._req('/media/..%2Fbabycare.sqlite')
        self.assertEqual(code_bad, 400)

        # 7. Export growth reports (UTF-8 BOM CSV + Markdown)
        code_csv, hdrs_csv, raw_csv = self._req(f'/api/export?format=csv&days=7&end={day}')
        self.assertEqual(code_csv, 200)
        self.assertTrue(raw_csv.startswith(b'\xef\xbb\xbf'))
        self.assertIn('日期,睡眠次数', raw_csv.decode('utf-8-sig'))
        code_md, _, raw_md = self._req(f'/api/export?format=md&days=7&end={day}')
        self.assertEqual(code_md, 200)
        self.assertIn('# Babycare 成长与照护随访报表', raw_md.decode('utf-8'))

        # 7b. Hardware telemetry & developer log center endpoints
        code_sys, _, raw_sys = self._req('/api/system')
        self.assertEqual(code_sys, 200)
        self.assertIn('disks', json.loads(raw_sys))
        code_dev, _, raw_dev = self._req('/api/dev/logs?unit=all&lines=20')
        self.assertEqual(code_dev, 200)
        self.assertTrue(json.loads(raw_dev)['ok'])

        # 8. Undo care log works cleanly
        code_del, _, raw_del = self._req(f'/api/care_log/{lid}', 'DELETE')
        self.assertEqual(code_del, 200)
        self.assertEqual(json.loads(raw_del)['deleted'], 1)

    def test_history_days_filters_invalid_year_and_historical_vlm_uses_snapshot(self):
        from babycare.analytics import StructuredEventLogger
        from babycare.gate import intervals
        day = today_str()
        now = time.time()
        # Seed a real snapshot 300s ago + a ghost 2000-01-01 event + 250 noisy sound logs
        snap_path = os.path.join(self.root, 'snapshots', 'hist-snap.jpg')
        with open(snap_path, 'wb') as f:
            f.write(b'\xff\xd8\xff\xe0HISTSNAP')
        db = intervals.connect(os.path.join(self.root, 'babycare.sqlite'))
        intervals.add_snapshot(db, now - 300.0, 'STILL', 'snapshots/hist-snap.jpg')
        evlog = StructuredEventLogger(db, log_dir=os.path.join(self.root, 'logs'))
        evlog.emit('system', 'pre_ntp_boot', 946684800.0, source='system')  # 2000-01-01 ghost
        for i in range(230):
            evlog.emit('sound', 'adult_speech', now - 200 + i * 0.5, source='auto_audio', payload={'zh': '人声'})
        db.close()

        # 1. /api/history/days returns valid days & filters out 2000-01-01
        code, _, raw = self._req('/api/history/days')
        self.assertEqual(code, 200)
        hd = json.loads(raw)
        day_list = [d['day'] for d in hd['days']]
        self.assertIn(day, day_list)
        self.assertNotIn('2000-01-01', day_list)

        # 2. Timeline clips are NEVER truncated by 230 sound logs
        code, _, raw = self._req(f'/api/timeline?day={day}')
        self.assertEqual(code, 200)
        tl = json.loads(raw)
        self.assertEqual(len(tl['clips']), 1)
        self.assertTrue(any(it.get('type') == 'clip' for it in tl['items']))

        # 3. Historical candidate VLM frame picks saved snapshot instead of live frame!
        jpg, src = self.app._get_candidate_frame('cg-1', start_ts=now - 300.0)
        self.assertEqual(jpg, b'\xff\xd8\xff\xe0HISTSNAP')
        self.assertEqual(src, 'snapshot:hist-snap.jpg')
        # Very old candidate with no clip/snapshot does NOT silently substitute live frame
        jpg_old, src_old = self.app._get_candidate_frame('cg-old', start_ts=now - 7200.0)
        self.assertIsNone(jpg_old)
        self.assertEqual(src_old, 'no_historical_frame')


if __name__ == '__main__':
    unittest.main()
