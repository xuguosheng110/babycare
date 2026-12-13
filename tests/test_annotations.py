import copy
import unittest
from experiments.annotations import EVENTS, template, validate, validate_dataset


class AnnotationTests(unittest.TestCase):
    def setUp(self):
        self.record = template('a'*64, 2.0, 'b'*64)

    def test_unreviewed_and_reviewed_unknown_are_not_negatives(self):
        for status in ('unreviewed', 'reviewed'):
            self.record['review_status'] = status
            result = validate(self.record)
            self.assertTrue(all(seconds == 0 for seconds in result['scored_seconds'].values()))
            self.assertEqual(result['event_seconds']['cry']['unknown'], 2.0)
        self.record['review_status'] = 'unreviewed'
        self.record['spans'][0]['events']['cry'] = 'negative'
        with self.assertRaises(ValueError):
            validate(self.record)

    def test_overlapping_events_and_unknown_dimensions(self):
        self.record['review_status'] = 'reviewed'
        span = self.record['spans'][0]
        span['events'].update(cry='positive', hand_near_mouth='positive', bottle_feeding='negative')
        result = validate(self.record)
        for event in ('cry', 'hand_near_mouth', 'bottle_feeding'):
            self.assertEqual(result['scored_seconds'][event], 2.0)
        self.assertEqual(result['scored_seconds']['finger_sucking'], 0.0)

    def test_reject_gap_overlap_out_of_range_nonfinite_and_boolean_time(self):
        for start, end in ((.1, 2), (0, 3), (0, 1), (-1, 2), (0, float('nan')), (False, 2)):
            with self.subTest(start=start, end=end):
                record = copy.deepcopy(self.record)
                record['spans'][0].update(start_s=start, end_s=end)
                with self.assertRaises(ValueError):
                    validate(record)
        for start in (.9, 1.1):
            record = copy.deepcopy(self.record)
            record['spans'][0]['end_s'] = 1
            record['spans'].append({**copy.deepcopy(record['spans'][0]), 'start_s': start, 'end_s': 2})
            with self.assertRaises(ValueError):
                validate(record)

    def test_hash_duration_binding_and_missing_dimension(self):
        validate(self.record, 'a'*64, 2)
        for kwargs in ({'expected_sha256': 'c'*64}, {'expected_duration_s': 3}):
            with self.assertRaises(ValueError):
                validate(self.record, **kwargs)
        del self.record['spans'][0]['events'][EVENTS[0]]
        with self.assertRaises(ValueError):
            validate(self.record)

    def test_roi_requires_confirmed_baby_and_normalized_box(self):
        self.record['review_status'] = 'reviewed'
        span = self.record['spans'][0]
        span['baby_roi_xyxy'] = [.1, .1, .5, .5]
        with self.assertRaises(ValueError):
            validate(self.record)
        span.update(subject='baby', presence='present')
        validate(self.record)
        for roi in ([.5,.1,.1,.5], [0,0,2,1], [0,0,float('nan'),1]):
            span['baby_roi_xyxy'] = roi
            with self.assertRaises(ValueError):
                validate(self.record)

    def test_same_source_and_group_split_leakage(self):
        second = copy.deepcopy(self.record)
        with self.assertRaises(ValueError):
            validate_dataset([self.record, second])
        second['source_sha256'] = 'c'*64
        self.record['split'] = 'development'
        second['split'] = 'test'
        with self.assertRaises(ValueError):
            validate_dataset([self.record, second])
        second['split'] = 'development'
        self.assertEqual(len(validate_dataset([self.record, second])), 2)


if __name__ == '__main__':
    unittest.main()
