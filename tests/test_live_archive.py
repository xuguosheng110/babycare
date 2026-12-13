"""Volatile synthetic data only; never opens a camera or real recording."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import queue
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from babycare.config import Config
from babycare.live_archive import (ArchiveSink, Chunk, LiveArchiveError, LiveSource,
                                   MAX_PLAYLIST_BYTES, _fingerprint, _tmpfs,
                                   parse_playlist, read_chunk, source_command)


def playlist(start=0, count=3):
    lines = ['#EXTM3U', '#EXT-X-VERSION:3', '#EXT-X-TARGETDURATION:2',
             f'#EXT-X-MEDIA-SEQUENCE:{start}']
    epoch = datetime(2026, 10, 16, tzinfo=timezone.utc)
    for seq in range(start, start + count):
        lines += ['#EXTINF:2.000000,', '#EXT-X-PROGRAM-DATE-TIME:' + (epoch + timedelta(seconds=seq * 2)).isoformat(),
                  f'chunk-{seq:010d}.ts']
    return ('\n'.join(lines) + '\n').encode()


class PlaylistTests(unittest.TestCase):
    def test_completed_local_playlist(self):
        rows = parse_playlist(playlist(7))
        self.assertEqual([row['sequence'] for row in rows], [7, 8, 9])
        self.assertEqual(float(rows[0]['duration']), 2)
        self.assertIsNotNone(rows[0]['started_at'].tzinfo)

    def test_ffmpeg_basic_offset_date_works_on_python_310(self):
        rows = parse_playlist(playlist().replace(b'+00:00', b'+0800'))
        self.assertEqual(rows[0]['started_at'].hour, 16)
        self.assertEqual(rows[0]['started_at'].day, 15)
        for bad in (b'+0860', b'+2500', b'not-a-timezone'):
            with self.subTest(offset=bad), self.assertRaises(LiveArchiveError):
                parse_playlist(playlist().replace(b'+00:00', bad))

    def test_invalid_or_ambiguous_metadata_fails_closed(self):
        cases = [b'', b'x' * (MAX_PLAYLIST_BYTES + 1), playlist().replace(b'#EXTM3U', b'BAD'),
                 playlist().replace(b'chunk-0000000001.ts', b'../private.ts'),
                 playlist().replace(b'chunk-0000000001.ts', b'https://example.test/a.ts'),
                 playlist().replace(b'chunk-0000000001.ts', b'chunk-0000000009.ts'),
                 playlist().replace(b'#EXTINF:2.000000,', b'#EXTINF:0,', 1),
                 playlist().replace(b'#EXTINF:2.000000,', b'#EXTINF:nan,', 1),
                 playlist().replace(b'00:00:02+00:00', b'00:00:03+00:00'),
                 playlist() + b'#EXTINF:2,\n', playlist() + b'#EXT-X-DISCONTINUITY\n',
                 playlist() + b'#EXT-X-KEY:METHOD=AES-128\n', playlist(count=21)]
        for data in cases:
            with self.subTest(data=data[:40]), self.assertRaises(LiveArchiveError):
                parse_playlist(data)

    def test_millisecond_date_rounding_is_tolerated_not_large_gap(self):
        self.assertEqual(len(parse_playlist(playlist().replace(b'00:00:02+00:00', b'00:00:02.001+00:00'))), 3)

    def test_read_rejects_mutated_or_symlink_chunk(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'chunk-0000000000.ts'
            path.write_bytes(b'synthetic ts bytes')
            chunk = Chunk('e', 0, path, 0, 2, 2, datetime.now(timezone.utc), time.monotonic(), _fingerprint(path))
            self.assertEqual(read_chunk(chunk), b'synthetic ts bytes')
            path.write_bytes(b'changed')
            with self.assertRaises(LiveArchiveError):
                read_chunk(chunk)
            target = Path(root) / 'target'
            target.write_bytes(b'private')
            path.unlink()
            path.symlink_to(target)
            with self.assertRaises(LiveArchiveError):
                read_chunk(chunk)


class LiveSourceTests(unittest.TestCase):
    def config(self, root):
        return Config(source='synthetic', device_id='test', storage_root=str(root),
                      required_mount=str(root), storage_uuid='synthetic-test', width=160, height=120, fps=5)

    def test_command_single_source_hls_volatile_only(self):
        command = source_command(self.config('/tmp/unused'), Path('/run/new-private'))
        self.assertEqual(command.count('-i'), 2)  # one synthetic video and one synthetic audio
        self.assertIn('delete_segments+temp_file+program_date_time+independent_segments', command)
        self.assertEqual(command[command.index('-hls_list_size') + 1], '16')
        self.assertNotIn('600', command)
        self.assertEqual(command[-1], '/run/new-private/live.m3u8')

    def test_requires_tmpfs_without_starting_process(self):
        with tempfile.TemporaryDirectory() as root, patch('babycare.live_archive._tmpfs', return_value=False), \
                patch('babycare.live_archive.subprocess.Popen') as process:
            source = LiveSource(self.config(root), root)
            with self.assertRaises(LiveArchiveError):
                source.start()
            process.assert_not_called()

    def test_poll_preserves_first_observation_and_rejects_replacement(self):
        with tempfile.TemporaryDirectory() as root:
            source = LiveSource(self.config(root), root)
            source.spool = Path(root)
            source.process = Mock()
            source.process.poll.return_value = None
            for seq in range(3):
                (source.spool / f'chunk-{seq:010d}.ts').write_bytes(b'synthetic')
            (source.spool / 'live.m3u8').write_bytes(playlist())
            chunks = source.poll()
            self.assertEqual(source.poll(), chunks)
            self.assertTrue(source.healthy())
            self.assertFalse(source.healthy(chunks[-1].observed_monotonic_s + 9))
            chunks[1].path.write_bytes(b'replaced')
            with self.assertRaises(LiveArchiveError):
                source.poll()

    def test_playlist_missing_chunk_or_poll_gap_is_unknown(self):
        with tempfile.TemporaryDirectory() as root:
            source = LiveSource(self.config(root), root)
            source.spool = Path(root)
            source.process = Mock()
            source.process.poll.return_value = None
            (source.spool / 'live.m3u8').write_bytes(playlist())
            with self.assertRaises(LiveArchiveError):
                source.poll()
            source._last_sequence = 1
            (source.spool / 'live.m3u8').write_bytes(playlist(9))
            with self.assertRaisesRegex(LiveArchiveError, 'source_poll_gap'):
                source.poll()

    def test_archive_no_chunk_is_retryable_without_directories(self):
        with tempfile.TemporaryDirectory() as root:
            source = Mock(epoch='e')
            source.poll.return_value = []
            sink = ArchiveSink(self.config(root), source)
            with self.assertRaisesRegex(LiveArchiveError, 'awaiting_completed_chunk'):
                sink.start()
            self.assertEqual(list(Path(root).iterdir()), [])
            self.assertEqual(sink.poll()['state'], 'stopped')

    def test_archive_queue_is_bounded_and_rejects_epoch_or_sequence_gap(self):
        with tempfile.TemporaryDirectory() as root:
            sink = ArchiveSink(self.config(root), Mock())
            sink._epoch = 'e'
            sink._queue = queue.Queue(maxsize=1)
            def chunk(seq, epoch='e'):
                return Chunk(epoch, seq, Path(root) / 'unused', seq * 2, seq * 2 + 2, 2,
                             datetime.now(timezone.utc), time.monotonic(), ())
            sink._enqueue(chunk(0))
            with self.assertRaisesRegex(LiveArchiveError, 'archive_backpressure'):
                sink._enqueue(chunk(1))
            with self.assertRaisesRegex(LiveArchiveError, 'archive_chunk_gap'):
                sink._enqueue(chunk(2))
            with self.assertRaisesRegex(LiveArchiveError, 'archive_chunk_gap'):
                sink._enqueue(chunk(1, 'new'))


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe') and Path('/dev/shm').is_dir()
                     and _tmpfs(Path('/dev/shm')), 'FFmpeg and tmpfs required for synthetic live integration')
class SyntheticLiveIntegrationTests(unittest.TestCase):
    def test_source_continues_across_archive_pause_and_new_session_resume(self):
        parent = os.environ.get('BABYCARE_TEST_STORAGE_ROOT')
        with tempfile.TemporaryDirectory(dir=parent) as disk, tempfile.TemporaryDirectory(dir='/dev/shm') as ram:
            config = Config(source='synthetic', device_id='synthetic-test', storage_root=disk,
                            required_mount=disk, storage_uuid='synthetic-test', width=160, height=120, fps=5)
            source = LiveSource(config, ram)
            sink = None
            with patch('babycare.live_archive.check_storage', return_value=1):
                try:
                    source.start()
                    deadline = time.monotonic() + 25
                    while time.monotonic() < deadline:
                        chunks = source.poll()
                        if sum(chunk.duration_s for chunk in chunks) >= 10:
                            break
                        time.sleep(.1)
                    self.assertGreaterEqual(sum(chunk.duration_s for chunk in chunks), 10)
                    pid = source.process.pid
                    sink = ArchiveSink(config, source)
                    first_id = sink.start()
                    first_root = sink.root
                    for _ in range(12):
                        sink.poll()
                        time.sleep(.1)
                    sink.stop()
                    sink = None
                    before = source.latest_chunk().sequence
                    deadline = time.monotonic() + 5
                    while source.latest_chunk().sequence <= before and time.monotonic() < deadline:
                        time.sleep(.1)
                    self.assertGreater(source.latest_chunk().sequence, before)
                    self.assertEqual(source.process.pid, pid)
                    self.assertIsNone(source.process.poll())
                    sink = ArchiveSink(config, source)
                    self.assertNotEqual(sink.start(), first_id)
                    second_root = sink.root
                    sink.stop()
                    sink = None
                    for root in (first_root, second_root):
                        self.assertTrue((root / 'segments.csv').is_file())
                        media = list(root.glob('*.mp4'))
                        self.assertTrue(media)
                        result = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(media[0]),
                                                 '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-'],
                                                capture_output=True, timeout=10)
                        self.assertEqual(result.returncode, 0, result.stderr.decode()[:200])
                    self.assertTrue(source.healthy())
                finally:
                    if sink is not None:
                        try:
                            sink.stop(finalize=False)
                        except LiveArchiveError:
                            pass
                    source.stop()
