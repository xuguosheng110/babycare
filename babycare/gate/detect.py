"""Person detection for the gate: the verified YOLO26M BPU model (X5 only).

Reuses babycare.person_detector's pinned-asset verification; returns person
boxes (pixels, x1y1x2y2) and scores. Generic person class, not baby identity.
"""
import os
import numpy as np

from ..person_detector import PersonDetector, MODEL_SHA256

PERSON_SCORE = 0.25


def default_settings():
    """Prefer standard /opt/babycare/models/yolo26m; fall back to legacy validation dir."""
    std = '/opt/babycare/models/yolo26m/yolo26m_detect_bayese_640x640_nv12.bin'
    if os.path.isfile(std):
        return {
            'model_path': std,
            'upstream_root': '/opt/babycare/models/yolo26m/rdk_model_zoo',
            'source_manifest': None,
            'expected_model_sha256': MODEL_SHA256,
            'expected_manifest_sha256': None,
            'flexible_resolution': True,
        }
    return dict(VALIDATED_SETTINGS, flexible_resolution=True)


def load_detector(settings=None):
    """Hardware-agnostic person detector entry point (RDK X5 BPU, ONNX, or custom)."""
    from ..backends import create_person_backend
    settings = settings or default_settings()
    backend = create_person_backend(settings, person_score=PERSON_SCORE)
    return backend.predict, backend.is_healthy


def load_bpu(settings=None):
    return load_detector(settings)


VALIDATED_SETTINGS = {
    'model_path': '/opt/babycare-validation/accelerators-20261007/yolo26m_detect_bayese_640x640_nv12.bin',
    'upstream_root': '/opt/babycare-validation/accelerators-20261007/rdk-model-zoo',
    'source_manifest': '/opt/babycare-validation/accelerators-20261007/upstream-source.json',
    'expected_model_sha256': '5c727aa1ba6adee75fd802d7d05845b77c987df9ec3b907b98a9d0dbffb56269',
    'expected_manifest_sha256': '0895ed5b5fd0800f90d40737e09ecb30e81c1c6d248fb2ad4c4a919111421e6b',
}
