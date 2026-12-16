"""Gate runner: live (go2rtc frames -> gate -> spooler/intervals/snapshots)
or replay (read-only video file -> gate -> intervals in a scratch DB).

Replay never writes next to the source: the file is opened read-only by
ffmpeg and all outputs go to ``--out``.
"""
import argparse
from collections import deque
import json
import logging
import os
import subprocess
import sys
import time
import urllib.request

import numpy as np

from . import intervals
from .motion import small_gray, roi_mask, motion_score
from .state import Gate, GateConfig, Obs
from .perception import load_perception_config
from babycare.capture.av_config import load_video_latency_s

FPS = 3.0
log = logging.getLogger('babycare.gate.run')


def gate_config(pcfg):
    g = pcfg.get('gate', {}) if pcfg.get('enabled') else {}
    fields = GateConfig.__dataclass_fields__
    cfg = GateConfig(**{k: v for k, v in g.items() if k in fields})
    if not pcfg.get('enabled'):
        cfg.stuck_enabled = False
    return cfg


def build_perception(pcfg):
    """Perception layer or None (disabled -> v1 behaviour). Pose load failure
    is logged; fail_open keeps detection working without pose verification."""
    if not pcfg.get('enabled'):
        return None
    from .perception import Perception
    pose_fn = None
    if pcfg['pose'].get('enabled', True):
        try:
            from .pose import load_pose
            pose_fn = load_pose(pcfg['pose'])
        except Exception:
            log.exception('pose model unavailable (fail_open=%s)', pcfg['pose'].get('fail_open', True))
    return Perception(pcfg, pose_fn)


class Observer:
    def __init__(self, detect, healthy, perception=None):
        self.detect, self.healthy = detect, healthy
        self.perception = perception
        self.prev = None
        self.infer_ms = deque(maxlen=200)

    def observe(self, t, frame):
        ok = self.healthy(frame)
        boxes = []
        if ok:
            t0 = time.monotonic()
            boxes, _ = self.detect(frame)
            self.infer_ms.append((time.monotonic() - t0) * 1000)
        if self.perception is not None:
            return self.perception.observe(t, frame, ok, boxes)
        sg = small_gray(frame)
        h, w = frame.shape[:2]
        m = motion_score(self.prev, sg, roi_mask(boxes, w, h)) if ok else 0.0
        self.prev = sg if ok else None
        h, w = frame.shape[:2]
        bx = tuple(tuple(float(v) for v in b[:4]) for b in boxes)
        return Obs(t, ok, len(boxes), m, bx, (w, h))


def replay_frames(path, fps=FPS, width=1280, height=720):
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-i', path, '-map', '0:v:0', '-an',
           '-vf', 'fps=%g,scale=%d:%d' % (fps, width, height), '-pix_fmt', 'bgr24', '-f', 'rawvideo', 'pipe:1']
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n = width * height * 3
    i = 0
    while True:
        buf = p.stdout.read(n)
        if len(buf) < n:
            break
        yield i / fps, np.frombuffer(buf, np.uint8).reshape(height, width, 3)
        i += 1
    p.wait()


def replay(args, detect, healthy):
    os.makedirs(args.out, exist_ok=True)
    db = intervals.connect(os.path.join(args.out, 'replay.sqlite'))
    obs_log = open(os.path.join(args.out, 'observations.jsonl'), 'w')
    summary = []
    t_base = 0.0
    pcfg = load_perception_config(args.perception_config)
    gate = Gate(cfg=gate_config(pcfg), id_prefix='replay')
    obsr = Observer(detect, healthy, build_perception(pcfg))
    started = time.monotonic()
    frames = 0
    for path in args.replay:
        last = 0.0
        for rel, frame in replay_frames(path):
            t = t_base + rel
            o = obsr.observe(t, frame)
            frames += 1
            obs_log.write(json.dumps({'t': round(t, 3), 'h': o.healthy, 'p': o.persons, 'm': round(o.motion, 4),
                                      'rp': o.raw_persons, 'l': o.luma and round(o.luma, 1),
                                      'd': o.max_disp and round(o.max_disp, 3)}) + '\n')
            acts = gate.update(o)
            intervals.apply(db, acts)
            summary += [a for a in acts if a[0] != 'snapshot']
            last = rel
        t_base += last + 1 / FPS
    intervals.close_open(db, t_base)
    db.commit()
    res = {'files': len(args.replay), 'frames': frames, 'media_s': round(t_base, 1),
           'wall_s': round(time.monotonic() - started, 1),
           'infer_ms_p50': float(np.percentile(obsr.infer_ms, 50)) if obsr.infer_ms else None,
           'infer_ms_p95': float(np.percentile(obsr.infer_ms, 95)) if obsr.infer_ms else None,
           'totals_s': {k: round(v, 1) for k, v in intervals.totals(db).items()},
           'transitions': [(a[1], a[2], round(a[3], 1)) for a in summary if a[0] == 'transition'],
           'events': sum(1 for a in summary if a[0] == 'event_start')}
    with open(os.path.join(args.out, 'replay-summary.json'), 'w') as f:
        json.dump(res, f, indent=1)
    print(json.dumps(res))


