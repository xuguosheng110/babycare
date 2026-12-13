"""Audio chunk spool on tmpfs, each chunk anchored to wall-clock time.

File name: ``a-<start_epoch_us>-<samples>.pcm`` (raw s16le mono). The anchor
comes from the ALSA hardware timestamp of the read (monotonic) converted to
epoch at write time, so drift between the audio clock and the system clock
never accumulates beyond one chunk. A capture gap always closes the current
chunk; the next chunk carries its own anchor (no silence is spooled).
"""
import os
import re
import time

NAME = re.compile(r'^a-(\d+)-(\d+)\.pcm$')


def mono_to_epoch(mono_s):
    return mono_s + (time.time() - time.monotonic())


class AudioChunkSpool:
    def __init__(self, directory, rate=48000, chunk_s=1.0, retention_s=40.0, to_epoch=mono_to_epoch):
        self.dir, self.rate = directory, rate
        self.chunk_samples = int(rate * chunk_s)
        self.retention_s = retention_s
        self.to_epoch = to_epoch
        self.buf = bytearray()
        self.start_epoch = None
        os.makedirs(directory, exist_ok=True)

    def add(self, data, end_mono_s, missing_before=0):
        """``data`` are the newest samples, the last one captured at ``end_mono_s``."""
        if missing_before and self.buf:
            self._close()
        n = len(data) // 2
        if not self.buf:
            self.start_epoch = self.to_epoch(end_mono_s) - n / self.rate
        self.buf += data
        if len(self.buf) // 2 >= self.chunk_samples:
            self._close()

    def _close(self):
        if not self.buf:
            return
        n = len(self.buf) // 2
        name = 'a-%d-%d.pcm' % (round(self.start_epoch * 1e6), n)
        tmp = os.path.join(self.dir, '.' + name)
        with open(tmp, 'wb') as f:
            f.write(self.buf)
        os.replace(tmp, os.path.join(self.dir, name))
        self.buf = bytearray()
        self.start_epoch = None
        self.prune()

    def flush(self):
        self._close()

    def prune(self, now=None):
        now = time.time() if now is None else now
        for c in list_chunks(self.dir, self.rate):
            if c['end'] < now - self.retention_s:
                try:
                    os.unlink(c['path'])
                except FileNotFoundError:
                    pass


def list_chunks(directory, rate=48000):
    out = []
    for name in os.listdir(directory):
        m = NAME.match(name)
        if m:
            start = int(m.group(1)) / 1e6
            n = int(m.group(2))
            out.append({'path': os.path.join(directory, name), 'name': name,
                        'start': start, 'samples': n, 'end': start + n / rate})
    out.sort(key=lambda c: c['start'])
    return out


def assemble(chunks, start_epoch, end_epoch, rate=48000, read=None):
    """Return (pcm_bytes, gaps) covering exactly [start, end) at ``rate``.

    Chunks are placed by their own anchor; uncovered ranges become silence
    and are reported as ``(offset_s, duration_s)`` gaps (>= 5 ms only).
    Overlaps (anchor jitter) are resolved by keeping the earlier chunk.
    """
    read = read or (lambda p: open(p, 'rb').read())
    total = int(round((end_epoch - start_epoch) * rate))
    out = bytearray(2 * total)
    covered = 0                                  # samples written so far, contiguous frontier
    gaps = []
    for c in chunks:
        if c['end'] <= start_epoch or c['start'] >= end_epoch:
            continue
        data = read(c['path'])
        pos = int(round((c['start'] - start_epoch) * rate))
        skip = 0
        if pos < covered:
            skip, pos = covered - pos, covered
        if pos > covered and pos - covered >= rate * 0.005:
            gaps.append((covered / rate, (pos - covered) / rate))
        elif pos > covered:                       # sub-5 ms anchor jitter: butt-join
            pos = covered
        n = min(len(data) // 2 - skip, total - pos)
        if n <= 0:
            continue
        out[2 * pos:2 * (pos + n)] = data[2 * skip:2 * (skip + n)]
        covered = pos + n
    if total - covered >= rate * 0.005:
        gaps.append((covered / rate, (total - covered) / rate))
    return bytes(out), gaps
