"""Bounded archived-audio replay: observe normalized PCM before AAC and MP4.

This does not observe the original ALSA input or instrument a live recorder.
AAC priming and reframing prevent ordinal pairing of filter frames and packets.
Only the CLI selects finalized media and enforces the configured bound disk;
``replay`` also accepts local synthetic fixtures for tests.
"""
import argparse
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import re
import selectors
import subprocess
import time

from experiments.audio_clock_audit import inspect_clock, timing
from experiments.decode_audit import fingerprint, sha


MAX_METADATA_BYTES = 8 * 1024 * 1024
MAX_LINE_BYTES = 4096
MAX_FRAMES = 65536
AUDIO_FILTER = ('aformat=sample_fmts=fltp:sample_rates=48000:'
                'channel_layouts=mono,asettb=1/48000,ashowinfo')
_ASHOW_PREFIX = re.compile(r'^\[(Parsed_ashowinfo_[0-9]+ @ (?:0x)?[0-9a-fA-F]+)\] (?:\[info\] )?(.*)$')
_PRIVATE_KEYS = frozenset(('source_file', 'source_sha256', 'source_fingerprint_before',
                           'source_fingerprint_after', 'output_dir', 'replay_outputs',
                           'snapshot_sha256'))


def _budget(value, maximum):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not 0 < value <= maximum):
        raise ValueError('Invalid replay budget')


def parse_ashowinfo(data):
    """Validate one fixed-filter stream; ignore unrelated bounded FFmpeg output.

Integer PTS uses the explicit 1/48000 filter timebase. Rounded pts_time and
checksums are not used, retained, or returned as timing evidence.
"""
    if not isinstance(data, bytes) or len(data) > MAX_METADATA_BYTES:
        raise ValueError('Invalid metadata budget')
    try:
        lines = data.decode('utf-8', errors='strict').splitlines()
    except UnicodeDecodeError as exc:
        raise ValueError('Invalid metadata encoding') from exc
    rows, identity = [], None
    for line in lines:
        if len(line.encode('utf-8')) > MAX_LINE_BYTES:
            raise ValueError('Metadata line limit')
        if 'ashowinfo' not in line:
            continue
        match = _ASHOW_PREFIX.fullmatch(line)
        if not match:
            raise ValueError('Malformed ashowinfo record')
        if identity is None:
            identity = match[1]
        if match[1] != identity:
            raise ValueError('Multiple ashowinfo streams')
        values = {}
        for name in ('n', 'pts', 'rate', 'nb_samples', 'fmt', 'channels', 'chlayout'):
            if len(re.findall(r'(?:^|\s)' + name + ':', match[2])) != 1:
                raise ValueError('Missing or duplicated frame field')
            tokens = re.findall(r'(?:^|\s)' + name + r':([^\s]+)', match[2])
            if len(tokens) != 1:
                raise ValueError('Missing or duplicated frame field')
            values[name] = tokens[0]
        for name in ('n', 'pts', 'rate', 'nb_samples', 'channels'):
            if not re.fullmatch(r'-?[0-9]{1,20}', values[name]):
                raise ValueError('Invalid integer frame metadata')
            values[name] = int(values[name])
        if (values['n'] != len(rows) or values['rate'] != 48000
                or values['fmt'] != 'fltp' or values['channels'] != 1
                or values['chlayout'] != 'mono'
                or not 0 < values['nb_samples'] <= 48000 * 60):
            raise ValueError('Invalid normalized audio frame')
        if rows and values['pts'] <= rows[-1]['pts']:
            raise ValueError('Non-increasing frame timestamp')
        rows.append({'pts': values['pts'], 'length': Fraction(values['nb_samples'], 48000),
                     'samples': values['nb_samples']})
        if len(rows) > MAX_FRAMES:
            raise ValueError('Frame metadata limit')
    if len(rows) < 2:
        raise ValueError('Insufficient pre-encode observations')
    return {'status': 'observed', 'stage': 'replay_normalized_pcm_before_aac',
            'sample_rate': 48000, 'timebase': '1/48000', 'frames': len(rows),
            'total_samples': sum(row['samples'] for row in rows),
            'first_pts': rows[0]['pts'], 'last_pts': rows[-1]['pts'],
            'timing': timing(rows, Fraction(1, 48000))}


