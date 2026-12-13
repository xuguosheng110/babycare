import unittest

from experiments.cpu_baseline import compare_boxes


def box(label, coordinates, score=0.8):
    return {"label": label, "xyxy": coordinates, "score": score}


class AdjacentComparisonTests(unittest.TestCase):
    def test_matches_once_when_candidates_overlap(self):
        previous = [box("person", [0, 0, 10, 10])]
        current = [box("person", [0, 0, 10, 10]), box("person", [1, 0, 11, 10])]
        result = compare_boxes(previous, current)
        self.assertEqual(len(result["matches"]), 1)
        self.assertEqual(result["matches"][0]["current_index"], 0)
        self.assertEqual(result["unmatched_current"], 1)

    def test_class_and_location_must_match(self):
        result = compare_boxes([box("person", [0, 0, 10, 10])],
            [box("bottle", [0, 0, 10, 10]), box("person", [100, 100, 110, 110])])
        self.assertEqual(result["matches"], [])
        self.assertEqual(result["unmatched_previous"], 1)

    def test_reports_displacement_and_confidence_without_absence_decision(self):
        result = compare_boxes([box("person", [0, 0, 10, 10])],
            [box("person", [2, 1, 12, 11], 0.6)])
        self.assertEqual(result["matches"][0]["center_delta_px"], [2, 1])
        self.assertAlmostEqual(result["matches"][0]["score_delta"], -0.2)
        missing = compare_boxes([box("person", [0, 0, 10, 10])], [])
        self.assertEqual(missing, {"matches": [], "unmatched_previous": 1, "unmatched_current": 0})


if __name__ == "__main__":
    unittest.main()
