"""Gap detection for a sample-clocked PCM stream.

The capture loop reports, after every read, the number of frames read, the
frames still waiting in the driver buffer (``avail``) and the timestamp at
which the driver measured that position. For a gap-free stream the value

    offset = tstamp - (frames_read_total + avail) / rate

stays constant apart from scheduling jitter and slow clock drift. Lost samples
(xrun, USB hiccup) make ``offset`` jump upwards by the missing duration. We
never invent samples: a detected gap is reported so that consumers (ring
buffer, window gates) can refuse to build windows across it.
"""

GAP_TOLERANCE_S = 0.020


class GapTracker:
    """Offset-based gap detector with one-read confirmation.

    ``offer`` returns a list of ``(missing_before, frames, payload)`` items to
    commit in order. A non-xrun offset jump above tolerance is only accepted as
    a gap if the next read confirms it (otherwise it is counted as a transient
    timestamp spike), so reads are released with one read of delay. An xrun is
    always a gap immediately. Call ``flush()`` at the end of a stream.
    """

    def __init__(self, rate, tolerance_s=GAP_TOLERANCE_S, drift_alpha=0.01):
        if type(rate) is not int or rate <= 0:
            raise ValueError('Positive integer sample rate required')
        if tolerance_s <= 0 or not 0 < drift_alpha <= 1:
            raise ValueError('Invalid tolerance or drift factor')
        self.rate = rate
        self.tolerance = tolerance_s
        self.alpha = drift_alpha
        self.frames = 0            # samples received from the driver
        self.virtual = 0           # committed samples + committed missing samples
        self.baseline = None
        self.max_jitter = 0.0
        self.transients = 0
        self.gaps = []             # (virtual_start_index, missing_samples, reason)
        self._held = None          # [frames, payload, candidate_delta or None]

    def _commit(self, out, missing, frames, payload, reason=None):
        if missing:
            self.gaps.append((self.virtual, missing, reason))
        self.virtual += missing + frames
        out.append((missing, frames, payload))

    def offer(self, frames, avail, tstamp_s, xrun=False, payload=None):
        if type(frames) is not int or frames < 0 or type(avail) is not int or avail < 0:
            raise ValueError('Non-negative integer frame counts required')
        position = (self.frames + frames + avail) / self.rate
        self.frames += frames
        offset = tstamp_s - position
        out = []
        if self.baseline is None:
            self.baseline = offset
        delta = offset - self.baseline
        held = self._held
        self._held = None
        if xrun:
            if held is not None:
                self._commit(out, 0, held[0], held[1])
            missing = max(1, round(delta * self.rate)) if delta > 0 else 1
            self._commit(out, missing, frames, payload, 'xrun' if delta > 0 else 'xrun-unsized')
            self.baseline = offset
            return out
        if held is not None and held[2] is not None:
            if delta > self.tolerance:
                # Jump persisted: the loss happened before the held read.
                self._commit(out, max(1, round(delta * self.rate)), held[0], held[1], 'clock')
                self.baseline = offset
                self._held = [frames, payload, None]
                return out
            self.transients += 1
            self._commit(out, 0, held[0], held[1])
        elif held is not None:
            self._commit(out, 0, held[0], held[1])
        if delta > self.tolerance:
            self._held = [frames, payload, delta]
        else:
            self.max_jitter = max(self.max_jitter, abs(delta))
            # Follow slow clock drift; never absorb a jump bigger than tolerance.
            self.baseline += self.alpha * delta
            self._held = [frames, payload, None]
        return out

    def flush(self):
        """Release the held read (an unconfirmed jump at stream end is not a gap)."""
        out = []
        if self._held is not None:
            if self._held[2] is not None:
                self.transients += 1
            self._commit(out, 0, self._held[0], self._held[1])
            self._held = None
        return out


def summarize(gaps, total_virtual_samples, rate, window_s=10.0):
    """Gap statistics plus share of consecutive ``window_s`` windows with no gap."""
    window = int(round(window_s * rate))
    n_windows = total_virtual_samples // window if window else 0
    bad = set()
    for start, missing, _ in gaps:
        first = start // window
        last = (start + missing - 1) // window
        # A gap at the exact boundary still breaks the window that follows it.
        for index in range(first, last + 1):
            bad.add(index)
    bad = {i for i in bad if i < n_windows}
    gap_ms = [m * 1000.0 / rate for _, m, _ in gaps]
    return {
        'duration_s': round(total_virtual_samples / rate, 3),
        'gap_count': len(gaps),
        'max_gap_ms': round(max(gap_ms), 3) if gap_ms else 0.0,
        'total_gap_ms': round(sum(gap_ms), 3),
        'windows_total': n_windows,
        'windows_usable': n_windows - len(bad),
        'usable_window_ratio': round((n_windows - len(bad)) / n_windows, 6) if n_windows else None,
        'window_s': window_s,
    }
