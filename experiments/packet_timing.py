"""Read-only PTS spacing diagnostic; does not validate sensor delivery or wall time."""
import json
import statistics
import subprocess
from experiments.decode_audit import fingerprint


def inspect_video_packets(path):
    before = fingerprint(path)
    output = subprocess.run([
        'ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_packets',
        '-show_entries', 'packet=pts_time', '-of', 'json', str(path)],
        check=True, capture_output=True, timeout=30)
    packets = json.loads(output.stdout)['packets']
    pts = sorted(float(packet['pts_time']) for packet in packets)
    if len(pts) < 2 or fingerprint(path) != before:
        raise ValueError('Insufficient packets or changed source')
    gaps = [b-a for a,b in zip(pts, pts[1:])]
    return {'packets': len(pts), 'pts_span_s': round(pts[-1]-pts[0],6),
            'median_step_s': round(statistics.median(gaps),6),
            'max_step_s': round(max(gaps),6),
            'steps_above_0_15s': sum(value > .15 for value in gaps)}
