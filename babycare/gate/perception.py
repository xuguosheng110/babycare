"""P1 de-false-positive perception: detector boxes -> trusted persons.

Layers (all camera-agnostic, every threshold in perception.json):
  * Tracker      — IoU tracks; a box whose position/shape stays put
                   (IoU>static_iou) for static_after_s while pose shows few
                   keypoints becomes BACKGROUND (chair, hanging vest). Background
                   boxes are remembered so a re-detected chair is background at once.
  * Pose check   — yolov8s-pose; a track is promoted to a person only after
                   head (nose/eyes/ears) AND shoulder keypoints are seen in
                   >= min_ok_ratio of pose checks in window_s. Promotion is
                   sticky while the box stays put (a baby rolling over keeps
                   being a person); a large box change re-opens verification.
  * Low light    — when mean luma < dark_luma or background noise floor
                   >= noisy_floor: spatial blur + temporal EMA
                   before frame diff, higher per-pixel diff threshold; the
                   motion score is reduced by noise_k x background noise floor.
  * Stuck info   — max displacement of trusted persons over stuck window
                   (fed to Gate's ACTIVE->STILL fallback).
Never a single-frame decision: promotion/background use time windows.
"""
import copy
import json
import logging
import os
from collections import deque

import numpy as np

from .motion import small_gray, roi_mask
from .state import Obs

log = logging.getLogger('babycare.perception')

HEAD_KP = (0, 1, 2, 3, 4)       # COCO: nose, eyes, ears
SHOULDER_KP = (5, 6)
WRIST_KP = (9, 10)              # COCO: left wrist, right wrist (handheld prop HOI)

DEFAULTS = {
    'enabled': True,
    'frame_url': 'http://127.0.0.1:1984/api/frame.jpeg?src=pixy',
    'frame_rtsp': 'rtsp://127.0.0.1:8554/ipc_sub',
    'tracker': {
        'match_iou': 0.25, 'max_miss_s': 6.0, 'coast_s': 4.5,
        'static_iou': 0.9, 'reverify_iou': 0.55, 'static_after_s': 300.0, 'static_max_kp': 5,
        'bg_memory_s': 21600.0, 'bg_unlock_motion': 0.25,
    },
    'pose': {
        'enabled': True,
        'model_path': '/opt/babycare/models/pose/yolov8s_pose_bayese_640x640_nv12.bin',
        'zoo_root': '/opt/babycare/models/pose/rdk_model_zoo',
        'expected_model_sha256': '797ec7cd8cc378770bb9443f15ee0954a6e5739a99ff49c4eaa9fbd3b8af776f',
        'expected_source_sha256': 'ceabb0d926fcaf315350d095e3850d6606979a1da8630b6b0eb9b1bc36be1776',
        'score_thres': 0.25, 'kp_thres': 0.45, 'dark_kp_thres': 0.25, 'min_torso_kp': 4, 'match_iou': 0.25,
        'interval_s': 0.0, 'window_s': 10.0, 'min_checks': 2, 'min_ok_ratio': 0.5,
        'fail_open': True,
    },
    'lowlight': {
        'enabled': True, 'dark_luma': 70.0, 'blur': True, 'temporal_alpha': 0.5,
        'noisy_floor': 0.005, 'diff_threshold': 18, 'dark_diff_threshold': 28,
        'noise_window_s': 60.0, 'noise_k': 3.0,
    },
    'gate': {
        'stuck_enabled': True, 'stuck_active_s': 1200.0, 'stuck_disp_frac': 0.1,
        'snapshot_empty_s': 60.0, 'snapshot_still_s': 60.0,
    },
}
DEFAULT_PATHS = (os.environ.get('BABYCARE_PERCEPTION_CONFIG'), '/etc/babycare/perception.json')


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = _merge(out[k], v) if isinstance(out.get(k), dict) and isinstance(v, dict) else copy.deepcopy(v)
    return out


def load_perception_config(path=None):
    """Missing file -> defaults with enabled=False (old gate behaviour, safe rollback)."""
    for p in ([path] if path else [p for p in DEFAULT_PATHS if p]):
        try:
            return _merge(DEFAULTS, json.loads(open(p).read()))
        except (OSError, json.JSONDecodeError, TypeError):
            continue
    return _merge(DEFAULTS, {'enabled': False})


def iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / u if u > 0 else 0.0


def _center(b):
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def _diag(b):
    return max(1.0, ((b[2] - b[0]) ** 2 + (b[3] - b[1]) ** 2) ** 0.5)


