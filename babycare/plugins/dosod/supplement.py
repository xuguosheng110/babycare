"""Trigger-driven DOSOD prop-evidence supplement with motion-burst & 2-stage ROI re-check.

Low idle BPU cost, high accuracy on tiny nursery props (baby bottle / pacifier / wipes):
  * Triggers on ANY of: trusted person present, active motion burst (`gate_state == 'ACTIVE'`
    or `motion >= active_motion_threshold`), or active cry wave. Empty calm room = 0 BPU!
  * Adaptive cadence: relaxed cruise (`interval_s`, default 0.8 s) when calm, automatic
    burst acceleration (`active_interval_s`, default 0.4 s) during motion or crying.
  * Two-stage precision re-check (`recheck_enabled=True`):
      - Stage 1 (full-frame): scans at loose `recheck_min_score` (0.14) to surface tiny
        or borderline nursery props without discarding them prematurely.
      - Stage 2 (local high-res ROI zoom on BPU, capped by `recheck_cooldown_s`): crops
        a zoomed square ROI around either (a) a borderline/medium-confidence Stage-1
        candidate, or (b) the active person's upper-body/hand zone or crib ROI during a
        motion/cry burst when Stage 1 missed small objects. Maps confirmed boxes back to
        full-frame pixels with 2x-4x higher effective resolution!
  * Human-Object Interaction (HOI) spatial proximity filter + multi-frame temporal debounce
    (`min_hits` within `window_s`) prevent distant background clutter from creating false
    feeding/diaper evidence.
"""
from collections import deque
import time
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .detector import DosodDet
from .vocab import PROP_GROUPS, classify_prop


def _box_iou(a, b) -> float:
    ix = max(0.0, min(float(a[2]), float(b[2])) - max(float(a[0]), float(b[0])))
    iy = max(0.0, min(float(a[3]), float(b[3])) - max(float(a[1]), float(b[1])))
    inter = ix * iy
    if inter <= 0.0:
        return 0.0
    ua = max(0.0, float(a[2]) - float(a[0])) * max(0.0, float(a[3]) - float(a[1]))
    ub = max(0.0, float(b[2]) - float(b[0])) * max(0.0, float(b[3]) - float(b[1]))
    u = ua + ub - inter
    return inter / u if u > 0.0 else 0.0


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


def _call_detect(detector, img, score_threshold: Optional[float] = None) -> List[DosodDet]:
    """Call detector.detect() passing optional score_threshold when supported."""
    if score_threshold is None:
        return list(detector.detect(img) or ())
    try:
        return list(detector.detect(img, score_threshold=float(score_threshold)) or ())
    except TypeError:
        return list(detector.detect(img) or ())


def _square_crop_box(
    target_box: Tuple[float, float, float, float],
    fw: int,
    fh: int,
    *,
    scale: float = 3.2,
    min_side: int = 280,
    max_frac: float = 0.85,
) -> Optional[Tuple[int, int, int, int]]:
    """Build a zoomed even-sized square crop inside `(fw, fh)` around `target_box`.

    Returns `None` when the frame is too small or zooming would yield no resolution gain.
    """
    if fw < 64 or fh < 64:
        return None
    x1, y1, x2, y2 = (float(v) for v in target_box[:4])
    bw = max(8.0, x2 - x1)
    bh = max(8.0, y2 - y1)
    cx = (x1 + x2) * 0.5
    cy = (y1 + y2) * 0.5

    short_dim = float(min(fw, fh))
    # Cap minimum crop side proportionally on 640x360 streams so small objects still get 2x-3x zoom
    eff_min = min(float(min_side), max(160.0, short_dim * 0.55))
    max_side = min(520.0, short_dim * float(max_frac))
    side = max(eff_min, min(max_side, max(bw, bh) * float(scale)))
    side = min(side, float(fw), float(fh))
    if side < 48.0:
        return None
    if side >= fw * 0.92 and side >= fh * 0.92:
        return None

    half = side * 0.5
    ix1 = int(round(cx - half))
    iy1 = int(round(cy - half))
    ix1 = max(0, min(fw - int(round(side)), ix1))
    iy1 = max(0, min(fh - int(round(side)), iy1))
    sw = min(fw - ix1, max(32, int(round(side)) & ~1))
    sh = min(fh - iy1, max(32, int(round(side)) & ~1))
    ix2 = ix1 + sw
    iy2 = iy1 + sh
    if ix2 - ix1 < 32 or iy2 - iy1 < 32:
        return None
    return (ix1, iy1, ix2, iy2)


