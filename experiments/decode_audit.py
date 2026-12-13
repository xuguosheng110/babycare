"""Bounded read-only decoding audit. Private results stay on the bound data disk."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import time
import tempfile

from experiments.av_timing import audit_packets


def sha(path):
    with Path(path).open('rb') as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
        return h.hexdigest()


def fingerprint(path):
    stat = path.stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)


def inspect(path, timeout_s=240, *, require_audio=False):
    """Decode all mapped audio/video packets, never infer scene correctness."""
    path = Path(path)
    before = fingerprint(path)
    result = {'status': 'failed', 'reason': 'probe_failed', 'source_sha256': sha(path)}
    try:
        probe = subprocess.run([
            'ffprobe', '-v', 'error', '-show_entries',
            'stream=index,codec_type,codec_name,width,height,sample_rate,channels:format=duration',
            '-of', 'json', str(path)], capture_output=True, timeout=15)
        if probe.returncode:
            return result
        info = json.loads(probe.stdout)
        duration = float(info['format']['duration'])
        streams = info['streams']
        if not math.isfinite(duration) or duration <= 0 or not any(
                s['codec_type'] == 'video' for s in streams):
            result['reason'] = 'invalid_duration_or_no_video'
            return result
        result.update(duration_s=duration, streams=streams)
        # Stream to a temporary file: malformed/large inputs must not cause an
        # unbounded in-memory packet JSON allocation. Only metadata is written.
        with tempfile.TemporaryFile() as packet_file:
            packet_probe = subprocess.run([
                'ffprobe', '-v', 'error', '-show_packets', '-show_entries',
                'packet=stream_index,pts_time,dts_time,duration_time',
                '-of', 'json', str(path)], stdout=packet_file,
                stderr=subprocess.PIPE, timeout=30)
            if packet_probe.returncode or packet_probe.stderr:
                result['reason'] = 'packet_probe_failed'
                return result
            if packet_file.tell() > 32 * 1024 * 1024:
                result['reason'] = 'packet_metadata_limit'
                return result
            packet_file.seek(0)
            packets = json.load(packet_file)['packets']
        result['packet_timing'] = audit_packets(
            streams, packets, require_audio=require_audio)
        begin = time.monotonic()
        # Decoder and filter limits keep this experiment bounded beside capture.
        decoded = subprocess.run([
            'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', '2',
            '-filter_threads', '1', '-filter_complex_threads', '1', '-i', str(path),
            '-map', '0:v:0', '-map', '0:a:0?', '-progress', 'pipe:1',
            '-nostats', '-f', 'null', '-'], capture_output=True, timeout=timeout_s)
        progress = dict(line.split('=', 1) for line in decoded.stdout.decode().splitlines()
                        if '=' in line)
        result.update(elapsed_s=round(time.monotonic()-begin, 6),
                      decoded_video_frames=int(progress.get('frame', '0')),
                      decoder_exit=decoded.returncode,
                      decoder_error_bytes=len(decoded.stderr))
        passed = (decoded.returncode == 0 and not decoded.stderr
                  and result['decoded_video_frames'] > 0 and progress.get('progress') == 'end')
        result.update(status='passed' if passed else 'failed',
                      reason='sample_decoded' if passed else 'decode_failed_or_empty')
        if passed and result['packet_timing']['status'] != 'passed':
            result.update(status='failed', reason='packet_timing_failed')
    except subprocess.TimeoutExpired:
        result['reason'] = 'timeout'
    except (ValueError, KeyError):
        result['reason'] = 'invalid_probe_or_progress'
    finally:
        result['source_unchanged'] = fingerprint(path) == before
        if not result['source_unchanged']:
            result.update(status='failed', reason='source_changed')
    return result


def main():
    from babycare.config import Config
    from babycare.storage import check_storage, write_json
    from babycare.timeline import parse_snapshot
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture-config', required=True)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--require-audio', action='store_true',
                        help='Fail if the expected audio track is missing')
    args = parser.parse_args()
    c = Config.load(args.capture_config)
    if not c.storage_uuid:
        raise ValueError('Bound disk UUID required')
    check_storage(c)
    root = Path(c.storage_root).resolve()
    if not args.output_dir.resolve().is_relative_to(root):
        raise ValueError('Output must stay on data disk')
    sessions = root / 'continuous' / c.device_id
    candidates = []
    for csv in sessions.glob('*/segments.csv'):
        if not csv.resolve().is_relative_to(sessions.resolve()):
            raise ValueError('Escaped session')
        snap = parse_snapshot(csv.read_bytes())
        if len(snap['rows']) >= 3:
            candidates.append((len(snap['rows']), csv, snap))
    _, csv, snapshot = max(candidates, key=lambda item: item[0])
    rows = snapshot['rows']
    args.output_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
    report = {'segments_in_snapshot': len(rows), 'snapshot_sha256': snapshot['snapshot_sha256'],
              'code_sha256': sha(__file__), 'samples': [], 'full_coverage_validated': False,
              'semantic_quality_validated': False, 'production_index_modified': False}
    for index in (0, len(rows)//2, len(rows)-1):
        check_storage(c)
        path = csv.parent / rows[index]['file']
        if not path.resolve().is_relative_to(csv.parent.resolve()):
            raise ValueError('Escaped media path')
        sample = inspect(path, require_audio=(args.require_audio or
                         c.source == 'synthetic' or
                         c.source == 'usb' and bool(c.audio_device)))
        sample.update(row_index=index, source_file=str(path))
        report['samples'].append(sample)
        check_storage(c)
        write_json(args.output_dir / 'private-report.json', report)
    public = {k: v for k, v in report.items() if k not in ('snapshot_sha256', 'samples')}
    public['samples'] = [{k: v for k, v in s.items()
                          if k not in ('row_index', 'source_sha256', 'source_file')}
                         for s in report['samples']]
    check_storage(c)
    write_json(args.output_dir / 'public-report.json', public)
    print(json.dumps(public))


if __name__ == '__main__':
    main()
