"""Inventory and synthetic CPU smoke-check the three pinned Face Task networks.

No camera data is read. This is not a conversion or a visual quality evaluation.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import zipfile


def sha(data):
    return hashlib.sha256(data).hexdigest()


def inspect_bundle(bundle_path):
    import numpy as np
    from importlib.metadata import version
    from tflite_runtime.interpreter import Interpreter, OpResolverType
    data = bundle_path.read_bytes()
    manifest = json.loads(Path(__file__).with_name('face-assets.json').read_text())
    expected = next(a['sha256'] for a in manifest if a['file'] == 'face_landmarker.task')
    if sha(data) != expected:
        raise ValueError('Face bundle differs from pinned experiment')
    results = []
    with zipfile.ZipFile(bundle_path) as bundle:
        for name in bundle.namelist():
            if not name.endswith('.tflite'):
                continue
            model = bundle.read(name)
            result = {'file': name, 'sha256': sha(model), 'bytes': len(model),
                      'synthetic_cpu_invoke_passed': False, 'accelerator_validated': False}
            try:
                interpreter = Interpreter(model_content=model, num_threads=2,
                    experimental_op_resolver_type=OpResolverType.BUILTIN_WITHOUT_DEFAULT_DELEGATES)
                # Private runtime method used only for version-pinned diagnostics.
                result['operators'] = dict(Counter(op['op_name'] for op in interpreter._get_ops_details()))
                interpreter.allocate_tensors()
                def spec(t):
                    return {'name': t['name'], 'shape': t['shape'].tolist(),
                            'dtype': np.dtype(t['dtype']).name,
                            'quantization': list(t['quantization'])}
                result['inputs'] = [spec(t) for t in interpreter.get_input_details()]
                result['outputs'] = [spec(t) for t in interpreter.get_output_details()]
                for t in interpreter.get_input_details():
                    interpreter.set_tensor(t['index'], np.zeros(t['shape'], dtype=t['dtype']))
                interpreter.invoke()
                result['outputs_finite'] = [bool(np.isfinite(interpreter.get_tensor(t['index'])).all())
                                             for t in interpreter.get_output_details()]
                result['synthetic_cpu_invoke_passed'] = all(result['outputs_finite'])
                if name == 'face_blendshapes.tflite':
                    t = interpreter.get_input_details()[0]
                    # Deliberately non-anatomical control: separated points, not a real face.
                    grid = np.linspace(0, 1, int(np.prod(t['shape'])), dtype=t['dtype']).reshape(t['shape'])
                    interpreter.set_tensor(t['index'], grid)
                    interpreter.invoke()
                    result['nondegenerate_synthetic_control'] = {
                        'kind': 'linspace_0_1_points_not_anatomical',
                        'outputs_finite': [bool(np.isfinite(interpreter.get_tensor(o['index'])).all())
                                           for o in interpreter.get_output_details()]}
            except Exception as exc:
                # This exception can only reference public model/runtime diagnostics.
                result['error'] = f'{type(exc).__name__}: {exc}'
            results.append(result)
    if len(results) != 3:
        raise ValueError('Unexpected Task network count')
    return {'bundle_sha256': expected, 'tflite_runtime': version('tflite-runtime'),
            'numpy': np.__version__, 'input_kind': 'synthetic_all_zero_tensors',
            'submodels': results, 'task_graph_parity_validated': False,
            'semantic_quality_validated': False, 'accelerator_validated': False,
            'code_sha256': sha(Path(__file__).read_bytes())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture-config', required=True)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from babycare.config import Config
    from babycare.storage import check_storage, write_json
    c = Config.load(args.capture_config)
    check_storage(c)
    root = Path(c.storage_root).resolve()
    if not all(p.resolve().is_relative_to(root) for p in (args.bundle, args.output)):
        raise ValueError('Assets and evidence must remain on the data disk')
    if args.output.exists():
        raise ValueError('Refusing to overwrite prior evidence')
    report = inspect_bundle(args.bundle)
    check_storage(c)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, report)
    print(json.dumps(report))


if __name__ == '__main__':
    main()
