"""Consume memory-only BGR replay packet on X5. Emits results, never media files."""
import argparse
import json
from pathlib import Path
import sys
import time

from pts_replay import read_packet
from x5_bpu_probe import digest, verify_files
from cpu_baseline import compare_boxes


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--upstream-root', required=True, type=Path)
    p.add_argument('--source-manifest', required=True, type=Path)
    p.add_argument('--model', required=True, type=Path)
    p.add_argument('--model-sha256', required=True)
    args = p.parse_args()
    header, payload = read_packet(sys.stdin.buffer)
    manifest = json.loads(args.source_manifest.read_text())
    verify_files(args.upstream_root, manifest)
    if digest(args.model) != args.model_sha256:
        raise ValueError('Model hash mismatch')
    sys.path.insert(0, str(args.upstream_root.resolve()))
    sys.path.insert(0, str((args.upstream_root/'samples/vision/ultralytics_yolo26/runtime/python').resolve()))
    import cv2
    import numpy as np
    from yolo26_det import YOLO26Config, YOLO26Detect
    cv2.setNumThreads(2)
    images = np.frombuffer(payload, np.uint8).reshape(-1,header['height'],header['width'],3)
    model = YOLO26Detect(YOLO26Config(str(args.model)))
    model.predict(images[0])
    records, previous = [], None
    for metadata, image in zip(header['frames'], images):
        start = time.perf_counter()
        inputs = model.pre_process(image)
        forward_start = time.perf_counter()
        outputs = model.forward(inputs)
        forward_ms = (time.perf_counter()-forward_start)*1000
        boxes, scores, labels = model.post_process(outputs, header['width'], header['height'])
        pipeline_ms = (time.perf_counter()-start)*1000
        if not all(np.isfinite(x).all() for x in (boxes,scores)):
            raise ValueError('Nonfinite BPU output')
        detections = [{'label':str(int(label)), 'score':float(score), 'xyxy':box.tolist()}
                      for box, score, label in zip(boxes,scores,labels)]
        row = dict(metadata, forward_ms=forward_ms, pipeline_ms=pipeline_ms,
                   detections=detections, over_period=pipeline_ms>1000/header['fps'])
        if previous is not None:
            row['adjacent'] = compare_boxes(previous['detections'],detections)
            row['elapsed_pts_s'] = row['source_pts_s']-previous['source_pts_s']
            row['missing_sample_slots'] = row['slot']-previous['slot']-1
        records.append(row)
        previous = row
    report = {'schema_version':1,'backend':'x5_bpu_hbm_runtime', 'mode':'bounded_video_replay',
              'code_sha256': {name:digest(Path(__file__).parent/name) for name in
                              ('x5_video_probe.py','pts_replay.py','x5_bpu_probe.py','cpu_baseline.py')},
              'source_sha256':header['source_sha256'], 'payload_sha256':header['payload_sha256'],
              'model_sha256':args.model_sha256,'upstream_commit':manifest['commit'],
              'requested_fps':header['fps'],'requested_seconds':header['requested_seconds'],
              'expected_sample_slots':header['expected_sample_slots'],
              'missing_sample_slots_total':header['expected_sample_slots']-len(records),
              'sampled_source_pts_span_s':records[-1]['source_pts_s']-records[0]['source_pts_s'],
              'shape_hw':[header['height'],header['width']], 'event_quality_validated':False,
              'real_time_validated':False,'records':records}
    for key in ('forward_ms','pipeline_ms'):
        report[key] = dict(zip(('p50','p95'), np.percentile([r[key] for r in records],[50,95]).tolist()))
    print('BABYCARE_REPORT_JSON:'+json.dumps(report))


if __name__ == '__main__':
    main()
