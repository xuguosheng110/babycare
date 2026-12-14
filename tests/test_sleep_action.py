from babycare.gate.sleep_fsm import SleepFSM, ASLEEP, AWAKE, UNCERTAIN
from babycare.gate.action_events import ActionTracker
from babycare.gate import intervals
from babycare.gate.state import Obs as _Obs
_P = _Obs(0, True, 1, 0.0)


def test_sleep_still_to_asleep():
    fsm = SleepFSM({'enabled': True, 'asleep_after_s': 5, 'awake_after_s': 2, 'cry_recent_s': 60,
                    'status_path': '/tmp/sleep-test.json', 'require_roi': False})
    acts = []
    t0 = 1000.0
    acts += fsm.update(t0, 'EMPTY')
    for i in range(1, 8):
        acts += fsm.update(t0 + i, 'STILL', _P)
    kinds = [a for a in acts if a[0] == 'sleep_transition']
    assert any(a[2] == ASLEEP for a in kinds)
    assert fsm.state == ASLEEP


def test_sleep_sticky_needs_awake_hold():
    fsm = SleepFSM({'enabled': True, 'asleep_after_s': 3, 'awake_after_s': 3, 'cry_recent_s': 60,
                    'status_path': '/tmp/sleep-test.json', 'require_roi': False})
    t = 0.0
    fsm.update(t, 'STILL', _P)
    for i in range(1, 6):
        fsm.update(t + i, 'STILL', _P)
    assert fsm.state == ASLEEP
    # brief ACTIVE should not flip
    fsm.update(t + 6, 'ACTIVE')
    assert fsm.state == ASLEEP
    fsm.update(t + 7, 'ACTIVE')
    fsm.update(t + 9.5, 'ACTIVE')
    assert fsm.state == AWAKE


def test_sleep_cry_wakes():
    fsm = SleepFSM({'enabled': True, 'asleep_after_s': 3, 'awake_after_s': 2, 'cry_recent_s': 60,
                    'status_path': '/tmp/sleep-test.json', 'require_roi': False})
    t = 0.0
    fsm.update(t, 'STILL', _P)
    for i in range(1, 5):
        fsm.update(t + i, 'STILL', _P)
    assert fsm.state == ASLEEP
    fsm.on_cry_start(t + 5)
    fsm.update(t + 5.5, 'STILL', _P)
    fsm.update(t + 8, 'STILL', _P)
    assert fsm.state == AWAKE


def test_leaving_on_empty(tmp_path):
    tr = ActionTracker({'enabled': True, 'still_too_long_s': 100, 'leaving_min_present_s': 2,
                        'status_path': str(tmp_path / 'a.json')})
    tr.on_gate_transition(None, 'STILL', 10.0)
    out = tr.on_gate_transition('STILL', 'EMPTY', 20.0)
    assert any(a[0] == 'action_start' and a[1] == 'leaving' and a[3] == 20.0 and a[4] is None for a in out)
    # Returning to STILL closes `leaving` with true away duration (200 - 20 = 180s)
    back = tr.on_gate_transition('EMPTY', 'STILL', 200.0)
    assert any(a[0] == 'action_end' and a[1] == 'leaving' and a[3] == 200.0 for a in back)


def test_still_too_long(tmp_path):
    tr = ActionTracker({'enabled': True, 'still_too_long_s': 10, 'leaving_min_present_s': 1,
                        'status_path': str(tmp_path / 'a.json')})
    tr.on_gate_transition(None, 'STILL', 0.0)
    assert tr.tick(5.0, 'STILL') == []
    out = tr.tick(11.0, 'STILL')
    assert any(a[1] == 'still_too_long' for a in out)
    assert tr.tick(12.0, 'STILL') == []  # once per dwell


def test_sleep_action_persist(tmp_path):
    db = intervals.connect(str(tmp_path / 't.sqlite'))
    intervals.sleep_apply(db, [('sleep_transition', None, 'UNCERTAIN', 1.0),
                               ('sleep_transition', 'UNCERTAIN', 'ASLEEP', 10.0)])
    row = db.execute('SELECT state, start_ts FROM sleep_intervals ORDER BY sleep_id').fetchall()
    assert row[-1][0] == 'ASLEEP'
    intervals.action_apply(db, [('action_start', 'leaving', 'leave-1', 1.0, 5.0, 4.0)])
    assert db.execute('SELECT kind FROM action_events').fetchone()[0] == 'leaving'


# ---- v2 regression: replay of 2026-10-27/28 false-ASLEEP cases ----
from babycare.gate.sleep_fsm import NO_PERSON
from babycare.gate.state import Obs
import sqlite3


