"""Continuous PIXY capture soak: gaps, usable windows, optional YAMNet timing.

python3 -m babycare.audio.soak --minutes 30 --out /path/report.json [--cry-model m.tflite]
"""
import argparse
import json
import os
import sys
import threading
import time

from .continuity import GapTracker, summarize, GAP_TOLERANCE_S
from .ring import PcmRing


def _pct(values, q):
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, int(q * (len(s) - 1) + 0.5))], 3)


def run(args):
    from .alsa import AlsaCapture
    cap = AlsaCapture(args.device, rate=args.rate, period_frames=args.period,
                      buffer_frames=args.buffer)
    tracker = GapTracker(args.rate, tolerance_s=args.tolerance)
    ring = PcmRing(args.rate * args.ring_seconds)
    lock = threading.Lock()
    stop = threading.Event()
    errors = []
    gap_log = []
    t_start = time.monotonic()

    def capture():
        try:
            while not stop.is_set():
                data, avail, ts, xrun = cap.read()
                frames = len(data) // 2
                with lock:
                    commits = tracker.offer(frames, avail, ts, xrun, payload=data)
                    for missing, _, payload in commits:
                        ring.write(payload, missing)
                        if missing and len(gap_log) < 1000:
                            gap_log.append({'t_s': round(time.monotonic() - t_start, 3),
                                            'missing_ms': round(missing * 1000 / args.rate, 3),
                                            'reason': tracker.gaps[-1][2] if tracker.gaps else None})
        except Exception as e:  # report, do not hide
            errors.append(repr(e))
            stop.set()

    th = threading.Thread(target=capture, name='pcm-capture', daemon=True)
    cpu0 = os.times()
    th.start()
    cry = None
    lat, cry_scores, refused, top_counts = [], [], 0, {}
    if args.cry_model:
        from .cry import YamnetCry
        cry = YamnetCry(args.cry_model, threads=args.threads, input_rate=args.rate)
    deadline = t_start + args.minutes * 60
    next_t = time.monotonic() + args.cry_interval
    while not stop.is_set() and time.monotonic() < deadline:
        time.sleep(max(0.0, min(next_t, deadline) - time.monotonic()))
        next_t += args.cry_interval
        if cry is None:
            continue
        with lock:
            win = ring.window(cry.input_samples)
        if win is None:
            refused += 1
            continue
        r = cry.score(win.tobytes())
        lat.append(r['total_ms'])
        cry_scores.append(r['cry_score'])
        top_counts[r['top_label']] = top_counts.get(r['top_label'], 0) + 1
    stop.set()
    th.join(timeout=2)
    cpu1 = os.times()
    wall = time.monotonic() - t_start
    cap.close()
    cpu_s = (cpu1.user - cpu0.user) + (cpu1.system - cpu0.system)
    with lock:
        for missing, _, payload in tracker.flush():
            ring.write(payload, missing)
        cont = summarize(tracker.gaps, tracker.virtual, args.rate, window_s=10.0)
        report = {
            'device': args.device, 'rate': args.rate, 'period_frames': cap.period,
            'buffer_frames': cap.buffer_frames, 'tolerance_ms': args.tolerance * 1000,
            'wall_s': round(wall, 3), 'samples_delivered': tracker.frames,
            'continuity': cont, 'max_jitter_ms': round(tracker.max_jitter * 1000, 3),
            'transient_spikes': tracker.transients,
            'xruns': cap.xruns, 'fallback_tstamps': cap.fallback_tstamps,
            'gaps': gap_log, 'errors': errors,
            'cpu_percent_one_core': round(100 * cpu_s / wall, 2) if wall else None,
        }
    if cry is not None:
        report['cry'] = {'model': os.path.basename(args.cry_model), 'threads': args.threads,
                         'inferences': len(lat), 'refused_windows': refused,
                         'latency_ms_p50': _pct(lat, 0.5), 'latency_ms_p95': _pct(lat, 0.95),
                         'latency_ms_max': round(max(lat), 3) if lat else None,
                         'cry_score_max': round(max(cry_scores), 4) if cry_scores else None,
                         'top_labels': dict(sorted(top_counts.items(), key=lambda kv: -kv[1])[:8])}
    return report


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--device', default='hw:CARD=PIXY,DEV=0')
    p.add_argument('--rate', type=int, default=48000)
    p.add_argument('--period', type=int, default=960)
    p.add_argument('--buffer', type=int, default=24000)
    p.add_argument('--tolerance', type=float, default=GAP_TOLERANCE_S)
    p.add_argument('--ring-seconds', type=int, default=60)
    p.add_argument('--minutes', type=float, default=1.0)
    p.add_argument('--cry-model')
    p.add_argument('--cry-interval', type=float, default=1.0)
    p.add_argument('--threads', type=int, default=2)
    p.add_argument('--out')
    args = p.parse_args(argv)
    report = run(args)
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if args.out:
        with open(args.out, 'w') as f:
            f.write(text)
    print(text if not args.out else json.dumps({k: report[k] for k in ('continuity', 'xruns', 'errors')}))
    return 0 if not report['errors'] else 2


if __name__ == '__main__':
    sys.exit(main())
