import os
import tempfile
import unittest

import numpy as np

from babycare.plugins.faceid import DEFAULTS, build_faceid, load_faceid_config, merge
from babycare.plugins.faceid.db import FaceDB
from babycare.plugins.faceid.vote import Voter
from babycare.plugins.faceid.detect import Face, _nms
from babycare.plugins.faceid.embed import FaceEmbedder, bgr_to_nv12

try:
    import cv2  # noqa
    HAVE_CV2 = True
except ImportError:
    HAVE_CV2 = False

BPU_MODEL = os.environ.get('FACEID_HBM', '/root/faceid-poc/faceID.hbm')
YUNET = os.environ.get('FACEID_YUNET', '/root/bc-p2/models/yunet.onnx')


def unit(seed):
    v = np.random.RandomState(seed).randn(128).astype(np.float32)
    return v / np.linalg.norm(v)


class TestConfig(unittest.TestCase):
    def test_default_off(self):
        self.assertFalse(load_faceid_config('/nonexistent/faceid.json')['enabled'])
        self.assertIsNone(build_faceid(load_faceid_config('/nonexistent/faceid.json')))

    def test_broken_plugin_returns_none(self):
        cfg = merge(DEFAULTS, {'enabled': True, 'embed_model': '/nonexistent.hbm',
                               'detect_model': '/nonexistent.onnx'})
        self.assertIsNone(build_faceid(cfg))


