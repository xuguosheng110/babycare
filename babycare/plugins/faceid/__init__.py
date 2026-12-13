"""Face plugin (default OFF). faceID.hbm embeddings on the X5 BPU, YuNet face
detection on CPU inside person boxes, local sqlite face DB, 10 s voting.

Config: /etc/babycare/faceid.json. Missing file or enabled=false -> the gate
never imports BPU/face code and behaves exactly as before. Face data lives
only on the board (db_path, default /var/lib/babycare/faceid/faces.db, 0700).
"""
import copy
import json
import logging
import os

log = logging.getLogger('babycare.faceid')

DEFAULT_PATH = '/etc/babycare/faceid.json'
DEFAULTS = {
    'enabled': False,
    'db_path': '/var/lib/babycare/faceid/faces.db',
    'embed_model': '/opt/babycare/models/faceid/faceID.hbm',
    'embed_sha256': 'aa3ab3230f0957bc60a9b0c3dbd21e7900a14fe7aa7b1031f3b78fb0e0ab7ce1',
    'detect_model': '/opt/babycare/models/faceid/face_detection_yunet_2023mar.onnx',
    'detect_sha256': '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4',
    'detect_score': 0.75,
    'interval_s': 1.0,          # <=1 face pass per second, only when persons present
    'head_frac': 0.6,           # search faces in the upper part of each person box
    'max_side': 320,            # ROI is downscaled to this before YuNet
    'match_thres': 0.70,
    'match_margin': 0.03,
    'quality': {'min_side': 40, 'min_blur': 60.0, 'max_yaw': 0.35,
                'min_luma': 40.0, 'max_luma': 220.0, 'min_score': 0.5},
    'vote': {'window_s': 10.0, 'min_hits': 3, 'lock_s': 30.0},
    'event_keep_s': 86400.0,
    'baby_refresh_days': 30,
}


def merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_faceid_config(path=None):
    path = path or DEFAULT_PATH
    if not os.path.exists(path):
        return dict(DEFAULTS)
    with open(path) as f:
        return merge(DEFAULTS, json.load(f))


def build_faceid(cfg):
    """FacePlugin or None. Any load failure is logged and returns None so the
    gate keeps running unchanged."""
    if not cfg or not cfg.get('enabled'):
        return None
    try:
        from .plugin import FacePlugin
        return FacePlugin(cfg)
    except Exception:
        log.exception('faceid plugin unavailable; gate continues without it')
        return None
