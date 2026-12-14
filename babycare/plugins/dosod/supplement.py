"""Trigger-driven DOSOD prop-evidence supplement for Babycare action recognition.

Zero idle BPU cost:
  * Only invoked when a person is present OR a cry wave is active, paced by
    `interval_s` (default 1.5 s).
  * Debounces detections over a rolling window (`min_hits` within `window_s`)
    so single-frame glare never creates false feeding/diaper evidence.
  * Computes Human-Object Interaction (HOI) spatial proximity against active
    person boxes and the calibrated crib `sleep_roi`.
  * Emits clean structured `prop` evidence events (`category='prop'`) that fuse
    directly into `babycare/action_verify.py` and renders lightweight prop boxes
    on the 8088 live overlay.
"""
from collections import deque
import time
from typing import Dict, List, Optional, Sequence, Tuple

from .detector import DosodDet


def _box_near(a, b, pad_frac=0.25) -> bool:
    """Return True if box `a` overlaps or is close to box `b` (expanded by `pad_frac`)."""
    bw = max(1.0, b[2] - b[0])
    bh = max(1.0, b[3] - b[1])
    px, py = bw * pad_frac, bh * pad_frac
    return not (a[2] < b[0] - px or a[0] > b[2] + px or a[3] < b[1] - py or a[1] > b[3] + py)


def _norm_roi_to_px(sleep_roi, frame_wh):
    if not sleep_roi or len(sleep_roi) != 4 or not frame_wh:
        return None
    w, h = float(frame_wh[0]), float(frame_wh[1])
    return (sleep_roi[0] * w, sleep_roi[1] * h, sleep_roi[2] * w, sleep_roi[3] * h)


