import socket
import threading
import time
import unittest

from babycare.audio.server import AudioService

RATE = 48000
PERIOD = 960


class FakeCapture:
    """Delivers N periods; drops 0.1 s before read index ``drop_at``."""
    def __init__(self, reads, drop_at=None):
        self.reads, self.drop_at, self.i, self.produced, self.xruns = reads, drop_at, 0, 0, 0

    def read(self):
        if self.i >= self.reads:
            raise EOFError('done')
        if self.i == self.drop_at:
            self.produced += RATE // 10
        self.produced += PERIOD
        data = bytes([self.i % 256, 0]) * PERIOD
        self.i += 1
        return data, 0, 10.0 + self.produced / RATE, False


class AudioServiceTests(unittest.TestCase):
    def test_client_gets_silence_fill_and_ring_refuses_gap(self):
        svc = AudioService(FakeCapture(100, drop_at=50), RATE, ring_seconds=10, client_queue_s=10)
        a, b = socket.socketpair()
        svc.add_client(a)
        received = bytearray()
        def reader():
            b.settimeout(2)
            try:
                while True:
                    chunk = b.recv(65536)
                    if not chunk:
                        break
                    received.extend(chunk)
            except OSError:
                pass
        t = threading.Thread(target=reader)
        t.start()
        svc.capture_loop()                      # runs until FakeCapture raises EOFError
        self.assertIn('EOFError', svc.error)
        time.sleep(0.3)
        for c in svc.clients:
            c.closed = True
            with c.cv:
                c.cv.notify()
        t.join(3)
        st = svc.status()
        self.assertEqual(st['continuity']['gap_count'], 1)
        self.assertAlmostEqual(st['filled_ms_recording'], 100.0, delta=1)
        # 99 periods committed (last one held by the tracker) + 0.1 s silence.
        self.assertEqual(len(received), 2 * (99 * PERIOD + RATE // 10))
        self.assertIsNone(svc.window(60 * PERIOD))   # spans the gap
        self.assertIsNotNone(svc.window(40 * PERIOD))

    def test_slow_client_is_dropped_not_blocking(self):
        svc = AudioService(FakeCapture(10), RATE)
        a, _b = socket.socketpair()
        from babycare.audio.server import _Client
        c = _Client(a, max_bytes=100)
        svc.clients.append(c)                    # no sender thread: never drains
        svc.capture_loop()
        self.assertTrue(c.dropped)


if __name__ == '__main__':
    unittest.main()