class TestDB(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.db = FaceDB(os.path.join(self.d, 'f', 'faces.db'))

    def test_perms_and_match(self):
        self.assertEqual(os.stat(os.path.join(self.d, 'f')).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(os.path.join(self.d, 'f', 'faces.db')).st_mode & 0o777, 0o600)
        a = self.db.add_person('妈妈', 'parent', consent=True)
        b = self.db.add_person('宝宝', 'baby', consent=True)
        for s in range(3):
            self.db.add_template(a, unit(1) + 0.05 * unit(100 + s))
        self.db.add_template(b, unit(2))
        pid, role, s1, s2 = self.db.match(unit(1))
        self.assertEqual((pid, role), (a, 'parent'))
        self.assertGreater(s1, 0.9)
        self.assertEqual(self.db.match(unit(3))[0], None)  # stranger

    def test_margin_rejects_ambiguous(self):
        a = self.db.add_person('A', 'adult')
        b = self.db.add_person('B', 'adult')
        self.db.add_template(a, unit(1))
        self.db.add_template(b, unit(1) + 1e-3 * unit(9))
        self.assertIsNone(self.db.match(unit(1), 0.7, 0.03)[0])

    def test_bad_role_and_baby_refresh(self):
        with self.assertRaises(ValueError):
            self.db.add_person('x', 'dog')
        b = self.db.add_person('宝宝', 'baby')
        self.assertTrue(self.db.persons()[0]['needs_refresh'])     # no template yet
        tid = self.db.add_template(b, unit(5))
        self.assertFalse(self.db.persons()[0]['needs_refresh'])
        self.db.c.execute('UPDATE templates SET created=created-31*86400 WHERE id=?', (tid,))
        self.assertTrue(self.db.persons(30)[0]['needs_refresh'])

    def test_delete_wipe_events(self):
        a = self.db.add_person('A', 'adult')
        self.db.add_template(a, unit(1))
        self.db.add_event(100.0, 'stranger', box=(1, 2, 3, 4))
        self.db.prune_events(10, now=200.0)
        self.assertEqual(self.db.events(), [])
        self.db.delete_person(a)
        self.assertEqual(self.db.c.execute('SELECT COUNT(*) FROM templates').fetchone()[0], 0)
        self.db.add_person('B', 'adult')
        self.db.wipe()
        self.assertEqual(self.db.persons(), [])

    def test_cross_connection_hot_reload(self):
        # Reader (gate) caches empty DB first; writer (panel) inserts a template later.
        path = os.path.join(self.d, 'f', 'faces.db')
        reader = FaceDB(path)
        self.assertIsNone(reader.match(unit(7))[0])
        pid = self.db.add_person('爸爸', 'dad', consent=True)
        self.db.add_template(pid, unit(7))
        # Reader detects SQLite PRAGMA data_version change and hot-reloads immediately.
        mpid, role, sim, _ = reader.match(unit(7))
        self.assertEqual((mpid, role), (pid, 'dad'))
        self.assertGreater(sim, 0.99)


class TestVote(unittest.TestCase):
    def test_window(self):
        v = Voter(10, 3, 30)
        self.assertIsNone(v.add(0, 1))
        self.assertIsNone(v.add(1, 1))
        self.assertEqual(v.add(2, 1), 1)           # locks on 3rd hit
        self.assertIsNone(v.add(3, 1))             # held, no duplicate event

    def test_hits_expire(self):
        v = Voter(10, 3, 30)
        v.add(0, 'stranger'); v.add(5, 'stranger')
        self.assertIsNone(v.add(16, 'stranger'))   # first two fell out of the window

    def test_nms(self):
        f = [Face((0, 0, 10, 10), None, 0.9), Face((1, 1, 10, 10), None, 0.8), Face((50, 50, 60, 60), None, 0.7)]
        self.assertEqual(len(_nms(f)), 2)


class FakeBackend:
    def run(self, faces):
        out = np.zeros((len(faces), 128), np.float32)
        for i, f in enumerate(faces):
            assert f.shape == (112, 112, 3)
            out[i, int(f.mean()) % 128] = 7
        return out


@unittest.skipUnless(HAVE_CV2, 'cv2')
class TestEmbedFake(unittest.TestCase):
    def test_batch_unit_norm(self):
        e = FaceEmbedder('/dev/null', backend=FakeBackend())
        out = e.embed([np.full((112, 112, 3), i * 40, np.uint8) for i in range(3)] + [np.zeros((50, 60, 3), np.uint8)])
        self.assertEqual(out.shape, (4, 128))
        np.testing.assert_allclose(np.linalg.norm(out, axis=1), 1.0, rtol=1e-6)

    def test_nv12_size(self):
        self.assertEqual(bgr_to_nv12(np.zeros((112, 112, 3), np.uint8)).size, 112 * 112 * 3 // 2)

    def test_blur(self):
        from babycare.plugins.faceid.privacy import blur_for_cloud
        img = np.random.RandomState(0).randint(0, 255, (100, 200, 3)).astype(np.uint8)
        out = blur_for_cloud(img, [(10, 10, 50, 50), (120, 10, 170, 60)], ['parent', 'baby'])
        self.assertFalse(np.array_equal(out[15:45, 15:45], img[15:45, 15:45]))
        np.testing.assert_array_equal(out[10:60, 120:170], img[10:60, 120:170])


class FakeDet:
    def __init__(self, faces): self.faces = faces
    def detect(self, frame, boxes, head_frac): return [Face(f.box, f.kps, f.score) for f in self.faces]


@unittest.skipUnless(HAVE_CV2, 'cv2')
class TestPlugin(unittest.TestCase):
    def test_rate_limit_and_vote(self):
        from babycare.plugins.faceid.plugin import FacePlugin
        d = tempfile.mkdtemp()
        cfg = merge(DEFAULTS, {'enabled': True, 'db_path': os.path.join(d, 'x', 'f.db'),
                               'quality': {'min_side': 1, 'min_blur': 0, 'max_yaw': 10, 'min_luma': 0,
                                           'max_luma': 255, 'min_score': 0}})
        fe = unit(7)

        class E:
            def embed(self, crops): return np.stack([fe for _ in crops])
        kps = np.array([[40, 50], [70, 50], [55, 70], [42, 90], [68, 90]], np.float32)
        p = FacePlugin(cfg, detector=FakeDet([Face((30, 30, 80, 100), kps, 0.9)]), embedder=E())
        pid = p.db.add_person('爸爸', 'parent', True)
        p.db.add_template(pid, fe)
        frame = np.random.RandomState(1).randint(0, 255, (200, 200, 3)).astype(np.uint8)
        self.assertEqual(p.process(0.0, frame, []), [])          # no person -> no run
        ev = []
        for i in range(10):
            ev += p.process(i * 0.5, frame, [(0, 0, 200, 200)])
        self.assertEqual(p.stats['runs'], 5)                     # 1 fps cap
        self.assertEqual([e['kind'] for e in ev], ['known_adult'])
        self.assertEqual(p.db.events()[0]['person_id'], pid)


@unittest.skipUnless(os.path.exists(BPU_MODEL) and os.path.exists(YUNET), 'board models')
class TestBoard(unittest.TestCase):
    def test_real_models(self):
        from babycare.plugins.faceid.detect import FaceDetector
        e = FaceEmbedder(BPU_MODEL)
        rs = np.random.RandomState(0)
        x = rs.randint(0, 255, (112, 112, 3)).astype(np.uint8)
        y = rs.randint(0, 255, (112, 112, 3)).astype(np.uint8)
        a = e.embed([x, y, x])                       # batched ROI infer
        self.assertEqual(a.shape, (3, 128))
        self.assertAlmostEqual(float(a[0] @ a[2]), 1.0, places=4)   # same input, same slot-independent output
        single = e.embed([y])[0]
        self.assertAlmostEqual(float(single @ a[1]), 1.0, places=4)
        self.assertLess(float(a[0] @ a[1]), 0.999)
        FaceDetector(YUNET).detect(np.zeros((360, 640, 3), np.uint8))


if __name__ == '__main__':
    unittest.main()
