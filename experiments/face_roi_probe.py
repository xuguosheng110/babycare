"""Bounded CPU comparison of full main-stream frames and fixed tile controls.

No baby identity, visibility ground truth, or visual cry decisions are inferred.
No image or mesh is exported; private timestamps/hashes remain on the data disk.
"""
import argparse
from contextlib import ExitStack
import io
import json
import math
from pathlib import Path
import sys

from cpu_baseline import sha
from pts_replay import make_packet, read_packet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from babycare.config import Config
    from babycare.storage import check_storage, write_json
    c = Config.load(config['capture_config']); check_storage(c)
    root = Path(c.storage_root).resolve()
    for key in ('source', 'assets_dir', 'output_dir'):
        if not Path(config[key]).resolve().is_relative_to(root):
            raise ValueError('Evidence and source must remain on the data disk')
    assets = Path(config['assets_dir']); out = Path(config['output_dir'])
    manifest = json.loads(Path(__file__).with_name('face-assets.json').read_text())
    for item in manifest:
        if sha(assets/item['file']) != item['sha256']: raise ValueError('Pinned asset changed')
    out.mkdir(parents=True, exist_ok=False, mode=0o700)
    import cv2
    import numpy as np
    import mediapipe as mp
    from mediapipe.tasks import python
    from mediapipe.tasks.python import vision
    cv2.setNumThreads(2)

    def options(mode):
        return vision.FaceLandmarkerOptions(
            base_options=python.BaseOptions(model_asset_path=str(assets/'face_landmarker.task'),
                delegate=python.BaseOptions.Delegate.CPU), running_mode=mode,
            num_faces=1, output_face_blendshapes=True,
            min_face_detection_confidence=.5, min_face_presence_confidence=.5,
            min_tracking_confidence=.5)

    def validate(result):
        if len(result.face_landmarks) != len(result.face_blendshapes):
            raise ValueError('Face features inconsistent')
        for points, coefs in zip(result.face_landmarks, result.face_blendshapes):
            if len(points) != 478 or len(coefs) != 52: raise ValueError('Unexpected feature shape')
            if not all(math.isfinite(v) for p in points for v in (p.x,p.y,p.z)):
                raise ValueError('Nonfinite landmarks')
            if not all(math.isfinite(c.score) and 0<=c.score<=1 for c in coefs):
                raise ValueError('Nonfinite coefficients')
        return len(result.face_landmarks)

    with vision.FaceLandmarker.create_from_options(options(vision.RunningMode.IMAGE)) as model:
        control = validate(model.detect(mp.Image.create_from_file(str(assets/'business-person.png'))))
        if control != 1: raise ValueError('Public positive control failed')
    variants = ('full_native','full_640x360','tile_tl','tile_tr','tile_bl','tile_br')
    report = {'backend':'mediapipe_cpu','mediapipe':mp.__version__,'public_control_faces':control,
              'seconds':2,'variants':list(variants),'model_sha256':manifest[0]['sha256'],
              'scene_ground_truth_available':False,'baby_identity_validated':False,
              'visual_cry_validated':False,'live_throughput_validated':False,
              'accelerator_validated':False,'production_enabled':False,'runs':[]}
    for fps in (3,5):
        header, payload = read_packet(io.BytesIO(make_packet(config['source'],fps,2)))
        w,h = header['width'],header['height']
        if w != 3840 or h != 2160: raise ValueError('This protocol expects existing 4K 16:9 main stream')
        frames = np.frombuffer(payload,np.uint8).reshape(-1,h,w,3)
        counts = {v:0 for v in variants}; records=[]
        with ExitStack() as stack:
            models={v:stack.enter_context(vision.FaceLandmarker.create_from_options(options(vision.RunningMode.VIDEO))) for v in variants}
            for meta,frame in zip(header['frames'],frames):
                crops = dict(full_native=frame,full_640x360=cv2.resize(frame,(640,360),interpolation=cv2.INTER_AREA),
                             tile_tl=frame[:h//2,:w//2],tile_tr=frame[:h//2,w//2:],
                             tile_bl=frame[h//2:,:w//2],tile_br=frame[h//2:,w//2:])
                row=dict(meta,faces={})
                for variant in variants:
                    image=mp.Image(image_format=mp.ImageFormat.SRGB,data=np.ascontiguousarray(crops[variant][:,:,::-1]))
                    n=validate(models[variant].detect_for_video(image,round(meta['relative_pts_s']*1000)))
                    row['faces'][variant]=n;counts[variant]+=bool(n)
                records.append(row)
        check_storage(c)
        write_json(out/f'private-{fps}fps.json',{'source_sha256':header['source_sha256'],
            'payload_sha256':header['payload_sha256'],'records':records})
        report['runs'].append({'fps':fps,'source_size':[w,h],'frames':len(records),
                              'expected_slots':header['expected_sample_slots'],'frames_with_face':counts})
        del frames,payload
    report['code_sha256']={p.name:sha(p) for p in (Path(__file__),Path(__file__).with_name('pts_replay.py'))}
    check_storage(c);write_json(out/'summary.json',report)
    print(json.dumps(report))


if __name__=='__main__':
    main()
