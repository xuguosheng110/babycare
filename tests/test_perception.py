import unittest

import numpy as np

from babycare.gate.perception import Perception, DEFAULTS, _merge, kp_verdict, load_perception_config
from babycare.gate.state import Gate, GateConfig, Obs, ACTIVE, STILL, EMPTY

FPS = 3.0
W, H = 1280, 720
CHAIR = (500.0, 300.0, 700.0, 650.0)


def kpts(head=True, shoulder=True):
    k = np.zeros((17, 3), np.float32)
    if head:
        k[0, 2] = 0.9
    if shoulder:
        k[5, 2] = k[6, 2] = 0.9
    return k


def fake_pose(person_boxes):
    """pose_fn returning keypoints only for boxes in person_boxes (a mutable list)."""
    def fn(frame):
        if not person_boxes:
            return np.zeros((0, 4)), np.zeros(0), np.zeros((0, 17, 3))
        return np.array(person_boxes), np.ones(len(person_boxes)), np.stack([kpts() for _ in person_boxes])
    return fn


def cfg(**over):
    return _merge(DEFAULTS, over)


def frame(v=100, noise=0, rng=None):
    f = np.full((H, W, 3), v, np.uint8)
    if noise:
        f = np.clip(f.astype(np.int16) + rng.integers(-noise, noise + 1, f.shape), 0, 255).astype(np.uint8)
    return f


class PerceptionTests(unittest.TestCase):
    def test_kp_verdict(self):
        self.assertTrue(kp_verdict(kpts(), 0.5)[0])
        self.assertFalse(kp_verdict(kpts(head=False), 0.5)[0])
        self.assertFalse(kp_verdict(kpts(shoulder=False), 0.5)[0])

    def test_chair_without_keypoints_is_never_a_person_and_becomes_background(self):
        p = Perception(cfg(tracker={'static_after_s': 60.0}), fake_pose([]))
        f = frame()
        persons = []
        for i in range(int(120 * FPS)):
            o = p.observe(i / FPS, f, True, [CHAIR])
            persons.append(o.persons)
        self.assertEqual(max(persons), 0)
        self.assertEqual(p.stats['background_tracks'], 1)
        # re-detected after a gap: remembered as background at once
        for i in range(10):
            p.observe(200 + i / FPS, f, True, [])
        o = p.observe(210, f, True, [CHAIR])
        self.assertTrue(p.tracks[-1].background)
        self.assertEqual(o.persons, 0)

    def test_real_person_confirmed_within_seconds_and_sticky_when_head_hidden(self):
        boxes = [CHAIR]
        pose_boxes = [CHAIR]
        p = Perception(cfg(), fake_pose(pose_boxes))
        f = frame()
        seen = None
        for i in range(int(5 * FPS)):
            o = p.observe(i / FPS, f, True, boxes)
            if o.persons and seen is None:
                seen = i / FPS
        self.assertIsNotNone(seen)
        self.assertLessEqual(seen, 1.0)
        pose_boxes.clear()          # rolled over: keypoints gone, box unchanged
        for i in range(int(600 * FPS)):
            o = p.observe(5 + i / FPS, f, True, boxes)
        self.assertEqual(o.persons, 1)

    def test_box_change_reopens_verification(self):
        pose_boxes = [CHAIR]
        p = Perception(cfg(), fake_pose(pose_boxes))
        f = frame()
        for i in range(int(5 * FPS)):
            p.observe(i / FPS, f, True, [CHAIR])
        pose_boxes.clear()
        moved = (100.0, 100.0, 300.0, 400.0)   # detector jumps to a vest elsewhere
        for i in range(int(20 * FPS)):
            o = p.observe(5 + i / FPS, f, True, [moved])
        self.assertEqual(o.persons, 0)

    def test_dark_noise_is_not_motion(self):
        rng = np.random.default_rng(0)
        p = Perception(cfg(), fake_pose([CHAIR]))
        ms = [p.observe(i / FPS, frame(30, 25, rng), True, [CHAIR]).motion for i in range(int(90 * FPS))]
        self.assertLess(np.mean(ms[-60:]), GateConfig().active_on)
        v1 = Perception(cfg(lowlight={'enabled': False}), fake_pose([CHAIR]))
        ms1 = [v1.observe(i / FPS, frame(30, 25, rng), True, [CHAIR]).motion for i in range(int(30 * FPS))]
        self.assertGreater(np.mean(ms1[-30:]), GateConfig().active_on)

    def test_missing_config_disables(self):
        self.assertFalse(load_perception_config('/nonexistent/perception.json')['enabled'])

    def test_yolo26_pose_normalize_and_wrist_tracking(self):
        from pathlib import Path
        from babycare.gate.pose import normalize_pose_outputs, _is_yolo26_pose

        self.assertTrue(_is_yolo26_pose({}, Path('/opt/babycare/models/pose/yolo26m_pose_bayese_640x640_nv12.bin')))
        self.assertFalse(_is_yolo26_pose({}, Path('/opt/babycare/models/pose/yolov8s_pose_bayese_640x640_nv12.bin')))
        self.assertTrue(_is_yolo26_pose({'model_family': 'yolo26'}, Path('custom.bin')))

        # Empty list (YOLO26Pose with 0 detections)
        eb, es, ek = normalize_pose_outputs([])
        self.assertEqual(eb.shape, (0, 4))
        self.assertEqual(es.shape, (0,))
        self.assertEqual(ek.shape, (0, 17, 3))

        # YOLO26Pose List[Dict] -> (boxes, scores, kpts)
        kp1 = kpts()
        kp1[9] = [560.0, 420.0, 0.99]   # L_wrist
        kp1[10] = [640.0, 430.0, 0.12]  # low-conf R_wrist
        b, s, k = normalize_pose_outputs([{'box': np.array(CHAIR), 'score': 0.88, 'kpts': kp1}])
        self.assertEqual(b.shape, (1, 4))
        self.assertAlmostEqual(float(s[0]), 0.88, places=5)
        self.assertAlmostEqual(float(k[0, 9, 2]), 0.99, places=5)

        # Perception propagates high-confidence wrists into Obs.tracks
        def y26_pose(_f):
            return normalize_pose_outputs([{'box': np.array(CHAIR), 'score': 0.88, 'kpts': kp1}])

        p = Perception(cfg(), y26_pose)
        f = frame()
        p.observe(1.0, f, True, [CHAIR])
        o = p.observe(1.4, f, True, [CHAIR])
        self.assertEqual(o.persons, 1)
        self.assertIn('wrists', o.tracks[0])
        self.assertEqual(len(o.tracks[0]['wrists']), 1)
        self.assertAlmostEqual(o.tracks[0]['wrists'][0][0], 560.0, places=1)
        self.assertAlmostEqual(o.tracks[0]['wrists'][0][2], 0.99, places=2)


