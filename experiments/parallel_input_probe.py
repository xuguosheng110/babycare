"""Bounded independent A/V decoding of finalized segments; not live inference.

Only frame hashes/timestamps leave the decoders. No camera is opened, no
semantic events are produced, and replay PTS is never treated as capture age.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
import json
import math
from pathlib import Path
import subprocess
import time

from experiments.decode_audit import fingerprint, sha
from babycare.audio_windows import AudioWindowGate


def summarize_framehash(text, *, audio_windows=False):
    gate = AudioWindowGate() if audio_windows else None
    timebase = None
    count, units, first, end, previous, gaps = 0, 0, None, None, None, 0
    overlaps, max_gap, max_overlap = 0, Fraction(0), Fraction(0)
    for line in text.splitlines():
        if line.startswith('#tb 0:'):
            timebase = Fraction(line.split(':', 1)[1].strip())
            if gate is not None and timebase != Fraction(1, 16000):
                raise ValueError('Audio gate requires 16kHz sample-clock PTS')
            if timebase <= 0:
                raise ValueError('Invalid time base')
        elif line and not line.startswith('#'):
            fields = [part.strip() for part in line.split(',')]
            if len(fields) != 6 or fields[0] != '0' or timebase is None:
                raise ValueError('Malformed framehash')
            dts, pts, duration, size = map(int, fields[1:5])
            if duration <= 0 or size <= 0 or (previous is not None and pts <= previous):
                raise ValueError('Invalid frame progression')
            start, stop = pts * timebase, (pts + duration) * timebase
            if end is not None:
                delta = start - end
                max_gap = max(max_gap, delta)
                max_overlap = max(max_overlap, -delta)
                gaps += delta > Fraction(1, 1000)
                overlaps += -delta > Fraction(1, 1000)
            first = start if first is None else first
            end, previous = stop, pts
            if gate is not None:
                gate.offer(pts, duration)
            count += 1
            units += duration
    if not count:
        raise ValueError('No decoded frames')
    result = {'frames': count, 'duration_units': units,
            'timebase': str(timebase), 'first_pts_s': float(first),
            'last_end_pts_s': float(end), 'gap_count_over_1ms': gaps,
            'overlap_count_over_1ms': overlaps, 'max_gap_s': float(max_gap),
            'max_overlap_s': float(max_overlap)}
    if gate is not None:
        result['audio_window_gate'] = gate.summary()
    return result


def decode_track(path, kind, *, seconds=10, fps=3, timeout_s=30):
    """One bounded decoder; failure reports unknown only for this modality."""
    command = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', '1',
               '-filter_threads', '1', '-i', str(path), '-t', str(seconds)]
    if kind == 'audio':
        command += ['-map', '0:a:0', '-vn', '-ac', '1', '-ar', '16000',
                    '-c:a', 'pcm_s16le']
    elif kind == 'visual':
        # fps creates a regular replay sampling grid. It does not prove live
        # freshness or preserve gaps; source timing must be audited separately.
        command += ['-map', '0:v:0', '-an', '-vf', f'fps={fps}', '-vsync', '0',
                    '-pix_fmt', 'rgb24', '-c:v', 'rawvideo', '-threads', '1']
    else:
        raise ValueError('Unknown modality')
    command += ['-f', 'framehash', '-hash', 'sha256', '-']
    started = time.monotonic()
    result = {'status': 'unknown', 'reason': 'decode_failed'}
    try:
        proc = subprocess.run(command, capture_output=True, timeout=timeout_s)
        result.update(exit_code=proc.returncode, error_bytes=len(proc.stderr))
        if proc.returncode == 0 and not proc.stderr:
            result.update(summarize_framehash(proc.stdout.decode('ascii'), audio_windows=kind == 'audio'))
            result.update(status='decoded', reason='bounded_replay_input')
            result['timing_status'] = ('resampled_grid_not_source_timing' if kind == 'visual'
                                       else 'discontinuous' if result['gap_count_over_1ms'] or
                                       result['overlap_count_over_1ms'] else 'contiguous_within_1ms')
    except subprocess.TimeoutExpired:
        result['reason'] = 'timeout'
    except OSError:
        result['reason'] = 'decoder_unavailable'
    except (ValueError, UnicodeError):
        result['reason'] = 'invalid_frame_metadata'
    result['elapsed_s'] = round(time.monotonic() - started, 6)
    return result


def run_parallel(path, *, seconds=10, fps=3, timeout_s=30):
    for value in (seconds, timeout_s):
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
            raise ValueError('Invalid budget')
    if not 0 < seconds <= 60 or not 0 < timeout_s <= 120 or type(fps) is not int or fps not in (3, 5):
        raise ValueError('Budget or FPS outside probe limits')
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError('Finalized file required')
    before = fingerprint(path)
    digest = sha(path)
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=2) as pool:
        # Submit both before waiting. Audio never gates the visual worker.
        futures = {kind: pool.submit(decode_track, path, kind, seconds=seconds,
                                    fps=fps, timeout_s=timeout_s)
                   for kind in ('audio', 'visual')}
        tracks = {kind: future.result() for kind, future in futures.items()}
    unchanged = fingerprint(path) == before
    if not unchanged:
        for track in tracks.values():
            track.update(status='unknown', reason='source_changed')
    return {'mode': 'finalized_segment_replay', 'seconds_requested': seconds,
            'visual_fps': fps, 'tracks': tracks, 'source_sha256': digest,
            'source_unchanged': unchanged, 'elapsed_s': round(time.monotonic()-started, 6),
            'clock_mapping_valid': False, 'inference_enabled': False,
            'recording_control_enabled': False, 'semantic_quality_validated': False}


def main():
    from babycare.config import Config
    from babycare.storage import check_storage, write_json
    from babycare.timeline import parse_snapshot
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture-config', required=True)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--seconds', type=float, default=10)
    parser.add_argument('--fps', type=int, choices=(3, 5), default=3)
    args = parser.parse_args()
    c = Config.load(args.capture_config)
    if not c.storage_uuid:
        raise ValueError('Bound UUID required')
    check_storage(c)
    root = Path(c.storage_root).resolve()
    output = args.output_dir.resolve()
    if not output.is_relative_to(root) or output == root:
        raise ValueError('Output must be below bound storage root')
    sessions = root / 'continuous' / c.device_id
    chosen = None
    for csv in sorted(sessions.glob('*/segments.csv'), reverse=True):
        if not csv.resolve().is_relative_to(sessions.resolve()):
            raise ValueError('Escaped session')
        snapshot = parse_snapshot(csv.read_bytes())
        if snapshot['rows']:
            chosen = (csv, snapshot)
            break
    if chosen is None:
        raise ValueError('No finalized segment')
    csv, snapshot = chosen
    source = (csv.parent / snapshot['rows'][-1]['file']).resolve(strict=True)
    if not source.is_relative_to(csv.parent.resolve()):
        raise ValueError('Escaped media')
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    result = run_parallel(source, seconds=args.seconds, fps=args.fps)
    result.update(source_file=str(source), snapshot_sha256=snapshot['snapshot_sha256'],
                  code_sha256=sha(__file__), finalized_segments=len(snapshot['rows']))
    check_storage(c)
    write_json(output / 'private-report.json', result)
    public = {k: v for k, v in result.items()
              if k not in ('source_file', 'source_sha256', 'snapshot_sha256')}
    write_json(output / 'public-report.json', public)
    print(json.dumps(public))


if __name__ == '__main__':
    main()
