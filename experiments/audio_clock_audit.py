"""Read-only packet/sample-clock comparison; never repair or infer lost audio.

Packet coverage can be contiguous while decoded sample durations disagree.
Only uniquely matched, untrimmed interior observations support localization.
All arithmetic uses stream timebase and sample rate, not rounded *_time fields.
"""
import argparse
from collections import Counter
from fractions import Fraction
import json
import math
from pathlib import Path
import re
import subprocess
import tempfile

from experiments.decode_audit import fingerprint, sha


def integer(value):
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r'-?[0-9]+', value):
        return int(value)
    raise ValueError('Integer metadata required')


def timing(rows, timebase):
    deltas = [(b['pts'] - a['pts']) * timebase - a['length']
              for a, b in zip(rows, rows[1:])]
    return {'gap_count_over_1ms': sum(d > Fraction(1, 1000) for d in deltas),
            'overlap_count_over_1ms': sum(d < -Fraction(1, 1000) for d in deltas),
            'max_gap_s': float(max([Fraction(0)] + deltas)),
            'max_overlap_s': float(max([Fraction(0)] + [-d for d in deltas]))}


def analyze_clock(info):
    """Describe encoded timestamps, not capture-clock correctness or semantics."""
    if not isinstance(info, dict):
        raise ValueError('Metadata object required')
    streams = info.get('streams', [])
    if not isinstance(streams, list) or len(streams) != 1 or not isinstance(streams[0], dict):
        raise ValueError('Exactly one selected audio stream required')
    stream = streams[0]
    rate = integer(stream.get('sample_rate'))
    try:
        tb = Fraction(stream.get('time_base', '0'))
    except (TypeError, ValueError, ZeroDivisionError) as exc:
        raise ValueError('Invalid timebase') from exc
    if not 0 < rate <= 384000 or tb <= 0:
        raise ValueError('Invalid sample clock')
    records = info.get('packets_and_frames', [])
    if not isinstance(records, list) or len(records) > 100000:
        raise ValueError('Invalid metadata budget')
    packets, frames = [], []
    fields = Counter()
    for row in records:
        if not isinstance(row, dict):
            raise ValueError('Metadata record required')
        kind = row.get('type')
        if kind not in ('packet', 'frame'):
            raise ValueError('Unknown metadata record')
        field = 'pts'
        if kind == 'frame':
            field = 'pts' if 'pts' in row else 'pkt_pts'
            if 'pts' in row and 'pkt_pts' in row and integer(row['pts']) != integer(row['pkt_pts']):
                raise ValueError('Conflicting frame timestamps')
            fields[field] += 1
            if 'sample_rate' in row and integer(row['sample_rate']) != rate:
                raise ValueError('Sample rate changed')
        pts = integer(row.get(field))
        units = integer(row.get('duration' if kind == 'packet' else 'nb_samples'))
        if units <= 0:
            raise ValueError('Nonpositive duration or sample count')
        pos = row.get('pos' if kind == 'packet' else 'pkt_pos')
        # Missing positions are not replaced by ordinal/nearest-PTS matching.
        pos = None if pos in (None, 'N/A', '-1', -1) else integer(pos)
        if pos is not None and pos < 0:
            raise ValueError('Invalid packet position')
        item = {'pts': pts, 'units': units, 'pos': pos,
                'trimmed': bool(row.get('side_data_list')),
                'length': units * tb if kind == 'packet' else Fraction(units, rate)}
        target = packets if kind == 'packet' else frames
        if target and pts <= target[-1]['pts']:
            raise ValueError('Non-increasing timestamp')
        if kind == 'packet':
            item['dts'] = integer(row.get('dts'))
            if target and item['dts'] <= target[-1]['dts']:
                raise ValueError('Non-increasing decode timestamp')
        target.append(item)
    if len(packets) < 2 or len(frames) < 2:
        raise ValueError('Insufficient packet/frame observations')
    packet_positions = Counter(p['pos'] for p in packets if p['pos'] is not None)
    frame_positions = Counter(f['pos'] for f in frames if f['pos'] is not None)
    lookup = {p['pos']: (i, p) for i, p in enumerate(packets) if p['pos'] is not None}
    matched = {}
    unmatched = ambiguous = 0
    for i, frame in enumerate(frames):
        pos = frame['pos']
        if pos is not None and (packet_positions[pos] > 1 or frame_positions[pos] > 1):
            ambiguous += 1
        elif pos not in lookup or pos is None or lookup[pos][1]['pts'] != frame['pts']:
            unmatched += 1
        else:
            matched[i] = lookup[pos]
    interior = {'pairs': 0, 'duration_mismatch_over_1ms': 0,
                'corroborated_discontinuities': 0, 'max_duration_error_s': 0.0}
    for i in range(1, len(frames) - 1):
        if i not in matched:
            continue
        j, packet = matched[i]
        frame = frames[i]
        if not 0 < j < len(packets) - 1 or frame['trimmed'] or packet['trimmed']:
            continue
        interior['pairs'] += 1
        error = packet['length'] - frame['length']
        interior['max_duration_error_s'] = max(interior['max_duration_error_s'], float(abs(error)))
        interior['duration_mismatch_over_1ms'] += abs(error) > Fraction(1, 1000)
        if i + 1 >= len(frames) - 1 or j + 1 >= len(packets) - 1:
            continue
        if i + 1 not in matched or matched[i + 1][0] != j + 1:
            continue
        next_frame, next_packet = frames[i + 1], packets[j + 1]
        if next_frame['trimmed'] or next_packet['trimmed']:
            continue
        decoded_delta = (next_frame['pts'] - frame['pts']) * tb - frame['length']
        packet_step = (next_packet['dts'] - packet['dts']) * tb
        # Exact correspondence within this file; no assumption of fixed AAC
        # frame size, no rounding tolerance used to invent a packet/frame match.
        if abs(decoded_delta) > Fraction(1, 1000) and error == decoded_delta and packet_step == packet['length']:
            interior['corroborated_discontinuities'] += 1
    decoded, packet_times = timing(frames, tb), timing(packets, tb)
    has_discontinuity = any(t['gap_count_over_1ms'] or t['overlap_count_over_1ms']
                            for t in (decoded, packet_times)) or interior['duration_mismatch_over_1ms']
    location = ('encoded_timeline' if interior['corroborated_discontinuities'] else
                'no_discontinuity_observed' if not has_discontinuity and not unmatched and not ambiguous
                else 'insufficient_evidence')
    return {'status': 'observed', 'codec': stream.get('codec_name'),
            'sample_rate': rate, 'timebase': str(tb), 'packets': len(packets),
            'decoded_frames': len(frames), 'decoded_samples': sum(f['units'] for f in frames),
            'frame_pts_fields': dict(fields), 'packet_timing': packet_times,
            'decoded_timing': decoded,
            'alignment': {'paired_frames': len(matched), 'unmatched_frames': unmatched,
                          'ambiguous_frames': ambiguous,
                          'unmatched_packets': len(packets) - len(matched)},
            'boundary_or_side_data_excluded': len(frames) - interior['pairs'],
            'interior': interior, 'location': location,
            'root_cause_known': False, 'clock_mapping_valid': False,
            'inference_enabled': False, 'recording_control_enabled': False}


