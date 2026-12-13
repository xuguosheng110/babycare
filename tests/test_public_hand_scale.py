"""Synthetic pixel/geometry checks. No models, media, ROS or hardware."""
import math
import unittest
from experiments.x5_auto_hand_probe import transform_public_nv12, inverse_public_point
W,H=960,544
SIZE=W*H*3//2
class PublicHandScaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        y=bytes((x+3*r)%256 for r in range(H) for x in range(W))
        uv=bytes(v for r in range(H//2) for x in range(W//2) for v in ((x+5*r)%256,(7*x+r+101)%256))
        cls.original=y+uv
        cls.scaled=transform_public_nv12(cls.original,"three-quarter")
    def test_native_bytes_identical(self):
        self.assertEqual(transform_public_nv12(self.original,"native"),self.original)
    def test_exact_size(self):
        self.assertIsInstance(self.scaled,bytes)
        self.assertEqual(len(self.scaled),SIZE)
    def test_luma_samples_and_padding(self):
        for y in (0,67,68,69,75,100,200,474,475,476,543):
            for x in (0,119,120,121,123,130,400,838,839,840,959):
                expected=self.original[((y-68)*4//3)*W+(x-120)*4//3] if 120<=x<840 and 68<=y<476 else 128
                self.assertEqual(self.scaled[y*W+x],expected,(x,y))
    def test_uv_pair_samples_and_padding(self):
        for y in (0,33,34,35,67,100,236,237,238,271):
            for x in (0,59,60,61,62,130,418,419,420,479):
                k=W*H+y*W+2*x
                if 60<=x<420 and 34<=y<238:
                    s=W*H+((y-34)*4//3)*W+2*((x-60)*4//3)
                    expected=self.original[s:s+2]
                else:expected=bytes([128,128])
                self.assertEqual(self.scaled[k:k+2],expected,(x,y))
    def test_gray_unchanged_by_padding_or_scale(self):
        gray=bytes([128])*SIZE
        self.assertEqual(transform_public_nv12(gray,"three-quarter"),gray)
    def test_invalid_input_size_or_mode(self):
        for mode,data in (("invalid",self.original),("native",b""),("three-quarter",self.original[:-1]),("native",self.original+b"x")):
            with self.subTest(mode=mode,length=len(data)):
                with self.assertRaises(ValueError):transform_public_nv12(data,mode)
    def test_inverse_continuous_roundtrip(self):
        for x,y in ((0,0),(1,1),(250.25,300.125),(959.999,543.999)):
            a,b=inverse_public_point(120+.75*x,68+.75*y,"three-quarter")
            self.assertAlmostEqual(a,x);self.assertAlmostEqual(b,y)
            self.assertEqual(inverse_public_point(x,y,"native"),(float(x),float(y)))
    def test_padding_and_outside_is_unknown(self):
        for x,y in ((119.999,68),(120,67.999),(840,100),(200,476),(-1,0),(960,544)):
            self.assertIsNone(inverse_public_point(x,y,"three-quarter"))
        for x,y in ((-1,0),(0,-1),(960,0),(0,544)):
            self.assertIsNone(inverse_public_point(x,y,"native"))
    def test_invalid_coordinates_do_not_become_evidence(self):
        for bad in (True,False,None,"100",math.nan,math.inf,-math.inf,10**400,[],{}):
            for x,y in ((bad,68),(120,bad)):
                with self.subTest(x=x,y=y):
                    with self.assertRaises(ValueError):inverse_public_point(x,y,"three-quarter")
        with self.assertRaises(ValueError):inverse_public_point(0,0,"invalid")
if __name__=="__main__":unittest.main()