def _cfg(**kw):
    c = {'enabled': True, 'asleep_after_s': 600, 'awake_after_s': 30, 'cry_recent_s': 60,
         'no_person_after_s': 60, 'min_person_ratio': 0.8, 'require_roi': True,
         'sleep_roi': None, 'min_roi_ratio': 0.8, 'status_path': '/tmp/sleep-test.json'}
    c.update(kw)
    return SleepFSM(c)


def _run(fsm, t0, secs, gate, obs_fn, step=1.0):
    t = t0
    while t < t0 + secs:
        fsm.update(t, gate, obs_fn(t))
        t += step
    return t


def test_v2_office_chair_false_person_no_roi_never_asleep():
    # 10-27 17:15: gate STILL 73 min, YOLO 'person' on empty office chair, no crib ROI.
    fsm = _cfg()
    fsm.update(0, 'ACTIVE', None)
    _run(fsm, 1, 73 * 60, 'STILL', lambda t: Obs(t, True, 1, 0.0, ((500, 250, 1000, 576),), (1024, 576)))
    assert fsm.state != ASLEEP
    assert fsm.reason == 'roi_not_configured'


def test_v2_person_outside_roi_never_asleep():
    fsm = _cfg(sleep_roi=[0.0, 0.0, 0.3, 0.3])
    fsm.update(0, 'ACTIVE', None)
    _run(fsm, 1, 30 * 60, 'STILL', lambda t: Obs(t, True, 1, 0.0, ((500, 250, 1000, 576),), (1024, 576)))
    assert fsm.state != ASLEEP and fsm.reason == 'person_outside_roi'


def test_v2_flaky_person_evidence_never_asleep():
    # gate holds STILL while detection flickers (present 0.1..0.5); person in <80% frames.
    fsm = _cfg(require_roi=False)
    fsm.update(0, 'ACTIVE', None)
    _run(fsm, 1, 30 * 60, 'STILL', lambda t: Obs(t, True, 1 if int(t) % 2 else 0, 0.0))
    assert fsm.state != ASLEEP and fsm.reason == 'no_person_evidence'


def test_v2_no_obs_never_asleep():
    fsm = _cfg(require_roi=False)
    fsm.update(0, 'STILL')
    for i in range(1, 2000):
        fsm.update(i, 'STILL')
    assert fsm.state != ASLEEP


def test_v2_real_sleep_in_roi_goes_asleep_after_window():
    fsm = _cfg(sleep_roi=[0.3, 0.3, 0.9, 0.9])
    fsm.update(0, 'ACTIVE', None)
    box = lambda t: Obs(t, True, 1, 0.001, ((400, 250, 700, 400),), (1024, 576))
    _run(fsm, 1, 590, 'STILL', box)
    assert fsm.state != ASLEEP            # not before 10 min
    _run(fsm, 591, 20, 'STILL', box)
    assert fsm.state == ASLEEP


def test_v2_asleep_then_empty_becomes_no_person():
    # 10-28 05:54 ASLEEP then gate EMPTY from 06:02 for 4 h: must leave ASLEEP.
    fsm = _cfg(require_roi=False, asleep_after_s=60)
    fsm.update(0, 'ACTIVE', None)
    t = _run(fsm, 1, 120, 'STILL', lambda t: Obs(t, True, 1, 0.0))
    assert fsm.state == ASLEEP
    _run(fsm, t, 59, 'EMPTY', lambda t: Obs(t, True, 0, 0.0))
    assert fsm.state == ASLEEP            # short blip tolerated
    _run(fsm, t + 59, 10, 'EMPTY', lambda t: Obs(t, True, 0, 0.0))
    assert fsm.state == NO_PERSON
    _run(fsm, t + 70, 5, 'STILL', lambda t: Obs(t, True, 1, 0.0))
    assert fsm.state == UNCERTAIN


def test_v2_sleep_intervals_migration_and_restart_closes_dangling(tmp_path):
    p = str(tmp_path / 'db.sqlite')
    old = sqlite3.connect(p)
    old.executescript("CREATE TABLE sleep_intervals (sleep_id INTEGER PRIMARY KEY AUTOINCREMENT, "
                      "state TEXT NOT NULL CHECK (state IN ('ASLEEP','AWAKE','UNCERTAIN')), "
                      "start_ts REAL NOT NULL, end_ts REAL, duration_s REAL);"
                      "INSERT INTO sleep_intervals(state,start_ts) VALUES ('ASLEEP', 100);")
    old.commit(); old.close()
    db = intervals.connect(p)
    intervals.sleep_apply(db, [('sleep_transition', None, UNCERTAIN, 200)])
    intervals.sleep_apply(db, [('sleep_transition', UNCERTAIN, NO_PERSON, 300)])
    rows = db.execute('SELECT state,start_ts,end_ts FROM sleep_intervals ORDER BY sleep_id').fetchall()
    assert rows == [('ASLEEP', 100, 200), ('UNCERTAIN', 200, 300), ('NO_PERSON', 300, None)]
