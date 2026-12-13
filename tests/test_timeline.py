import unittest

from babycare.timeline import parse_snapshot, summarize


class TimelineTests(unittest.TestCase):
    def test_concurrent_partial_append_is_not_published(self):
        prefix = b'000000.mp4,0,60\n'
        pending = b'000001.mp4,60,12'
        snapshot = parse_snapshot(prefix + pending)
        self.assertEqual(len(snapshot['rows']), 1)
        self.assertEqual(snapshot['ignored_tail_bytes'], len(pending))
        completed = parse_snapshot(prefix + pending + b'0\n')
        self.assertEqual(len(completed['rows']), 2)
        self.assertNotEqual(snapshot['complete_prefix_sha256'], completed['complete_prefix_sha256'])

    def test_gap_overlap_and_union_do_not_claim_coverage(self):
        rows = parse_snapshot(b'000000.mp4,2,60\n000001.mp4,62,120\n000002.mp4,119,180\n')['rows']
        result = summarize(rows)
        self.assertEqual(result['gaps'], [{'start_s': 0.0, 'end_s': 2.0}, {'start_s': 60.0, 'end_s': 62.0}])
        self.assertEqual(result['overlaps'], [{'start_s': 119.0, 'end_s': 120.0}])
        self.assertEqual(result['metadata_union_s'], 176)
        self.assertFalse(result['decoded_coverage_validated'])
        self.assertFalse(result['wall_clock_coverage_validated'])

    def test_reject_corrupt_finalized_rows_and_path_escape(self):
        cases = [b'../000000.mp4,0,60\n', b'000000.mp4,nan,60\n', b'000000.mp4,0,inf\n',
                 b'000000.mp4,1,1\n', b'000000.mp4,-1,2\n', b'000000.mp4,0\n',
                 b'000000.mp4,0,60\n000000.mp4,60,120\n',
                 b'000000.mp4,60,120\n000001.mp4,0,60\n']
        for data in cases:
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse_snapshot(data)

    def test_empty_or_unfinished_only_is_unknown(self):
        for data in (b'', b'000000.mp4,0,'):
            result = summarize(parse_snapshot(data)['rows'])
            self.assertEqual(result['segments'], 0)
            self.assertFalse(result['decoded_coverage_validated'])


if __name__ == '__main__':
    unittest.main()
