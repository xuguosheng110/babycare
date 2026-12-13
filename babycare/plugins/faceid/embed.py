"""faceID.hbm wrapper: aligned 112x112 BGR crops -> 128-d L2-normalised
features on the X5 BPU.

faceID.hbm is a resizer model, so pyeasy_dnn.forward()/hbDNNInfer rejects it
("please use hbDNNRoiInfer"). We stack N aligned crops into one 112 x 112N
NV12 image and run a single hbDNNRoiInfer with N ROIs through a tiny C
library (native/faceid_roi.cc, ctypes)."""
import ctypes
import hashlib
import os
import threading

import numpy as np

SIZE = 112
HERE = os.path.dirname(os.path.abspath(__file__))
LIB_CANDIDATES = (os.path.join(HERE, 'native', 'libfaceid_roi.so'),
                  '/opt/babycare/lib/libfaceid_roi.so')


def bgr_to_nv12(bgr):
    import cv2
    h, w = bgr.shape[:2]
    i420 = cv2.cvtColor(bgr, cv2.COLOR_BGR2YUV_I420).reshape(-1)
    y = i420[:h * w]
    uv = i420[h * w:].reshape(2, -1).T.reshape(-1)
    return np.ascontiguousarray(np.concatenate([y, uv]))


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for c in iter(lambda: f.read(1 << 20), b''):
            h.update(c)
    return h.hexdigest()


class RoiBackend:
    """ctypes binding of libfaceid_roi.so."""
    def __init__(self, model_path, lib_path=None):
        lib_path = lib_path or next((p for p in LIB_CANDIDATES if os.path.exists(p)), None)
        if not lib_path:
            raise FileNotFoundError('libfaceid_roi.so not built (see native/faceid_roi.cc)')
        L = ctypes.CDLL(lib_path)
        L.fr_open.restype = ctypes.c_void_p
        L.fr_open.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
        L.fr_embed.restype = ctypes.c_int
        L.fr_embed.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                               ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        L.fr_info.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        L.fr_close.argtypes = [ctypes.c_void_p]
        self.L = L
        dim = ctypes.c_int(0)
        self.h = L.fr_open(model_path.encode(), ctypes.byref(dim))
        if not self.h:
            raise RuntimeError('fr_open failed: %s' % model_path)
        self.dim = dim.value

    def info(self):
        a = np.zeros(8, np.int32)
        self.L.fr_info(self.h, a.ctypes.data)
        return dict(zip(('out_type', 'quanti', 'aligned_bytes', 'stride0', 'stride1', 'scale_len',
                         'in_type', 'dim'), a.tolist()))

    def run(self, faces):
        n = len(faces)
        img = np.ascontiguousarray(np.vstack(faces))          # (112n, 112, 3)
        nv = bgr_to_nv12(img)
        rois = np.array([[0, i * SIZE, SIZE - 1, (i + 1) * SIZE - 1] for i in range(n)], np.int32)
        out = np.zeros((n, self.dim), np.float32)
        r = self.L.fr_embed(self.h, nv.ctypes.data, SIZE, SIZE * n, rois.ctypes.data, n, out.ctypes.data)
        if r:
            raise RuntimeError('hbDNNRoiInfer failed: %d' % r)
        return out

    def close(self):
        if self.h:
            self.L.fr_close(self.h)
            self.h = None


class FaceEmbedder:
    MAX_BATCH = 16

    def __init__(self, model_path, expected_sha256=None, backend=None):
        if expected_sha256 and sha256(model_path) != expected_sha256:
            raise ValueError('faceID model sha256 mismatch: %s' % model_path)
        self.b = backend or RoiBackend(model_path)
        self.lock = threading.Lock()

    def embed(self, faces):
        """faces: list of 112x112 BGR aligned crops -> (N,128) float32 unit rows."""
        import cv2
        faces = [f if f.shape[:2] == (SIZE, SIZE) else cv2.resize(f, (SIZE, SIZE)) for f in faces]
        if not faces:
            return np.zeros((0, 128), np.float32)
        outs = []
        with self.lock:
            for i in range(0, len(faces), self.MAX_BATCH):
                outs.append(self.b.run(faces[i:i + self.MAX_BATCH]))
        v = np.vstack(outs).astype(np.float32)
        n = np.linalg.norm(v, axis=1, keepdims=True)
        return v / np.where(n > 0, n, 1.0)
