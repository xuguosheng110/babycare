import json
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    source: str = "synthetic"
    device_id: str = "test-camera"
    storage_root: str = "/mnt/data/babycare"
    required_mount: str = "/mnt/data"
    storage_uuid: str = ""
    min_free_gib: float = 30
    segment_seconds: int = 60
    stall_seconds: int = 10
    width: int = 1280
    height: int = 720
    fps: int = 15
    input_fps: int | None = None
    video_device: str = "/dev/video0"
    audio_device: str = "hw:CARD=PIXY,DEV=0"
    audio_channels: int = 1
    input_format: str = "mjpeg"
    rtsp_env: str = "BABYCARE_RTSP_URI"
    rtsp_credentials_file: str = ""
    rtsp_path: str = "/stream1"
    rtsp_audio_codec: str = "copy"
    replay_path: str = ""

    def __post_init__(self):
        if self.source not in ("synthetic", "usb", "rtsp", "replay"):
            raise ValueError("Unsupported source")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", self.device_id):
            raise ValueError("Invalid device_id")
        if not Path(self.storage_root).is_absolute() or not Path(self.required_mount).is_absolute():
            raise ValueError("Storage and mount paths must be absolute")
        for name in ("segment_seconds", "stall_seconds", "width", "height", "fps", "audio_channels"):
            if type(getattr(self, name)) is not int or getattr(self, name) <= 0:
                raise ValueError(f"{name} must be a positive integer")
        if self.fps > 60 or self.width > 3840 or self.height > 2160:
            raise ValueError("Capture dimensions exceed M0 limits")
        if self.input_fps is not None and (type(self.input_fps) is not int or not 1 <= self.input_fps <= 60):
            raise ValueError("input_fps must be an integer between 1 and 60")
        if not isinstance(self.min_free_gib, (float, int)) or not 1 <= self.min_free_gib <= 100000:
            raise ValueError("min_free_gib must be finite and at least 1")
        if self.input_format not in ("mjpeg", "yuyv422", "h264"):
            raise ValueError("Unsupported USB format")
        if self.storage_uuid and not re.fullmatch(r"[A-Za-z0-9-]+", self.storage_uuid):
            raise ValueError("Invalid filesystem UUID")
        if self.rtsp_audio_codec not in ("copy", "aac"):
            raise ValueError("RTSP audio must be copied or encoded as AAC")
        if self.rtsp_credentials_file and not Path(self.rtsp_credentials_file).is_absolute():
            raise ValueError("RTSP credentials file must use an absolute path")
        if not self.rtsp_path.startswith("/") or any(c in self.rtsp_path for c in "\r\n#"):
            raise ValueError("Invalid RTSP stream path")

    @classmethod
    def load(cls, path):
        return cls(**json.loads(Path(path).read_text()))
