"""Event clip planning (pure logic, no I/O).

Clip window = [event_start - pre_roll, event_end + post_roll], capped at
``max_s``; an event still active at the cap continues in a new part that
starts exactly where the previous one ended. A new event inside a clip's
post-roll extends that clip. Times are epoch seconds (capture time).
"""
PRE_ROLL_S = 10.0
POST_ROLL_S = 15.0
MAX_CLIP_S = 600.0


class Clip:
    def __init__(self, event_id, part, start):
        self.event_id, self.part, self.start = event_id, part, start
        self.end = None              # None while the event is active
        self.event_ids = [event_id]

    @property
    def name(self):
        return '%s-p%02d' % (self.event_id, self.part)

    def __repr__(self):
        return 'Clip(%s, %.3f, %s)' % (self.name, self.start, self.end)


class ClipPlanner:
    def __init__(self, pre_roll_s=PRE_ROLL_S, post_roll_s=POST_ROLL_S, max_s=MAX_CLIP_S):
        self.pre, self.post, self.max = pre_roll_s, post_roll_s, max_s
        self.open = None             # at most one clip is open at a time
        self.active = False
        self._open_events = set()    # track concurrent event IDs so one ending never cuts another short

    def event_start(self, t, event_id):
        self._open_events.add(event_id)
        self.active = True
        if self.open is not None and (self.open.end is None or t <= self.open.end):
            self.open.end = None     # merge into the clip still in post-roll
            if event_id not in self.open.event_ids:
                self.open.event_ids.append(event_id)
            return self.open
        start = t - self.pre
        self.open = Clip(event_id, 1, start)
        return self.open

    def event_end(self, t, event_id=None):
        if event_id is not None:
            self._open_events.discard(event_id)
        else:
            self._open_events.clear()
        if self._open_events:
            # Another concurrent event (e.g. motion ACTIVE while cry ended) is still open!
            self.active = True
            return
        self.active = False
        if self.open is not None and self.open.end is None:
            self.open.end = min(t + self.post, self.open.start + self.max)

    def tick(self, now):
        """Return clips whose window is complete as of ``now`` (capture time)."""
        done = []
        c = self.open
        if c is None:
            return done
        if c.end is None and now >= c.start + self.max:
            c.end = c.start + self.max
            done.append(c)
            nxt = Clip(c.event_id, c.part + 1, c.end)
            nxt.event_ids = list(c.event_ids)
            self.open = nxt
            return done
        if c.end is not None and now >= c.end:
            done.append(c)
            self.open = None
        return done

    def wanted_range(self):
        """Capture-time range that must be kept (for linking spool files)."""
        if self.open is None:
            return None
        return self.open.start, self.open.end


def select(items, start, end):
    """Items (dicts with start/end) overlapping [start, end)."""
    return [i for i in items if i['end'] > start and i['start'] < end]


def video_discontinuities(segments, tolerance_s=0.25):
    out = []
    for a, b in zip(segments, segments[1:]):
        if b['start'] - a['end'] > tolerance_s:
            out.append((a['end'], round(b['start'] - a['end'], 3)))
    return out
