"""Unit tests for Babycare 2.1 architecture upgrades:
- L0 adaptive audio energy gate before YAMNet (skips quiet CPU inference)
- Multi-board inference backend registry (RDK X5 BPU / ONNX / custom)
- Portable scene profiles (home <-> maternity center), MAC discovery & shift detection
- Family caregiver roles (dad/mom/grandma/nanny) & sticky interaction tracking (BUG-06)
- HEVC hvc1 mux compatibility
"""
import os
import tempfile
import unittest

import numpy as np

from babycare.audio.vad_gate import AudioEnergyGate
from babycare.backends import (
    PersonDetectorBackend,
    create_person_backend,
    register_person_backend,
)
from babycare.capture.spooler import mux_command
from babycare.gate import intervals
from babycare.gate.interactions import CaregiverInteractionTracker
from babycare.plugins.faceid.db import FaceDB, ROLE_LABEL, ROLES
from babycare.profiles import CameraShiftDetector, SceneProfileStore, discover_ip_by_mac


def _tone_pcm(freq_hz, amp, n=15600, rate=16000):
    t = np.arange(n, dtype=np.float32) / float(rate)
    sig = (amp * np.sin(2.0 * np.pi * freq_hz * t) * 32767.0).clip(-32768, 32767).astype(np.int16)
    return sig.tobytes()


class AudioEnergyGateTests(unittest.TestCase):
    def test_skips_quiet_and_wakes_on_cry_band_with_hangover(self):
        gate = AudioEnergyGate({'min_db': -48.0, 'margin_db': 6.0, 'hangover_s': 5.0}, rate=16000)
        quiet = _tone_pcm(1000.0, 0.0005)   # ~ -69 dBFS
        cry_like = _tone_pcm(700.0, 0.08)   # ~ -25 dBFS, 100% in 300-3500 Hz band
        rumble = _tone_pcm(60.0, 0.08)      # loud 60 Hz hum outside cry band

        # Quiet room skips YAMNet
        for i in range(5):
            self.assertFalse(gate.should_classify(quiet, now=float(i)))
        self.assertEqual(gate.stats['skipped_quiet'], 5)

        # Low-frequency AC/rumble alone stays filtered out by band ratio
        self.assertFalse(gate.should_classify(rumble, now=6.0))

        # Infant cry band wakes YAMNet and holds during hangover
        self.assertTrue(gate.should_classify(cry_like, now=10.0))
        self.assertTrue(gate.should_classify(quiet, now=13.0))   # inside 5s hangover
        self.assertFalse(gate.should_classify(quiet, now=16.0))  # hangover expired

        # Force awake (active cry event) overrides quiet skip
        self.assertTrue(gate.should_classify(quiet, now=17.0, force_awake=True))


class MultiBoardBackendTests(unittest.TestCase):
    def test_custom_competition_board_backend_registration(self):
        class DummyNpuBackend(PersonDetectorBackend):
            name = 'dummy_npu'

            def __init__(self, settings, person_score=0.25):
                self.thr = person_score

            def predict(self, frame_bgr):
                return [[10.0, 20.0, 100.0, 200.0]], [0.92]

            def is_healthy(self, frame_bgr):
                return True

        register_person_backend('dummy_npu', DummyNpuBackend)
        be = create_person_backend({'backend': 'dummy_npu'}, person_score=0.3)
        boxes, scores = be.predict(np.zeros((360, 640, 3), dtype=np.uint8))
        self.assertEqual(len(boxes), 1)
        self.assertAlmostEqual(scores[0], 0.92)
        self.assertTrue(be.is_healthy(None))


class PortableSceneProfileTests(unittest.TestCase):
    def test_profile_switching_and_mac_discovery(self):
        with tempfile.TemporaryDirectory() as d:
            store = SceneProfileStore(d)
            store.save('home_bedroom', {'label': '家·主卧婴儿床', 'ipc_mac': 'AA-BB-CC-11-22-33', 'sleep_roi': [0.1, 0.2, 0.8, 0.9]})
            store.save('maternity_center', {'label': '月子中心', 'ipc_mac': 'AA:BB:CC:11:22:33', 'sleep_roi': [0.2, 0.1, 0.7, 0.8]})
            self.assertEqual(store.list_profiles(), ['home_bedroom', 'maternity_center'])
            store.activate('maternity_center')
            self.assertEqual(store.active_name(), 'maternity_center')
            self.assertEqual(store.get('home_bedroom')['ipc_mac'], 'aa:bb:cc:11:22:33')

        arp = (
            'IP address       HW type     Flags       HW address            Mask     Device\n'
            '192.168.8.105    0x1         0x2         aa:bb:cc:11:22:33     *        wlan0\n'
        )
        self.assertEqual(discover_ip_by_mac('AA-BB-CC-11-22-33', arp_text=arp), '192.168.8.105')

    def test_camera_shift_detector_ignores_brightness_but_flags_reposition(self):
        rng = np.random.default_rng(7)
        base = np.zeros((180, 320, 3), dtype=np.uint8)
        base[20:80, 30:140] = 200
        base[110:160, 180:290] = 140
        det = CameraShiftDetector(corr_threshold=0.72, required_hits=3)
        det.set_reference(base)

        # Dimmed night frame (same geometry, lower brightness) -> NOT shifted
        dim = (base * 0.5 + 15).astype(np.uint8)
        shifted, corr = det.check(dim)
        self.assertFalse(shifted)
        self.assertGreater(corr, 0.95)

        # Completely moved camera (inverted / different geometry) -> shifted after 3 hits
        moved = rng.integers(0, 255, size=base.shape, dtype=np.uint8)
        for _ in range(3):
            shifted, _ = det.check(moved)
        self.assertTrue(shifted)


