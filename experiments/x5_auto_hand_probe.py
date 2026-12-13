#!/usr/bin/env python3
"""Bounded X5 public-only auto-hand probe (BC-AUTO-HAND-20261009-0715).

Runs the official tros mono2d_body_detection + hand_lmk_detection nodes against
a fixed public NV12 file plus synthetic gray frames on private topics. No
camera, no device files, no infant semantic verification. Writes result.json
into a fresh --output directory and exits nonzero unless both channels answered
all 7 or 35 observations (cycles).
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import signal
import subprocess
import sys
import time
from array import array

BODY_BIN = "/opt/tros/humble/lib/mono2d_body_detection/mono2d_body_detection"
BODY_MODEL = ("/opt/tros/humble/lib/mono2d_body_detection/config/"
              "multitask_body_head_face_hand_kps_960x544.hbm")
HAND_BIN = "/opt/tros/humble/lib/hand_lmk_detection/hand_lmk_detection"
HAND_MODEL = "/opt/tros/humble/lib/hand_lmk_detection/config/handLMKs.hbm"
NV12_SRC = "/opt/tros/humble/lib/hand_lmk_detection/config/960x544.nv12"
BODY_CFG_DIR = "/opt/tros/humble/lib/mono2d_body_detection/config"

EXPECTED_SHA256 = {
    BODY_BIN: "8c30f86a8a2ff6699ee7381ffc96aae579c4dddbb8c4815c6d16bb6cfac37eda",
    BODY_MODEL: "bae0c2ec8c1c66d2c2ff4e51877dbe2514a5aea3fb714856897c4c696d6d0729",
    HAND_BIN: "ff1ebd137dea2ce2890607a25d7efe4cd80495183d9a8d5de2b988eb85d83680",
    HAND_MODEL: "768873724ca96a1b1d1cdca4c44edb0582bc36e7e5d201ea15721bdcec8d8a9c",
    NV12_SRC: "dcea70ccbf3b7fa82600aeb91fb101d20e40e6ccf17102a5c7383fa5a0388ab3",
}
MOT_CONFIGS = ["iou2_method_param.json", "iou2_euclid_method_param.json"]

TOPIC_IMAGE = "/babycare_public/image"
TOPIC_BODY = "/babycare_public/body"
TOPIC_HAND = "/babycare_public/hand"

WIDTH, HEIGHT = 960, 544
NV12_SIZE = WIDTH * HEIGHT * 3 // 2  # 783360
OBSERVATIONS = 7
DEADLINE_S = 45.0
MATCH_TIMEOUT_S = 20.0
RESPONSE_TIMEOUT_S = 2.0
GRAY_DATA = bytes([128]) * NV12_SIZE

SCALE_MODES = ("native", "three-quarter")
SCALED_W, SCALED_H = 720, 408
SCALED_OFF_X, SCALED_OFF_Y = 120, 68
SCALED_SCALE = 0.75
UV_W, UV_H = WIDTH // 2, HEIGHT // 2  # 480 x 272 UV pairs
UV_SCALED_W, UV_SCALED_H = 360, 204
UV_SCALED_OFF_X, UV_SCALED_OFF_Y = 60, 34


def transform_public_nv12(data, mode):
    """Downscale 960x544 NV12 to 720x408 content centered in a 960x544 frame.

    Pure, stdlib-only, no disk IO; call once per probe, not per frame.
    'native' returns the original bytes unchanged. 'three-quarter' samples
    the Y plane with integer nearest-neighbor mapping src=floor(dst*4/3) and
    resizes the interleaved UV pairs on their own 480x272 grid to 360x204
    (U/V copied together, chroma never mixed), then centers the content at
    left=120 top=68 (UV pairs at left=60 top=34) on a uniform gray-128
    canvas. This deliberately loses detail: nearest-neighbor drops samples
    and cannot preserve fine hand structures.
    """
    if mode not in SCALE_MODES:
        raise ValueError("invalid mode: %r" % (mode,))
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("data must be bytes-like, got %r" % (type(data),))
    if len(data) != NV12_SIZE:
        raise ValueError("data length %d != %d" % (len(data), NV12_SIZE))
    src = bytes(data)
    if mode == "native":
        return src
    out = bytearray([128]) * NV12_SIZE  # fill all padding with neutral gray 128
    # Y plane: 960x544 -> 720x408, nearest-neighbor integer sampling.
    for dy in range(SCALED_H):
        sy = dy * 4 // 3
        srow = sy * WIDTH
        orow = (dy + SCALED_OFF_Y) * WIDTH + SCALED_OFF_X
        for dx in range(SCALED_W):
            sx = dx * 4 // 3
            out[orow + dx] = src[srow + sx]
    # UV plane: 480x272 interleaved pairs -> 360x204 pairs, padded at
    # left=60 top=34 pairs (120/68 bytes); copy U and V together.
    uv_off = WIDTH * HEIGHT
    for dv in range(UV_SCALED_H):
        sy = dv * 4 // 3
        srow = uv_off + sy * WIDTH
        orow = uv_off + (dv + UV_SCALED_OFF_Y) * WIDTH + UV_SCALED_OFF_X * 2
        for du in range(UV_SCALED_W):
            sx = du * 4 // 3
            s = srow + sx * 2
            d = orow + du * 2
            out[d] = src[s]
            out[d + 1] = src[s + 1]
    return bytes(out)


def transform_public_nv12_numpy(data, mode):
    """Vectorized control for transform_public_nv12; exact same output bytes.

    Same nearest-neighbor mapping src=floor(dst*4/3) and same 128-gray canvas
    placement. CPU numpy preprocessing only: no interpolation, no color
    conversion, not BPU neural inference. numpy imported lazily for the scaled
    path; 'native' passes through unchanged. Never calls the slow reference.
    """
    if mode not in SCALE_MODES:
        raise ValueError("invalid mode: %r" % (mode,))
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("data must be bytes-like, got %r" % (type(data),))
    if len(data) != NV12_SIZE:
        raise ValueError("data length %d != %d" % (len(data), NV12_SIZE))
    src = bytes(data)
    if mode == "native":
        return src
    import numpy as np
    flat = np.frombuffer(src, dtype=np.uint8)
    y = flat[:WIDTH * HEIGHT].reshape(HEIGHT, WIDTH)
    uv = flat[WIDTH * HEIGHT:].reshape(UV_H, UV_W, 2)
    out = np.full(NV12_SIZE, 128, dtype=np.uint8)
    y_rows = np.arange(SCALED_H) * 4 // 3
    y_cols = np.arange(SCALED_W) * 4 // 3
    out_y = out[:WIDTH * HEIGHT].reshape(HEIGHT, WIDTH)
    out_y[SCALED_OFF_Y:SCALED_OFF_Y + SCALED_H,
          SCALED_OFF_X:SCALED_OFF_X + SCALED_W] = y[np.ix_(y_rows, y_cols)]
    uv_rows = np.arange(UV_SCALED_H) * 4 // 3
    uv_cols = np.arange(UV_SCALED_W) * 4 // 3
    out_uv = out[WIDTH * HEIGHT:].reshape(UV_H, UV_W, 2)
    out_uv[UV_SCALED_OFF_Y:UV_SCALED_OFF_Y + UV_SCALED_H,
           UV_SCALED_OFF_X:UV_SCALED_OFF_X + UV_SCALED_W, :] = uv[
               np.ix_(uv_rows, uv_cols, np.arange(2))]
    return bytes(out)


def inverse_public_point(x, y, mode):
    """Map a point in published 960x544 image coords back to source coords.

    Continuous image-coordinate inverse only; this is NOT a claim to
    reconstruct subpixel signal or the raw nearest-neighbor sample index.
    Returns (float, float) for valid content coordinates, None for padding
    or anything outside the content region (no clamping of padding to
    valid baby evidence). Raises ValueError for bool, non-numeric or
    non-finite coordinates, or an unknown mode.
    """
    if mode not in SCALE_MODES:
        raise ValueError("invalid mode: %r" % (mode,))
    for v in (x, y):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("coordinates must be numeric, got %r" % (v,))
        try:
            finite = math.isfinite(v)
        except OverflowError:
            raise ValueError('coordinates out of numeric range') from None
        if not finite:
            raise ValueError("coordinates must be finite, got %r" % (v,))
    if mode == "native":
        if 0 <= x < WIDTH and 0 <= y < HEIGHT:
            return float(x), float(y)
        return None
    if (SCALED_OFF_X <= x < SCALED_OFF_X + SCALED_W
            and SCALED_OFF_Y <= y < SCALED_OFF_Y + SCALED_H):
        return ((x - SCALED_OFF_X) / SCALED_SCALE,
                (y - SCALED_OFF_Y) / SCALED_SCALE)
    return None


class ProbeAbort(Exception):
    """Internal control-flow abort; error reason already recorded in errors."""


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_args():
    ap = argparse.ArgumentParser(description="Bounded X5 public-only auto-hand probe")
    ap.add_argument("--output", required=True, help="output directory (must not exist)")
    ap.add_argument("--fps", type=int, choices=(3, 5), default=3,
                    help="requested publication cadence")
    ap.add_argument("--public-scale", choices=SCALE_MODES, default="native",
                    help="input-scale control for the fixed public NV12 frame")
    ap.add_argument("--resize-backend", choices=("reference", "numpy"),
                    default="reference",
                    help="transform implementation (numpy must match reference bytes)")
    ap.add_argument("--transform-each-frame", action="store_true",
                    help="re-run transform+hash+array per frame inside the cadence budget")
    ap.add_argument("--cycles", type=int, choices=(1, 5), default=1,
                    help="repeat the 7-observation pattern this many times")
    return ap.parse_args()


def main():
    args = parse_args()
    observation_count = OBSERVATIONS * args.cycles
    out = os.path.abspath(args.output)
    if os.path.lexists(out):  # catches dangling symlinks too
        print("error: --output path already exists (or is a dangling symlink): %s"
              % out, file=sys.stderr)
        return 2
    try:
        # Create the output root exclusively before any subdir is made.
        os.makedirs(out, exist_ok=False)
    except OSError as exc:
        print("error: cannot create --output directory exclusively: %s" % exc,
              file=sys.stderr)
        return 2
    os.makedirs(os.path.join(out, "roslogs"), exist_ok=True)
    os.makedirs(os.path.join(out, "config"), exist_ok=True)
    os.makedirs(os.path.join(out, "frames"), exist_ok=True)

    # Isolation env must be set before any rclpy/rosidl import.
    os.environ["ROS_DOMAIN_ID"] = "212"
    os.environ["ROS_LOCALHOST_ONLY"] = "1"
    os.environ["ROS_LOG_DIR"] = os.path.join(out, "roslogs")

    result = {
        "status": "failed",
        "errors": [],
        "self_script_sha256": None,
        "requested_fps": args.fps,
        "public_scale": args.public_scale,
        "resize_backend": args.resize_backend,
        "transform_each_frame": args.transform_each_frame,
        "cycles": args.cycles,
        "observation_count": observation_count,
        "public_transform": None,
        "source_hashes": {},
        "model_hashes": {},
        "binary_hashes": {},
        "mot_config_hashes": {},
        "synthetic_gray_sha256": hashlib.sha256(GRAY_DATA).hexdigest(),
        "frames": [],
        "publication_count": 0,
        "isolation": {"ROS_DOMAIN_ID": "212", "ROS_LOCALHOST_ONLY": "1",
                      "ROS_LOG_DIR": os.environ["ROS_LOG_DIR"]},
        "children": [],
        "production_enabled": False,
        "infant_quality_validated": False,
    }
    errors = result["errors"]
    rclpy = None
    node = None
    children = []
    log_files = []
    write_failed = False

    def term_handler(_sig, _frm):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, term_handler)

    def stop_children():
        for proc in children:
            entry = {"pid": proc.pid, "returncode": None, "forced": False}
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGINT)
                except OSError as exc:
                    errors.append("sigint failed pid=%d: %s" % (proc.pid, exc))
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    entry["forced"] = True
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        errors.append("child %d survived SIGKILL wait" % proc.pid)
            entry["returncode"] = proc.poll()
            result["children"].append(entry)
        for fh in log_files:
            try:
                fh.close()
            except OSError:
                pass

    try:
        # Global deadline starts at the start of try.
        deadline = time.monotonic() + DEADLINE_S

        # Record SHA256 of this script itself.
        try:
            result["self_script_sha256"] = sha256_file(os.path.abspath(__file__))
        except OSError as exc:
            errors.append("cannot hash self script: %s" % exc)

        # 1. Hash-verify fixed inputs BEFORE importing ROS or starting nodes.
        for path, want in EXPECTED_SHA256.items():
            try:
                got = sha256_file(path)
            except OSError as exc:
                errors.append("cannot hash %s: %s" % (path, exc))
                continue
            bucket = ("source_hashes" if path == NV12_SRC else
                      "model_hashes" if path.endswith(".hbm") else "binary_hashes")
            result[bucket][path] = got
            if got != want:
                errors.append("sha256 mismatch %s: want %s got %s" % (path, want, got))
        try:
            size = os.path.getsize(NV12_SRC)
            if size != NV12_SIZE:
                errors.append("%s size %d != %d" % (NV12_SRC, size, NV12_SIZE))
        except OSError as exc:
            errors.append("cannot stat %s: %s" % (NV12_SRC, exc))
        if errors:
            raise ProbeAbort  # hash/size verification failed

        # 1b. Import ROS deps only after verification; a missing dependency is
        #     recorded as failure without starting children.
        try:
            import rclpy
            from rclpy.node import Node
            from sensor_msgs.msg import Image
            from ai_msgs.msg import PerceptionTargets
            from rosidl_runtime_py.convert import message_to_ordereddict
        except ImportError as exc:
            errors.append("cannot import ROS dependencies: %s" % exc)
            raise ProbeAbort
        rclpy.init()

        with open(NV12_SRC, "rb") as fh:
            fixed_data = fh.read(NV12_SIZE)
        # Select the transform function once. numpy backend must produce the
        # exact same bytes as the reference; it is CPU preprocessing only.
        if args.resize_backend == "numpy":
            # Probe the optional dependency BEFORE starting any ROS child so a
            # missing numpy fails here without spawned nodes.
            try:
                import numpy
            except ImportError as exc:
                errors.append("cannot import numpy for --resize-backend numpy: %s" % exc)
                raise ProbeAbort
            transform_fn = transform_public_nv12_numpy
        else:
            transform_fn = transform_public_nv12
        # Bounded input-scale control: transform the hash-verified fixed
        # input ONCE for metadata/hash and once-mode payloads. With
        # --transform-each-frame this same work repeats per frame inside the
        # cadence budget; the gray negative stays uniform 128 either way.
        prep_t0 = time.monotonic()
        public_data = transform_fn(fixed_data, args.public_scale)
        prep_elapsed = time.monotonic() - prep_t0
        if args.public_scale == "native":
            content_w, content_h = WIDTH, HEIGHT
            off_x, off_y, scale = 0, 0, 1
            resampling = "none (original bytes)"
        else:
            content_w, content_h = SCALED_W, SCALED_H
            off_x, off_y, scale = SCALED_OFF_X, SCALED_OFF_Y, SCALED_SCALE
            resampling = "nearest-neighbor integer src=floor(dst*4/3), UV pairs on own 480x272 grid"
        result["public_transform"] = {
            "mode": args.public_scale,
            "backend": args.resize_backend,
            "numpy_version": (numpy.__version__
                              if args.resize_backend == "numpy" else None),
            "content_width": content_w,
            "content_height": content_h,
            "offset_x": off_x,
            "offset_y": off_y,
            "scale": scale,
            "resampling": resampling,
            "transformed_sha256": hashlib.sha256(public_data).hexdigest(),
            "preparation_s": round(prep_elapsed, 4),
        }
        # Prebuild array('B') payloads once: ROS assigns them into uint8[]
        # without per-byte conversion (bytes assignment costs ~0.65s/frame).
        public_payload = array("B", public_data)
        gray_payload = array("B", GRAY_DATA)

        # 2. Copy only the two MOT configs into output/config (never write
        #    installed dirs), hash the copies.
        for name in MOT_CONFIGS:
            src = os.path.join(BODY_CFG_DIR, name)
            dst = os.path.join(out, "config", name)
            try:
                shutil.copyfile(src, dst)
                result["mot_config_hashes"][name] = sha256_file(dst)
            except OSError as exc:
                errors.append("copy %s failed: %s" % (name, exc))
        if errors:
            raise ProbeAbort

        # 3. Start exactly two owned children (no ros2 launch). Node and
        #    subscriptions are created BEFORE Popen so discovery is already
        #    active when the children come up.
        body_store = {}
        hand_store = {}

        def make_cb(store, label):
            def cb(msg):
                store[(msg.header.stamp.sec, msg.header.stamp.nanosec)] = (
                    label, message_to_ordereddict(msg))
            return cb

        node = Node("x5_auto_hand_probe")
        pub = node.create_publisher(Image, TOPIC_IMAGE, 10)
        node.create_subscription(PerceptionTargets, TOPIC_BODY,
                                 make_cb(body_store, "body"), 10)
        node.create_subscription(PerceptionTargets, TOPIC_HAND,
                                 make_cb(hand_store, "hand"), 10)

        common = ["nice", "-n", "10"]

        def params(pairs):
            argv = ["--ros-args"]
            argv += [x for k, v in pairs for x in ("-p", "%s:=%s" % (k, v))]
            return argv + ["--log-level", "info"]

        body_cmd = common + [BODY_BIN] + params([
            ("model_file_name", BODY_MODEL), ("model_type", 0),
            ("is_shared_mem_sub", 0), ("is_sync_mode", 1), ("dump_render_img", 0),
            ("image_gap", 1), ("ros_img_topic_name", TOPIC_IMAGE),
            ("ai_msg_pub_topic_name", TOPIC_BODY)])
        hand_cmd = common + [HAND_BIN] + params([
            ("model_file_name", HAND_MODEL), ("feed_type", 0),
            ("is_shared_mem_sub", 0), ("is_sync_mode", 1), ("dump_render_img", 0),
            ("ai_msg_sub_topic_name", TOPIC_BODY),
            ("ai_msg_pub_topic_name", TOPIC_HAND)]) + [
            "-r", "/image_raw:=%s" % TOPIC_IMAGE]
        for name, cmd in (("body", body_cmd), ("hand", hand_cmd)):
            lf = open(os.path.join(out, "%s.log" % name), "wb")
            log_files.append(lf)
            proc = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT,
                                    cwd=out, start_new_session=True,
                                    env=os.environ.copy())
            proc.label = name
            children.append(proc)

        # 5. Bounded wait for wiring in both directions.
        t0 = time.monotonic()
        wired = False
        while time.monotonic() - t0 < MATCH_TIMEOUT_S and time.monotonic() < deadline:
            for proc in children:
                if proc.poll() is not None:
                    errors.append("%s child exited early rc=%s" % (proc.label, proc.returncode))
                    raise ProbeAbort
            if (node.count_subscribers(TOPIC_IMAGE) >= 2
                    and node.count_publishers(TOPIC_BODY) >= 1
                    and node.count_publishers(TOPIC_HAND) >= 1):
                wired = True
                break
            rclpy.spin_once(node, timeout_sec=0.1)
        if not wired:
            errors.append("graph not wired within %.0fs (img_subs=%d body_pubs=%d hand_pubs=%d)"
                          % (MATCH_TIMEOUT_S, node.count_subscribers(TOPIC_IMAGE),
                             node.count_publishers(TOPIC_BODY),
                             node.count_publishers(TOPIC_HAND)))
            raise ProbeAbort

        # 6. Publish exactly observation_count frames: the 4-public+3-gray
        #    pattern repeats per cycle (is_public = i % OBSERVATIONS < 4, so
        #    5 cycles gives 20 public and 15 gray).
        send_gap_s = 1.0 / args.fps
        expected_public_sha = result["public_transform"]["transformed_sha256"]
        expected_gray_sha = result["synthetic_gray_sha256"]
        published = 0
        for i in range(observation_count):
            if time.monotonic() >= deadline:
                errors.append("overall deadline reached before observation %d" % i)
                break
            is_public = (i % OBSERVATIONS) < 4
            prep_t0 = time.monotonic()
            if args.transform_each_frame:
                # Per-frame mode: transform+hash+array inside the cadence
                # budget so measured fps honestly includes preprocessing.
                # Always charge the selected scale mode on EVERY frame,
                # public and gray alike: no fixture-class-based bypass of
                # the scaled path. Gray stays uniform 128 under the
                # transform, so its bytes are unchanged either way.
                data = transform_fn(fixed_data if is_public else GRAY_DATA,
                                    args.public_scale)
                input_sha = hashlib.sha256(data).hexdigest()
                # NOTE: transform_s covers transform+hash (the sha256 of the
                # transformed bytes); the pure transform cost is benchmarked
                # separately.
                transform_s = time.monotonic() - prep_t0
                payload = array("B", data)
            else:
                # Once-mode: reuse prebuilt arrays; transform cost stays in
                # the recorded one-time preparation_s, per-frame cost is 0.
                input_sha = expected_public_sha if is_public else expected_gray_sha
                transform_s = 0.0
                payload = public_payload if is_public else gray_payload
            msg = Image()
            msg.data = payload
            stamp = node.get_clock().now().to_msg()
            key = (stamp.sec, stamp.nanosec)
            msg.header.stamp = stamp
            msg.header.frame_id = "auto-hand-%d" % i
            msg.encoding = "nv12"
            msg.width = WIDTH
            msg.height = HEIGHT
            msg.step = WIDTH
            msg.is_bigendian = 0
            preparation_s = time.monotonic() - prep_t0
            send_t0 = time.monotonic()
            pub.publish(msg)
            published += 1
            result["publication_count"] = published
            while (time.monotonic() - send_t0 < RESPONSE_TIMEOUT_S
                   and time.monotonic() < deadline
                   and (key not in body_store or key not in hand_store)):
                for proc in children:
                    if proc.poll() is not None:
                        raise RuntimeError("%s child exited (rc=%s) while awaiting response"
                                           % (proc.label, proc.returncode))
                rclpy.spin_once(node, timeout_sec=0.1)
            elapsed = time.monotonic() - send_t0
            pipeline_s = time.monotonic() - prep_t0
            frame = {
                "index": i,
                "frame_id": msg.header.frame_id,
                "stamp": {"sec": stamp.sec, "nanosec": stamp.nanosec},
                "source": "public_nv12" if is_public else "synthetic_gray",
                "body_present": key in body_store,
                "hand_present": key in hand_store,
                "input_sha256": input_sha,
                "transform_s": round(transform_s, 4),
                "preparation_s": round(preparation_s, 4),
                "elapsed_s": round(elapsed, 3),
                "pipeline_s": round(pipeline_s, 4),
                "frame_budget_overrun": pipeline_s > send_gap_s,
            }
            for label, store in (("body", body_store), ("hand", hand_store)):
                if key in store:
                    path = os.path.join(out, "frames",
                                        "frame_%d_%s.json" % (i, label))
                    with open(path, "w") as fh:
                        json.dump(store[key][1], fh, default=str)
                    frame[label + "_file"] = os.path.relpath(path, out)
            result["frames"].append(frame)
            # Preparation counts toward the frame budget; never infer actual
            # fps from the requested cadence - the stamps prove it.
            gap = send_gap_s - (time.monotonic() - prep_t0)
            if gap > 0:
                time.sleep(gap)
        result["publication_count"] = published

        body_ok = sum(1 for f in result["frames"] if f["body_present"])
        hand_ok = sum(1 for f in result["frames"] if f["hand_present"])
        if body_ok != observation_count:
            errors.append("body responses %d/%d" % (body_ok, observation_count))
        if hand_ok != observation_count:
            errors.append("hand responses %d/%d" % (hand_ok, observation_count))
        result["status"] = "completed" if not errors else "failed"
    except ProbeAbort:
        pass  # error reason already recorded
    except KeyboardInterrupt:
        errors.append("interrupted (SIGTERM/KeyboardInterrupt)")
        result["status"] = "failed"
    except Exception as exc:  # noqa: BLE001 - record honestly, no fallback
        errors.append("exception: %r" % (exc,))
        result["status"] = "failed"
    finally:
        stop_children()
        if node is not None:
            try:
                node.destroy_node()
            except Exception:  # noqa: BLE001
                pass
        try:
            if rclpy is not None:
                rclpy.shutdown()
        except Exception:  # noqa: BLE001
            pass
        if errors:
            result["status"] = "failed"
        try:
            with open(os.path.join(out, "result.json"), "w") as fh:
                json.dump(result, fh, indent=2, default=str)
        except OSError as exc:
            print("error: cannot write result.json: %s" % exc, file=sys.stderr)
            write_failed = True
    if result["status"] != "completed" or errors or write_failed:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
