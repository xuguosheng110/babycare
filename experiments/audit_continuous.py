"""One-shot read-only segment census and bounded CPU audio-input checks.

Writes diagnostic artifacts to a new directory on the configured data disk.
Never updates sessions, recorder state, event decisions, or retention.
"""
import argparse
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace

from cpu_baseline import audio, sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture-config', required=True)
    parser.add_argument('--session-id', required=True)
    parser.add_argument('--models-dir', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from babycare.config import Config
    from babycare.storage import check_storage, write_json
    from babycare.timeline import parse_snapshot, summarize
    c = Config.load(args.capture_config)
    check_storage(c)
    root = Path(c.storage_root).resolve()
    if not re.fullmatch(r'[0-9]{8}T[0-9]{6}Z-[a-f0-9]{10}', args.session_id):
        raise ValueError('Unexpected session id')
    session = root / 'continuous' / c.device_id / args.session_id
    for path in (session, args.output_dir, args.models_dir):
        if not path.resolve().is_relative_to(root):
            raise ValueError('Private artifacts must stay on the data disk')
    snapshot = parse_snapshot((session / 'segments.csv').read_bytes())
    rows = snapshot['rows']
    result = summarize(rows)
    if len(rows) < 3:
        raise ValueError('Need at least three finalized segments for this audit')
    checks = []
    for row in rows:
        path = session / row['file']
        if not path.resolve().is_relative_to(session.resolve()):
            raise ValueError('Segment escaped session directory')
        checks.append(path.is_file() and path.stat().st_size > 0)
    if not all(checks):
        raise ValueError('Finalized metadata references a missing or empty file')
    assets = {a['file']: a for a in json.loads(Path(__file__).with_name('assets.json').read_text())}
    for name in ('yamnet.tflite', 'yamnet_labels.txt'):
        if sha(args.models_dir / name) != assets[name]['sha256']:
            raise ValueError('Audio model or labels differ from baseline')
    args.output_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
    check_storage(c)
    write_json(args.output_dir / 'timeline.json', snapshot)
    sample_evidence = []
    for i in (0, len(rows) // 2, len(rows) - 1):
        row = rows[i]
        path = session / row['file']
        before = path.stat()
        digest = sha(path)
        report = audio(SimpleNamespace(model=str(args.models_dir / 'yamnet.tflite'),
                                      labels=str(args.models_dir / 'yamnet_labels.txt'),
                                      source=str(path), seconds=30, threads=2, threshold=.5))
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('Finalized sample changed during audit')
        if not report['windows']:
            raise ValueError('No complete audio inference windows')
        report.update(source_sha256=digest, model_sha256=assets['yamnet.tflite']['sha256'])
        check_storage(c)
        write_json(args.output_dir / f'audio-{i}.json', report)
        sample_evidence.append({'row_index': i, 'source_sha256': digest,
                                'sampled_audio_seconds': report['duration_s'],
                                'inference_windows': len(report['windows'])})
    result.update(snapshot_sha256=snapshot['snapshot_sha256'],
                  ignored_tail_bytes=snapshot['ignored_tail_bytes'],
                  nonempty_files=len(checks), audio_samples=sample_evidence,
                  model_sha256=assets['yamnet.tflite']['sha256'],
                  code_sha256={p.name: sha(p) for p in (Path(__file__), Path(__file__).with_name('cpu_baseline.py'),
                                 Path(__file__).resolve().parents[1] / 'babycare/timeline.py')},
                  semantic_audio_quality_validated=False, event_detection_enabled=False)
    check_storage(c)
    write_json(args.output_dir / 'summary.json', result)
    print(json.dumps({k: result[k] for k in ('segments', 'metadata_union_s', 'last_finalized_end_s',
                     'nonempty_files', 'gaps', 'overlaps', 'decoded_coverage_validated')}))


if __name__ == '__main__':
    main()