def _run_ffmpeg(command, timeout_s):
    """Drain stderr with byte and wall-clock limits; never persist raw logs."""
    data = bytearray()
    reason = None
    start = time.monotonic()
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE) as process:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stderr, selectors.EVENT_READ)
            while selector.get_map():
                remaining = timeout_s - (time.monotonic() - start)
                if remaining <= 0:
                    reason = 'timeout'
                    break
                for key, _ in selector.select(min(remaining, 0.25)):
                    chunk = os.read(key.fileobj.fileno(), 16384)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    if len(data) + len(chunk) > MAX_METADATA_BYTES:
                        reason = 'metadata_limit'
                        break
                    data.extend(chunk)
                if reason:
                    break
            if reason:
                process.kill()
            try:
                process.wait(timeout=max(0.01, timeout_s - (time.monotonic() - start)))
            except subprocess.TimeoutExpired:
                reason = 'timeout'
                process.kill()
                process.wait(timeout=5)
        return process.returncode, bytes(data), reason


def public_report(result):
    """Remove private paths and source identities at every report depth."""
    if isinstance(result, dict):
        return {key: public_report(value) for key, value in result.items()
                if key not in _PRIVATE_KEYS}
    if isinstance(result, list):
        return [public_report(value) for value in result]
    return result


def replay(path, output_dir, *, seconds=10, timeout_s=45, storage_device=None):
    """Create a new private replay directory; preserve source and all outputs.

Malformed or incomplete observations return unknown. Invalid caller budgets,
non-regular sources, and an existing output directory are rejected before work.
Caller must provide authorized local media; the CLI adds UUID/finalized checks.
"""
    _budget(seconds, 60)
    _budget(timeout_s, 120)
    requested_output = Path(output_dir)
    if requested_output.exists() or requested_output.is_symlink():
        raise FileExistsError('Replay output directory already exists')
    original = Path(path)
    if original.is_symlink():
        raise ValueError('Symlink source rejected')
    source = original.resolve(strict=True)
    if not source.is_file():
        raise ValueError('Regular local source required')
    output = Path(output_dir).resolve()
    if storage_device is not None:
        _check_output_device(output, storage_device)
    before = fingerprint(source)
    source_hash = sha(source)
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    if storage_device is not None and output.stat().st_dev != storage_device:
        raise ValueError('Replay output changed storage device')
    result = {'status': 'unknown', 'reason': 'replay_failed',
              'source_file': str(source), 'source_sha256': source_hash,
              'source_fingerprint_before': list(before), 'output_dir': str(output),
              'seconds_requested': seconds, 'preencode': {'status': 'unknown'},
              'processing_timeout_s': timeout_s, 'source_hashing_outside_timeout': True,
              'postmux': {'status': 'unknown', 'segments': []},
              'source_original_alsa_observed': False, 'root_cause_known': False,
              'clock_mapping_valid': False, 'packet_frame_pairing': False,
              'inference_enabled': False, 'recording_control_enabled': False,
              'live_capture_modified': False,
              'limitations': ['Replay PCM is decoded and format-normalized archived audio, not original ALSA.',
                             'AAC priming/reframing and output trimming prevent nth-frame/packet pairing.',
                             'Stage summaries do not establish a hardware, capture, or mux root cause.',
                             'No explicit timestamp repair or sample padding is requested; format/timebase conversion and AAC priming remain transformations.',
                             'This does not validate real-time inference.']}
    started = time.monotonic()
    try:
        command = ['ffmpeg', '-nostdin', '-hide_banner', '-nostats', '-v', 'repeat+level+info',
                   '-xerror', '-n', '-threads', '1', '-filter_threads', '1',
                   '-protocol_whitelist', 'file,pipe', '-t', str(seconds), '-i', str(source),
                   '-map', '0:a:0', '-vn', '-sn', '-dn', '-af', AUDIO_FILTER,
                   '-c:a', 'aac', '-b:a', '64k', '-threads', '1', '-t', str(seconds),
                   '-f', 'segment', '-segment_time', '60', '-reset_timestamps', '1',
                   '-segment_format', 'mp4', '-segment_format_options', 'movflags=+faststart',
                   str(output / 'segment-%03d.mp4')]
        code, metadata, failure = _run_ffmpeg(command, timeout_s)
        result.update(ffmpeg_exit=code, metadata_bytes=len(metadata))
        result['ffmpeg_warning_lines'] = len(re.findall(rb'\[warning\]', metadata))
        result['ffmpeg_error_lines'] = len(re.findall(rb'\[(?:error|fatal|panic)\]', metadata))
        if failure:
            result['reason'] = failure
            return result
        if code or result['ffmpeg_error_lines']:
            result['reason'] = 'ffmpeg_failed'
            return result
        result['preencode'] = parse_ashowinfo(metadata)
        files = sorted(output.glob('segment-*.mp4'))
        if not 1 <= len(files) <= 2:
            result['reason'] = 'invalid_segment_count'
            return result
        result['replay_outputs'] = []
        audits = result['postmux']['segments']
        for segment in files:
            if segment.is_symlink() or not segment.is_file() or segment.stat().st_size > 64 * 1024 * 1024:
                result['reason'] = 'invalid_replay_output'
                return result
            remaining = timeout_s - (time.monotonic() - started)
            if remaining <= 0:
                result['reason'] = 'timeout'
                return result
            audit = inspect_clock(segment, seconds=seconds, timeout_s=remaining)
            audits.append(audit)
            result['replay_outputs'].append({'file': str(segment), 'sha256': sha(segment),
                                             'bytes': segment.stat().st_size})
        if not all(audit['status'] == 'observed' and audit.get('source_unchanged') for audit in audits):
            result['reason'] = 'postmux_unknown'
            return result
        result['postmux'].update(status='observed', segment_count=len(audits))
        result.update(status='observed', reason='bounded_replay_stage_comparison')
    except (OSError, subprocess.SubprocessError):
        result['reason'] = 'replay_unavailable'
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        result['reason'] = 'invalid_replay_metadata'
    finally:
        result['elapsed_s'] = round(time.monotonic() - started, 6)
        try:
            after = fingerprint(source)
            result['source_fingerprint_after'] = list(after)
            unchanged = after == before and sha(source) == source_hash
        except OSError:
            unchanged = False
        result['source_unchanged'] = unchanged
        if not unchanged:
            result.update(status='unknown', reason='source_changed')
    return result


