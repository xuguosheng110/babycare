"""Frozen-rule evaluation on unused ESC-50 files; no production threshold update."""
import argparse
import importlib.metadata
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from cpu_baseline import audio, sha


def candidate(windows, rule):
    streak = 0
    for window in windows:
        score = window['baby_cry_score']
        if rule['kind'] == 'broad':
            score = max(score, window['crying_sobbing_score'])
        streak = streak + 1 if score >= rule['threshold'] else 0
        if streak >= rule['consecutive_windows']:
            return window['available_at_s']
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture-config', required=True)
    parser.add_argument('--audio-dir', required=True, type=Path)
    parser.add_argument('--models-dir', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from babycare.config import Config
    from babycare.storage import check_storage, write_json
    config = Config.load(args.capture_config)
    check_storage(config)
    root = Path(config.storage_root).resolve()
    for path in (args.audio_dir, args.models_dir, args.output_dir):
        if not path.resolve().is_relative_to(root):
            raise ValueError('Experiment files must stay on bound data volume')
    here = Path(__file__).parent
    assets = json.loads((here / 'audio-holdout-assets.json').read_text())
    baseline = json.loads((here / 'assets.json').read_text())
    protocol = json.loads((here / 'audio-holdout-protocol.json').read_text())
    old_ids = {str(a['src_file']) for a in baseline if 'src_file' in a}
    if any(str(a['src_file']) in old_ids or a['fold'] != protocol['fold'] for a in assets):
        raise ValueError('Evaluation split overlaps development sources or has wrong fold')
    if len(assets) != 72 or sum(a['category'] == 'crying_baby' for a in assets) != 8:
        raise ValueError('Unexpected frozen evaluation set')
    if len({a['file'] for a in assets}) != len(assets) or len({a['sha256'] for a in assets}) != len(assets):
        raise ValueError('Duplicate evaluation file or content')
    models = {a['file']: a for a in baseline}
    for name in ('yamnet.tflite', 'yamnet_labels.txt'):
        if sha(args.models_dir / name) != models[name]['sha256']:
            raise ValueError('Model/label hash differs from baseline')
    args.output_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
    samples = []
    for asset in assets:
        if Path(asset['file']).name != asset['file']:
            raise ValueError('Expected asset basename')
        source = args.audio_dir / asset['file']
        if sha(source) != asset['sha256']:
            raise ValueError('Sample hash mismatch')
        result = audio(SimpleNamespace(model=str(args.models_dir / 'yamnet.tflite'),
                                      labels=str(args.models_dir / 'yamnet_labels.txt'),
                                      source=str(source), threads=2, seconds=5, threshold=.5))
        if len(result['windows']) != 9:
            raise ValueError('Expected nine complete windows in a five-second clip')
        result.update(source_sha256=asset['sha256'], model_sha256=models['yamnet.tflite']['sha256'])
        check_storage(config)
        write_json(args.output_dir / (asset['file'] + '.json'), result)
        samples.append(dict(file=asset['file'], category=asset['category'], src_file=asset['src_file'],
                            max_baby_score=max(w['baby_cry_score'] for w in result['windows']),
                            candidates={r['name']: candidate(result['windows'], r) for r in protocol['rules']}))
    results = []
    for rule in protocol['rules']:
        positive = [s for s in samples if s['category'] == 'crying_baby']
        negative = [s for s in samples if s['category'] != 'crying_baby']
        triggered = lambda rows: [s['file'] for s in rows if s['candidates'][rule['name']] is not None]
        results.append(dict(rule=rule, positive_candidates=triggered(positive), negative_candidates=triggered(negative)))
    report = dict(scope=protocol['scope'], clips=len(samples), positive_clips=8, negative_clips=64,
                  distinct_sources=len({s['src_file'] for s in samples}),
                  positive_sources=len({s['src_file'] for s in samples if s['category'] == 'crying_baby'}),
                  windows=9*len(samples), model_sha256=models['yamnet.tflite']['sha256'],
                  labels_sha256=models['yamnet_labels.txt']['sha256'],
                  code_sha256={name: sha(here / name) for name in ('audio_holdout.py', 'cpu_baseline.py')},
                  protocol_sha256=sha(here / 'audio-holdout-protocol.json'),
                  assets_sha256=sha(here / 'audio-holdout-assets.json'),
                  versions={name: importlib.metadata.version(name) for name in ('tflite-runtime', 'numpy')},
                  results=results, samples=samples, production_promoted=False,
                  onset_latency_validated=False, multimodal_validated=False, accelerator_validated=False)
    check_storage(config)
    write_json(args.output_dir / 'summary.json', report)
    print(json.dumps({r['rule']['name']: {'positive': len(r['positive_candidates']),
                      'negative': len(r['negative_candidates'])} for r in results}), flush=True)


if __name__ == '__main__':
    main()
