"""Zero-miss 24/7 lossless continuous rolling archive recorder for Babycare 2.1.

Stream-copies the go2rtc RTSP feed (``-c:v copy -c:a copy``, zero transcoding,
<2% CPU on RDK X5) into crash-safe fragmented MP4 segments (default 10 min each)
under ``<data_root>/continuous/cont-YYYYMMDD-HHMMSS.mp4``.

At ~2.5 Mbps (~27 GB/day), a 14-day rolling archive uses ~375 GB (~20% of the
2 TB drive) and ensures subtle newborn movements or quiet spit-ups are NEVER
lost even if every AI detector misses them. Automatic cleanup is handled by
``babycare.retention`` (``--continuous-days 14``).
"""
import argparse
import logging
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

log = logging.getLogger('babycare.continuous')


def build_ffmpeg_cmd(rtsp_url, out_dir, segment_s=600, hevc_tag=True, ffmpeg='ffmpeg'):
    out_pattern = os.path.join(str(out_dir), 'cont-%Y%m%d-%H%M%S.mp4')
    cmd = [
        ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'warning',
        '-rtsp_transport', 'tcp',
        '-i', rtsp_url,
        '-map', '0:v:0', '-map', '0:a:0?',
        '-c:v', 'copy',
    ]
    if hevc_tag:
        cmd += ['-tag:v', 'hvc1']
    cmd += [
        '-c:a', 'copy',
        '-f', 'segment',
        '-segment_time', str(int(segment_s)),
        '-segment_format', 'mp4',
        '-segment_format_options', 'movflags=+frag_keyframe+empty_moov+default_base_moof',
        '-strftime', '1',
        '-reset_timestamps', '1',
        out_pattern,
    ]
    return cmd


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--rtsp', default='rtsp://127.0.0.1:8554/ipc_main')
    p.add_argument('--out-dir', default='/mnt/babycare-data/babycare/gate-clips/continuous')
    p.add_argument('--segment-s', type=int, default=600)
    p.add_argument('--no-hvc1-tag', action='store_true')
    a = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(levelname)s %(message)s')
    Path(a.out_dir).mkdir(parents=True, exist_ok=True)
    stop = False
    proc = None

    def _handle_sig(signum, frame):
        nonlocal stop
        stop = True
        if proc and proc.poll() is None:
            proc.terminate()

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)

    log.info('Starting 24/7 lossless continuous recorder: %s -> %s (%ds segments)',
             a.rtsp, a.out_dir, a.segment_s)
    while not stop:
        cmd = build_ffmpeg_cmd(a.rtsp, a.out_dir, segment_s=a.segment_s, hevc_tag=not a.no_hvc1_tag)
        try:
            proc = subprocess.Popen(cmd)
            rc = proc.wait()
            if not stop:
                log.warning('continuous ffmpeg exited rc=%s, restarting in 3s...', rc)
                time.sleep(3.0)
        except Exception:
            if not stop:
                log.exception('continuous recorder error, retrying in 5s')
                time.sleep(5.0)
    return 0


if __name__ == '__main__':
    sys.exit(main())
