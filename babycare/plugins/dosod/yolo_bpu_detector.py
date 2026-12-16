"""Native RDK X5 BPU 6-head YOLO11/YOLOv8 detector (`hobot_dnn.pyeasy_dnn`).

Implements the official D-Robotics `rdk_model_zoo` 6-output BPU architecture:
  * Input : 640x640 NV12 letterbox (pad=127)
  * Output: 6 NHWC feature heads `(cls_s, box_s, cls_m, box_m, cls_l, box_l)`
            at strides 8, 16, 32 where `cls` has shape `(1, H, W, C)` (pre-sigmoid
            logits) and `box` has shape `(1, H, W, 64)` (16-bin DFL logits, either
            float32 or quantized int32/int16 with `scale_data` after `hb_model_modifier`).
  * Speed : ~13 ms BPU + ~4 ms vectorized NumPy post-processing (~17 ms total
            for `YOLO11s` 640x640 on RDK X5 `bayes-e` BPU, 0% CPU compute load).
"""
import logging
import math
import time
from typing import List, Optional, Sequence, Tuple

import numpy as np

from .detector import DosodDet, _nms_class_aware, bgr_to_nv12
from .vocab import classify_prop, load_vocabulary

log = logging.getLogger('babycare.dosod.yolo_bpu')

PRODUCT_NURSERY_V3_CLASSES = (
    'baby bottle',    # 0  feeding_prop
    'pacifier',       # 1  soothe_prop
    'diaper',         # 2  diaper_prop
    'wet wipes',      # 3  diaper_prop
    'formula can',    # 4  feeding_prop
    'bib',            # 5  feeding_prop
    'bottle warmer',  # 6  feeding_prop
    'crib',           # 7  crib_anchor
    'stroller',       # 8  crib_anchor
    'blanket',        # 9  sleep_safety_prop
    'pillow',         # 10 sleep_safety_prop
    'towel',          # 11 diaper_prop
    'teddy bear',     # 12 soothe_prop
    'person',         # 13 household/HOI context
    'bed',            # 14 household context
    'chair',          # 15 household context
    'couch',          # 16 household context
    'dining table',   # 17 household context
    'wardrobe',       # 18 household context
    'bottle',         # 19 explicit competitor vs baby bottle
    'cup',            # 20 explicit competitor vs baby bottle
    'bowl',           # 21 household context
    'spoon',          # 22 household context
    'cell phone',     # 23 household distractor
    'laptop',         # 24 household distractor
    'tv',             # 25 household distractor
    'book',           # 26 household distractor
    'backpack',       # 27 household context
)

PRODUCT_NURSERY_V4_CLASSES = PRODUCT_NURSERY_V3_CLASSES + (
    'breast pump',        # 28 feeding_prop
    'changing pad',       # 29 diaper_prop
    'high chair',         # 30 feeding_prop
    'thermometer',        # 31 diaper_prop
    'baby sleeping bag',  # 32 sleep_safety_prop
    'bed rail',           # 33 sleep_safety_prop
    'thermos',            # 34 explicit competitor vs baby bottle
    'tissue box',         # 35 explicit competitor vs wet wipes
)

# Everyday classes that should NOT fire standalone nursery prop alerts even when
# present in the 28/36-class household+nursery vocabulary (only genuine nursery props
# trigger care-event evidence when `nursery_only=True`).
HOUSEHOLD_COMPETITOR_LABELS = frozenset({'bottle', 'cup', 'thermos', 'tissue box', 'thermos bottle'})

_DFL_WEIGHTS = np.arange(16, dtype=np.float32)


def _softmax_dfl(x: np.ndarray) -> np.ndarray:
    """Numerically stable softmax over last axis (16 DFL bins)."""
    m = np.max(x, axis=-1, keepdims=True)
    e = np.exp(x - m)
    return e / np.sum(e, axis=-1, keepdims=True)


