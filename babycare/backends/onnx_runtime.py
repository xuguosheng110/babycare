"""Portable ONNX Runtime person detector backend for non-X5 boards & PCs.

Supports standard Ultralytics YOLOv8/YOLO11/YOLO26 ONNX exports (NCHW float32
640x640 input, [1, 4+C, N] or [1, N, 6] output) so Babycare can run on RK3588,
RDK S100/S600, Jetson, or x86 competition hosts by switching one config field.
"""
import numpy as np

from .base import PersonDetectorBackend


def is_available():
    try:
        import onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def _letterbox(frame_bgr, size=640):
    import cv2
    h, w = frame_bgr.shape[:2]
    scale = min(size / w, size / h)
    nw, nh = int(round(w * scale)), int(round(h * scale))
    resized = cv2.resize(frame_bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
    pad_x, pad_y = (size - nw) // 2, (size - nh) // 2
    canvas = np.full((size, size, 3), 114, dtype=np.uint8)
    canvas[pad_y:pad_y + nh, pad_x:pad_x + nw] = resized
    rgb = canvas[:, :, ::-1].astype(np.float32) / 255.0
    tensor = np.transpose(rgb, (2, 0, 1))[None, ...]
    return tensor, scale, pad_x, pad_y


def _nms(boxes, scores, iou_thr=0.5):
    if len(boxes) == 0:
        return []
    order = np.argsort(-scores)
    keep = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(boxes[i, 0], boxes[rest, 0])
        yy1 = np.maximum(boxes[i, 1], boxes[rest, 1])
        xx2 = np.minimum(boxes[i, 2], boxes[rest, 2])
        yy2 = np.minimum(boxes[i, 3], boxes[rest, 3])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        a1 = (boxes[i, 2] - boxes[i, 0]) * (boxes[i, 3] - boxes[i, 1])
        a2 = (boxes[rest, 2] - boxes[rest, 0]) * (boxes[rest, 3] - boxes[rest, 1])
        iou = inter / np.maximum(a1 + a2 - inter, 1e-6)
        order = rest[iou < iou_thr]
    return keep


class OnnxPersonBackend(PersonDetectorBackend):
    name = 'onnxruntime'

    def __init__(self, settings, person_score=0.25):
        import onnxruntime as ort
        self.person_score = float(person_score)
        self.input_size = int(settings.get('input_size', 640))
        providers = settings.get('providers') or ort.get_available_providers()
        self.sess = ort.InferenceSession(settings['model_path'], providers=providers)
        self.inp_name = self.sess.get_inputs()[0].name

    def is_healthy(self, frame_bgr):
        if frame_bgr is None or frame_bgr.ndim != 3 or frame_bgr.shape[2] != 3:
            return False
        h, w = frame_bgr.shape[:2]
        if not (16 <= w <= 3840 and 16 <= h <= 2160):
            return False
        mean = float(frame_bgr.mean())
        return 8.0 <= mean <= 248.0

    def predict(self, frame_bgr):
        tensor, scale, pad_x, pad_y = _letterbox(frame_bgr, self.input_size)
        raw = np.asarray(self.sess.run(None, {self.inp_name: tensor})[0])
        if raw.ndim == 3:
            raw = raw[0]
        # Case A: end-to-end [N, 6] (x1, y1, x2, y2, score, class_id)
        if raw.ndim == 2 and raw.shape[1] == 6:
            keep = (raw[:, 5] == 0) & (raw[:, 4] >= self.person_score)
            sel = raw[keep]
            if sel.size == 0:
                return [], []
            boxes = sel[:, :4].copy()
            scores = sel[:, 4].astype(float)
        else:
            # Case B: standard Ultralytics [4+C, N] -> transpose to [N, 4+C]
            if raw.shape[0] < raw.shape[1]:
                raw = raw.T
            person_scores = raw[:, 4]
            mask = person_scores >= self.person_score
            sel = raw[mask]
            if sel.size == 0:
                return [], []
            cx, cy, bw, bh = sel[:, 0], sel[:, 1], sel[:, 2], sel[:, 3]
            boxes = np.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], axis=1)
            scores = sel[:, 4].astype(float)
            idx = _nms(boxes, scores, iou_thr=0.55)
            boxes, scores = boxes[idx], scores[idx]
        boxes[:, [0, 2]] = (boxes[:, [0, 2]] - pad_x) / scale
        boxes[:, [1, 3]] = (boxes[:, [1, 3]] - pad_y) / scale
        h, w = frame_bgr.shape[:2]
        boxes[:, [0, 2]] = np.clip(boxes[:, [0, 2]], 0, w)
        boxes[:, [1, 3]] = np.clip(boxes[:, [1, 3]], 0, h)
        return boxes.tolist(), scores.tolist()
