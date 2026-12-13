"""Metadata-only eligibility for audio model windows; never invent samples.

PTS and sample counts use the same sample-rate clock. This gate neither
validates that clock nor runs a model. A new instance is required per stream
or segment; pending samples never bridge discontinuities or epoch changes.
"""


class AudioWindowGate:
    def __init__(self, window_samples=15600, hop_samples=7680, tolerance_samples=16):
        if any(type(x) is not int for x in (window_samples, hop_samples, tolerance_samples)):
            raise ValueError('Integer sample budgets required')
        if not 0 < hop_samples <= window_samples or tolerance_samples < 0:
            raise ValueError('Invalid sample budgets')
        self.window = window_samples
        self.hop = hop_samples
        self.tolerance = tolerance_samples
        self.end = None
        self.last_pts = None
        self.pending = 0
        self.windows = 0
        self.boundaries = 0
        self.discarded = 0
        self.max_delta = 0
        self.frames = 0

    def offer(self, pts, samples):
        if type(pts) is not int or type(samples) is not int or samples <= 0:
            self._reset()
            self.end = self.last_pts = None
            raise ValueError('Integer PTS and positive sample count required')
        # Rejecting an invalid frame also invalidates accumulated evidence.
        if self.last_pts is not None and pts <= self.last_pts:
            self._reset()
            self.end = self.last_pts = None
            raise ValueError('PTS did not increase; start a new epoch')
        delta = 0 if self.end is None else pts - self.end
        discontinuity = self.end is not None and abs(delta) > self.tolerance
        if discontinuity:
            self._reset()
        self.max_delta = max(self.max_delta, abs(delta))
        self.last_pts, self.end = pts, pts + samples
        self.frames += 1
        self.pending += samples
        eligible = 0
        if self.pending >= self.window:
            eligible = 1 + (self.pending - self.window) // self.hop
            self.pending -= eligible * self.hop
            self.windows += eligible
        return {'eligible_windows': eligible, 'discontinuity': discontinuity}

    def _reset(self):
        self.discarded += self.pending
        self.pending = 0
        self.boundaries += 1

    def summary(self):
        return {'frames': self.frames, 'eligible_windows': self.windows,
                'discontinuities': self.boundaries,
                'discarded_pending_samples': self.discarded,
                'pending_samples': self.pending, 'max_abs_delta_samples': self.max_delta,
                'window_samples': self.window, 'hop_samples': self.hop,
                'tolerance_samples': self.tolerance,
                'inference_enabled': False, 'clock_mapping_valid': False}
