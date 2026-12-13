"""CPU detection-head controls against recorded BPU outputs; not INT8 acceptance.

Loads only pinned pure functions from upstream via AST, without importing its
BPU runtime or running export/install code. No SDK stub or CPU backend fallback.
"""
import argparse
import ast
import io
import json
import logging
import os
from pathlib import Path
import sys
import time
from types import MethodType, SimpleNamespace

os.environ.setdefault('YOLO_AUTOINSTALL', 'false')
os.environ.setdefault('YOLO_OFFLINE', 'true')
from aligned_preprocess import prepare
from cpu_baseline import compare_boxes
from pts_replay import make_packet, read_packet
from x5_bpu_probe import digest, verify_files


def load_function(path, name, namespace, class_name=None):
    """Extract a function only after the caller has verified the source hash."""
    tree = ast.parse(path.read_text())
    nodes = tree.body
    if class_name:
        nodes = next(n for n in nodes if isinstance(n, ast.ClassDef) and n.name == class_name).body
    node = next(n for n in nodes if isinstance(n, ast.FunctionDef) and n.name == name)
    module = ast.Module(body=[node], type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), str(path), 'exec'), namespace)
    return namespace[name]


def raw_maps(prediction, input_size=640):
    """Convert Ultralytics raw anchor arrays to exporter's six NHWC tensors."""
    boxes, scores = prediction['boxes'], prediction['scores']
    if tuple(boxes.shape) != (1, 4, 8400) or tuple(scores.shape) != (1, 80, 8400):
        raise ValueError('Expected YOLO26 640px, reg_max=1, 80-class raw maps')
    result, start = [], 0
    for stride in (8, 16, 32):
        side = input_size // stride
        stop = start + side * side
        for values in (scores, boxes):
            result.append(values[:, :, start:stop].reshape(1, -1, side, side)
                          .permute(0, 2, 3, 1).detach().numpy())
        start = stop
    return result


