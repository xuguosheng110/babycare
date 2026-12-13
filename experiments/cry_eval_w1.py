"""W1 (4): offline YAMNet cry scoring on public datasets + read-only office audio.

Stage 1 (score): decode every file with ffmpeg to 48 kHz mono s16le (the live
PIXY format), slide a 0.975 s window with 0.5 s hop through the same
babycare.audio.cry.YamnetCry front end, store per-window scores of
"Baby cry, infant cry" and "Crying, sobbing" (+ top label) as .npz per set.
Stage 2 (analyze): multi-window rules "k of last n windows >= thr", with a
30 s refractory period per trigger, swept over thresholds.

Nothing is played through a speaker. Source files are only read.
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from babycare.audio.cry import YamnetCry  # noqa: E402

RATE = 48000
WIN = 15600 * 3
HOP = RATE // 2
SOB = 'Crying, sobbing'


def decode(path, max_s=None):
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-i', path, '-map', '0:a:0', '-ac', '1', '-ar', str(RATE)]
    if max_s:
        cmd += ['-t', str(max_s)]
    cmd += ['-f', 's16le', 'pipe:1']
    return subprocess.run(cmd, stdout=subprocess.PIPE, check=True).stdout


def score_set(files, model, out, threads=2, max_s=None):
    y = YamnetCry(model, threads=threads)
    sob = y.labels.index(SOB)
    starts, baby, crying, tops, names = [0], [], [], [], []
    t0 = time.monotonic()
    for i, f in enumerate(files):
        pcm = decode(f, max_s)
        n = len(pcm) // 2
        for off in range(0, n - WIN + 1, HOP):
            s = y.scores(pcm[2 * off:2 * (off + WIN)])
            baby.append(s[y.cry_index])
            crying.append(s[sob])
            tops.append(int(s.argmax()))
        starts.append(len(baby))
        names.append(f)
    np.savez_compressed(out, starts=np.array(starts), baby=np.array(baby, np.float32),
                        crying=np.array(crying, np.float32), top=np.array(tops, np.int16),
                        names=np.array(names))
    print(json.dumps({'out': out, 'files': len(files), 'windows': len(baby),
                      'wall_s': round(time.monotonic() - t0, 1)}), flush=True)


def triggers(scores, thr, k, n, refractory_windows=60):
    """Window indices where babycare.audio.cry_rule.CryRule fires."""
    from babycare.audio.cry_rule import CryRule
    r = CryRule(thr, k, n, refractory_s=refractory_windows * 0.5, hop_s=0.5)
    return [i for i, v in enumerate(scores) if r.update(float(v))]


def per_file(d, key):
    s, st = d[key], d['starts']
    return [s[st[i]:st[i + 1]] for i in range(len(st) - 1)]


THRS = [0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7]
RULES = [(1, 1), (2, 2), (2, 3), (3, 4), (3, 5), (4, 6)]
HOP_S = 0.5
WIN_S = 0.975


def variant(d, v):
    return d['baby'] if v == 'baby' else np.maximum(d['baby'], d['crying'])


def analyze(eval_dir, esc_meta):
    import csv
    esc = np.load(os.path.join(eval_dir, 'esc50.npz'))
    dac = np.load(os.path.join(eval_dir, 'donateacry.npz'))
    lsp = np.load(os.path.join(eval_dir, 'librispeech.npz'))
    off = np.load(os.path.join(eval_dir, 'office.npz'))
    cat = {r['filename']: r['category'] for r in csv.DictReader(open(esc_meta))}
    esc_cat = [cat[os.path.basename(n)] for n in esc['names']]
    rows = []
    for v in ('baby', 'max_baby_crying'):
        e_files = per_file({'starts': esc['starts'], 's': variant(esc, v)}, 's')
        d_files = per_file({'starts': dac['starts'], 's': variant(dac, v)}, 's')
        l_files = per_file({'starts': lsp['starts'], 's': variant(lsp, v)}, 's')
        o_files = per_file({'starts': off['starts'], 's': variant(off, v)}, 's')
        l_hours = len(variant(lsp, v)) * HOP_S / 3600
        o_hours = len(variant(off, v)) * HOP_S / 3600
        for thr in THRS:
            for k, n in RULES:
                def first(sc):
                    t = triggers(sc, thr, k, n)
                    return t[0] if t else None
                pos_e = [first(sc) for sc, c in zip(e_files, esc_cat) if c == 'crying_baby']
                neg_e = [(c, first(sc) is not None) for sc, c in zip(e_files, esc_cat) if c != 'crying_baby']
                pos_d = [first(sc) for sc in d_files]
                fp_cls = {}
                for c, hit in neg_e:
                    fp_cls[c] = fp_cls.get(c, 0) + hit
                lat = [i * HOP_S + WIN_S for i in pos_e + pos_d if i is not None]
                rows.append({
                    'variant': v, 'thr': thr, 'k': k, 'n': n,
                    'recall_esc_cry': sum(i is not None for i in pos_e) / len(pos_e),
                    'recall_donateacry': sum(i is not None for i in pos_d) / len(pos_d),
                    'latency_p50_s': float(np.median(lat)) if lat else None,
                    'esc_neg_fp_rate': sum(h for _, h in neg_e) / len(neg_e),
                    'esc_neg_top': sorted(((c, x) for c, x in fp_cls.items() if x), key=lambda t: -t[1])[:4],
                    'speech_fp_per_h': sum(len(triggers(sc, thr, k, n)) for sc in l_files) / l_hours,
                    'office_fp_per_h': sum(len(triggers(sc, thr, k, n)) for sc in o_files) / o_hours,
                })
    meta = {'esc_pos': sum(c == 'crying_baby' for c in esc_cat), 'esc_neg': sum(c != 'crying_baby' for c in esc_cat),
            'donateacry': len(dac['starts']) - 1, 'speech_hours': round(len(lsp['baby']) * HOP_S / 3600, 3),
            'speech_files': len(lsp['starts']) - 1, 'office_hours': round(len(off['baby']) * HOP_S / 3600, 3),
            'office_files': len(off['starts']) - 1}
    return meta, rows


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='cmd', required=True)
    z = sub.add_parser('analyze')
    z.add_argument('--dir', required=True)
    z.add_argument('--esc-meta', required=True)
    a = sub.add_parser('score')
    a.add_argument('--glob', nargs='+', required=True)
    a.add_argument('--list')
    a.add_argument('--model', required=True)
    a.add_argument('--out', required=True)
    a.add_argument('--threads', type=int, default=2)
    a.add_argument('--max-s', type=float)
    args = p.parse_args()
    if args.cmd == 'analyze':
        meta, rows = analyze(args.dir, args.esc_meta)
        with open(os.path.join(args.dir, 'sweep.json'), 'w') as f:
            json.dump({'meta': meta, 'rows': rows}, f, indent=1)
        print(json.dumps(meta))
        return
    files = sorted(f for g in args.glob for f in glob.glob(g))
    if args.list:
        keep = set(open(args.list).read().split())
        files = [f for f in files if os.path.basename(f) in keep]
    score_set(files, args.model, args.out, args.threads, args.max_s)


if __name__ == '__main__':
    main()
