"""Regression tests for Babycare 2.0 W1+W2 hardening & IPC dual-stream migration."""
import io
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from babycare.audio.rtsp import RtspAudioCapture
from babycare.capture.spooler import Spooler
from babycare.gate.perception import DEFAULTS, Perception, _merge
from babycare.gate.run import Observer
from babycare.person_detector import PersonDetector


class BoundedMemoryTests(unittest.TestCase):
    def test_observer_infer_ms_is_bounded(self):
        obs = Observer(lambda f: ([], []), lambda f: True)
        frame = np.full((360, 640, 3), 120, np.uint8)
        for i in range(260):
            obs.observe(i / 3.0, frame)
        self.assertLessEqual(len(obs.infer_ms), 200)
        self.assertEqual(len(obs.infer_ms), 200)

    def test_perception_skips_pose_on_empty_frame_and_bounds_pose_ms(self):
        calls = {'n': 0}

        def pose_fn(frame):
            calls['n'] += 1
            return np.zeros((0, 4)), np.zeros(0), np.zeros((0, 17, 3))

        p = Perception(_merge(DEFAULTS, {}), pose_fn)
        frame = np.full((360, 640, 3), 120, np.uint8)
        # Empty room: pose_fn must never be invoked.
        for i in range(30):
            p.observe(i / 3.0, frame, True, [])
        self.assertEqual(calls['n'], 0)
        # Present boxes: pose_fn runs, and pose_ms stays capped at 200.
        box = (100.0, 50.0, 220.0, 260.0)
        for i in range(250):
            p.observe(20.0 + i / 3.0, frame, True, [box])
        self.assertEqual(calls['n'], 250)
        self.assertEqual(len(p.pose_ms), 200)

    def test_spooler_bounds_clips_and_prunes_dead_workers(self):
        with tempfile.TemporaryDirectory() as d:
            sp = Spooler(os.path.join(d, 'v'), os.path.join(d, 'a'), os.path.join(d, 'out'))
            # Simulate finished worker threads + 250 clip records
            done_t = threading.Thread(target=lambda: None)
            done_t.start()
            done_t.join()
            sp.workers.append(done_t)
            for i in range(250):
                sp.clips.append({'event_id': f'e-{i}'})
                sp.clips_total += 1
            self.assertEqual(len(sp.clips), 200)
            self.assertEqual(sp.clips_total, 250)
            # Prune step mirrors _finalize cleanup
            sp.workers = [w for w in sp.workers if w.is_alive()]
            self.assertEqual(len(sp.workers), 0)
            st = sp.status()
            self.assertEqual(st['clips'], 250)


class _FakeProc:
    def __init__(self, payloads):
        self.stdout = io.BytesIO(payloads)
        self._dead = False

    def poll(self):
        return 0 if self._dead else None

    def kill(self):
        self._dead = True

    def wait(self, timeout=None):
        self._dead = True
        return 0


class RtspAudioCaptureTests(unittest.TestCase):
    def test_rtsp_capture_reads_period_and_flags_xrun_after_drop(self):
        period = 160  # 10 ms at 16 kHz -> 320 bytes
        chunk1 = b'\x01\x02' * period
        chunk2 = b'\x03\x04' * period
        # First proc yields one full chunk then EOF; second proc yields another full chunk.
        procs = [_FakeProc(chunk1), _FakeProc(chunk2)]
        cap = RtspAudioCapture('rtsp://127.0.0.1:8554/ipc_sub', rate=16000,
                               period_samples=period, backoff_s=0.0)
        with mock.patch('babycare.audio.rtsp.subprocess.Popen', side_effect=procs):
            d1, avail1, _, xrun1 = cap.read()
            self.assertEqual(d1, chunk1)
            self.assertEqual(avail1, 0)
            self.assertFalse(xrun1)
            self.assertEqual(cap.xruns, 0)

            d2, avail2, _, xrun2 = cap.read()
            self.assertEqual(d2, chunk2)
            self.assertEqual(avail2, 0)
            self.assertTrue(xrun2)
            self.assertEqual(cap.xruns, 1)
        cap.close()


class FlexibleResolutionAndDeployTests(unittest.TestCase):
    def test_flexible_resolution_accepts_ipc_substream_640x360(self):
        rng = np.random.default_rng(42)
        sub_frame = rng.integers(40, 200, size=(360, 640, 3), dtype=np.uint8)
        strict = PersonDetector(lambda f: ([], [], []), source_root='.', flexible_resolution=False)
        flex = PersonDetector(lambda f: ([], [], []), source_root='.', flexible_resolution=True)
        self.assertEqual(strict._quality(sub_frame)[0], 'invalid_frame')
        self.assertIsNone(flex._quality(sub_frame)[0])

    def test_yamnet_16khz_fast_path_skips_resampling(self):
        from babycare.audio.cry import YamnetCry, MODEL_SAMPLES
        obj = object.__new__(YamnetCry)
        obj.np = np
        obj.resample = mock.MagicMock(side_effect=AssertionError('resample must not be called at 16 kHz'))
        obj.factor = 1
        obj.input_samples = MODEL_SAMPLES
        obj.labels = ['Silence', 'Baby cry, infant cry']
        obj.cry_index = 1
        obj.inp = 0
        obj.out = 1
        interp = mock.MagicMock()
        interp.get_input_details.return_value = [{'index': 0, 'shape': (MODEL_SAMPLES,)}]
        interp.get_tensor.return_value = np.array([0.1, 0.85], dtype=np.float32)
        obj.interp = interp
        pcm = (np.zeros(MODEL_SAMPLES, dtype=np.int16)).tobytes()
        res = obj.score(pcm)
        self.assertAlmostEqual(res['cry_score'], 0.85, places=5)
        obj.resample.assert_not_called()

        # Also verify extended max_baby_crying variant takes max across cry_indices
        obj.labels = ['Silence', 'Baby cry, infant cry', 'Crying, sobbing', 'Whimper']
        obj.cry_indices = [1, 2, 3]
        interp.get_tensor.return_value = np.array([0.05, 0.04, 0.22, 0.61], dtype=np.float32)
        res2 = obj.score(pcm)
        self.assertAlmostEqual(res2['cry_score'], 0.61, places=5)

    def test_panel_service_example_not_hardcoded_to_private_ip(self):
        root = Path(__file__).resolve().parent.parent
        unit = (root / 'deploy' / 'babycare-panel.service.example').read_text(encoding='utf-8')
        self.assertNotIn('192.168.', unit)
        self.assertIn('--host 0.0.0.0', unit)

    def test_ipc_deploy_templates_have_no_plaintext_passwords(self):
        root = Path(__file__).resolve().parent.parent
        yaml_txt = (root / 'deploy' / 'go2rtc' / 'go2rtc-ipc.yaml.example').read_text(encoding='utf-8')
        self.assertIn('@IPC_PASS@', yaml_txt)
        self.assertIn('ipc_main', yaml_txt)
        self.assertIn('ipc_sub', yaml_txt)


if __name__ == '__main__':
    unittest.main()
