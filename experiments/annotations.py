"""Local ground-truth contract: unreviewed and unknown never become negatives.

Schema v1 uses source-relative seconds (first decoded presentation timestamp = 0).
Each contiguous span explicitly covers every event dimension. Overlapping event
types are allowed within a span; boundaries partition a clip without gaps.
"""
import math
import re

EVENTS = ('cry', 'bottle_feeding', 'breastfeeding', 'independent_play',
          'hand_near_mouth', 'finger_sucking', 'caregiver_interaction')
STATES = {'positive', 'negative', 'unknown'}


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _digest(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)


def template(source_sha256, duration_s, source_group_sha256, split='unassigned'):
    result = {'schema_version': 1, 'source_sha256': source_sha256,
              'source_group_sha256': source_group_sha256, 'duration_s': duration_s,
              'timebase': 'source_relative_seconds', 'split': split,
              'review_status': 'unreviewed',
              'spans': [{'start_s': 0, 'end_s': duration_s, 'subject': 'unknown',
                         'presence': 'unknown', 'face_visibility': 'unknown',
                         'baby_roi_xyxy': None,
                         'events': {event: 'unknown' for event in EVENTS}}]}
    validate(result)
    return result


def validate(data, expected_sha256=None, expected_duration_s=None):
    if data.get('schema_version') != 1 or data.get('timebase') != 'source_relative_seconds':
        raise ValueError('Unsupported annotation schema/timebase')
    if not _digest(data.get('source_sha256')) or not _digest(data.get('source_group_sha256')):
        raise ValueError('Source and source-group SHA256 required')
    duration = data.get('duration_s')
    if not _finite(duration) or duration <= 0:
        raise ValueError('Positive finite duration required')
    if expected_sha256 is not None and data['source_sha256'] != expected_sha256:
        raise ValueError('Source hash mismatch')
    if expected_duration_s is not None and (
            not _finite(expected_duration_s) or abs(duration-expected_duration_s) > 1e-6):
        raise ValueError('Source duration mismatch')
    if data.get('split') not in ('unassigned', 'development', 'validation', 'test'):
        raise ValueError('Invalid split')
    if data.get('review_status') not in ('unreviewed', 'reviewed'):
        raise ValueError('Invalid review status')
    spans = data.get('spans')
    if not isinstance(spans, list) or not spans:
        raise ValueError('Explicit span coverage required')
    cursor = 0
    counts = {event: {state: 0.0 for state in STATES} for event in EVENTS}
    for span in spans:
        start, end = span.get('start_s'), span.get('end_s')
        if not _finite(start) or not _finite(end) or start != cursor or end <= start or end > duration:
            raise ValueError('Spans must partition source duration without gaps/overlaps')
        cursor = end
        if span.get('subject') not in ('baby', 'adult', 'ambiguous', 'unknown'):
            raise ValueError('Invalid subject')
        if span.get('presence') not in ('present', 'absent', 'unknown'):
            raise ValueError('Invalid presence')
        if span.get('face_visibility') not in ('clear', 'partial', 'occluded', 'out_of_frame', 'unknown'):
            raise ValueError('Invalid visibility')
        roi = span.get('baby_roi_xyxy')
        if roi is not None:
            if (not isinstance(roi, list) or len(roi) != 4 or not all(_finite(x) for x in roi)
                    or not 0 <= roi[0] < roi[2] <= 1 or not 0 <= roi[1] < roi[3] <= 1
                    or span['subject'] != 'baby' or span['presence'] != 'present'):
                raise ValueError('ROI requires valid normalized baby box and verified presence')
        events = span.get('events')
        if not isinstance(events, dict) or set(events) != set(EVENTS) or any(
                value not in STATES for value in events.values()):
            raise ValueError('Every event needs an explicit positive/negative/unknown label')
        if data['review_status'] == 'unreviewed' and (
                any(value != 'unknown' for value in events.values()) or roi is not None
                or any(span[key] != 'unknown' for key in ('subject', 'presence', 'face_visibility'))):
            raise ValueError('Unreviewed template must not contain inferred labels')
        for event, state in events.items():
            counts[event][state] += end-start
    if cursor != duration:
        raise ValueError('Incomplete annotation coverage')
    reviewed = data['review_status'] == 'reviewed'
    return {'reviewed': reviewed, 'event_seconds': counts,
            'scored_seconds': {event: counts[event]['positive']+counts[event]['negative']
                               if reviewed else 0.0 for event in EVENTS}}


def validate_dataset(records):
    groups, sources = {}, {}
    results = []
    for record in records:
        results.append(validate(record))
        source, group, split = (record[key] for key in ('source_sha256', 'source_group_sha256', 'split'))
        if source in sources:
            raise ValueError('Duplicate source annotation')
        sources[source] = group
        if split != 'unassigned':
            if group in groups and groups[group] != split:
                raise ValueError('Source group leaked across evaluation splits')
            groups[group] = split
    return results
