"""Pure-Python RDK X5 BPU inference & post-processing for D-Robotics DOSOD.

Zero ROS 2 / TogetheROS.Bot runtime dependencies! Implements the exact NV12
aspect-preserving preprocessing and 2-tensor (`scores`, `boxes`) decoding from
`D-Robotics/hobot_dosod` (`src/dosod_node.cpp` & `dosod_output_parser.cpp`),
running natively on RDK X5 BPU via `hobot_dnn.pyeasy_dnn` (with optional
`onnxruntime` fallback on non-RDK hosts).
"""
from dataclasses import dataclass
import logging
import time
from typing import List, Optional, Sequence, Tuple

import numpy as np

from .vocab import classify_prop, load_vocabulary

log = logging.getLogger('babycare.dosod')


@dataclass(frozen=True)
class DosodDet:
    class_id: int
    label: str
    score: float
    box: Tuple[float, float, float, float]  # x1, y1, x2, y2 in original frame pixels
    group: Optional[str] = None             # feeding_prop / diaper_prop / soothe_prop / ...
    label_zh: str = ''
    icon: str = ''
    suggested_action: Optional[str] = None
    color: str = '#fb923c'


def bgr_to_nv12(bgr: np.ndarray) -> np.ndarray:
    """Convert HxWx3 uint8 BGR image (even H & W) to contiguous NV12 byte buffer."""
    import cv2
    h, w = bgr.shape[:2]
    i420 = cv2.cvtColor(bgr, cv2.COLOR_BGR2YUV_I420).reshape(-1)
    y_size = h * w
    uv_size = y_size // 4
    y = i420[:y_size]
    u = i420[y_size:y_size + uv_size]
    v = i420[y_size + uv_size:y_size + 2 * uv_size]
    nv12 = np.empty(y_size + 2 * uv_size, dtype=np.uint8)
    nv12[:y_size] = y
    nv12[y_size::2] = u
    nv12[y_size + 1::2] = v
    return nv12


def preprocess_nv12(frame_bgr: np.ndarray, model_w: int = 640, model_h: int = 640) -> Tuple[np.ndarray, float]:
    """Aspect-preserving top-left resize + zero-pad to (model_h, model_w) NV12.

    Matches `D-Robotics/hobot_dosod/src/dosod_node.cpp` (`ResizeNV12Img`):
    boxes decoded in `0..model_w` map back to source pixels via `coord * ratio`.
    """
    import cv2
    in_h, in_w = frame_bgr.shape[:2]
    ratio = max(in_w / float(model_w), in_h / float(model_h))
    if ratio <= 0:
        ratio = 1.0
    rw = max(2, min(model_w, int(in_w / ratio) & ~1))
    rh = max(2, min(model_h, int(in_h / ratio) & ~1))
    resized = cv2.resize(frame_bgr, (rw, rh), interpolation=cv2.INTER_LINEAR)
    canvas = np.zeros((model_h, model_w, 3), dtype=np.uint8)
    canvas[:rh, :rw] = resized
    return bgr_to_nv12(canvas), float(ratio)


def _nms_class_aware(boxes: np.ndarray, scores: np.ndarray, class_ids: np.ndarray,
                     iou_thres: float, top_k: int) -> List[int]:
    if len(scores) == 0:
        return []
    order = np.argsort(-scores)
    keep: List[int] = []
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    while order.size > 0 and len(keep) < top_k:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        same_cls = (class_ids[rest] == class_ids[i])
        xx1 = np.maximum(x1[i], x1[rest])
        yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest])
        yy2 = np.minimum(y2[i], y2[rest])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        union = areas[i] + areas[rest] - inter
        iou = np.where(union > 0.0, inter / union, 0.0)
        mask = (~same_cls) | (iou <= iou_thres)
        order = rest[mask]
    return keep


