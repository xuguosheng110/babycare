import hashlib
from pathlib import Path
import tempfile
import unittest

from experiments.x5_bpu_probe import verify_files


class BpuProbeIntegrityTests(unittest.TestCase):
    def test_source_change_is_rejected_before_import(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            file = root / 'module.py'
            file.write_bytes(b'pass\n')
            manifest = {'files': [{'path': 'module.py', 'sha256': hashlib.sha256(b'pass\n').hexdigest()}]}
            verify_files(root, manifest)
            file.write_bytes(b'changed\n')
            with self.assertRaises(ValueError):
                verify_files(root, manifest)

    def test_manifest_cannot_escape_source_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'source'
            root.mkdir()
            with self.assertRaises(ValueError):
                verify_files(root, {'files': [{'path': '../outside.py', 'sha256': 'unused'}]})


if __name__ == '__main__':
    unittest.main()
