"""Cross-platform custom nursery YOLO11/YOLOv8 ONNX prop detector.

Drop-in sibling to `DosodBpuDetector` for `DosodActionSupplement`:
  * Runs custom fine-tuned nursery models (e.g. `babycare_nursery_yolo11n.onnx`
    detecting `baby bottle`, `pacifier`, `diaper`, `wet wipes`, `crib`, `baby`)
    on RDK X5 (before/alongside BPU `.bin` compilation) AND any non-X5 board
    (Raspberry Pi, Orange Pi, Jetson, x86).
  * Uses `onnxruntime` when installed, transparently falling back to OpenCV DNN
    (`cv2.dnn.readNetFromONNX`) with zero extra dependencies.
"""
import logging
import time
from typing import List, Optional, Sequence, Tuple

import numpy as np

from .detector import DosodDet, _nms_class_aware
from .vocab import classify_prop, load_vocabulary

log = logging.getLogger('babycare.dosod.onnx')

DEFAULT_NURSERY_CLASSES = (
    'baby bottle',
    'pacifier',
    'diaper',
    'crib',
)


def parse_yolo_onnx_output(
    raw_out: np.ndarray,
    class_names: Sequence[str],
    *,
    ratio: float,
    pad_xy: Tuple[float, float] = (0.0, 0.0),
    frame_wh: Tuple[int, int],
    score_threshold: float = 0.25,
    iou_threshold: float = 0.45,
    top_k: int = 50,
    nursery_only: bool = True,
) -> List[DosodDet]:
    """Decode Ultralytics YOLO11/YOLOv8 ONNX output `(1, 4+C, N)` or `(1, N, 4+C)`."""
    arr = np.squeeze(np.asarray(raw_out, dtype=np.float32))
    if arr.ndim != 2:
        return []
    n_cls = len(class_names)
    # Standard Ultralytics export is (4 + C, N); transpose to (N, 4 + C)
    if arr.shape[0] == 4 + n_cls and arr.shape[1] != 4 + n_cls:
        arr = arr.T
    if arr.shape[1] < 4 + n_cls:
        n_cls = max(0, arr.shape[1] - 4)
        if n_cls == 0:
            return []

    boxes_xywh = arr[:, :4]
    cls_scores = arr[:, 4:4 + n_cls]
    if cls_scores.size == 0:
        return []

    cls_ids = cls_scores.argmax(axis=1)
    max_sc = cls_scores[np.arange(cls_scores.shape[0]), cls_ids]
    mask = max_sc >= float(score_threshold)
    if not np.any(mask):
        return []

    boxes_xywh = boxes_xywh[mask]
    cls_ids = cls_ids[mask]
    max_sc = max_sc[mask]

    # Pre-cap before NMS for fast ARM64 CPU execution
    if max_sc.size > 300:
        idx = np.argpartition(max_sc, -300)[-300:]
        boxes_xywh, cls_ids, max_sc = boxes_xywh[idx], cls_ids[idx], max_sc[idx]

    cx, cy, bw, bh = boxes_xywh[:, 0], boxes_xywh[:, 1], boxes_xywh[:, 2], boxes_xywh[:, 3]
    px, py = float(pad_xy[0]), float(pad_xy[1])
    x1 = (cx - 0.5 * bw - px) / ratio
    y1 = (cy - 0.5 * bh - py) / ratio
    x2 = (cx + 0.5 * bw - px) / ratio
    y2 = (cy + 0.5 * bh - py) / ratio
    fw, fh = float(frame_wh[0]), float(frame_wh[1])
    xyxy = np.stack([
        np.clip(x1, 0.0, fw),
        np.clip(y1, 0.0, fh),
        np.clip(x2, 0.0, fw),
        np.clip(y2, 0.0, fh),
    ], axis=1)

    keep = _nms_class_aware(xyxy, max_sc, cls_ids, iou_thres=iou_threshold, top_k=top_k)
    dets: List[DosodDet] = []
    for k in keep:
        cid = int(cls_ids[k])
        lbl = class_names[cid] if cid < len(class_names) else f'class_{cid}'
        prop = classify_prop(lbl)
        if nursery_only and prop is None:
            continue
        bx = tuple(round(float(v), 1) for v in xyxy[k])
        if bx[2] - bx[0] < 2.0 or bx[3] - bx[1] < 2.0:
            continue
        dets.append(DosodDet(
            class_id=cid,
            label=lbl,
            score=round(float(max_sc[k]), 3),
            box=bx,
            group=prop['group'] if prop else None,
            label_zh=prop['label_zh'] if prop else lbl,
            icon=prop['icon'] if prop else '🔎',
            suggested_action=prop['suggested_action'] if prop else None,
            color=prop['color'] if prop else '#fb923c',
        ))
    return dets


