"""Hardware-agnostic inference backend protocols for Babycare 2.x.

Allows swapping edge hardware (RDK X5 BPU, RDK S100/S600, RK3588/O6N, Jetson,
or x86/ARM ONNX Runtime) via config without changing upper perception, gate,
sleep FSM, caregiver interaction, or web portal code.
"""
from abc import ABC, abstractmethod


class PersonDetectorBackend(ABC):
    """Generic person detector interface returning (boxes_xyxy, scores)."""

    name = 'abstract'

    @abstractmethod
    def predict(self, frame_bgr):
        """Return (boxes: list[[x1,y1,x2,y2]], scores: list[float]) for class=person."""

    @abstractmethod
    def is_healthy(self, frame_bgr):
        """Return True when frame passes exposure/texture/dimension quality checks."""


class PoseBackend(ABC):
    """Optional keypoint verification backend returning (boxes, scores, kpts_Kx3)."""

    name = 'abstract'

    @abstractmethod
    def predict(self, frame_bgr):
        """Return (boxes_Nx4, scores_N, keypoints_Nx17x3)."""
