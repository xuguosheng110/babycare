"""Bounded, local-only model experiments; no alerts or recorder control.

Run in the optional Python 3.11 ML environment, not the recorder environment.
JSON contains source hashes, never source paths or images. Times are replay times.
"""
import argparse
import contextlib
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import resource
import subprocess
import sys
import time

os.environ.setdefault("YOLO_AUTOINSTALL", "false")
os.environ.setdefault("YOLO_OFFLINE", "true")


def sha(path):
    with open(path, "rb") as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
        return h.hexdigest()


def metrics(values):
    import numpy as np
    return {"count": len(values), "p50_ms": float(np.percentile(values, 50)),
            "p95_ms": float(np.percentile(values, 95))} if values else {"count": 0}


def compare_boxes(previous, current):
    """Greedy same-class IoU matches for adjacent samples, not identity tracking."""
    candidates = []
    for i, a in enumerate(previous):
        for j, b in enumerate(current):
            if a["label"] != b["label"]:
                continue
            x, y, xx, yy = a["xyxy"]
            u, v, uu, vv = b["xyxy"]
            intersection = max(0, min(xx, uu)-max(x, u))*max(0, min(yy, vv)-max(y, v))
            union = max(0, xx-x)*max(0, yy-y)+max(0, uu-u)*max(0, vv-v)-intersection
            iou = intersection/union if union > 0 else 0
            if iou >= 0.3:
                candidates.append((iou, i, j))
    matches, used_a, used_b = [], set(), set()
    for iou, i, j in sorted(candidates, reverse=True):
        if i in used_a or j in used_b:
            continue
        used_a.add(i); used_b.add(j)
        a, b = previous[i], current[j]
        matches.append({"previous_index": i, "current_index": j, "iou": iou,
            "score_delta": b["score"]-a["score"],
            "center_delta_px": [(b["xyxy"][k]+b["xyxy"][k+2]-a["xyxy"][k]-a["xyxy"][k+2])/2 for k in (0, 1)]})
    return {"matches": matches, "unmatched_previous": len(previous)-len(used_a),
            "unmatched_current": len(current)-len(used_b)}


def audio(args):
    import numpy as np
    from tflite_runtime.interpreter import Interpreter
    labels = Path(args.labels).read_text().splitlines()
    interpreter = Interpreter(model_path=args.model, num_threads=args.threads)
    interpreter.allocate_tensors()
    inp, out = interpreter.get_input_details()[0], interpreter.get_output_details()[0]
    size = int(np.prod(inp["shape"]))
    if size != 15600 or inp["dtype"] != np.float32 or len(labels) != 521:
        raise ValueError("Expected official float32 15600-sample / 521-label YAMNet")
    # No shell; bounded decode. No padding: incomplete final windows remain uncovered.
    proc = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", args.source,
        "-t", str(args.seconds), "-vn", "-ar", "16000", "-ac", "1",
        "-f", "f32le", "pipe:1"], capture_output=True, timeout=120)
    if proc.returncode:
        raise ValueError("Local audio decode failed; check source and audio stream")
    samples = np.frombuffer(proc.stdout, dtype="<f4")
    if not np.isfinite(samples).all() or len(samples) < size:
        raise ValueError("Audio is non-finite or too short for one complete window")
    raw_samples = samples
    # Resampling can overshoot PCM bounds. Preserve diagnostics, clamp model input.
    samples = np.clip(samples, -1.0, 1.0)
    cry = labels.index("Baby cry, infant cry")
    interpreter.set_tensor(inp["index"], np.zeros(inp["shape"], np.float32))
    interpreter.invoke()  # warmup excluded
    rows, times, streak, first_candidate = [], [], 0, None
    hop = 7680
    for start in range(0, len(samples) - size + 1, hop):
        t0 = time.perf_counter()
        interpreter.set_tensor(inp["index"], samples[start:start+size].reshape(inp["shape"]))
        interpreter.invoke()
        scores = interpreter.get_tensor(out["index"]).reshape(-1)
        times.append((time.perf_counter()-t0)*1000)
        if scores.size != 521:
            raise ValueError("Unexpected YAMNet output")
        streak = streak + 1 if scores[cry] >= args.threshold else 0
        available = (start + size) / 16000
        if streak >= 2 and first_candidate is None:
            first_candidate = available
        top = scores.argsort()[-3:][::-1]
        rows.append({"start_s": start/16000, "available_at_s": available,
            "baby_cry_score": float(scores[cry]),
            "crying_sobbing_score": float(scores[labels.index("Crying, sobbing")]),
            "whimper_score": float(scores[labels.index("Whimper")]),
            "rms": float(np.sqrt(np.mean(raw_samples[start:start+size]**2))),
            "peak": float(np.max(np.abs(raw_samples[start:start+size]))),
            "near_full_scale_fraction": float(np.mean(np.abs(raw_samples[start:start+size]) >= 0.999)),
            "input_clamped_fraction": float(np.mean(np.abs(raw_samples[start:start+size]) > 1)),
            "top3": [{"label": labels[i], "score": float(scores[i])} for i in top]})
    return {"mode": "yamnet", "duration_s": len(samples)/16000,
        "window_s": size/16000, "hop_s": hop/16000, "threshold": args.threshold,
        "first_two_window_candidate_s": first_candidate,
        "note": "Candidate time is relative to clip start, NOT labeled cry onset latency. No event state machine.",
        "timing_warm": metrics(times), "windows": rows}


