import csv
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from babycare.config import Config
from babycare.motion import archive_motion, detect_samples, merge_windows, retention_plan, verify_archive
from babycare.recorder import inspect_media
from babycare.storage import StorageUnavailable, check_storage, write_json
from test_core import containing_mount


class MotionTests(unittest.TestCase):
    def test_changed_samples_and_window_merge(self):
        frame = 160 * 90
        self.assertEqual(detect_samples(bytes(frame * 6)), [])
        self.assertEqual(detect_samples(bytes(frame) + bytes([255]) * (frame * 4)), [])
        self.assertEqual(detect_samples(bytes(frame * 2) + bytes([255]) * frame + bytes(frame * 3)), [[0.5, 2.0]])
        self.assertEqual(merge_windows([[20, 32], [1, 21], [40, 50]]), [[1, 32], [40, 50]])
        with self.assertRaises(ValueError):
            detect_samples(b'bad')

    def test_wrong_disk_uuid(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(StorageUnavailable):
                check_storage(Config(required_mount=containing_mount(d), storage_root=d,
                                     storage_uuid='not-the-expected-disk'))

    def fixture(self, directory):
        root = Path(directory)
        session = root / 'runs' / 'camera' / 'session'
        session.mkdir(parents=True)
        # 32 seconds: still background, alternating motion at 12–14 seconds,
        # still again. Motion crosses a segment boundary; 10 s context fits.
        data = b''.join(bytes([255 if 24 <= i <= 28 and i % 2 == 0 else 0]) * (160 * 90)
                        for i in range(64))
        result = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'rawvideo',
            '-pixel_format', 'gray', '-video_size', '160x90', '-framerate', '2', '-i', 'pipe:0',
            '-an', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-g', '8', '-bf', '0',
            '-sc_threshold', '0', '-f', 'segment', '-segment_time', '4', '-reset_timestamps', '1',
            '-segment_list', str(session / 'segments.csv'), str(session / '%06d.mp4')],
            input=data, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0)
        media = []
        with (session / 'segments.csv').open() as f:
            for name, start, end in csv.reader(f):
                item = inspect_media(session / Path(name).name)
                item.update(start_seconds=float(start), end_seconds=float(end))
                media.append(item)
        manifest = session / 'manifest.json'
        write_json(manifest, {'status': 'complete', 'media': media,
                              'retention_not_before': '2026-03-01T00:00:00+00:00'})
        return Config(required_mount=containing_mount(root), storage_root=str(root), min_free_gib=1), manifest

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_real_decode_archive_independence_and_retention(self):
        with tempfile.TemporaryDirectory() as d:
            c, path = self.fixture(d)
            now = datetime(2026, 4, 1, tzinfo=timezone.utc)
            self.assertEqual(retention_plan(c, now)[0]['reason'], 'motion_archive_pending_or_partial')
            archive = archive_motion(c, path)
            self.assertEqual(archive['status'], 'complete')
            self.assertEqual(len(archive['events']), 1)
            event = archive['events'][0]
            self.assertLessEqual(event['actual'][0], event['requested'][0])
            self.assertGreaterEqual(event['actual'][1], event['requested'][1])
            self.assertEqual(archive_motion(c, path), archive)
            self.assertEqual(retention_plan(c, datetime(2026, 2, 1, tzinfo=timezone.utc))[0]['reason'], 'not_expired')
            self.assertEqual(retention_plan(c, now)[0]['reason'], 'eligible_for_review')
            original = path.parent / Path(event['files'][0]['path']).name
            copy = Path(d) / event['files'][0]['path']
            self.assertNotEqual(original.stat().st_ino, copy.stat().st_ino)
            original.unlink()  # disposable fixture only; event copy must remain valid
            self.assertTrue(verify_archive(Path(d), archive))
            copy.write_bytes(b'tampered')
            self.assertEqual(retention_plan(c, now)[0]['reason'], 'motion_archive_invalid')
            with self.assertRaises(ValueError):
                archive_motion(c, path)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_boundary_context_blocks_expiry_and_source_corruption(self):
        with tempfile.TemporaryDirectory() as d:
            c, path = self.fixture(d)
            with patch('babycare.motion.detect_samples', return_value=[[1, 3], [29, 31]]):
                archive = archive_motion(c, path)
            self.assertEqual(archive['status'], 'partial')
            self.assertTrue(archive['events'][0]['truncated_before'])
            self.assertTrue(archive['events'][-1]['truncated_after'])
            self.assertEqual(retention_plan(c, datetime(2026, 4, 1, tzinfo=timezone.utc))[0]['reason'],
                             'motion_archive_pending_or_partial')
            m = json.loads(path.read_text())
            m['motion_archive'] = {'status': 'pending'}
            write_json(path, m)
            (path.parent / m['media'][0]['filename']).write_bytes(b'corrupt')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                archive_motion(c, path)

    def test_invalid_manifest_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'runs' / 'camera' / 'run' / 'manifest.json'
            path.parent.mkdir(parents=True)
            path.write_text('{}')
            c = Config(required_mount=containing_mount(d), storage_root=d, min_free_gib=1)
            self.assertEqual(retention_plan(c)[0]['reason'], 'invalid_manifest')
