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
    DEFAULT_NURSERY_CLASSES,
    DosodActionSupplement,
    DosodDet,
    NurseryOnnxDetector,
    PRODUCT_NURSERY_V3_CLASSES,
    PRODUCT_NURSERY_V4_CLASSES,
    build_dosod,
    classify_prop,
    load_dosod_config,
    load_vocabulary,
    parse_dosod_outputs,
    parse_yolo_bpu_6head_outputs,
    parse_yolo_onnx_output,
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

    def test_motion_burst_cadence_and_two_stage_recheck(self):
        class _StageAwareDetector:
            model_path = '/opt/babycare/models/dosod/dosod_mlp3x_s_rep-int8.bin'
            num_classes = 80
            score_threshold = 0.25
            last_infer_ms = 27.5

            def __init__(self, handler):
                self.handler = handler
                self.calls = []

            def detect(self, frame, *, score_threshold=None):
                h, w = frame.shape[:2]
                self.calls.append((w, h, score_threshold))
                return self.handler(w, h, score_threshold, len(self.calls))

        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        pbox = (180.0, 60.0, 420.0, 340.0)

        # 1) Borderline Stage-1 bottle (0.19 < 0.25) triggers zoomed Stage-2 ROI re-check -> rescued at 0.62!
        def _rescue_handler(w, h, thr, n):
            if w == 640 and h == 360:
                return [DosodDet(
                    class_id=39, label='bottle', score=0.19, box=(200.0, 140.0, 240.0, 180.0),
                    group='feeding_prop', label_zh='奶瓶/瓶', icon='🍼', suggested_action='feed_bottle',
                )]
            # Zoomed crop (< 640 wide) confirms bottle at high confidence (crop-relative box)
            return [DosodDet(
                class_id=39, label='bottle', score=0.62, box=(80.0, 80.0, 120.0, 120.0),
                group='feeding_prop', label_zh='奶瓶/瓶', icon='🍼', suggested_action='feed_bottle',
            )]

        det1 = _StageAwareDetector(_rescue_handler)
        sup1 = DosodActionSupplement(det1, {
            'score_threshold': 0.25, 'interval_s': 1.0, 'active_interval_s': 0.4,
            'recheck_enabled': True, 'recheck_min_score': 0.14, 'recheck_cooldown_s': 0.4,
            'min_hits': 2, 'emit_cooldown_s': 30.0,
        })
        # Motion burst accelerates cadence to 0.4s (even before calm interval_s=1.0)
        self.assertEqual(sup1.process(10.0, frame, person_boxes=[pbox], motion=0.03, gate_state='ACTIVE'), [])
        self.assertEqual(len(det1.calls), 2)          # Stage 1 full-frame + Stage 2 zoomed crop!
        self.assertLess(det1.calls[1][0], 640)        # Stage 2 actually zoomed in
        self.assertAlmostEqual(det1.calls[0][2], 0.14)
        self.assertAlmostEqual(det1.calls[1][2], 0.25)
        self.assertEqual(sup1.stats['recheck_runs'], 1)
        self.assertEqual(sup1.stats['recheck_rescued'], 1)
        self.assertTrue(sup1.last_dets[0]['rechecked'])

        # 0.45s later during ACTIVE motion: allowed by active_interval_s=0.4 (< calm 1.0s)!
        evs = sup1.process(10.45, frame, person_boxes=[pbox], motion=0.03, gate_state='ACTIVE')
        self.assertEqual(len(evs), 1)
        self.assertTrue(evs[0]['rechecked'])
        self.assertIn('二轮高清复检确认', evs[0]['evidence'])
        self.assertAlmostEqual(evs[0]['score'], 0.62, places=2)

        # 2) Borderline Stage-1 false positive (0.18) NOT confirmed in Stage-2 -> cleanly discarded!
        def _reject_handler(w, h, thr, n):
            if w == 640 and h == 360:
                return [DosodDet(
                    class_id=39, label='bottle', score=0.18, box=(210.0, 140.0, 240.0, 180.0),
                    group='feeding_prop', label_zh='奶瓶/瓶', icon='🍼', suggested_action='feed_bottle',
                )]
            return []

        det2 = _StageAwareDetector(_reject_handler)
        sup2 = DosodActionSupplement(det2, {'score_threshold': 0.25, 'recheck_enabled': True, 'min_hits': 1})
        self.assertEqual(sup2.process(10.0, frame, person_boxes=[pbox]), [])
        self.assertEqual(sup2.stats['recheck_runs'], 1)
        self.assertEqual(sup2.stats['recheck_rescued'], 0)
        self.assertEqual(sup2.last_dets, [])

        # 3) Motion burst triggers blind-spot zoom even when person_boxes=() & cry_open=False (hand in crib ROI!)
        def _blindspot_handler(w, h, thr, n):
            if w == 640 and h == 360:
                return []  # Missed tiny bottle in full frame
            return [DosodDet(
                class_id=39, label='bottle', score=0.51, box=(50.0, 50.0, 90.0, 95.0),
                group='feeding_prop', label_zh='奶瓶/瓶', icon='🍼', suggested_action='feed_bottle',
            )]

        det3 = _StageAwareDetector(_blindspot_handler)
        sup3 = DosodActionSupplement(det3, {
            'score_threshold': 0.25, 'recheck_enabled': True, 'active_motion_threshold': 0.012, 'min_hits': 1,
        })
        evs3 = sup3.process(
            20.0, frame, person_boxes=(), sleep_roi=[0.25, 0.25, 0.75, 0.85],
            cry_open=False, motion=0.025, gate_state='ACTIVE',
        )
        self.assertEqual(len(evs3), 1)
        self.assertEqual(sup3.stats['motion_burst_runs'], 1)
        self.assertEqual(sup3.stats['recheck_rescued'], 1)
        self.assertTrue(evs3[0]['in_crib'])
        self.assertTrue(evs3[0]['rechecked'])

    def test_tiny_box_and_static_tabletop_prop_suppression(self):
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        pbox = (180.0, 60.0, 440.0, 340.0)
        # Ultra-tiny 10x24 background speck must be filtered out by min_prop_px=14
        tiny = DosodDet(
            class_id=39, label='bottle', score=0.45, box=(406.0, 136.0, 416.0, 160.0),
            group='feeding_prop', label_zh='奶瓶/瓶', icon='🍼', suggested_action='feed_bottle',
        )
        # Rock-steady tabletop thermos inside frame for >120s becomes static background
        thermos = DosodDet(
            class_id=39, label='bottle', score=0.72, box=(240.0, 150.0, 275.0, 210.0),
            group='feeding_prop', label_zh='奶瓶/瓶', icon='🍼', suggested_action='feed_bottle',
        )
        det = _FakeDetector([[tiny], [thermos], [thermos], [thermos], [thermos]])
        sup = DosodActionSupplement(det, {
            'interval_s': 0.5, 'min_hits': 1, 'emit_cooldown_s': 10.0,
            'min_prop_px': 14.0, 'static_bg_after_s': 120.0, 'recheck_enabled': False,
        })
        self.assertEqual(sup.process(10.0, frame, person_boxes=[pbox]), [])
        self.assertEqual(sup.last_dets, [])  # tiny speck rejected!

        # Tabletop thermos emits while < 120s, then after 125s unmoving gets suppressed as static bg!
        self.assertEqual(len(sup.process(100.0, frame, person_boxes=[pbox])), 1)
        self.assertEqual(len(sup.process(150.0, frame, person_boxes=[pbox])), 1)  # watch updated (50s < 120s)
        self.assertEqual(len(sup.process(200.0, frame, person_boxes=[pbox])), 1)  # watch updated (100s < 120s)
        self.assertEqual(sup.process(230.0, frame, person_boxes=[pbox]), [])      # 130s >= 120s -> suppressed!
        self.assertGreaterEqual(sup.stats['static_bg_suppressed'], 1)

    def test_parse_yolo_onnx_nursery_output_and_vocab_coverage(self):
        # Standard Ultralytics YOLO11 ONNX output shape: (1, 4 + 4, N)
        # Classes: baby bottle(0), pacifier(1), diaper(2), crib(3)
        raw = np.zeros((1, 4 + len(DEFAULT_NURSERY_CLASSES), 5), dtype=np.float32)
        # Anchor 0: baby bottle at model center (208, 208), size (40, 80), score 0.86
        raw[0, 0:4, 0] = [208.0, 208.0, 40.0, 80.0]
        raw[0, 4 + 0, 0] = 0.86
        # Anchor 1: overlapping lower-score duplicate baby bottle -> suppressed by NMS
        raw[0, 0:4, 1] = [210.0, 209.0, 40.0, 80.0]
        raw[0, 4 + 0, 1] = 0.52
        # Anchor 2: diaper at model center (120, 240), size (60, 40), score 0.74
        raw[0, 0:4, 2] = [120.0, 240.0, 60.0, 40.0]
        raw[0, 4 + 2, 2] = 0.74
        # Anchor 3: crib at model center (200, 180), size (100, 120), score 0.91
        raw[0, 0:4, 3] = [200.0, 180.0, 100.0, 120.0]
        raw[0, 4 + 3, 3] = 0.91
        # Anchor 4: below threshold pacifier
        raw[0, 0:4, 4] = [300.0, 150.0, 24.0, 24.0]
        raw[0, 4 + 1, 4] = 0.12

        # Simulate 640x360 letterboxed into 416x416: ratio = 416/640 = 0.65, pad_y = (416 - 234)/2 = 91
        ratio = 416.0 / 640.0
        pad_xy = (0.0, 91.0)
        dets = parse_yolo_onnx_output(
            raw, DEFAULT_NURSERY_CLASSES,
            ratio=ratio, pad_xy=pad_xy, frame_wh=(640, 360),
            score_threshold=0.25, iou_threshold=0.45, nursery_only=True,
        )
        self.assertEqual([d.label for d in dets], ['crib', 'baby bottle', 'diaper'])
        by_lbl = {d.label: d for d in dets}
        self.assertEqual(by_lbl['baby bottle'].group, 'feeding_prop')
        self.assertEqual(by_lbl['baby bottle'].suggested_action, 'feed_bottle')
        self.assertEqual(by_lbl['diaper'].group, 'diaper_prop')
        self.assertEqual(by_lbl['diaper'].suggested_action, 'diaper_wet')
        self.assertEqual(by_lbl['crib'].group, 'crib_anchor')
        # Check letterbox inverse projection: cx=208 -> 208/0.65=320, cy=(208-91)/0.65=180
        bx = by_lbl['baby bottle'].box
        self.assertAlmostEqual((bx[0] + bx[2]) * 0.5, 320.0, delta=1.5)
        self.assertAlmostEqual((bx[1] + bx[3]) * 0.5, 180.0, delta=1.5)

        # Transposed layout (1, N, 4+C) must yield identical results
        dets_t = parse_yolo_onnx_output(
            raw.transpose(0, 2, 1), DEFAULT_NURSERY_CLASSES,
            ratio=ratio, pad_xy=pad_xy, frame_wh=(640, 360),
            score_threshold=0.25, iou_threshold=0.45, nursery_only=True,
        )
        self.assertEqual([(d.label, d.box) for d in dets_t], [(d.label, d.box) for d in dets])

        # Custom 5-class vocab with an unmapped 'person' class must skip it when nursery_only=True
        raw5 = np.zeros((1, 4 + 5, 2), dtype=np.float32)
        raw5[0, 0:4, 0] = [208.0, 208.0, 40.0, 80.0]
        raw5[0, 4 + 0, 0] = 0.80
        raw5[0, 0:4, 1] = [180.0, 180.0, 90.0, 120.0]
        raw5[0, 4 + 4, 1] = 0.92
        dets_f = parse_yolo_onnx_output(
            raw5, list(DEFAULT_NURSERY_CLASSES) + ['person'],
            ratio=ratio, pad_xy=pad_xy, frame_wh=(640, 360),
            score_threshold=0.25, nursery_only=True,
        )
        self.assertEqual([d.label for d in dets_f], ['baby bottle'])
        dets_all = parse_yolo_onnx_output(
            raw5, list(DEFAULT_NURSERY_CLASSES) + ['person'],
            ratio=ratio, pad_xy=pad_xy, frame_wh=(640, 360),
            score_threshold=0.25, nursery_only=False,
        )
        self.assertEqual({d.label for d in dets_all}, {'baby bottle', 'person'})

        # Verify DosodActionSupplement reports all 4 nursery prop groups as supported
        class _FakeNurseryDetector(_FakeDetector):
            model_path = '/opt/babycare/models/nursery/babycare_nursery_yolo11n_416.onnx'
            class_names = list(DEFAULT_NURSERY_CLASSES)
            num_classes = len(DEFAULT_NURSERY_CLASSES)

        sup_n = DosodActionSupplement(_FakeNurseryDetector([]), {'interval_s': 0.8})
        snap = sup_n.status_snapshot(1.0)
        self.assertEqual(
            snap['supported_groups'],
            ['feeding_prop', 'diaper_prop', 'soothe_prop', 'crib_anchor'],
        )
        self.assertEqual(snap['unsupported_groups'], ['sleep_safety_prop'])

    def test_parse_yolo_bpu_6head_28class_product_vocab_and_competitor_suppression(self):
        # Simulate RDK X5 BPU 6-head NHWC outputs for 28-class Babycare-Nursery-V3:
        # strides 8 (80x80), 16 (40x40), 32 (20x20), with quantized int32 box heads (scale=0.1)
        nc = len(PRODUCT_NURSERY_V3_CLASSES)
        cls80 = np.full((1, 80, 80, nc), -6.0, dtype=np.float32)
        box80 = np.zeros((1, 80, 80, 64), dtype=np.int32)
        cls40 = np.full((1, 40, 40, nc), -6.0, dtype=np.float32)
        box40 = np.zeros((1, 40, 40, 64), dtype=np.int32)
        cls20 = np.full((1, 20, 20, nc), -6.0, dtype=np.float32)
        box20 = np.zeros((1, 20, 20, 64), dtype=np.int32)

        # Put a strong baby bottle (id=0) on stride 16 cell (gy=20, gx=20) -> center (328, 328)
        # DFL peak at bin 2 on all 4 sides -> 2*16 = 32 px half-width -> [296, 296, 360, 360]
        cls40[0, 20, 20, 0] = 2.2  # sigmoid(2.2) ~= 0.90
        for side in range(4):
            box40[0, 20, 20, side * 16 + 2] = 100  # * 0.1 = 10.0 -> softmax concentrates on bin 2

        # Put a blanket (id=9 -> sleep_safety_prop) on stride 32 cell (gy=10, gx=10)
        cls20[0, 10, 10, 9] = 1.4  # sigmoid(1.4) ~= 0.80
        for side in range(4):
            box20[0, 10, 10, side * 16 + 3] = 100

        # Put an adult coffee cup (id=20 -> explicit competitor!) and chair (id=15) on stride 16
        cls40[0, 10, 10, 20] = 2.5
        cls40[0, 12, 12, 15] = 2.5
        for side in range(4):
            box40[0, 10, 10, side * 16 + 2] = 100
            box40[0, 12, 12, side * 16 + 3] = 100

        scales = [None, np.full(64, 0.1, dtype=np.float32)] * 3
        raws = [cls80, box80, cls40, box40, cls20, box20]

        # nursery_only=True surfaces baby bottle + blanket while suppressing cup & chair!
        dets = parse_yolo_bpu_6head_outputs(
            raws, PRODUCT_NURSERY_V3_CLASSES,
            output_scales=scales, model_wh=(640, 640),
            scale=1.0, pad_xy=(0, 140), frame_wh=(640, 360),
            score_threshold=0.28, nursery_only=True,
        )
        self.assertEqual([d.label for d in dets], ['baby bottle', 'blanket'])
        self.assertEqual(dets[0].group, 'feeding_prop')
        self.assertEqual(dets[1].group, 'sleep_safety_prop')
        # Verify center un-padding: y_model=328 -> y_frame = 328 - 140 = 188
        bx = dets[0].box
        self.assertAlmostEqual((bx[0] + bx[2]) * 0.5, 328.0, delta=2.0)
        self.assertAlmostEqual((bx[1] + bx[3]) * 0.5, 188.0, delta=2.0)

        # nursery_only=False retains ALL household everyday objects (cup, chair, etc.)!
        dets_all = parse_yolo_bpu_6head_outputs(
            raws, PRODUCT_NURSERY_V3_CLASSES,
            output_scales=scales, model_wh=(640, 640),
            scale=1.0, pad_xy=(0, 140), frame_wh=(640, 360),
            score_threshold=0.28, nursery_only=False,
        )
        self.assertEqual({d.label for d in dets_all}, {'baby bottle', 'blanket', 'cup', 'chair'})

        # Verify ALL 5/5 Babycare prop groups light up with the 28-class product vocabulary!
        class _FakeV3BpuDetector(_FakeDetector):
            model_path = '/opt/babycare/models/nursery/babycare_nursery_v3_yolo11s_bayese_640x640_nv12.bin'
            class_names = list(PRODUCT_NURSERY_V3_CLASSES)
            num_classes = len(PRODUCT_NURSERY_V3_CLASSES)

        snap_v3 = DosodActionSupplement(_FakeV3BpuDetector([]), {'interval_s': 0.5}).status_snapshot(1.0)
        self.assertEqual(
            snap_v3['supported_groups'],
            ['feeding_prop', 'diaper_prop', 'soothe_prop', 'sleep_safety_prop', 'crib_anchor'],
        )
        self.assertEqual(snap_v3['unsupported_groups'], [])

    def test_parse_yolo_bpu_6head_36class_v4_vocab_and_thermos_tissue_suppression(self):
        nc = len(PRODUCT_NURSERY_V4_CLASSES)
        self.assertEqual(nc, 36)
        cls80 = np.full((1, 80, 80, nc), -6.0, dtype=np.float32)
        box80 = np.zeros((1, 80, 80, 64), dtype=np.int32)
        cls40 = np.full((1, 40, 40, nc), -6.0, dtype=np.float32)
        box40 = np.zeros((1, 40, 40, 64), dtype=np.int32)
        cls20 = np.full((1, 20, 20, nc), -6.0, dtype=np.float32)
        box20 = np.zeros((1, 20, 20, 64), dtype=np.int32)

        # V4 new nursery classes: breast pump (28), changing pad (29), baby sleeping bag (32)
        cls40[0, 18, 18, 28] = 2.0
        cls40[0, 22, 22, 29] = 1.8
        cls20[0, 10, 12, 32] = 1.6
        # V4 explicit hard-negative distractors: thermos (34), tissue box (35)
        cls40[0, 14, 14, 34] = 2.6
        cls40[0, 16, 26, 35] = 2.4
        for side in range(4):
            box40[0, 18, 18, side * 16 + 2] = 100
            box40[0, 22, 22, side * 16 + 2] = 100
            box20[0, 10, 12, side * 16 + 3] = 100
            box40[0, 14, 14, side * 16 + 2] = 100
            box40[0, 16, 26, side * 16 + 2] = 100

        scales = [None, np.full(64, 0.1, dtype=np.float32)] * 3
        raws = [cls80, box80, cls40, box40, cls20, box20]

        # nursery_only=True surfaces V4 nursery props while cleanly suppressing thermos & tissue box!
        dets = parse_yolo_bpu_6head_outputs(
            raws, PRODUCT_NURSERY_V4_CLASSES,
            output_scales=scales, model_wh=(640, 640),
            scale=1.0, pad_xy=(0, 140), frame_wh=(640, 360),
            score_threshold=0.28, nursery_only=True,
        )
        self.assertEqual({d.label for d in dets}, {'breast pump', 'changing pad', 'baby sleeping bag'})
        by_lbl = {d.label: d for d in dets}
        self.assertEqual(by_lbl['breast pump'].group, 'feeding_prop')
        self.assertEqual(by_lbl['changing pad'].group, 'diaper_prop')
        self.assertEqual(by_lbl['baby sleeping bag'].group, 'sleep_safety_prop')

        # nursery_only=False retains thermos & tissue box for full household visibility
        dets_all = parse_yolo_bpu_6head_outputs(
            raws, PRODUCT_NURSERY_V4_CLASSES,
            output_scales=scales, model_wh=(640, 640),
            scale=1.0, pad_xy=(0, 140), frame_wh=(640, 360),
            score_threshold=0.28, nursery_only=False,
        )
        self.assertEqual(
            {d.label for d in dets_all},
            {'breast pump', 'changing pad', 'baby sleeping bag', 'thermos', 'tissue box'},
        )

    def test_parse_yolo26_bpu_6head_4ch_dfl_free_outputs(self):
        # Simulate YOLO26 DFL-free 6-head NHWC outputs: cls=(1,H,W,36), box=(1,H,W,4) direct LTRB!
        nc = len(PRODUCT_NURSERY_V4_CLASSES)
        cls80 = np.full((1, 80, 80, nc), -6.0, dtype=np.float32)
        box80 = np.zeros((1, 80, 80, 4), dtype=np.float32)
        cls40 = np.full((1, 40, 40, nc), -6.0, dtype=np.float32)
        box40 = np.zeros((1, 40, 40, 4), dtype=np.float32)
        cls20 = np.full((1, 20, 20, nc), -6.0, dtype=np.float32)
        box20 = np.zeros((1, 20, 20, 4), dtype=np.float32)

        # Put a baby bottle (id=0) on stride-16 cell (gy=20, gx=20) -> center (328, 328)
        # Direct LTRB=[1.5, 2.5, 1.5, 2.5] * stride 16 -> width=48, height=80 -> [304, 288, 352, 368]
        cls40[0, 20, 20, 0] = 2.0  # sigmoid(2.0) ~= 0.881
        box40[0, 20, 20] = [1.5, 2.5, 1.5, 2.5]

        # Put a thermos competitor (id=34) -> must be filtered when nursery_only=True
        cls40[0, 12, 12, 34] = 2.4
        box40[0, 12, 12] = [1.0, 2.0, 1.0, 2.0]

        raws = [cls80, box80, cls40, box40, cls20, box20]
        dets = parse_yolo_bpu_6head_outputs(
            raws, PRODUCT_NURSERY_V4_CLASSES,
            model_wh=(640, 640), scale=1.0, pad_xy=(0, 140), frame_wh=(640, 360),
            score_threshold=0.28, nursery_only=True,
        )
        self.assertEqual([d.label for d in dets], ['baby bottle'])
        self.assertAlmostEqual(dets[0].box[0], 304.0, delta=0.5)
        self.assertAlmostEqual(dets[0].box[1], 148.0, delta=0.5)  # 288 - 140
        self.assertAlmostEqual(dets[0].box[2], 352.0, delta=0.5)
        self.assertAlmostEqual(dets[0].box[3], 228.0, delta=0.5)  # 368 - 140

        dets_all = parse_yolo_bpu_6head_outputs(
            raws, PRODUCT_NURSERY_V4_CLASSES,
            model_wh=(640, 640), scale=1.0, pad_xy=(0, 140), frame_wh=(640, 360),
            score_threshold=0.28, nursery_only=False,
        )
        self.assertEqual({d.label for d in dets_all}, {'baby bottle', 'thermos'})

    def test_wrist_keypoint_handheld_hoi_confirmation(self):
        bottle = DosodDet(
            class_id=0, label='baby bottle', score=0.81, box=(200.0, 150.0, 236.0, 200.0),
            group='feeding_prop', label_zh='奶瓶', icon='🍼', suggested_action='feed_bottle',
        )
        det = _FakeDetector([[bottle], [bottle]])
        sup = DosodActionSupplement(det, {'interval_s': 0.5, 'min_hits': 2, 'recheck_enabled': False})
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        pbox = (180.0, 80.0, 380.0, 340.0)
        # Wrist right next to the bottle -> handheld=True!
        tracks_close = ({'id': 1, 'box': list(pbox), 'coasting': False, 'wrists': [[210.0, 192.0, 0.99]]},)
        self.assertEqual(sup.process(10.0, frame, person_boxes=[pbox], person_tracks=tracks_close), [])
        evs = sup.process(10.6, frame, person_boxes=[pbox], person_tracks=tracks_close)
        self.assertEqual(len(evs), 1)
        self.assertTrue(evs[0]['handheld'])
        self.assertLess(evs[0]['wrist_dist'], 0.25)
        self.assertIn('手腕关键点确认手持', evs[0]['evidence'])

        # Bottle near edge of person box but far from wrists -> handheld=False!
        det_far = _FakeDetector([[bottle], [bottle]])
        sup_far = DosodActionSupplement(det_far, {'interval_s': 0.5, 'min_hits': 2, 'recheck_enabled': False})
        tracks_far = ({'id': 2, 'box': list(pbox), 'coasting': False, 'wrists': [[370.0, 330.0, 0.95]]},)
        self.assertEqual(sup_far.process(10.0, frame, person_boxes=[pbox], person_tracks=tracks_far), [])
        evs_far = sup_far.process(10.6, frame, person_boxes=[pbox], person_tracks=tracks_far)
        self.assertEqual(len(evs_far), 1)
        self.assertFalse(evs_far[0]['handheld'])
        self.assertNotIn('手腕关键点确认手持', evs_far[0]['evidence'])

    def test_engine_label_distinguishes_custom_bpu_from_legacy_dosod(self):
        bottle = DosodDet(
            class_id=0, label='baby bottle', score=0.81, box=(200.0, 150.0, 236.0, 200.0),
            group='feeding_prop', label_zh='奶瓶', icon='🍼', suggested_action='feed_bottle',
        )
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        pbox = (180.0, 80.0, 380.0, 340.0)

        class _FakeV8BpuDetector(_FakeDetector):
            model_path = '/opt/babycare/models/nursery/babycare_nursery_v8_yolo11m_balcal_bayese_640x640_nv12.bin'
            num_classes = 36

        sup_bpu = DosodActionSupplement(_FakeV8BpuDetector([[bottle], [bottle]]), {'interval_s': 0.5, 'min_hits': 2, 'recheck_enabled': False})
        self.assertEqual(sup_bpu.engine_label, 'BPU 道具引擎')
        self.assertEqual(sup_bpu.status_snapshot(1.0)['engine_label'], 'BPU 道具引擎')
        sup_bpu.process(10.0, frame, person_boxes=[pbox])
        evs_bpu = sup_bpu.process(10.6, frame, person_boxes=[pbox])
        self.assertEqual(len(evs_bpu), 1)
        self.assertIn('本地 AI 检出奶瓶', evs_bpu[0]['evidence'])
        self.assertNotIn('DOSOD', evs_bpu[0]['evidence'])

        sup_dosod = DosodActionSupplement(_FakeDetector([[bottle], [bottle]]), {'interval_s': 0.5, 'min_hits': 2, 'recheck_enabled': False})
        self.assertEqual(sup_dosod.engine_label, 'DOSOD')
        self.assertEqual(sup_dosod.status_snapshot(1.0)['engine_label'], 'DOSOD')
        sup_dosod.process(10.0, frame, person_boxes=[pbox])
        evs_dosod = sup_dosod.process(10.6, frame, person_boxes=[pbox])
        self.assertEqual(len(evs_dosod), 1)
        self.assertIn('DOSOD 本地检出奶瓶', evs_dosod[0]['evidence'])


if __name__ == '__main__':
    unittest.main()
