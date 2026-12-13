import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from babycare.config import Config
from babycare.credentials import rtsp_uri, validate
from babycare.adapters import RTSP


class CredentialTests(unittest.TestCase):
    def test_private_file_and_uri_escaping(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'camera.json'
            p.write_text(json.dumps({'host':'::1','username':'a@b','password':'p:/#? 密码'}))
            p.chmod(0o600)
            uri = rtsp_uri(p, '/stream2')
            self.assertIn('a%40b:p%3A%2F%23%3F%20', uri)
            self.assertTrue(uri.endswith('@[::1]:554/stream2'))
            with patch.dict('os.environ', {'BABYCARE_RTSP_URI':'rtsp://wrong/stream'}):
                args = RTSP().args(Config(source='rtsp', rtsp_credentials_file=str(p), rtsp_path='/stream2'))
            self.assertEqual(args[-1], uri)
            p.chmod(0o644)
            with self.assertRaises(ValueError):
                rtsp_uri(p, '/stream2')

    def test_invalid_connection_fields(self):
        for host, port in [('host/path',554), ('host@other',554), ('host',0), ('host',True)]:
            with self.assertRaises(ValueError):
                validate({'host':host,'port':port,'username':'a','password':'p'})
        with self.assertRaises(ValueError):
            Config(rtsp_credentials_file='relative.json')