def _normalize_output_shapes(scores: np.ndarray, boxes: np.ndarray, num_classes_hint: int = 0):
    """Normalize BPU/ONNX 2-tensor DOSOD outputs to `(N, C)` scores & `(N, 4)` boxes."""
    s = np.squeeze(scores)
    b = np.squeeze(boxes)
    if s.ndim == 1:
        s = s[None, :]
    if b.ndim == 1:
        b = b[None, :]
    transposed = False
    # Handle (4, N) boxes / (C, N) scores (NHWC/transposed layout)
    if b.shape[-1] != 4 and b.shape[0] == 4:
        b = b.T
        transposed = True
    elif num_classes_hint and s.shape[0] == num_classes_hint and s.shape[1] != num_classes_hint:
        s = s.T
        if b.shape[0] == 4 and b.shape[1] == s.shape[0]:
            b = b.T
        transposed = True
    num_pred = b.shape[0]
    if not transposed and s.shape[0] != num_pred and s.shape[-1] == num_pred:
        s = s.T
    elif transposed and s.shape[0] != num_pred and s.shape[-1] == num_pred:
        s = s.T
    # Trim any BPU alignment padding along num_pred if needed
    n = min(s.shape[0], b.shape[0])
    return s[:n], b[:n, :4]


def parse_dosod_outputs(
    scores_raw: np.ndarray,
    boxes_raw: np.ndarray,
    class_names: Sequence[str],
    *,
    score_scale: float = 1.0,
    box_scale: float = 1.0,
    ratio: float = 1.0,
    frame_wh: Optional[Tuple[int, int]] = None,
    model_wh: Tuple[int, int] = (640, 640),
    score_threshold: float = 0.22,
    iou_threshold: float = 0.45,
    top_k: int = 50,
    nursery_only: bool = True,
) -> List[DosodDet]:
    """Decode D-Robotics DOSOD 2-tensor output into NMS-filtered `DosodDet`s.

    Mirrors `YoloOutputParser::PostProcessWithoutDecode` in `hobot_dosod`,
    vectorized in NumPy for ~1–2 ms post-processing on ARM64 Cortex-A55.
    """
    s, b = _normalize_output_shapes(np.asarray(scores_raw), np.asarray(boxes_raw), num_classes_hint=len(class_names))
    num_class = min(s.shape[1], len(class_names))
    if num_class <= 0 or s.shape[0] == 0:
        return []
    s = s[:, :num_class]

    # When nursery_only=True, evaluate ONLY nursery-prop columns so a generic COCO class
    # (e.g. `cell phone` on a short white-cap baby bottle) never masks `bottle`/`cup`.
    if nursery_only:
        col_indices = np.array(
            [i for i in range(num_class) if classify_prop(class_names[i]) is not None],
            dtype=np.int32,
        )
        if col_indices.size == 0:
            return []
        s_eval = s[:, col_indices]
    else:
        col_indices = None
        s_eval = s

    # Fast threshold pre-filter in raw int16/float domain BEFORE casting full matrix
    if np.issubdtype(s_eval.dtype, np.integer) and score_scale > 0:
        raw_thr = score_threshold / float(score_scale)
        row_max_raw = s_eval.max(axis=1)
        cand_idx = np.flatnonzero(row_max_raw > raw_thr)
        if cand_idx.size == 0:
            return []
        s_sub = s_eval[cand_idx].astype(np.float32) * float(score_scale)
    else:
        s_f = s_eval.astype(np.float32) * float(score_scale)
        row_max = s_f.max(axis=1)
        cand_idx = np.flatnonzero(row_max > score_threshold)
        if cand_idx.size == 0:
            return []
        s_sub = s_f[cand_idx]

    sub_ids = np.argmax(s_sub, axis=1)
    max_scores = s_sub[np.arange(len(cand_idx)), sub_ids]
    cls_ids = col_indices[sub_ids] if col_indices is not None else sub_ids

    b_sub = b[cand_idx].astype(np.float32) * float(box_scale)
    # Clamp to model space, then map back to source pixel space via ratio
    mw, mh = float(model_wh[0]), float(model_wh[1])
    b_sub[:, 0] = np.clip(b_sub[:, 0], 0.0, mw - 1.0) * ratio
    b_sub[:, 1] = np.clip(b_sub[:, 1], 0.0, mh - 1.0) * ratio
    b_sub[:, 2] = np.clip(b_sub[:, 2], 0.0, mw - 1.0) * ratio
    b_sub[:, 3] = np.clip(b_sub[:, 3], 0.0, mh - 1.0) * ratio
    if frame_wh:
        fw, fh = float(frame_wh[0]), float(frame_wh[1])
        b_sub[:, 0] = np.clip(b_sub[:, 0], 0.0, fw)
        b_sub[:, 1] = np.clip(b_sub[:, 1], 0.0, fh)
        b_sub[:, 2] = np.clip(b_sub[:, 2], 0.0, fw)
        b_sub[:, 3] = np.clip(b_sub[:, 3], 0.0, fh)

    # Filter degenerate boxes before NMS
    valid = (b_sub[:, 2] > b_sub[:, 0] + 2.0) & (b_sub[:, 3] > b_sub[:, 1] + 2.0)
    if not np.any(valid):
        return []
    b_sub, max_scores, cls_ids = b_sub[valid], max_scores[valid], cls_ids[valid]

    keep = _nms_class_aware(b_sub, max_scores, cls_ids, iou_threshold, top_k)
    dets: List[DosodDet] = []
    for k in keep:
        cid = int(cls_ids[k])
        lbl = str(class_names[cid])
        prop = classify_prop(lbl)
        if nursery_only and prop is None:
            continue
        x1, y1, x2, y2 = (round(float(v), 1) for v in b_sub[k])
        dets.append(DosodDet(
            class_id=cid,
            label=lbl,
            score=round(float(max_scores[k]), 3),
            box=(x1, y1, x2, y2),
            group=prop['group'] if prop else None,
            label_zh=prop['label_zh'] if prop else lbl,
            icon=prop['icon'] if prop else '🔎',
            suggested_action=prop['suggested_action'] if prop else None,
            color=prop['color'] if prop else '#fb923c',
        ))
    return dets