def kp_verdict(kpts, thr, min_torso_kp=None):
    """(human_ok, n_keypoints) for one Kx3 keypoint array.

    Accepts standard head+shoulder OR (when ``min_torso_kp`` is set, e.g. 4)
    a back-turned/seated human with shoulder + >= min_torso_kp total body
    keypoints (shoulders + elbows/hips/wrists), while still rejecting chairs.
    """
    s = np.asarray(kpts)[:, 2]
    head = bool((s[list(HEAD_KP)] >= thr).any())
    sh = bool((s[list(SHOULDER_KP)] >= thr).any())
    nkp = int((s >= thr).sum())
    if head and sh:
        return True, nkp
    if min_torso_kp is not None and sh and nkp >= int(min_torso_kp):
        return True, nkp
    return False, nkp


class Track:
    _seq = 0

    def __init__(self, box, t):
        Track._seq += 1
        self.id = Track._seq
        self.box = self.anchor = tuple(box)
        self.first_t = self.anchor_t = self.last_t = t
        self.vx = 0.0                # EMA velocity (px/s) for SORT/ByteTrack-style prediction
        self.vy = 0.0
        self.pose = deque()          # (t, ok, nkp) since the current anchor
        self.hist = deque()          # (t, cx, cy, diag)
        self.last_wrists = ()        # tuple of (x, y, conf) for valid COCO wrists #9/#10
        self.last_kpts_t = None
        self.background = False
        self.confirmed = False

    def predict(self, t):
        """Predict bounding box at time ``t`` using damped velocity (clamped to <= 1.5s)."""
        dt = max(0.0, min(1.5, t - self.last_t))
        if dt <= 0.0 or (self.vx == 0.0 and self.vy == 0.0):
            return self.box
        dx, dy = self.vx * dt, self.vy * dt
        x1, y1, x2, y2 = self.box
        return (x1 + dx, y1 + dy, x2 + dx, y2 + dy)