def measure(reference, candidate, np):
    comparisons = [compare_boxes(a['detections'], b['detections']) for a, b in zip(reference, candidate)]
    if len(reference) != len(candidate):
        raise ValueError('Frame counts differ')
    matches = [m for row in comparisons for m in row['matches']]
    return {
        'matched': len(matches),
        'unmatched_reference': sum(x['unmatched_previous'] for x in comparisons),
        'unmatched_candidate': sum(x['unmatched_current'] for x in comparisons),
        'mean_iou': float(np.mean([x['iou'] for x in matches])) if matches else None,
        'mean_absolute_score_delta': float(np.mean([abs(x['score_delta']) for x in matches])) if matches else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--upstream-root', type=Path, required=True)
    args = parser.parse_args()
    c = json.loads(args.config.read_text())
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from babycare.config import Config
    from babycare.storage import check_storage, write_json
    storage = Config.load(c['capture_config'])
    check_storage(storage)
    root = Path(storage.storage_root).resolve()
    output = Path(c['output_dir'])
    for key in ('source', 'output_dir', 'bpu_reports', 'models_dir', 'preprocess_reports'):
        if not Path(c[key]).resolve().is_relative_to(root):
            raise ValueError('All private inputs and outputs must stay on bound data disk')
    source_manifest = json.loads((Path(__file__).parent / 'accelerator-assets.json').read_text())['upstream']
    conversion = json.loads((Path(__file__).parent / 'conversion-source.json').read_text())
    verify_files(args.upstream_root, source_manifest)
    verify_files(args.upstream_root, conversion)
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    os.environ['YOLO_CONFIG_DIR'] = str(output / 'ultralytics-settings')
    import cv2
    import numpy as np
    import torch
    import ultralytics
    from ultralytics import YOLO, settings
    from ultralytics.nn.modules import Detect
    settings.update({'sync': False})
    torch.set_num_threads(4)
    cv2.setNumThreads(2)
    pure_namespace = dict(np=np)
    post_path = args.upstream_root / 'utils/py_utils/postprocess.py'
    functions = ('sigmoid', 'filter_classification', 'decode_ltrb_boxes', 'NMS', 'scale_coords_back')
    post_utils = SimpleNamespace(**{name: load_function(post_path, name, pure_namespace) for name in functions})
    namespace = dict(np=np, time=time, logger=logging.getLogger('cpu-head-control'),
                     Dict=dict, Tuple=tuple, Optional=__import__('typing').Optional, post_utils=post_utils)
    runtime = args.upstream_root / 'samples/vision/ultralytics_yolo26/runtime/python/yolo26_det.py'
    decode = load_function(runtime, 'post_process', namespace, 'YOLO26Detect')
    exporter = args.upstream_root / 'samples/vision/ultralytics_yolo26/conversion/onnx_export/export_yolo26_detect_bpu.py'
    export_forward = load_function(exporter, 'bpu_detect_forward', {})
    header, payload = read_packet(io.BytesIO(make_packet(c['source'], 3, 5)))
    images = np.frombuffer(payload, np.uint8).reshape(-1, header['height'], header['width'], 3)
    grids = {s: np.stack(np.indices((640 // s, 640 // s))[::-1], axis=-1)
             .reshape(-1, 2).astype(np.float32) + .5 for s in (8, 16, 32)}
    context = SimpleNamespace(cfg=SimpleNamespace(score_thres=.25, nms_thres=.7,
                             strides=[8, 16, 32], classes_num=80, resize_type=1),
                             model_name='cpu', input_w=640, input_h=640, grids=grids,
                             output_names=[str(i) for i in range(6)])

    def tensor(image):
        prepared, _ = prepare(image, padding=127, roundtrip=True)
        return torch.from_numpy(np.ascontiguousarray(prepared[:, :, ::-1].transpose(2, 0, 1))).float()[None] / 255

    assets = {a['file']: a for a in json.loads((Path(__file__).parent / 'assets.json').read_text())}
    public_image = Path(c['models_dir']) / 'bus.jpg'
    if digest(public_image) != assets['bus.jpg']['sha256']:
        raise ValueError('Public control image hash mismatch')
    summaries = []
    for variant in ('s', 'm'):
        path = Path(c['models_dir']) / f'yolo26{variant}.pt'
        if digest(path) != assets[path.name]['sha256']:
            raise ValueError('CPU model hash mismatch')
        bpu_path = Path(c['bpu_reports']) / f'yolo26{variant}-3fps.json'
        previous_path = Path(c['preprocess_reports']) / f'yolo26{variant}.json'
        bpu, previous = json.loads(bpu_path.read_text()), json.loads(previous_path.read_text())
        for report in (bpu, previous):
            if report['payload_sha256'] != header['payload_sha256']:
                raise ValueError('Prior input packet differs')
        if previous['cpu_model_sha256'] != digest(path):
            raise ValueError('Prior CPU weight differs')
        if bpu['model_sha256'] != previous['bpu_model_sha256']:
            raise ValueError('Prior BPU weight differs')
        model = YOLO(str(path), task='detect').model.cpu().float().eval()
        head = model.model[-1]
        if not isinstance(head, Detect) or head.reg_max != 1:
            raise ValueError('Unsupported detection head')
        # Same public tensor, same weights, compare native raw one-to-one to
        # actual upstream export forward, patched on this instance only.
        with torch.inference_mode():
            public_tensor = tensor(cv2.imread(str(public_image)))
            native = model(public_tensor)[1]
            expected = raw_maps(native['one2one'])
            original_forward = head.forward
            try:
                head.forward = MethodType(export_forward, head)
                exported = model(public_tensor)
            finally:
                head.forward = original_forward
            differences = [float(np.max(np.abs(a - b.detach().numpy()))) for a, b in zip(expected, exported)]
            if len(exported) != 6 or not all(x <= 1e-6 for x in differences):
                raise ValueError('Raw layout differs from official exporter')
            controls = {'one2many': [], 'one2one': []}
            for metadata, frame in zip(header['frames'], images):
                predictions = model(tensor(frame))[1]
                for branch in controls:
                    outputs = {'cpu': dict(zip(context.output_names, raw_maps(predictions[branch])))}
                    boxes, scores, classes = decode(context, outputs, header['width'], header['height'])
                    detections = [{'label': str(int(label)), 'score': float(score), 'xyxy': box.tolist()}
                                  for box, score, label in zip(boxes, scores, classes)]
                    controls[branch].append(dict(metadata, detections=detections))
        summary = {
            'model': f'yolo26{variant}', 'frames': len(images), 'cpu_default_end2end': bool(head.end2end),
            'official_export_raw_max_abs_differences': differences,
            'person_frames': {k: sum(any(d['label'] == '0' for d in r['detections']) for r in v)
                              for k, v in controls.items()},
            'old_cpu_to_official_decode_many': measure(previous['controls']['pad127_nv12_roundtrip'], controls['one2many'], np),
            'many_to_one': measure(controls['one2many'], controls['one2one'], np),
            'many_to_bpu': measure(controls['one2many'], bpu['records'], np),
            'one_to_bpu': measure(controls['one2one'], bpu['records'], np),
            'quantization_quality_validated': False, 'bpu_forward_executed_this_run': False,
        }
        report = dict(summary=summary, controls=controls, source_sha256=header['source_sha256'],
                      payload_sha256=header['payload_sha256'], cpu_model_sha256=digest(path),
                      bpu_model_sha256=bpu['model_sha256'], prior_bpu_report_sha256=digest(bpu_path),
                      prior_cpu_report_sha256=digest(previous_path), upstream=source_manifest,
                      conversion=conversion, torch=torch.__version__, ultralytics=ultralytics.__version__,
                      code_sha256={p: digest(Path(__file__).parent / p) for p in
                                   ('compare_detection_heads.py', 'aligned_preprocess.py', 'pts_replay.py', 'cpu_baseline.py')})
        check_storage(storage)
        write_json(output / f'yolo26{variant}.json', report)
        summaries.append(summary)
        print(json.dumps(summary), flush=True)
    check_storage(storage)
    write_json(output / 'summary.json', summaries)


if __name__ == '__main__':
    main()