class FamilyCaregiverInteractionTests(unittest.TestCase):
    def test_extended_family_roles_and_cry_response_tracking(self):
        for r in ('dad', 'mom', 'grandma_maternal', 'nanny'):
            self.assertIn(r, ROLES)
            self.assertIn(r, ROLE_LABEL)

        with tempfile.TemporaryDirectory() as d:
            fdb = FaceDB(os.path.join(d, 'faces', 'faces.db'))
            mom_id = fdb.add_person('妈妈', 'mom', consent=True)
            grandma_id = fdb.add_person('外婆', 'grandma_maternal', consent=True)
            self.assertEqual(fdb.person_name(mom_id), '妈妈')
            self.assertEqual(fdb.person_name(grandma_id), '外婆')
            fdb.c.close()

            db = intervals.connect(os.path.join(d, 'babycare.sqlite'))
            tr = CaregiverInteractionTracker(leave_grace_s=10.0)
            tr.on_cry_start(1000.0)
            acts = tr.on_face_events(1012.5, [{
                'ts': 1012.5, 'kind': 'known_adult', 'person_id': grandma_id,
                'person_name': '外婆', 'role': 'grandma_maternal', 'sim': 0.84,
            }])
            intervals.interaction_apply(db, acts)
            self.assertTrue(tr.has_known_adult())
            # Stays sticky while room is STILL/ACTIVE even with no more face events
            self.assertEqual(tr.tick(1060.0, 'STILL'), [])
            # Brief EMPTY (<10s grace) keeps session alive
            self.assertEqual(tr.tick(1065.0, 'EMPTY'), [])
            # Closes cleanly once EMPTY exceeds leave_grace_s
            end_acts = tr.tick(1071.0, 'EMPTY')
            intervals.interaction_apply(db, end_acts)

            rows = db.execute(
                'SELECT person_name, role, kind, cry_response_latency_s, duration_s '
                'FROM caregiver_interactions').fetchall()
            db.close()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], '外婆')
            self.assertEqual(rows[0][1], 'grandma_maternal')
            self.assertEqual(rows[0][2], 'cry_response')
            self.assertAlmostEqual(rows[0][3], 12.5, places=2)
            self.assertGreater(rows[0][4], 55.0)

    def test_adult_session_closes_when_adult_leaves_sleeping_baby_in_crib(self):
        tr = CaregiverInteractionTracker(leave_grace_s=10.0, roi_solo_unseen_s=30.0)
        tr.on_face_events(1000.0, [{
            'ts': 1000.0, 'kind': 'known_adult', 'person_id': 1,
            'person_name': '爸爸', 'role': 'dad', 'sim': 0.85,
        }])
        # Adult + baby in frame (persons=2) -> stays active
        self.assertEqual(tr.tick(1020.0, 'STILL', persons=2), [])
        # Adult walks away while baby sleeps in crib (STILL, persons drops 2 -> 1)
        self.assertEqual(tr.tick(1026.0, 'STILL', persons=1), [])
        # After leave_grace_s=10s -> adult session closes even though gate_state is STILL!
        ends = tr.tick(1032.0, 'STILL', persons=1)
        self.assertEqual(len(ends), 1)
        self.assertEqual(ends[0][0], 'interaction_end')
        self.assertEqual(ends[0][2], 'dad')
        self.assertFalse(tr.has_known_adult())


class HevcMuxCompatibilityTests(unittest.TestCase):
    def test_hvc1_tag_added_only_when_requested(self):
        c_h264 = mux_command(['a.ts'], 'a.wav', 'out.mp4')
        c_hevc = mux_command(['a.ts'], 'a.wav', 'out.mp4', video_tag='hvc1')
        self.assertNotIn('-tag:v', c_h264)
        self.assertIn('-tag:v', c_hevc)
        self.assertIn('hvc1', c_hevc)


if __name__ == '__main__':
    unittest.main()