class NurseryOnnxDetector:
    """Custom nursery YOLO11/YOLOv8 ONNX detector (onnxruntime -> OpenCV DNN fallback)."""

    def __init__(
        self,
        model_path: str,
        *,
        vocab_path: Optional[str] = None,
        score_threshold: float = 0.25,
        iou_threshold: float = 0.45,
        top_k: int = 50,
        nursery_only: bool = True,
        imgsz: int = 416,
        threads: int = 4,
    ):
        self.model_path = str(model_path)
        self.score_threshold = float(score_threshold)
        self.iou_threshold = float(iou_threshold)
        self.top_k = int(top_k)
        self.nursery_only = bool(nursery_only)
        self.model_w = int(imgsz)
        self.model_h = int(imgsz)
        self.last_infer_ms = None
        self._ort = None
        self._in_name = None
        self._cv_net = None

        try:
            import onnxruntime as ort
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = max(1, int(threads))
            opts.inter_op_num_threads = 1
            self._ort = ort.InferenceSession(self.model_path, sess_options=opts, providers=['CPUExecutionProvider'])
            inp = self._ort.get_inputs()[0]
            self._in_name = inp.name
            if len(inp.shape) == 4 and isinstance(inp.shape[2], int) and isinstance(inp.shape[3], int):
                self.model_h, self.model_w = int(inp.shape[2]), int(inp.shape[3])
            out_shape = self._ort.get_outputs()[0].shape
            inferred_c = (int(out_shape[1]) - 4) if (len(out_shape) == 3 and isinstance(out_shape[1], int) and out_shape[1] > 4) else None
            self._backend = 'onnxruntime'
        except Exception:
            import cv2
            self._cv_net = cv2.dnn.readNetFromONNX(self.model_path)
            inferred_c = None
            self._backend = 'opencv_dnn'

        if vocab_path:
            self.class_names = load_vocabulary(vocab_path, expected_classes=inferred_c)
        elif inferred_c == len(DEFAULT_NURSERY_CLASSES) or inferred_c is None:
            self.class_names = list(DEFAULT_NURSERY_CLASSES)
        else:
            self.class_names = load_vocabulary(None, expected_classes=inferred_c)
        self.num_classes = len(self.class_names)
        log.info('Loaded Nursery ONNX (%s) model=%s (%dx%d, classes=%d)',
                 self._backend, self.model_path, self.model_w, self.model_h, self.num_classes)

    def _letterbox(self, frame_bgr: np.ndarray):
        import cv2
        fh, fw = frame_bgr.shape[:2]
        ratio = min(self.model_w / float(fw), self.model_h / float(fh))
        nw, nh = int(round(fw * ratio)), int(round(fh * ratio))
        pad_x = (self.model_w - nw) * 0.5
        pad_y = (self.model_h - nh) * 0.5
        rsz = cv2.resize(frame_bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
        canvas = np.full((self.model_h, self.model_w, 3), 114, dtype=np.uint8)
        ox, oy = int(round(pad_x)), int(round(pad_y))
        canvas[oy:oy + nh, ox:ox + nw] = rsz
        rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)
        blob = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None].astype(np.float32) / 255.0)
        return blob, ratio, (float(ox), float(oy)), (fw, fh)

    def detect(self, frame_bgr: np.ndarray, *, score_threshold: Optional[float] = None) -> List[DosodDet]:
        t0 = time.monotonic()
        blob, ratio, pad_xy, frame_wh = self._letterbox(frame_bgr)
        if self._ort is not None:
            out = self._ort.run(None, {self._in_name: blob})[0]
        else:
            self._cv_net.setInput(blob)
            out = self._cv_net.forward()
        self.last_infer_ms = round((time.monotonic() - t0) * 1000.0, 2)
        thr = self.score_threshold if score_threshold is None else float(score_threshold)
        return parse_yolo_onnx_output(
            out, self.class_names, ratio=ratio, pad_xy=pad_xy, frame_wh=frame_wh,
            score_threshold=thr, iou_threshold=self.iou_threshold,
            top_k=self.top_k, nursery_only=self.nursery_only,
        )
