"""Non-destructive RTSP retention planner; never removes or rewrites media."""
import math


def _time(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError('time must be numeric')
    try:
        if not math.isfinite(value):
            raise ValueError('time must be finite')
    except OverflowError:
        raise ValueError('time out of range') from None
    return value


def plan_segment(start, end, events, *, validation=True, unknown=True,
                 protected=False, substream_complete=False):
    """Events are closed (start,end) audio OR visual intervals on the same clock.

    Call after the late-event watermark; unknown coverage defaults to protected.
    This returns a proposed tier only, never deletion permission. USB is excluded.
    """
    start, end = _time(start), _time(end)
    if end <= start:
        raise ValueError('invalid segment interval')
    for flag in (validation, unknown, protected, substream_complete):
        if type(flag) is not bool:
            raise ValueError('flags must be bool')
    hit = False
    for a, b in events:
        a, b = _time(a), _time(b)
        if b < a:
            raise ValueError('invalid event interval')
        left, right = _time(a - 10), _time(b + 10)
        hit = hit or (start <= right and end >= left)
    reasons = [name for name, enabled in (
        ('validation', validation), ('unknown', unknown), ('protected', protected),
        ('event_with_10s_context', hit), ('substream_incomplete', not substream_complete)
    ) if enabled]
    return {'tier': 'main_and_sub' if reasons else 'sub',
            'reasons': reasons, 'delete_allowed': False}
