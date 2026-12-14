"""Standalone CLI benchmark & inspection tool for DOSOD on RDK X5 BPU (zero ROS2).

Example on RDK X5:
  python3 -m babycare.plugins.dosod --image /mnt/babycare-data/babycare/gate-clips/camera-ref.jpg --all-classes --runs 5
"""
import argparse
import json
import sys

from . import DEFAULTS, DosodBpuDetector


def main(argv=None):
    p = argparse.ArgumentParser(description='Benchmark D-Robotics DOSOD BPU model without ROS2')
    p.add_argument('--model', default=DEFAULTS['model_path'])
    p.add_argument('--vocab', default='')
    p.add_argument('--image', required=True, help='Path to BGR test image (.jpg/.png)')
    p.add_argument('--score', type=float, default=0.22)
    p.add_argument('--all-classes', action='store_true', help='Print all open-vocabulary detections (not just nursery props)')
    p.add_argument('--runs', type=int, default=3)
    a = p.parse_args(argv)

    import cv2
    img = cv2.imread(a.image)
    if img is None:
        print(f'ERROR: cannot read image {a.image}', file=sys.stderr)
        return 2

    det = DosodBpuDetector(
        a.model, vocab_path=a.vocab or None, score_threshold=a.score,
        nursery_only=not a.all_classes,
    )
    times = []
    out = []
    for _ in range(max(1, a.runs)):
        out = det.detect(img)
        times.append(det.last_infer_ms)
    res = {
        'model': a.model,
        'num_classes': det.num_classes,
        'input_wh': [det.model_w, det.model_h],
        'image_wh': [int(img.shape[1]), int(img.shape[0])],
        'infer_ms': times,
        'median_ms': round(sorted(times)[len(times) // 2], 2),
        'detections': [
            {
                'label': d.label, 'label_zh': d.label_zh, 'group': d.group,
                'score': d.score, 'box': list(d.box), 'suggested_action': d.suggested_action,
            }
            for d in out
        ],
    }
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
