import unittest

from babycare.av_record import build_command


class AvRecordTests(unittest.TestCase):
    def test_video_copied_audio_from_socket(self):
        cmd = build_command('/tmp/x.mp4', 30)
        s = ' '.join(cmd)
        self.assertIn('-i rtsp://127.0.0.1:8554/pixy_h264', s)
        self.assertIn('-f s16le -ar 48000 -ac 1 -i unix:/run/babycare/audio.sock', s)
        self.assertIn('-c:v copy', s)
        self.assertIn('-t 30', s)
        self.assertEqual(cmd[-1], '/tmp/x.mp4')
        self.assertNotIn('hw:CARD', s)   # recorder never opens ALSA itself


if __name__ == '__main__':
    unittest.main()
