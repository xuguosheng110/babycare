"""Direct PCM audio capture (ALSA) with continuity accounting.

Pure-Python modules (ring, continuity) have no third-party dependencies so they
can be unit-tested anywhere; ``alsa`` needs libasound and ``cry`` needs numpy,
scipy and a TFLite runtime on the device.
"""
