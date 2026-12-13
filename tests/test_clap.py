import numpy as np

from babycare.capture.clap import contact_index, credibility

FP = 1 / 15


def test_consistent_claps_are_credible():
    r = credibility([0.21, 0.20, 0.23, 0.19, 0.22], FP)
    assert r['credible'] and r['inlier_frac'] == 1.0


def test_scattered_offsets_rejected():
    # 2026-10-22 session 1: continuous clapping + speech, offsets spread +-1 s
    r = credibility([0.88, -0.97, -0.99, -0.42, -0.14, 0.89, 0.65, -0.39, 0.49, 0.46], FP)
    assert not r['credible']


def test_too_few_claps_rejected():
    assert not credibility([0.2, 0.2], FP)['credible']
    assert not credibility([], FP)['credible']


def _synth_clap(n=40, peak_at=15, contact_at=17, peak=30.0, floor=1.0):
    e = np.full(n, floor)
    # rising to peak, then drop to floor after contact
    for i in range(peak_at - 4, peak_at + 1):
        e[i] = floor + (peak - floor) * (i - (peak_at - 4)) / 4
    e[peak_at] = peak
    for i in range(peak_at + 1, contact_at + 1):
        e[i] = peak * 0.7
    # stop
    e[contact_at + 1:] = floor
    return e


def test_contact_finds_hand_stop():
    e = _synth_clap()
    i = contact_index(e, i0=15, period_s=FP)
    assert i == 17


def test_contact_rejects_flat_noise():
    e = np.full(40, 1.5) + np.random.RandomState(0).rand(40) * 0.3
    assert contact_index(e, i0=20, period_s=FP) is None


def test_contact_rejects_typing_like_chatter():
    # Many small bumps, never a clear stop after a strong peak.
    rng = np.random.RandomState(1)
    e = 2.0 + rng.rand(40) * 3.0
    assert contact_index(e, i0=20, period_s=FP, min_peak=8.0) is None
