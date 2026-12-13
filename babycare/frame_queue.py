"""Bounded latest-frame queue for future CPU/BPU/NPU inference input.

Experimental and NOT yet wired to capture or inference; it does not
authorize stopping recording. The queue controls buffer age and bounded
memory only -- NOT infant identity, absence, cry detection, or full
capture-to-end-to-end latency. clock_mapping_valid on offer() must come
from a validated adapter; the flag does not validate the clock mapping
itself. Payloads are opaque in-memory objects, never logged, serialized,
or inspected.
"""

import math
import threading
import time
from dataclasses import dataclass

VERSION = 'latest-frame-queue-experimental-v0.1'

__all__ = ['QueuedFrame', 'LatestFrameQueue', 'VERSION']


@dataclass(frozen=True)
class QueuedFrame:
    """Immutable frame record; payload is opaque in-memory data."""

    frame_id: str
    source_pts_s: float
    captured_monotonic_s: float
    payload: object = None


def _finite_nonneg(x):
    """True iff x is a finite, non-negative, non-bool number (overflow-safe)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return False
    try:
        v = float(x)
    except OverflowError:
        return False
    return math.isfinite(v) and v >= 0.0


class LatestFrameQueue:
    """Capacity-1 latest-frame queue with trusted capture-age guard.

    A single lock protects all state. The clock is read INSIDE the lock
    in offer()/take() to avoid pre-lock timestamp reorder races; stats()
    performs no clock reads. A new instance means a new stream (no reset).
    """

    def __init__(self, max_age_s=0.5, clock=time.monotonic):
        """Validate age budget and clock; start empty with zeroed counters."""
        if not callable(clock):
            raise ValueError("clock must be callable")
        if isinstance(max_age_s, bool) or not isinstance(max_age_s, (int, float)):
            raise ValueError("max_age_s must be a finite positive number")
        try:
            age = float(max_age_s)
        except OverflowError:
            raise ValueError("max_age_s overflows") from None
        if not math.isfinite(age) or age <= 0.0:
            raise ValueError("max_age_s must be a finite positive number")
        self._clock = clock
        self._max_age_s = age
        self._lock = threading.Lock()
        self._pending = None
        self._accepted = 0
        self._replaced = 0
        self._expired = 0
        self._rejected = 0
        self._delivered = 0
        self._last_source_pts = None
        self._last_captured = None
        self._last_clock = None

    def _read_clock_locked(self):
        """Read clock under lock; advance local high-water if valid.

        Raises ValueError on non-finite/negative/bool/overflow values or a
        rewound clock, without changing queue, counters, or high-waters.
        """
        now = self._clock()
        if not _finite_nonneg(now):
            raise ValueError("clock returned an invalid value")
        if self._last_clock is not None and now < self._last_clock:
            raise ValueError("clock rewound")
        self._last_clock = now
        return now

    def offer(self, frame, *, clock_mapping_valid=False):
        """Offer frame as the new pending latest frame; True iff accepted.

        clock_mapping_valid must be literal True from a validated adapter.
        Rejections (rejected += 1, return False, any queued good frame is
        preserved): bad frame type, empty/non-string frame_id, invalid
        source/capture timestamps (negative, non-finite, bool, overflow),
        capture > now, source PTS not strictly increasing or capture time
        decreasing vs the last ACCEPTED frame. PTS and monotonic time are
        unrelated epochs and are never subtracted. If now - capture exceeds
        max_age_s: expired += 1, return False, queued frame preserved.
        Exactly max age is accepted. Rejected frames leave source/capture
        watermarks untouched; consumed frames' watermarks are retained to
        prevent replay.
        """
        with self._lock:
            now = self._read_clock_locked()
            ok = (
                clock_mapping_valid is True
                and isinstance(frame, QueuedFrame)
                and isinstance(frame.frame_id, str)
                and frame.frame_id != ''
                and _finite_nonneg(frame.source_pts_s)
                and _finite_nonneg(frame.captured_monotonic_s)
                and frame.captured_monotonic_s <= now
                and (self._last_source_pts is None
                     or frame.source_pts_s > self._last_source_pts)
                and (self._last_captured is None
                     or frame.captured_monotonic_s >= self._last_captured)
            )
            if not ok:
                self._rejected += 1
                return False
            if now - frame.captured_monotonic_s > self._max_age_s:
                self._expired += 1
                return False
            if self._pending is not None:
                self._replaced += 1
            self._pending = frame
            self._accepted += 1
            self._last_source_pts = frame.source_pts_s
            self._last_captured = frame.captured_monotonic_s
            return True

    def take(self):
        """Return and clear the pending frame, or None if empty/expired.

        No FIFO history: at most one frame is ever held, and an expired
        payload is cleared (expired += 1) and never returned. Accepted
        source/capture watermarks are not reset.
        """
        with self._lock:
            now = self._read_clock_locked()
            frame = self._pending
            if frame is None:
                return None
            self._pending = None
            if now - frame.captured_monotonic_s > self._max_age_s:
                self._expired += 1
                return None
            self._delivered += 1
            return frame

    def stats(self):
        """Counters plus pending (0/1) only; never frames, payloads, paths."""
        with self._lock:
            return {
                'accepted': self._accepted,
                'replaced': self._replaced,
                'expired': self._expired,
                'rejected': self._rejected,
                'delivered': self._delivered,
                'pending': 1 if self._pending is not None else 0,
            }
