"""RDK X5 BPU inference backend wrapping the verified YOLO26M + yolov8s-pose loaders."""
import numpy as np

from .base import PersonDetectorBackend, PoseBackend
from ..person_detector import MODEL_SHA256, PersonDetector


def is_available():
    try:
        import hbm_runtime  # noqa: F401
        return True
    except ImportError:
        try:
            import hobot_dnn  # noqa: F401
            return True
        except ImportError:
            return False


class RdkX5PersonBackend(PersonDetectorBackend):
    name = 'rdk_x5_bpu'

    def __init__(self, settings, person_score=0.25):
        self.person_score = float(person_score)
        det = PersonDetector.from_settings(dict(settings, source_root=settings.get('source_root', '/tmp')))
        self._predict = det.predictor
        self._quality = det._quality

    def predict(self, frame_bgr):
        boxes, scores, classes = (np.asarray(v) for v in self._predict(frame_bgr))
        keep = (classes == 0) & (scores >= self.person_score)
        return boxes[keep].tolist(), scores[keep].tolist()

    def is_healthy(self, frame_bgr):
        return self._quality(frame_bgr)[0] is None


class RdkX5PoseBackend(PoseBackend):
    name = 'rdk_x5_bpu'

    def __init__(self, cfg):
        from ..gate.pose import load_pose
        self._fn = load_pose(cfg)

    def predict(self, frame_bgr):
        return self._fn(frame_bgr)
