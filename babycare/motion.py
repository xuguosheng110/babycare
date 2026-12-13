"""Offline motion baseline for finalized recording sessions, not a baby detector."""
import hashlib
import json
import math
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .storage import check_storage, write_json

SAMPLE_WIDTH, SAMPLE_HEIGHT, SAMPLE_FPS = 160, 90, 2
PIXEL_DELTA, CHANGED_FRACTION = 24, 0.015
PRE_SECONDS, POST_SECONDS = 10, 10


def checksum(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def media_path(directory, name):
    if Path(name).name != name or name in ("", ".", ".."):
        raise ValueError("Invalid media filename")
    path = directory / name
    if path.is_symlink() or path.resolve().parent != directory.resolve():
        raise ValueError("Media must be inside its session")
    return path


def merge_windows(windows):
    merged = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(end, merged[-1][1])
        else:
            merged.append([start, end])
    return merged


def detect_samples(data):
    """Require two successive changes; illumination flashes can still trigger."""
    size = SAMPLE_WIDTH * SAMPLE_HEIGHT
    if len(data) < size * 3 or len(data) % size:
        raise ValueError("Insufficient or incomplete decoded frames")
    frames = memoryview(data)
    previous = frames[:size]
    active_start, changed_count, windows = None, 0, []
    for i in range(1, len(data) // size):
        frame = frames[i * size:(i + 1) * size]
        changed = sum(abs(a - b) >= PIXEL_DELTA for a, b in zip(previous, frame)) / size
        if changed >= CHANGED_FRACTION:
            changed_count += 1
            if changed_count == 2:
                active_start = (i - 2) / SAMPLE_FPS
        else:
            if active_start is not None:
                windows.append([active_start, i / SAMPLE_FPS])
            active_start, changed_count = None, 0
        previous = frame
    if active_start is not None:
        windows.append([active_start, len(data) / size / SAMPLE_FPS])
    return windows


def _sources(manifest, directory):
    sources = []
    for item in manifest["media"]:
        path = media_path(directory, item["filename"])
        if checksum(path) != item["sha256"]:
            raise ValueError("Source checksum mismatch")
        start, end = item.get("start_seconds"), item.get("end_seconds")
        if start is None or end is None or not all(math.isfinite(x) for x in (start, end)) or end <= start:
            raise ValueError("Source segment timeline required; record with updated recorder")
        sources.append({**item, "path": path})
    if not sources:
        raise ValueError("No completed media")
    sources.sort(key=lambda x: x["start_seconds"])
    for a, b in zip(sources, sources[1:]):
        if abs(b["start_seconds"] - a["end_seconds"]) > 0.25:
            raise ValueError("Segment timeline has a gap or overlap")
    return sources


def archive_motion(c, manifest_path):
    check_storage(c)
    root = Path(c.storage_root).resolve()
    manifest_path = Path(manifest_path).resolve()
    if not manifest_path.is_relative_to(root / "runs") or manifest_path.name != "manifest.json":
        raise ValueError("Select a recording manifest under this storage root")
    manifest = json.loads(manifest_path.read_text())
    if manifest["status"] != "complete":
        raise ValueError("Only complete recordings may be analyzed")
    prior = manifest.get("motion_archive", {})
    if prior.get("status") in ("complete", "partial"):
        if not verify_archive(root, prior):
            raise ValueError("Existing archive failed verification; originals remain protected")
        return prior
    sources = _sources(manifest, manifest_path.parent)
    # A single concat timeline keeps detection continuous across recording segments.
    # Escape paths for the concat demuxer, not a shell.
    listing = manifest_path.parent / ".motion-input.txt"
    listing.write_text("".join("file '" + str(s["path"]).replace("'", "'\\''") + "'\n"
                              + f"duration {s['end_seconds'] - s['start_seconds']}\n"
                              for s in sources))
    first, end = sources[0]["start_seconds"], sources[-1]["end_seconds"]
    if end - first > 3600 or first < 0:
        listing.unlink(missing_ok=True)
        raise ValueError("Motion analysis requires a bounded session of at most one hour")
    try:
        result = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-f", "concat",
            "-safe", "0", "-i", str(listing), "-an", "-vf",
            f"fps={SAMPLE_FPS},scale={SAMPLE_WIDTH}:{SAMPLE_HEIGHT},format=gray", "-f", "rawvideo", "-"],
            capture_output=True, timeout=max(30, (end - first) * 5))
        if result.returncode:
            raise RuntimeError("Motion decode failed; originals remain protected")
        frame_count = len(result.stdout) // (SAMPLE_WIDTH * SAMPLE_HEIGHT)
        if frame_count / SAMPLE_FPS < (end - first) * 0.9:
            raise ValueError("Incomplete motion coverage; originals remain protected")
        detected = [[a + first, min(b + first, end)] for a, b in detect_samples(result.stdout)]
    finally:
        listing.unlink(missing_ok=True)
    windows = merge_windows([[a - PRE_SECONDS, b + POST_SECONDS] for a, b in detected])
    # Preserve whole source segments, so copied H.265/H.264 stays independently
    # decodable and context is not cut at a non-keyframe boundary.
    groups = []
    for a, b in windows:
        selected = [i for i, s in enumerate(sources) if s["end_seconds"] > a and s["start_seconds"] < b]
        if not selected:
            continue
        if groups and selected[0] <= groups[-1]["indices"][-1]:
            group = groups[-1]
            group["indices"] = sorted(set(group["indices"] + selected))
            group["requested"][1] = max(group["requested"][1], b)
        else:
            groups.append({"indices": selected, "requested": [a, b]})
    archive_id = uuid.uuid4().hex
    destination = root / "events" / archive_id
    destination.mkdir(parents=True, mode=0o700)
    summary = {"status": "complete", "algorithm": "frame-difference-v1-experimental",
               "pre_seconds": PRE_SECONDS, "post_seconds": POST_SECONDS, "retention": "indefinite",
               "analyzed_at": datetime.now(timezone.utc).isoformat(), "events": [],
               "detected_windows": detected, "archive_index": str((destination / "archive.json").relative_to(root)),
               "sample_fps": SAMPLE_FPS, "changed_fraction": CHANGED_FRACTION, "pixel_delta": PIXEL_DELTA,
               "sample_size": [SAMPLE_WIDTH, SAMPLE_HEIGHT]}
    for n, group in enumerate(groups):
        folder = destination / str(n)
        folder.mkdir(mode=0o700)
        selected = [sources[i] for i in group["indices"]]
        needed = sum(s["path"].stat().st_size for s in selected)
        if check_storage(c) - needed < c.min_free_gib * 1024**3:
            raise RuntimeError("Insufficient space for independent event copies")
        event = {"requested": group["requested"],
                 "actual": [selected[0]["start_seconds"], selected[-1]["end_seconds"]],
                 "truncated_before": group["requested"][0] < first,
                 "truncated_after": group["requested"][1] > end, "files": []}
        for s in selected:
            check_storage(c)
            output = folder / s["filename"]
            shutil.copyfile(s["path"], output)  # independent copy, never hardlink
            with output.open("rb+") as f:
                import os
                os.fsync(f.fileno())
            if checksum(output) != s["sha256"]:
                raise RuntimeError("Event copy verification failed")
            event["files"].append({"path": str(output.relative_to(root)), "sha256": s["sha256"]})
        if event["truncated_before"] or event["truncated_after"]:
            summary["status"] = "partial"
        summary["events"].append(event)
    write_json(destination / "archive.json", summary)
    manifest["motion_archive"] = summary
    write_json(manifest_path, manifest)
    return summary