def preprocess_letterbox_nv12(
    frame_bgr: np.ndarray,
    model_w: int = 640,
    model_h: int = 640,
    pad_val: int = 127,
) -> Tuple[np.ndarray, float, Tuple[int, int]]:
    """Letterbox resize BGR frame into `(model_h, model_w)` NV12 buffer."""
    import cv2
    in_h, in_w = frame_bgr.shape[:2]
    scale = min(model_w / float(in_w), model_h / float(in_h))
    if scale <= 0:
        scale = 1.0
    new_w = max(2, min(model_w, int(round(in_w * scale))))
    new_h = max(2, min(model_h, int(round(in_h * scale))))
    pad_x = (model_w - new_w) // 2
    pad_y = (model_h - new_h) // 2
    resized = cv2.resize(frame_bgr, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((model_h, model_w, 3), int(pad_val), dtype=np.uint8)
    canvas[pad_y:pad_y + new_h, pad_x:pad_x + new_w] = resized
    return bgr_to_nv12(canvas), float(scale), (int(pad_x), int(pad_y))


def _pair_six_heads(
    raw_outputs: Sequence[np.ndarray],
    scales: Sequence[Optional[np.ndarray]],
    num_classes: int,
    reg_max: int = 16,
):
    """Pair 6 YOLO11/YOLO26 BPU outputs into `[(gh, gw, cls_arr, cls_sc, box_arr, box_sc, box_ch), ...]`.

    Automatically tolerates:
      * `(cls, box)` OR `(box, cls)` head ordering
      * NHWC `(1, H, W, C)` OR NCHW `(1, C, H, W)` layouts
      * YOLO11/v8 16-bin DFL box heads (`box_ch == reg_max * 4 == 64`)
      * YOLO26 DFL-free direct LTRB box heads (`box_ch == 4`)
    """
    dfl_ch = reg_max * 4
    box_candidates = (dfl_ch, 4)
    by_grid = {}
    for arr, sc in zip(raw_outputs, scales):
        a = np.squeeze(np.asarray(arr))
        if a.ndim != 3:
            continue
        # Detect NHWC (H, W, C) vs NCHW (C, H, W)
        if a.shape[0] == a.shape[1] and (a.shape[2] == num_classes or a.shape[2] in box_candidates):
            gh, gw, ch = a.shape
        elif a.shape[1] == a.shape[2] and (a.shape[0] == num_classes or a.shape[0] in box_candidates):
            a = np.transpose(a, (1, 2, 0))
            gh, gw, ch = a.shape
        else:
            continue
        key = (gh, gw)
        slot = by_grid.setdefault(key, {})
        # Disambiguate cls vs box (handles num_classes == 4 or 64 gracefully too)
        if ch in box_candidates and 'box' not in slot and (num_classes != ch or 'cls' in slot):
            slot['box'] = (a, sc, ch)
        elif ch == num_classes and 'cls' not in slot:
            slot['cls'] = (a, sc)
        elif ch in box_candidates and 'box' not in slot:
            slot['box'] = (a, sc, ch)

    paired = []
    for (gh, gw), slot in sorted(by_grid.items(), key=lambda kv: -kv[0][0]):
        if 'cls' in slot and 'box' in slot:
            paired.append((gh, gw, slot['cls'][0], slot['cls'][1], slot['box'][0], slot['box'][1], slot['box'][2]))
    return paired


def _apply_scale(arr: np.ndarray, sc: Optional[np.ndarray]) -> np.ndarray:
    f = arr.astype(np.float32, copy=False)
    if sc is None:
        return f
    s = np.asarray(sc, dtype=np.float32).reshape(-1)
    if s.size == 0 or (s.size == 1 and float(s[0]) == 0.0):
        return f
    if s.size == f.shape[-1]:
        return f * s
    if s.size == 1:
        return f * float(s[0])
    return f


def parse_yolo_bpu_6head_outputs(
    raw_outputs: Sequence[np.ndarray],
    class_names: Sequence[str],
    *,
    output_scales: Optional[Sequence[Optional[np.ndarray]]] = None,
    model_wh: Tuple[int, int] = (640, 640),
    scale: float = 1.0,
    pad_xy: Tuple[int, int] = (0, 0),
    frame_wh: Tuple[int, int] = (640, 360),
    score_threshold: float = 0.28,
    iou_threshold: float = 0.45,
    top_k: int = 50,
    nursery_only: bool = True,
    exclude_competitors_when_nursery_only: bool = True,
    reg_max: int = 16,
) -> List[DosodDet]:
    """Decode 6-head RDK X5 BPU YOLO11/YOLOv8 outputs in ~3-5 ms via vectorized NumPy."""
    n_cls = len(class_names)
    if n_cls == 0 or len(raw_outputs) < 6:
        return []
    scales = list(output_scales) if output_scales is not None else [None] * len(raw_outputs)
    paired = _pair_six_heads(raw_outputs, scales, n_cls, reg_max=reg_max)
    if not paired:
        return []

    thr = max(1e-4, min(0.9999, float(score_threshold)))
    raw_logit_thr = -math.log(1.0 / thr - 1.0)
    mw, mh = float(model_wh[0]), float(model_wh[1])

    all_boxes = []
    all_scores = []
    all_ids = []

    for gh, gw, cls_arr, cls_sc, box_arr, box_sc, box_ch in paired:
        stride_x = mw / float(gw)
        stride_y = mh / float(gh)
        cls_flat = cls_arr.reshape(-1, n_cls)
        if cls_arr.dtype != np.float32 and cls_sc is not None:
            cls_f = _apply_scale(cls_flat, cls_sc)
        else:
            cls_f = cls_flat.astype(np.float32, copy=False)

        max_logits = np.max(cls_f, axis=1)
        valid_idx = np.flatnonzero(max_logits >= raw_logit_thr)
        if valid_idx.size == 0:
            continue

        # Pre-cap per stride if noisy
        if valid_idx.size > 300:
            top = np.argpartition(max_logits[valid_idx], -300)[-300:]
            valid_idx = valid_idx[top]

        sub_logits = cls_f[valid_idx]
        cids = np.argmax(sub_logits, axis=1)
        top_logits = sub_logits[np.arange(valid_idx.size), cids]
        scores = 1.0 / (1.0 + np.exp(-np.clip(top_logits, -30.0, 30.0)))

        box_flat = box_arr.reshape(-1, box_ch)[valid_idx]
        if box_arr.dtype != np.float32 and box_sc is not None:
            box_f = _apply_scale(box_flat, box_sc)
        else:
            box_f = box_flat.astype(np.float32, copy=False)

        if box_ch == 4:
            # YOLO26 DFL-free direct LTRB anchor distances
            ltrb = box_f
        else:
            ltrb = np.sum(_softmax_dfl(box_f.reshape(-1, 4, reg_max)) * _DFL_WEIGHTS, axis=2)
        gy = (valid_idx // gw).astype(np.float32) + 0.5
        gx = (valid_idx % gw).astype(np.float32) + 0.5
        x1 = (gx - ltrb[:, 0]) * stride_x
        y1 = (gy - ltrb[:, 1]) * stride_y
        x2 = (gx + ltrb[:, 2]) * stride_x
        y2 = (gy + ltrb[:, 3]) * stride_y

        all_boxes.append(np.stack([x1, y1, x2, y2], axis=1))
        all_scores.append(scores)
        all_ids.append(cids)

    if not all_boxes:
        return []

    boxes = np.concatenate(all_boxes, axis=0)
    scores = np.concatenate(all_scores, axis=0)
    cids = np.concatenate(all_ids, axis=0)

    px, py = float(pad_xy[0]), float(pad_xy[1])
    fw, fh = float(frame_wh[0]), float(frame_wh[1])
    xyxy = np.stack([
        np.clip((boxes[:, 0] - px) / scale, 0.0, fw),
        np.clip((boxes[:, 1] - py) / scale, 0.0, fh),
        np.clip((boxes[:, 2] - px) / scale, 0.0, fw),
        np.clip((boxes[:, 3] - py) / scale, 0.0, fh),
    ], axis=1)

    keep = _nms_class_aware(xyxy, scores, cids, iou_thres=iou_threshold, top_k=top_k)
    dets: List[DosodDet] = []
    for k in keep:
        cid = int(cids[k])
        lbl = class_names[cid] if cid < len(class_names) else f'class_{cid}'
        lbl_norm = lbl.strip().lower()
        prop = classify_prop(lbl)
        if nursery_only:
            if prop is None:
                continue
            if exclude_competitors_when_nursery_only and lbl_norm in HOUSEHOLD_COMPETITOR_LABELS:
                continue
        bx = tuple(round(float(v), 1) for v in xyxy[k])
        if bx[2] - bx[0] < 2.0 or bx[3] - bx[1] < 2.0:
            continue
        dets.append(DosodDet(
            class_id=cid,
            label=lbl,
            score=round(float(scores[k]), 3),
            box=bx,
            group=prop['group'] if prop else None,
            label_zh=prop['label_zh'] if prop else lbl,
            icon=prop['icon'] if prop else '🔎',
            suggested_action=prop['suggested_action'] if prop else None,
            color=prop['color'] if prop else '#94a3b8',
        ))
    return dets


class YoloBpu6HeadDetector:
    """Native RDK X5 `hobot_dnn` 6-head YOLO11/YOLOv8 BPU detector (~13-17 ms @ 640x640)."""

    def __init__(
        self,
        model_path: str,
        *,
        vocab_path: Optional[str] = None,
        score_threshold: float = 0.28,
        iou_threshold: float = 0.45,
        top_k: int = 50,
        nursery_only: bool = True,
    ):
        from hobot_dnn import pyeasy_dnn as dnn
        self.model_path = str(model_path)
        self.score_threshold = float(score_threshold)
        self.iou_threshold = float(iou_threshold)
        self.top_k = int(top_k)
        self.nursery_only = bool(nursery_only)
        self.last_infer_ms = None
        self._backend = 'hobot_dnn_yolo_bpu'

        models = dnn.load(self.model_path)
        self._model = models[0]
        in_shape = list(self._model.inputs[0].properties.shape)
        # Expect NCHW (1, 3, H, W)
        self.model_h = int(in_shape[2]) if len(in_shape) == 4 else 640
        self.model_w = int(in_shape[3]) if len(in_shape) == 4 else 640

        self._out_scales = []
        inferred_c = None
        for out in self._model.outputs:
            props = out.properties
            sc = getattr(props, 'scale_data', None)
            self._out_scales.append(np.asarray(sc, dtype=np.float32) if sc is not None and len(sc) > 0 else None)
            sh = list(props.shape)
            if len(sh) == 4:
                ch = sh[-1] if sh[1] == sh[2] else sh[1]
                if ch not in (4, 64):
                    inferred_c = int(ch)

        if vocab_path:
            self.class_names = load_vocabulary(vocab_path, expected_classes=inferred_c)
        elif inferred_c == len(PRODUCT_NURSERY_V4_CLASSES):
            self.class_names = list(PRODUCT_NURSERY_V4_CLASSES)
        elif inferred_c == len(PRODUCT_NURSERY_V3_CLASSES):
            self.class_names = list(PRODUCT_NURSERY_V3_CLASSES)
        else:
            self.class_names = load_vocabulary(None, expected_classes=inferred_c)
        self.num_classes = len(self.class_names)
        log.info('Loaded YOLO 6-head BPU model=%s (%dx%d, classes=%d)',
                 self.model_path, self.model_w, self.model_h, self.num_classes)

    def detect(self, frame_bgr: np.ndarray, *, score_threshold: Optional[float] = None) -> List[DosodDet]:
        t0 = time.monotonic()
        fh, fw = frame_bgr.shape[:2]
        nv12, scale, pad_xy = preprocess_letterbox_nv12(frame_bgr, self.model_w, self.model_h)
        outs = self._model.forward(nv12)
        raw_arrays = [o.buffer for o in outs]
        self.last_infer_ms = round((time.monotonic() - t0) * 1000.0, 2)
        thr = self.score_threshold if score_threshold is None else float(score_threshold)
        return parse_yolo_bpu_6head_outputs(
            raw_arrays,
            self.class_names,
            output_scales=self._out_scales,
            model_wh=(self.model_w, self.model_h),
            scale=scale,
            pad_xy=pad_xy,
            frame_wh=(fw, fh),
            score_threshold=thr,
            iou_threshold=self.iou_threshold,
            top_k=self.top_k,
            nursery_only=self.nursery_only,
        )
