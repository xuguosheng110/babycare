"""RTSP audio capture via FFmpeg pipe: drops into AudioService just like AlsaCapture.

Reads continuous s16le mono PCM at ``rate`` Hz (default 16000 Hz, matching IPC AAC
16 kHz mono and YAMNet native rate). On stream drop or EOF, restarts FFmpeg with a
bounded backoff and signals ``xrun=True`` on the next chunk so GapTracker records a
discontinuity and CryRule resets without bridging gaps.
"""
import subprocess
import time


class RtspAudioCapture:
    def __init__(self, url, rate=16000, period_samples=1600, ffmpeg='ffmpeg',
                 timeout_us=8000000, backoff_s=1.0):
        self.url = url
        self.rate = int(rate)
        self.period_samples = int(period_samples)
        self.period_bytes = self.period_samples * 2
        self.ffmpeg = ffmpeg
        self.timeout_us = int(timeout_us)
        self.backoff_s = float(backoff_s)
        self.proc = None
        self.xruns = 0
        self._need_xrun = False
        self._closed = False

    def _cmd(self):
        return [
            self.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error',
            '-rtsp_transport', 'tcp', '-stimeout', str(self.timeout_us),
            '-fflags', 'nobuffer', '-flags', 'low_delay',
            '-i', self.url, '-vn', '-ac', '1', '-ar', str(self.rate),
            '-f', 's16le', 'pipe:1',
        ]

    def _stop_proc(self):
        if self.proc is not None:
            try:
                self.proc.kill()
                self.proc.wait(timeout=3)
            except Exception:
                pass
            self.proc = None

    def _ensure_proc(self):
        if self.proc is None or self.proc.poll() is not None:
            self._stop_proc()
            self.proc = subprocess.Popen(
                self._cmd(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def _read_exact(self, n):
        buf = bytearray()
        out = self.proc.stdout
        while len(buf) < n:
            chunk = out.read(n - len(buf))
            if not chunk:
                return None
            buf.extend(chunk)
        return bytes(buf)

    def read(self):
        while not self._closed:
            self._ensure_proc()
            data = self._read_exact(self.period_bytes)
            if data is not None and len(data) == self.period_bytes:
                ts = time.monotonic()
                xrun = self._need_xrun
                self._need_xrun = False
                return data, 0, ts, xrun
            self._stop_proc()
            self.xruns += 1
            self._need_xrun = True
            time.sleep(self.backoff_s)
        raise RuntimeError('RtspAudioCapture closed')

    def close(self):
        self._closed = True
        self._stop_proc()