def _shift_det(d: DosodDet, ox: int, oy: int, fw: int, fh: int) -> DosodDet:
    x1 = max(0.0, min(float(fw), float(d.box[0]) + ox))
    y1 = max(0.0, min(float(fh), float(d.box[1]) + oy))
    x2 = max(0.0, min(float(fw), float(d.box[2]) + ox))
    y2 = max(0.0, min(float(fh), float(d.box[3]) + oy))
    return DosodDet(
        class_id=d.class_id,
        label=d.label,
        score=d.score,
        box=(round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1)),
        group=d.group,
        label_zh=d.label_zh,
        icon=d.icon,
        suggested_action=d.suggested_action,
        color=d.color,
    )


def _center_in_any(box, targets) -> bool:
    cx = (float(box[0]) + float(box[2])) * 0.5
    cy = (float(box[1]) + float(box[3])) * 0.5
    for tb in targets:
        if tb[0] <= cx <= tb[2] and tb[1] <= cy <= tb[3]:
            return True
    return False


def _upper_hand_roi(pbox: Tuple[float, float, float, float]) -> Tuple[float, float, float, float]:
    """Focus on caregiver/person upper torso & hand zone (top 72% height, +12% width)."""
    x1, y1, x2, y2 = pbox
    bw = max(1.0, x2 - x1)
    bh = max(1.0, y2 - y1)
    return (x1 - 0.12 * bw, y1, x2 + 0.12 * bw, y1 + 0.72 * bh)


def _pose_wrist_roi(person_tracks: Sequence[dict]) -> Optional[Tuple[float, float, float, float]]:
    """Build a focused hand-zone box from the largest tracked caregiver's wrist keypoints (#9/#10)."""
    best_area = -1.0
    best_roi = None
    for tr in person_tracks or ():
        if not isinstance(tr, dict):
            continue
        tbox = tr.get('box')
        wrists = tr.get('wrists')
        if not tbox or len(tbox) < 4 or not wrists:
            continue
        bw = max(1.0, float(tbox[2]) - float(tbox[0]))
        bh = max(1.0, float(tbox[3]) - float(tbox[1]))
        area = bw * bh
        if (bw * bw + bh * bh) ** 0.5 < 70.0 or area <= best_area:
            continue
        pts = [(float(w[0]), float(w[1])) for w in wrists if len(w) >= 2]
        if not pts:
            continue
        if len(pts) == 2 and ((pts[0][0] - pts[1][0]) ** 2 + (pts[0][1] - pts[1][1]) ** 2) ** 0.5 <= 160.0:
            cx = (pts[0][0] + pts[1][0]) * 0.5
            cy = (pts[0][1] + pts[1][1]) * 0.5
        else:
            # Pick the higher/more active wrist (smaller y in image coordinates)
            cx, cy = min(pts, key=lambda p: p[1])
        half = max(44.0, min(90.0, 0.28 * max(bw, bh)))
        best_area = area
        best_roi = (cx - half, cy - half, cx + half, cy + half)
    return best_roi


def _canonical_vote_label(label: str) -> str:
    """Normalize synonym labels while preventing distinct props (e.g. bottle+bib, diaper+wipes) from merging."""
    low = str(label or '').strip().lower()
    if low in ('baby bottle', 'feeding bottle', 'bottle'):
        return 'baby_bottle'
    if low in ('cup', 'mug', 'sippy cup', 'thermos'):
        return 'cup'
    if low in ('diaper', 'nappy'):
        return 'diaper'
    if low in ('wet wipes', 'baby wipes', 'tissue', 'tissue box'):
        return 'wet_wipes'
    if low in ('pacifier', 'teether', 'dummy'):
        return 'pacifier'
    return low or 'prop'


