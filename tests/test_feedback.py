import unittest

from babycare import feedback as fb


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.db = fb.connect(':memory:')
        for i, kind in enumerate(['cry', 'cry', 'cry', 'enter']):
            fb.add_event(self.db, 'e%d' % i, kind, 1000.0 + i, now=0)
            self.db.execute('INSERT INTO event_clips VALUES (?,?,?,?,0)',
                            ('e%d' % i, 'clips/e%d.mp4' % i, 990.0 + i, 1010.0 + i))

    def test_marking_pins_clips_and_latest_verdict_wins(self):
        fb.mark(self.db, 'e0', 'false_positive', note='TV', now=1)
        fb.mark(self.db, 'e0', 'correct', now=2)
        fb.mark(self.db, 'e1', 'false_positive', now=3)
        self.assertEqual([r[0] for r in fb.pinned_clips(self.db)], ['e0', 'e1'])
        s = fb.stats(self.db)['cry']
        self.assertEqual((s['correct'], s['false_positive']), (1, 1))
        self.assertEqual(s['false_positive_rate'], 0.5)

    def test_missed_events_affect_recall_not_fp_rate(self):
        fb.add_event(self.db, 'm1', 'cry', 2000.0, source='reviewer', now=0)
        fb.mark(self.db, 'm1', 'missed')
        fb.mark(self.db, 'e2', 'correct')
        s = fb.stats(self.db)['cry']
        self.assertEqual(s['false_positive_rate'], 0.0)
        self.assertEqual(s['recall'], 0.5)

    def test_invalid_input(self):
        with self.assertRaises(ValueError):
            fb.mark(self.db, 'e0', 'maybe')
        with self.assertRaises(KeyError):
            fb.mark(self.db, 'nope', 'correct')

    def test_list_recent_and_missed(self):
        recent = fb.list_recent(self.db, limit=2)
        self.assertEqual(len(recent), 2)
        self.assertEqual(recent[0]['event_id'], 'e3')
        fb.report_missed(self.db, 'm2', 'cry', 3000.0, note='heard cry', now=9)
        self.assertEqual(fb.stats(self.db)['cry']['missed'], 1)
        self.assertEqual(fb.list_recent(self.db, 10)[0]['verdict'], 'missed')


if __name__ == '__main__':
    unittest.main()