def verify_archive(root, archive):
    try:
        index = (root / archive["archive_index"]).resolve()
        if not index.is_relative_to(root / "events") or json.loads(index.read_text()) != archive:
            return False
        for event in archive["events"]:
            for item in event["files"]:
                path = (root / item["path"]).resolve()
                if not path.is_relative_to(root / "events") or checksum(path) != item["sha256"]:
                    return False
        return True
    except (OSError, ValueError, KeyError):
        return False


def retention_plan(c, now=None):
    """Read-only expiration review. No originals or long-term events are deleted."""
    check_storage(c)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Timezone required")
    root = Path(c.storage_root).resolve()
    rows = []
    for path in sorted((root / "runs").glob("*/*/manifest.json")):
        try:
            m = json.loads(path.read_text())
            archive = m.get("motion_archive", {})
            due = datetime.fromisoformat(m["retention_not_before"])
            reason = "eligible_for_review"
            if now < due: reason = "not_expired"
            elif m.get("status") != "complete": reason = "recording_incomplete"
            elif m.get("protected", False): reason = "manually_protected"
            elif archive.get("status") != "complete": reason = "motion_archive_pending_or_partial"
            elif not verify_archive(root, archive): reason = "motion_archive_invalid"
        except (OSError, ValueError, KeyError, TypeError):
            reason = "invalid_manifest"
        rows.append({"manifest": str(path.relative_to(root)), "reason": reason})
    return rows
