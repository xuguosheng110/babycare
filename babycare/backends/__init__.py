"""Backend registry: selects RDK X5 BPU, ONNX Runtime, or custom hardware plugin."""
from .base import PersonDetectorBackend, PoseBackend
from . import onnx_runtime, rdk_x5

_PERSON_REGISTRY = {
    'rdk_x5_bpu': rdk_x5.RdkX5PersonBackend,
    'onnx': onnx_runtime.OnnxPersonBackend,
    'onnxruntime': onnx_runtime.OnnxPersonBackend,
}

_POSE_REGISTRY = {
    'rdk_x5_bpu': rdk_x5.RdkX5PoseBackend,
}


def register_person_backend(name, cls):
    """Register an external board backend (e.g. rknn, tensorrt, rdk_s100)."""
    _PERSON_REGISTRY[name] = cls


def register_pose_backend(name, cls):
    _POSE_REGISTRY[name] = cls


def detect_default_backend():
    if rdk_x5.is_available():
        return 'rdk_x5_bpu'
    if onnx_runtime.is_available():
        return 'onnx'
    return 'rdk_x5_bpu'


def create_person_backend(settings, person_score=0.25):
    kind = (settings or {}).get('backend', 'auto')
    if kind == 'auto':
        kind = 'onnx' if str((settings or {}).get('model_path', '')).endswith('.onnx') else detect_default_backend()
    if kind not in _PERSON_REGISTRY:
        raise ValueError(f'Unknown person backend: {kind!r} (registered: {sorted(_PERSON_REGISTRY)})')
    return _PERSON_REGISTRY[kind](settings, person_score=person_score)


def create_pose_backend(cfg):
    kind = (cfg or {}).get('backend', 'rdk_x5_bpu')
    if kind not in _POSE_REGISTRY:
        raise ValueError(f'Unknown pose backend: {kind!r} (registered: {sorted(_POSE_REGISTRY)})')
    return _POSE_REGISTRY[kind](cfg)


__all__ = [
    'PersonDetectorBackend',
    'PoseBackend',
    'create_person_backend',
    'create_pose_backend',
    'detect_default_backend',
    'register_person_backend',
    'register_pose_backend',
]
