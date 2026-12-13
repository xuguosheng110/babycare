"""Gate-side face plugin: rate-limited, only runs when the gate has trusted
person boxes; emits role_events (known_adult / baby / stranger / unknown_noface)."""
import logging
import time

from .db import FaceDB
from .detect import FaceDetector, align, assess
from .embed import FaceEmbedder
from .vote import Voter

log = logging.getLogger('babycare.faceid')


class FacePlugin:
    def __init__(self, cfg, detector=None, embedder=None, db=None):
        self.cfg = cfg
        self.det = detector or FaceDetector(cfg['detect_model'], cfg['detect_score'],
                                            cfg.get('detect_sha256'), cfg['max_side'])
        self.emb = embedder or FaceEmbedder(cfg['embed_model'], cfg.get('embed_sha256'))
        self.db = db or FaceDB(cfg['db_path'])
        v = cfg['vote']
        self.voter = Voter(v['window_s'], v['min_hits'], v['lock_s'])
        self.next_t = 0.0
        self.last_prune = 0.0
        self.stats = {'runs': 0, 'faces': 0, 'good': 0, 'events': 0, 'ms_total': 0.0}
        self.last = []               # [(Face, role|None)] of the latest run

    def process(self, t, frame, person_boxes):
        """Call once per gate frame. Returns list of newly locked events."""
        if not person_boxes or t < self.next_t:
            return []
        self.next_t = t + self.cfg['interval_s']
        t0 = time.monotonic()
        faces = self.det.detect(frame, person_boxes, self.cfg['head_frac'])
        good, crops = [], []
        for f in faces:
            crop = assess(frame, f, self.cfg['quality'])
            if f.ok:
                good.append(f)
                crops.append(crop)
        feats = self.emb.embed(crops) if crops else []
        out, last = [], []
        if not good:
            keys = [('noface', None, None, None, None)]
        else:
            keys = []
            for f, fe in zip(good, feats):
                pid, role, s1, _ = self.db.match(fe, self.cfg['match_thres'], self.cfg['match_margin'])
                keys.append((pid if pid is not None else 'stranger', pid, role, s1, f.box))
                last.append((f, role))
        for key, pid, role, sim, box in keys:
            if self.voter.add(t, key) is None:
                continue
            kind = ('unknown_noface' if key == 'noface' else 'stranger' if key == 'stranger'
                    else 'baby' if role == 'baby' else 'known_adult')
            self.db.add_event(t, kind, pid, role, sim, self.voter.hits(key), box)
            pname = self.db.person_name(pid) if hasattr(self.db, 'person_name') else None
            out.append({'ts': t, 'kind': kind, 'person_id': pid, 'person_name': pname,
                        'role': role, 'sim': sim})
        self.last = last
        if t - self.last_prune > 3600:
            self.db.prune_events(self.cfg['event_keep_s'], t)
            self.last_prune = t
        st = self.stats
        st['runs'] += 1
        st['faces'] += len(faces)
        st['good'] += len(good)
        st['events'] += len(out)
        st['ms_total'] += (time.monotonic() - t0) * 1000
        return out
