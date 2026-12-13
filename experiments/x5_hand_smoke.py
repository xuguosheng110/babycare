"""X5 installed TROS hand-ROI model: synthetic BPU invocation, not MediaPipe parity."""
import argparse
import hashlib
import json
from pathlib import Path
import time

MODEL_SHA256 = '768873724ca96a1b1d1cdca4c44edb0582bc36e7e5d201ea15721bdcec8d8a9c'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError('Refuse to overwrite previous evidence')
    model_path = Path('/opt/tros/humble/lib/hand_lmk_detection/config/handLMKs.hbm')
    if hashlib.sha256(model_path.read_bytes()).hexdigest() != MODEL_SHA256:
        raise ValueError('Installed model differs from inspected artifact')
    import numpy as np
    from hobot_dnn import pyeasy_dnn as dnn
    model = dnn.load(str(model_path))[0]
    prop = model.inputs[0].properties
    if list(prop.shape) != [1,3,128,128] or str(prop.tensor_type) != 'NV12_SEPARATE':
        raise ValueError('Unexpected input contract')
    # Flat contiguous NV12 buffer: gray luma and neutral UV, no photograph.
    data = np.full(128*128*3//2,128,np.uint8)
    result = {'backend':'x5_bpu_pyeasy_dnn','model_sha256':MODEL_SHA256,
              'input_kind':'synthetic_gray_nv12','input_sha256':hashlib.sha256(data.tobytes()).hexdigest(),
              'input_shape_metadata':list(prop.shape),'input_tensor_type':str(prop.tensor_type),
              'model_equivalent_to_mediapipe':False,'semantic_quality_validated':False,
              'production_enabled':False,'runs':[],
              'code_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    try:
        for _ in range(3):
            start=time.monotonic()
            outputs=model.forward(data)
            elapsed=time.monotonic()-start
            buffers=[np.array(t.buffer,copy=True) for t in outputs]
            result['runs'].append({'elapsed_s':round(elapsed,6),
                'outputs':[{'shape':list(a.shape),'dtype':str(a.dtype),'finite':bool(np.isfinite(a).all()),
                            'sha256':hashlib.sha256(a.tobytes()).hexdigest()} for a in buffers]})
        result['invocation_passed']=all(o['finite'] for r in result['runs'] for o in r['outputs'])
    except Exception as exc:
        result.update(invocation_passed=False,error=f'{type(exc).__name__}: {exc}')
    args.output.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
