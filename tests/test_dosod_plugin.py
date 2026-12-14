"""Unit tests for the zero-ROS2 D-Robotics DOSOD BPU prop-detection plugin
and its evidence fusion into `babycare/action_verify.py`.
"""
import json
import os
import tempfile
import time
import unittest

import numpy as np

from babycare import action_verify
from babycare.analytics import StructuredEventLogger
from babycare.gate import intervals
from babycare.plugins.dosod import (
    DosodActionSupplement,
    DosodDet,
    build_dosod,
    classify_prop,
    load_dosod_config,
    load_vocabulary,
    parse_dosod_outputs,
)
from babycare.portal_v2 import today_str


class _FakeDetector:
    model_path = '/opt/babycare/models/dosod/dosod_mlp3x_s_rep-int8.bin'
    num_classes = 1203
    last_infer_ms = 28.4

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def detect(self, _frame):
        self.calls += 1
        if self.script:
            return self.script.pop(0)
        return []


class DosodParserAndVocabTests(unittest.TestCase):
    def test_lvis1203_vocab_and_nursery_prop_taxonomy(self):
        vocab = load_vocabulary(expected_classes=1203)
        self.assertEqual(len(vocab), 1203)
        self.assertEqual(vocab[132], 'bottle')
        self.assertEqual(vocab[362], 'diaper')
        self.assertEqual(vocab[292], 'pacifier')
        self.assertEqual(vocab[109], 'blanket')
        self.assertEqual(vocab[327], 'crib')

        self.assertEqual(classify_prop('bottle')['group'], 'feeding_prop')
        self.assertEqual(classify_prop('diaper')['group'], 'diaper_prop')
        self.assertEqual(classify_prop('pacifier')['group'], 'soothe_prop')
        self.assertEqual(classify_prop('blanket')['group'], 'sleep_safety_prop')
        self.assertEqual(classify_prop('crib')['group'], 'crib_anchor')
        self.assertIsNone(classify_prop('traffic light'))

    def test_parse_quantized_int16_nchw_and_nhwc_with_nms(self):
        vocab = load_vocabulary(expected_classes=1203)
        # Simulate BPU int16 outputs with scale_data (like dosod_mlp3x_s_rep-int8.bin)
        score_scale = 1.0 / 1000.0
        box_scale = 0.25  # 1 unit = 0.25 model pixels
        scores = np.zeros((1, 6, 1203), dtype=np.int16)
        boxes = np.zeros((1, 6, 4), dtype=np.int16)

        # Anchor 0: bottle (class 132), score 0.80, model box [100, 120, 180, 240]
        scores[0, 0, 132] = 800
        boxes[0, 0] = [400, 480, 720, 960]
        # Anchor 1: overlapping weaker bottle (suppressed by NMS), score 0.55
        scores[0, 1, 132] = 550
        boxes[0, 1] = [408, 484, 728, 964]
        # Anchor 2: diaper (class 362), score 0.65, model box [260, 200, 360, 300]
        scores[0, 2, 362] = 650
        boxes[0, 2] = [1040, 800, 1440, 1200]
        # Anchor 3: unrelated airplane (class 2), score 0.90 -> filtered when nursery_only=True
        scores[0, 3, 2] = 900
        boxes[0, 3] = [40, 40, 200, 200]

        dets = parse_dosod_outputs(
            scores, boxes, vocab,
            score_scale=score_scale, box_scale=box_scale,
            ratio=2.0, frame_wh=(1280, 720),
            score_threshold=0.22, iou_threshold=0.45, nursery_only=True,
        )
        self.assertEqual(len(dets), 2)
        self.assertEqual(dets[0].label, 'bottle')
        self.assertEqual(dets[0].group, 'feeding_prop')
        self.assertAlmostEqual(dets[0].score, 0.80, places=2)
        # 100*2=200, 120*2=240, 180*2=360, 240*2=480
        self.assertEqual(dets[0].box, (200.0, 240.0, 360.0, 480.0))
        self.assertEqual(dets[1].label, 'diaper')
        self.assertEqual(dets[1].group, 'diaper_prop')

        # Transposed NHWC layout (1, C, N) and (1, 4, N) must decode identically
        dets_t = parse_dosod_outputs(
            scores.transpose(0, 2, 1), boxes.transpose(0, 2, 1), vocab,
            score_scale=score_scale, box_scale=box_scale,
            ratio=2.0, frame_wh=(1280, 720), nursery_only=True,
        )
        self.assertEqual([(d.label, d.box) for d in dets_t], [(d.label, d.box) for d in dets])

        # With nursery_only=False, airplane is also returned
        dets_all = parse_dosod_outputs(
            scores, boxes, vocab,
            score_scale=score_scale, box_scale=box_scale,
            ratio=2.0, frame_wh=(1280, 720), nursery_only=False,
        )
        self.assertEqual(len(dets_all), 3)
        self.assertEqual(dets_all[0].label, 'airplane')

        # Nursery-column decoding: even when a non-nursery class (e.g. cell phone #67 in COCO)
        # scores higher on the SAME anchor as a short white-cap baby bottle (`cup` #41),
        # nursery_only=True must still surface the `cup` feeding prop cleanly!
        coco = load_vocabulary(expected_classes=80)
        sc_coco = np.zeros((1, 6, 80), dtype=np.int16)
        bx_coco = np.zeros((1, 6, 4), dtype=np.int16)
        sc_coco[0, 0, 67] = 797  # cell phone 0.797
        sc_coco[0, 0, 41] = 284  # cup 0.284 on the exact same baby-bottle anchor
        bx_coco[0, 0] = [784, 580, 936, 716]  # *0.25 -> [196, 145, 234, 179]
        dets_nursery = parse_dosod_outputs(
            sc_coco, bx_coco, coco,
            score_scale=0.001, box_scale=0.25, ratio=1.0, frame_wh=(640, 360),
            score_threshold=0.25, nursery_only=True,
        )
        self.assertEqual(len(dets_nursery), 1)
        self.assertEqual(dets_nursery[0].label, 'cup')
        self.assertEqual(dets_nursery[0].group, 'feeding_prop')
        self.assertEqual(dets_nursery[0].box, (196.0, 145.0, 234.0, 179.0))


