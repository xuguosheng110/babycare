import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from babycare.person_detector import PersonDetector, REQUIRED_SOURCES, verify_assets


SOURCE = {'epoch': 'epoch-1', 'sequence': 1, 'start_pts': 0., 'end_pts': 2.}


class PersonAssetTests(unittest.TestCase):
    def test_unknown_model_pin_rejected_before_import(self):
        with self.assertRaises(ValueError):
            verify_assets({'expected_model_sha256': '0' * 64})

    def test_changed_source_or_model_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entries = []
            for name in REQUIRED_SOURCES:
                file = root / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(b'synthetic source\n')
                entries.append({'path': name, 'sha256': hashlib.sha256(file.read_bytes()).hexdigest()})
            model, manifest = root/'model.bin', root/'manifest.json'
            model.write_bytes(b'synthetic model')
            manifest.write_text(json.dumps({'files': entries}))
            mh, sh = hashlib.sha256(model.read_bytes()).hexdigest(), hashlib.sha256(manifest.read_bytes()).hexdigest()
            settings = dict(model_path=str(model), upstream_root=str(root), source_manifest=str(manifest),
                            expected_model_sha256=mh, expected_manifest_sha256=sh)
            with patch('babycare.person_detector.MODEL_SHA256', mh), patch('babycare.person_detector.MANIFEST_SHA256', sh):
                self.assertEqual(verify_assets(settings), (model, root))
                model.write_bytes(b'changed model')
                with self.assertRaises(ValueError):
                    verify_assets(settings)
                model.write_bytes(b'synthetic model')
                (root / entries[0]['path']).write_bytes(b'changed source')
                with self.assertRaises(ValueError):
                    verify_assets(settings)


