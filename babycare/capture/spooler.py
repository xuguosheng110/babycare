"""Resident recording spooler.

* Video: one long-lived ffmpeg reads go2rtc ``pixy_h264`` (RTSP, copy) with
  wall-clock packet timestamps and cuts 2 s MPEG-TS segments on tmpfs; the
  segment list CSV gives each segment's epoch start/end (arrival time).
  Capture time = arrival - ``video_latency_s`` (calibrated with a clap test).
* Audio: chunks spooled by ``babycare.audio.server --spool-dir`` (ALSA
  hardware timestamps -> epoch).
* Clips: ClipPlanner windows; spool files overlapping an open clip are
  hard-linked into the clip work dir so tmpfs retention never races; on
  completion video segments are concatenated (copy) and audio is assembled
  for exactly the video's capture-time span, then muxed to MP4 + JSON.
* Watchdog: no new segment for ``stall_s`` -> restart ffmpeg; outages and
  restarts are recorded in status and in each clip's metadata.
"""
import argparse
from collections import deque
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import wave

from .audio_spool import assemble, list_chunks
from .clips import ClipPlanner, select, video_discontinuities
from .av_config import load_video_latency_s

DEFAULT_LATENCY_S = load_video_latency_s(0.0)  # /etc/babycare/av.json after clap calibration


def parse_segment_csv(path, directory):
    segs = []
    try:
        with open(path) as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return segs
    for line in lines:
        parts = line.split(',')
        if len(parts) != 3:
            continue
        try:
            start, end = float(parts[1]), float(parts[2])
        except ValueError:
            continue
        if start <= 0 or end <= start:          # first segment reports start 0
            continue
        segs.append({'name': parts[0], 'path': os.path.join(directory, parts[0]),
                     'start': start, 'end': end})
    return segs


def segmenter_command(rtsp_url, directory, segment_s=2, list_size=60, ffmpeg='ffmpeg'):
    return [ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'warning',
            '-use_wallclock_as_timestamps', '1', '-rtsp_transport', 'tcp', '-i', rtsp_url,
            '-map', '0:v:0', '-c', 'copy', '-copyts', '-f', 'segment', '-segment_format', 'mpegts',
            '-segment_time', str(segment_s), '-segment_list', os.path.join(directory, 'segments.csv'),
            '-segment_list_type', 'csv', '-segment_list_size', str(list_size),
            '-segment_list_flags', 'live', os.path.join(directory, 'v-%d-%%08d.ts' % int(time.time()))]


def probe_video_codec(path, ffprobe='ffprobe'):
    """Return lowercase video codec name (e.g. 'h264', 'hevc') or None."""
    try:
        r = subprocess.run(
            [ffprobe, '-v', 'error', '-select_streams', 'v:0',
             '-show_entries', 'stream=codec_name', '-of', 'default=nw=1:nk=1', path],
            capture_output=True, text=True, timeout=4)
        if r.returncode == 0:
            return (r.stdout or '').strip().lower() or None
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def mux_command(segment_paths, wav_path, out_path, ffmpeg='ffmpeg', video_tag=None):
    cmd = [ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y',
           '-i', 'concat:' + '|'.join(segment_paths), '-i', wav_path,
           '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy']
    if video_tag:
        cmd += ['-tag:v', video_tag]
    cmd += ['-c:a', 'aac', '-b:a', '64k', '-movflags', '+faststart', out_path]
    return cmd


