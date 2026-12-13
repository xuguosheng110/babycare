"""Cheap motion score on a downscaled grey frame (NumPy only)."""
import numpy as np

GRID_W, GRID_H = 160, 90
DIFF_THRESHOLD = 18


def small_gray(frame_bgr):
    h, w = frame_bgr.shape[:2]
    ys = (np.arange(GRID_H) * h // GRID_H)
    xs = (np.arange(GRID_W) * w // GRID_W)
    g = frame_bgr[ys][:, xs].astype(np.int16)
    return (g[..., 0] + 2 * g[..., 1] + g[..., 2]) // 4


def roi_mask(boxes, width, height, pad=0.15):
    """Union of person boxes (pixels, x1y1x2y2), padded, on the motion grid."""
    if not len(boxes):
        return None
    m = np.zeros((GRID_H, GRID_W), bool)
    for x1, y1, x2, y2 in boxes:
        bw, bh = x2 - x1, y2 - y1
        x1, x2 = x1 - pad * bw, x2 + pad * bw
        y1, y2 = y1 - pad * bh, y2 + pad * bh
        c1 = int(max(0, x1) * GRID_W / width)
        c2 = int(min(width, x2) * GRID_W / width + 0.999)
        r1 = int(max(0, y1) * GRID_H / height)
        r2 = int(min(height, y2) * GRID_H / height + 0.999)
        m[r1:r2, c1:c2] = True
    return m


def motion_score(prev_small, cur_small, mask=None):
    if prev_small is None:
        return 0.0
    changed = np.abs(cur_small - prev_small) > DIFF_THRESHOLD
    if mask is not None and mask.any():
        return float(changed[mask].mean())
    return float(changed.mean())
