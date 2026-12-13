"""Fixed-capacity int16 PCM ring indexed by absolute (virtual) sample index.

Virtual indices include known-missing samples, so a window that spans a gap is
detected by index arithmetic and refused instead of being silently spliced.
"""
from array import array


class PcmRing:
    def __init__(self, capacity_samples):
        if type(capacity_samples) is not int or capacity_samples <= 0:
            raise ValueError('Positive integer capacity required')
        self.capacity = capacity_samples
        self.buf = array('h', bytes(2 * capacity_samples))
        self.end = 0          # virtual index one past the newest stored sample
        self.gaps = []        # [(start, end)) virtual ranges with no data, oldest first

    def write(self, samples, missing_before=0):
        """Append int16 samples (array('h'), bytes or sequence)."""
        if missing_before < 0:
            raise ValueError('missing_before must be >= 0')
        if isinstance(samples, (bytes, bytearray, memoryview)):
            data = array('h')
            data.frombytes(bytes(samples))
        elif isinstance(samples, array):
            data = samples
        else:
            data = array('h', samples)
        if missing_before:
            self.gaps.append((self.end, self.end + missing_before))
            self.end += missing_before
        n = len(data)
        if n >= self.capacity:
            data = data[n - self.capacity:]
            self.end += n - self.capacity
            n = self.capacity
        pos = self.end % self.capacity
        first = min(n, self.capacity - pos)
        self.buf[pos:pos + first] = data[:first]
        if first < n:
            self.buf[0:n - first] = data[first:]
        self.end += n
        oldest = self.end - self.capacity
        while self.gaps and self.gaps[0][1] <= oldest:
            self.gaps.pop(0)

    def window(self, n, end=None):
        """Return array('h') of the n samples ending at ``end`` or None if not contiguous."""
        end = self.end if end is None else end
        start = end - n
        if n <= 0 or n > self.capacity or end > self.end or start < max(0, self.end - self.capacity):
            return None
        if any(g0 < end and start < g1 for g0, g1 in self.gaps):
            return None
        pos = start % self.capacity
        first = min(n, self.capacity - pos)
        out = self.buf[pos:pos + first]
        if first < n:
            out = out + self.buf[0:n - first]
        return out

    def contiguous_samples(self):
        """Samples available ending at ``end`` without crossing a gap."""
        floor = max(0, self.end - self.capacity)
        if self.gaps:
            floor = max(floor, self.gaps[-1][1])
        return self.end - floor
