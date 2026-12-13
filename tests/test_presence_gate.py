"""Independent synthetic acceptance; no infant accuracy or recording authority."""
import math
import unittest
from dataclasses import replace
from experiments.presence_gate import PresenceEvidence as E, PresenceGate as G


def evidence(t, label="present", **kw):
    return E(t, label, **(dict(frame_healthy=True, camera_stable=True, roi_valid=True,
                              subject_verified=True, absence_verified=True) | kw))


def feed(g, label, start, seconds, fps):
    return [g.update(evidence(start+i/fps, label)) for i in range(round(seconds*fps)+1)]


class PresenceGateTests(unittest.TestCase):
    def assert_keep(self, result):
        self.assertFalse(result.production_enabled)
        self.assertEqual(result.recording_action, "keep")
        self.assertEqual(result.rule_version, "presence-gate-experimental-v0.1")

    def test_elapsed_time_at_three_and_five_fps(self):
        for fps in (3, 5):
            for label, duration in (("present", 2), ("absent", 10)):
                with self.subTest(fps=fps, label=label):
                    out=feed(G(), label, 100, duration, fps)
                    self.assertTrue(all(x.state=="unknown" for x in out[:-1]))
                    self.assertEqual(out[-1].state, label)
                    self.assertEqual(out[-1].evidence_since_s, 100)
                    self.assertAlmostEqual(out[-1].confirmed_at_s, 100+duration)
                    for x in out: self.assert_keep(x)

    def test_confirmed_time_is_not_rewritten(self):
        g=G(); feed(g,"present",0,2,5)
        r=g.update(evidence(2.2)); self.assertEqual((r.state,r.evidence_since_s,r.confirmed_at_s), ("present",0,2))

    def test_opposite_evidence_immediately_unknown(self):
        g=G(); feed(g,"present",0,2,5)
        r=g.update(evidence(2.2,"absent"))
        self.assertEqual((r.state,r.evidence_since_s,r.confirmed_at_s), ("unknown",2.2,None))
        self.assert_keep(r)
        self.assertEqual(feed(g,"absent",2.4,10,5)[-1].state,"absent")
        self.assertEqual(g.update(evidence(12.6)).state,"unknown")

    def test_missing_default_fields_fail_closed(self):
        for label in ("present","absent","unknown"):
            r=G().update(E(0,label)); self.assertEqual(r.state,"unknown")
            self.assertIsNone(r.evidence_since_s); self.assert_keep(r)

    def test_quality_and_identity_require_literal_true(self):
        for label in ("present", "absent"):
            fields=["frame_healthy","camera_stable","roi_valid", "subject_verified" if label=="present" else "absence_verified"]
            for field in fields:
                for value in (False,None,1,"true"):
                    with self.subTest(label=label,field=field,value=value):
                        r=G().update(evidence(0,label,**{field:value}))
                        self.assertEqual(r.state,"unknown"); self.assertIsNone(r.evidence_since_s)

    def test_identity_does_not_require_visible_subject_when_absent(self):
        g=G(absent_seconds=.4)
        g.update(evidence(0,"absent",subject_verified=None))
        self.assertEqual(g.update(evidence(.4,"absent",subject_verified=None)).state,"absent")
        g=G(present_seconds=.4)
        g.update(evidence(0,absence_verified=None))
        self.assertEqual(g.update(evidence(.4,absence_verified=None)).state,"present")

    def test_motion_and_occlusion_break_confirmed_and_pending(self):
        for label,duration in (("present",2),("absent",10)):
            for field in ("camera_stable","frame_healthy","roi_valid"):
                g=G(); feed(g,label,0,duration,5)
                r=g.update(evidence(duration+.2,label,**{field:False}))
                self.assertEqual(r.state,"unknown"); self.assertIsNone(r.evidence_since_s)
                r=g.update(evidence(duration+.4,label)); self.assertEqual(r.state,"unknown")
                self.assertAlmostEqual(r.evidence_since_s,duration+.4)

    def test_unknown_breaks_continuity(self):
        g=G(); feed(g,"present",0,1.8,5)
        r=g.update(evidence(2,"unknown")); self.assertIsNone(r.evidence_since_s)
        r=g.update(evidence(2.2)); self.assertEqual(r.state,"unknown"); self.assertEqual(r.evidence_since_s,2.2)

    def test_long_gap_cannot_count_as_observation(self):
        g=G(); g.update(evidence(0,"absent"))
        r=g.update(evidence(100,"absent")); self.assertEqual(r.state,"unknown"); self.assertEqual(r.evidence_since_s,100)
        self.assertIsNone(r.confirmed_at_s)

    def test_gap_limit_is_inclusive(self):
        g=G(present_seconds=1)
        g.update(evidence(0)); g.update(evidence(.5))
        self.assertEqual(g.update(evidence(1)).state,"present")
        r=g.update(evidence(1.50001)); self.assertEqual(r.state,"unknown")

    def test_invalid_timestamps_reset_and_raise(self):
        for value in (float("nan"),float("inf"),-1,True,"2",None,10**400):
            g=G(); feed(g,"present",0,2,5)
            with self.subTest(value_type=type(value).__name__):
                with self.assertRaises(ValueError): g.update(evidence(value))
                self.assertEqual(g.update(evidence(3)).state,"unknown")

    def test_duplicate_and_reversed_timestamps_reset(self):
        for value in (2,1.9):
            g=G(); feed(g,"present",0,2,5)
            with self.assertRaises(ValueError): g.update(evidence(value))
            self.assertEqual(g.update(evidence(2.2)).state,"unknown")

    def test_quality_unknown_still_enforces_time_order(self):
        g=G(); g.update(evidence(1)); g.update(evidence(1.2,camera_stable=False))
        with self.assertRaises(ValueError): g.update(evidence(1.1))

    def test_bad_object_or_label_resets(self):
        for bad in (None,{},object(),evidence(2.2,"person")):
            g=G(); feed(g,"present",0,2,5)
            with self.assertRaises(ValueError): g.update(bad)
            self.assertEqual(g.update(evidence(3)).state,"unknown")

    def test_invalid_configuration_rejected(self):
        for field in ("present_seconds","absent_seconds","max_gap_seconds"):
            for value in (0,-1,True,float("nan"),float("inf"),"2",None,10**400):
                with self.subTest(field=field,value_type=type(value).__name__):
                    with self.assertRaises(ValueError): G(**{field:value})

    def test_tiny_threshold_needs_more_than_one_observation(self):
        g=G(present_seconds=1e-10)
        self.assertEqual(g.update(evidence(0)).state,"unknown")
        self.assertEqual(g.update(evidence(1e-10)).state,"present")

    def test_order_error_has_previous_timestamp(self):
        g=G(); g.update(evidence(2))
        with self.assertRaisesRegex(ValueError, r"1.0 <= 2.0"):
            g.update(evidence(1))

    def test_explicit_reset(self):
        g=G(); feed(g,"absent",0,10,5); g.reset()
        r=g.update(evidence(0,"absent")); self.assertEqual(r.state,"unknown"); self.assertIsNone(r.confirmed_at_s)

    def test_many_frames_do_not_substitute_seconds(self):
        out=feed(G(),"present",0,1,100)
        self.assertTrue(all(x.state=="unknown" for x in out))

if __name__=="__main__": unittest.main()
