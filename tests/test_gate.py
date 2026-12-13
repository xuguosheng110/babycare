import os
import tempfile
import unittest

from babycare.gate.state import Gate, GateConfig, Obs, EMPTY, STILL, ACTIVE
from babycare.gate import intervals

FPS = 3.0


def run(gate, segments, t0=1000.0):
    """segments: [(seconds, healthy, persons, motion)] -> (actions, end_t)."""
    acts, t = [], t0
    for dur, healthy, persons, motion in segments:
        for _ in range(int(dur * FPS)):
            t += 1 / FPS
            acts += gate.update(Obs(t, healthy, persons, motion))
    return acts, t


def kinds(acts, k):
    return [a for a in acts if a[0] == k]


class GateTests(unittest.TestCase):
    def test_empty_to_still_to_active_and_back(self):
        g = Gate()
        acts, t = run(g, [(10, True, 0, 0.0), (5, True, 1, 0.0)])
        self.assertEqual(g.state, STILL)
        acts, t = run(g, [(8, True, 1, 0.1)], t)
        self.assertEqual(g.state, ACTIVE)
        st = kinds(acts, 'event_start')
        self.assertEqual(len(st), 1)
        acts, t = run(g, [(20, True, 1, 0.0)], t)
        self.assertEqual(g.state, STILL)
        self.assertEqual(len(kinds(acts, 'event_end')), 1)
        acts, t = run(g, [(40, True, 0, 0.0)], t)
        self.assertEqual(g.state, EMPTY)

    def test_brief_flicker_does_not_enter(self):
        g = Gate()
        acts, t = run(g, [(5, True, 0, 0), (1, True, 1, 0.2), (5, True, 0, 0)])
        self.assertEqual(g.state, EMPTY)
        self.assertEqual(kinds(acts, 'event_start'), [])

    def test_short_absence_keeps_still(self):
        g = Gate()
        _, t = run(g, [(5, True, 1, 0)])
        self.assertEqual(g.state, STILL)
        _, t = run(g, [(20, True, 0, 0)], t)     # < 30 s absent
        self.assertEqual(g.state, STILL)

    def test_unhealthy_frames_hold_state(self):
        g = Gate()
        _, t = run(g, [(5, True, 1, 0)])
        _, t = run(g, [(120, False, 0, 0)], t)   # dark camera for 2 min
        self.assertEqual(g.state, STILL)

    def test_min_active_duration(self):
        g = Gate(cfg=GateConfig(still_after_s=1.0, min_active_s=5.0))
        _, t = run(g, [(5, True, 1, 0), (3, True, 1, 0.1)])
        self.assertEqual(g.state, ACTIVE)
        entered = g.since
        acts, t = run(g, [(10, True, 1, 0)], t)
        tr = kinds(acts, 'transition')
        self.assertEqual(tr[0][2], STILL)
        self.assertGreaterEqual(tr[0][3] - entered, 5.0)

    def test_snapshot_periods(self):
        g = Gate()
        acts, t = run(g, [(1300, True, 0, 0)])
        self.assertEqual(len(kinds(acts, 'snapshot')), 3)      # t=0, 600, 1200
        acts, t = run(g, [(125, True, 1, 0)], t)
        snaps = kinds(acts, 'snapshot')
        self.assertTrue(all(s[1] == STILL for s in snaps))
        self.assertEqual(len(snaps), 3)                         # entry, +60, +120


class IntervalsTests(unittest.TestCase):
    def test_intervals_recorded(self):
        with tempfile.TemporaryDirectory() as d:
            db = intervals.connect(os.path.join(d, 'b.sqlite'))
            g = Gate()
            acts, t = run(g, [(10, True, 0, 0), (5, True, 1, 0), (8, True, 1, 0.1), (20, True, 1, 0)])
            snaps = intervals.apply(db, acts)
            self.assertTrue(snaps)
            rows = db.execute('SELECT state, duration_s, event_id FROM intervals ORDER BY interval_id').fetchall()
            self.assertEqual([r[0] for r in rows], [EMPTY, STILL, ACTIVE, STILL])
            self.assertIsNone(rows[-1][1])
            self.assertTrue(rows[2][2].startswith('act-'))
            tot = intervals.totals(db, until=t)
            self.assertAlmostEqual(sum(tot.values()), t - 1000.0 - 1 / FPS, places=3)


class MotionTests(unittest.TestCase):
    def test_motion_roi(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest('numpy')
        from babycare.gate.motion import small_gray, roi_mask, motion_score
        a = np.zeros((720, 1280, 3), np.uint8)
        b = a.copy()
        b[100:200, 100:300] = 200
        sa, sb = small_gray(a), small_gray(b)
        self.assertGreater(motion_score(sa, sb, roi_mask([(80, 80, 320, 220)], 1280, 720)), 0.3)
        self.assertEqual(motion_score(sa, sb, roi_mask([(900, 400, 1200, 700)], 1280, 720)), 0.0)


if __name__ == '__main__':
    unittest.main()
