"""Audio capture service: single owner of the PIXY PCM device.

* Captures continuously (AlsaCapture), tracks gaps (GapTracker), keeps a ring
  (PcmRing) for in-process consumers (cry detection, pre-roll).
* Serves live raw PCM (s16le, mono, 48 kHz) to local clients on a UNIX socket,
  e.g. a recorder ffmpeg: ``-f s16le -ar 48000 -ac 1 -i unix:/run/babycare/audio.sock``.
  For the *recording* track a detected gap is filled with silence so that A/V
  duration stays aligned; every fill is counted in the status file. Detection
  consumers never see filled samples (they read the ring, which refuses
  windows across gaps).
* Optionally spools wall-clock anchored PCM chunks to tmpfs (``--spool-dir``)
  for pre-roll clip assembly (babycare.capture).
* Writes a JSON status file every few seconds for health checks.
"""
import argparse
import json
import os
import socket
import sys
import threading
import time
from collections import deque

from .continuity import GapTracker, summarize, GAP_TOLERANCE_S
from .ring import PcmRing

MAX_FILL_SECONDS = 5.0         # never emit more than 5 s of silence for one gap (rate-aware)
CLIENT_QUEUE_S = 2.0


class _Client:
    def __init__(self, conn, max_bytes):
        self.conn, self.max_bytes = conn, max_bytes
        self.q = deque()
        self.size = 0
        self.cv = threading.Condition()
        self.closed = False
        self.dropped = False

    def push(self, data):
        with self.cv:
            if self.closed:
                return
            if self.size + len(data) > self.max_bytes:
                self.dropped = True   # slow consumer: disconnect rather than block capture
                self.closed = True
            else:
                self.q.append(data)
                self.size += len(data)
            self.cv.notify()

    def run(self):
        try:
            while True:
                with self.cv:
                    while not self.q and not self.closed:
                        self.cv.wait(1.0)
                    if self.closed and not self.q:
                        break
                    data = self.q.popleft() if self.q else b''
                    self.size -= len(data)
                if data:
                    self.conn.sendall(data)
        except OSError:
            pass
        finally:
            self.closed = True
            try:
                self.conn.close()
            except OSError:
                pass


class AudioService:
    def __init__(self, capture, rate, ring_seconds=60, tolerance_s=GAP_TOLERANCE_S,
                 client_queue_s=CLIENT_QUEUE_S, spool=None):
        self.capture, self.rate = capture, rate
        self.tracker = GapTracker(rate, tolerance_s=tolerance_s)
        self.ring = PcmRing(rate * ring_seconds)
        self.lock = threading.Lock()
        self.clients = []
        self.filled_samples = 0
        self.started = time.time()
        self.stop = threading.Event()
        self.error = None
        self.client_queue_s = client_queue_s
        self.spool = spool

    def _emit(self, missing, item):
        payload, tstamp, avail = item
        self.ring.write(payload, missing)
        if self.spool is not None:
            self.spool.add(payload, tstamp - avail / self.rate, missing)
        out = b''
        if missing:
            fill = min(missing, int(round(self.rate * MAX_FILL_SECONDS)))
            self.filled_samples += fill
            out = bytes(2 * fill)
        out += payload
        for c in list(self.clients):
            if c.closed:
                self.clients.remove(c)
            else:
                c.push(out)

    def capture_loop(self):
        try:
            while not self.stop.is_set():
                data, avail, ts, xrun = self.capture.read()
                with self.lock:
                    for missing, _, payload in self.tracker.offer(len(data) // 2, avail, ts, xrun, payload=(data, ts, avail)):
                        self._emit(missing, payload)
        except Exception as e:
            self.error = repr(e)
            self.stop.set()

    def add_client(self, conn):
        c = _Client(conn, int(self.client_queue_s * self.rate * 2))
        with self.lock:
            self.clients.append(c)
        threading.Thread(target=c.run, daemon=True).start()

    def window(self, n):
        with self.lock:
            return self.ring.window(n)

    def status(self):
        with self.lock:
            s = summarize(self.tracker.gaps, self.tracker.virtual, self.rate)
            return {'updated': time.time(), 'started': self.started, 'rate': self.rate,
                    'continuity': s, 'xruns': self.capture.xruns,
                    'transient_spikes': self.tracker.transients,
                    'max_jitter_ms': round(self.tracker.max_jitter * 1000, 3),
                    'filled_ms_recording': round(self.filled_samples * 1000 / self.rate, 3),
                    'clients': len([c for c in self.clients if not c.closed]),
                    'last_gaps': [(round(g[0] / self.rate, 3), round(g[1] * 1000 / self.rate, 3), g[2])
                                  for g in self.tracker.gaps[-10:]],
                    'error': self.error}


def _write_status(path, data):
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(data, f)
    os.replace(tmp, path)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--device', default='hw:CARD=PIXY,DEV=0')
    p.add_argument('--rtsp', default=None,
                   help='RTSP stream URL for IPC audio capture (overrides --device)')
    p.add_argument('--rate', type=int, default=48000)
    p.add_argument('--gap-tolerance', type=float, default=None,
                   help='GapTracker jitter tolerance seconds (default 0.50 for --rtsp TCP, 0.02 for ALSA)')
    p.add_argument('--socket', default='/run/babycare/audio.sock')
    p.add_argument('--status', default='/run/babycare/audio-status.json')
    p.add_argument('--status-interval', type=float, default=5.0)
    p.add_argument('--spool-dir', help='tmpfs dir for wall-clock anchored PCM chunks (pre-roll)')
    p.add_argument('--spool-retention', type=float, default=40.0)
    args = p.parse_args(argv)
    spool = None
    if args.spool_dir:
        from ..capture.audio_spool import AudioChunkSpool
        spool = AudioChunkSpool(args.spool_dir, args.rate, retention_s=args.spool_retention)
    if args.rtsp:
        from .rtsp import RtspAudioCapture
        capture = RtspAudioCapture(args.rtsp, rate=args.rate)
        tol = 0.85 if args.gap_tolerance is None else args.gap_tolerance
    else:
        from .alsa import AlsaCapture
        capture = AlsaCapture(args.device, rate=args.rate)
        tol = GAP_TOLERANCE_S if args.gap_tolerance is None else args.gap_tolerance
    svc = AudioService(capture, args.rate, tolerance_s=tol, spool=spool)
    os.makedirs(os.path.dirname(args.socket), exist_ok=True)
    if os.path.exists(args.socket):
        os.unlink(args.socket)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(args.socket)
    os.chmod(args.socket, 0o660)
    srv.listen(8)
    srv.settimeout(1.0)
    threading.Thread(target=svc.capture_loop, name='pcm-capture', daemon=True).start()
    last = 0.0
    while not svc.stop.is_set():
        try:
            conn, _ = srv.accept()
            svc.add_client(conn)
        except socket.timeout:
            pass
        if time.monotonic() - last >= args.status_interval:
            _write_status(args.status, svc.status())
            last = time.monotonic()
    _write_status(args.status, svc.status())
    print(json.dumps({'error': svc.error}), file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main())