@unittest.skipUnless(importlib.util.find_spec('numpy'), 'NumPy required for image-quality tests')
class PersonDetectorTests(unittest.TestCase):
    def setUp(self):
        import numpy as np
        self.np = np
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        texture = ((np.indices((32, 32)).sum(axis=0) % 2) * 120 + 40).astype(np.uint8)
        self.frame = np.repeat(texture[:, :, None], 3, axis=2)
        self.empty = (np.empty((0, 4)), np.empty(0), np.empty(0))
        self.person = (np.array([[1, 1, 20, 25]]), np.array([.25]), np.array([0]))
        self.predictor = Mock(return_value=self.empty)
        self.detector = PersonDetector(self.predictor, source_root=self.root, width=32, height=32)

    def observe(self, frames=None, source=None):
        return self.detector.analyze_frames([self.frame]*6 if frames is None else frames,
                                            source=SOURCE if source is None else source)

    def test_person_threshold_is_inclusive_and_generic_only(self):
        self.predictor.return_value = self.person
        result = self.observe()
        self.assertEqual(result['decision'], 'present')
        self.assertEqual(result['person_frames'], 6)
        self.assertFalse(result['baby_identity_verified'])
        self.assertFalse(result['absence_verified'])
        self.assertFalse(result['source_freshness_verified'])
        self.assertNotIn('boxes', result)

    def test_stable_repeated_empty_room_is_not_declared_frozen(self):
        self.assertEqual(self.observe()['decision'], 'unknown')
        for _ in range(3):
            result = self.observe()
            self.assertEqual(result['state'], 'empty_candidate')
            self.assertTrue(result['healthy'])
            self.assertTrue(result['camera_stable'])

    def test_dark_washed_out_and_low_texture_remain_unknown(self):
        for value, reason in ((0, 'dark_frame'), (255, 'washed_out_frame'), (100, 'low_texture_frame')):
            with self.subTest(value=value):
                frames = [self.np.full_like(self.frame, value)] * 6
                result = self.observe(frames)
                self.assertEqual(result['decision'], 'unknown')
                self.assertIn(reason, result['quality_failures'])
        self.predictor.assert_not_called()

    def test_any_positive_person_overrides_other_low_quality_frames(self):
        self.predictor.return_value = self.person
        result = self.observe([self.frame, self.np.zeros_like(self.frame)] * 3)
        self.assertEqual(result['decision'], 'present')
        self.assertFalse(result['healthy'])

    def test_camera_border_change_holds_empty_but_person_wins(self):
        self.observe()
        changed = 200 - self.frame
        result = self.observe([changed]*6)
        self.assertEqual(result['reason'], 'camera_or_scene_motion')
        for _ in range(2):
            self.assertEqual(self.observe([changed]*6)['decision'], 'unknown')
        self.assertEqual(self.observe([changed]*6)['decision'], 'empty')
        self.predictor.return_value = self.person
        self.assertEqual(self.observe()['decision'], 'present')

    def test_new_source_epoch_requires_new_stability_baseline(self):
        self.observe()
        self.assertEqual(self.observe()['decision'], 'empty')
        result = self.observe(source=dict(SOURCE, epoch='epoch-2'))
        self.assertEqual(result['reason'], 'camera_stability_warmup')

    def test_invalid_model_output_never_means_empty(self):
        malformed = [(self.np.zeros((1, 4)), self.np.array([.9]), self.np.array([0])),
                     (self.np.array([[1, 1, 2, 2]]), self.np.array([float('nan')]), self.np.array([0])),
                     (self.np.empty((0, 4)), self.np.array([.2]), self.np.empty(0)),
                     (self.np.array([[1, 1, 2, 2]]), self.np.array([.9]), self.np.array([.5]))]
        for value in malformed:
            with self.subTest(value=str(value)):
                self.predictor.return_value = value
                result = self.observe()
                self.assertEqual(result['decision'], 'unknown')
                self.assertIn('inference_failed', result['quality_failures'])

    def test_other_class_or_low_confidence_does_not_become_person(self):
        self.observe()
        for score, cls in ((.249, 0), (.99, 1)):
            self.predictor.return_value = (self.np.array([[1, 1, 2, 2]]), self.np.array([score]), self.np.array([cls]))
            result = self.observe()
            self.assertEqual(result['decision'], 'empty')
            self.assertEqual(result['person_frames'], 0)

    def test_malformed_or_insufficient_frames_cannot_be_empty(self):
        self.observe()
        for frames in ([self.frame]*2, [self.frame]*13,
                       [self.frame[:16]]*6, [self.frame.astype(float)]*6):
            result = self.observe(frames)
            self.assertEqual(result['decision'], 'unknown')
            self.assertFalse(result['healthy'])

    def test_source_fields_are_whitelisted_and_invalid_pts_rejected(self):
        result = self.observe(source=dict(SOURCE, private_path='/private/secret'))
        self.assertEqual(result['source'], SOURCE)
        self.assertNotIn('/private', json.dumps(result))
        with self.assertRaises(ValueError):
            self.observe(source=dict(SOURCE, end_pts=float('nan')))

    def test_untrusted_path_or_symlink_never_starts_decoder(self):
        source = self.root/'chunk.ts'
        source.write_bytes(b'synthetic')
        link = self.root/'alias.ts'
        link.symlink_to(source)
        with patch('babycare.person_detector.subprocess.run') as run:
            for path in (link, self.root/'missing.ts', '/dev/video0', 'https://example.invalid/a.ts'):
                self.assertEqual(self.detector.analyze_chunk(path, source=SOURCE)['decision'], 'unknown')
            run.assert_not_called()

    def test_decode_timeout_resets_stability(self):
        self.observe()
        source = self.root/'chunk.ts'
        source.write_bytes(b'synthetic')
        with patch('babycare.person_detector.subprocess.run', side_effect=subprocess.TimeoutExpired('ffprobe', 2)):
            result = self.detector.analyze_chunk(source, source=SOURCE)
        self.assertEqual(result['decision'], 'unknown')
        self.assertIsNone(self.detector.previous_border)

    def test_local_decode_returns_metadata_only_and_preserves_full_frames(self):
        source = self.root/'chunk.ts'
        source.write_bytes(b'synthetic')
        outputs = [subprocess.CompletedProcess([], 0, json.dumps({'streams':[{'width':32,'height':32}]}).encode()),
                   subprocess.CompletedProcess([], 0, self.frame.tobytes()*6)]
        self.predictor.return_value = self.person
        with patch('babycare.person_detector.subprocess.run', side_effect=outputs) as run:
            result = self.detector.analyze_chunk(source, source=SOURCE)
        self.assertEqual(result['decision'], 'present')
        self.assertEqual(result['frames'], 6)
        self.assertEqual(self.predictor.call_args.args[0].shape, (32, 32, 3))
        self.assertNotIn(str(source), json.dumps(result))
        self.assertIn('file,pipe', run.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
