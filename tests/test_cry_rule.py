import unittest

from babycare.audio.cry_rule import CryRule


class CryRuleTests(unittest.TestCase):
    def test_k_of_n(self):
        r = CryRule(0.3, 3, 4, refractory_s=30, hop_s=0.5)
        out = [r.update(s) for s in [0.5, 0.1, 0.5, 0.1, 0.5, 0.5]]
        self.assertEqual(out, [False, False, False, False, False, True])

    def test_single_spike_never_fires_and_refractory(self):
        r = CryRule(0.3, 2, 3, refractory_s=2, hop_s=0.5)
        self.assertFalse(any(r.update(s) for s in [0.9, 0.0, 0.0, 0.9, 0.0, 0.0]))
        fired = [r.update(0.9) for _ in range(8)]
        self.assertEqual(fired, [False, True, False, False, False, True, False, False])

    def test_reset_on_gap(self):
        r = CryRule(0.3, 2, 2)
        r.update(0.9)
        r.reset()
        self.assertFalse(r.update(0.9))
        self.assertTrue(r.update(0.9))


if __name__ == '__main__':
    unittest.main()
