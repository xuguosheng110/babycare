"""CPU diagnostic controls; official NV12 byte identity is not INT8 equivalence."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

os.environ.setdefault('YOLO_AUTOINSTALL','false')
os.environ.setdefault('YOLO_OFFLINE','true')
from pts_replay import make_packet,read_packet
from x5_bpu_probe import verify_files,digest
from aligned_preprocess import prepare,restore_box
from cpu_baseline import compare_boxes


def remote_hashes(args):
    header,payload=read_packet(sys.stdin.buffer)
    manifest=json.loads(args.source_manifest.read_text())
    verify_files(args.upstream_root,manifest)
    sys.path.insert(0,str(args.upstream_root.resolve()))
    import numpy as np
    from utils.py_utils.preprocess import resized_image,bgr_to_nv12_planes
    images=np.frombuffer(payload,np.uint8).reshape(-1,header['height'],header['width'],3)
    hashes=[]
    for image in images:
        y,uv=bgr_to_nv12_planes(resized_image(image,640,640,1))
        data=np.concatenate([y.reshape(-1),uv.reshape(-1)]).astype(np.uint8)
        hashes.append(hashlib.sha256(data.tobytes()).hexdigest())
    print('BABYCARE_NV12_JSON:'+json.dumps({'payload_sha256':header['payload_sha256'],'hashes':hashes}))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hash-only',action='store_true')
    parser.add_argument('--upstream-root',type=Path)
    parser.add_argument('--source-manifest',type=Path)
    parser.add_argument('--config',type=Path)
    args=parser.parse_args()
    if args.hash_only:
        remote_hashes(args);return
    c=json.loads(args.config.read_text())
    if c['host'].startswith('-') or any(ch.isspace() for ch in c['host']):
        raise ValueError('Expected an SSH host or alias')
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from babycare.config import Config
    from babycare.storage import check_storage,write_json
    storage=Config.load(c['capture_config']);check_storage(storage)
    root=Path(storage.storage_root).resolve();output=Path(c['output_dir'])
    for path in (Path(c['source']),output,Path(c['bpu_reports']),Path(c['models_dir'])):
        if not path.resolve().is_relative_to(root):raise ValueError('Private data must stay on data disk')
    if output.exists():raise ValueError('Use new output directory')
    output.mkdir(parents=True,mode=0o700)
    packet=make_packet(c['source'],3,5);header,payload=read_packet(io.BytesIO(packet))
    remote=Path(c['remote_root'])
    command=['timeout','60','python3',str(remote/'compare_preprocessing.py'),'--hash-only',
        '--upstream-root',str(remote/'rdk-model-zoo'),'--source-manifest',str(remote/'upstream-source.json')]
    result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8',c['host'],shlex.join(command)],
                          input=packet,capture_output=True,timeout=70)
    lines=[line for line in result.stdout.decode().splitlines() if line.startswith('BABYCARE_NV12_JSON:')]
    if result.returncode or len(lines)!=1:raise RuntimeError('Official remote preprocessing failed')
    remote_result=json.loads(lines[0].split(':',1)[1])
    if remote_result['payload_sha256']!=header['payload_sha256']:raise ValueError('Input mismatch')
    import cv2
    import numpy as np
    import torch
    os.environ['YOLO_CONFIG_DIR']=str(output/'ultralytics-settings')
    from ultralytics import YOLO,settings
    settings.update({'sync':False});torch.set_num_threads(4);cv2.setNumThreads(2)
    images=np.frombuffer(payload,np.uint8).reshape(-1,header['height'],header['width'],3)
    hashes=[hashlib.sha256(prepare(image)[1].tobytes()).hexdigest() for image in images]
    if hashes!=remote_result['hashes']:raise ValueError('Local/official NV12 bytes differ')
    assets={x['file']:x for x in json.loads((Path(__file__).parent/'assets.json').read_text())}
    all_results=[]
    for variant in ('s','m'):
        path=Path(c['models_dir'])/f'yolo26{variant}.pt'
        if digest(path)!=assets[path.name]['sha256']:raise ValueError('CPU model hash mismatch')
        model=YOLO(str(path),task='detect')
        bpu=json.loads((Path(c['bpu_reports'])/f'yolo26{variant}-3fps.json').read_text())
        if bpu['payload_sha256']!=header['payload_sha256']:raise ValueError('BPU sample differs')
        controls={}
        for name,pad,roundtrip in [('pad114',114,False),('pad127',127,False),('pad127_nv12_roundtrip',127,True)]:
            records=[]
            for metadata,image in zip(header['frames'],images):
                prepared,_=prepare(image,padding=pad,roundtrip=roundtrip)
                tensor=torch.from_numpy(np.ascontiguousarray(prepared[:,:,::-1].transpose(2,0,1))).float()[None]/255
                prediction=model.predict(tensor,device='cpu',imgsz=640,conf=0.25,iou=0.7,verbose=False,save=False)[0]
                detections=[{'label':str(int(b.cls.item())),'score':float(b.conf.item()),
                    'xyxy':restore_box(b.xyxy[0].tolist(),header['width'],header['height'])} for b in prediction.boxes]
                records.append(dict(metadata,detections=detections))
            controls[name]=records
        def measure(a,b):
            comparisons=[compare_boxes(x['detections'],y['detections']) for x,y in zip(a,b)]
            matches=[m for row in comparisons for m in row['matches']]
            return {'matched':len(matches),'unmatched_reference':sum(x['unmatched_previous'] for x in comparisons),
                'unmatched_candidate':sum(x['unmatched_current'] for x in comparisons),
                'mean_iou':float(np.mean([m['iou'] for m in matches])) if matches else None,
                'mean_absolute_score_delta':float(np.mean([abs(m['score_delta']) for m in matches])) if matches else None}
        summary={'model':'yolo26'+variant,'frames':len(images),'nv12_exact_matches':len(hashes),
            'cpu_person_frames':{k:sum(any(d['label']=='0' for d in r['detections']) for r in v) for k,v in controls.items()},
            'pad114_to_pad127':measure(controls['pad114'],controls['pad127']),
            'pad127_to_nv12_roundtrip':measure(controls['pad127'],controls['pad127_nv12_roundtrip']),
            'cpu_roundtrip_to_bpu':measure(controls['pad127_nv12_roundtrip'],bpu['records']),
            'cpu_end2end':bool(getattr(model.model.model[-1],'end2end',False)),
            'quantization_quality_validated':False}
        report={'summary':summary,'source_sha256':header['source_sha256'],'payload_sha256':header['payload_sha256'],
            'cpu_model_sha256':digest(path),'bpu_model_sha256':bpu['model_sha256'],'nv12_sha256':hashes,
            'code_sha256':{n:digest(Path(__file__).parent/n) for n in ('compare_preprocessing.py','aligned_preprocess.py','pts_replay.py')},
            'controls':controls}
        check_storage(storage);write_json(output/f'yolo26{variant}.json',report)
        all_results.append(summary);print(json.dumps(summary),flush=True)
    check_storage(storage);write_json(output/'summary.json',all_results)


if __name__=='__main__':main()
