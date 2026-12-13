"""Bounded local replay packets with source PTS; frames are sent in memory only."""
import hashlib
import json
import math
from pathlib import Path
import subprocess

MAX_BYTES = 256 * 1024 * 1024


def select_frames(timestamps, fps, seconds):
    if fps not in (3, 5) or not 0 < seconds <= 10 or not timestamps:
        raise ValueError('Expected 3/5 fps and a nonempty bounded replay')
    if any(not math.isfinite(t) for t in timestamps):
        raise ValueError('Nonfinite timestamp')
    if any(b <= a for a, b in zip(timestamps, timestamps[1:])):
        raise ValueError('Source timestamps must increase strictly')
    first = timestamps[0]
    rows, target = [], 0
    for index, pts in enumerate(timestamps):
        relative = pts - first
        if relative >= seconds:
            break
        if relative + 1e-8 < target / fps:
            continue
        slot = math.floor(relative * fps + 1e-8)
        rows.append({'source_index': index, 'source_pts_s': pts,
                     'relative_pts_s': relative, 'slot': slot})
        target = slot + 1
    return rows


def make_packet(source, fps, seconds):
    source = Path(source)
    if not source.is_file():
        raise ValueError('Expected an existing local video file')
    result = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
        '-read_intervals', f'%+{seconds+1}', '-show_frames', '-show_streams',
        '-show_entries', 'frame=best_effort_timestamp_time:stream=width,height',
        '-of', 'json', str(source)], capture_output=True, timeout=45)
    if result.returncode:
        raise ValueError('Replay timestamp probe failed')
    probed = json.loads(result.stdout)
    w, h = (probed['streams'][0][key] for key in ('width', 'height'))
    stamps = [float(row['best_effort_timestamp_time']) for row in probed['frames']]
    rows = select_frames(stamps, fps, seconds)
    size = w*h*3*len(rows)
    if not 0 < size <= MAX_BYTES:
        raise ValueError('Replay packet exceeds bounded memory budget')
    select = '+'.join('eq(n\\,%d)' % row['source_index'] for row in rows)
    decoded = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-threads', '2',
        '-i', str(source), '-map', '0:v:0', '-vf', 'select='+select,
        # -vsync 0 preserves selected timestamps on both board FFmpeg 4.4
        # and newer releases; -fps_mode is unavailable on the board.
        '-vsync', '0', '-frames:v', str(len(rows)),
        '-pix_fmt', 'bgr24', '-f', 'rawvideo', 'pipe:1'], capture_output=True, timeout=45)
    if decoded.returncode or len(decoded.stdout) != size:
        raise ValueError('Replay frame count or decode failed')
    with source.open('rb') as f:
        hasher = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            hasher.update(chunk)
        digest = hasher.hexdigest()
    header = {'schema_version': 1, 'source_sha256': digest, 'width': w, 'height': h,
              'fps': fps, 'requested_seconds': seconds, 'frames': rows,
              'expected_sample_slots': math.ceil(seconds*fps),
              'pixel_format': 'bgr24', 'payload_sha256': hashlib.sha256(decoded.stdout).hexdigest()}
    return json.dumps(header).encode()+b'\n'+decoded.stdout


def read_packet(stream):
    line = stream.readline(65537)
    if len(line) > 65536 or not line.endswith(b'\n'):
        raise ValueError('Invalid replay header')
    header = json.loads(line)
    if header.get('schema_version') != 1 or header.get('pixel_format') != 'bgr24':
        raise ValueError('Unsupported replay protocol')
    w, h, rows = header['width'], header['height'], header['frames']
    if type(w) is not int or type(h) is not int or not 0 < w <= 4096 or not 0 < h <= 4096:
        raise ValueError('Invalid frame dimensions')
    if not 1 <= len(rows) <= 50 or header['fps'] not in (3, 5):
        raise ValueError('Invalid replay count or rate')
    size = w*h*3*len(rows)
    if size > MAX_BYTES:
        raise ValueError('Replay packet too large')
    pts = [row['source_pts_s'] for row in rows]
    if any(not math.isfinite(t) for t in pts) or any(b <= a for a,b in zip(pts,pts[1:])):
        raise ValueError('Invalid replay timestamps')
    slots = [row['slot'] for row in rows]
    if any(type(s) is not int or s < 0 for s in slots) or any(b <= a for a,b in zip(slots,slots[1:])):
        raise ValueError('Invalid replay slots')
    data = stream.read(size)
    if len(data) != size or hashlib.sha256(data).hexdigest() != header['payload_sha256']:
        raise ValueError('Truncated or changed replay payload')
    return header, data
