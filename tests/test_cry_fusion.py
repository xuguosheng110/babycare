import math
import unittest
from experiments.cry_fusion import AudioEvidence, VisualEvidence, CryFusion


def audio(t, score=.7, valid=True):
    return AudioEvidence(str(t), t, score, valid)


def visual(t, **changes):
    fields = dict(observation_id=str(t), end_s=t, pattern_supported=True, valid=True,
                  subject_verified=True, support_duration_s=.8, profile_version="synthetic-fixture",
                  camera_stable=True, roi_valid=True)
    fields.update(changes)
    return VisualEvidence(**fields)


class CryFusionTests(unittest.TestCase):
    def test_strong_audio_does_not_wait_for_visible_motion(self):
        f = CryFusion()
        f.observe(audio(.975))
        self.assertEqual(f.observe(audio(1.455))["decision"], "audio_cry_candidate")

    def test_weak_audio_can_use_paired_visual_evidence(self):
        f = CryFusion()
        f.observe(audio(.975, .25), visual(.975))
        result = f.observe(audio(1.455, .25), visual(1.455))
        self.assertEqual(result["decision"], "av_cry_candidate")
        self.assertEqual(result["source_identity"], "unconfirmed")

    def test_visual_only_is_not_confirmed_cry(self):
        f = CryFusion()
        self.assertEqual(f.observe(audio(.975, None, False), visual(.975))["decision"], "visual_review")
        self.assertEqual(f.observe(audio(1.455, None, False))["decision"], "unknown")

    def test_occlusion_future_stale_and_unverified_subject_do_not_boost(self):
        for fields in [dict(valid=False), dict(subject_verified=False), dict(end_s=9),
                       dict(end_s=0), dict(profile_version=""), dict(support_duration_s=.1)]:
            f = CryFusion()
            f.observe(audio(.975, .25), visual(.975))
            result = f.observe(audio(1.455, .25), visual(1.455, **fields))
            self.assertEqual(result["decision"], "no_candidate")

    def test_gaps_and_invalid_audio_break_continuity(self):
        f = CryFusion()
        f.observe(audio(.975))
        self.assertEqual(f.observe(audio(3))["decision"], "no_candidate")
        self.assertEqual(f.observe(audio(3.48, .9, False))["decision"], "unknown")
        self.assertEqual(f.observe(audio(3.96))["decision"], "no_candidate")

    def test_duplicate_observations_cannot_build_support(self):
        f = CryFusion()
        f.observe(audio(.975))
        with self.assertRaises(ValueError):
            f.observe(audio(.975))
        f = CryFusion()
        f.observe(audio(.975, .25), visual(.975, observation_id="same"))
        result = f.observe(audio(1.455, .25), visual(1.455, observation_id="same"))
        self.assertEqual(result["decision"], "no_candidate")

    def test_invalid_score_is_not_normal(self):
        for score in [math.nan, math.inf, -1, 2]:
            with self.assertRaises(ValueError):
                CryFusion().observe(audio(.975, score))

    def test_policy_version_incremented(self):
        result = CryFusion().observe(audio(.975))
        self.assertEqual(result["policy_version"], "cry-fusion-experimental-v0.2")

    def test_camera_or_roi_false_none_or_truthy_impostor_does_not_boost(self):
        bad = [dict(camera_stable=False), dict(roi_valid=False),
               dict(camera_stable=None), dict(roi_valid=None),
               dict(camera_stable=1), dict(roi_valid="yes")]
        for fields in bad:
            f = CryFusion()
            f.observe(audio(.975, .25), visual(.975))
            result = f.observe(audio(1.455, .25), visual(1.455, **fields))
            self.assertFalse(result["visual_usable"], fields)
            self.assertEqual(result["decision"], "no_candidate", fields)

    def test_omitted_camera_fields_fail_closed_like_legacy_geometry_adapter(self):
        legacy = VisualEvidence(observation_id="legacy", end_s=.975, pattern_supported=True,
                                valid=True, subject_verified=True, support_duration_s=.8,
                                profile_version="synthetic-fixture")
        f = CryFusion()
        result = f.observe(audio(.975, .25), legacy)
        self.assertFalse(result["visual_usable"])
        self.assertEqual(result["decision"], "no_candidate")

    def test_camera_movement_resets_and_recovery_needs_two_new_windows(self):
        f = CryFusion()
        f.observe(audio(.975, .25), visual(.975))
        moving = f.observe(audio(1.455, .25), visual(1.455, camera_stable=False))
        self.assertEqual(moving["decision"], "no_candidate")
        self.assertEqual(moving["av_windows"], 0)
        first_back = f.observe(audio(1.935, .25), visual(1.935))
        self.assertEqual(first_back["decision"], "no_candidate")
        self.assertEqual(first_back["av_windows"], 1)
        second_back = f.observe(audio(2.415, .25), visual(2.415))
        self.assertEqual(second_back["decision"], "av_cry_candidate")
        self.assertEqual(second_back["av_windows"], 2)

    def test_invalid_roi_resets_and_recovery_needs_two_new_windows(self):
        f = CryFusion()
        f.observe(audio(.975, .25), visual(.975))
        broken = f.observe(audio(1.455, .25), visual(1.455, roi_valid=False))
        self.assertEqual(broken["decision"], "no_candidate")
        self.assertEqual(broken["av_windows"], 0)
        first_back = f.observe(audio(1.935, .25), visual(1.935))
        self.assertEqual(first_back["decision"], "no_candidate")
        second_back = f.observe(audio(2.415, .25), visual(2.415))
        self.assertEqual(second_back["decision"], "av_cry_candidate")

    def test_strong_audio_stays_independent_of_camera_health(self):
        f = CryFusion()
        f.observe(audio(.975), visual(.975, camera_stable=False, roi_valid=False))
        result = f.observe(audio(1.455), visual(1.455, camera_stable=False, roi_valid=False))
        self.assertEqual(result["decision"], "audio_cry_candidate")
        self.assertFalse(result["visual_usable"])

    def test_missing_audio_with_bad_visual_is_unknown(self):
        f = CryFusion()
        result = f.observe(audio(.975, None, False), visual(.975, camera_stable=False))
        self.assertEqual(result["decision"], "unknown")
        result = f.observe(audio(1.455, None, False), visual(1.455, roi_valid=None))
        self.assertEqual(result["decision"], "unknown")
