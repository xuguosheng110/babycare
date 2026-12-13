import unittest
from babycare.audio_windows import AudioWindowGate
from experiments.parallel_input_probe import summarize_framehash


class AudioWindowTests(unittest.TestCase):
    def test_contiguous_frames_match_sample_windows(self):
        gate = AudioWindowGate()
        for pts in range(0, 32000, 320):
            gate.offer(pts, 320)
        self.assertEqual(gate.summary()['eligible_windows'], 3)
        self.assertEqual(gate.summary()['discontinuities'], 0)

    def test_gap_and_overlap_do_not_bridge_window(self):
        for delta in (-17, 17, 16000):
            gate = AudioWindowGate()
            gate.offer(0, 10000)
            result = gate.offer(10000 + delta, 10000)
            self.assertTrue(result['discontinuity'])
            self.assertEqual(result['eligible_windows'], 0)
            self.assertEqual(gate.summary()['discarded_pending_samples'], 10000)
            self.assertEqual(gate.offer(20000 + delta, 5600)['eligible_windows'], 1)

    def test_tolerance_boundary_and_negative_priming(self):
        gate = AudioWindowGate()
        gate.offer(-100, 10000)
        self.assertEqual(gate.offer(9916, 5600)['eligible_windows'], 1)
        self.assertEqual(gate.summary()['discontinuities'], 0)

    def test_rewind_resets_pending(self):
        gate = AudioWindowGate()
        gate.offer(0, 10000)
        with self.assertRaises(ValueError):
            gate.offer(0, 5600)
        self.assertEqual(gate.offer(20000, 5600)['eligible_windows'], 0)

    def test_invalid_frame_cannot_preserve_pending_evidence(self):
        gate = AudioWindowGate()
        gate.offer(0, 10000)
        with self.assertRaises(ValueError):
            gate.offer(10000, 0)
        self.assertEqual(gate.offer(10000, 5600)['eligible_windows'], 0)

    def test_large_frame_and_no_inference_claim(self):
        gate = AudioWindowGate()
        gate.offer(0, 160000)
        self.assertEqual(gate.summary()['eligible_windows'], 19)
        self.assertFalse(gate.summary()['inference_enabled'])
        self.assertFalse(gate.summary()['clock_mapping_valid'])

    def test_invalid_budgets(self):
        for kwargs in ({'window_samples': True}, {'hop_samples': 0},
                       {'hop_samples': 16001}, {'tolerance_samples': -1}):
            with self.assertRaises(ValueError):
                AudioWindowGate(**kwargs)

    def test_framehash_integration_and_wrong_timebase(self):
        text = '#tb 0: 1/16000\n0,0,0,10000,20000,a\n0,10048,10048,10000,20000,b'
        result = summarize_framehash(text, audio_windows=True)
        self.assertEqual(result['audio_window_gate']['eligible_windows'], 0)
        self.assertEqual(result['audio_window_gate']['discontinuities'], 1)
        with self.assertRaises(ValueError):
            summarize_framehash(text.replace('1/16000', '1/48000'), audio_windows=True)
