"""Multi-window cry decision: fire when >= k of the last n window scores are
>= threshold; then stay quiet for ``refractory_s``. Window hop is fixed by the
caller (W1 default 0.5 s). Defaults come from docs/validation-cry-w1.md."""
from collections import deque

DEFAULT_VARIANT = 'baby'          # 'baby' or 'max_baby_crying'
DEFAULT_THRESHOLD = 0.1
DEFAULT_K, DEFAULT_N = 2, 3
DEFAULT_REFRACTORY_S = 30.0


class CryRule:
    def __init__(self, threshold=DEFAULT_THRESHOLD, k=DEFAULT_K, n=DEFAULT_N,
                 refractory_s=DEFAULT_REFRACTORY_S, hop_s=0.5):
        if not 1 <= k <= n:
            raise ValueError('need 1 <= k <= n')
        self.threshold, self.k, self.n = threshold, k, n
        self.refractory = int(round(refractory_s / hop_s))
        self.hits = deque(maxlen=n)
        self.i = -1
        self.last = -10 ** 9

    def update(self, score):
        """Feed one window score; returns True when the rule fires."""
        self.i += 1
        self.hits.append(score >= self.threshold)
        if self.i - self.last < self.refractory:
            return False
        if sum(self.hits) >= self.k:
            self.last = self.i
            return True
        return False

    def reset(self):
        """Call on an audio gap: windows across a gap must not combine."""
        self.hits.clear()