def fetch_frame(url, timeout=2.0):
    import cv2
    with urllib.request.urlopen(url, timeout=timeout) as r:
        data = r.read()
    return data, cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


class _RtspFrameReader:
    """Persistent low-delay 3 fps RTSP frame reader so babycare-gate never stalls
    on go2rtc's 2-second HTTP JPEG GOP wait (~0.5 fps). Falls back transparently
    to HTTP ``fetch_frame`` whenever RTSP is warming up or unavailable."""

    def __init__(self, rtsp_url, http_url, fps=3):
        from ..live_stream import LiveStreamHub
        self.http_url = http_url
        self.hub = LiveStreamHub(rtsp_url=rtsp_url, fps=fps, idle_stop_s=30.0) if rtsp_url else None
        if self.hub is not None:
            with self.hub._cond:
                self.hub._viewers = 1
                self.hub._last_viewer_ts = time.monotonic()
                self.hub._ensure_worker()

    def read(self):
        import cv2
        if self.hub is not None:
            jpg = self.hub.latest_frame(max_age_s=2.5)
            if jpg:
                img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
                if img is not None:
                    return jpg, img
        return fetch_frame(self.http_url)

    def close(self):
        if self.hub is not None:
            self.hub.close()


def live(args, detect, healthy):
    from ..capture.spooler import Spooler
    from ..capture.clips import ClipPlanner
    from ..analytics.event_log import StructuredEventLogger
    from .cry_monitor import CryMonitor, load_cry_config
    os.makedirs(args.out, exist_ok=True)
    snapdir = os.path.join(args.out, 'snapshots')
    os.makedirs(snapdir, exist_ok=True)
    db = intervals.connect(os.path.join(args.out, 'babycare.sqlite'))
    evlog = StructuredEventLogger(db, log_dir=os.path.join(args.out, 'logs'))
    evlog.emit('system', 'gate_start', source='system', payload={'rtsp': args.rtsp, 'audio_rate': args.audio_rate})
    sp = Spooler(args.video_dir, args.audio_dir, os.path.join(args.out, 'clips'),
                 rtsp_url=args.rtsp, video_latency_s=args.latency, rate=args.audio_rate,
                 planner=ClipPlanner())
    pcfg = load_perception_config(args.perception_config)
    gate = Gate(cfg=gate_config(pcfg))
    obsr = Observer(detect, healthy, build_perception(pcfg))
    log.info('perception enabled=%s pose=%s', pcfg.get('enabled'),
             bool(obsr.perception and obsr.perception.pose_fn))
    # Face plugin: default OFF; missing faceid.json -> never imported.
    face = None
    face_status_path = '/run/babycare/face-status.json'
    last_face_seen = {'person_name': None, 'role': None, 'sim': None, 'ts': None}
    last_face_hb = 0.0

    def _write_face_status(ts_now):
        try:
            tmp_f = face_status_path + '.tmp'
            with open(tmp_f, 'w', encoding='utf-8') as ff:
                json.dump({
                    'ts': ts_now,
                    'enabled': face is not None,
                    'last_person': last_face_seen['person_name'],
                    'last_role': last_face_seen['role'],
                    'last_sim': round(float(last_face_seen['sim']), 3) if last_face_seen['sim'] is not None else None,
                    'last_seen_ts': last_face_seen['ts'],
                    'stats': dict(face.stats) if face is not None else None,
                }, ff, ensure_ascii=False)
            os.replace(tmp_f, face_status_path)
        except OSError:
            pass

    if os.path.exists(args.faceid_config or '/etc/babycare/faceid.json'):
        from ..plugins.faceid import load_faceid_config, build_faceid
        face = build_faceid(load_faceid_config(args.faceid_config))
        log.info('faceid enabled=%s', face is not None)
    _write_face_status(time.time())

    # Optional zero-ROS2 DOSOD open-vocabulary prop-detection supplement (default OFF; fail-open).
    dosod = None
    dosod_status_path = '/run/babycare/dosod-status.json'
    last_dosod_hb = 0.0

    def _write_dosod_status(ts_now):
        try:
            tmp_d = dosod_status_path + '.tmp'
            payload = dosod.status_snapshot(ts_now) if dosod is not None else {'ts': ts_now, 'enabled': False}
            with open(tmp_d, 'w', encoding='utf-8') as df:
                json.dump(payload, df, ensure_ascii=False)
            os.replace(tmp_d, dosod_status_path)
        except OSError:
            pass

    if os.path.exists(args.dosod_config or '/etc/babycare/dosod.json'):
        from ..plugins.dosod import load_dosod_config, build_dosod
        dosod = build_dosod(load_dosod_config(args.dosod_config))
        log.info('dosod enabled=%s', dosod is not None)
    _write_dosod_status(time.time())
    url = pcfg.get('frame_url') or 'http://127.0.0.1:1984/api/frame.jpeg?src=pixy'
    rtsp_sub = pcfg.get('frame_rtsp') or 'rtsp://127.0.0.1:8554/ipc_sub'
    frame_reader = _RtspFrameReader(rtsp_sub, url, fps=int(FPS))
    cry_cfg = load_cry_config(args.cry_config)
    if args.cry is False:
        cry_cfg['enabled'] = False
    elif args.cry is True:
        cry_cfg['enabled'] = True
    cry_q = []

    def on_cry(action):
        cry_q.append(action)

    cry = CryMonitor(cry_cfg, on_action=on_cry)
    cry.start()
    from .sleep_fsm import SleepFSM, load_sleep_config
    from .action_events import ActionTracker, load_action_config
    from .interactions import CaregiverInteractionTracker
    from ..profiles import CameraShiftDetector
    from ..ptz_guard import PtzAutoRecenter, load_ptz_config
    sleep_cfg = load_sleep_config(args.sleep_config)
    if args.sleep is False:
        sleep_cfg['enabled'] = False
    elif args.sleep is True:
        sleep_cfg['enabled'] = True
    sleep = SleepFSM(sleep_cfg)
    act_cfg = load_action_config(args.action_config)
    if args.action is False:
        act_cfg['enabled'] = False
    elif args.action is True:
        act_cfg['enabled'] = True
    actions = ActionTracker(act_cfg)
    interactions = CaregiverInteractionTracker()
    ptz_cfg = load_ptz_config()
    ptz_recenter = PtzAutoRecenter(ptz_cfg)
    shift_det = CameraShiftDetector(corr_threshold=0.72, required_hits=5)
    ref_path = ptz_cfg.get('ref_frame_path', '/var/lib/babycare/camera-ref.jpg')
    shift_status_path = ptz_cfg.get('shift_status_path', '/run/babycare/camera-shift.json')
    overlay_status_path = '/run/babycare/overlay-state.json'
    ref_mtime = 0.0
    last_shift_check = 0.0
    shifted_since = None

    def _maybe_reload_ref():
        nonlocal ref_mtime, shifted_since
        if not ref_path or not os.path.isfile(ref_path):
            return False
        try:
            mt = os.path.getmtime(ref_path)
            if mt != ref_mtime:
                import cv2
                ref_img = cv2.imread(ref_path)
                if ref_img is not None and shift_det.set_reference(ref_img):
                    ref_mtime = mt
                    shifted_since = None
                    log.info('Loaded camera reference frame from %s', ref_path)
            return shift_det.reference is not None
        except Exception:
            return False

    _maybe_reload_ref()
    # --seconds 0 (or negative) means run forever (systemd service).
    t_end = None if args.seconds <= 0 else time.time() + args.seconds
    stats = {'frames': 0, 'fetch_fail': 0}
    next_t = time.time()
    try:
        while t_end is None or time.time() < t_end:
            t = time.time()
            try:
                jpg, frame = frame_reader.read()
            except Exception:
                stats['fetch_fail'] += 1
                jpg, frame = None, None
            if frame is not None:
                o = obsr.observe(t, frame)
                if t - last_shift_check >= 3.0:
                    last_shift_check = t
                    if _maybe_reload_ref() and o.persons == 0:
                        is_shifted, corr = shift_det.check(frame)
                        if is_shifted:
                            if shifted_since is None:
                                shifted_since = t
                            rec_res = ptz_recenter.maybe_recenter(True, t)
                            if rec_res.get('attempted') and rec_res.get('ok'):
                                evlog.emit('camera', 'ptz_auto_recenter', t, source='ptz_guard',
                                           payload={'corr': corr, 'count': ptz_recenter.recenter_count})
                        else:
                            shifted_since = None
                        try:
                            tmp_s = shift_status_path + '.tmp'
                            with open(tmp_s, 'w', encoding='utf-8') as sf:
                                json.dump({
                                    'ts': t, 'has_reference': True, 'shifted': bool(is_shifted),
                                    'shifted_since': shifted_since, 'corr': corr,
                                    'recenter_count': ptz_recenter.recenter_count,
                                }, sf)
                            os.replace(tmp_s, shift_status_path)
                        except OSError:
                            pass
                if face is not None and o.persons:
                    try:
                        face_events = face.process(t, frame, o.boxes)
                        if face_events:
                            for fe in face_events:
                                if fe.get('person_name'):
                                    last_face_seen = {
                                        'person_name': fe.get('person_name'),
                                        'role': fe.get('role'),
                                        'sim': fe.get('sim'),
                                        'ts': fe.get('ts', t),
                                    }
                            _write_face_status(t)
                            last_face_hb = t
                            iacts = interactions.on_face_events(t, face_events)
                            intervals.interaction_apply(db, iacts)
                            for ia in iacts:
                                if ia[0] == 'interaction_start':
                                    s = ia[1]
                                    evlog.emit('caregiver', 'visit_start', s['start_ts'], source='auto_face',
                                               subject=s['person_name'],
                                               payload={'role': s['role'], 'kind': s['kind'],
                                                        'cry_response_latency_s': s['cry_response_latency_s']})
                    except Exception:
                        log.exception('faceid process failed')
                if t - last_face_hb >= 15.0:
                    last_face_hb = t
                    _write_face_status(t)
            else:
                o = Obs(t, False)
            stats['frames'] += 1
            acts = gate.update(o)
            if frame is not None and dosod is not None:
                try:
                    prop_evs = dosod.process(
                        t, frame, o.boxes,
                        person_tracks=o.tracks,
                        sleep_roi=sleep_cfg.get('sleep_roi'),
                        cry_open=bool(cry.stats.get('open')),
                        motion=float(o.motion or 0.0),
                        gate_state=gate.state,
                    )
                    for pe in prop_evs:
                        evlog.emit('prop', pe['group'], pe['ts'], source='auto_dosod',
                                   subject=pe['label_zh'], payload=pe)
                    if prop_evs or (t - last_dosod_hb >= 15.0):
                        last_dosod_hb = t
                        _write_dosod_status(t)
                except Exception:
                    log.exception('dosod process failed')
            for a in acts:
                if a[0] == 'event_start':
                    sp.event_start(a[1], a[2] - args.latency_detect)
                elif a[0] == 'event_end':
                    sp.event_end(a[2], event_id=a[1])
                elif a[0] == 'transition':
                    _, old_s, new_s, ts = a
                    evlog.emit('presence', 'gate_transition', ts, source='auto_vision',
                               payload={'from': old_s, 'to': new_s})
                    aacts = actions.on_gate_transition(old_s, new_s, ts)
                    intervals.action_apply(db, aacts)
                    for aa in aacts:
                        if aa[0] == 'action_start':
                            evlog.emit('away', aa[1], aa[3], source='auto_vision', duration_s=aa[5],
                                       payload={'event_id': aa[2]})
            for state, ts in intervals.apply(db, acts):
                if jpg:
                    path = os.path.join(snapdir, '%d-%s.jpg' % (int(ts), state))
                    with open(path, 'wb') as f:
                        f.write(jpg)
                    intervals.add_snapshot(db, ts, state, os.path.relpath(path, args.out))
            # Drain cry actions (k-of-n only; may start/stop independent clips).
            while cry_q:
                a = cry_q.pop(0)
                if a[0] == 'cry_start':
                    _, eid, ts, score = a
                    intervals.cry_start(db, eid, ts, score)
                    evlog.emit('cry', 'cry_start', ts, source='auto_audio', subject='baby',
                               payload={'event_id': eid, 'score': round(float(score or 0.0), 3)})
                    sleep.on_cry_start(ts)
                    interactions.on_cry_start(ts)
                    if cry_cfg.get('record_on_cry', True):
                        sp.event_start(eid, ts)
                elif a[0] == 'cry_end':
                    _, eid, t0, t1 = a
                    intervals.cry_end(db, eid, t1)
                    evlog.emit('cry', 'cry_end', t1, source='auto_audio', subject='baby',
                               duration_s=(t1 - t0), payload={'event_id': eid})
                    sleep.on_cry_end(t1)
                    interactions.on_cry_end(t1)
                    if cry_cfg.get('record_on_cry', True):
                        sp.event_end(t1, event_id=eid)
                elif a[0] == 'sound_scene':
                    ev = a[1]
                    evlog.emit('sound', ev.get('scene', 'unknown'), ev.get('ts', t),
                               source='auto_audio', subject=ev.get('top_zh') or ev.get('zh') or '',
                               payload=ev)
            sacts = sleep.update(t, gate.state, o)
            if sacts:
                intervals.sleep_apply(db, sacts)
                for sa in sacts:
                    if sa[0] == 'sleep_transition':
                        evlog.emit('sleep', 'sleep_transition', sa[3], source='auto_vision', subject='baby',
                                   payload={'from': sa[1], 'to': sa[2]})
            tacts = actions.tick(t, gate.state, healthy=o.healthy)
            if tacts:
                intervals.action_apply(db, tacts)
                for ta in tacts:
                    if ta[0] == 'action_start':
                        evlog.emit('away', ta[1], ta[3], source='auto_vision', payload={'event_id': ta[2]})
            iends = interactions.tick(
                t, gate.state,
                persons=o.persons,
                boxes=o.boxes,
                frame_wh=o.frame_wh,
                sleep_roi=sleep_cfg.get('sleep_roi'),
            )
            if iends:
                intervals.interaction_apply(db, iends)
                for ie in iends:
                    if ie[0] == 'interaction_end':
                        evlog.emit('caregiver', 'visit_end', ie[4], source='auto_face', subject=ie[2],
                                   duration_s=(ie[4] - ie[3]), payload={'person_id': ie[1], 'role': ie[2]})
            sp.step()
            # Publish lightweight live AI overlay state for zero-CPU client SVG boxes on 8088
            try:
                f_boxes = []
                if face is not None and getattr(face, 'last', None):
                    for fl_face, fl_role in face.last:
                        f_boxes.append({
                            'box': [round(float(v), 1) for v in fl_face.box],
                            'role': fl_role,
                            'score': round(float((fl_face.quality or {}).get('score', fl_face.score)), 2),
                        })
                tmp_ov = overlay_status_path + '.tmp'
                with open(tmp_ov, 'w', encoding='utf-8') as of:
                    json.dump({
                        'ts': t,
                        'frame_wh': list(o.frame_wh) if o.frame_wh else [640, 360],
                        'gate_state': gate.state,
                        'sleep_state': sleep.state,
                        'motion': round(float(o.motion or 0.0), 4),
                        'persons': int(o.persons or 0),
                        'boxes': [[round(float(v), 1) for v in b[:4]] for b in (o.boxes or ())],
                        'tracks': list(o.tracks or ()),
                        'sleep_roi': sleep_cfg.get('sleep_roi'),
                        'faces': f_boxes,
                        'props': list(dosod.last_dets) if dosod is not None else [],
                    }, of)
                os.replace(tmp_ov, overlay_status_path)
            except OSError:
                pass
            now = time.time()
            next_t = now + 1 / FPS if next_t < now - 1.0 else next_t + 1 / FPS
            time.sleep(max(0, next_t - now))
    finally:
        frame_reader.close()
        cry.stop()
        while cry_q:
            a = cry_q.pop(0)
            if a[0] == 'cry_end':
                intervals.cry_end(db, a[1], a[3])
                if cry_cfg.get('record_on_cry', True):
                    sp.event_end(a[3], event_id=a[1])
        sp.stop()
        intervals.interaction_apply(db, interactions.close_all(time.time()))
        evlog.emit('system', 'gate_stop', source='system', payload={'frames': stats['frames']})
        intervals.close_open(db, time.time())
        db.commit()
        if obsr.perception is not None:
            stats.update(perception=obsr.perception.stats, stuck_events=gate.stuck_events)
        stats.update(spooler=sp.status(), state=gate.state, cry=cry.stats,
                     sleep=sleep.state, sleep_stats=sleep.stats, action=actions.stats,
                     interactions=interactions.stats,
                     infer_ms_p50=float(np.percentile(obsr.infer_ms, 50)) if obsr.infer_ms else None)
        print(json.dumps(stats))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', required=True)
    p.add_argument('--replay', nargs='*')
    p.add_argument('--seconds', type=float, default=0,
                    help='live duration; 0 = forever (service mode)')
    p.add_argument('--video-dir', default='/dev/shm/babycare/video')
    p.add_argument('--audio-dir', default='/dev/shm/babycare/audio')
    p.add_argument('--rtsp', default='rtsp://127.0.0.1:8554/pixy_h264',
                   help='go2rtc RTSP recording stream (e.g. ipc_main or pixy_h264)')
    p.add_argument('--audio-rate', type=int, default=48000,
                   help='PCM sample rate spooled by babycare-audio (48000 for PIXY, 16000 for IPC)')
    p.add_argument('--latency', type=float, default=None,
                    help='video pipeline latency; default from /etc/babycare/av.json')
    p.add_argument('--latency-detect', type=float, default=0.0)
    p.add_argument('--settings', help='JSON detector settings (default: validated YOLO26M paths)')
    p.add_argument('--cry-config', default=None, help='path to cry.json (default /etc/babycare/cry.json)')
    p.add_argument('--cry', dest='cry', action='store_true', default=None,
                    help='force-enable online YAMNet cry (overrides cry.json enabled)')
    p.add_argument('--no-cry', dest='cry', action='store_false',
                    help='force-disable online YAMNet cry')
    p.add_argument('--sleep-config', default=None)
    p.add_argument('--sleep', dest='sleep', action='store_true', default=None)
    p.add_argument('--no-sleep', dest='sleep', action='store_false')
    p.add_argument('--faceid-config', default=None,
                   help='faceid.json (default /etc/babycare/faceid.json; missing/disabled -> plugin off)')
    p.add_argument('--dosod-config', default=None,
                   help='dosod.json (default /etc/babycare/dosod.json; missing/disabled -> plugin off)')
    p.add_argument('--perception-config', default=None,
                   help='perception.json (default /etc/babycare/perception.json; missing -> v1 behaviour)')
    p.add_argument('--action-config', default=None)
    p.add_argument('--action', dest='action', action='store_true', default=None)
    p.add_argument('--no-action', dest='action', action='store_false')
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format='%(asctime)s %(name)s %(levelname)s %(message)s')
    logging.getLogger('babycare').setLevel(logging.INFO)
    if a.latency is None:
        a.latency = load_video_latency_s(0.0)
    from .detect import load_bpu, default_settings
    settings = json.load(open(a.settings)) if a.settings else default_settings()
    detect, healthy = load_bpu(settings)
    if a.replay:
        replay(a, detect, healthy)
    else:
        live(a, detect, healthy)
    return 0


if __name__ == '__main__':
    sys.exit(main())
