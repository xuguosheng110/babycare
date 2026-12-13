"""YAMNet (TFLite, CPU) cry scoring on 48 kHz PIXY PCM.

The model is the TF Hub/TF Lite task-library YAMNet classifier: 15600 float32
samples at 16 kHz in, 521 AudioSet scores out. Labels are read from the model's
embedded metadata. This is a measurement component for W1, not an alert path.
"""
import time
import zipfile

from .scenes import AudioSceneAnalyzer, label_to_zh, resolve_scheme

CRY_LABEL = 'Baby cry, infant cry'
CRY_EXTENDED_LABELS = ('Baby cry, infant cry', 'Crying, sobbing', 'Whimper')
MODEL_RATE = 16000
MODEL_SAMPLES = 15600


def load_labels(model_path):
    with zipfile.ZipFile(model_path) as z:
        name = next(n for n in z.namelist() if n.endswith('.txt'))
        return [line.strip() for line in z.read(name).decode().splitlines() if line.strip()]


class YamnetCry:
    def __init__(self, model_path, threads=2, input_rate=48000, variant='baby'):
        import numpy as np
        from scipy.signal import resample_poly
        try:
            from tflite_runtime.interpreter import Interpreter
        except ImportError:  # pragma: no cover - device fallback
            from ai_edge_litert.interpreter import Interpreter
        if input_rate % MODEL_RATE:
            raise ValueError('Input rate must be a multiple of 16 kHz')
        self.np, self.resample = np, resample_poly
        self.factor = input_rate // MODEL_RATE
        self.input_samples = MODEL_SAMPLES * self.factor
        self.labels = load_labels(model_path)
        self.variant = variant or 'baby'
        self.scheme = resolve_scheme(self.variant)
        self.analyzer = AudioSceneAnalyzer(self.labels)
        self.cry_index = self.labels.index(CRY_LABEL)
        if self.variant == 'max_baby_crying':
            self.cry_indices = [self.labels.index(lbl) for lbl in CRY_EXTENDED_LABELS if lbl in self.labels]
        else:
            self.cry_indices = [self.cry_index]
        self.interp = Interpreter(model_path=model_path, num_threads=threads)
        self.interp.allocate_tensors()
        self.inp = self.interp.get_input_details()[0]['index']
        self.out = self.interp.get_output_details()[0]['index']

    def scores(self, pcm_int16_bytes):
        """Full 521-class score vector for one window (no timing)."""
        np = self.np
        x = np.frombuffer(pcm_int16_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        if x.size != self.input_samples:
            raise ValueError('Expected %d samples' % self.input_samples)
        y = x if self.factor == 1 else self.resample(x, 1, self.factor).astype(np.float32)[:MODEL_SAMPLES]
        self.interp.set_tensor(self.inp, y.reshape(self.interp.get_input_details()[0]['shape']))
        self.interp.invoke()
        return self.interp.get_tensor(self.out).reshape(-1).copy()

    def score(self, pcm_int16_bytes):
        np = self.np
        t0 = time.perf_counter()
        x = np.frombuffer(pcm_int16_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        if x.size != self.input_samples:
            raise ValueError('Expected %d samples' % self.input_samples)
        y = x if self.factor == 1 else self.resample(x, 1, self.factor).astype(np.float32)[:MODEL_SAMPLES]
        t1 = time.perf_counter()
        self.interp.set_tensor(self.inp, y.reshape(self.interp.get_input_details()[0]['shape']))
        self.interp.invoke()
        scores = self.interp.get_tensor(self.out).reshape(-1)
        t2 = time.perf_counter()
        top = int(scores.argmax())
        analyzer = getattr(self, 'analyzer', None)
        if analyzer is not None:
            ev = analyzer.evaluate(scores, top_k=5)
            scheme = getattr(self, 'scheme', resolve_scheme(getattr(self, 'variant', 'baby')))
            cry_score = float(ev['scheme_scores'].get(scheme, 0.0))
            return {
                'cry_score': cry_score,
                'scheme': scheme,
                'scheme_scores': ev['scheme_scores'],
                'scenes': ev['scenes'],
                'top_labels': ev['top_labels'],
                'top_label': self.labels[top],
                'top_zh': label_to_zh(self.labels[top]),
                'top_score': float(scores[top]),
                'preprocess_ms': (t1 - t0) * 1e3,
                'invoke_ms': (t2 - t1) * 1e3,
                'total_ms': (t2 - t0) * 1e3,
            }
        cry_indices = getattr(self, 'cry_indices', None) or (self.cry_index,)
        cry_score = float(max(scores[i] for i in cry_indices))
        return {'cry_score': cry_score, 'top_label': self.labels[top],
                'top_zh': label_to_zh(self.labels[top]),
                'top_score': float(scores[top]), 'preprocess_ms': (t1 - t0) * 1e3,
                'invoke_ms': (t2 - t1) * 1e3, 'total_ms': (t2 - t0) * 1e3}
