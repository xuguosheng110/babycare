import io
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from experiments.pts_replay import make_packet, read_packet, select_frames


class PtsReplayTests(unittest.TestCase):
    def test_real_pts_sampling_and_gaps(self):
        rows = select_frames([2.,2.1,2.2,2.4,3.2],5,2)
        self.assertEqual([r['source_index'] for r in rows],[0,2,3,4])
        self.assertEqual([r['slot'] for r in rows],[0,1,2,6])
        self.assertEqual(rows[-1]['source_pts_s'],3.2)

    def test_duplicate_reversed_and_missing_pts_fail(self):
        for stamps in ([0.,0.],[1.,0.],[0.,math.nan]):
            with self.assertRaises(ValueError): select_frames(stamps,3,1)

    def test_truncation_and_tampering_fail(self):
        payload = b'123456'
        h = {'schema_version':1,'pixel_format':'bgr24','width':2,'height':1,'fps':5,
             'frames':[{'source_pts_s':0.,'slot':0}],
             'payload_sha256':hashlib.sha256(payload).hexdigest()}
        head=json.dumps(h).encode()+b'\n'
        self.assertEqual(read_packet(io.BytesIO(head+payload))[1],payload)
        for data in (payload[:-1],b'123457'):
            with self.assertRaises(ValueError):read_packet(io.BytesIO(head+data))

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
    def test_decoded_frames_match_timestamp_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'synthetic.mp4'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=64x48:rate=20',
                            '-t','2','-c:v','libx264','-threads','1',str(source)],check=True)
            for fps in (3,5):
                h,raw=read_packet(io.BytesIO(make_packet(source,fps,2)))
                self.assertEqual(len(h['frames']),fps*2)
                self.assertEqual(len(raw),64*48*3*fps*2)
                self.assertEqual([r['slot'] for r in h['frames']],list(range(fps*2)))
            h,_=read_packet(io.BytesIO(make_packet(source,5,3)))
            self.assertEqual(h['expected_sample_slots'],15)
            self.assertEqual(len(h['frames']),10)  # Short input is not full requested coverage.


if __name__ == '__main__':unittest.main()