class DosodSupplementAndFusionTests(unittest.TestCase):
    def test_zero_idle_cost_and_temporal_debounce(self):
        bottle = DosodDet(
            class_id=132, label='bottle', score=0.76, box=(240.0, 160.0, 300.0, 250.0),
            group='feeding_prop', label_zh='奶瓶/瓶', icon='🍼', suggested_action='feed_bottle',
        )
        det = _FakeDetector([[bottle], [bottle], [bottle]])
        sup = DosodActionSupplement(det, {'interval_s': 1.0, 'window_s': 20.0, 'min_hits': 2, 'emit_cooldown_s': 30.0})
        frame = np.zeros((360, 640, 3), dtype=np.uint8)

        # Idle frame (no persons, no cry) -> detector never runs!
        self.assertEqual(sup.process(10.0, frame, person_boxes=(), cry_open=False), [])
        self.assertEqual(det.calls, 0)
        self.assertEqual(sup.stats['skipped_idle'], 1)

        # Hit 1 with person present -> debounced (min_hits=2)
        pbox = (200.0, 80.0, 380.0, 340.0)
        self.assertEqual(sup.process(12.0, frame, person_boxes=[pbox]), [])
        self.assertEqual(det.calls, 1)

        # Rate-limited inside interval_s=1.0
        self.assertEqual(sup.process(12.4, frame, person_boxes=[pbox]), [])
        self.assertEqual(det.calls, 1)

        # Hit 2 at t=13.5 -> confirms & emits feeding_prop with HOI near_person=True!
        evs = sup.process(13.5, frame, person_boxes=[pbox], sleep_roi=[0.3, 0.3, 0.7, 0.9])
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0]['group'], 'feeding_prop')
        self.assertEqual(evs[0]['suggested_action'], 'feed_bottle')
        self.assertTrue(evs[0]['near_person'])
        self.assertTrue(evs[0]['in_crib'])
        self.assertIn('奶瓶', evs[0]['evidence'])

        # Hit 3 inside emit_cooldown_s=30 -> suppressed
        self.assertEqual(sup.process(15.0, frame, person_boxes=[pbox]), [])
        self.assertEqual(sup.status_snapshot(15.0)['stats']['confirmed_events'], 1)

        # Far-away shelf bottle (not near person, not in crib) must NOT trigger HOI confirmation!
        shelf_bottle = DosodDet(
            class_id=132, label='bottle', score=0.72, box=(5.0, 2.0, 35.0, 55.0),
            group='feeding_prop', label_zh='奶瓶/瓶', icon='🍼', suggested_action='feed_bottle',
        )
        det2 = _FakeDetector([[shelf_bottle], [shelf_bottle], [shelf_bottle]])
        sup2 = DosodActionSupplement(det2, {'interval_s': 0.5, 'min_hits': 2, 'require_hoi': True})
        self.assertEqual(sup2.process(10.0, frame, person_boxes=[(300.0, 140.0, 500.0, 350.0)]), [])
        self.assertEqual(sup2.process(11.0, frame, person_boxes=[(300.0, 140.0, 500.0, 350.0)]), [])
        self.assertEqual(sup2.stats['confirmed_events'], 0)

    def test_dosod_evidence_fuses_into_action_candidates_and_proposes_standalone(self):
        with tempfile.TemporaryDirectory() as d:
            db = intervals.connect(os.path.join(d, 'babycare.sqlite'))
            action_verify.ensure_schema(db)
            evlog = StructuredEventLogger(db, log_dir=os.path.join(d, 'logs'))
            now = time.time()
            day = today_str(now)

            # Caregiver visit (90s, no feeding gap) normally defaults to 'holding_soothe',
            # but overlapping DOSOD diaper detection upgrades it to 'diaper_wet'!
            db.execute(
                'INSERT INTO caregiver_interactions(person_id, person_name, role, kind, start_ts, end_ts, duration_s) '
                'VALUES (1, "妈妈", "mom", "bedside", ?, ?, 90.0)',
                (now - 600, now - 510),
            )
            db.commit()
            evlog.emit('prop', 'diaper_prop', now - 540, source='auto_dosod', subject='纸尿裤', payload={
                'group': 'diaper_prop', 'label': 'diaper', 'label_zh': '纸尿裤', 'icon': '💧',
                'score': 0.71, 'hits': 3, 'near_person': True, 'in_crib': True,
                'suggested_action': 'diaper_wet',
                'evidence': 'DOSOD 本地检出纸尿裤(diaper 71%)，位于婴儿床区域（连续 3 帧确认）',
            })

            # Standalone DOSOD bottle detection when adult stood back-turned (no FaceID visit!)
            evlog.emit('prop', 'feeding_prop', now - 120, source='auto_dosod', subject='奶瓶/瓶', payload={
                'group': 'feeding_prop', 'label': 'bottle', 'label_zh': '奶瓶/瓶', 'icon': '🍼',
                'score': 0.82, 'hits': 4, 'near_person': True, 'in_crib': False,
                'suggested_action': 'feed_bottle',
                'evidence': 'DOSOD 本地检出奶瓶/瓶(bottle 82%)，位于照护者/人附近（连续 4 帧确认）',
            })

            res = action_verify.list_action_candidates(db, day_str=day)
            by_id = {c['cand_id']: c for c in res['candidates']}
            # 1. Caregiver visit upgraded to diaper_wet by DOSOD prop evidence
            cg = by_id['cg-1']
            self.assertEqual(cg['suggested_action'], 'diaper_wet')
            self.assertIn('纸尿裤', cg['dosod_evidence'])
            # 2. Unmatched bottle detection spawned standalone dosod-* candidate
            standalone = [c for cid, c in by_id.items() if cid.startswith('dosod-')]
            self.assertEqual(len(standalone), 1)
            self.assertEqual(standalone[0]['suggested_action'], 'feed_bottle')
            self.assertIn('奶瓶', standalone[0]['title'])
            db.close()

    def test_missing_config_fails_open(self):
        cfg = load_dosod_config('/nonexistent/dosod.json')
        self.assertFalse(cfg['enabled'])
        self.assertIsNone(build_dosod(cfg))


if __name__ == '__main__':
    unittest.main()
