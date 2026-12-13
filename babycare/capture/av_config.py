"""Load A/V calibration from /etc/babycare/av.json (or BABYCARE_AV_CONFIG)."""
import json
import os
from pathlib import Path

DEFAULT_PATHS = (
    os.environ.get('BABYCARE_AV_CONFIG'),
    '/etc/babycare/av.json',
)

def load_video_latency_s(default=0.0, path=None):
    paths = [path] if path else [p for p in DEFAULT_PATHS if p]
    for p in paths:
        try:
            data = json.loads(Path(p).read_text())
        except (OSError, json.JSONDecodeError, TypeError):
            continue
        if 'video_latency_s' in data:
            return float(data['video_latency_s'])
    return float(default)