def inspect_clock(path, *, seconds=10, timeout_s=30):
    for value, maximum in ((seconds, 60), (timeout_s, 120)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= maximum:
            raise ValueError('Invalid probe budget')
    path = Path(path).resolve(strict=True)
    before = fingerprint(path)
    result = {'status': 'unknown', 'reason': 'probe_failed', 'source_sha256': sha(path),
              'seconds_requested': seconds, 'root_cause_known': False,
              'clock_mapping_valid': False, 'inference_enabled': False,
              'recording_control_enabled': False}
    try:
        # Metadata only. Never request payload, export PCM, modify PTS or open
        # a second camera. A bounded temporary file avoids unbounded JSON RAM.
        with tempfile.TemporaryFile() as output:
            proc = subprocess.run([
                'ffprobe', '-v', 'error', '-threads', '1', '-select_streams', 'a:0',
                '-read_intervals', f'%+{seconds}', '-show_packets', '-show_frames',
                '-show_streams', '-show_entries',
                'stream=index,codec_name,sample_rate,time_base:'
                'packet=pts,dts,duration,pos:frame=pts,pkt_pts,nb_samples,pkt_pos,sample_rate:'
                'side_data=side_data_type,skip_samples,discard_padding',
                '-of', 'json', str(path)], stdout=output, stderr=subprocess.PIPE, timeout=timeout_s)
            result.update(probe_exit=proc.returncode, error_bytes=len(proc.stderr))
            if proc.returncode or proc.stderr:
                return result
            if output.tell() > 16 * 1024 * 1024:
                result['reason'] = 'metadata_limit'
                return result
            output.seek(0)
            result.update(analyze_clock(json.load(output)))
            result['reason'] = 'bounded_packet_sample_comparison'
    except subprocess.TimeoutExpired:
        result['reason'] = 'timeout'
    except OSError:
        result['reason'] = 'probe_unavailable'
    except (ValueError, TypeError, KeyError, AttributeError, ZeroDivisionError, OverflowError):
        result['reason'] = 'invalid_probe_metadata'
    finally:
        try:
            unchanged = fingerprint(path) == before
        except OSError:
            unchanged = False
        result['source_unchanged'] = unchanged
        if not unchanged:
            result.update(status='unknown', reason='source_changed', location='insufficient_evidence')
    return result


def main():
    from babycare.config import Config
    from babycare.storage import check_storage, write_json
    from babycare.timeline import parse_snapshot
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture-config', required=True)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--seconds', type=float, default=10)
    args = parser.parse_args()
    c = Config.load(args.capture_config)
    if not c.storage_uuid:
        raise ValueError('Bound UUID required')
    check_storage(c)
    root = Path(c.storage_root).resolve()
    output = args.output_dir.resolve()
    if not output.is_relative_to(root) or output == root:
        raise ValueError('Output must be below bound storage')
    sessions = root / 'continuous' / c.device_id
    for csv in sorted(sessions.glob('*/segments.csv'), reverse=True):
        if csv.is_symlink() or csv.parent.is_symlink() or not csv.resolve().is_relative_to(sessions):
            raise ValueError('Escaped session')
        snapshot = parse_snapshot(csv.read_bytes())
        if snapshot['rows']:
            source = csv.parent / snapshot['rows'][-1]['file']
            if source.is_symlink() or not source.resolve().is_relative_to(csv.parent):
                raise ValueError('Escaped media')
            break
    else:
        raise ValueError('No finalized recording')
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    result = inspect_clock(source, seconds=args.seconds)
    result.update(source_file=str(source), code_sha256=sha(__file__),
                  snapshot_sha256=snapshot['snapshot_sha256'], finalized_segments=len(snapshot['rows']))
    check_storage(c)
    write_json(output / 'private-report.json', result)
    public = {k: v for k, v in result.items() if k not in ('source_file', 'source_sha256', 'snapshot_sha256')}
    write_json(output / 'public-report.json', public)
    print(json.dumps(public))


if __name__ == '__main__':
    main()
