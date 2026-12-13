"""Experimental freshness wrapper around PresenceGate (BC-PRESENCE-FRESHNESS-20261009-1305).

Synthetic prototype only. This module performs NO I/O, no model inference, no
real clock reads, no camera control, and never stops recording
(recording_action is always "keep"). It wraps a private PresenceGate so that
a confirmed "present"/"absent" state can never remain cached and be served
after the upstream evidence input stops arriving.

Design notes:

- Two independent time domains:
  * Injected local monotonic timestamps (``received_monotonic_s`` on update,
    ``now_monotonic_s`` on poll) measure arrival freshness. They must be
    finite, nonnegative, and nondecreasing across ALL update/poll calls.
  * Source evidence timestamps (``PresenceEvidence.timestamp_s``) measure
    observation durations inside the underlying gate. They must be strictly
    increasing across updates, even after stale or invalid input.
- High-water marks for both domains are held OUTSIDE the underlying gate, so
  resetting the gate on staleness can never permit an old replayed source
  timestamp to resume a previous run.
- ``poll`` never calls the gate's update and never advances source durations
  or confirmations; it only ages out the cached result.
- Boundary semantics: an arrival gap of exactly ``stale_seconds`` is NOT
  stale; only strictly greater gaps are.
- State is bounded O(1): a few scalars plus one cached PresenceResult. There
  is no list/history of observations.

Caller contract:

- The caller MUST invoke ``poll`` on a periodic scheduler (CPU-side timing
  logic only, not neural inference). No background thread or production
  watchdog is installed by this module.
- Source resets or stream discontinuities (e.g. camera restart, PTS reset)
  require an explicit ``reset()`` / new session; the wrapper will not
  silently accept a source timestamp rewind.
"""

from __future__ import annotations

import math
from typing import Optional

from experiments.presence_gate import (
    PresenceEvidence,
    PresenceGate,
    PresenceResult,
)

WRAPPER_VERSION = "presence-freshness-experimental-v0.1"


def _positive_finite_real(name: str, value) -> float:
    """Validate a constructor parameter as positive finite numeric (not bool)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a positive finite real, got {value!r}")
    try:
        f = float(value)
    except OverflowError:
        raise ValueError(f"{name} must be a positive finite real, got {value!r}")
    if not math.isfinite(f) or f <= 0.0:
        raise ValueError(f"{name} must be a positive finite real, got {value!r}")
    return f


def _valid_local_timestamp(value) -> Optional[float]:
    """Return value as a finite nonnegative float, or None if invalid.

    Rejects bools, non-numbers, NaN/inf, negatives, and integers too large
    to convert to float without overflow.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        f = float(value)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(f) or f < 0.0:
        return None
    return f


