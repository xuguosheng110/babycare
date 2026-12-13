import json
import os
import tempfile
import threading
import time
import unittest
from urllib import request, parse, error

from babycare import feedback as fb
from babycare import feedback_ui


class FeedbackUiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, 'f.sqlite')
        db = fb.connect(self.db)
        fb.add_event(db, 'e1', 'cry', time.time() - 10, score=0.4)
        fb.attach_clip(db, 'e1', 'clips/e1.mp4', time.time() - 20, time.time())
        db.commit()
        db.close()
        feedback_ui.Handler.db_path = self.db
        feedback_ui.Handler.data_root = self.tmp.name
        feedback_ui.Handler.bundle_dir = os.path.join(self.tmp.name, 'diag')
        os.makedirs(feedback_ui.Handler.bundle_dir)
        self.httpd = feedback_ui.ThreadingHTTPServer(('127.0.0.1', 0), feedback_ui.Handler)
        self.port = self.httpd.server_address[1]
        self.t = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.t.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.tmp.cleanup()

    def _url(self, path):
        return 'http://127.0.0.1:%d%s' % (self.port, path)

    def test_mark_and_stats(self):
        page = request.urlopen(self._url('/')).read().decode()
        self.assertIn('e1', page)
        data = parse.urlencode({'event_id': 'e1', 'verdict': 'false_positive', 'note': 'TV'}).encode()
        req = request.Request(self._url('/mark'), data=data, method='POST')
        try:
            request.urlopen(req)
        except error.HTTPError as e:
            self.assertEqual(e.code, 303)
        stats = json.loads(request.urlopen(self._url('/stats')).read())
        self.assertEqual(stats['cry']['false_positive'], 1)

    def test_diag_download(self):
        data = parse.urlencode({}).encode()
        req = request.Request(self._url('/diag'), data=data, method='POST')
        resp = request.urlopen(req)
        self.assertEqual(resp.headers.get('Content-Type'), 'application/gzip')
        self.assertGreater(len(resp.read()), 50)


if __name__ == '__main__':
    unittest.main()
