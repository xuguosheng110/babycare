"""Input-specific FFmpeg arguments; no shell evaluation, credentials from environment."""
import os
from pathlib import Path
from urllib.parse import urlsplit
from typing import Protocol
from .credentials import rtsp_uri


class InputAdapter(Protocol):
    def args(self, config) -> list[str]: ...
    def maps(self) -> list[str]: ...


class Synthetic:
    def args(self, c):
        return ["-re", "-f", "lavfi", "-i", f"testsrc2=size={c.width}x{c.height}:rate={c.fps}",
                "-re", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"]

    def maps(self):
        return ["-map", "0:v:0", "-map", "1:a:0"]


class USB:
    def args(self, c):
        if not Path(c.video_device).exists():
            raise ValueError("USB video device missing")
        a = ["-thread_queue_size", "256", "-f", "v4l2", "-input_format", c.input_format,
             "-video_size", f"{c.width}x{c.height}", "-framerate", str(c.input_fps or c.fps), "-i", c.video_device]
        if c.audio_device:
            a += ["-thread_queue_size", "256", "-f", "alsa", "-sample_rate", "48000",
                  "-channels", str(c.audio_channels), "-i", c.audio_device]
        return a

    def maps(self):
        return ["-map", "0:v:0"]


class RTSP:
    def args(self, c):
        uri = (rtsp_uri(c.rtsp_credentials_file, c.rtsp_path) if c.rtsp_credentials_file
               else os.environ.get(c.rtsp_env, ""))
        if urlsplit(uri).scheme != "rtsp" or not urlsplit(uri).hostname:
            raise ValueError("Set the RTSP credential environment variable")
        # FFmpeg 4.4 and 8 use different RTSP timeout options; the recorder's
        # progress watchdog bounds both startup and socket stalls externally.
        return ["-rtsp_transport", "tcp", "-i", uri]

    def maps(self):
        return ["-map", "0:v:0", "-map", "0:a:0?"]


class Replay:
    def args(self, c):
        path = Path(c.replay_path).resolve()
        if not path.is_file():
            raise ValueError("Replay file missing")
        return ["-re", "-i", str(path)]

    def maps(self):
        return ["-map", "0:v:0", "-map", "0:a:0?"]


ADAPTERS = {"usb": USB, "rtsp": RTSP, "replay": Replay, "synthetic": Synthetic}


def record_command(c, run_dir, seconds):
    adapter = ADAPTERS[c.source]()
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "warning", "-n",
               "-progress", "pipe:1", "-stats_period", "0.5"]
    command += adapter.args(c) + adapter.maps()
    if c.source == "usb" and c.audio_device:
        command += ["-map", "1:a:0"]
    if seconds is not None:
        command += ["-t", str(seconds)]
    if c.source == "usb" and c.input_fps and c.input_fps != c.fps:
        # Drop frames before pixel-format conversion/encoding, not only at
        # output synchronization after those expensive stages.
        command += ["-vf", f"fps={c.fps}"]
    if c.source == "rtsp":
        # Preserve the IPC video bitstream. Segment boundary follows source keyframes.
        command += ["-c:v", "copy"]
    else:
        command += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-threads", "2",
                    "-pix_fmt", "yuv420p", "-r", str(c.fps), "-g", str(c.fps * 2),
                    "-force_key_frames", f"expr:gte(t,n_forced*{c.segment_seconds})"]
    if c.source == "rtsp" and c.rtsp_audio_codec == "copy":
        command += ["-c:a", "copy"]
    else:
        command += ["-c:a", "aac", "-b:a", "64k"]
    command += ["-f", "segment", "-reference_stream", "v:0",
                "-segment_time_delta", str(0.5 / c.fps), "-segment_time",
                str(c.segment_seconds), "-reset_timestamps", "1", "-segment_format", "mp4",
                "-segment_list", str(run_dir / "segments.csv"), "-segment_list_type", "csv",
                "-segment_format_options", "movflags=+faststart", str(run_dir / "%06d.mp4")]
    return command
