"""Pre-cloud privacy: pixelate every face that is not a confirmed baby."""
import numpy as np


def blur_faces(img, faces, keep=None, block=8, pad=0.25):
    """Return a copy of img with faces pixelated.

    faces: iterable of (x1,y1,x2,y2) or objects with .box.
    keep:  parallel iterable of bools (True = leave visible, e.g. role=='baby').
           Default: blur all. Unknown/unmatched faces are always blurred.
    """
    import cv2
    out = img.copy()
    H, W = out.shape[:2]
    faces = list(faces)
    keep = list(keep) if keep is not None else [False] * len(faces)
    for f, k in zip(faces, keep):
        if k:
            continue
        x1, y1, x2, y2 = getattr(f, 'box', f)[:4]
        px, py = (x2 - x1) * pad, (y2 - y1) * pad
        x1, y1 = int(max(0, x1 - px)), int(max(0, y1 - py))
        x2, y2 = int(min(W, x2 + px)), int(min(H, y2 + py))
        if x2 - x1 < 2 or y2 - y1 < 2:
            continue
        roi = out[y1:y2, x1:x2]
        small = cv2.resize(roi, (max(1, (x2 - x1) // block), max(1, (y2 - y1) // block)),
                           interpolation=cv2.INTER_LINEAR)
        out[y1:y2, x1:x2] = cv2.resize(small, (x2 - x1, y2 - y1), interpolation=cv2.INTER_NEAREST)
    return out


def blur_for_cloud(img, faces, roles):
    """roles: per-face role strings from the plugin ('baby', 'parent', 'adult',
    'stranger', None). Only 'baby' stays visible."""
    return blur_faces(img, faces, [r == 'baby' for r in roles])
