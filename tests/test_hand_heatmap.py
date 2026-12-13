"""Independent acceptance tests; synthetic buffers do not measure hand quality."""
import copy
import math
import unittest
from experiments.hand_heatmap import decode_heatmap


def metadata():
    return dict(valid_shape=[1,32,32,21], aligned_shape=[1,32,32,32],
                layout=0, tensor_type=8, quanti_type=1, shift=[6]*21,
                output_bytes=32768, roi=[182,12,381,185])


def put(data, row, col, channel, value):
    data[(row*32+col)*32+channel] = value % 256


class HandHeatmapTests(unittest.TestCase):
    def test_padding_and_channel_dequantization(self):
        data=bytearray(32768); m=metadata(); m['shift']=list(range(21))
        for i in range(1024):
            for c in range(21,32): data[i*32+c]=127
        for c in range(21): put(data,4,8,c,64)
        result=decode_heatmap(bytes(data),m)
        self.assertEqual(len(result['landmarks']),21)
        self.assertFalse(result['subject_verified'])
        self.assertFalse(result['semantic_quality_validated'])
        for c,p in enumerate(result['landmarks']):
            self.assertEqual(p['score'],64/2**c)
            self.assertAlmostEqual(p['x'],182+8.25*199/32)
            self.assertAlmostEqual(p['y'],12+4.25*173/32)

    def test_negative_and_zero_do_not_classify_absence(self):
        for data in [bytes([255])*32768,bytes(32768)]:
            result=decode_heatmap(data,metadata())
            self.assertNotIn('hand_present',result)
            for p in result['landmarks']:
                self.assertEqual(p['score'],0)
                self.assertEqual(p['x'],182+.25*199/32)

    def test_quarter_pixel_gradient_and_floor_roi_span(self):
        data=bytearray(32768); m=metadata(); m['roi']=[182,12,381.9,185.9]
        for c in range(21):
            for row,col,value in [(4,8,64),(3,8,10),(5,8,60),(4,7,20),(4,9,5)]:
                put(data,row,col,c,value)
        p=decode_heatmap(bytes(data),m)['landmarks'][0]
        self.assertEqual(p['x'],182+8.25*199/32)
        self.assertEqual(p['y'],12+4.75*173/32)

    def test_official_local_search_is_not_global_argmax(self):
        data=bytearray(32768)
        for c in range(21):
            put(data,0,0,c,64);put(data,7,7,c,100)
        p=decode_heatmap(bytes(data),metadata())['landmarks'][0]
        self.assertEqual(p['score'],1)
        self.assertEqual(p['x'],182+.25*199/32)

    def test_equal_peaks_keep_first_coarse_location(self):
        data=bytearray(32768)
        for c in range(21):
            put(data,4,4,c,64);put(data,8,8,c,64)
        p=decode_heatmap(bytes(data),metadata())['landmarks'][0]
        self.assertEqual(p['x'],182+4.25*199/32)

    def test_buffer_and_schema_rejection(self):
        for bad in [b'',bytes(32767),bytes(32769),bytearray(32768),None]:
            with self.subTest(buffer_type=type(bad).__name__):
                with self.assertRaises(ValueError): decode_heatmap(bad,metadata())
        for key,value in [('layout',2),('layout',False),('tensor_type',13),
                          ('quanti_type',2),('valid_shape',[1,32,32,20]),
                          ('aligned_shape',[1,32,32,20]),('aligned_shape',[1,32,32,257]),
                          ('aligned_shape',[True,32,32,32]),('output_bytes',32767),
                          ('shift',[6]*20),('shift',[6]*257),('shift',[True]*21),
                          ('shift',[32]*21),('shift',[-1]*21),('shift',None)]:
            m=metadata();m[key]=value
            with self.subTest(key=key,value=value):
                with self.assertRaises(ValueError):decode_heatmap(bytes(32768),m)

    def test_nonfinite_degenerate_extreme_roi_rejected(self):
        for roi in [[0,0,0,1],[0,0,1,0],[0,0,.2,1],[0,0,1,math.inf],
                    [math.nan,0,1,1],[False,0,1,1],[-1e308,0,1e308,1],None]:
            m=metadata();m['roi']=roi
            with self.subTest(roi=roi):
                with self.assertRaises(ValueError):decode_heatmap(bytes(32768),m)

    def test_missing_fields_and_input_not_mutated(self):
        m=metadata(); before=copy.deepcopy(m); decode_heatmap(bytes(32768),m)
        self.assertEqual(m,before)
        for key in m:
            bad=copy.deepcopy(m);del bad[key]
            with self.subTest(missing=key):
                with self.assertRaises(ValueError):decode_heatmap(bytes(32768),bad)

    def test_native_roi_range_prevents_numeric_overflow(self):
        for roi in [[0,0,1e308,1],[0,0,10**400,1],
                    [-2147483647,0,2147483647,1], [0,0,1,2147483648]]:
            m=metadata();m['roi']=roi
            with self.subTest(roi=roi):
                with self.assertRaises(ValueError):decode_heatmap(bytes(32768),m)