class StuckFallbackTests(unittest.TestCase):
    def test_stuck_active_drops_to_still_and_latches(self):
        g = Gate(cfg=GateConfig(stuck_active_s=60.0))
        t = 0.0
        acts = []
        for _ in range(int(120 * FPS)):
            t += 1 / FPS
            acts += g.update(Obs(t, True, 1, 0.1, max_disp=0.0))
        self.assertEqual(g.state, STILL)
        self.assertEqual(g.stuck_events, 1)
        self.assertTrue(any(a[0] == 'diag' for a in acts))
        for _ in range(int(5 * FPS)):
            t += 1 / FPS
            g.update(Obs(t, True, 1, 0.1, max_disp=0.5))
        self.assertEqual(g.state, ACTIVE)

    def test_moving_person_stays_active(self):
        g = Gate(cfg=GateConfig(stuck_active_s=60.0))
        t = 0.0
        for _ in range(int(120 * FPS)):
            t += 1 / FPS
            g.update(Obs(t, True, 1, 0.1, max_disp=0.3))
        self.assertEqual(g.state, ACTIVE)
        self.assertEqual(g.stuck_events, 0)

    def test_without_disp_info_v1_behaviour(self):
        g = Gate(cfg=GateConfig(stuck_active_s=60.0))
        t = 0.0
        for _ in range(int(120 * FPS)):
            t += 1 / FPS
            g.update(Obs(t, True, 1, 0.1))
        self.assertEqual(g.state, ACTIVE)


if __name__ == '__main__':
    unittest.main()
