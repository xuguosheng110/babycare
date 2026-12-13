"""Stream epoch tracking.

Classifies each observation into epochs for independently active
audio/visual streams. An epoch boundary means the stream's clock mapping
is unknown: downstream must reset accumulated temporal state and pending
frames. Within an epoch, eligibility of a sample for temporal evidence
is a pure chronology check (strictly increasing PTS within gaps) and is
NOT a statement about trusted capture age or event inference —
``clock_mapping_valid`` is always False.
"""

import math

_REASONS = ("start", "session_changed", "pts_non_increasing", "source_gap", "arrival_gap")


def _finite_number(value):
    # bool is a subclass of int; explicitly excluded.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(f):
        return None
    return value  # preserve exact integer values


class StreamEpoch:
    """Track epoch membership for one stream's observations.

    Public API:
        __init__(max_gap_s=0.5)
        observe(*, session_id, source_pts_s, observed_monotonic_s) -> dict

    Returned dict keys:
        epoch (int >= 1),
        reasons (list[str], from start/session_changed/pts_non_increasing/
                 source_gap/arrival_gap),
        unknown (bool): True on epoch boundaries (incl. first sample),
        accepted_for_temporal_evidence (bool): False on boundaries; True for
            strictly ordered in-epoch samples (chronology only),
        reset_temporal_evidence (bool): True exactly on boundaries,
        clock_mapping_valid (bool): always False,
        record_full (bool): always True,
        delete_allowed (bool): always False.
    """

    def __init__(self, max_gap_s=0.5):
        gap = _finite_number(max_gap_s)
        if gap is None or gap <= 0:
            raise ValueError("max_gap_s must be a finite positive number")
        self._max_gap = gap
        self._started = False
        self._session_id = None
        self._last_pts = None
        self._last_arrival = None

    def observe(self, *, session_id, source_pts_s, observed_monotonic_s):
        # --- validate all inputs before touching state ---
        if not isinstance(session_id, str) or not session_id:
            raise ValueError("session_id must be a nonempty string")
        pts = _finite_number(source_pts_s)
        if pts is None:
            raise ValueError("source_pts_s must be a finite number")
        arrival = _finite_number(observed_monotonic_s)
        if arrival is None or arrival < 0:
            raise ValueError("observed_monotonic_s must be a finite number >= 0")

        if self._started:
            if arrival < self._last_arrival:
                raise ValueError(
                    "observed_monotonic_s must never decrease "
                    f"(last={self._last_arrival!r}, got={observed_monotonic_s!r})"
                )

        # --- compute deltas with exact values where possible ---
        def delta(new, old):
            d = new - old  # exact for ints; float if needed
            return _finite_number(d)

        reasons = []
        if not self._started:
            reasons.append("start")
        else:
            if session_id != self._session_id:
                reasons.append("session_changed")
            d_pts = delta(pts, self._last_pts)
            d_src = delta(arrival, self._last_arrival)
            if d_pts is None or d_src is None:
                raise ValueError("non-representable timestamp difference")
            if d_pts <= 0:
                reasons.append("pts_non_increasing")
            if d_pts > self._max_gap:
                reasons.append("source_gap")
            if d_src > self._max_gap:
                reasons.append("arrival_gap")

        boundary = bool(reasons)
        if boundary:
            if self._started:
                self._epoch += 1  # single increment regardless of reason count
            else:
                self._epoch = 1
            eligible = False
        else:
            # Strictly ordered PTS (guaranteed by absence of
            # pts_non_increasing) and both gaps within limits; this is a
            # chronology check only, not evidence of capture age.
            eligible = True

        result = {
            "epoch": self._epoch,
            "reasons": list(reasons),
            "unknown": boundary,
            "accepted_for_temporal_evidence": eligible,
            "reset_temporal_evidence": boundary,
            "clock_mapping_valid": False,
            "record_full": True,
            "delete_allowed": False,
        }
        self._started = True
        self._session_id = session_id
        self._last_pts = pts
        self._last_arrival = arrival
        return result
