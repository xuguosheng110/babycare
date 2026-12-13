"""yolov8s-pose on the X5 BPU (rdk_model_zoo `ultralytics_yolo` sample).

Assets are pinned by SHA256 (models/manifest.json -> install.sh). Returns a
callable ``pose(frame_bgr) -> (boxes Nx4, scores N, kpts Nx17x3)`` in frame
pixels.  Camera-agnostic: input is any BGR frame.
"""
import hashlib
import importlib
import logging
import sys
from pathlib import Path

log = logging.getLogger('babycare.pose')

POSE_SOURCE = 'samples/vision/ultralytics_yolo/runtime/python/ultralytics_yolo_pose.py'


def _sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def load_pose(cfg):
    model = Path(cfg['model_path'])
    root = Path(cfg['zoo_root']).resolve()
    want = cfg.get('expected_model_sha256')
    if want and _sha(model) != want:
        raise ValueError('pose model sha256 mismatch: %s' % model)
    src = root / POSE_SOURCE
    want_src = cfg.get('expected_source_sha256')
    if want_src and _sha(src) != want_src:
        raise ValueError('pose wrapper sha256 mismatch: %s' % src)
    for p in (str(root), str(src.parent)):
        if p not in sys.path:
            sys.path.insert(0, p)
    logging.getLogger('Ultralytics_YOLO').setLevel(logging.WARNING)  # per-frame timing spam
    mod = importlib.import_module('ultralytics_yolo_pose')
    net = mod.UltralyticsYOLOPose(mod.UltralyticsYOLOPoseConfig(
        str(model), score_thres=float(cfg.get('score_thres', 0.25)), nms_thres=0.7, resize_type=1))

    def pose(frame_bgr):
        return net.predict(frame_bgr)
    return pose
