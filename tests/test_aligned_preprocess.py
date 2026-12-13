import importlib.util
import unittest
from experiments.aligned_preprocess import geometry,prepare,restore_box


class AlignmentTests(unittest.TestCase):
    def test_geometry_restores_non_square_box(self):
        self.assertEqual(geometry(640,360)['top'],140)
        self.assertEqual(restore_box([10,160,90,240],640,360),[10,20,90,100])
        g=geometry(360,640)
        self.assertEqual(g['left'],140)

    def test_boxes_in_padding_are_clamped_like_upstream(self):
        self.assertEqual(restore_box([-10,100,660,540],640,360),[0,0,640,360])

    @unittest.skipUnless(importlib.util.find_spec('cv2') and importlib.util.find_spec('numpy'),'Optional ML environment')
    def test_nv12_chroma_order_and_padding_are_explicit(self):
        import cv2
        import numpy as np
        source=np.zeros((4,8,3),np.uint8);source[:,:,2]=255
        padded,nv12=prepare(source,size=8)
        decoded,_=prepare(source,size=8,roundtrip=True)
        self.assertTrue(np.all(padded[0]==127))
        self.assertEqual(nv12.size,8*8*3//2)
        self.assertGreater(int(decoded[3,3,2]),240)
        self.assertLess(int(decoded[3,3,0]),10)
        self.assertTrue(np.array_equal(decoded,cv2.cvtColor(nv12.reshape(12,8),cv2.COLOR_YUV2BGR_NV12)))

    @unittest.skipUnless(importlib.util.find_spec('cv2') and importlib.util.find_spec('numpy'),'Optional ML environment')
    def test_padding_control_does_not_change_content(self):
        import numpy as np
        source=np.full((4,8,3),70,np.uint8)
        a,_=prepare(source,padding=114,size=8)
        b,_=prepare(source,padding=127,size=8)
        self.assertTrue(np.array_equal(a[2:6],b[2:6]))
        self.assertTrue(np.all(a[0]==114))
        self.assertTrue(np.all(b[0]==127))


if __name__=='__main__':unittest.main()
