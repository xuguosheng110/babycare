"""Independent exact-pixel controls for optional NumPy preprocessing."""
import random
import unittest
from unittest.mock import patch
from experiments import x5_auto_hand_probe as m

class NumpyHandScaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng=random.Random(20261009)
        cls.random_bytes=bytes(rng.getrandbits(8) for _ in range(783360))
        cls.pattern=bytes((i*7+i//960)%256 for i in range(783360))
    def test_native_is_exact_passthrough(self):
        self.assertEqual(m.transform_public_nv12_numpy(self.random_bytes,"native"),self.random_bytes)
    def test_all_random_pixels_match_reference(self):
        actual=m.transform_public_nv12_numpy(self.random_bytes,"three-quarter")
        self.assertIsInstance(actual,bytes)
        self.assertEqual(actual,m.transform_public_nv12(self.random_bytes,"three-quarter"))
    def test_pattern_and_chroma_match_reference(self):
        self.assertEqual(m.transform_public_nv12_numpy(self.pattern,"three-quarter"),m.transform_public_nv12(self.pattern,"three-quarter"))
    def test_gray_and_mutable_input_are_unchanged(self):
        original=bytearray([128])*783360
        self.assertEqual(m.transform_public_nv12_numpy(original,"three-quarter"),bytes(original))
        self.assertEqual(original,bytearray([128])*783360)
    def test_invalid_input_rejected(self):
        for data,mode in ((b"","native"),(self.pattern[:-1],"three-quarter"),(self.pattern+b"x","three-quarter"),(None,"three-quarter"),([128]*783360,"three-quarter"),(self.pattern,"invalid")):
            with self.subTest(length=len(data) if data is not None else None,mode=mode):
                with self.assertRaises(ValueError):m.transform_public_nv12_numpy(data,mode)
    def test_legacy_defaults_remain_unchanged(self):
        with patch("sys.argv",["probe","--output","unused"]):a=m.parse_args()
        self.assertEqual(a.resize_backend,"reference");self.assertFalse(a.transform_each_frame);self.assertEqual(a.cycles,1)
    def test_explicit_bounded_options(self):
        with patch("sys.argv",["probe","--output","unused","--resize-backend","numpy","--transform-each-frame","--cycles","5","--fps","5"]):a=m.parse_args()
        self.assertEqual(a.resize_backend,"numpy");self.assertTrue(a.transform_each_frame);self.assertEqual(a.cycles,5)
if __name__=="__main__":unittest.main()
