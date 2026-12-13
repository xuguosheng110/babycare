"""Recorder command: video from go2rtc RTSP (copied, no re-encode) + audio
from the capture service UNIX socket (raw s16le -> AAC)."""
import argparse
import shlex
import subprocess
import sys


def build_command(out_path, duration_s=None, rtsp_url='rtsp://127.0.0.1:8554/pixy_h264',
                  audio_socket='/run/babycare/audio.sock', rate=48000, channels=1,
                  audio_bitrate='64k', ffmpeg='ffmpeg'):
    cmd = [ffmpeg, '-hide_banner', '-nostdin', '-loglevel', 'warning', '-y',
           '-rtsp_transport', 'tcp', '-thread_queue_size', '512', '-i', rtsp_url,
           '-thread_queue_size', '1024', '-f', 's16le', '-ar', str(rate), '-ac', str(channels),
           '-i', 'unix:' + audio_socket,
           '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy',
           '-c:a', 'aac', '-b:a', audio_bitrate]
    if duration_s:
        cmd += ['-t', str(duration_s)]
    cmd += ['-movflags', '+faststart', out_path]
    return cmd


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('out')
    p.add_argument('--seconds', type=float)
    p.add_argument('--rtsp', default='rtsp://127.0.0.1:8554/pixy_h264')
    p.add_argument('--audio-socket', default='/run/babycare/audio.sock')
    p.add_argument('--dry-run', action='store_true')
    a = p.parse_args(argv)
    cmd = build_command(a.out, a.seconds, a.rtsp, a.audio_socket)
    if a.dry_run:
        print(shlex.join(cmd))
        return 0
    return subprocess.call(cmd)


if __name__ == '__main__':
    sys.exit(main())
