import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from babycare.agent import Agent, load_settings
from babycare.config import Config
from babycare.recorder import inspect_media
from babycare.storage import StorageUnavailable


class AgentTests(unittest.TestCase):
    def settings(self, root, **capture):
        p = Path(root)
        config = dict(storage_root=str(p / 'data'), required_mount=str(p),
                      storage_uuid='TEST', min_free_gib=1, width=160, height=120,
                      fps=5, segment_seconds=2, stall_seconds=2)
        config.update(capture)
        (p / 'capture.json').write_text(json.dumps(config))
        return {'capture_config': str(p/'capture.json'), 'state_dir': str(p/'state'),
                'retry_seconds': 1, 'modules': ['capture']}

    def test_unbound_disk_never_starts_capture(self):
        with tempfile.TemporaryDirectory() as root:
            s = self.settings(root, storage_uuid='')
            with patch('babycare.agent.subprocess.Popen') as launch:
                Agent(s).run(1)
            launch.assert_not_called()
            self.assertFalse((Path(root)/'data').exists())
            self.assertIn('disk_uuid_not_bound', (Path(root)/'state/health.jsonl').read_text())

    def test_missing_disk_never_creates_media(self):
        with tempfile.TemporaryDirectory() as root:
            s = self.settings(root)
            with patch('babycare.agent.check_storage', side_effect=StorageUnavailable), \
                 patch('babycare.agent.subprocess.Popen') as launch:
                Agent(s).run(1)
            launch.assert_not_called()
            self.assertFalse((Path(root)/'data').exists())

    def test_plugin_rejection_and_disabled_capture(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root)/'agent.json'
            s = self.settings(root)
            p.write_text(json.dumps(dict(s, modules=['cry-detector-not-implemented'])))
            with self.assertRaises(ValueError):
                load_settings(p)
            with patch('babycare.agent.subprocess.Popen') as launch:
                Agent(dict(s, modules=[])).run(1)
            launch.assert_not_called()

    def test_recovers_only_open_sessions_as_unverified(self):
        with tempfile.TemporaryDirectory() as root:
            s = self.settings(root)
            p = Path(root)/'data/continuous/test-camera/old/session.json'
            p.parent.mkdir(parents=True)
            p.write_text(json.dumps({'status': 'recording'}))
            with patch('babycare.agent.check_storage', return_value=10**12):
                Agent(s).recover_sessions(Config.load(s['capture_config']))
            record = json.loads(p.read_text())
            self.assertEqual(record['status'], 'interrupted_unverified')
            self.assertFalse(record['end_time_known'])

    def test_failed_capture_retries_without_claiming_monitoring(self):
        with tempfile.TemporaryDirectory() as root:
            s = self.settings(root)
            a = Agent(s)
            with patch('babycare.agent.check_storage', return_value=10**12), \
                 patch.object(a, 'capture', return_value='capture_exited') as capture:
                a.run(2)
            self.assertGreaterEqual(capture.call_count, 2)
            self.assertFalse(a.status['monitoring_validated'])

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg required')
    def test_continuous_segments_finalize_on_stop(self):
        with tempfile.TemporaryDirectory() as root:
            s = self.settings(root)
            with patch('babycare.agent.check_storage', return_value=10**12):
                Agent(s).run(5)
            sessions = list((Path(root)/'data').glob('continuous/*/*/session.json'))
            self.assertEqual(len(sessions), 1)
            meta = json.loads(sessions[0].read_text())
            self.assertEqual(meta['status'], 'stopped_unverified')
            media = sorted(sessions[0].parent.glob('*.mp4'))
            self.assertGreaterEqual(len(media), 2)
            for p in media:
                self.assertIn('sha256', inspect_media(p))

    def test_second_instance_cannot_overwrite_live_status(self):
        import fcntl
        with tempfile.TemporaryDirectory() as root:
            settings = self.settings(root)
            first = Agent(settings)
            first.update('capturing_unverified')
            with (first.state_dir/'agent.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaises(RuntimeError):
                    Agent(settings).run(1)
                state = json.loads((first.state_dir/'status.json').read_text())
                self.assertEqual(state['state'], 'capturing_unverified')

    def test_disk_loss_stops_capture_without_final_write_to_missing_mount(self):
        import sys
        with tempfile.TemporaryDirectory() as root:
            settings = self.settings(root)
            count = 0
            def disk_check(_):
                nonlocal count
                count += 1
                if count >= 5:
                    raise StorageUnavailable('removed')
                return 10**12
            with patch('babycare.agent.check_storage', side_effect=disk_check), \
                 patch('babycare.agent.record_command', return_value=[sys.executable, '-c', 'import time;time.sleep(60)']):
                Agent(settings).run(2)
            session = next((Path(root)/'data').glob('continuous/*/*/session.json'))
            self.assertEqual(json.loads(session.read_text())['status'], 'recording')
            # Only control state may be updated after the disk guard fails.
            self.assertIn('capture_or_storage_failed', (Path(root)/'state/health.jsonl').read_text())

    def test_stalled_capture_is_killed_without_leaking_command(self):
        import sys
        with tempfile.TemporaryDirectory() as root:
            s = self.settings(root, stall_seconds=1)
            a = Agent(s)
            with patch('babycare.agent.check_storage', return_value=10**12), \
                 patch('babycare.agent.record_command', return_value=[sys.executable, '-c', 'import time;time.sleep(60)']):
                a.run(2)
            log = (Path(root)/'state/health.jsonl').read_text()
            self.assertIn('capture_stalled', log)
            self.assertNotIn('time.sleep', log)


if __name__ == '__main__':
    unittest.main()
