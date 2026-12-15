"""Face detection (YuNet, CPU, inside person ROIs), 5-point alignment and
quality scoring (size / blur / yaw / luma)."""
import hashlib
from dataclasses import dataclass, field

import numpy as np

# ArcFace 112x112 5-point template (eyes, nose, mouth corners).
TEMPLATE = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                     [41.5493, 92.3655], [70.7299, 92.2041]], np.float32)


@dataclass
class Face:
    box: tuple                 # x1,y1,x2,y2 frame pixels
    kps: np.ndarray            # (5,2) frame pixels
    score: float
    quality: dict = field(default_factory=dict)
    ok: bool = False


def _sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        h.update(f.read())
    return h.hexdigest()


class FaceDetector:
    def __init__(self, model_path, score=0.75, expected_sha256=None, max_side=320):
        import cv2
        if expected_sha256 and _sha(model_path) != expected_sha256:
            raise ValueError('face detector sha256 mismatch: %s' % model_path)
        self.net = cv2.FaceDetectorYN.create(model_path, '', (320, 320), score, 0.3, 50)
        self.max_side = max_side
        self._size = None

    def _run(self, img, ox=0, oy=0):
        """Letterbox into a fixed max_side x max_side canvas: changing YuNet's
        input size re-allocates the net, which costs more than inference."""
        import cv2
        h, w = img.shape[:2]
        S = self.max_side
        s = min(1.0, S / float(max(h, w)))
        if s < 1.0:
            img = cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))))
        canvas = np.zeros((S, S, 3), np.uint8)
        canvas[:img.shape[0], :img.shape[1]] = img
        if self._size != (S, S):
            self.net.setInputSize((S, S))
            self._size = (S, S)
        _, r = self.net.detect(canvas)
        out = []
        for d in (r if r is not None else []):
            x, y, bw, bh = d[:4] / s
            kps = d[4:14].reshape(5, 2) / s + (ox, oy)
            out.append(Face((ox + x, oy + y, ox + x + bw, oy + y + bh), kps.astype(np.float32), float(d[14])))
        return out

    def detect(self, frame, person_boxes=None, head_frac=0.6, max_persons=3):
        """Whole frame when person_boxes is None, else only the upper head_frac
        of up to ``max_persons`` largest person boxes (prevents CPU stall on crowds)."""
        if person_boxes is None:
            return self._run(frame)
        H, W = frame.shape[:2]
        ordered = sorted(
            person_boxes,
            key=lambda b: max(0.0, float(b[2]) - float(b[0])) * max(0.0, float(b[3]) - float(b[1])),
            reverse=True,
        )
        if max_persons and len(ordered) > int(max_persons):
            ordered = ordered[:int(max_persons)]
        faces = []
        for b in ordered:
            x1, y1, x2, y2 = [int(round(v)) for v in b[:4]]
            pw = x2 - x1
            x1, x2 = max(0, x1 - pw // 10), min(W, x2 + pw // 10)
            y1 = max(0, y1 - (y2 - y1) // 20)
            y2 = min(H, y1 + int((y2 - y1) * head_frac) + 1)
            if x2 - x1 < 24 or y2 - y1 < 24:
                continue
            faces += self._run(frame[y1:y2, x1:x2], x1, y1)
        return _nms(faces)


def _nms(faces, thr=0.5):
    faces = sorted(faces, key=lambda f: -f.score)
    keep = []
    for f in faces:
        if all(_iou(f.box, k.box) < thr for k in keep):
            keep.append(f)
    return keep


def _iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    i = ix * iy
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0.0


def align(frame, kps):
    import cv2
    M, _ = cv2.estimateAffinePartial2D(np.asarray(kps, np.float32), TEMPLATE, method=cv2.LMEDS)
    if M is None:
        raise ValueError('alignment failed')
    return cv2.warpAffine(frame, M, (112, 112), borderValue=0)


def assess(frame, face, q):
    """Fill face.quality / face.ok. Score 0..1 combines size, sharpness, frontalness."""
    import cv2
    x1, y1, x2, y2 = face.box
    side = min(x2 - x1, y2 - y1)
    le, re, nose = face.kps[0], face.kps[1], face.kps[2]
    eye_d = float(np.linalg.norm(re - le)) or 1.0
    mid = (le + re) / 2.0
    yaw = abs(float(nose[0] - mid[0])) / eye_d          # 0 = frontal
    crop = align(frame, face.kps)
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    blur = float(cv2.Laplacian(g, cv2.CV_64F).var())
    luma = float(g.mean())
    s_size = min(1.0, side / max(1e-6, 2.0 * q['min_side']))
    s_blur = min(1.0, blur / max(1e-6, 2.0 * q['min_blur']))
    s_yaw = max(0.0, 1.0 - yaw / max(1e-6, 2.0 * q['max_yaw']))
    score = round(0.3 * s_size + 0.3 * s_blur + 0.3 * s_yaw + 0.1 * min(1.0, face.score), 3)
    reasons = []
    if side < q['min_side']:
        reasons.append('too_small')
    if blur < q['min_blur']:
        reasons.append('blurry')
    if yaw > q['max_yaw']:
        reasons.append('not_frontal')
    if not q['min_luma'] <= luma <= q['max_luma']:
        reasons.append('bad_light')
    if score < q['min_score']:
        reasons.append('low_score')
    face.quality = {'side': round(float(side), 1), 'blur': round(blur, 1), 'yaw': round(yaw, 3),
                    'luma': round(luma, 1), 'det': round(face.score, 3), 'score': score, 'reasons': reasons}
    face.ok = not reasons
    return crop
