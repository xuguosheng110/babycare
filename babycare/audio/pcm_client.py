"""UNIX-socket PCM client: accumulate s16le mono into a small contiguous buffer.

Used by the gate process to score YAMNet windows without sharing the audio
service's in-process ring. Slow consumers are disconnected by the server;
we reconnect and reset the buffer so windows never span a reconnect gap.
"""
import array
import socket
import threading
import time


class PcmSocketClient:
    def __init__(self, path, rate=48000, capacity_s=4.0):
        self.path, self.rate = path, rate
        self.capacity = int(rate * capacity_s)
        self._buf = array.array('h')
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self.reconnects = 0
        self.bytes_read = 0
        self._samples_rx = 0
        self._last_rx_mono = None
        self._last_read_seq = 0

    def start(self):
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name='pcm-sock', daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None

    def window_bytes(self, n_samples):
        """Latest ``n_samples`` as bytes, or None if not enough yet."""
        with self._lock:
            if len(self._buf) < n_samples:
                return None
            return self._buf[-n_samples:].tobytes()

    def fresh_window_bytes(self, n_samples, min_new_samples=1, max_age_s=2.5):
        """Return latest ``n_samples`` ONLY if fresh samples arrived since last read.

        Prevents online CryMonitor from re-scoring the exact same frozen buffer
        multiple times during an audio socket stall (which would falsely satisfy k-of-n).
        """
        now = time.monotonic()
        with self._lock:
            if len(self._buf) < n_samples:
                return None
            if self._last_rx_mono is not None and (now - self._last_rx_mono) > float(max_age_s):
                return None
            if (self._samples_rx - self._last_read_seq) < int(min_new_samples):
                return None
            self._last_read_seq = self._samples_rx
            return self._buf[-n_samples:].tobytes()

    def stream_age_s(self):
        """Seconds since last PCM packet arrived, or None if never received."""
        with self._lock:
            if self._last_rx_mono is None:
                return None
            return max(0.0, time.monotonic() - self._last_rx_mono)

    def _loop(self):
        while not self._stop.is_set():
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(2.0)
                s.connect(self.path)
                with self._lock:
                    self._buf = array.array('h')   # never splice across reconnect
                    self._last_read_seq = self._samples_rx
                while not self._stop.is_set():
                    try:
                        chunk = s.recv(4096)
                    except socket.timeout:
                        continue
                    if not chunk:
                        break
                    if len(chunk) & 1:
                        chunk = chunk[:-1]
                    if not chunk:
                        continue
                    a = array.array('h')
                    a.frombytes(chunk)
                    with self._lock:
                        self._buf.extend(a)
                        overflow = len(self._buf) - self.capacity
                        if overflow > 0:
                            del self._buf[:overflow]
                        self.bytes_read += len(chunk)
                        self._samples_rx += len(a)
                        self._last_rx_mono = time.monotonic()
                s.close()
            except OSError:
                pass
            self.reconnects += 1
            time.sleep(0.5)
