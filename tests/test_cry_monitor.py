import json
import struct
import tempfile
from pathlib import Path

from babycare.audio.cry_rule import CryRule
from babycare.gate import intervals
from babycare.gate.cry_monitor import load_cry_config


def test_load_cry_config_defaults_enabled_when_file_lacks_flag(tmp_path):
    p = tmp_path / 'cry.json'
    p.write_text(json.dumps({'threshold': 0.1, 'k': 2, 'n': 3, 'refractory_s': 30}))
    cfg = load_cry_config(str(p))
    assert cfg['enabled'] is True
    assert cfg['threshold'] == 0.1 and cfg['k'] == 2 and cfg['n'] == 3


def test_load_cry_config_respects_enabled_false(tmp_path):
    p = tmp_path / 'cry.json'
    p.write_text(json.dumps({'enabled': False, 'threshold': 0.2}))
    assert load_cry_config(str(p))['enabled'] is False


def test_cry_events_roundtrip(tmp_path):
    db = intervals.connect(str(tmp_path / 't.sqlite'))
    intervals.cry_start(db, 'cry-1', 100.0, 0.4)
    intervals.cry_end(db, 'cry-1', 112.5)
    row = db.execute('SELECT event_id, start_ts, end_ts, duration_s, trigger_score FROM cry_events').fetchone()
    assert row == ('cry-1', 100.0, 112.5, 12.5, 0.4)
    assert intervals.cry_totals(db)['count'] == 1


def test_cry_rule_still_k_of_n():
    r = CryRule(threshold=0.1, k=2, n=3, refractory_s=30, hop_s=0.5)
    assert r.update(0.05) is False
    assert r.update(0.2) is False
    assert r.update(0.3) is True   # 2 of last 3


def test_pcm_client_window():
    from babycare.audio.pcm_client import PcmSocketClient
    import array
    c = PcmSocketClient('/tmp/no-such-sock-babycare', capacity_s=2.0)
    # inject buffer directly
    with c._lock:
        c._buf = array.array('h', [1] * 1000)
    assert c.window_bytes(500) is not None
    assert c.window_bytes(2000) is None
