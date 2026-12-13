import unittest
from array import array

from babycare.audio.continuity import GapTracker, summarize
from babycare.audio.ring import PcmRing

RATE = 48000
PERIOD = 960  # 20 ms


def feed(tracker, reads, t0=100.0, jitter=None, drop_at=None, drop_samples=0, xrun_at=None):
    """Simulate driver reads; samples dropped at read index ``drop_at`` never arrive."""
    produced = 0
    for i in range(reads):
        if i == drop_at:
            produced += drop_samples
        produced += PERIOD
        ts = t0 + produced / RATE + (jitter[i % len(jitter)] if jitter else 0.0)
        tracker.offer(PERIOD, 0, ts, xrun=(i == xrun_at))
    tracker.flush()


class GapTrackerTests(unittest.TestCase):
    def test_clean_stream_has_no_gaps(self):
        t = GapTracker(RATE)
        feed(t, 3000, jitter=[0.0, 0.004, -0.003, 0.002])
        self.assertEqual(t.gaps, [])
        self.assertEqual(t.virtual, 3000 * PERIOD)
        self.assertLess(t.max_jitter, 0.02)

    def test_gap_within_tolerance_is_not_reported(self):
        t = GapTracker(RATE)
        feed(t, 100, drop_at=50, drop_samples=int(0.019 * RATE))
        self.assertEqual(t.gaps, [])

    def test_gap_over_tolerance_is_sized(self):
        t = GapTracker(RATE)
        feed(t, 100, drop_at=50, drop_samples=int(0.25 * RATE))
        self.assertEqual(len(t.gaps), 1)
        start, missing, reason = t.gaps[0]
        self.assertEqual(start, 50 * PERIOD)
        self.assertAlmostEqual(missing / RATE, 0.25, delta=0.001)
        self.assertEqual(reason, 'clock')
        self.assertEqual(t.virtual, 100 * PERIOD + missing)

    def test_single_read_spike_is_transient_not_gap(self):
        t = GapTracker(RATE)
        spikes = [0.0] * 50
        spikes[20] = 0.035
        feed(t, 50, jitter=spikes)
        self.assertEqual(t.gaps, [])
        self.assertEqual(t.transients, 1)
        self.assertEqual(t.virtual, 50 * PERIOD)

    def test_commits_preserve_order_and_payload(self):
        t = GapTracker(RATE)
        out = []
        produced = 0
        for i in range(10):
            if i == 5:
                produced += int(0.1 * RATE)
            produced += PERIOD
            out += t.offer(PERIOD, 0, produced / RATE, payload=i)
        out += t.flush()
        self.assertEqual([p for _, _, p in out], list(range(10)))
        self.assertEqual([m > 0 for m, _, _ in out].index(True), 5)

    def test_xrun_without_clock_jump_still_splits(self):
        t = GapTracker(RATE)
        feed(t, 10, xrun_at=5)
        self.assertEqual([g[2] for g in t.gaps], ['xrun-unsized'])

    def test_slow_drift_is_tracked_not_reported(self):
        t = GapTracker(RATE)
        produced = 0
        for i in range(30000):  # 10 minutes, 100 ppm drift = 60 ms total
            produced += PERIOD
            ts = 5.0 + produced / RATE * (1 + 100e-6)
            t.offer(PERIOD, 0, ts)
        t.flush()
        self.assertEqual(t.gaps, [])

    def test_avail_is_part_of_position(self):
        t = GapTracker(RATE)
        t.offer(PERIOD, 480, 1.0 + (PERIOD + 480) / RATE)
        t.offer(PERIOD, 0, 1.0 + (2 * PERIOD) / RATE)
        self.assertEqual(t.gaps, [])

    def test_invalid_input(self):
        with self.assertRaises(ValueError):
            GapTracker(0)
        with self.assertRaises(ValueError):
            GapTracker(RATE).offer(-1, 0, 0.0)


class SummaryTests(unittest.TestCase):
    def test_usable_window_ratio(self):
        window = 10 * RATE
        gaps = [(window * 2 + 5, 960, 'clock'), (window * 5 - 10, 960, 'clock')]
        s = summarize(gaps, window * 10, RATE)
        self.assertEqual(s['windows_total'], 10)
        self.assertEqual(s['windows_usable'], 7)  # gap 2 straddles windows 4 and 5
        self.assertEqual(s['gap_count'], 2)
        self.assertEqual(s['max_gap_ms'], 20.0)

    def test_no_gaps(self):
        s = summarize([], 35 * RATE, RATE)
        self.assertEqual((s['windows_total'], s['windows_usable'], s['usable_window_ratio']), (3, 3, 1.0))


class RingTests(unittest.TestCase):
    def test_window_wraps_and_matches(self):
        r = PcmRing(10)
        r.write(array('h', range(7)))
        r.write(array('h', range(7, 15)))
        self.assertEqual(list(r.window(5)), [10, 11, 12, 13, 14])
        self.assertEqual(list(r.window(10)), list(range(5, 15)))
        self.assertIsNone(r.window(11))

    def test_gap_blocks_spanning_windows(self):
        r = PcmRing(100)
        r.write(array('h', [1] * 30))
        r.write(array('h', [2] * 20), missing_before=5)
        self.assertEqual(r.end, 55)
        self.assertEqual(list(r.window(20)), [2] * 20)
        self.assertIsNone(r.window(21))
        self.assertEqual(list(r.window(10, end=30)), [1] * 10)  # pre-gap data still addressable
        self.assertEqual(r.contiguous_samples(), 20)

    def test_bytes_input_and_oversized_write(self):
        r = PcmRing(4)
        r.write(array('h', range(10)).tobytes())
        self.assertEqual(list(r.window(4)), [6, 7, 8, 9])
        self.assertIsNone(r.window(2, end=5))


if __name__ == '__main__':
    unittest.main()
