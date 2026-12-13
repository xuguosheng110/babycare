import json
import os
import tarfile
import tempfile
import unittest

from babycare import feedback as fb
from babycare.diag_bundle import build_bundle, redact


class DiagBundleTests(unittest.TestCase):
    def test_redact_secrets_and_url_creds(self):
        d = redact({'password': 'x', 'api': {'token': 'y'},
                    'url': 'rtsp://user:secret@192.168.1.1/stream', 'ok': 1})
        self.assertEqual(d['password'], '<redacted>')
        self.assertEqual(d['api']['token'], '<redacted>')
        self.assertEqual(d['url'], 'rtsp://<redacted>@192.168.1.1/stream')
        self.assertEqual(d['ok'], 1)

    def test_bundle_contains_manifest_not_clip_by_default(self):
        with tempfile.TemporaryDirectory() as d:
            dbp = os.path.join(d, 'f.sqlite')
            db = fb.connect(dbp)
            fb.add_event(db, 'e1', 'cry', 1000.0)
            clip = os.path.join(d, 'c.mp4')
            open(clip, 'wb').write(b'fake')
            fb.attach_clip(db, 'e1', 'c.mp4', 990, 1010)
            fb.mark(db, 'e1', 'false_positive', note='TV')
            db.commit()
            etc = os.path.join(d, 'etc')
            os.makedirs(etc)
            open(os.path.join(etc, 'capture.json'), 'w').write(json.dumps({
                'device': 'x', 'password': 'nope', 'url': 'rtsp://a:b@h/s'}))
            out = os.path.join(d, 'b.tar.gz')
            build_bundle(out, dbp, data_root=d, include_clips=False, etc=etc)
            with tarfile.open(out) as t:
                names = t.getnames()
                self.assertIn('babycare-diag/manifest.json', names)
                self.assertFalse(any('clips/' in n for n in names))
                m = json.load(t.extractfile('babycare-diag/manifest.json'))
            self.assertEqual(m['stats']['cry']['false_positive'], 1)
            self.assertEqual(m['config_redacted']['capture.json']['password'], '<redacted>')
            self.assertEqual(m['config_redacted']['capture.json']['url'], 'rtsp://<redacted>@h/s')
            build_bundle(out, dbp, data_root=d, include_clips=True, etc=etc)
            with tarfile.open(out) as t:
                self.assertTrue(any(n.startswith('babycare-diag/clips/') for n in t.getnames()))


if __name__ == '__main__':
    unittest.main()