def vision(args):
    import cv2
    import torch
    from ultralytics import YOLO
    torch.set_num_threads(args.threads)
    # Settings disable optional analytics/sync for local experiments.
    from ultralytics import settings
    settings.update({"sync": False})
    model = YOLO(args.model, task="detect")
    def infer(frame):
        t0 = time.perf_counter()
        result = model.predict(frame, device="cpu", imgsz=args.imgsz, conf=args.threshold,
                               verbose=False, save=False)[0]
        elapsed = (time.perf_counter()-t0)*1000
        boxes = [{"label": result.names[int(b.cls.item())], "score": float(b.conf.item()),
                  "xyxy": b.xyxy[0].tolist()} for b in result.boxes]
        return elapsed, boxes
    rows, times = [], []
    frame = cv2.imread(args.source)
    if frame is not None:
        infer(frame)
        for i in range(args.repeats):
            elapsed, boxes = infer(frame)
            times.append(elapsed)
            if i == 0:
                rows.append({"sample_s": 0, "detections": boxes})
        timing_scope = "warm end-to-end predict including preprocess/postprocess; repeated same image"
    else:
        cap = cv2.VideoCapture(args.source)
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not cap.isOpened() or fps <= 0:
            raise ValueError("Video cannot be opened or has no usable frame rate")
        index, next_sample, warmed = 0, 0.0, False
        try:
            while index/fps < args.seconds:
                ok, frame = cap.read()
                if not ok:
                    break
                timestamp = index/fps
                index += 1
                if timestamp + 1e-6 < next_sample:
                    continue
                if not warmed:
                    infer(frame)
                    warmed = True
                elapsed, boxes = infer(frame)
                times.append(elapsed)
                comparison = compare_boxes(rows[-1]["detections"], boxes) if rows else None
                rows.append({"sample_s": timestamp, "detections": boxes,
                    "previous_dt_s": timestamp-rows[-1]["sample_s"] if rows else None,
                    "adjacent_comparison": comparison})
                next_sample += 1/args.fps
        finally:
            cap.release()
        timing_scope = "warm predict excludes video decode; CFR frame-index replay timestamps"
    return {"mode": "yolo", "sample_fps": args.fps, "imgsz": args.imgsz,
        "threshold": args.threshold, "timing_scope": timing_scope,
        "timing_warm": metrics(times), "frames": rows,
        "note": "COCO person is not baby identity. No absence/return or stop-recording decisions."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["yamnet", "yolo"])
    parser.add_argument("--model", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--labels")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("--fps", type=float, default=3)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--threshold", type=float, default=0.5)
    parser.add_argument("--repeats", type=int, default=20)
    args = parser.parse_args()
    if not (0 < args.seconds <= 120 and 0 < args.fps <= 5 and 1 <= args.threads <= 12
            and 1 <= args.repeats <= 100 and 0 <= args.threshold <= 1
            and 160 <= args.imgsz <= 1280):
        parser.error("Invalid bounds")
    for path in [args.model, args.source] + ([args.labels] if args.mode == "yamnet" else []):
        if path is None or not Path(path).is_file():
            parser.error("All inputs must be existing local files; no automatic downloads")
    with contextlib.redirect_stdout(sys.stderr):
        result = audio(args) if args.mode == "yamnet" else vision(args)
    result.update({"model_sha256": sha(args.model), "source_sha256": sha(args.source),
        "platform": platform.machine(), "python": platform.python_version(),
        "threads": args.threads, "max_rss_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,
        "versions": {name: importlib.metadata.version(name) for name in
            (["tflite-runtime", "numpy"] if args.mode == "yamnet" else ["ultralytics", "torch", "opencv-python"])}})
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