class Spooler:
    def __init__(self, video_dir, audio_dir, out_dir, rtsp_url='rtsp://127.0.0.1:8554/pixy_h264',
                 video_latency_s=DEFAULT_LATENCY_S, retention_s=40.0, stall_s=8.0, rate=48000,
                 planner=None, on_clip=None, audio_wait_s=3.0):
        self.video_dir, self.audio_dir, self.out_dir = video_dir, audio_dir, out_dir
        self.rtsp_url, self.latency, self.retention, self.stall_s, self.rate = \
            rtsp_url, video_latency_s, retention_s, stall_s, rate
        self.planner = planner or ClipPlanner()
        self.on_clip = on_clip
        self.audio_wait_s = audio_wait_s
        self.lock = threading.Lock()
        self.proc = None
        self.proc_started = None
        self.restarts = 0
        self.outages = []                         # (from_epoch, to_epoch)
        self.last_seg_end = None
        self.last_new_at = None
        self.segments = []
        self.clips = deque(maxlen=200)            # bounded recent finalized metadata
        self.clips_total = 0
        self.workers = []
        os.makedirs(video_dir, exist_ok=True)
        os.makedirs(out_dir, exist_ok=True)

    # ---- video segmenter supervision
    def _start_ffmpeg(self):
        self.proc = subprocess.Popen(segmenter_command(self.rtsp_url, self.video_dir),
                                     stdout=subprocess.DEVNULL, stderr=open(os.path.join(self.video_dir, 'ffmpeg.log'), 'ab'))
        self.proc_started = time.monotonic()
        self.last_new_at = time.monotonic()

    def _watchdog(self):
        if self.proc is None:
            self._start_ffmpeg()
            return
        dead = self.proc.poll() is not None
        stalled = time.monotonic() - self.last_new_at > self.stall_s
        if dead or stalled:
            if not dead:
                self.proc.kill()
            self.proc.wait()
            self.restarts += 1
            self._outage_from = self.last_seg_end
            self._start_ffmpeg()

    # ---- events (capture-time epoch)
    def event_start(self, event_id, t=None):
        with self.lock:
            return self.planner.event_start(time.time() if t is None else t, event_id)

    def event_end(self, t=None, event_id=None):
        with self.lock:
            self.planner.event_end(time.time() if t is None else t, event_id=event_id)

    # ---- main step
    def step(self):
        self._watchdog()
        segs = parse_segment_csv(os.path.join(self.video_dir, 'segments.csv'), self.video_dir)
        segs = [s for s in segs if os.path.exists(s['path'])]
        if segs and (self.last_seg_end is None or segs[-1]['end'] > self.last_seg_end):
            if getattr(self, '_outage_from', None) and segs[-1]['start'] - self._outage_from > 0.25:
                self.outages.append((self._outage_from, self._first_new_start(segs)))
            self._outage_from = None
            self.last_seg_end = segs[-1]['end']
            self.last_new_at = time.monotonic()
        self.segments = segs
        # capture-time "now" that video has reached
        video_now = (self.last_seg_end or 0) - self.latency
        with self.lock:
            rng = self.planner.wanted_range()
            if rng:
                self._link(rng)
            done = self.planner.tick(video_now)
        self.workers = [t for t in self.workers if t.is_alive()]
        for c in done:
            self._link((c.start, c.end), clip=c)
            t = threading.Thread(target=self._finalize, args=(c,), daemon=True)
            t.start()
            self.workers.append(t)
        self._prune(segs)

    def _first_new_start(self, segs):
        for s in segs:
            if s['start'] >= (self._outage_from or 0):
                return s['start']
        return segs[-1]['start']

    def _workdir(self, clip):
        d = os.path.join(self.out_dir, '.work-' + clip.name)
        os.makedirs(d, exist_ok=True)
        return d

    def _link(self, rng, clip=None):
        clip = clip or self.planner.open
        start, end = rng
        end = float('inf') if end is None else end
        d = self._workdir(clip)
        lat = self.latency
        for s in self.segments:
            if s['end'] - lat > start - 2.5 and s['start'] - lat < end:
                self._hardlink(s['path'], d)
        for c in list_chunks(self.audio_dir, self.rate) if os.path.isdir(self.audio_dir) else []:
            if c['end'] > start - 2.5 and c['start'] < end:
                self._hardlink(c['path'], d)
        meta = os.path.join(d, 'segments.json')
        known = {}
        if os.path.exists(meta):
            known = {s['name']: s for s in json.load(open(meta))}
        for s in self.segments:
            if os.path.exists(os.path.join(d, s['name'])):
                known[s['name']] = s
        with open(meta, 'w') as f:
            json.dump(sorted(known.values(), key=lambda s: s['start']), f)

    @staticmethod
    def _hardlink(src, d):
        dst = os.path.join(d, os.path.basename(src))
        if not os.path.exists(dst):
            try:
                os.link(src, dst)
            except FileNotFoundError:
                pass
            except OSError:
                shutil.copy2(src, dst)

    def _prune(self, segs):
        cutoff = time.time() - self.retention
        for s in segs:
            if s['end'] < cutoff:
                try:
                    os.unlink(s['path'])
                except FileNotFoundError:
                    pass

    def _finalize(self, clip):
        d = self._workdir(clip)
        segs = json.load(open(os.path.join(d, 'segments.json')))
        lat = self.latency
        segs = [dict(s, path=os.path.join(d, s['name'])) for s in segs]
        segs = [s for s in segs if s['end'] - lat > clip.start and s['start'] - lat < clip.end]
        meta = {'clip': clip.name, 'event_ids': clip.event_ids, 'part': clip.part,
                'requested': [clip.start, clip.end], 'video_latency_s': lat,
                'pre_roll_s': self.planner.pre, 'post_roll_s': self.planner.post,
                'max_s': self.planner.max, 'spooler_restarts': self.restarts}
        if not segs:
            meta['error'] = 'no_video'
            self._write_meta(clip, meta)
            return
        v0, v1 = segs[0]['start'] - lat, segs[-1]['end'] - lat
        # Audio is spooled in ~1 s chunks: wait (bounded) for the chunk that
        # covers the clip tail, then link whatever exists.
        deadline = time.monotonic() + self.audio_wait_s
        while time.monotonic() < deadline:
            avail = list_chunks(self.audio_dir, self.rate) if os.path.isdir(self.audio_dir) else []
            if avail and avail[-1]['end'] >= v1:
                break
            time.sleep(0.2)
        for c in list_chunks(self.audio_dir, self.rate) if os.path.isdir(self.audio_dir) else []:
            if c['end'] > v0 and c['start'] < v1:
                self._hardlink(c['path'], d)
        chunks = list_chunks(d, self.rate)
        pcm, gaps = assemble(chunks, v0, v1, self.rate)
        wav_path = os.path.join(d, 'audio.wav')
        with wave.open(wav_path, 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self.rate)
            w.writeframes(pcm)
        out = os.path.join(self.out_dir, clip.name + '.mp4')
        codec = probe_video_codec(segs[0]['path'])
        vtag = 'hvc1' if codec in ('hevc', 'h265') else None
        rc = subprocess.call(mux_command([s['path'] for s in segs], wav_path, out, video_tag=vtag))
        meta.update({'file': os.path.basename(out), 'mux_rc': rc,
                     'actual': [v0, v1], 'duration_s': round(v1 - v0, 3),
                     'pre_roll_actual_s': round(min(clip.start + self.planner.pre, clip.end) - v0, 3) if clip.part == 1 else 0.0,
                     'segments': len(segs),
                     'video_discontinuities': video_discontinuities(segs),
                     'audio_gaps': [(round(a, 3), round(b, 3)) for a, b in gaps],
                     'audio_gap_total_s': round(sum(b for _, b in gaps), 3)})
        self._write_meta(clip, meta)
        if rc == 0:
            shutil.rmtree(d, ignore_errors=True)

    def _write_meta(self, clip, meta):
        with open(os.path.join(self.out_dir, clip.name + '.json'), 'w') as f:
            json.dump(meta, f, indent=1)
        with self.lock:
            self.clips.append(meta)
            self.clips_total += 1
        if self.on_clip:
            self.on_clip(meta)

    def status(self):
        return {'restarts': self.restarts, 'outages': self.outages,
                'last_segment_end': self.last_seg_end, 'segments_on_tmpfs': len(self.segments),
                'clips': self.clips_total, 'open_clip': repr(self.planner.open)}

    def stop(self):
        for t in self.workers:
            t.join(60)
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGINT)
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--video-dir', default='/dev/shm/babycare/video')
    p.add_argument('--audio-dir', default='/dev/shm/babycare/audio')
    p.add_argument('--out-dir', required=True)
    p.add_argument('--rtsp', default='rtsp://127.0.0.1:8554/pixy_h264')
    p.add_argument('--latency', type=float, default=None,
                    help='video pipeline latency; default from /etc/babycare/av.json')
    p.add_argument('--seconds', type=float, default=120)
    p.add_argument('--schedule', default='', help='test events "start:end,..." in seconds from launch')
    p.add_argument('--max-clip', type=float, default=600.0)
    a = p.parse_args(argv)
    latency = DEFAULT_LATENCY_S if a.latency is None else a.latency
    sp = Spooler(a.video_dir, a.audio_dir, a.out_dir, a.rtsp, latency,
                 planner=ClipPlanner(max_s=a.max_clip))
    t0 = time.time()
    plan = []
    for i, item in enumerate(x for x in a.schedule.split(',') if x):
        s, e = (float(v) for v in item.split(':'))
        plan.append(['start', t0 + s, 'ev%02d' % (i + 1)])
        plan.append(['end', t0 + e, None])
    plan.sort(key=lambda x: x[1])
    try:
        while time.time() - t0 < a.seconds:
            now = time.time()
            while plan and plan[0][1] <= now:
                kind, t, eid = plan.pop(0)
                (sp.event_start(eid, t) if kind == 'start' else sp.event_end(t))
            sp.step()
            time.sleep(0.5)
    finally:
        sp.stop()
        print(json.dumps(sp.status()))
    return 0


if __name__ == '__main__':
    sys.exit(main())