def _check_output_device(output, storage_device):
    ancestor = output
    while not ancestor.exists():
        ancestor = ancestor.parent
    if not ancestor.is_dir() or ancestor.stat().st_dev != storage_device:
        raise ValueError('Output must remain on bound storage device')


def main():
    from babycare.config import Config
    from babycare.storage import check_storage, write_json
    from babycare.timeline import parse_snapshot
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture-config', required=True)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--seconds', type=float, default=10)
    parser.add_argument('--timeout', type=float, default=45)
    args = parser.parse_args()
    _budget(args.seconds, 60)
    _budget(args.timeout, 120)
    config = Config.load(args.capture_config)
    if not config.storage_uuid:
        raise ValueError('Bound UUID required')
    check_storage(config)
    root = Path(config.storage_root).resolve()
    output = args.output_dir.resolve()
    if output == root or not output.is_relative_to(root):
        raise ValueError('Output must be below bound storage')
    _check_output_device(output, root.stat().st_dev)
    sessions = root / 'continuous' / config.device_id
    if sessions.is_symlink() or not sessions.resolve().is_relative_to(root):
        raise ValueError('Escaped sessions')
    for csv in sorted(sessions.glob('*/segments.csv'), reverse=True):
        if csv.is_symlink() or csv.parent.is_symlink() or not csv.resolve().is_relative_to(sessions):
            raise ValueError('Escaped session')
        with csv.open('rb') as stream:
            data = stream.read(16 * 1024 * 1024 + 1)
        if len(data) > 16 * 1024 * 1024:
            raise ValueError('Finalized index budget exceeded')
        snapshot = parse_snapshot(data)
        if snapshot['rows']:
            source = csv.parent / snapshot['rows'][-1]['file']
            if source.is_symlink() or not source.resolve().is_relative_to(csv.parent):
                raise ValueError('Escaped finalized media')
            break
    else:
        raise ValueError('No finalized recording')
    check_storage(config)
    result = replay(source, output, seconds=args.seconds, timeout_s=args.timeout,
                    storage_device=root.stat().st_dev)
    result.update(snapshot_sha256=snapshot['snapshot_sha256'],
                  finalized_segments=len(snapshot['rows']), code_sha256=sha(__file__))
    check_storage(config)
    write_json(output / 'private-report.json', result)
    public = public_report(result)
    write_json(output / 'public-report.json', public)
    print(json.dumps(public))


if __name__ == '__main__':
    main()
