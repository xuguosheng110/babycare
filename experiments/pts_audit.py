"""Experimental audit of decoded-frame PTS vs host pipe observation times.

Signed relative delivery lag for sample i >= 1 is defined as
(observed_i - observed_0) - (pts_i - pts_0): positive means frames arrived
later than their PTS progression implies, negative means earlier (bursts).
Source PTS values may be negative or from an unrelated epoch; only relative
deltas are compared, never absolute wall-clock mapping. Pipe buffering can
deliver frames in bursts, so these lags are NOT proof of live freshness and
passing this audit does NOT certify infant-algorithm quality. This module is
pure: no logging, no IO, no input mutation, no network/camera operations.
"""

import math

VERSION = 'pts-audit-experimental-v0.1'
LIMITATION_TEXT = ('pipe observation is not capture time; relative lag '
                   'excludes unknown initial buffering')
MAX_SAMPLES = 10000


def _is_number(value, allow_negative=True):
    """Return True for finite int/float (bool rejected); negative optional.

    math.isfinite on an int larger than float range (e.g. 10**400) raises
    OverflowError; such values are treated as non-finite and rejected here
    (returning False, never propagating OverflowError). The original value
    is preserved unchanged; no conversion or mutation occurs.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        if not math.isfinite(value):
            return False
    except OverflowError:
        return False
    return allow_negative or value >= 0


def _delta(later, earlier):
    """Exact delta: int-int stays exact int (no float rounding of large ints).

    Raises ValueError if the delta is a nonfinite float, or if an exact int
    delta falls outside the finite floating-point range (e.g. from
    -int(1e308) to int(1e308)), or if a subtraction itself overflows.
    Inputs are not mutated; the original numbers are preserved.
    """
    try:
        delta = later - earlier
    except OverflowError as exc:
        raise ValueError('delta subtraction overflowed') from exc
    if isinstance(delta, float):
        try:
            if not math.isfinite(delta):
                raise ValueError('nonfinite derived delta')
        except OverflowError as exc:
            raise ValueError('nonfinite derived delta') from exc
    elif isinstance(delta, int) and not _is_number(delta):
        # Exact int delta outside finite floating-point range is rejected.
        raise ValueError('derived delta exceeds finite floating-point range')
    return delta


def audit_pts(samples, max_gap_s=0.5):
    """Audit relative timing of PTS samples against pipe observation times.

    samples: list (<= MAX_SAMPLES) of dicts, each with finite int/float
    source_pts_s (negative allowed, strictly increasing) and finite
    nonnegative int/float observed_monotonic_s (non-decreasing, equal okay).
    max_gap_s: finite positive number; adjacent source deltas strictly
    greater than it are counted as gaps. Any invalid input raises ValueError
    before anything is returned (no partial results). Clock mapping is never
    claimed valid and production stays disabled, even for perfect intervals,
    because pipe observation timestamps are not capture timestamps.
    """
    if not isinstance(samples, list):
        raise ValueError('samples must be a list')
    if len(samples) > MAX_SAMPLES:
        raise ValueError('samples exceeds %d entries' % MAX_SAMPLES)
    if not _is_number(max_gap_s) or max_gap_s <= 0:
        raise ValueError('max_gap_s must be a finite positive number')
    for sample in samples:
        if not isinstance(sample, dict):
            raise ValueError('each sample must be a dict')
        if not _is_number(sample.get('source_pts_s')):
            raise ValueError('source_pts_s must be a finite int/float')
        if not _is_number(sample.get('observed_monotonic_s'),
                          allow_negative=False):
            raise ValueError(
                'observed_monotonic_s must be a finite nonnegative number')
    pts = [s['source_pts_s'] for s in samples]
    obs = [s['observed_monotonic_s'] for s in samples]
    n = len(pts)
    # Chronology is checked with exact native comparisons (int vs float safe).
    for i in range(1, n):
        if not pts[i - 1] < pts[i]:
            raise ValueError('source_pts_s must strictly increase')
        if not obs[i - 1] <= obs[i]:
            raise ValueError('observed_monotonic_s must not decrease')
    result = {
        'version': VERSION,
        'sample_count': n,
        'ordered': n >= 2,
        'source_span_s': None,
        'observation_span_s': None,
        'source_gap_min_s': None,
        'source_gap_max_s': None,
        'observation_gap_max_s': None,
        'source_gap_count': 0,
        'relative_delivery_lag_min_s': None,
        'relative_delivery_lag_max_s': None,
        'clock_mapping_valid': False,
        'absolute_capture_age_s': None,
        'production_enabled': False,
        'limitation': LIMITATION_TEXT,
    }
    if n >= 2:
        src_gaps = [_delta(pts[i], pts[i - 1]) for i in range(1, n)]
        obs_gaps = [_delta(obs[i], obs[i - 1]) for i in range(1, n)]
        lags = [_delta(_delta(obs[i], obs[0]), _delta(pts[i], pts[0]))
                for i in range(1, n)]
        result['source_span_s'] = _delta(pts[-1], pts[0])
        result['observation_span_s'] = _delta(obs[-1], obs[0])
        result['source_gap_min_s'] = min(src_gaps)
        result['source_gap_max_s'] = max(src_gaps)
        result['observation_gap_max_s'] = max(obs_gaps)
        result['source_gap_count'] = sum(1 for g in src_gaps if g > max_gap_s)
        result['relative_delivery_lag_min_s'] = min(lags)
        result['relative_delivery_lag_max_s'] = max(lags)
    return result
