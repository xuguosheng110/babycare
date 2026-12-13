import os
import tempfile
import unittest

from babycare.capture.audio_spool import AudioChunkSpool, assemble, list_chunks
from babycare.capture.clips import ClipPlanner, select, video_discontinuities
from babycare.capture.spooler import parse_segment_csv, segmenter_command, mux_command

RATE = 48000


class PlannerTests(unittest.TestCase):
    def test_pre_post_roll(self):
        p = ClipPlanner()
        c = p.event_start(1000.0, 'e1')
        self.assertEqual(c.start, 990.0)
        p.event_end(1030.0)
        self.assertEqual(c.end, 1045.0)
        self.assertEqual(p.tick(1044.9), [])
        self.assertEqual(p.tick(1045.0), [c])
        self.assertIsNone(p.open)

    def test_event_in_post_roll_merges(self):
        p = ClipPlanner()
        c = p.event_start(1000.0, 'e1')
        p.event_end(1010.0)
        c2 = p.event_start(1020.0, 'e2')       # inside post-roll (ends 1025)
        self.assertIs(c, c2)
        self.assertIsNone(c.end)
        p.event_end(1030.0)
        self.assertEqual(c.end, 1045.0)
        self.assertEqual(c.event_ids, ['e1', 'e2'])
        p.tick(1046)
        c3 = p.event_start(1100.0, 'e3')
        self.assertIsNot(c3, c)
        self.assertEqual(c3.start, 1090.0)

    def test_max_duration_splits_into_contiguous_parts(self):
        p = ClipPlanner()
        c = p.event_start(1000.0, 'e1')        # clip starts 990
        done = p.tick(1590.0)
        self.assertEqual(done, [c])
        self.assertEqual(c.end, 1590.0)
        nxt = p.open
        self.assertEqual((nxt.part, nxt.start), (2, 1590.0))
        p.event_end(1700.0)
        self.assertEqual(nxt.end, 1715.0)
        self.assertEqual(p.tick(1715.0), [nxt])

    def test_end_capped_by_max(self):
        p = ClipPlanner()
        c = p.event_start(1000.0, 'e1')
        p.event_end(1589.0)
        self.assertEqual(c.end, 1590.0)

    def test_select_and_discontinuities(self):
        segs = [{'start': 0, 'end': 2}, {'start': 2, 'end': 4}, {'start': 9, 'end': 11}]
        self.assertEqual(len(select(segs, 3, 9.5)), 2)
        self.assertEqual(video_discontinuities(segs), [(4, 5)])


class AudioSpoolTests(unittest.TestCase):
    def test_chunks_anchor_and_gap_closes_chunk(self):
        with tempfile.TemporaryDirectory() as d:
            sp = AudioChunkSpool(d, RATE, chunk_s=1.0, retention_s=1e12, to_epoch=lambda m: m + 1000.0)
            per = 960
            t = 0.0
            for i in range(60):                     # 1.2 s
                t += per / RATE
                sp.add(b'\x01\x00' * per, t)
            t += 0.5                                 # 0.5 s gap
            for i in range(10):
                t += per / RATE
                sp.add(b'\x02\x00' * per, t, missing_before=24000 if i == 0 else 0)
            sp.flush()
            ch = list_chunks(d, RATE)
            self.assertEqual([c['samples'] for c in ch], [48000, 9600, 9600])
            self.assertAlmostEqual(ch[0]['start'], 1000.0, places=4)
            self.assertAlmostEqual(ch[2]['start'], 1000.0 + 1.2 + 0.5, places=4)
            pcm, gaps = assemble(ch, 1000.5, 1001.9, RATE)
            self.assertEqual(len(pcm), 2 * 67200)
            self.assertEqual(len(gaps), 1)
            self.assertAlmostEqual(gaps[0][0], 0.7, places=3)
            self.assertAlmostEqual(gaps[0][1], 0.5, places=3)
            self.assertEqual(pcm[2 * int(0.69 * RATE)], 1)
            self.assertEqual(pcm[2 * int(0.9 * RATE)], 0)
            self.assertEqual(pcm[2 * int(1.25 * RATE)], 2)

    def test_assemble_small_jitter_butt_joins_and_overlap_trims(self):
        chunks = [{'path': 'a', 'start': 10.0, 'end': 11.0, 'samples': RATE},
                  {'path': 'b', 'start': 11.002, 'end': 12.002, 'samples': RATE},
                  {'path': 'c', 'start': 11.990, 'end': 12.990, 'samples': RATE}]
        data = {'a': b'\x01\x00' * RATE, 'b': b'\x02\x00' * RATE, 'c': b'\x03\x00' * RATE}
        pcm, gaps = assemble(chunks, 10.0, 12.5, RATE, read=data.__getitem__)
        self.assertEqual(gaps, [])
        self.assertEqual(len(pcm), 2 * 120000)
        self.assertEqual(pcm[2 * 48000], 2)
        self.assertEqual(pcm[2 * 119999], 3)


class SpoolerHelpersTests(unittest.TestCase):
    def test_parse_csv_skips_bogus_first(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'segments.csv')
            with open(p, 'w') as f:
                f.write('v-0.ts,0.000000,100.5\nv-1.ts,100.5,102.5\nbad\n')
            segs = parse_segment_csv(p, d)
            self.assertEqual([s['name'] for s in segs], ['v-1.ts'])

    def test_commands(self):
        s = ' '.join(segmenter_command('rtsp://x/pixy_h264', '/dev/shm/v'))
        self.assertIn('-use_wallclock_as_timestamps 1', s)
        self.assertIn('-copyts', s)
        self.assertIn('-c copy', s)
        m = mux_command(['/a.ts', '/b.ts'], '/a.wav', '/o.mp4')
        self.assertIn('concat:/a.ts|/b.ts', m)




if __name__ == '__main__':
    unittest.main()
