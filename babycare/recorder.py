"""Bounded M0 recorder. Manifest success requires finalized, decodable media."""
import hashlib
import csv
import json
import math
import os
import queue
import signal
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .adapters import record_command
from .storage import check_storage, expires_at, write_json


def _drain(pipe, output):
    for line in pipe:
        key, _, value = line.strip().partition("=")
        if key == "out_time_us":
            try:
                output.put(int(value))
            except ValueError:
                pass
    pipe.close()


def inspect_media(path):
    result = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
        "stream=codec_name,codec_type,width,height,avg_frame_rate,sample_rate,channels:format=duration,size,bit_rate",
        "-of", "json", str(path)], capture_output=True, timeout=30)
    if result.returncode:
        raise RuntimeError("Media probe failed")
    metadata = json.loads(result.stdout)
    if not any(s.get("codec_type") == "video" for s in metadata.get("streams", [])):
        raise RuntimeError("Media has no video stream")
    duration = float(metadata.get("format", {}).get("duration", 0))
    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError("Media has no valid duration")
    # Decode the complete segment, not merely its container header.
    decoded = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path),
                              "-map", "0:v:0", "-map", "0:a:0?", "-f", "null", "-"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             timeout=max(30, duration * 3))
    if decoded.returncode:
        raise RuntimeError("Media decode verification failed")
    sha = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(block)
    return {"filename": path.name, "sha256": sha.hexdigest(), "probe": metadata}


def record(c, seconds):
    if type(seconds) is not int or not 1 <= seconds <= 3600:
        raise ValueError("M0 recording must be between 1 and 3600 seconds")
    check_storage(c)
    started = datetime.now(timezone.utc)
    run_id = started.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:10]
    run_dir = Path(c.storage_root) / "runs" / c.device_id / run_id
    # Validate inputs before creating a session.
    command = record_command(c, run_dir, seconds)
    old_umask = os.umask(0o077)
    try:
        run_dir.mkdir(parents=True, mode=0o700)
        manifest = {"schema_version": 1, "run_id": run_id, "device_id": c.device_id,
                    "source": c.source, "started_at": started.isoformat(),
                    "timestamp_basis": "host_session_start_not_sensor_capture_time",
                    "requested_seconds": seconds, "status": "recording", "media": [],
                    "retention_months": 2, "auto_delete_enabled": False,
                    "health_events": [], "algorithm_validation": "not_run"}
        manifest["motion_archive"] = {"status": "pending", "pre_seconds": 10, "post_seconds": 10,
                                      "retention": "indefinite", "events": []}
        manifest_path = run_dir / "manifest.json"
        write_json(manifest_path, manifest)
        # Discard FFmpeg stderr: it can contain authenticated RTSP URLs.
        # M0 exposes typed failures and exit codes, never raw command lines.
        try:
            p = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 text=True, start_new_session=True)
        except OSError:
            manifest["status"] = "failed"
            manifest["health_events"].append({"code": "capture_start_failed",
                                               "observed_at": datetime.now(timezone.utc).isoformat()})
            write_json(manifest_path, manifest)
            return manifest_path, manifest
        progress = queue.Queue()
        reader = threading.Thread(target=_drain, args=(p.stdout, progress), daemon=True)
        reader.start()
        begin = time.monotonic()
        last_progress = begin
        last_pts = -1
        failure = None
        try:
            while p.poll() is None:
                now = time.monotonic()
                while not progress.empty():
                    pts = progress.get_nowait()
                    if pts > last_pts:
                        last_progress, last_pts = now, pts
                try:
                    check_storage(c)
                except RuntimeError:
                    failure = "storage_unavailable"
                    break
                if now - last_progress > c.stall_seconds:
                    failure = "capture_progress_stalled"
                    break
                if now - begin > seconds + max(20, c.stall_seconds):
                    failure = "capture_timeout"
                    break
                time.sleep(0.25)
        except (KeyboardInterrupt, SystemExit):
            failure = "interrupted"
        finally:
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGINT)
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
            reader.join(timeout=2)
        manifest["exit_code"] = p.returncode
        if p.returncode and not failure:
            failure = "capture_process_failed"
        intervals = {}
        if (run_dir / "segments.csv").exists():
            with (run_dir / "segments.csv").open() as f:
                for row in csv.reader(f):
                    if len(row) == 3:
                        intervals[Path(row[0]).name] = [float(row[1]), float(row[2])]
        for path in sorted(run_dir.glob("*.mp4")):
            try:
                item = inspect_media(path)
                if path.name in intervals:
                    item["start_seconds"], item["end_seconds"] = intervals[path.name]
                manifest["media"].append(item)
            except (RuntimeError, ValueError, subprocess.TimeoutExpired):
                failure = failure or "media_verification_failed"
        if not manifest["media"]:
            failure = failure or "no_media"
        duration = sum(float(m["probe"]["format"]["duration"]) for m in manifest["media"])
        if duration < seconds * 0.9:
            failure = failure or "recording_short"
        if c.source == "usb" and c.audio_device and any(
            not any(s.get("codec_type") == "audio" for s in m["probe"]["streams"])
            for m in manifest["media"]
        ):
            failure = failure or "required_audio_missing"
        ended = datetime.now(timezone.utc)
        manifest.update({"ended_at": ended.isoformat(), "status": "failed" if failure else "complete",
                         "media_duration_seconds": duration,
                         "retention_not_before": expires_at(ended).isoformat()})
        if failure:
            manifest["health_events"].append({"code": failure, "observed_at": ended.isoformat()})
        write_json(manifest_path, manifest)
        return manifest_path, manifest
    finally:
        os.umask(old_umask)
