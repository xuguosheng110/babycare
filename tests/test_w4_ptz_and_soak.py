"""Unit tests for W4 anti-drift PTZ guard, camera shift alerts, and 72h soak audit."""
import json
import os
import tempfile
import unittest

from babycare.alerts import AlertEngine
from babycare.gate import intervals
from babycare.ptz_guard import (
    OnvifPtzClient,
    PtzAutoRecenter,
    build_wsse_envelope,
    parse_ipc_creds_from_go2rtc,
)
from babycare.soak_audit import run_soak_audit


class _FakeResp:
    def __init__(self, xml_text, status=200):
        self.status = status
        self._data = xml_text.encode('utf-8')

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class PtzGuardTests(unittest.TestCase):
    def test_wsse_digest_and_onvif_preset_roundtrip(self):
        env = build_wsse_envelope('admin', 'pass123', '<GetPresets/>',
                                  nonce=b'0123456789abcdef', created='2026-12-13T00:00:00Z')
        self.assertIn('PasswordDigest', env)
        self.assertIn('<wsse:Username>admin</wsse:Username>', env)
        self.assertNotIn('pass123', env)

        sent = []

        def fake_open(req, timeout=5):
            body = req.data.decode('utf-8')
            sent.append(body)
            if 'GetPresets' in body:
                return _FakeResp('<tptz:Preset token="1"><tt:Name>babycare_crib</tt:Name></tptz:Preset>')
            if 'SetPreset' in body:
                return _FakeResp('<tptz:PresetToken>1</tptz:PresetToken>')
            return _FakeResp('<tptz:GotoPresetResponse/>')

        cli = OnvifPtzClient('192.0.2.50', 'admin', 'pass123', opener=fake_open)
        self.assertEqual(cli.get_presets(), [('1', 'babycare_crib')])
        self.assertTrue(cli.set_preset('1', 'babycare_crib')['ok'])
        self.assertTrue(cli.goto_preset('1')['ok'])
        self.assertEqual(len(sent), 3)

    def test_auto_recenter_respects_cooldown_and_triggers_alert_on_persistent_shift(self):
        calls = []

        class FakeCli:
            def goto_preset(self, token='1'):
                calls.append(token)
                return {'ok': True, 'preset_token': token}

        rec = PtzAutoRecenter({'enabled': True, 'auto_recenter': True, 'recenter_cooldown_s': 60.0}, client=FakeCli())
        r1 = rec.maybe_recenter(True, now=1000.0)
        self.assertTrue(r1['attempted'] and r1['ok'])
        r2 = rec.maybe_recenter(True, now=1020.0)
        self.assertFalse(r2['attempted'])
        self.assertEqual(r2['reason'], 'cooldown')
        r3 = rec.maybe_recenter(True, now=1070.0)
        self.assertTrue(r3['attempted'])
        self.assertEqual(len(calls), 2)

        # Persistent camera shift triggers fault_camera_shifted alert in AlertEngine
        with tempfile.TemporaryDirectory() as d:
            run_dir = os.path.join(d, 'run')
            os.makedirs(run_dir)
            with open(os.path.join(run_dir, 'camera-shift.json'), 'w') as f:
                json.dump({'ts': 2030.0, 'shifted': True, 'shifted_since': 2000.0, 'corr': 0.31}, f)
            eng = AlertEngine(os.path.join(d, 'data'), run_dir=run_dir,
                              cfg={'min_free_gib': 0}, frame_probe=lambda: True)
            fired = eng.check_once(now=2030.0)
            self.assertEqual([x['kind'] for x in fired], ['fault_camera_shifted'])

    def test_parse_go2rtc_credentials(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'go2rtc.yaml')
            with open(p, 'w') as f:
                f.write('streams:\n  ipc_main: "rtsp://admin:my%40pass@192.0.2.50:554/stream1"\n')
            self.assertEqual(parse_ipc_creds_from_go2rtc(p), ('192.0.2.50', 'admin', 'my@pass'))


class SoakAuditTests(unittest.TestCase):
    def test_soak_audit_passes_when_coverage_disk_audio_and_alignment_healthy(self):
        with tempfile.TemporaryDirectory() as d:
            run_dir = os.path.join(d, 'run')
            os.makedirs(run_dir)
            now = 1_000_000.0
            db = intervals.connect(os.path.join(d, 'babycare.sqlite'))
            db.execute('INSERT INTO intervals(state, start_ts, end_ts, duration_s) VALUES (?,?,?,?)',
                       ('STILL', now - 72 * 3600, now, 72 * 3600))
            db.commit()
            db.close()
            with open(os.path.join(run_dir, 'audio-status.json'), 'w') as f:
                json.dump({'continuity': {'usable_window_ratio': 0.999}}, f)
            with open(os.path.join(run_dir, 'camera-shift.json'), 'w') as f:
                json.dump({'shifted': False, 'corr': 0.98}, f)

            rep = run_soak_audit(d, run_dir=run_dir, hours=72.0, min_free_gib=0.0, now=now, check_services=False)
            self.assertTrue(rep['passed'])
            self.assertEqual(rep['verdict'], 'PASS')

            # Simulate camera shift -> audit immediately turns FAIL
            with open(os.path.join(run_dir, 'camera-shift.json'), 'w') as f:
                json.dump({'shifted': True, 'corr': 0.2}, f)
            rep2 = run_soak_audit(d, run_dir=run_dir, hours=72.0, min_free_gib=0.0, now=now, check_services=False)
            self.assertFalse(rep2['passed'])
            self.assertEqual(rep2['verdict'], 'FAIL')


if __name__ == '__main__':
    unittest.main()
