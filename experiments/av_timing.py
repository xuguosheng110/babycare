"""Packet timeline diagnostics, not acoustic/visual synchronization proof.

PTS is sorted for presentation coverage (B-frames may arrive out of order).
DTS is checked in demux order. Negative AAC priming timestamps are valid.
Thresholds are diagnostic tolerances, not event-model acceptance criteria.
"""
import math


def _number(value):
    if isinstance(value, bool):
        raise ValueError('Invalid packet time')
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('Nonfinite packet time')
    return result


def audit_packets(streams, packets, *, require_audio=False, tolerance_s=0.1):
    tolerance_s = _number(tolerance_s)
    if tolerance_s < 0:
        raise ValueError('Negative tolerance')
    tracks = {}
    for stream in streams:
        kind = stream.get('codec_type')
        if kind in ('video', 'audio') and kind not in tracks:
            tracks[kind] = stream['index']
    issues, summaries = [], {}
    for kind in ('video', 'audio'):
        if kind not in tracks:
            if kind == 'video' or require_audio:
                issues.append('missing_' + kind)
            continue
        intervals, previous_dts, invalid, regressions = [], None, 0, 0
        for packet in packets:
            if packet.get('stream_index') != tracks[kind]:
                continue
            try:
                pts = _number(packet['pts_time'])
                dts = _number(packet['dts_time'])
                duration = _number(packet['duration_time'])
                if duration <= 0 or not math.isfinite(pts + duration):
                    raise ValueError('Invalid duration')
            except (KeyError, TypeError, ValueError, OverflowError):
                invalid += 1
                continue
            if previous_dts is not None and dts <= previous_dts:
                regressions += 1
            previous_dts = dts
            intervals.append((pts, pts + duration))
        if invalid:
            issues.append(kind + '_invalid_packet_time')
        if regressions:
            issues.append(kind + '_nonincreasing_dts')
        if not intervals:
            issues.append(kind + '_empty')
            continue
        intervals.sort()
        end = intervals[0][1]
        gaps, overlaps = [], []
        for start, stop in intervals[1:]:
            gap = start - end
            if gap > tolerance_s:
                gaps.append(gap)
            if -gap > tolerance_s:
                overlaps.append(-gap)
            end = max(end, stop)
        if gaps:
            issues.append(kind + '_presentation_gap')
        if overlaps:
            issues.append(kind + '_presentation_overlap')
        summaries[kind] = {
            'packet_count': len(intervals), 'invalid_packet_count': invalid,
            'nonincreasing_dts_count': regressions,
            'start_s': intervals[0][0], 'end_s': end,
            'gap_count': len(gaps), 'max_gap_s': max(gaps, default=0),
            'overlap_count': len(overlaps),
        }
    offsets = None
    if 'audio' in summaries and 'video' in summaries:
        offsets = {edge + '_audio_minus_video_s':
                   summaries['audio'][edge + '_s'] - summaries['video'][edge + '_s']
                   for edge in ('start', 'end')}
        if any(abs(value) > tolerance_s for value in offsets.values()):
            issues.append('av_endpoint_offset')
    return {'status': 'failed' if issues else 'passed', 'issues': issues,
            'tracks': summaries, 'endpoint_offsets': offsets,
            'tolerance_s': tolerance_s, 'audio_required': require_audio,
            'physical_sync_validated': False, 'capture_clock_validated': False,
            'semantic_quality_validated': False}
