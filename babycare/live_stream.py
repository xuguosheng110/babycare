"""Shared on-demand low-latency MJPEG broadcaster for Babycare 8088 & 3.5" SPI kiosk.

Why not poll ``go2rtc /api/frame.jpeg``?
Because TP-LINK ``ipc_sub`` is H.264 with a 2 s GOP: every single HTTP JPEG request
waits ~1.7-2.0 s for the next IDR keyframe (0.5 fps).

Instead, ``LiveStreamHub`` launches ONE persistent low-delay ``ffmpeg`` decoder
(``-rtsp_transport tcp -fflags nobuffer -flags low_delay`` -> ``mjpeg`` pipe at
6 fps) ONLY while at least one LAN viewer is connected, fans out frames to all
viewers with per-viewer FPS pacing (e.g. 6 fps on PC/phone, 3 fps on SPI LCD),
and shuts down automatically after ``idle_stop_s`` (default 10 s) with zero
viewers so idle CPU overhead is strictly 0%.
"""
import logging
import subprocess
import threading
import time

log = logging.getLogger('babycare.live_stream')


def build_mjpeg_cmd(rtsp_url, fps=6, quality=6, ffmpeg='ffmpeg'):
    return [
        ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error',
        '-rtsp_transport', 'tcp',
        '-fflags', 'nobuffer', '-flags', 'low_delay',
        '-i', rtsp_url,
        '-an', '-r', str(int(fps)),
        '-q:v', str(int(quality)),
        '-f', 'image2pipe', '-vcodec', 'mjpeg', '-',
    ]


class LiveStreamHub:
    """Thread-safe shared MJPEG broadcaster with automatic on-demand start/stop."""

    def __init__(self, rtsp_url='rtsp://127.0.0.1:8554/ipc_sub', fps=20,
                 idle_stop_s=10.0, fallback_fetch=None):
        self.rtsp_url = rtsp_url
        self.fps = max(1, min(int(fps), 30))
        self.idle_stop_s = float(idle_stop_s)
        self._fallback_fetch = fallback_fetch

        self._cond = threading.Condition()
        self._frame = None
        self._frame_seq = 0
        self._frame_ts = 0.0
        self._viewers = 0
        self._last_viewer_ts = 0.0
        self._worker = None
        self._proc = None
        self._stop = False

    @property
    def active_viewers(self):
        with self._cond:
            return self._viewers

    def latest_frame(self, max_age_s=3.0):
        """Return cached JPEG bytes if fresh (< max_age_s), else None."""
        with self._cond:
            if self._frame and (time.monotonic() - self._frame_ts) <= max_age_s:
                return self._frame
        return None

    def _publish(self, jpg_bytes):
        with self._cond:
            self._frame = jpg_bytes
            self._frame_seq += 1
            self._frame_ts = time.monotonic()
            self._cond.notify_all()

    def _ensure_worker(self):
        if self._worker is not None and self._worker.is_alive():
            return
        self._stop = False
        self._worker = threading.Thread(target=self._run_loop, name='live-mjpeg-hub', daemon=True)
        self._worker.start()

    def _terminate_proc(self):
        p = self._proc
        self._proc = None
        if p is not None and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=2.0)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass

    def _should_keep_running(self):
        with self._cond:
            if self._stop:
                return False
            if self._viewers > 0:
                return True
            return (time.monotonic() - self._last_viewer_ts) < self.idle_stop_s

    def _run_loop(self):
        log.info('LiveStreamHub worker started (%s @ %d fps)', self.rtsp_url, self.fps)
        try:
            while self._should_keep_running():
                if not self.rtsp_url:
                    if self._fallback_fetch:
                        jpg = self._fallback_fetch()
                        if jpg:
                            self._publish(jpg)
                    time.sleep(1.0 / self.fps)
                    continue

                cmd = build_mjpeg_cmd(self.rtsp_url, fps=self.fps)
                try:
                    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
                    self._proc = proc
                except OSError as e:
                    log.warning('LiveStreamHub ffmpeg launch failed: %s', e)
                    time.sleep(2.0)
                    continue

                buf = bytearray()
                try:
                    while self._should_keep_running() and proc.poll() is None:
                        chunk = proc.stdout.read(16384)
                        if not chunk:
                            break
                        buf.extend(chunk)
                        # Extract complete JPEG frames (SOI 0xFFD8 .. EOI 0xFFD9)
                        while True:
                            soi = buf.find(b'\xff\xd8')
                            if soi < 0:
                                if len(buf) > 262144:
                                    buf.clear()
                                break
                            if soi > 0:
                                del buf[:soi]
                            eoi = buf.find(b'\xff\xd9', 2)
                            if eoi < 0:
                                if len(buf) > 524288:
                                    buf.clear()
                                break
                            frame = bytes(buf[:eoi + 2])
                            del buf[:eoi + 2]
                            self._publish(frame)
                finally:
                    self._terminate_proc()

                if self._should_keep_running():
                    time.sleep(1.0)
        finally:
            self._terminate_proc()
            log.info('LiveStreamHub worker stopped (idle)')

    def iter_frames(self, target_fps=15.0, timeout_s=8.0):
        """Generator yielding JPEG bytes paced to ``target_fps`` for one HTTP client."""
        min_dt = 1.0 / max(0.5, min(float(target_fps or self.fps), 30.0))
        with self._cond:
            self._viewers += 1
            self._last_viewer_ts = time.monotonic()
            self._ensure_worker()
            last_seq = 0
        last_sent = 0.0
        try:
            while True:
                with self._cond:
                    self._last_viewer_ts = time.monotonic()
                    if self._frame_seq == last_seq:
                        self._cond.wait(timeout=timeout_s)
                    if self._frame_seq == last_seq or not self._frame:
                        # Fallback to single snapshot if ffmpeg is still warming up
                        if self._fallback_fetch:
                            jpg = self._fallback_fetch()
                            if jpg:
                                yield jpg
                                last_sent = time.monotonic()
                        continue
                    seq = self._frame_seq
                    frame = self._frame
                now = time.monotonic()
                wait = min_dt - (now - last_sent)
                if wait > 0:
                    time.sleep(wait)
                last_seq = seq
                last_sent = time.monotonic()
                yield frame
        finally:
            with self._cond:
                self._viewers = max(0, self._viewers - 1)
                self._last_viewer_ts = time.monotonic()

    def close(self):
        with self._cond:
            self._stop = True
            self._cond.notify_all()
        self._terminate_proc()
