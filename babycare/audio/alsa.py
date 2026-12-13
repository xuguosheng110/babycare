"""Minimal blocking ALSA capture via ctypes (libasound.so.2), no extra packages.

Each read returns the samples plus (avail, tstamp) measured with
snd_pcm_htimestamp so that GapTracker can detect lost samples. Hardware
timestamps are requested in CLOCK_MONOTONIC; if the driver returns a zero
timestamp we fall back to time.monotonic() right after the read.
"""
import ctypes
import ctypes.util
import errno
import time

SND_PCM_STREAM_CAPTURE = 1
SND_PCM_ACCESS_RW_INTERLEAVED = 3
SND_PCM_FORMAT_S16_LE = 2
SND_PCM_TSTAMP_ENABLE = 1
SND_PCM_TSTAMP_TYPE_MONOTONIC = 1


class _Timespec(ctypes.Structure):
    _fields_ = [('tv_sec', ctypes.c_long), ('tv_nsec', ctypes.c_long)]


class AlsaError(RuntimeError):
    pass


def _lib():
    name = ctypes.util.find_library('asound') or 'libasound.so.2'
    return ctypes.CDLL(name, use_errno=True)


class AlsaCapture:
    def __init__(self, device='hw:CARD=PIXY,DEV=0', rate=48000, channels=1,
                 period_frames=960, buffer_frames=24000):
        self.device, self.rate, self.channels = device, rate, channels
        self.period, self.buffer_frames = period_frames, buffer_frames
        self.lib = _lib()
        self.pcm = ctypes.c_void_p()
        self.xruns = 0
        self.fallback_tstamps = 0
        self._open()

    def _check(self, rc, what):
        if rc < 0:
            msg = self.lib.snd_strerror(rc)
            text = ctypes.cast(msg, ctypes.c_char_p).value.decode(errors='replace') if msg else str(rc)
            raise AlsaError('%s failed: %s' % (what, text))
        return rc

    def _open(self):
        L = self.lib
        L.snd_strerror.restype = ctypes.c_void_p
        L.snd_pcm_readi.restype = ctypes.c_long
        L.snd_pcm_readi.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        L.snd_pcm_avail.restype = ctypes.c_long
        L.snd_pcm_avail.argtypes = [ctypes.c_void_p]
        self._check(L.snd_pcm_open(ctypes.byref(self.pcm), self.device.encode(),
                                   SND_PCM_STREAM_CAPTURE, 0), 'snd_pcm_open(%s)' % self.device)
        hw = ctypes.c_void_p()
        self._check(L.snd_pcm_hw_params_malloc(ctypes.byref(hw)), 'hw_params_malloc')
        try:
            self._check(L.snd_pcm_hw_params_any(self.pcm, hw), 'hw_params_any')
            self._check(L.snd_pcm_hw_params_set_access(self.pcm, hw, SND_PCM_ACCESS_RW_INTERLEAVED), 'set_access')
            self._check(L.snd_pcm_hw_params_set_format(self.pcm, hw, SND_PCM_FORMAT_S16_LE), 'set_format')
            self._check(L.snd_pcm_hw_params_set_channels(self.pcm, hw, self.channels), 'set_channels')
            self._check(L.snd_pcm_hw_params_set_rate_resample(self.pcm, hw, 0), 'disable_resample')
            self._check(L.snd_pcm_hw_params_set_rate(self.pcm, hw, self.rate, 0), 'set_rate')
            period = ctypes.c_ulong(self.period)
            self._check(L.snd_pcm_hw_params_set_period_size_near(self.pcm, hw, ctypes.byref(period), None), 'set_period')
            buf = ctypes.c_ulong(self.buffer_frames)
            self._check(L.snd_pcm_hw_params_set_buffer_size_near(self.pcm, hw, ctypes.byref(buf)), 'set_buffer')
            self._check(L.snd_pcm_hw_params(self.pcm, hw), 'hw_params')
            self.period, self.buffer_frames = period.value, buf.value
        finally:
            L.snd_pcm_hw_params_free(hw)
        sw = ctypes.c_void_p()
        self._check(L.snd_pcm_sw_params_malloc(ctypes.byref(sw)), 'sw_params_malloc')
        try:
            self._check(L.snd_pcm_sw_params_current(self.pcm, sw), 'sw_params_current')
            self._check(L.snd_pcm_sw_params_set_tstamp_mode(self.pcm, sw, SND_PCM_TSTAMP_ENABLE), 'tstamp_mode')
            if hasattr(L, 'snd_pcm_sw_params_set_tstamp_type'):
                L.snd_pcm_sw_params_set_tstamp_type(self.pcm, sw, SND_PCM_TSTAMP_TYPE_MONOTONIC)
            self._check(L.snd_pcm_sw_params(self.pcm, sw), 'sw_params')
        finally:
            L.snd_pcm_sw_params_free(sw)
        self._check(L.snd_pcm_prepare(self.pcm), 'prepare')
        self._check(L.snd_pcm_start(self.pcm), 'start')
        self._buf = ctypes.create_string_buffer(self.period * self.channels * 2)

    def read(self):
        """Blocking read of one period -> (bytes, avail, tstamp_s, xrun)."""
        L = self.lib
        xrun = False
        while True:
            n = L.snd_pcm_readi(self.pcm, self._buf, self.period)
            if n >= 0:
                break
            if n in (-errno.EPIPE, -errno.ESTRPIPE, -errno.EINTR):
                xrun = xrun or n != -errno.EINTR
                if n != -errno.EINTR:
                    self.xruns += 1
                self._check(L.snd_pcm_recover(self.pcm, int(n), 1), 'recover')
                if n == -errno.EPIPE:
                    L.snd_pcm_start(self.pcm)
                continue
            self._check(n, 'readi')
        avail = ctypes.c_ulong(0)
        ts = _Timespec()
        rc = L.snd_pcm_htimestamp(self.pcm, ctypes.byref(avail), ctypes.byref(ts))
        if rc < 0 or (ts.tv_sec == 0 and ts.tv_nsec == 0):
            self.fallback_tstamps += 1
            av = L.snd_pcm_avail(self.pcm)
            avail_frames = max(0, int(av))
            tstamp = time.monotonic()
        else:
            avail_frames = int(avail.value)
            tstamp = ts.tv_sec + ts.tv_nsec / 1e9
        data = self._buf.raw[:n * self.channels * 2]
        return data, avail_frames, tstamp, xrun

    def close(self):
        if self.pcm:
            self.lib.snd_pcm_close(self.pcm)
            self.pcm = ctypes.c_void_p()