class FreshPresenceGate:
    """Freshness wrapper: never serves a confirmed state after input stops.

    The wrapper owns a private :class:`PresenceGate` configured with
    ``present_seconds``, ``absent_seconds``, and ``max_gap_seconds``. It adds
    a ``stale_seconds`` arrival-freshness budget measured in the injected
    local monotonic domain. When input stops for longer than the budget, the
    underlying gate is reset (clearing cached continuity) and ``poll``
    returns unknown/"input_stale" instead of the previously confirmed state.
    """

    def __init__(
        self,
        present_seconds: float = 2.0,
        absent_seconds: float = 10.0,
        max_gap_seconds: float = 0.5,
        stale_seconds: float = 0.5,
    ) -> None:
        # Validate stale_seconds before touching the underlying gate so a bad
        # constructor argument raises without side effects.
        self.stale_seconds = _positive_finite_real("stale_seconds", stale_seconds)
        self._gate = PresenceGate(
            present_seconds=present_seconds,
            absent_seconds=absent_seconds,
            max_gap_seconds=max_gap_seconds,
        )
        self.reset()

    # ------------------------------------------------------------------ API

    def reset(self) -> None:
        """Start a new timeline: gate reset, all timestamps and cache cleared.

        After reset (and at init) there are no observations, so ``poll``
        returns unknown/"awaiting_input" with both times None.
        """
        self._gate.reset()
        self._source_highwater: Optional[float] = None
        self._local_highwater: Optional[float] = None
        self._last_arrival: Optional[float] = None
        self._cached: PresenceResult = PresenceResult(
            "unknown", None, None, "awaiting_input"
        )

    def update(
        self, evidence: PresenceEvidence, received_monotonic_s
    ) -> PresenceResult:
        """Consume one evidence item with its injected local arrival time.

        Validates the ENTIRE input (evidence type, source timestamp, local
        timestamp, and both orderings) before committing any high-water
        mark. On any invalid input, clears the underlying gate continuity
        and the cached result, preserves prior valid high-waters, caches
        unknown/"invalid_input", and raises ValueError. The next valid input
        cannot resume the old run.

        If the arrival gap since the last valid arrival exceeds
        ``stale_seconds`` (strictly; exactly at the boundary is not stale),
        the underlying gate is reset before processing the new evidence, so
        forward gaps never manufacture evidence even if no poll occurred.

        Returns the (cached) PresenceResult. An unknown-quality result is a
        successful update, not an exception.
        """
        error: Optional[str] = None

        if not isinstance(evidence, PresenceEvidence):
            error = "evidence must be a PresenceEvidence instance"
        else:
            src = _valid_local_timestamp(evidence.timestamp_s)
            if src is None:
                error = f"invalid timestamp_s: {evidence.timestamp_s!r}"
            elif self._source_highwater is not None and src <= self._source_highwater:
                # Strictly increasing source timestamps, enforced from the
                # wrapper-side high-water so stale resets of the underlying
                # gate can never permit an old replayed PTS.
                error = (
                    "source timestamps must be strictly increasing: "
                    f"{src!r} <= {self._source_highwater!r}"
                )

        local = _valid_local_timestamp(received_monotonic_s) if error is None else None
        if error is None and local is None:
            error = f"invalid received_monotonic_s: {received_monotonic_s!r}"
        elif (
            error is None
            and self._local_highwater is not None
            and local < self._local_highwater
        ):
            error = (
                "local monotonic time must be nondecreasing: "
                f"{local!r} < {self._local_highwater!r}"
            )

        if error is not None:
            # Clear continuity and cache, but preserve prior valid
            # high-waters (source and local) and last arrival.
            self._gate.reset()
            self._cached = PresenceResult("unknown", None, None, "invalid_input")
            raise ValueError(error)

        # Arrival staleness: refresh of input after a long gap starts fresh.
        # Strict comparison: a gap of exactly stale_seconds is NOT stale.
        if (
            self._last_arrival is not None
            and local - self._last_arrival > self.stale_seconds
        ):
            self._gate.reset()

        try:
            result = self._gate.update(evidence)
        except ValueError:
            # Invalid observed value / gate-level rejection: clear cache,
            # preserve previously committed high-waters, do not commit the
            # rejected input.
            self._gate.reset()
            self._cached = PresenceResult("unknown", None, None, "invalid_input")
            raise

        # Commit high-waters and last arrival ONLY on a successful update.
        self._source_highwater = src
        self._local_highwater = local
        self._last_arrival = local
        self._cached = result
        return result

    def poll(self, now_monotonic_s) -> PresenceResult:
        """Return the current state without consuming any evidence.

        Advances the local high-water mark but NEVER refreshes the last
        arrival time and never calls the gate's update; source durations and
        confirmations never advance through polling.

        - With no prior valid arrival: unknown/"awaiting_input", both times
          None.
        - If now - last_arrival > stale_seconds (strictly): reset the
          underlying gate (clearing cached state) and return
          unknown/"input_stale" with both times None. Repeated stale polls
          stay unknown.
        - Otherwise (exactly at the boundary is still fresh): return the
          cached PresenceResult unchanged.

        Invalid/local-old input raises ValueError after clearing gate
        continuity and caching unknown/"invalid_input"; prior valid
        high-waters are preserved.
        """
        now = _valid_local_timestamp(now_monotonic_s)
        if (
            now is None
            or (self._local_highwater is not None and now < self._local_highwater)
        ):
            self._gate.reset()
            self._cached = PresenceResult("unknown", None, None, "invalid_input")
            if now is None:
                raise ValueError(f"invalid now_monotonic_s: {now_monotonic_s!r}")
            raise ValueError(
                "local monotonic time must be nondecreasing: "
                f"{now!r} < {self._local_highwater!r}"
            )

        self._local_highwater = now

        if self._last_arrival is None:
            self._cached = PresenceResult("unknown", None, None, "awaiting_input")
            return self._cached

        # Strict comparison: a gap of exactly stale_seconds is NOT stale.
        if now - self._last_arrival > self.stale_seconds:
            self._gate.reset()
            self._cached = PresenceResult("unknown", None, None, "input_stale")
            return self._cached

        return self._cached
