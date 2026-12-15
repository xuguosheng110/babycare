"""Optional zero-ROS2 D-Robotics DOSOD open-vocabulary prop-detection plugin.

Default OFF when `/etc/babycare/dosod.json` is absent or `enabled: false`.
Never blocks core perception (`babycare-gate`): any missing model or BPU runtime
error logs a warning and fails open cleanly.
"""
import copy
import json
import logging
import os

from .detector import DosodBpuDetector, DosodDet, parse_dosod_outputs, preprocess_nv12
from .onnx_detector import DEFAULT_NURSERY_CLASSES, NurseryOnnxDetector, parse_yolo_onnx_output
from .supplement import DosodActionSupplement
from .vocab import COCO80_NAMES, PROP_GROUPS, classify_prop, load_vocabulary

log = logging.getLogger('babycare.dosod')

DEFAULTS = {
    'enabled': False,
    'model_path': '/opt/babycare/models/dosod/dosod_mlp3x_s_rep-int8.bin',
    'vocab_path': '',
    'score_threshold': 0.25,
    'iou_threshold': 0.45,
    'top_k': 50,
    'nursery_only': True,
    'interval_s': 0.8,
    'active_interval_s': 0.4,
    'active_motion_threshold': 0.022,
    'recheck_enabled': True,
    'recheck_min_score': 0.14,
    'recheck_high_skip': 0.55,
    'recheck_cooldown_s': 0.8,
    'recheck_crop_scale': 3.2,
    'recheck_min_crop_px': 280,
    'window_s': 20.0,
    'min_hits': 2,
    'emit_cooldown_s': 45.0,
    'require_trigger': True,
    'require_hoi': True,
    'hoi_pad_frac': 0.06,
    'min_prop_px': 14.0,
    'static_bg_after_s': 120.0,
    'static_bg_iou': 0.85,
    'static_bg_memory_s': 14400.0,
}


def load_dosod_config(path=None):
    cfg = copy.deepcopy(DEFAULTS)
    p = path or os.environ.get('BABYCARE_DOSOD_CONFIG') or '/etc/babycare/dosod.json'
    if p and os.path.isfile(p):
        try:
            data = json.loads(open(p, encoding='utf-8').read())
            if isinstance(data, dict):
                for k in cfg:
                    if k in data:
                        cfg[k] = data[k]
        except (OSError, json.JSONDecodeError, TypeError):
            pass
    return cfg


def build_dosod(cfg):
    """Build a `DosodActionSupplement` or return None if disabled/unavailable."""
    if not cfg or not cfg.get('enabled'):
        return None
    mpath = cfg.get('model_path') or ''
    if not mpath or not os.path.isfile(mpath):
        log.warning('DOSOD enabled but model file missing: %s (run scripts/download_dosod_model.sh)', mpath)
        return None
    try:
        if mpath.lower().endswith('.onnx'):
            det = NurseryOnnxDetector(
                mpath,
                vocab_path=cfg.get('vocab_path') or None,
                score_threshold=float(cfg.get('score_threshold', 0.28)),
                iou_threshold=float(cfg.get('iou_threshold', 0.45)),
                top_k=int(cfg.get('top_k', 50)),
                nursery_only=bool(cfg.get('nursery_only', True)),
                threads=int(cfg.get('threads', 4)),
            )
        else:
            det = DosodBpuDetector(
                mpath,
                vocab_path=cfg.get('vocab_path') or None,
                score_threshold=float(cfg.get('score_threshold', 0.22)),
                iou_threshold=float(cfg.get('iou_threshold', 0.45)),
                top_k=int(cfg.get('top_k', 50)),
                nursery_only=bool(cfg.get('nursery_only', True)),
            )
        return DosodActionSupplement(det, cfg)
    except Exception:
        log.exception('Failed to initialize DOSOD BPU plugin (failing open)')
        return None


__all__ = [
    'COCO80_NAMES',
    'DEFAULT_NURSERY_CLASSES',
    'DEFAULTS',
    'DosodActionSupplement',
    'DosodBpuDetector',
    'DosodDet',
    'NurseryOnnxDetector',
    'PROP_GROUPS',
    'build_dosod',
    'classify_prop',
    'load_dosod_config',
    'load_vocabulary',
    'parse_dosod_outputs',
    'parse_yolo_onnx_output',
    'preprocess_nv12',
]
