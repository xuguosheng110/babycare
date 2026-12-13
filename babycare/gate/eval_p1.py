"""Offline P1 evaluation: v1 gate vs P1 perception gate on recorded clips.

One decode + one YOLO26M + one pose inference per frame; both pipelines are
fed from the same frames. Read-only on sources; writes only to --out.

  groups:  --group name:clip1.mp4,clip2.mp4  (clips in a group are one
           continuous timeline, state starts EMPTY)
  --max-s  only the first N seconds of each clip (daytime recall runs)
  --snapshots LIST.txt  per-image pose verdict (for false-ASLEEP snapshots)
"""
import argparse
import json
import os
import subprocess
import time

import numpy as np

from .motion import small_gray, roi_mask, motion_score
from .perception import Perception, load_perception_config, kp_verdict, iou
from .run import gate_config, FPS
from .state import Gate, GateConfig, Obs, ACTIVE


def frames(path, max_s=None, w=1280, h=720):
    cmd = ['ffmpeg', '-nostdin', '-v', 'error']
    if max_s:
        cmd += ['-t', str(max_s)]
    cmd += ['-i', path, '-map', '0:v:0', '-an', '-vf', 'fps=%g,scale=%d:%d' % (FPS, w, h),
            '-pix_fmt', 'bgr24', '-f', 'rawvideo', 'pipe:1']
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n, i = w * h * 3, 0
    while True:
        buf = p.stdout.read(n)
        if len(buf) < n:
            break
        yield i / FPS, np.frombuffer(buf, np.uint8).reshape(h, w, 3)
        i += 1
    p.wait()


class V1:
    def __init__(self):
        self.prev = None

    def obs(self, t, frame, ok, boxes):
        sg = small_gray(frame)
        h, w = frame.shape[:2]
        m = motion_score(self.prev, sg, roi_mask(boxes, w, h)) if ok else 0.0
        self.prev = sg if ok else None
        return Obs(t, ok, len(boxes), m)


def active_seconds(acts, end_t, gate):
    tot, start = 0.0, None
    for a in acts:
        if a[0] == 'transition':
            if a[2] == ACTIVE:
                start = a[3]
            elif a[1] == ACTIVE and start is not None:
                tot += a[3] - start
                start = None
    if gate.state == ACTIVE and start is not None:
        tot += end_t - start
    return tot


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--perception-config', required=True)
    ap.add_argument('--settings', default=None)
    ap.add_argument('--group', action='append', default=[])
    ap.add_argument('--max-s', type=float, default=None)
    ap.add_argument('--snapshots', default=None)
    ap.add_argument('--noise', type=float, default=0.0,
                    help='add Gaussian sensor noise (sigma, grey levels): H.264 clips lose the live JPEG noise')
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    from .detect import load_bpu, VALIDATED_SETTINGS
    from .pose import load_pose
    detect, healthy = load_bpu(json.load(open(a.settings)) if a.settings else VALIDATED_SETTINGS)
    pcfg = load_perception_config(a.perception_config)
    pose = load_pose(pcfg['pose'])
    timing = {'det': [], 'pose': [], 'p1_cpu': []}
    results = []
    rng = np.random.default_rng(0)

    if a.snapshots:
        import cv2
        for line in open(a.snapshots):
            path = line.strip()
            if not path:
                continue
            f = cv2.imread(path)
            if f is None:
                continue
            if f.shape[:2] != (720, 1280):
                f = cv2.resize(f, (1280, 720))
            ok = healthy(f)
            boxes, _ = detect(f) if ok else ([], [])
            pb, _ps, pk = pose(f)
            ver = []
            for b in boxes:
                best = max(range(len(pb)), key=lambda k: iou(b, pb[k]), default=None)
                good = best is not None and iou(b, pb[best]) >= pcfg['pose']['match_iou'] and \
                    kp_verdict(pk[best], pcfg['pose']['kp_thres'])[0]
                ver.append(bool(good))
            results.append({'snapshot': path, 'healthy': bool(ok), 'det_persons': len(boxes),
                            'pose_verified': sum(ver)})
        json.dump(results, open(os.path.join(a.out, 'snapshots.json'), 'w'), indent=1)
        print(json.dumps({'snapshots': len(results),
                          'det_person': sum(1 for r in results if r['det_persons']),
                          'pose_verified': sum(1 for r in results if r['pose_verified'])}))
        return 0

    for spec in a.group:
        name, files = spec.split(':', 1)
        g1, g2 = Gate(cfg=GateConfig(stuck_enabled=False), id_prefix='v1'), Gate(cfg=gate_config(pcfg), id_prefix='p1')
        v1 = V1()
        cache = {}
        per = Perception(pcfg, lambda fr: cache['pose'])
        acts1, acts2, t_base, t = [], [], 0.0, 0.0
        raw_frames = trusted_frames = 0
        for path in files.split(','):
            last = 0.0
            for rel, fr in frames(path, a.max_s):
                t = t_base + rel
                if a.noise:
                    fr = np.clip(fr + rng.normal(0, a.noise, fr.shape).astype(np.float32), 0, 255).astype(np.uint8)
                ok = healthy(fr)
                t0 = time.monotonic()
                boxes = detect(fr)[0] if ok else []
                t1 = time.monotonic()
                cache['pose'] = pose(fr) if ok else (np.zeros((0, 4)), np.zeros(0), np.zeros((0, 17, 3)))
                t2 = time.monotonic()
                o2 = per.observe(t, fr, ok, boxes)
                t3 = time.monotonic()
                timing['det'].append((t1 - t0) * 1e3)
                timing['pose'].append((t2 - t1) * 1e3)
                timing['p1_cpu'].append((t3 - t2) * 1e3)
                acts1 += g1.update(v1.obs(t, fr, ok, boxes))
                acts2 += g2.update(o2)
                raw_frames += bool(boxes)
                trusted_frames += bool(o2.persons)
                last = rel
            t_base += last + 1 / FPS
        r = {'group': name, 'files': len(files.split(',')), 'media_s': round(t_base, 1),
             'v1_active_s': round(active_seconds(acts1, t, g1), 1),
             'p1_active_s': round(active_seconds(acts2, t, g2), 1),
             'v1_events': sum(1 for x in acts1 if x[0] == 'event_start'),
             'p1_events': sum(1 for x in acts2 if x[0] == 'event_start'),
             'raw_person_frames': raw_frames, 'trusted_person_frames': trusted_frames,
             'p1_stuck': g2.stuck_events, 'p1_bg_tracks': per.stats['background_tracks'],
             'dark_frames': per.stats['dark_frames']}
        results.append(r)
        print(json.dumps(r), flush=True)
    summ = {k: {'p50': round(float(np.percentile(v, 50)), 1), 'p95': round(float(np.percentile(v, 95)), 1)}
            for k, v in timing.items() if v}
    json.dump({'groups': results, 'timing_ms': summ}, open(os.path.join(a.out, 'eval.json'), 'w'), indent=1)
    print(json.dumps({'timing_ms': summ}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
