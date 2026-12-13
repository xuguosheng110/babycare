"""Local CPU face-feature feasibility, never a visual cry classifier.

Public image/blank controls and PTS-sampled private video at 3/5fps. Saves no
images, face meshes or identity embeddings; private coefficients stay on disk.
"""
import argparse
import io
import json
import math
from pathlib import Path
import sys
import zipfile
import hashlib

from pts_replay import make_packet, read_packet
from cpu_baseline import sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    args = parser.parse_args()
    c = json.loads(args.config.read_text())
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from babycare.config import Config
    from babycare.storage import check_storage, write_json
    storage = Config.load(c['capture_config'])
    check_storage(storage)
    root = Path(storage.storage_root).resolve()
    for key in ('assets_dir', 'source', 'output_dir'):
        if not Path(c[key]).resolve().is_relative_to(root):
            raise ValueError('Assets and evidence must stay on bound data disk')
    assets_dir, out = Path(c['assets_dir']), Path(c['output_dir'])
    manifest = json.loads(Path(__file__).with_name('face-assets.json').read_text())
    for asset in manifest:
        if Path(asset['file']).name != asset['file'] or sha(assets_dir / asset['file']) != asset['sha256']:
            raise ValueError('Public asset hash mismatch')
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    import cv2
    import numpy as np
    import mediapipe as mp
    from mediapipe.tasks import python
    from mediapipe.tasks.python import vision
    cv2.setNumThreads(2)

    def options(mode):
        return vision.FaceLandmarkerOptions(
            base_options=python.BaseOptions(model_asset_path=str(assets_dir / 'face_landmarker.task'),
                                            delegate=python.BaseOptions.Delegate.CPU),
            running_mode=mode, num_faces=1, output_face_blendshapes=True,
            min_face_detection_confidence=.5, min_face_presence_confidence=.5,
            min_tracking_confidence=.5)

    def extract(result):
        faces = []
        if len(result.face_landmarks) != len(result.face_blendshapes):
            raise ValueError('Face geometry/coefficients mismatch')
        for points, coefficients in zip(result.face_landmarks, result.face_blendshapes):
            if len(points) != 478 or len(coefficients) != 52:
                raise ValueError('Unexpected feature dimensions')
            if not all(math.isfinite(v) for p in points for v in (p.x, p.y, p.z)):
                raise ValueError('Nonfinite landmarks')
            scores = {v.category_name: float(v.score) for v in coefficients}
            if not all(math.isfinite(v) and 0 <= v <= 1 for v in scores.values()):
                raise ValueError('Invalid expression coefficients')
            faces.append({'landmark_count': len(points), 'coefficient_count': len(coefficients),
                          'features': {key: scores[key] for key in ('jawOpen', 'eyeBlinkLeft', 'eyeBlinkRight')},
                          'subject_verified': False, 'cry_pattern': 'unvalidated'})
        return faces

    public = mp.Image.create_from_file(str(assets_dir / 'business-person.png'))
    blank = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.zeros((360, 640, 3), np.uint8))
    with vision.FaceLandmarker.create_from_options(options(vision.RunningMode.IMAGE)) as model:
        public_result = extract(model.detect(public))
        blank_result = extract(model.detect(blank))
    if len(public_result) != 1 or blank_result:
        raise ValueError('Public positive/blank controls failed')
    summaries = []
    for fps in (3, 5):
        header, payload = read_packet(io.BytesIO(make_packet(c['source'], fps, 5)))
        frames = np.frombuffer(payload, np.uint8).reshape(-1, header['height'], header['width'], 3)
        records = []
        with vision.FaceLandmarker.create_from_options(options(vision.RunningMode.VIDEO)) as model:
            for metadata, frame in zip(header['frames'], frames):
                rgb = np.ascontiguousarray(frame[:, :, ::-1])
                image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                timestamp_ms = round(metadata['relative_pts_s'] * 1000)
                faces = extract(model.detect_for_video(image, timestamp_ms))
                records.append(dict(metadata, timestamp_ms=timestamp_ms, faces=faces))
        summary = {'fps': fps, 'frames': len(records), 'frames_with_face': sum(bool(r['faces']) for r in records),
                   'baby_identity_validated': False, 'visual_cry_validated': False,
                   'live_throughput_validated': False, 'accelerator_validated': False}
        check_storage(storage)
        write_json(out / f'private-{fps}fps.json', dict(summary=summary, records=records,
                   source_sha256=header['source_sha256'], payload_sha256=header['payload_sha256']))
        summaries.append(summary)
    with zipfile.ZipFile(assets_dir / 'face_landmarker.task') as bundle:
        members = [{'file': name, 'sha256': hashlib.sha256(bundle.read(name)).hexdigest()}
                   for name in bundle.namelist()]
    report = dict(backend='mediapipe_cpu', mediapipe=mp.__version__, numpy=np.__version__,
                  public_control_faces=1, blank_control_faces=0, landmark_count_per_face=478,
                  coefficient_count_per_face=52, assets=manifest, bundle_members=members,
                  video=summaries, production_enabled=False,
                  code_sha256={name: sha(Path(__file__).with_name(name)) for name in
                               ('face_probe.py', 'pts_replay.py')})
    check_storage(storage)
    write_json(out / 'summary.json', report)
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
