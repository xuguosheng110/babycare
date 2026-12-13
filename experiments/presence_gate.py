"""Experimental presence gate: a dependency-free temporal evidence state machine.

Synthetic prototype only (BC-PRESENCE-20261009-0500). This module performs NO
I/O, no model inference, no camera control, and never stops recording
(recording_action is always "keep"). It maps a stream of upstream
PresenceEvidence items onto debounced PresenceResult states:

- "present" only after >= present_seconds of continuous, quality-checked,
  identity-verified "present" evidence.
- "absent" only after >= absent_seconds of continuous, quality-checked,
  departure-verified "absent" evidence.
- "unknown" otherwise (pending, gaps, quality failures, observation unknown).

Any invalid input (bad timestamp, bad observed value, malformed evidence)
raises ValueError and clears all continuity so later valid evidence starts
fresh. State is bounded O(1); durations are measured in source timestamps
only, never frame counts.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

RULE_VERSION = "presence-gate-experimental-v0.1"
_TOL = 1e-9
_VALID_OBSERVED = ("present", "absent", "unknown")


@dataclass(frozen=True)
class PresenceEvidence:
    """One upstream observation about the monitored region."""

    timestamp_s: float
    observed: str = "unknown"
    frame_healthy: Optional[bool] = None
    camera_stable: Optional[bool] = None
    roi_valid: Optional[bool] = None
    subject_verified: Optional[bool] = None
    absence_verified: Optional[bool] = None


@dataclass(frozen=True)
class PresenceResult:
    """Gate output for a single update; never triggers production actions."""

    state: str
    evidence_since_s: Optional[float]
    confirmed_at_s: Optional[float]
    reason: str
    rule_version: str = RULE_VERSION
    production_enabled: bool = False
    recording_action: str = "keep"


def _positive_finite_real(name: str, value) -> float:
    """Validate a constructor parameter as a positive finite real (not bool)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a positive finite real, got {value!r}")
    try:
        f = float(value)
    except OverflowError:
        raise ValueError(f"{name} must be a positive finite real, got {value!r}")
    if not math.isfinite(f) or f <= 0.0:
        raise ValueError(f"{name} must be a positive finite real, got {value!r}")
    return f


def _valid_timestamp(value) -> Optional[float]:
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


class PresenceGate:
    """Debounced temporal gate over PresenceEvidence streams.

    Durations accumulate in source time (timestamp seconds) across
    consecutive same-label valid evidence. Any gap > max_gap_seconds, any
    opposite label, any unknown observation, and any quality/verification
    failure break continuity; confirmed states are never carried through an
    uncertain transition.
    """

    def __init__(
        self,
        present_seconds: float = 2.0,
        absent_seconds: float = 10.0,
        max_gap_seconds: float = 0.5,
    ) -> None:
        self.present_seconds = _positive_finite_real("present_seconds", present_seconds)
        self.absent_seconds = _positive_finite_real("absent_seconds", absent_seconds)
        self.max_gap_seconds = _positive_finite_real("max_gap_seconds", max_gap_seconds)
        self.reset()

    def reset(self) -> None:
        """Clear all state, including the last valid timestamp."""
        self._last_ts: Optional[float] = None
        self._clear_run()

    def _clear_run(self) -> None:
        """Clear the current evidence run but keep timestamp ordering state."""
        self._run_label: Optional[str] = None
        self._run_since: Optional[float] = None
        self._confirmed = False
        self._confirmed_at: Optional[float] = None

    def _unknown(self, reason: str) -> PresenceResult:
        self._clear_run()
        return PresenceResult("unknown", None, None, reason)

    def update(self, evidence: PresenceEvidence) -> PresenceResult:
        """Consume one evidence item and return the current gate state.

        Raises ValueError (after clearing all continuity) on malformed
        evidence, invalid/duplicate/reversed timestamps, or invalid observed
        values.
        """
        if not isinstance(evidence, PresenceEvidence):
            self.reset()
            raise ValueError("evidence must be a PresenceEvidence instance")

        ts = _valid_timestamp(evidence.timestamp_s)
        if ts is None:
            self.reset()
            raise ValueError(f"invalid timestamp_s: {evidence.timestamp_s!r}")

        if not isinstance(evidence.observed, str) or evidence.observed not in _VALID_OBSERVED:
            self.reset()
            raise ValueError(f"invalid observed value: {evidence.observed!r}")

        if self._last_ts is not None:
            if ts <= self._last_ts:
                prev_ts = self._last_ts
                self.reset()
                raise ValueError(
                    f"timestamps must be strictly increasing: {ts!r} <= {prev_ts!r}"
                )
            if ts - self._last_ts > self.max_gap_seconds:
                # Gap breaks continuity; the new evidence starts a fresh run.
                self._clear_run()
        self._last_ts = ts

        observed = evidence.observed
        if observed == "unknown":
            return self._unknown("observation_unknown")

        # Quality flags must each be exactly True (bool identity, not truthy).
        if not (
            evidence.frame_healthy is True
            and evidence.camera_stable is True
            and evidence.roi_valid is True
        ):
            return self._unknown("quality_unknown")

        if observed == "present":
            # Detection of a generic person is not sufficient: identity proof
            # must be supplied upstream.
            if evidence.subject_verified is not True:
                return self._unknown("subject_unknown")
            threshold = self.present_seconds
        else:
            # No detection alone is not sufficient: verified departure only.
            if evidence.absence_verified is not True:
                return self._unknown("absence_unverified")
            threshold = self.absent_seconds

        if self._run_label != observed:
            # Opposite label immediately resets the run; never carry a prior
            # confirmed state into the transition.
            self._clear_run()
            self._run_label = observed
            self._run_since = ts

        elapsed = ts - self._run_since
        if elapsed > 0.0 and elapsed + _TOL >= threshold:
            if not self._confirmed:
                self._confirmed = True
                self._confirmed_at = ts
            state = "present" if observed == "present" else "absent"
            reason = "confirmed_present" if observed == "present" else "confirmed_absent"
            return PresenceResult(state, self._run_since, self._confirmed_at, reason)

        reason = "pending_present" if observed == "present" else "pending_absent"
        return PresenceResult("unknown", self._run_since, None, reason)
