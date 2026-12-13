"""10 s time-window voting: an identity is locked only after >= min_hits
matches inside window_s, then held for lock_s (single frames never decide)."""
from collections import deque


class Voter:
    def __init__(self, window_s=10.0, min_hits=3, lock_s=30.0):
        self.window_s, self.min_hits, self.lock_s = window_s, min_hits, lock_s
        self.obs = deque()           # (t, key)  key = person_id | 'stranger' | 'noface'
        self.locked = {}             # key -> until

    def add(self, t, key):
        """Returns key if this observation (newly) locks it, else None."""
        self.obs.append((t, key))
        while self.obs and self.obs[0][0] < t - self.window_s:
            self.obs.popleft()
        for k in [k for k, u in self.locked.items() if u < t]:
            del self.locked[k]
        if key in self.locked:
            self.locked[key] = t + self.lock_s
            return None
        hits = sum(1 for _, k in self.obs if k == key)
        if hits >= self.min_hits:
            self.locked[key] = t + self.lock_s
            return key
        return None

    def hits(self, key):
        return sum(1 for _, k in self.obs if k == key)

    def active(self, t):
        return [k for k, u in self.locked.items() if u >= t]
