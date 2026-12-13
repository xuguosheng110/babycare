"""Read finalized FFmpeg segment metadata without changing an active recorder.

CSV continuity is a muxer metadata observation, not decoded media coverage.
"""
import csv
import hashlib
import io
import math
import re


def parse_snapshot(data: bytes):
    """Ignore an incomplete final line; reject malformed completed records."""
    if len(data) > 16 * 1024 * 1024:
        raise ValueError('Segment list exceeds snapshot limit')
    end = data.rfind(b'\n') + 1
    complete = data[:end]
    rows, names = [], set()
    for raw in csv.reader(io.StringIO(complete.decode('utf-8')), strict=True):
        if len(raw) != 3 or not re.fullmatch(r'[0-9]{6,}\.mp4', raw[0]):
            raise ValueError('Invalid completed segment record')
        start, stop = float(raw[1]), float(raw[2])
        if not all(math.isfinite(x) for x in (start, stop)) or start < 0 or stop <= start:
            raise ValueError('Invalid segment interval')
        if raw[0] in names:
            raise ValueError('Duplicate finalized segment')
        if rows and (start < rows[-1]['start_s'] or stop < rows[-1]['end_s']):
            raise ValueError('Segment timestamps moved backwards')
        names.add(raw[0])
        rows.append({'file': raw[0], 'start_s': start, 'end_s': stop})
    return {'rows': rows, 'ignored_tail_bytes': len(data) - end,
            'snapshot_sha256': hashlib.sha256(data).hexdigest(),
            'complete_prefix_sha256': hashlib.sha256(complete).hexdigest()}


def summarize(rows, tolerance_s=0.1):
    if not math.isfinite(tolerance_s) or tolerance_s < 0:
        raise ValueError('Invalid gap tolerance')
    gaps, overlaps, union, previous_end = [], [], 0.0, 0.0
    for row in rows:
        start, stop = row['start_s'], row['end_s']
        if start - previous_end > tolerance_s:
            gaps.append({'start_s': previous_end, 'end_s': start})
        if previous_end - start > tolerance_s:
            overlaps.append({'start_s': start, 'end_s': min(previous_end, stop)})
        union += max(0.0, stop - max(start, previous_end))
        previous_end = max(previous_end, stop)
    return {'segments': len(rows), 'last_finalized_end_s': previous_end,
            'metadata_union_s': union, 'gap_tolerance_s': tolerance_s,
            'gaps': gaps, 'overlaps': overlaps, 'decoded_coverage_validated': False,
            'wall_clock_coverage_validated': False}