class DosodActionSupplement:
    """Rate-limited, temporally-debounced DOSOD wrapper for live `babycare-gate`."""

    def __init__(self, detector, cfg: Optional[dict] = None):
        cfg = cfg or {}
        self.detector = detector
        self.interval_s = float(cfg.get('interval_s', 0.8))
        self.window_s = float(cfg.get('window_s', 20.0))
        self.min_hits = max(1, int(cfg.get('min_hits', 2)))
        self.emit_cooldown_s = float(cfg.get('emit_cooldown_s', 45.0))
        self.require_trigger = bool(cfg.get('require_trigger', True))
        self.require_hoi = bool(cfg.get('require_hoi', True))
        self.overlay_hold_s = float(cfg.get('overlay_hold_s', 2.5))

        self._last_run_t = -1e9
        self._last_dets_t = -1e9
        self._group_hits: Dict[str, deque] = {}     # group -> deque[(ts, det, near_person, in_crib)]
        self._last_emitted: Dict[str, float] = {}   # group -> last emit ts
        self._infer_ms = deque(maxlen=100)
        self.last_dets: List[dict] = []             # latest frame props for 8088 SVG overlay
        self.last_confirmed: Dict[str, dict] = {}   # group -> latest confirmed summary
        self.stats = {
            'runs': 0,
            'skipped_idle': 0,
            'raw_props': 0,
            'confirmed_events': 0,
            'errors': 0,
        }

    def status_snapshot(self, ts: Optional[float] = None) -> dict:
        ms_list = sorted(self._infer_ms)
        p50 = round(ms_list[len(ms_list) // 2], 1) if ms_list else None
        return {
            'ts': float(ts if ts is not None else time.time()),
            'enabled': True,
            'model': getattr(self.detector, 'model_path', 'custom'),
            'num_classes': int(getattr(self.detector, 'num_classes', 0)),
            'infer_ms_p50': p50,
            'stats': dict(self.stats),
            'last_props': list(self.last_dets[:8]),
            'last_confirmed': dict(self.last_confirmed),
        }

    def process(
        self,
        t: float,
        frame_bgr,
        person_boxes: Sequence[Tuple[float, float, float, float]] = (),
        *,
        sleep_roi=None,
        cry_open: bool = False,
    ) -> List[dict]:
        """Run DOSOD on-demand and return any newly confirmed prop-evidence events."""
        triggered = bool(person_boxes) or bool(cry_open)
        if self.require_trigger and not triggered:
            self.stats['skipped_idle'] += 1
            if (t - self._last_run_t) > max(4.0, self.interval_s * 3.0):
                self.last_dets = []
            return []
        if (t - self._last_run_t) < self.interval_s:
            return []

        self._last_run_t = t
        self.stats['runs'] += 1
        t0 = time.monotonic()
        try:
            dets: List[DosodDet] = self.detector.detect(frame_bgr)
        except Exception:
            self.stats['errors'] += 1
            raise
        dt_ms = getattr(self.detector, 'last_infer_ms', None)
        if dt_ms is None:
            dt_ms = (time.monotonic() - t0) * 1000.0
        self._infer_ms.append(float(dt_ms))

        fh, fw = frame_bgr.shape[:2]
        crib_px = _norm_roi_to_px(sleep_roi, (fw, fh))
        pboxes = [tuple(float(v) for v in b[:4]) for b in (person_boxes or ())]

        self.stats['raw_props'] += len(dets)
        overlay_props = []
        # Track per-group hits in rolling window (at most 1 hit per group per frame)
        best_by_group: Dict[str, Tuple[DosodDet, bool, bool]] = {}
        for d in dets:
            if not d.group:
                continue
            near_p = any(_box_near(d.box, pb, pad_frac=0.15) for pb in pboxes)
            in_crib = bool(crib_px and _box_near(d.box, crib_px, pad_frac=0.15))
            if self.require_hoi and not (near_p or in_crib):
                continue
            overlay_props.append({
                'label': d.label,
                'label_zh': d.label_zh,
                'group': d.group,
                'icon': d.icon,
                'score': d.score,
                'box': [round(float(v), 1) for v in d.box],
                'color': d.color,
            })
            prev = best_by_group.get(d.group)
            if prev is None or d.score > prev[0].score:
                best_by_group[d.group] = (d, near_p, in_crib)

        if overlay_props:
            self.last_dets = overlay_props[:10]
            self._last_dets_t = t
        elif (t - self._last_dets_t) > self.overlay_hold_s:
            self.last_dets = []

        emitted: List[dict] = []
        for grp, (det, near_p, in_crib) in best_by_group.items():
            q = self._group_hits.setdefault(grp, deque())
            q.append((t, det, near_p, in_crib))
            while q and (t - q[0][0]) > self.window_s:
                q.popleft()
            if len(q) < self.min_hits:
                continue
            if (t - self._last_emitted.get(grp, -1e9)) < self.emit_cooldown_s:
                continue
            self._last_emitted[grp] = t
            self.stats['confirmed_events'] += 1
            peak_det = max((item[1] for item in q), key=lambda x: x.score)
            any_near_p = any(item[2] for item in q)
            any_in_crib = any(item[3] for item in q)
            loc_parts = []
            if any_near_p:
                loc_parts.append('位于照护者/人附近')
            if any_in_crib:
                loc_parts.append('位于婴儿床区域')
            loc_txt = '、'.join(loc_parts) if loc_parts else '画面检出'
            ev = {
                'ts': float(t),
                'group': grp,
                'label': peak_det.label,
                'label_zh': peak_det.label_zh,
                'icon': peak_det.icon,
                'score': round(float(peak_det.score), 3),
                'hits': len(q),
                'near_person': any_near_p,
                'in_crib': any_in_crib,
                'suggested_action': peak_det.suggested_action,
                'box': [round(float(v), 1) for v in peak_det.box],
                'evidence': f'DOSOD 本地检出{peak_det.label_zh}({peak_det.label} {int(round(peak_det.score * 100))}%)，{loc_txt}（连续 {len(q)} 帧确认）',
            }
            self.last_confirmed[grp] = ev
            emitted.append(ev)

        # Expire stale hit queues
        for grp in list(self._group_hits):
            q = self._group_hits[grp]
            while q and (t - q[0][0]) > self.window_s:
                q.popleft()
            if not q:
                del self._group_hits[grp]

        return emitted
