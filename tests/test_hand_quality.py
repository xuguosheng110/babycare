import unittest
from experiments.hand_quality import inspect_hands


class HandQualityTests(unittest.TestCase):
    def setUp(self):
        self.points = [[.1+i*.01,.2+i*.02,-.01] for i in range(21)]

    def inspect(self, points=None, world=None, categories=None):
        return inspect_hands([self.points if points is None else points],
                             [self.points if world is None else world],
                             [[('Left',.9)] if categories is None else categories])

    def test_geometry_never_confirms_identity_contact_or_sucking(self):
        result = self.inspect()
        self.assertEqual(result['geometry_usable_count'],1)
        self.assertFalse(result['subject_verified'])
        self.assertEqual(result['hand_mouth_contact'],'unknown')
        self.assertEqual(result['finger_sucking'],'unknown')

    def test_missing_and_mismatched_outputs(self):
        self.assertEqual(inspect_hands([],[],[])['geometry_reasons'],['no_hand'])
        self.assertEqual(inspect_hands([self.points],[],[])['geometry_reasons'],['mismatched_outputs'])
        self.assertEqual(inspect_hands([],[self.points],[])['geometry_reasons'],['mismatched_outputs'])

    def test_invalid_shape_nonfinite_degenerate_and_bounds(self):
        cases = [(self.points[:-1],'invalid_dimensions'),([[.2,.2,0]]*21,'degenerate_geometry'),
                 ([[float('nan'),.2,0]]*21,'nonfinite_geometry'),([[2,.2,0]]*21,'out_of_frame')]
        for points,reason in cases:
            self.assertEqual(self.inspect(points=points)['geometry_reasons'],[reason])
        self.assertEqual(self.inspect(world=[[.1,float('inf'),0]]*21)['geometry_reasons'],['nonfinite_geometry'])

    def test_invalid_handedness_is_not_valid_geometry(self):
        for categories in ([], [('Unknown',.5)], [('Right',float('nan'))], [('Left',1.1)]):
            self.assertEqual(self.inspect(categories=categories)['geometry_reasons'],['invalid_handedness'])


if __name__ == '__main__':
    unittest.main()
