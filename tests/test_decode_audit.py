import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from experiments.decode_audit import inspect


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
class DecodeAuditTests(unittest.TestCase):
    def test_real_decode_and_broken_container(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / 'good.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            'testsrc2=size=64x64:rate=5:duration=1', '-f', 'lavfi', '-i',
                            'sine=frequency=440:duration=1', '-c:v', 'mpeg4', '-c:a', 'aac',
                            '-threads', '1', str(good)], check=True, capture_output=True)
            result = inspect(good)
            self.assertEqual(result['status'], 'passed')
            self.assertEqual(result['decoded_video_frames'], 5)
            self.assertTrue(result['source_unchanged'])
            self.assertEqual({s['codec_type'] for s in result['streams']}, {'video', 'audio'})
            bad = Path(tmp) / 'bad.mp4'
            bad.write_bytes(good.read_bytes()[:100])
            result = inspect(bad)
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['reason'], 'probe_failed')
            self.assertTrue(result['source_unchanged'])

    def test_missing_audio_and_delayed_audio_fail_timing(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / 'video.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            'testsrc2=size=64x64:rate=5:duration=1',
                            '-c:v', 'mpeg4', '-threads', '1', str(video)],
                           check=True, capture_output=True)
            missing = inspect(video, require_audio=True)
            self.assertEqual(missing['reason'], 'packet_timing_failed')
            self.assertIn('missing_audio', missing['packet_timing']['issues'])
            delayed = Path(tmp) / 'delayed.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-i', str(video),
                            '-itsoffset', '0.3', '-f', 'lavfi', '-i',
                            'sine=frequency=440:duration=1', '-c:v', 'copy',
                            '-c:a', 'aac', str(delayed)], check=True, capture_output=True)
            result = inspect(delayed, require_audio=True)
            self.assertEqual(result['reason'], 'packet_timing_failed')
            self.assertIn('av_endpoint_offset', result['packet_timing']['issues'])
            self.assertEqual(result['decoder_exit'], 0)


if __name__ == '__main__':
    unittest.main()