class DosodActionSupplement:
    """Rate-limited, motion-burst, 2-stage ROI-recheck DOSOD wrapper for live `babycare-gate`."""

    def __init__(self, detector, cfg: Optional[dict] = None):
        cfg = cfg or {}
        self.detector = detector
        self.score_threshold = float(cfg.get('score_threshold', getattr(detector, 'score_threshold', 0.25)))
        self.interval_s = float(cfg.get('interval_s', 0.8))
        self.active_interval_s = float(cfg.get('active_interval_s', 0.4))
        self.active_motion_threshold = float(cfg.get('active_motion_threshold', 0.022))
        self.recheck_enabled = bool(cfg.get('recheck_enabled', True))
        self.recheck_min_score = float(cfg.get('recheck_min_score', 0.14))
        self.recheck_high_skip = float(cfg.get('recheck_high_skip', 0.55))
        self.recheck_cooldown_s = float(cfg.get('recheck_cooldown_s', 0.8))
        self.recheck_crop_scale = float(cfg.get('recheck_crop_scale', 3.2))
        self.recheck_min_crop_px = int(cfg.get('recheck_min_crop_px', 280))
        self.recheck_blind_min_score = float(cfg.get('recheck_blind_min_score', max(self.score_threshold, 0.38)))
        self.window_s = float(cfg.get('window_s', 20.0))
        self.min_hits = max(1, int(cfg.get('min_hits', 2)))
        self.emit_cooldown_s = float(cfg.get('emit_cooldown_s', 45.0))
        self.require_trigger = bool(cfg.get('require_trigger', True))
        self.require_hoi = bool(cfg.get('require_hoi', True))
        self.hoi_pad_frac = float(cfg.get('hoi_pad_frac', 0.06))
        self.wrist_hoi_frac = float(cfg.get('wrist_hoi_frac', 0.35))
        self.min_prop_px = float(cfg.get('min_prop_px', 14.0))
        self.static_bg_after_s = float(cfg.get('static_bg_after_s', 120.0))
        self.static_bg_iou = float(cfg.get('static_bg_iou', 0.85))
        self.static_bg_memory_s = float(cfg.get('static_bg_memory_s', 14400.0))
        self.overlay_hold_s = float(cfg.get('overlay_hold_s', 2.5))

        self._last_run_t = -1e9
        self._last_recheck_t = -1e9
        self._last_dets_t = -1e9
        self._group_hits: Dict[str, deque] = {}     # group -> deque[(ts, det, near_person, in_crib, rechecked)]
        self._last_emitted: Dict[str, float] = {}   # group -> last emit ts
        self._static_watch: List[dict] = []         # stationary prop candidates [{group, box, first_t, last_t}]
        self._static_bg: List[Tuple[str, Tuple[float, float, float, float], float]] = []  # (group, box, expire_t)
        self._infer_ms = deque(maxlen=100)
        self._recheck_ms = deque(maxlen=100)
        self.last_dets: List[dict] = []             # latest frame props for 8088 SVG overlay
        self.last_confirmed: Dict[str, dict] = {}   # group -> latest confirmed summary
        self.stats = {
            'runs': 0,
            'motion_burst_runs': 0,
            'recheck_runs': 0,
            'recheck_rescued': 0,
            'static_bg_suppressed': 0,
            'skipped_idle': 0,
            'raw_props': 0,
            'confirmed_events': 0,
            'errors': 0,
        }

    def _vocab_coverage(self):
        vocab = getattr(self.detector, 'class_names', None) or getattr(self.detector, 'vocab', None) or ()
        if not vocab:
            return None, None
        supported = set()
        for name in vocab:
            meta = classify_prop(name)
            if meta:
                supported.add(meta['group'])
        all_groups = list(PROP_GROUPS.keys())
        return (
            [g for g in all_groups if g in supported],
            [g for g in all_groups if g not in supported],
        )

    @property
    def engine_label(self) -> str:
        mpath = str(getattr(self.detector, 'model_path', '') or '').lower()
        cls_name = type(self.detector).__name__
        n_cls = int(getattr(self.detector, 'num_classes', 0) or 0)
        if cls_name == 'DosodBpuDetector' or ('dosod' in mpath and n_cls >= 80):
            return 'DOSOD'
        if cls_name == 'NurseryOnnxDetector':
            return 'ONNX 道具引擎'
        return 'BPU 道具引擎'

    def status_snapshot(self, ts: Optional[float] = None) -> dict:
        ms_list = sorted(self._infer_ms)
        p50 = round(ms_list[len(ms_list) // 2], 1) if ms_list else None
        rc_list = sorted(self._recheck_ms)
        rc_p50 = round(rc_list[len(rc_list) // 2], 1) if rc_list else None
        sup_groups, unsup_groups = self._vocab_coverage()
        return {
            'ts': float(ts if ts is not None else time.time()),
            'enabled': True,
            'engine_label': self.engine_label,
            'model': getattr(self.detector, 'model_path', 'custom'),
            'num_classes': int(getattr(self.detector, 'num_classes', 0)),
            'supported_groups': sup_groups,
            'unsupported_groups': unsup_groups,
            'infer_ms_p50': p50,
            'recheck_ms_p50': rc_p50,
            'recheck_enabled': bool(self.recheck_enabled),
            'active_interval_s': float(self.active_interval_s),
            'stats': dict(self.stats),
            'last_props': list(self.last_dets[:8]),
            'last_confirmed': dict(self.last_confirmed),
        }

    def _hoi_flags(self, box, pboxes, crib_px) -> Tuple[bool, bool]:
        near_p = any(_box_near(box, pb, pad_frac=self.hoi_pad_frac) for pb in pboxes)
        in_crib = bool(crib_px and _box_near(box, crib_px, pad_frac=max(0.10, self.hoi_pad_frac)))
        return near_p, in_crib

    def _wrist_hoi(self, box, person_tracks, group: str = '') -> Tuple[bool, Optional[float]]:
        """Check whether prop center sits close to a caregiver's COCO wrist keypoint (#9/#10)."""
        if not person_tracks:
            return False, None
        bcx = (float(box[0]) + float(box[2])) * 0.5
        bcy = (float(box[1]) + float(box[3])) * 0.5
        solo_track = len(person_tracks) == 1
        best_norm = None
        for tr in person_tracks:
            wrists = tr.get('wrists') if isinstance(tr, dict) else None
            tbox = tr.get('box') if isinstance(tr, dict) else None
            if not wrists or not tbox or len(tbox) < 4:
                continue
            bw = max(1.0, float(tbox[2]) - float(tbox[0]))
            bh = max(1.0, float(tbox[3]) - float(tbox[1]))
            # A solo horizontal crawling/lying baby next to their own worn diaper is NOT handheld care
            if solo_track and group == 'diaper_prop' and bw > bh * 1.15:
                continue
            pdiag = max(1.0, (bw ** 2 + bh ** 2) ** 0.5)
            for w in wrists:
                if len(w) < 2:
                    continue
                d_norm = (((float(w[0]) - bcx) ** 2 + (float(w[1]) - bcy) ** 2) ** 0.5) / pdiag
                if best_norm is None or d_norm < best_norm:
                    best_norm = d_norm
        if best_norm is None:
            return False, None
        return best_norm <= self.wrist_hoi_frac, round(float(best_norm), 3)

    def _box_large_enough(self, box) -> bool:
        bw = float(box[2]) - float(box[0])
        bh = float(box[3]) - float(box[1])
        return bw >= self.min_prop_px and bh >= self.min_prop_px

    def _is_static_bg_prop(self, t: float, group: str, box: Tuple[float, float, float, float]) -> bool:
        """Suppress unmoving tabletop cups/bottles (`IoU >= static_bg_iou` for `>= static_bg_after_s`).

        Never suppresses `crib_anchor` or `sleep_safety_prop` (blankets/pillows in crib stay still!).
        """
        if self.static_bg_after_s <= 0 or group in ('crib_anchor', 'sleep_safety_prop'):
            return False
        self._static_bg = [(g, b, exp) for g, b, exp in self._static_bg if exp > t]
        for g, b, _ in self._static_bg:
            if g == group and _box_iou(box, b) >= self.static_bg_iou:
                self.stats['static_bg_suppressed'] += 1
                return True
        # Prune stale watchers (> 60s unseen)
        self._static_watch = [w for w in self._static_watch if (t - w['last_t']) <= 60.0]
        for w in self._static_watch:
            if w['group'] == group and _box_iou(box, w['box']) >= self.static_bg_iou:
                w['last_t'] = t
                if (t - w['first_t']) >= self.static_bg_after_s:
                    self._static_bg.append((group, w['box'], t + self.static_bg_memory_s))
                    self.stats['static_bg_suppressed'] += 1
                    return True
                return False
        self._static_watch.append({'group': group, 'box': tuple(box), 'first_t': t, 'last_t': t})
        return False

    def _run_stage2_crop(
        self,
        t: float,
        frame_bgr,
        crop_box: Tuple[int, int, int, int],
        main_thr: float,
        pboxes,
        crib_px,
    ) -> List[Tuple[DosodDet, bool, bool]]:
        ox, oy, ox2, oy2 = crop_box
        fh, fw = frame_bgr.shape[:2]
        crop = np.ascontiguousarray(frame_bgr[oy:oy2, ox:ox2])
        self._last_recheck_t = t
        self.stats['recheck_runs'] += 1
        t0 = time.monotonic()
        try:
            s2_raw = _call_detect(self.detector, crop, score_threshold=main_thr)
        except Exception:
            self.stats['errors'] += 1
            return []
        dt_ms = getattr(self.detector, 'last_infer_ms', None)
        if dt_ms is None:
            dt_ms = (time.monotonic() - t0) * 1000.0
        self._recheck_ms.append(float(dt_ms))

        kept: List[Tuple[DosodDet, bool, bool]] = []
        for d in s2_raw:
            if not d.group or d.score < main_thr:
                continue
            shifted = _shift_det(d, ox, oy, fw, fh)
            if not self._box_large_enough(shifted.box):
                continue
            if self._is_static_bg_prop(t, shifted.group, shifted.box):
                continue
            near_p, in_crib = self._hoi_flags(shifted.box, pboxes, crib_px)
            if self.require_hoi and not (near_p or in_crib):
                continue
            kept.append((shifted, near_p, in_crib))
        return kept

    def process(
        self,
        t: float,
        frame_bgr,
        person_boxes: Sequence[Tuple[float, float, float, float]] = (),
        *,
        person_tracks: Sequence[dict] = (),
        sleep_roi=None,
        cry_open: bool = False,
        motion: float = 0.0,
        gate_state: str = '',
    ) -> List[dict]:
        """Run DOSOD on-demand (with motion-burst cadence & 2-stage ROI re-check)."""
        motion_val = float(motion or 0.0)
        is_motion_burst = (
            str(gate_state or '').upper() == 'ACTIVE'
            or motion_val >= self.active_motion_threshold
        )
        is_burst = is_motion_burst or bool(cry_open)
        triggered = bool(person_boxes) or is_burst
        if self.require_trigger and not triggered:
            self.stats['skipped_idle'] += 1
            if (t - self._last_run_t) > max(4.0, self.interval_s * 3.0):
                self.last_dets = []
            return []

        eff_interval = min(self.interval_s, self.active_interval_s) if is_burst else self.interval_s
        if (t - self._last_run_t) < eff_interval:
            return []

        self._last_run_t = t
        self.stats['runs'] += 1
        if is_motion_burst:
            self.stats['motion_burst_runs'] += 1

        main_thr = float(getattr(self.detector, 'score_threshold', self.score_threshold))
        stage1_thr = min(main_thr, self.recheck_min_score) if self.recheck_enabled else main_thr

        t0 = time.monotonic()
        try:
            dets: List[DosodDet] = _call_detect(self.detector, frame_bgr, score_threshold=stage1_thr)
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

        # Partition Stage-1 HOI nursery detections into strong (>= main_thr) vs borderline
        strong_s1: List[Tuple[DosodDet, bool, bool]] = []
        borderline_s1: List[Tuple[DosodDet, bool, bool]] = []
        for d in dets:
            if not d.group:
                continue
            if not self._box_large_enough(d.box):
                continue
            near_p, in_crib = self._hoi_flags(d.box, pboxes, crib_px)
            if self.require_hoi and not (near_p or in_crib):
                continue
            if self._is_static_bg_prop(t, d.group, d.box):
                continue
            if d.score >= main_thr:
                strong_s1.append((d, near_p, in_crib))
            elif self.recheck_enabled and d.score >= stage1_thr:
                borderline_s1.append((d, near_p, in_crib))

        # Stage 2: High-res local ROI zoom re-check (max 1 crop per frame, rate-limited)
        can_recheck = self.recheck_enabled and (t - self._last_recheck_t) >= self.recheck_cooldown_s
        s2_results: List[Tuple[DosodDet, bool, bool]] = []
        s2_mode = None
        if can_recheck:
            crop_box = None
            # Priority 1: Zoom into borderline small-object candidate or medium-score (< recheck_high_skip) prop
            verify_pool = list(borderline_s1) + [
                item for item in strong_s1 if item[0].score < self.recheck_high_skip
            ]
            if verify_pool:
                # Prefer props strictly INSIDE a person box or crib ROI first (handheld!),
                # then by care-action priority and Stage-1 confidence.
                focus_boxes = list(pboxes) + ([crib_px] if crib_px is not None else [])
                prio = {'feeding_prop': 3, 'diaper_prop': 3, 'soothe_prop': 2, 'sleep_safety_prop': 1}
                best_cand = max(
                    verify_pool,
                    key=lambda x: (
                        1 if _center_in_any(x[0].box, focus_boxes) else 0,
                        prio.get(x[0].group, 0),
                        x[0].score,
                    ),
                )
                crop_box = _square_crop_box(
                    best_cand[0].box, fw, fh,
                    scale=self.recheck_crop_scale,
                    min_side=self.recheck_min_crop_px,
                )
                s2_mode = 'candidate_verify'
            # Priority 2: Pose-guided caregiver wrist zoom (rescues tiny 48px Pigeon bottles even when
            # Stage-1 missed completely!) or motion/cry upper-hand / crib zoom when Stage 1 saw 0 strong props.
            elif not strong_s1:
                wrist_roi = _pose_wrist_roi(person_tracks)
                if wrist_roi is not None:
                    crop_box = _square_crop_box(
                        wrist_roi, fw, fh,
                        scale=1.6,
                        min_side=min(self.recheck_min_crop_px, 220),
                    )
                    s2_mode = 'pose_wrist_zoom'
                elif is_burst:
                    if pboxes:
                        largest_p = max(pboxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
                        crop_box = _square_crop_box(
                            _upper_hand_roi(largest_p), fw, fh,
                            scale=1.25,
                            min_side=min(self.recheck_min_crop_px, 220),
                        )
                        s2_mode = 'motion_hand_zoom'
                    elif crib_px is not None:
                        crop_box = _square_crop_box(
                            crib_px, fw, fh,
                            scale=1.15,
                            min_side=self.recheck_min_crop_px,
                        )
                        s2_mode = 'motion_crib_zoom'

            if crop_box is not None:
                s2_thr = main_thr if s2_mode == 'candidate_verify' else max(main_thr, self.recheck_blind_min_score)
                s2_results = self._run_stage2_crop(t, frame_bgr, crop_box, s2_thr, pboxes, crib_px)

        # Fuse Stage-1 strong + Stage-2 verified detections (borderline Stage-1 dropped unless Stage-2 rescues!)
        s1_strong_groups = {d.group for d, _, _ in strong_s1}
        fused: List[Tuple[DosodDet, bool, bool, bool]] = []  # (det, near_p, in_crib, rechecked)
        s2_by_group: Dict[str, Tuple[DosodDet, bool, bool]] = {}
        for d, np_f, ic_f in s2_results:
            prev = s2_by_group.get(d.group)
            if prev is None or d.score > prev[0].score:
                s2_by_group[d.group] = (d, np_f, ic_f)

        used_s2_groups = set()
        for d, np_f, ic_f in strong_s1:
            s2_match = s2_by_group.get(d.group)
            if s2_match is not None and _box_near(d.box, s2_match[0].box, pad_frac=0.5):
                s2_det, s2_np, s2_ic = s2_match
                used_s2_groups.add(d.group)
                chosen = s2_det if s2_det.score >= d.score * 0.9 else d
                fused.append((chosen, np_f or s2_np, ic_f or s2_ic, True))
            else:
                fused.append((d, np_f, ic_f, False))

        # Add props rescued from borderline Stage-1 OR discovered in Stage-2 motion blind-spot zoom
        for grp, (s2_det, s2_np, s2_ic) in s2_by_group.items():
            if grp in used_s2_groups:
                continue
            if grp not in s1_strong_groups:
                self.stats['recheck_rescued'] += 1
            fused.append((s2_det, s2_np, s2_ic, True))

        overlay_props = []
        # Key per-frame winners by (group, canonical_label) so distinct props inside the same group
        # (e.g. baby bottle + bib, or diaper + wet wipes) NEVER combine into a false 2-hit confirmation!
        best_by_key: Dict[Tuple[str, str], Tuple[DosodDet, bool, bool, bool, bool, Optional[float]]] = {}
        for d, near_p, in_crib, is_rc in fused:
            handheld, wrist_dist = self._wrist_hoi(d.box, person_tracks, group=d.group)
            overlay_props.append({
                'label': d.label,
                'label_zh': d.label_zh,
                'group': d.group,
                'icon': d.icon,
                'score': d.score,
                'box': [round(float(v), 1) for v in d.box],
                'color': d.color,
                'rechecked': bool(is_rc),
                **({'handheld': True, 'wrist_dist': wrist_dist} if handheld else {}),
            })
            vkey = (d.group, _canonical_vote_label(d.label))
            prev = best_by_key.get(vkey)
            if prev is None or (is_rc and not prev[3] and d.score >= prev[0].score * 0.9) or d.score > prev[0].score:
                best_by_key[vkey] = (d, near_p, in_crib, is_rc, handheld, wrist_dist)

        if overlay_props:
            self.last_dets = overlay_props[:10]
            self._last_dets_t = t
        elif (t - self._last_dets_t) > self.overlay_hold_s:
            self.last_dets = []

        frame_diag = max(1.0, (float(fw) ** 2 + float(fh) ** 2) ** 0.5)
        max_jump_px = max(240.0, 0.45 * frame_diag)
        emitted: List[dict] = []
        for (grp, canon_lbl), (det, near_p, in_crib, is_rc, handheld, wrist_dist) in best_by_key.items():
            q = self._group_hits.setdefault((grp, canon_lbl), deque())
            q.append((t, det, near_p, in_crib, is_rc, handheld, wrist_dist))
            while q and (t - q[0][0]) > self.window_s:
                q.popleft()
            # Spatial continuity check: require >= min_hits within max_jump_px of the latest detection
            dcx = (float(det.box[0]) + float(det.box[2])) * 0.5
            dcy = (float(det.box[1]) + float(det.box[3])) * 0.5
            coherent = [
                item for item in q
                if (((float(item[1].box[0]) + float(item[1].box[2])) * 0.5 - dcx) ** 2
                    + ((float(item[1].box[1]) + float(item[1].box[3])) * 0.5 - dcy) ** 2) ** 0.5 <= max_jump_px
            ]
            if len(coherent) < self.min_hits:
                continue
            if (t - self._last_emitted.get(grp, -1e9)) < self.emit_cooldown_s:
                continue
            self._last_emitted[grp] = t
            self.stats['confirmed_events'] += 1
            peak_det = max((item[1] for item in coherent), key=lambda x: x.score)
            any_near_p = any(item[2] for item in coherent)
            any_in_crib = any(item[3] for item in coherent)
            any_rechecked = any(item[4] for item in coherent)
            any_handheld = any(item[5] for item in coherent)
            min_wdist = min((item[6] for item in coherent if item[6] is not None), default=None)
            loc_parts = []
            if any_handheld:
                loc_parts.append('手腕关键点确认手持')
            if any_near_p:
                loc_parts.append('位于照护者/人附近')
            if any_in_crib:
                loc_parts.append('位于婴儿床区域')
            loc_txt = '、'.join(loc_parts) if loc_parts else '画面检出'
            rc_tag = '、二轮高清复检确认' if any_rechecked else ''
            ev_prefix = 'DOSOD 本地' if self.engine_label == 'DOSOD' else '本地 AI '
            ev = {
                'ts': float(t),
                'group': grp,
                'label': peak_det.label,
                'label_zh': peak_det.label_zh,
                'icon': peak_det.icon,
                'score': round(float(peak_det.score), 3),
                'hits': len(coherent),
                'near_person': any_near_p,
                'in_crib': any_in_crib,
                'handheld': any_handheld,
                'wrist_dist': min_wdist,
                'rechecked': any_rechecked,
                'recheck_mode': s2_mode if any_rechecked else None,
                'suggested_action': peak_det.suggested_action,
                'box': [round(float(v), 1) for v in peak_det.box],
                'evidence': (
                    f'{ev_prefix}检出{peak_det.label_zh}({peak_det.label} {int(round(peak_det.score * 100))}%)，'
                    f'{loc_txt}（{int(round(self.window_s))} 秒内检出 {len(coherent)} 次{rc_tag}）'
                ),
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
