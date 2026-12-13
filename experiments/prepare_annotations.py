"""Prepare unknown-only private annotation templates from a completed decode audit."""
import argparse
import hashlib
import json
from pathlib import Path
from babycare.config import Config
from babycare.storage import check_storage, write_json
from experiments.annotations import template, validate_dataset
from experiments.cpu_baseline import sha


def fingerprint(path):
    stat = path.stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture-config', required=True)
    parser.add_argument('--audit', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    c = Config.load(args.capture_config)
    if not c.storage_uuid:
        raise ValueError('Bound disk required')
    check_storage(c)
    root = Path(c.storage_root).resolve()
    if not all(path.resolve().is_relative_to(root) for path in (args.audit, args.output_dir)):
        raise ValueError('Private annotations must stay on data disk')
    audit = json.loads(args.audit.read_text())
    records, sources = [], []
    # Conservative grouping: all sessions from this device remain in one split.
    # Cross-device/household lineage must still be reviewed before evaluation.
    group = hashlib.sha256(('device:'+c.device_id).encode()).hexdigest()
    for sample in audit['samples']:
        source = Path(sample['source_file'])
        if not source.resolve().is_relative_to(root) or sample['status'] != 'passed':
            raise ValueError('Only decoded samples on data disk can enter this template batch')
        before = fingerprint(source)
        if sha(source) != sample['source_sha256'] or before != fingerprint(source):
            raise ValueError('Audited source changed')
        records.append(template(sample['source_sha256'], sample['duration_s'], group))
        sources.append(str(source))
    results = validate_dataset(records)
    check_storage(c)
    args.output_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
    for index, record in enumerate(records):
        check_storage(c)
        write_json(args.output_dir / f'annotation-{index}.json', record)
    write_json(args.output_dir / 'private-sources.json', sources)
    summary = {'schema_version': 1, 'templates': len(records), 'reviewed': 0,
               'scored_seconds': sum(sum(r['scored_seconds'].values()) for r in results),
               'source_bytes_verified': True, 'models_run': 0, 'event_quality_validated': False,
               'code_sha256': {p.name: sha(p) for p in (Path(__file__),
                               Path(__file__).with_name('annotations.py'))}}
    check_storage(c)
    write_json(args.output_dir / 'public-summary.json', summary)
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
