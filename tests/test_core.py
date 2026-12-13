import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from babycare.adapters import record_command
from babycare.config import Config
from babycare.recorder import record
from babycare.storage import StorageUnavailable, check_storage, expires_at


def containing_mount(path):
    path = Path(path).resolve()
    while not os.path.ismount(path):
        path = path.parent
    return str(path)


class CoreTests(unittest.TestCase):
    def test_calendar_retention(self):
        cases = [("2023-12-31", "2024-02-29"), ("2024-12-31", "2025-02-28"),
                 ("2026-07-31", "2026-09-30"), ("2026-10-04", "2026-12-04")]
        for source, expected in cases:
            date = datetime.fromisoformat(source).replace(tzinfo=timezone.utc)
            self.assertEqual(expires_at(date).date().isoformat(), expected)

    def test_naive_time_rejected(self):
        with self.assertRaises(ValueError):
            expires_at(datetime(2026, 1, 1))

    def test_unsafe_config(self):
        for args in ({"device_id": "../escape"}, {"fps": 0}, {"segment_seconds": -1},
                     {"min_free_gib": float("nan")}, {"source": "not-a-device"}):
            with self.assertRaises(ValueError):
                Config(**args)

    def test_unmounted_disk_and_escape(self):
        with patch("babycare.storage.os.path.ismount", return_value=False):
            with self.assertRaises(StorageUnavailable):
                check_storage(Config())
        with patch("babycare.storage.os.path.ismount", return_value=True):
            with self.assertRaises(StorageUnavailable):
                check_storage(Config(storage_root="/tmp/outside"))

    def test_low_space_blocks_before_any_recording(self):
        with tempfile.TemporaryDirectory() as d:
            c = Config(required_mount=containing_mount(d), storage_root=d)
            with patch("babycare.storage.shutil.disk_usage", return_value=shutil._ntuple_diskusage(100, 99, 1)):
                with self.assertRaises(StorageUnavailable):
                    record(c, 2)
            self.assertEqual(list(Path(d).iterdir()), [])

    def test_rtsp_is_argument_not_shell(self):
        uri = "rtsp://user:example@camera/stream?x=$(touch%20bad)"
        with patch.dict(os.environ, {"BABYCARE_RTSP_URI": uri}):
            cmd = record_command(Config(source="rtsp"), Path("/tmp/test"), 5)
        self.assertIn(uri, cmd)
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "copy")

    def test_stalled_process_is_stopped_and_recorded(self):
        with tempfile.TemporaryDirectory() as d:
            c = Config(required_mount=containing_mount(d), storage_root=d,
                       min_free_gib=1, stall_seconds=1)
            with patch("babycare.recorder.record_command", return_value=[sys.executable, "-c",
                        "import time; time.sleep(30)"]):
                _, manifest = record(c, 2)
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(manifest["health_events"][0]["code"], "capture_progress_stalled")

    def test_missing_ffmpeg_leaves_failed_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            c = Config(required_mount=containing_mount(d), storage_root=d, min_free_gib=1)
            with patch("babycare.recorder.subprocess.Popen", side_effect=FileNotFoundError):
                path, manifest = record(c, 2)
            self.assertEqual(json.loads(path.read_text())["status"], "failed")
            self.assertEqual(manifest["health_events"][0]["code"], "capture_start_failed")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_synthetic_segments_and_replay(self):
        with tempfile.TemporaryDirectory() as d:
            c = Config(required_mount=containing_mount(d), storage_root=d, width=160, height=120,
                       fps=10, segment_seconds=2, min_free_gib=1)
            path, manifest = record(c, 4)
            self.assertEqual(manifest["status"], "complete", manifest)
            self.assertEqual(len(manifest["media"]), 2)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(manifest["algorithm_validation"], "not_run")
            for item in manifest["media"]:
                self.assertEqual(len(item["sha256"]), 64)
            replay = replace(c, source="replay", replay_path=str(path.parent / "000000.mp4"))
            _, replay_manifest = record(replay, 2)
            self.assertEqual(replay_manifest["status"], "complete", replay_manifest)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_invalid_media_fails_visibly(self):
        with tempfile.TemporaryDirectory() as d:
            invalid = Path(d) / "broken.mp4"
            invalid.write_bytes(b"not media")
            c = Config(source="replay", replay_path=str(invalid), required_mount=containing_mount(d),
                       storage_root=d, min_free_gib=1)
            path, manifest = record(c, 2)
            self.assertEqual(manifest["status"], "failed")
            self.assertTrue(manifest["health_events"])
            self.assertEqual(json.loads(path.read_text())["status"], "failed")


if __name__ == "__main__":
    unittest.main()