class Perception:
    def __init__(self, cfg, pose_fn=None):
        self.cfg = cfg
        self.tc, self.pc, self.lc = cfg['tracker'], cfg['pose'], cfg['lowlight']
        self.stuck_window = float(cfg['gate']['stuck_active_s'])
        self.pose_fn = pose_fn if self.pc.get('enabled', True) else None
        self.tracks = []
        self.bg_memory = []          # (box, t_expire)
        self.prev = None
        self.ema = None
        self.noise = deque()         # (t, background motion fraction)
        self.last_pose_t = None
        self.pose_ms = deque(maxlen=200)
        self.stats = {'frames': 0, 'det_boxes': 0, 'trusted_frames': 0, 'background_tracks': 0,
                      'pose_rejected': 0, 'dark_frames': 0}

    # ---- tracker (ByteTrack/SORT-style confirmed-first 2-stage + velocity prediction) --
    def _match(self, boxes, t):
        mi = float(self.tc['match_iou'])
        low_mi = max(0.15, mi - 0.10)
        used_t, used_b, out = set(), set(), {}

        # Stage 1: match confirmed human tracks first so momentary background boxes never steal their ID
        conf_idx = [i for i, tr in enumerate(self.tracks) if tr.confirmed and not tr.background]
        if conf_idx and boxes:
            pairs1 = sorted(
                ((max(iou(self.tracks[i].box, b), iou(self.tracks[i].predict(t), b)), i, j)
                 for i in conf_idx for j, b in enumerate(boxes)),
                reverse=True,
            )
            for v, i, j in pairs1:
                if v < mi or i in used_t or j in used_b:
                    continue
                used_t.add(i), used_b.add(j)
                out[j] = self.tracks[i]

        # Stage 2: match remaining tracks (and recover fast-moving confirmed tracks via predicted IoU)
        rem_t = [i for i in range(len(self.tracks)) if i not in used_t]
        rem_b = [j for j in range(len(boxes)) if j not in used_b]
        if rem_t and rem_b:
            pairs2 = sorted(
                ((max(iou(self.tracks[i].box, boxes[j]), iou(self.tracks[i].predict(t), boxes[j])), i, j)
                 for i in rem_t for j in rem_b),
                reverse=True,
            )
            for v, i, j in pairs2:
                thr = low_mi if (self.tracks[i].confirmed and not self.tracks[i].background) else mi
                if v < thr or i in used_t or j in used_b:
                    continue
                used_t.add(i), used_b.add(j)
                out[j] = self.tracks[i]

        for j, b in enumerate(boxes):
            if j not in out:
                tr = Track(b, t)
                if any(iou(b, mb) >= self.tc['static_iou'] for mb, _ in self.bg_memory):
                    tr.background = True
                self.tracks.append(tr)
                out[j] = tr
        return out

    def _update_track(self, tr, box, t, motion_in_box):
        tc = self.tc
        old_cx, old_cy = _center(tr.box)
        dt = t - tr.last_t
        tr.box, tr.last_t = tuple(box), t
        cx, cy = _center(box)
        if 0.05 <= dt <= 2.5:
            tr.vx = 0.5 * tr.vx + 0.5 * ((cx - old_cx) / dt)
            tr.vy = 0.5 * tr.vy + 0.5 * ((cy - old_cy) / dt)
        else:
            tr.vx = tr.vy = 0.0
        tr.hist.append((t, cx, cy, _diag(box)))
        while tr.hist and tr.hist[0][0] < t - self.stuck_window:
            tr.hist.popleft()
        # Confirmed humans tolerate normal posture shifts (reverify_iou=0.55) without losing
        # track confirmation; unconfirmed objects still use strict static_iou=0.90 for bg lock.
        anchor_iou = iou(box, tr.anchor)
        reverify_thr = float(tc.get('reverify_iou', 0.55)) if tr.confirmed else float(tc['static_iou'])
        if anchor_iou < reverify_thr:
            # large position/shape jump: new anchor, re-verify, leave background
            tr.anchor, tr.anchor_t = tuple(box), t
            tr.pose.clear()
            tr.confirmed = False
            if tr.background:
                tr.background = False
                self._forget_bg(box)
        elif tr.confirmed and anchor_iou < float(tc['static_iou']):
            # Confirmed person shifted posture slightly -> smoothly follow anchor while staying confirmed
            tr.anchor, tr.anchor_t = tuple(box), t
        elif tr.background and motion_in_box >= tc['bg_unlock_motion']:
            tr.background = False
            tr.anchor_t = t
            self._forget_bg(box)

    def _forget_bg(self, box):
        self.bg_memory = [(b, e) for b, e in self.bg_memory if iou(b, box) < self.tc['static_iou']]

    def _pose_step(self, frame, t, matched, dark=False):
        pc = self.pc
        if self.pose_fn is None or not matched:
            return
        if self.last_pose_t is not None and t - self.last_pose_t < pc['interval_s']:
            return
        self.last_pose_t = t
        import time
        t0 = time.monotonic()
        try:
            pboxes, _ps, pk = self.pose_fn(frame)
        except Exception:
            log.exception('pose inference failed')
            return
        self.pose_ms.append((time.monotonic() - t0) * 1000)
        pboxes = np.asarray(pboxes).reshape(-1, 4)
        eff_kp_thr = min(float(pc['kp_thres']), float(pc.get('dark_kp_thres', 0.25))) if dark else float(pc['kp_thres'])
        for tr in set(matched.values()):
            best, bi = 0.0, -1
            for k, pb in enumerate(pboxes):
                v = iou(tr.box, pb)
                if v > best:
                    best, bi = v, k
            if best >= pc['match_iou']:
                ok, n = kp_verdict(pk[bi], eff_kp_thr, min_torso_kp=pc.get('min_torso_kp'))
                kp_arr = np.asarray(pk[bi], dtype=np.float32)
                w_thr = min(0.25, eff_kp_thr)
                wrists = []
                for wi in WRIST_KP:
                    if wi < len(kp_arr) and float(kp_arr[wi, 2]) >= w_thr:
                        wrists.append((
                            round(float(kp_arr[wi, 0]), 1),
                            round(float(kp_arr[wi, 1]), 1),
                            round(float(kp_arr[wi, 2]), 2),
                        ))
                tr.last_wrists = tuple(wrists)
                tr.last_kpts_t = t
            else:
                ok, n = False, 0
            tr.pose.append((t, ok, n))

    def _verify(self, tr, t):
        pc, tc = self.pc, self.tc
        while tr.pose and tr.pose[0][0] < t - max(pc['window_s'], tc['static_after_s']):
            tr.pose.popleft()
        recent = [p for p in tr.pose if p[0] >= t - pc['window_s']]
        if self.pose_fn is None:
            pose_ok = bool(pc.get('fail_open', True))
        else:
            pose_ok = len(recent) >= pc['min_checks'] and \
                sum(1 for p in recent if p[1]) / len(recent) >= pc['min_ok_ratio']
        if pose_ok and not tr.confirmed:
            tr.confirmed = True
        # static background: unchanged box for static_after_s, few keypoints, never confirmed
        if not tr.background and not tr.confirmed and t - tr.anchor_t >= tc['static_after_s']:
            maxkp = max((p[2] for p in tr.pose), default=0)
            if self.pose_fn is None or maxkp < tc['static_max_kp']:
                tr.background = True
                self.bg_memory.append((tr.anchor, t + tc['bg_memory_s']))
                self.stats['background_tracks'] += 1
                log.info('track %d -> background box=%s', tr.id, [round(v) for v in tr.anchor])
        return tr.confirmed and not tr.background

    # ---- motion --------------------------------------------------------
    def _diff(self, frame, t, all_boxes):
        """Denoised frame diff -> (changed grid or None, noise floor, luma, dark)."""
        lc = self.lc
        g = small_gray(frame).astype(np.float32)
        luma = float(g.mean())
        # Low light by luma OR by measured noise: auto-exposure gain can keep a
        # dark room's mean luma high (PIXY at night ~76-103) while noise explodes.
        floor = float(np.median([n for _, n in self.noise])) if self.noise else 0.0
        dark = bool(lc['enabled']) and (luma < lc['dark_luma'] or floor >= lc['noisy_floor'])
        if dark:
            self.stats['dark_frames'] += 1
            if lc.get('blur', True):
                p = np.pad(g, 1, mode='edge')
                g = sum(p[dy:dy + g.shape[0], dx:dx + g.shape[1]] for dy in range(3) for dx in range(3)) / 9.0
            a = float(lc['temporal_alpha'])
            self.ema = g if self.ema is None or self.ema.shape != g.shape else a * g + (1 - a) * self.ema
            g = self.ema
        else:
            self.ema = None
        thr = lc['dark_diff_threshold'] if dark else lc['diff_threshold']
        prev, self.prev = self.prev, g
        if prev is None or prev.shape != g.shape:
            return None, 0.0, luma, dark
        changed = np.abs(g - prev) > thr
        h, w = frame.shape[:2]
        any_mask = roi_mask(all_boxes, w, h)
        outside = ~any_mask if any_mask is not None else None
        bg = float(changed[outside].mean()) if outside is not None and outside.any() else float(changed.mean())
        if lc['enabled']:
            self.noise.append((t, bg))
            while self.noise and self.noise[0][0] < t - lc['noise_window_s']:
                self.noise.popleft()
        noise = float(np.median([n for _, n in self.noise])) if (lc['enabled'] and self.noise) else 0.0
        return changed, noise, luma, dark

    @staticmethod
    def _region(changed, boxes, w, h, pad=0.15):
        if changed is None:
            return 0.0
        m = roi_mask(boxes, w, h, pad=pad)
        if m is None or not m.any():
            return float(changed.mean())
        return float(changed[m].mean())

    # ---- main ----------------------------------------------------------
    def observe(self, t, frame, healthy, boxes):
        """boxes: detector person boxes (x1y1x2y2 pixels) for this frame."""
        self.stats['frames'] += 1
        h, w = frame.shape[:2]
        if not healthy:
            self.prev = self.ema = None
            return Obs(t, False, frame_wh=(w, h))
        boxes = [tuple(float(v) for v in b[:4]) for b in boxes]
        self.stats['det_boxes'] += len(boxes)
        self.bg_memory = [(b, e) for b, e in self.bg_memory if e > t]
        changed, noise, luma, dark = self._diff(frame, t, boxes)
        matched = self._match(boxes, t)
        for j, tr in matched.items():
            mb = self._region(changed, [boxes[j]], w, h, pad=0.0) if changed is not None else 0.0
            self._update_track(tr, boxes[j], t, mb)
        self._pose_step(frame, t, matched, dark=dark)
        max_miss = float(self.tc['max_miss_s'])
        coast_s = float(self.tc.get('coast_s', 0.0))
        self.tracks = [tr for tr in self.tracks if t - tr.last_t <= max_miss]
        trusted = []
        for tr in self.tracks:
            if tr.last_t == t:
                if self._verify(tr, t):
                    trusted.append(tr)
            elif coast_s > 0.0 and tr.confirmed and not tr.background and (t - tr.last_t) <= coast_s:
                # Coast confirmed person across momentary back-turn / occlusion / single-frame miss
                trusted.append(tr)
        if trusted:
            self.stats['trusted_frames'] += 1
        if len(trusted) < len(boxes):
            self.stats['pose_rejected'] += len(boxes) - len(trusted)
        tb = tuple(tr.box if tr.last_t == t else tr.predict(t) for tr in trusted)
        tmeta = tuple({
            'id': tr.id,
            'box': [round(float(v), 1) for v in (tr.box if tr.last_t == t else tr.predict(t))],
            'coasting': tr.last_t != t,
            **({'wrists': [list(w) for w in tr.last_wrists]}
               if tr.last_wrists and tr.last_kpts_t is not None and (t - tr.last_kpts_t) <= 2.5 else {}),
        } for tr in trusted)
        raw = self._region(changed, tb, w, h)
        eff = max(0.0, raw - self.lc['noise_k'] * noise) if self.lc['enabled'] else raw
        disp = 0.0
        for tr in trusted:
            if tr.hist:
                x0, y0 = tr.hist[0][1], tr.hist[0][2]
                disp = max(disp, max(((x - x0) ** 2 + (y - y0) ** 2) ** 0.5 / dg for _, x, y, dg in tr.hist))
        return Obs(t, True, len(trusted), eff, tb, (w, h),
                   max_disp=disp, luma=luma, noise=noise, raw_persons=len(boxes), tracks=tmeta)