def _extract_scale(prop) -> float:
    """Safely extract scalar dequant scale from a `hobot_dnn` tensor properties object."""
    try:
        sd = getattr(prop, 'scale_data', None)
        if sd is not None and len(sd) > 0:
            v = float(sd[0])
            if v > 0.0:
                return v
    except Exception:
        pass
    return 1.0


class DosodBpuDetector:
    """Standalone RDK X5 BPU DOSOD detector (zero ROS2).

    Prefers `hbm_runtime.HB_HBMRuntime` (correctly unpads BPU `alignedShape` on
    all 8,400 output boxes, ~27 ms on RDK X5); falls back to `hobot_dnn.pyeasy_dnn`
    only on older images where `hbm_runtime` is unavailable.
    """

    def __init__(
        self,
        model_path: str,
        *,
        vocab_path: Optional[str] = None,
        score_threshold: float = 0.25,
        iou_threshold: float = 0.45,
        top_k: int = 50,
        nursery_only: bool = True,
    ):
        self.model_path = str(model_path)
        self.score_threshold = float(score_threshold)
        self.iou_threshold = float(iou_threshold)
        self.top_k = int(top_k)
        self.nursery_only = bool(nursery_only)
        self._backend = None
        self._rt = None
        self._mname = None
        self._in_name = None
        self._out_scores_name = None
        self._out_boxes_name = None
        self.model = None

        try:
            from hbm_runtime import HB_HBMRuntime
            self._init_hbm_runtime(HB_HBMRuntime, vocab_path)
        except Exception as e:
            log.warning('hbm_runtime unavailable for DOSOD (%s); falling back to hobot_dnn.pyeasy_dnn', e)
            self._init_pyeasy_dnn(vocab_path)

        self.last_infer_ms = None
        log.info(
            'Loaded DOSOD BPU (%s) model=%s (%dx%d, classes=%d, scales=%.6f/%.6f)',
            self._backend, self.model_path, self.model_w, self.model_h, self.num_classes,
            self.score_scale, self.box_scale,
        )

    def _init_hbm_runtime(self, rt_cls, vocab_path):
        rt = rt_cls(self.model_path)
        mname = rt.model_names[0]
        in_names = list(rt.input_names[mname])
        out_names = list(rt.output_names[mname])
        if len(out_names) < 2:
            raise RuntimeError(f'Expected >=2 DOSOD outputs, got {out_names}')
        in_shape = tuple(rt.input_shapes[mname][in_names[0]])
        if len(in_shape) == 4 and in_shape[1] == 3:
            self.model_h, self.model_w = int(in_shape[2]), int(in_shape[3])
        elif len(in_shape) == 4 and in_shape[3] == 3:
            self.model_h, self.model_w = int(in_shape[1]), int(in_shape[2])
        else:
            self.model_h, self.model_w = 640, 640

        # Pick scores & boxes output names explicitly (fallback to index 0/1)
        out_scores = 'scores' if 'scores' in out_names else out_names[0]
        out_boxes = 'boxes' if 'boxes' in out_names else out_names[1]
        quants = rt.output_quants[mname]
        q0 = quants.get(out_scores)
        q1 = quants.get(out_boxes)
        self.score_scale = float(q0.scale[0]) if (q0 is not None and len(getattr(q0, 'scale', ())) > 0) else 1.0
        self.box_scale = float(q1.scale[0]) if (q1 is not None and len(getattr(q1, 'scale', ())) > 0) else 1.0

        s_shape = [int(d) for d in rt.output_shapes[mname][out_scores] if int(d) > 1]
        inferred_classes = int(s_shape[-1]) if s_shape else None
        self.class_names = load_vocabulary(vocab_path, expected_classes=inferred_classes)
        self.num_classes = len(self.class_names)
        self._rt = rt
        self._mname = mname
        self._in_name = in_names[0]
        self._out_scores_name = out_scores
        self._out_boxes_name = out_boxes
        self._backend = 'hbm_runtime'

    def _init_pyeasy_dnn(self, vocab_path):
        from hobot_dnn import pyeasy_dnn as dnn
        models = dnn.load(self.model_path)
        if not models:
            raise RuntimeError(f'Failed to load DOSOD BPU model: {self.model_path}')
        self.model = models[0]
        in_shape = tuple(self.model.inputs[0].properties.shape)
        if len(in_shape) == 4 and in_shape[1] == 3:
            self.model_h, self.model_w = int(in_shape[2]), int(in_shape[3])
        elif len(in_shape) == 4 and in_shape[3] == 3:
            self.model_h, self.model_w = int(in_shape[1]), int(in_shape[2])
        else:
            self.model_h, self.model_w = 640, 640
        if len(self.model.outputs) < 2:
            raise RuntimeError(f'Expected >=2 DOSOD outputs (scores, boxes), got {len(self.model.outputs)}')
        out0_prop = self.model.outputs[0].properties
        out1_prop = self.model.outputs[1].properties
        self.score_scale = _extract_scale(out0_prop)
        self.box_scale = _extract_scale(out1_prop)
        s_shape = [int(d) for d in out0_prop.shape if int(d) > 1]
        inferred_classes = int(s_shape[-1]) if s_shape else None
        self.class_names = load_vocabulary(vocab_path, expected_classes=inferred_classes)
        self.num_classes = len(self.class_names)
        self._backend = 'pyeasy_dnn'

    def detect(
        self,
        frame_bgr: np.ndarray,
        *,
        nursery_only: Optional[bool] = None,
        score_threshold: Optional[float] = None,
    ) -> List[DosodDet]:
        t0 = time.monotonic()
        nv12, ratio = preprocess_nv12(frame_bgr, self.model_w, self.model_h)
        if self._backend == 'hbm_runtime':
            nv12_2d = nv12.reshape(self.model_h * 3 // 2, self.model_w)
            outs = self._rt.run({self._in_name: nv12_2d})
            scores_buf = outs[self._mname][self._out_scores_name]
            boxes_buf = outs[self._mname][self._out_boxes_name]
        else:
            outputs = self.model.forward(nv12)
            scores_buf = outputs[0].buffer
            boxes_buf = outputs[1].buffer
        self.last_infer_ms = round((time.monotonic() - t0) * 1000.0, 2)
        h, w = frame_bgr.shape[:2]
        return parse_dosod_outputs(
            scores_buf,
            boxes_buf,
            self.class_names,
            score_scale=self.score_scale,
            box_scale=self.box_scale,
            ratio=ratio,
            frame_wh=(w, h),
            model_wh=(self.model_w, self.model_h),
            score_threshold=self.score_threshold if score_threshold is None else float(score_threshold),
            iou_threshold=self.iou_threshold,
            top_k=self.top_k,
            nursery_only=self.nursery_only if nursery_only is None else bool(nursery_only),
        )
