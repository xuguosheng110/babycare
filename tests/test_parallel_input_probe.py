from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from experiments.parallel_input_probe import run_parallel, summarize_framehash, decode_track


class ParallelInputTests(unittest.TestCase):
    def test_parse_and_gap(self):
        result = summarize_framehash('#tb 0: 1/16000\n0,0,0,160,320,abc\n0,320,320,160,320,abc')
        self.assertEqual(result['duration_units'], 320)
        self.assertEqual(result['gap_count_over_1ms'], 1)

    def test_invalid_or_empty_metadata(self):
        for text in ('', '#tb 0: 0/1\n', '0,0,0,1,1,x',
                     '#tb 0: 1/3\n0,0,0,1,1,x\n0,0,0,1,1,x'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                summarize_framehash(text)

    def test_workers_launch_independently(self):
        barrier = threading.Barrier(2)
        def worker(path, kind, **kwargs):
            barrier.wait(timeout=2)
            return {'status': 'unknown' if kind == 'audio' else 'decoded'}
        with tempfile.NamedTemporaryFile() as source, patch(
                'experiments.parallel_input_probe.decode_track', side_effect=worker):
            result = run_parallel(source.name)
        self.assertEqual(result['tracks']['visual']['status'], 'decoded')
        self.assertEqual(result['tracks']['audio']['status'], 'unknown')
        self.assertFalse(result['clock_mapping_valid'])

    def test_source_change_invalidates_both(self):
        def worker(path, kind, **kwargs):
            if kind == 'audio':
                path.write_bytes(b'changed')
            return {'status': 'decoded'}
        with tempfile.NamedTemporaryFile() as source, patch(
                'experiments.parallel_input_probe.decode_track', side_effect=worker):
            result = run_parallel(source.name)
        self.assertFalse(result['source_unchanged'])
        self.assertTrue(all(t['status'] == 'unknown' for t in result['tracks'].values()))

    def test_timeout_is_unknown(self):
        with patch('experiments.parallel_input_probe.subprocess.run',
                   side_effect=subprocess.TimeoutExpired('ffmpeg', 1)):
            result = decode_track('unused', 'audio', timeout_s=1)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['reason'], 'timeout')

    def test_invalid_limits(self):
        for kwargs in ({'seconds': 61}, {'seconds': float('nan')}, {'fps': True},
                       {'fps': 4}, {'timeout_s': 121}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                run_parallel('/does-not-exist', **kwargs)

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg required')
    def test_real_decoders_missing_track_is_independent(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'sample.mkv'
            for modality in ('both', 'audio', 'visual'):
                command = ['ffmpeg', '-y', '-v', 'error']
                if modality != 'audio':
                    command += ['-f', 'lavfi', '-i', 'testsrc2=size=64x64:rate=15:duration=2']
                if modality != 'visual':
                    command += ['-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=16000:duration=2']
                command += ['-c:v', 'mpeg4', '-threads', '1', '-c:a', 'pcm_s16le', str(source)]
                subprocess.run(command, check=True, capture_output=True)
                result = run_parallel(source, seconds=2)
                for kind, track in result['tracks'].items():
                    expected = 'decoded' if modality in ('both', kind) else 'unknown'
                    self.assertEqual(track['status'], expected, (modality, result))
                if modality == 'both':
                    self.assertEqual(result['tracks']['visual']['frames'], 6)
                    self.assertEqual(result['tracks']['audio']['duration_units'], 32000)
