"""Public-image runtime and synthetic quality-gate checks; no family media."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from babycare.config import Config
from babycare.storage import check_storage,write_json
from experiments.visual_quality import face_observation
from experiments.cry_fusion import AudioEvidence,CryFusion


def digest(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture-config',required=True)
    parser.add_argument('--assets',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    a=parser.parse_args();c=Config.load(a.capture_config);check_storage(c)
    root=Path(c.storage_root).resolve()
    if not all(p.resolve().is_relative_to(root) for p in (a.assets,a.output)) or a.output.exists():
        raise ValueError('Use data disk assets and a fresh output')
    manifest=json.loads(Path(__file__).with_name('face-assets.json').read_text())
    for item in manifest:
        if digest(a.assets/item['file'])!=item['sha256']:raise ValueError('Pinned asset changed')
    import mediapipe as mp
    from mediapipe.tasks import python
    from mediapipe.tasks.python import vision
    options=vision.FaceLandmarkerOptions(base_options=python.BaseOptions(
        model_asset_path=str(a.assets/'face_landmarker.task'),delegate=python.BaseOptions.Delegate.CPU),
        num_faces=1,output_face_blendshapes=True)
    with vision.FaceLandmarker.create_from_options(options) as model:
        result=model.detect(mp.Image.create_from_file(str(a.assets/'business-person.png')))
    faces=[[[p.x,p.y,p.z] for p in face] for face in result.face_landmarks]
    coefficients=[{v.category_name:v.score for v in face} for face in result.face_blendshapes]
    model_hash=manifest[0]['sha256']
    valid,e=face_observation('public',1.,faces,coefficients,model_hash)
    if not valid['geometry_usable'] or e.pattern_supported or e.subject_verified:
        raise ValueError('Public geometry contract failed')
    missing,m=face_observation('missing',1.,[],[],model_hash)
    degenerate,d=face_observation('degenerate',1.,[[[0.,0.,0.]]*478],coefficients,model_hash)
    if missing['geometry_usable'] or degenerate['geometry_usable']:raise ValueError('Invalid geometry admitted')
    decisions={}
    for name,score in [('strong',.7),('weak',.25)]:
        f=CryFusion()
        for i,t in enumerate((.975,1.455)):
            _,visual=face_observation(str(i),t,faces,coefficients,model_hash)
            decision=f.observe(AudioEvidence(str(i),t,score),visual)
        decisions[name]=decision['decision']
    if decisions!={'strong':'audio_cry_candidate','weak':'no_candidate'}:
        raise ValueError('Visual geometry incorrectly changed fusion semantics')
    report={'mediapipe':mp.__version__,'model_sha256':model_hash,'public_image_sha256':manifest[1]['sha256'],
        'public_geometry_status':valid['status'],'missing_status':missing['status'],
        'degenerate_status':degenerate['status'],'synthetic_audio_decisions':decisions,
        'synthetic_zero_geometry_sha256':hashlib.sha256(json.dumps([[[0.,0.,0.]]*478]).encode()).hexdigest(),
        'visual_cry_validated':False,'accelerator_validated':False,'production_enabled':False,
        'code_sha256':{str(p):digest(p) for p in [Path('experiments/visual_quality.py'),
            Path('experiments/cry_fusion.py'),Path('experiments/validate_visual_gate.py')]}}
    check_storage(c);a.output.parent.mkdir(parents=True,exist_ok=True);write_json(a.output,report)
    print(json.dumps(report))


if __name__=='__main__':main()
