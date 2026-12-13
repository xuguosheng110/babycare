import http.cookiejar
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from babycare.panel import server
from babycare.panel.configs import ConfigStore, check_types, validate_roi

PUB = os.environ.get('FACE_PUB', '/root/bc-p2/pub')
HBM = os.environ.get('FACEID_HBM', '/root/faceid-poc/faceID.hbm')
YUNET = os.environ.get('FACEID_YUNET', '/root/bc-p2/models/yunet.onnx')
GO2RTC = """streams:
  pixy: v4l2:device?video=/dev/v4l/by-id/usb-X-video-index0&input_format=mjpeg
  pixy_h264: "exec:ffmpeg -i x"
"""


def _read(p):
    with open(p, 'rb') as f:
        return f.read()


class TestConfigs(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.etc = os.path.join(self.d, 'etc')
        os.makedirs(self.etc)
        with open(os.path.join(self.etc, 'sleep.json'), 'w') as f:
            json.dump({'enabled': True, 'asleep_after_s': 600.0, 'sleep_roi': None}, f)
        with open(os.path.join(self.etc, 'go2rtc.yaml'), 'w') as f:
            f.write(GO2RTC)
        self.s = ConfigStore(self.etc, os.path.join(self.d, 'bak'))

    def test_types(self):
        self.assertEqual(check_types({'a': 1.5}, {'a': 1}), [])
        self.assertTrue(check_types({'a': 'x'}, {'a': 1}))
        self.assertTrue(check_types({'a': 1}, {'a': True}))
        with self.assertRaises(ValueError):
            validate_roi([0.5, 0.5, 0.2, 0.9])

    def test_save_backup_rollback_pending(self):
        b0 = self.s.set_roi([0.1, 0.2, 0.6, 0.9])
        self.assertTrue(os.path.exists(b0))
        self.assertEqual(self.s.read('sleep')['data']['sleep_roi'], [0.1, 0.2, 0.6, 0.9])
        with self.assertRaises(ValueError):
            self.s.save('sleep', {'enabled': 'yes'})
        pend = self.s.pending()
        self.assertEqual([(a['type'], a['service']) for a in pend], [('restart', 'babycare-gate')])
        self.s.rollback('sleep', os.path.basename(b0))
        self.assertIsNone(self.s.read('sleep')['data']['sleep_roi'])
        self.assertEqual(len(self.s.pending()), 1)          # de-duplicated
        r = self.s.apply(self.s.pending()[0]['id'])
        self.assertTrue(r['dry_run'])
        self.assertEqual(self.s.pending(), [])
        with self.assertRaises(ValueError):
            self.s.rollback('sleep', '../../etc/passwd')

    def test_camera_stage_apply(self):
        with self.assertRaises(ValueError):
            self.s.stage_camera('http://x')
        self.s.stage_camera('rtsp://u:p@192.168.1.9:554/s1')
        a = self.s.pending()[0]
        self.assertNotIn(':p@', a['reason'])
        self.assertNotIn(':p@', json.dumps(self.s.pending_public()))
        self.assertIn('v4l2:', self.s.camera())                 # not applied yet
        live = ConfigStore(self.etc, self.s.bak, allow_actions=True)
        calls = []
        r = live.apply(a['id'], runner=lambda c: (calls.append(c), type('R', (), {'returncode': 0, 'stderr': ''}))[1])
        self.assertEqual(calls, [['systemctl', 'restart', 'babycare-go2rtc']])
        self.assertEqual(self.s.camera(), 'rtsp://u:p@192.168.1.9:554/s1')
        self.assertIn('pixy_h264', open(os.path.join(self.etc, 'go2rtc.yaml')).read())
        self.assertTrue(os.path.exists(r['backup']))


class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        etc = os.path.join(cls.d, 'etc')
        os.makedirs(etc)
        with open(os.path.join(etc, 'sleep.json'), 'w') as f:
            json.dump({'enabled': True, 'sleep_roi': None}, f)
        with open(os.path.join(etc, 'go2rtc.yaml'), 'w') as f:
            f.write(GO2RTC)
        args = server.build_args(['--host', '127.0.0.1', '--port', '0', '--etc', etc,
                                  '--secret', os.path.join(cls.d, 'panel.secret'),
                                  '--backup-dir', os.path.join(cls.d, 'bak'), '--db', os.path.join(cls.d, 'f', 'f.db'),
                                  '--embed-model', HBM, '--detect-model', YUNET])
        cls.panel = server.Panel(args)
        cls.srv = ThreadingHTTPServer(('127.0.0.1', 0), server.make_handler(cls.panel))
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = 'http://127.0.0.1:%d' % cls.srv.server_address[1]
        cls.pw = open(os.path.join(cls.d, 'panel.secret')).read().strip()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        shutil.rmtree(cls.d)

    def setUp(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.csrf = ''

    def call(self, m, path, body=None, raw=None, csrf=True):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.base + path, data=data, method=m,
                                     headers={'X-CSRF': self.csrf if csrf else 'x', 'Content-Type': 'application/json'})
        try:
            with self.op.open(req) as r:
                b = r.read()
                return r.status, (json.loads(b) if r.headers['Content-Type'].startswith('application/json') else b)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b'{}')

    def login(self):
        st, j = self.call('POST', '/api/login', {'password': self.pw})
        self.assertEqual(st, 200)
        self.csrf = j['csrf']

    def test_secret_perm_and_auth(self):
        self.assertEqual(os.stat(os.path.join(self.d, 'panel.secret')).st_mode & 0o777, 0o600)
        self.assertEqual(self.call('GET', '/api/persons')[0], 401)
        self.assertEqual(self.call('POST', '/api/login', {'password': 'nope'})[0], 401)
        self.login()
        self.assertEqual(self.call('GET', '/api/persons')[0], 200)
        self.assertEqual(self.call('POST', '/api/persons', {'name': 'x', 'role': 'adult', 'consent': True}, csrf=False)[0], 403)
        st, j = self.call('POST', '/api/persons', {'name': 'x', 'role': 'adult'})
        self.assertEqual(st, 400)                                 # consent required
        self.assertEqual(self.call('GET', '/')[0], 200)

    def test_roi_and_cfg(self):
        self.login()
        st, j = self.call('POST', '/api/roi', {'roi': [0.1, 0.1, 0.5, 0.5]})
        self.assertEqual(st, 200, j)
        st, j = self.call('POST', '/api/camera/test', {'url': 'rtsp://127.0.0.1:1/none'})
        self.assertFalse(j['ok'])
        self.assertLess(j['ms'], 9000)
        st, j = self.call('GET', '/api/config/sleep')
        self.assertEqual(j['data']['sleep_roi'], [0.1, 0.1, 0.5, 0.5])
        self.assertTrue(j['backups'])
        st, j = self.call('GET', '/api/pending')
        self.assertTrue(j['dry_run'])
        aid = j['pending'][0]['id']
        self.assertEqual(self.call('POST', '/api/pending/%s/apply' % aid, {})[0], 400)   # no confirm
        st, r = self.call('POST', '/api/pending/%s/apply' % aid, {'confirm': 'APPLY'})
        self.assertTrue(r['dry_run'])
        self.assertEqual(self.call('GET', '/api/config/nope')[0], 400)
        st, j = self.call('GET', '/api/persons')
        self.assertFalse(j['plugin_enabled'])
        st, j = self.call('POST', '/api/faceid/toggle', {'enabled': True, 'apply_now': False})
        self.assertEqual(st, 200)
        self.assertTrue(j['enabled'])
        st, j = self.call('GET', '/api/persons')
        self.assertTrue(j['plugin_enabled'])
        st, j = self.call('POST', '/api/profiles/save', {'name': 'maternity_center', 'label': '月子中心', 'ipc_mac': 'aa:bb:cc:dd:ee:ff'})
        self.assertEqual(st, 200)
        st, j = self.call('POST', '/api/profiles/activate', {'name': 'maternity_center'})
        self.assertEqual(st, 200)
        self.assertEqual(j['active'], 'maternity_center')
        st, j = self.call('GET', '/api/profiles')
        self.assertEqual(j['active'], 'maternity_center')
        self.assertEqual(len(j['profiles']), 1)

    @unittest.skipUnless(os.path.exists(HBM) and os.path.exists(os.path.join(PUB, 'obama.jpg')), 'board models')
    def test_enroll_upload(self):
        self.login()
        st, j = self.call('POST', '/api/persons', {'name': 'O', 'role': 'parent', 'consent': True})
        pid = j['id']
        for f in ('obama.jpg', 'obama2.jpg'):
            st, r = self.call('POST', '/api/persons/%d/upload' % pid, raw=_read(os.path.join(PUB, f)))
            self.assertTrue(r['ok'], r)
        st, r = self.call('POST', '/api/persons/%d/upload' % pid, raw=b'notanimage')
        self.assertEqual(st, 400)
        st, j = self.call('GET', '/api/persons')
        p = [x for x in j['persons'] if x['id'] == pid][0]
        self.assertEqual(p['templates'], 2)
        st, b = self.call('GET', '/api/templates/%d.jpg' % p['template_list'][0]['id'])
        self.assertEqual(b[:2], b'\xff\xd8')
        import cv2
        from babycare.plugins.faceid.detect import FaceDetector, assess
        from babycare.plugins.faceid.embed import FaceEmbedder
        from babycare.plugins.faceid import DEFAULTS
        det, emb = FaceDetector(YUNET, max_side=640), FaceEmbedder(HBM)
        def feat(name):
            im = cv2.imread(os.path.join(PUB, name))
            f = det.detect(im)[0]
            return emb.embed([assess(im, f, DEFAULTS['quality'])])[0]
        self.assertEqual(self.panel.db.match(feat('obama_small.jpg'))[0], pid)
        self.assertIsNone(self.panel.db.match(feat('biden.jpg'))[0])
        self.assertEqual(self.call('DELETE', '/api/persons/%d' % pid)[0], 200)


if __name__ == '__main__':
    unittest.main()
