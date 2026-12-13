import tempfile
import unittest
from pathlib import Path

from babycare.config import Config
from babycare.adapters import record_command


class USBRatesTests(unittest.TestCase):
    def test_camera_supported_rate_is_independent_of_encoded_rate(self):
        with tempfile.NamedTemporaryFile() as device:
            config = Config(source='usb', video_device=device.name, input_fps=30, fps=15)
            command = record_command(config, Path('/tmp/output'), 5)
        self.assertEqual(command[command.index('-framerate') + 1], '30')
        self.assertEqual(command[command.index('-r') + 1], '15')
        self.assertEqual(command[command.index('-vf') + 1], 'fps=15')
        self.assertIn('1280x720', command)

    def test_existing_configs_preserve_input_rate(self):
        with tempfile.NamedTemporaryFile() as device:
            command = record_command(Config(source='usb', video_device=device.name, fps=25), Path('/tmp/output'), 5)
        self.assertEqual(command[command.index('-framerate') + 1], '25')
        self.assertNotIn('-vf', command)

    def test_invalid_camera_rate_rejected(self):
        for value in (0, -1, 61, True, 15.5, '30'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Config(input_fps=value)


if __name__ == '__main__':
    unittest.main()
