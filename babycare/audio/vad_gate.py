"""Adaptive L0 acoustic energy & speech/cry-band gate before YAMNet inference.

Audio capture (16 kHz mono s16le, 32 KB/s) stays resident so pre-roll never
loses sound, while heavy YAMNet TFLite classification runs ONLY when acoustic
energy rises above an adaptive ambient noise floor (plus a hangover tail).
This mirrors the vision pipeline's "cheap gate -> heavy model" principle and
skips ~75-90% of CPU inference during quiet room periods.
"""
import math
import numpy as np

DEFAULT_ENERGY_GATE = {
    'enabled': True,
    'min_db': -48.0,          # absolute floor below which room is definitely quiet
    'margin_db': 6.0,         # dB above adaptive ambient noise floor to wake YAMNet
    'hangover_s': 8.0,        # keep YAMNet awake after loud energy to avoid clipping tails
    'floor_alpha': 0.05,      # slow EMA for ambient noise floor (only updated on quiet windows)
    'band_hz': (300.0, 3500.0),
    'band_min_ratio': 0.12,   # infant cry/voice energy concentration in 300-3500 Hz
}


def window_energy_stats(pcm_int16_bytes, rate=16000, band_hz=(300.0, 3500.0)):
    """Return (rms_dbfs, band_ratio) for an int16 mono PCM buffer."""
    x = np.frombuffer(pcm_int16_bytes, dtype=np.int16).astype(np.float32) / 32768.0
    if x.size == 0:
        return -120.0, 0.0
    # Remove DC offset so low-cost IPC mics with DC bias don't fool RMS.
    x = x - float(x.mean())
    rms = float(np.sqrt(np.mean(x * x)))
    rms_db = 20.0 * math.log10(max(rms, 1e-6))
    # Lightweight single rFFT over downsampled/full 16k window (~0.15 ms on ARM).
    spec = np.abs(np.fft.rfft(x)) ** 2
    total = float(spec.sum())
    if total <= 1e-12:
        return rms_db, 0.0
    freqs = np.fft.rfftfreq(x.size, d=1.0 / float(rate))
    lo, hi = band_hz
    band = float(spec[(freqs >= lo) & (freqs <= hi)].sum())
    return rms_db, band / total


class AudioEnergyGate:
    """Cheap acoustic gate deciding whether to invoke YAMNet on a PCM window."""

    def __init__(self, cfg=None, rate=16000):
        merged = dict(DEFAULT_ENERGY_GATE)
        if cfg:
            merged.update({k: v for k, v in cfg.items() if k in merged})
        self.cfg = merged
        self.rate = int(rate)
        self.noise_floor_db = None
        self._wake_until = -1e9
        self.stats = {
            'checked': 0,
            'passed': 0,
            'skipped_quiet': 0,
            'noise_floor_db': None,
            'last_db': None,
            'last_band_ratio': None,
        }

    @property
    def enabled(self):
        return bool(self.cfg.get('enabled', True))

    def should_classify(self, pcm_int16_bytes, now, force_awake=False):
        """Return True if YAMNet should score this window, False to skip."""
        if not self.enabled:
            return True
        rms_db, band_ratio = window_energy_stats(
            pcm_int16_bytes, rate=self.rate, band_hz=tuple(self.cfg['band_hz']))
        self.stats['checked'] += 1
        self.stats['last_db'] = round(rms_db, 2)
        self.stats['last_band_ratio'] = round(band_ratio, 3)

        if self.noise_floor_db is None:
            # Bootstrap floor conservatively so initial loud sound still triggers.
            self.noise_floor_db = min(rms_db, float(self.cfg['min_db']))

        threshold_db = max(float(self.cfg['min_db']),
                           self.noise_floor_db + float(self.cfg['margin_db']))
        loud = rms_db >= threshold_db and band_ratio >= float(self.cfg['band_min_ratio'])

        if loud:
            self._wake_until = max(self._wake_until, now + float(self.cfg['hangover_s']))
            self.stats['passed'] += 1
            self.stats['noise_floor_db'] = round(self.noise_floor_db, 2)
            return True

        # Quiet window: slowly track ambient baseline (AC hum, white noise, fan).
        alpha = float(self.cfg['floor_alpha'])
        self.noise_floor_db = (1.0 - alpha) * self.noise_floor_db + alpha * rms_db
        self.stats['noise_floor_db'] = round(self.noise_floor_db, 2)

        if force_awake or now <= self._wake_until:
            self.stats['passed'] += 1
            return True

        self.stats['skipped_quiet'] += 1
        return False
