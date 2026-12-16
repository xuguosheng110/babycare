"""BPU 17-keypoint Pose loader for RDK X5 (supports both YOLOv8/11-Pose and YOLO26-Pose).

Assets are pinned by SHA256 (models/manifest.json -> install.sh). Returns a
callable ``pose(frame_bgr) -> (boxes Nx4, scores N, kpts Nx17x3)`` in frame
pixels.  Camera-agnostic: input is any BGR frame.
"""
import hashlib
import importlib
import logging
import sys
from pathlib import Path

import numpy as np

log = logging.getLogger('babycare.pose')

POSE_SOURCE = 'samples/vision/ultralytics_yolo/runtime/python/ultralytics_yolo_pose.py'
YOLO26_POSE_SOURCE = 'samples/vision/yolo26/runtime/python/yolo26_pose.py'


def _sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def normalize_pose_outputs(raw):
    """Normalize either legacy ``(boxes, scores, kpts)`` tuple (YOLOv8/11-Pose)
    or official OE 1.2.8 ``List[Dict]`` (YOLO26-Pose ``[{'box', 'score', 'kpts'}]``)
    into ``(boxes Nx4 float32, scores N float32, kpts Nx17x3 float32)``."""
    if raw is None:
        return (
            np.zeros((0, 4), dtype=np.float32),
            np.zeros((0,), dtype=np.float32),
            np.zeros((0, 17, 3), dtype=np.float32),
        )
    if isinstance(raw, tuple) and len(raw) == 3:
        boxes, scores, kpts = raw
        return (
            np.asarray(boxes, dtype=np.float32).reshape(-1, 4),
            np.asarray(scores, dtype=np.float32).reshape(-1),
            np.asarray(kpts, dtype=np.float32).reshape(-1, 17, 3),
        )
    if isinstance(raw, list):
        if not raw:
            return (
                np.zeros((0, 4), dtype=np.float32),
                np.zeros((0,), dtype=np.float32),
                np.zeros((0, 17, 3), dtype=np.float32),
            )
        boxes = np.asarray([d['box'] for d in raw], dtype=np.float32).reshape(-1, 4)
        scores = np.asarray([d['score'] for d in raw], dtype=np.float32).reshape(-1)
        kpts = np.asarray([d['kpts'] for d in raw], dtype=np.float32).reshape(-1, 17, 3)
        return boxes, scores, kpts
    raise TypeError('unsupported pose output type: %s' % type(raw).__name__)


def _is_yolo26_pose(cfg, model_path: Path) -> bool:
    fam = str(cfg.get('model_family') or '').strip().lower()
    if fam in ('yolo26', 'yolo26_pose', 'yolo26-pose'):
        return True
    if fam in ('ultralytics', 'yolov8', 'yolo11'):
        return False
    return 'yolo26' in model_path.name.lower()


def load_pose(cfg):
    model = Path(cfg['model_path'])
    root = Path(cfg['zoo_root']).resolve()
    want = cfg.get('expected_model_sha256')
    if want and _sha(model) != want:
        raise ValueError('pose model sha256 mismatch: %s' % model)

    is_y26 = _is_yolo26_pose(cfg, model)
    if cfg.get('source_path'):
        src = Path(cfg['source_path']).resolve()
    else:
        rel = cfg.get('source_rel') or (YOLO26_POSE_SOURCE if is_y26 else POSE_SOURCE)
        src = root / rel

    want_src = cfg.get('expected_source_sha256')
    if want_src and _sha(src) != want_src:
        raise ValueError('pose wrapper sha256 mismatch: %s' % src)

    for p in (str(root), str(src.parent)):
        if p not in sys.path:
            sys.path.insert(0, p)

    score_thres = float(cfg.get('score_thres', 0.25))
    nms_thres = float(cfg.get('nms_thres', 0.7))

    if is_y26:
        logging.getLogger('YOLO26_Pose').setLevel(logging.WARNING)
        mod = importlib.import_module('yolo26_pose')
        net = mod.YOLO26Pose(mod.YOLO26PoseConfig(
            str(model), score_thres=score_thres, nms_thres=nms_thres, resize_type=1))
    else:
        logging.getLogger('Ultralytics_YOLO').setLevel(logging.WARNING)  # per-frame timing spam
        mod = importlib.import_module('ultralytics_yolo_pose')
        net = mod.UltralyticsYOLOPose(mod.UltralyticsYOLOPoseConfig(
            str(model), score_thres=score_thres, nms_thres=nms_thres, resize_type=1))

    def pose(frame_bgr):
        return normalize_pose_outputs(net.predict(frame_bgr))

    return pose
