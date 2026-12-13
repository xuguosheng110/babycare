"""Pinned public Hand Task CPU controls and subnet inventory; no household input."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import time
import zipfile

from babycare.config import Config
from babycare.storage import check_storage, write_json
from experiments.cpu_baseline import sha
from experiments.hand_quality import inspect_hands


def task_controls(assets):
    import mediapipe as mp
    import numpy as np
    from mediapipe.tasks import python
    from mediapipe.tasks.python import vision
    model_path = str(assets / 'hand_landmarker.task')
    image = mp.Image.create_from_file(str(assets / 'woman_hands.jpg'))
    blank_data = np.zeros_like(image.numpy_view())
    blank = mp.Image(image_format=mp.ImageFormat.SRGB, data=blank_data)
    mirrored = mp.Image(image_format=mp.ImageFormat.SRGB,
                        data=np.ascontiguousarray(image.numpy_view()[:, ::-1]))

    def options(mode):
        return vision.HandLandmarkerOptions(
            base_options=python.BaseOptions(model_asset_path=model_path,
                                            delegate=python.BaseOptions.Delegate.CPU),
            running_mode=mode, num_hands=2, min_hand_detection_confidence=.5,
            min_hand_presence_confidence=.5, min_tracking_confidence=.5)

    def observe(result):
        return inspect_hands(
            [[[p.x,p.y,p.z] for p in hand] for hand in result.hand_landmarks],
            [[[p.x,p.y,p.z] for p in hand] for hand in result.hand_world_landmarks],
            [[(c.category_name,c.score) for c in hand] for hand in result.handedness])

    controls = []
    with vision.HandLandmarker.create_from_options(options(vision.RunningMode.IMAGE)) as detector:
        for name, sample in [('public_original', image), ('public_mirrored', mirrored), ('blank', blank)]:
            started = time.monotonic()
            result = observe(detector.detect(sample))
            controls.append(dict(control=name, elapsed_s=round(time.monotonic()-started,6), **result))
    temporal = []
    for fps in (3, 5):
        with vision.HandLandmarker.create_from_options(options(vision.RunningMode.VIDEO)) as detector:
            # Repeated PUBLIC stills exercise API timestamp/tracking, not movement quality.
            records = [dict(timestamp_ms=round(i*1000/fps), **observe(
                detector.detect_for_video(image, round(i*1000/fps)))) for i in range(fps)]
            temporal.append({'nominal_fps': fps, 'input_kind': 'repeated_public_still', 'records': records})
    return {'mediapipe': mp.__version__, 'numpy': np.__version__, 'controls': controls,
            'blank_tensor_sha256': hashlib.sha256(blank_data.tobytes()).hexdigest(),
            'blank_shape': list(blank_data.shape), 'temporal_api_controls': temporal,
            'control_expectations_passed': controls[0]['geometry_usable_count'] > 0 and controls[2]['hand_count'] == 0,
            'actual_movement_validated': False, 'infant_quality_validated': False,
            'live_throughput_validated': False}


def subnet_controls(assets):
    import numpy as np
    from importlib.metadata import version
    from tflite_runtime.interpreter import Interpreter, OpResolverType
    results = []
    with zipfile.ZipFile(assets / 'hand_landmarker.task') as bundle:
        for name in bundle.namelist():
            if not name.endswith('.tflite'):
                continue
            data = bundle.read(name)
            result = {'file': name, 'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}
            try:
                interpreter = Interpreter(model_content=data, num_threads=2,
                    experimental_op_resolver_type=OpResolverType.BUILTIN_WITHOUT_DEFAULT_DELEGATES)
                result['operators'] = dict(Counter(op['op_name'] for op in interpreter._get_ops_details()))
                interpreter.allocate_tensors()
                def spec(t):
                    return {'name': t['name'], 'shape': t['shape'].tolist(),
                            'dtype': np.dtype(t['dtype']).name, 'quantization': list(t['quantization'])}
                result['inputs'] = [spec(t) for t in interpreter.get_input_details()]
                result['outputs'] = [spec(t) for t in interpreter.get_output_details()]
                for t in interpreter.get_input_details():
                    interpreter.set_tensor(t['index'], np.zeros(t['shape'], dtype=t['dtype']))
                interpreter.invoke()
                result['outputs_finite'] = [bool(np.isfinite(interpreter.get_tensor(t['index'])).all())
                                             for t in interpreter.get_output_details()]
                result['synthetic_cpu_invoke_passed'] = all(result['outputs_finite'])
            except Exception as exc:
                result.update(synthetic_cpu_invoke_passed=False, error=f'{type(exc).__name__}: {exc}')
            results.append(result)
    if len(results) != 2:
        raise ValueError('Unexpected hand bundle subnet count')
    return {'submodels': results, 'numpy': np.__version__, 'tflite_runtime': version('tflite-runtime'),
            'input_kind': 'synthetic_zero_tensors', 'task_graph_parity_validated': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture-config', required=True)
    parser.add_argument('--assets', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--mode', choices=('task','subnets'), required=True)
    args = parser.parse_args()
    c = Config.load(args.capture_config)
    if not c.storage_uuid:
        raise ValueError('Bound data disk required')
    check_storage(c)
    root = Path(c.storage_root).resolve()
    if not all(p.resolve().is_relative_to(root) for p in (args.assets,args.output)) or args.output.exists():
        raise ValueError('New evidence and public assets must stay on bound disk')
    manifest = json.loads(Path(__file__).with_name('hand-assets.json').read_text())
    for item in manifest:
        if Path(item['file']).name != item['file'] or sha(args.assets/item['file']) != item['sha256']:
            raise ValueError('Public asset hash mismatch')
    result = task_controls(args.assets) if args.mode == 'task' else subnet_controls(args.assets)
    result.update(mode=args.mode, assets=manifest, backend='cpu', accelerator_validated=False,
                  production_enabled=False, household_media_read=False,
                  code_sha256={name:sha(Path(__file__).with_name(name)) for name in ('hand_probe.py','hand_quality.py')})
    check_storage(c)
    args.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(args.output,result)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
