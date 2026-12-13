"""Bounded YOLO26 BPU public-image probe; not an event detector or live service."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_files(root, manifest):
    for entry in manifest['files']:
        path = (root / entry['path']).resolve()
        if not path.is_relative_to(root.resolve()) or digest(path) != entry['sha256']:
            raise ValueError('Upstream source hash mismatch')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upstream-root', type=Path, required=True)
    parser.add_argument('--source-manifest', type=Path, required=True)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--model-sha256', required=True)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--image-sha256', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--repeat', type=int, default=20)
    parser.add_argument('--fps', type=int, choices=(3, 5), default=5)
    args = parser.parse_args()
    if not 1 <= args.repeat <= 100:
        raise ValueError('Repeat must be 1..100')
    if args.output.exists():
        raise ValueError('Output already exists; use a new run filename')
    manifest = json.loads(args.source_manifest.read_text())
    verify_files(args.upstream_root, manifest)
    if digest(args.model) != args.model_sha256 or digest(args.image) != args.image_sha256:
        raise ValueError('Model or image hash mismatch')
    sys.path.insert(0, str(args.upstream_root.resolve()))
    sys.path.insert(0, str((args.upstream_root / 'samples/vision/ultralytics_yolo26/runtime/python').resolve()))
    import cv2
    import numpy as np
    from yolo26_det import YOLO26Config, YOLO26Detect
    cv2.setNumThreads(2)
    image = cv2.imread(str(args.image))
    if image is None:
        raise ValueError('Image decode failed')
    model = YOLO26Detect(YOLO26Config(str(args.model)))
    model.predict(image)  # Warmup excluded from timing.
    h, w = image.shape[:2]
    records = []
    for _ in range(args.repeat):
        started = time.perf_counter()
        inputs = model.pre_process(image)
        forward_start = time.perf_counter()
        outputs = model.forward(inputs)
        forward_ms = (time.perf_counter() - forward_start) * 1000
        boxes, scores, classes = model.post_process(outputs, w, h)
        pipeline_ms = (time.perf_counter() - started) * 1000
        if not all(np.isfinite(x).all() for x in (boxes, scores)):
            raise ValueError('Nonfinite BPU results')
        records.append({'forward_ms': forward_ms, 'pipeline_ms': pipeline_ms,
                        'over_period': pipeline_ms > 1000 / args.fps,
                        'detections': [{'xyxy': box.tolist(), 'score': float(score),
                                        'class_id': int(label)}
                                       for box, score, label in zip(boxes, scores, classes)]})
        time.sleep(max(0, 1 / args.fps - (time.perf_counter() - started)))
    report = {'schema_version': 1, 'backend': 'x5_bpu_hbm_runtime',
              'upstream_commit': manifest['commit'], 'model_sha256': args.model_sha256,
              'image_sha256': args.image_sha256, 'input_format': 'NV12',
              'input_hw': [model.input_h, model.input_w], 'confidence': 0.25,
              'nms_iou': 0.7, 'resize': 'official_letterbox', 'requested_fps': args.fps,
              'experiment': 'repeated_single_image_not_video_accuracy',
              'event_quality_validated': False, 'records': records}
    for field in ('forward_ms', 'pipeline_ms'):
        report[field] = dict(zip(('p50', 'p95'), np.percentile([r[field] for r in records], [50, 95]).tolist()))
    args.output.write_text(json.dumps(report, indent=2))
    print(json.dumps({k: report[k] for k in ('backend', 'forward_ms', 'pipeline_ms', 'event_quality_validated')}))


if __name__ == '__main__':
    main()
