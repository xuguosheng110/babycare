"""Replay a local data-disk clip on an explicitly configured SSH X5; no remote files."""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from babycare.config import Config
from babycare.storage import check_storage, write_json
from pts_replay import make_packet


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--capture-config',required=True)
    p.add_argument('--source',required=True,type=Path)
    p.add_argument('--output-dir',required=True,type=Path)
    p.add_argument('--host',required=True)
    p.add_argument('--remote-root',required=True)
    p.add_argument('--model-manifest',required=True,type=Path)
    p.add_argument('--seconds',type=int,default=5,choices=range(1,11))
    args=p.parse_args()
    if args.host.startswith('-') or any(c.isspace() for c in args.host):
        raise ValueError('Expected an SSH host or alias')
    config=Config.load(args.capture_config)
    check_storage(config)
    root=Path(config.storage_root).resolve()
    if not args.source.resolve().is_relative_to(root) or not args.output_dir.resolve().is_relative_to(root):
        raise ValueError('Source and output must be on the configured data disk')
    if args.output_dir.exists():
        raise ValueError('Use a new output directory; previous evidence is immutable')
    args.output_dir.mkdir(parents=True,mode=0o700)
    assets=json.loads(args.model_manifest.read_text())
    summary=[]
    for fps in (3,5):
        check_storage(config)
        packet=make_packet(args.source,fps,args.seconds)
        for asset in assets:
            name=asset['file']
            if name not in ('yolo26s_detect_bayese_640x640_nv12.bin','yolo26m_detect_bayese_640x640_nv12.bin'):
                raise ValueError('Only reviewed YOLO26 s/m models supported')
            remote=Path(args.remote_root)
            command=['timeout','90','python3',str(remote/'x5_video_probe.py'),
                '--upstream-root',str(remote/'rdk-model-zoo'),
                '--source-manifest',str(remote/'upstream-source.json'),
                '--model',str(remote/name),'--model-sha256',asset['sha256']]
            result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8',args.host,
                                   shlex.join(command)],input=packet,capture_output=True,timeout=100)
            if result.returncode:
                raise RuntimeError('Remote BPU replay failed; raw stderr suppressed')
            reports=[line for line in result.stdout.decode().splitlines() if line.startswith('BABYCARE_REPORT_JSON:')]
            if len(reports)!=1:raise RuntimeError('Expected exactly one BPU result')
            report=json.loads(reports[0].split(':',1)[1])
            header=json.loads(packet.split(b'\n',1)[0])
            if report['payload_sha256']!=header['payload_sha256'] or report['model_sha256']!=asset['sha256']:
                raise RuntimeError('Result provenance mismatch')
            check_storage(config)
            output=args.output_dir/f'{name[:7]}-{fps}fps.json'
            write_json(output,report)
            rows=report['records']
            item={'model':name[:7],'fps':fps,'frames':len(rows),'adjacent_pairs':len(rows)-1,
                  'person_frames':sum(any(d['label']=='0' for d in row['detections']) for row in rows),
                  'missing_sample_slots':report['missing_sample_slots_total'],
                  'over_period':sum(row['over_period'] for row in rows),
                  'forward_ms':report['forward_ms'],'pipeline_ms':report['pipeline_ms'],
                  'report_sha256':hashlib.sha256(output.read_bytes()).hexdigest()}
            summary.append(item)
            print(json.dumps(item),flush=True)
    check_storage(config)
    write_json(args.output_dir/'summary.json',summary)


if __name__=='__main__':main()
