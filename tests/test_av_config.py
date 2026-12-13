import json
from pathlib import Path

from babycare.capture.av_config import load_video_latency_s


def test_load_missing_returns_default(tmp_path, monkeypatch):
    monkeypatch.delenv('BABYCARE_AV_CONFIG', raising=False)
    assert load_video_latency_s(0.5, path=str(tmp_path / 'nope.json')) == 0.5


def test_load_reads_video_latency(tmp_path):
    p = tmp_path / 'av.json'
    p.write_text(json.dumps({'video_latency_s': 0.158}))
    assert load_video_latency_s(0.0, path=str(p)) == 0.158
