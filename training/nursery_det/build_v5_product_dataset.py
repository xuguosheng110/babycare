"""V5 Product-Grade 36-Class Dataset Builder (Hard-Example Confinement-Center + 40% Ultra-Dark IPC Night-IR).

Builds incrementally on verified V4 RGB train/val images (0..35) while strictly enforcing
0.00% leakage against `Babycare-Eval-V1` (1,151 OOD SHA-256 hashes):

  1. Reuses ALL verified V4 RGB train/val images (skipping old Night-IR/Copy-Paste so we
     re-synthesize upgraded 40%-density Night-IR + person-hand-aware Copy-Paste!).
  2. Dual-teacher cross-labels ~3,000 brand-new zero-leakage V5 surgical photos:
     - `v5_nurse_feeding_occluded`: nurse/caregiver/dad hand-held & occluded feeding bottles
       (directly attacking the 26.8% confinement-center feeding bottleneck!)
     - `v5_capped_glass_bottle`: wide-neck transparent glass bottles with white/frosted caps
       (directly restoring G4 user real TP-LINK handheld capped bottle!)
     - `v5_diaper_confinement`: changing-table & live diaper changes
     - `v5_changing_pad`: waterproof baby changing pads (fixing V4's 18-box -> 400+ boxes!)
     - `v5_hard_neg_smart_thermos`: smart digital thermoses, electric kettles & white-lid tumblers
       (suppressing remaining bottle-warmer / thermometer / bottle FPs on G5!)
     - `v5_night_ir_monitor`: real monochrome IR baby monitor crib scenes
     - `v5_blanket_towel`: crib quilts, gauze burp cloths & baby bath towels
  3. Person-Hand-Aware Copy-Paste (1,600 composites):
     - On rooms containing a `person` box, 55% of `baby bottle` / `pacifier` cutouts are
       pasted onto the person's upper-torso/hand region (with optional finger/edge occlusion),
       and 50% of Copy-Paste rooms are ALSO saved in ultra-dark IPC Night-IR (`mean=22..48 Q42-65`).
  4. Upgrades Night-IR training density from 17% -> ~38-42% (`mean=22..50`, `Q40-Q68`, 320-560px)
     AND exports 120 **interleaved 50% Night-IR / 50% Daylight letterbox-127** `.rgbchw`
     BPU calibration tensors so `hb_mapper` calibrates both Night-IR & daylight accurately!
"""
import argparse
import hashlib
import inspect
import json
import os
import random
import shutil
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
import torch
from PIL import Image
from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor
from ultralytics import YOLO

CLASSES_V5 = [
    "baby bottle",        # 0
    "pacifier",           # 1
    "diaper",             # 2
    "wet wipes",          # 3
    "formula can",        # 4
    "bib",                # 5
    "bottle warmer",      # 6
    "crib",               # 7
    "stroller",           # 8
    "blanket",            # 9
    "pillow",             # 10
    "towel",              # 11
    "teddy bear",         # 12
    "person",             # 13
    "bed",                # 14
    "chair",              # 15
    "couch",              # 16
    "dining table",       # 17
    "wardrobe",           # 18
    "bottle",             # 19
    "cup",                # 20
    "bowl",               # 21
    "spoon",              # 22
    "cell phone",         # 23
    "laptop",             # 24
    "tv",                 # 25
    "book",               # 26
    "backpack",           # 27
    "breast pump",        # 28
    "changing pad",       # 29
    "high chair",         # 30
    "thermometer",        # 31
    "baby sleeping bag",  # 32
    "bed rail",           # 33
    "thermos",            # 34
    "tissue box",         # 35
]

COCO80_TO_V5 = {
    0: 13, 39: 19, 41: 20, 44: 22, 45: 21, 56: 15, 57: 16, 59: 14,
    60: 17, 62: 25, 63: 24, 67: 23, 73: 26, 77: 12, 24: 27,
}

# Bucket-specific GroundingDINO prompts + exact label routing so domain-known
# buckets (e.g. capped glass baby bottles & changing pads) never mis-route!
V5_BUCKET_CONFIG = {
    "v5_nurse_feeding_occluded": {
        "prompt": "baby bottle. feeding bottle. milk bottle. bottle.",
        "min_score": 0.23,
        "target_cid": 0,
        "max_area": 0.45,
        "require_target": True,
        "suppress_coco": {19, 20},
    },
    "v5_capped_glass_bottle": {
        "prompt": "baby bottle. feeding bottle. bottle. glass bottle. flask.",
        "min_score": 0.24,
        "target_cid": 0,
        "max_area": 0.85,
        "require_target": True,
        "suppress_coco": {19, 20},
    },
    "v5_diaper_confinement": {
        "prompt": "diaper. baby diaper. nappy. changing pad.",
        "min_score": 0.24,
        "target_cid": 2,
        "secondary_map": {"changing pad": 29, "pad": 29},
        "max_area": 0.72,
        "require_target": True,
        "suppress_coco": set(),
    },
    "v5_changing_pad": {
        "prompt": "changing pad. waterproof mat. baby mat. pad. mat. quilted mat.",
        "min_score": 0.22,
        "target_cid": 29,
        "max_area": 0.92,
        "require_target": True,
        "suppress_coco": set(),
    },
    "v5_hard_neg_smart_thermos": {
        "prompt": "thermos. vacuum flask. water bottle. electric kettle. kettle. tumbler. mug. cup.",
        "min_score": 0.25,
        "target_cid": 34,
        "secondary_map": {"cup": 20, "mug": 20, "tumbler": 20},
        "max_area": 0.88,
        "require_target": True,
        "suppress_coco": {19, 20},
    },
    "v5_night_ir_monitor": {
        "prompt": "baby crib. crib. blanket. pillow.",
        "min_score": 0.28,
        "target_cid": 7,
        "secondary_map": {"blanket": 9, "pillow": 10},
        "max_area": 0.94,
        "require_target": False,
        "suppress_coco": set(),
    },
    "v5_blanket_towel": {
        "prompt": "blanket. quilt. towel. bath towel. cloth. baby crib.",
        "min_score": 0.26,
        "target_cid": 9,
        "secondary_map": {"towel": 11, "cloth": 11, "crib": 7},
        "max_area": 0.92,
        "require_target": True,
        "suppress_coco": set(),
    },
}


def xyxy_to_yolo(x1, y1, x2, y2, w, h):
    x1 = max(0.0, min(float(w), float(x1)))
    y1 = max(0.0, min(float(h), float(y1)))
    x2 = max(0.0, min(float(w), float(x2)))
    y2 = max(0.0, min(float(h), float(y2)))
    bw = (x2 - x1) / float(w)
    bh = (y2 - y1) / float(h)
    if bw < 0.012 or bh < 0.012 or bw > 0.99 or bh > 0.99:
        return None
    return ((x1 + x2) * 0.5 / float(w), (y1 + y2) * 0.5 / float(h), bw, bh)


def box_iou_yolo(a, b):
    ax1, ay1, ax2, ay2 = a[0] - a[2] / 2, a[1] - a[3] / 2, a[0] + a[2] / 2, a[1] + a[3] / 2
    bx1, by1, bx2, by2 = b[0] - b[2] / 2, b[1] - b[3] / 2, b[0] + b[2] / 2, b[1] + b[3] / 2
    ix = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    iy = max(0.0, min(ay2, by2) - max(ay1, by1))
    inter = ix * iy
    u = a[2] * a[3] + b[2] * b[3] - inter
    return inter / u if u > 0 else 0.0


def _post_process_gdino(processor, outputs, input_ids, box_thr, text_thr, target_sizes):
    fn = processor.post_process_grounded_object_detection
    sig = inspect.signature(fn).parameters
    kw = {"text_threshold": text_thr, "target_sizes": target_sizes}
    if "threshold" in sig:
        kw["threshold"] = box_thr
    else:
        kw["box_threshold"] = box_thr
    return fn(outputs, input_ids, **kw)


def make_ipc_night_ir(img_bgr, rng):
    """Realistic TP-LINK IPC Sub-Stream Night-IR: 320-560px low-res + dark IR luma 22..50 + ISO noise + JPEG Q40-Q68."""
    h, w = img_bgr.shape[:2]
    if rng.random() < 0.80:
        target_w = int(rng.uniform(320, 560))
        sc = min(1.0, target_w / float(max(1, w)))
        if sc < 0.95:
            sm = cv2.resize(img_bgr, (max(64, int(w * sc)), max(64, int(h * sc))), interpolation=cv2.INTER_AREA)
            img_bgr = cv2.resize(sm, (w, h), interpolation=cv2.INTER_LINEAR)
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    target_luma = float(rng.uniform(22.0, 50.0))
    dark = gray * (target_luma / max(1.0, float(gray.mean())))
    sigma = float(rng.uniform(5.0, 12.5))
    noisy = np.clip(dark + rng.normal(0.0, sigma, dark.shape), 0, 255).astype(np.uint8)
    bgr_ir = cv2.cvtColor(noisy, cv2.COLOR_GRAY2BGR)
    if rng.random() < 0.22:
        k = int(rng.choice([3, 5]))
        ker = np.zeros((k, k), dtype=np.float32)
        if rng.random() < 0.5:
            ker[k // 2, :] = 1.0 / k
        else:
            ker[:, k // 2] = 1.0 / k
        bgr_ir = cv2.filter2D(bgr_ir, -1, ker)
    q = int(rng.integers(40, 69))
    ok, enc = cv2.imencode(".jpg", bgr_ir, [cv2.IMWRITE_JPEG_QUALITY, q])
    return cv2.imdecode(enc, cv2.IMREAD_COLOR) if ok else bgr_ir


def make_daylight_ipc_lowres(img_bgr, rng):
    h, w = img_bgr.shape[:2]
    sc = min(1.0, rng.uniform(360, 560) / float(max(1, w)))
    if sc < 0.95:
        sm = cv2.resize(img_bgr, (max(64, int(w * sc)), max(64, int(h * sc))), interpolation=cv2.INTER_AREA)
        img_bgr = cv2.resize(sm, (w, h), interpolation=cv2.INTER_LINEAR)
    q = int(rng.integers(46, 70))
    ok, enc = cv2.imencode(".jpg", img_bgr, [cv2.IMWRITE_JPEG_QUALITY, q])
    return cv2.imdecode(enc, cv2.IMREAD_COLOR) if ok else img_bgr


def is_uniform_white_bg(img_bgr):
    h, w = img_bgr.shape[:2]
    b = max(4, min(h, w) // 25)
    border = np.concatenate([
        img_bgr[:b, :, :].reshape(-1, 3), img_bgr[-b:, :, :].reshape(-1, 3),
        img_bgr[:, :b, :].reshape(-1, 3), img_bgr[:, -b:, :].reshape(-1, 3),
    ], axis=0)
    return float(border.mean()) > 225.0 and float(border.std()) < 28.0


def extract_clean_cutout(img_bgr, yolo_box):
    h, w = img_bgr.shape[:2]
    cx, cy, bw, bh = yolo_box
    x1 = max(0, int((cx - bw / 2) * w) - 4)
    y1 = max(0, int((cy - bh / 2) * h) - 4)
    x2 = min(w, int((cx + bw / 2) * w) + 4)
    y2 = min(h, int((cy + bh / 2) * h) + 4)
    crop = img_bgr[y1:y2, x1:x2]
    if crop.shape[0] < 32 or crop.shape[1] < 32:
        return None
    corners = np.vstack([crop[:4, :4].reshape(-1, 3), crop[:4, -4:].reshape(-1, 3),
                         crop[-4:, :4].reshape(-1, 3), crop[-4:, -4:].reshape(-1, 3)])
    bg = np.median(corners, axis=0).astype(np.float32)
    dist = np.linalg.norm(crop.astype(np.float32) - bg, axis=2)
    mask = (dist > 20.0).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None
    biggest = max(cnts, key=cv2.contourArea)
    ar = cv2.contourArea(biggest) / float(crop.shape[0] * crop.shape[1])
    if ar < 0.16 or ar > 0.96:
        return None
    cm = np.zeros_like(mask)
    cv2.drawContours(cm, [biggest], -1, 255, thickness=cv2.FILLED)
    return crop, cv2.GaussianBlur(cm, (3, 3), 0)


def paste_cutouts_person_aware(room_bgr, room_boxes, cutout_pool, rng):
    """Paste nursery & distractor cutouts onto wide-angle rooms; for `baby bottle`/`pacifier`,
    place 55% directly near/on detected `person` upper torso/hands to simulate handheld feeding!
    """
    out = room_bgr.copy()
    rh, rw = out.shape[:2]
    new_boxes = list(room_boxes)
    person_boxes = [b[1:] for b in room_boxes if b[0] == 13]

    for _ in range(rng.choice([1, 2, 2, 3])):
        cid, crop, mask = rng.choice(cutout_pool)
        ang = rng.uniform(-70.0, 70.0) if cid in (0, 1, 2, 31) else rng.uniform(-18.0, 18.0)
        ch, cw = crop.shape[:2]
        M = cv2.getRotationMatrix2D((cw / 2.0, ch / 2.0), ang, 1.0)
        ca, sa = abs(M[0, 0]), abs(M[0, 1])
        nw, nh = int(ch * sa + cw * ca), int(ch * ca + cw * sa)
        M[0, 2] += (nw - cw) / 2.0
        M[1, 2] += (nh - ch) / 2.0
        rcrop = cv2.warpAffine(crop, M, (nw, nh), borderMode=cv2.BORDER_REPLICATE)
        rmask = cv2.warpAffine(mask, M, (nw, nh), borderValue=0)

        target_side = int(min(rw, rh) * rng.uniform(0.055, 0.22))
        sc = target_side / float(max(nw, nh))
        tw, th = max(14, int(nw * sc)), max(14, int(nh * sc))
        if tw >= rw - 8 or th >= rh - 8:
            continue
        rcrop = cv2.resize(rcrop, (tw, th), interpolation=cv2.INTER_AREA)
        rmask = cv2.resize(rmask, (tw, th), interpolation=cv2.INTER_AREA)

        rl = float(cv2.cvtColor(out, cv2.COLOR_BGR2GRAY).mean())
        pl = max(1.0, float(cv2.cvtColor(rcrop, cv2.COLOR_BGR2GRAY).mean()))
        gain = np.clip((rl / pl) * rng.uniform(0.85, 1.15), 0.55, 1.35)
        rcrop = np.clip(rcrop.astype(np.float32) * gain, 0, 255).astype(np.uint8)
        if rng.random() < 0.35:
            rcrop = cv2.GaussianBlur(rcrop, (3, 3), 0)

        # Person-hand-aware placement for feeding bottles & pacifiers!
        if cid in (0, 1) and person_boxes and rng.random() < 0.58:
            pcx, pcy, pbw, pbh = rng.choice(person_boxes)
            x_min = max(4, int((pcx - pbw * 0.55) * rw))
            x_max = min(rw - tw - 4, int((pcx + pbw * 0.55) * rw))
            y_min = max(4, int((pcy - pbh * 0.35) * rh))
            y_max = min(rh - th - 4, int((pcy + pbh * 0.25) * rh))
            px = rng.randint(x_min, x_max) if x_max > x_min else rng.randint(4, rw - tw - 4)
            py = rng.randint(y_min, y_max) if y_max > y_min else rng.randint(4, rh - th - 4)
            # 25% simulate partial finger/hand occlusion strip across lower half of baby bottle!
            if cid == 0 and rng.random() < 0.25 and th >= 24:
                occ_y1 = int(th * rng.uniform(0.42, 0.68))
                occ_y2 = min(th, occ_y1 + int(th * rng.uniform(0.16, 0.28)))
                rmask[occ_y1:occ_y2, :] = 0
        else:
            px = rng.randint(4, rw - tw - 4)
            py = rng.randint(4, rh - th - 4)

        soft_mask = cv2.GaussianBlur(rmask, (rng.choice([3, 5]),) * 2, 0)
        sx, sy = min(rw - tw - 1, px + rng.randint(2, 4)), min(rh - th - 1, py + rng.randint(2, 4))
        shad_a = (cv2.GaussianBlur(rmask, (9, 9), 0).astype(np.float32) / 255.0)[:, :, None] * rng.uniform(0.18, 0.35)
        out[sy:sy + th, sx:sx + tw] = np.clip(out[sy:sy + th, sx:sx + tw].astype(np.float32) * (1.0 - shad_a), 0, 255).astype(np.uint8)

        alpha = (soft_mask.astype(np.float32) / 255.0)[:, :, None]
        out[py:py + th, px:px + tw] = np.clip(
            rcrop.astype(np.float32) * alpha + out[py:py + th, px:px + tw].astype(np.float32) * (1.0 - alpha), 0, 255
        ).astype(np.uint8)

        ys, xs = np.where(rmask > 40)
        if xs.size >= 20:
            yb = xyxy_to_yolo(px + xs.min(), py + ys.min(), px + xs.max(), py + ys.max(), rw, rh)
            if yb:
                new_boxes.append((cid, *yb))
    return out, new_boxes


def save_bpu_calib_letterbox_rgbchw(img_bgr, dst_path, sz=640):
    """Exact letterbox pad=127 matching `preprocess_letterbox_nv12` at BPU runtime!"""
    h, w = img_bgr.shape[:2]
    sc = min(sz / float(w), sz / float(h))
    nw, nh = max(2, int(round(w * sc))), max(2, int(round(h * sc)))
    px, py = (sz - nw) // 2, (sz - nh) // 2
    canvas = np.full((sz, sz, 3), 127, dtype=np.uint8)
    canvas[py:py + nh, px:px + nw] = cv2.resize(img_bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
    rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).transpose(2, 0, 1).astype(np.float32)
    dst_path.write_bytes(rgb.tobytes())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--v4-dataset", default=os.path.expanduser("~/babycare-nursery-train/yolo_dataset_v4"))
    ap.add_argument("--v5-manifest", default=os.path.expanduser("~/babycare-nursery-train/v5_extra_raw/manifest_v5_extra.json"))
    ap.add_argument("--eval-v1-dir", default=os.path.expanduser("~/babycare-nursery-train/eval_v1_ood"))
    ap.add_argument("--out-dir", default=os.path.expanduser("~/babycare-nursery-train/yolo_dataset_v5"))
    ap.add_argument("--gdino-dir", default=os.path.expanduser("~/babycare-nursery-train/gdino_tiny"))
    ap.add_argument("--coco-teacher", default=os.path.expanduser("~/babycare-nursery-train/weights/yolo11m.pt"))
    ap.add_argument("--max-copypaste", type=int, default=1600)
    ap.add_argument("--val-ratio", type=float, default=0.10)
    ap.add_argument("--seed", type=int, default=55)
    args = ap.parse_args()

    # Strict 0.00% leakage guard against ALL 1,151 Eval-V1 OOD SHA-256 hashes!
    eval_shas = set()
    for dp, _, fns in os.walk(args.eval_v1_dir):
        for fn in fns:
            if fn.lower().endswith((".jpg", ".jpeg", ".png")):
                eval_shas.add(hashlib.sha256(open(os.path.join(dp, fn), "rb").read()).hexdigest()[:16])
    print(f"V5 Build Leakage Guard: {len(eval_shas)} Eval-V1 OOD hashes strictly blocked!", flush=True)

    out = Path(args.out_dir)
    if out.exists():
        shutil.rmtree(out)
    for sp in ("train", "val"):
        (out / "images" / sp).mkdir(parents=True, exist_ok=True)
        (out / "labels" / sp).mkdir(parents=True, exist_ok=True)
    cal_dir = out / "calibration_data_rgb_f32_640"
    cal_dir.mkdir(parents=True, exist_ok=True)

    rng = random.Random(args.seed)
    np_rng = np.random.default_rng(args.seed)
    class_counts = Counter()
    coco_room_pool = []
    cutout_pool = []
    ir_calib_pool = []
    day_calib_pool = []
    n_train = n_val = n_ir = n_lowres = n_cp = 0

    # 1. Import verified V4 RGB base (0..35), skipping old _ipcir/_ipclr/copypaste so we re-synthesize 40% Night-IR!
    v4_root = Path(args.v4_dataset)
    print("1. Importing verified V4 RGB base (36 classes) + generating 40%-density IPC Night-IR...", flush=True)
    for sp in ("train", "val"):
        for img_p in sorted((v4_root / "images" / sp).glob("*.jpg")):
            name = img_p.name
            if "_ipcir" in name or "_ipclr" in name or "_nightir" in name or "copypaste_" in name:
                continue
            sha = hashlib.sha256(img_p.read_bytes()).hexdigest()[:16]
            if sha in eval_shas:
                continue
            lbl_p = v4_root / "labels" / sp / f"{img_p.stem}.txt"
            lbl_txt = lbl_p.read_text(encoding="utf-8") if lbl_p.is_file() else ""
            boxes = []
            cids_in_img = set()
            for line in lbl_txt.splitlines():
                ps = line.split()
                if len(ps) == 5:
                    cid = int(ps[0])
                    boxes.append((cid, float(ps[1]), float(ps[2]), float(ps[3]), float(ps[4])))
                    class_counts[cid] += 1
                    cids_in_img.add(cid)

            dst_img = out / "images" / sp / name
            shutil.copy2(img_p, dst_img)
            (out / "labels" / sp / f"{img_p.stem}.txt").write_text(lbl_txt, encoding="utf-8")

            if sp == "val":
                n_val += 1
            else:
                n_train += 1
                if name.startswith("coco_indoor_"):
                    coco_room_pool.append((str(dst_img), boxes))
                # Collect cutouts for bottle, pacifier, diaper, wipes, formula, changing_pad, thermos, tissue_box
                if len(cutout_pool) < 420 and any(c in cids_in_img for c in (0, 1, 2, 3, 4, 28, 31, 34, 35)):
                    im = cv2.imread(str(dst_img))
                    if im is not None and is_uniform_white_bg(im):
                        for b in boxes:
                            if b[0] in (0, 1, 2, 3, 4, 28, 31, 34, 35):
                                cut = extract_clean_cutout(im, b[1:])
                                if cut is not None:
                                    cutout_pool.append((b[0], cut[0], cut[1]))
                                    break
                # Heavy 40%-density Night-IR Q40-68 on ALL core nursery scenes (65% on bottle/diaper/crib/pacifier/wipes!)
                is_core = bool(cids_in_img & {0, 1, 2, 3, 7, 9, 29, 32, 33})
                ir_p = 0.65 if is_core else 0.25
                if rng.random() < ir_p:
                    im = cv2.imread(str(dst_img))
                    if im is not None:
                        ir_im = make_ipc_night_ir(im, np_rng)
                        ir_path = out / "images" / "train" / f"{img_p.stem}_ipcir.jpg"
                        cv2.imwrite(str(ir_path), ir_im, [cv2.IMWRITE_JPEG_QUALITY, 90])
                        (out / "labels" / "train" / f"{img_p.stem}_ipcir.txt").write_text(lbl_txt, encoding="utf-8")
                        n_ir += 1
                        if is_core and len(ir_calib_pool) < 45:
                            ir_calib_pool.append(str(ir_path))
                if is_core and len(day_calib_pool) < 45:
                    day_calib_pool.append(str(dst_img))
    print(f"   Imported V4 RGB: train={n_train}, val={n_val}, ipc_ir={n_ir}, cutouts={len(cutout_pool)}", flush=True)

    # 2. Dual-teacher cross-label ALL brand-new zero-leakage V5 surgical photos!
    m5 = json.load(open(args.v5_manifest, encoding="utf-8"))
    v5_items = m5.get("items", [])
    print(f"2. Cross-labeling {len(v5_items)} brand-new zero-leakage V5 surgical photos on RTX 5080...", flush=True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    coco_yolo = YOLO(args.coco_teacher)
    processor = AutoProcessor.from_pretrained(args.gdino_dir)
    gdino = AutoModelForZeroShotObjectDetection.from_pretrained(args.gdino_dir).to(device)
    gdino.eval()

    v5_by_bucket = {}
    for idx, it in enumerate(v5_items):
        fp = it["file"]
        if not os.path.isfile(fp):
            continue
        sha = hashlib.sha256(open(fp, "rb").read()).hexdigest()[:16]
        if sha in eval_shas:
            continue
        im = cv2.imread(fp)
        if im is None or im.shape[0] < 160 or im.shape[1] < 160:
            continue
        h, w = im.shape[:2]
        bucket = it["bucket"]
        cfg = V5_BUCKET_CONFIG.get(bucket)
        if not cfg:
            continue

        boxes = []
        gd_boxes = []
        try:
            pil_im = Image.fromarray(cv2.cvtColor(im, cv2.COLOR_BGR2RGB))
            inputs = processor(images=pil_im, text=cfg["prompt"], return_tensors="pt").to(device)
            with torch.no_grad():
                outputs = gdino(**inputs)
            res = _post_process_gdino(processor, outputs, inputs.input_ids, cfg["min_score"], 0.20, [(h, w)])[0]
            tlbls = res.get("text_labels") or res.get("labels") or []
            sec_map = cfg.get("secondary_map", {})
            for bx, sc, rlbl in zip(res["boxes"].cpu().tolist(), res["scores"].cpu().tolist(), tlbls):
                if sc < cfg["min_score"]:
                    continue
                rl = str(rlbl or "").strip().lower()
                cid = cfg["target_cid"]
                for sk, scid in sec_map.items():
                    if sk in rl:
                        cid = scid
                        break
                yb = xyxy_to_yolo(bx[0], bx[1], bx[2], bx[3], w, h)
                if not yb:
                    continue
                if yb[2] * yb[3] > cfg["max_area"]:
                    continue
                if any(b[0] == cid and box_iou_yolo(b[1:], yb) > 0.55 for b in boxes):
                    continue
                boxes.append((cid, *yb))
                gd_boxes.append((cid, *yb))
        except Exception:
            pass

        # Clean foreground fallback ONLY for white-bg changing-pad product images when GDINO misses!
        if bucket == "v5_changing_pad" and not gd_boxes and is_uniform_white_bg(im):
            cut = extract_clean_cutout(im, (0.5, 0.5, 0.94, 0.94))
            if cut is not None:
                ys, xs = np.where(cut[1] > 40)
                if xs.size >= 400:
                    yb = xyxy_to_yolo(xs.min(), ys.min(), xs.max(), ys.max(), w, h)
                    if yb and 0.12 <= yb[2] * yb[3] <= 0.90:
                        boxes.append((29, *yb))
                        gd_boxes.append((29, *yb))

        # Fill all 15 COCO everyday classes with smart bucket conflict resolution
        try:
            yp = coco_yolo.predict(im, imgsz=640, conf=0.32, verbose=False)[0]
            if yp.boxes is not None and len(yp.boxes) > 0:
                for bx, cc in zip(yp.boxes.xyxy.cpu().tolist(), yp.boxes.cls.cpu().tolist()):
                    mapped = COCO80_TO_V5.get(int(cc))
                    if mapped is None:
                        continue
                    yb = xyxy_to_yolo(bx[0], bx[1], bx[2], bx[3], w, h)
                    if not yb:
                        continue
                    if mapped in cfg["suppress_coco"] and any(box_iou_yolo(nb[1:], yb) > 0.25 for nb in gd_boxes):
                        continue
                    if any(b[0] == mapped and box_iou_yolo(b[1:], yb) > 0.55 for b in boxes):
                        continue
                    boxes.append((mapped, *yb))
        except Exception:
            pass

        if cfg["require_target"] and not any(b[0] == cfg["target_cid"] for b in boxes):
            continue
        if not boxes:
            continue

        # Harvest extra high-value cutouts (capped glass bottles + changing pads + smart thermoses!)
        if len(cutout_pool) < 620 and bucket in ("v5_capped_glass_bottle", "v5_changing_pad", "v5_hard_neg_smart_thermos"):
            if is_uniform_white_bg(im):
                for b in gd_boxes:
                    if b[0] in (0, 29, 34):
                        cut = extract_clean_cutout(im, b[1:])
                        if cut is not None:
                            cutout_pool.append((b[0], cut[0], cut[1]))
                            break

        v5_by_bucket.setdefault(bucket, []).append({"file": fp, "bucket": bucket, "sha": sha, "boxes": boxes})
        for b in boxes:
            class_counts[b[0]] += 1
        if (idx + 1) % 500 == 0 or (idx + 1) == len(v5_items):
            print(
                f"   V5 cross-labeled {idx+1}/{len(v5_items)} | bottle={class_counts[0]} diaper={class_counts[2]} "
                f"pad={class_counts[29]} thermos={class_counts[34]} blanket={class_counts[9]} towel={class_counts[11]}",
                flush=True,
            )

    # Write V5 extra train/val + HEAVY 70% Night-IR on surgical buckets!
    for bucket, rows in sorted(v5_by_bucket.items()):
        rng.shuffle(rows)
        val_k = max(2, int(round(len(rows) * args.val_ratio))) if len(rows) >= 12 else 1
        for i, row in enumerate(rows):
            sp = "val" if i < val_k else "train"
            im = cv2.imread(row["file"])
            if im is None:
                continue
            hh, ww = im.shape[:2]
            if max(hh, ww) > 960:
                sc = 960.0 / max(hh, ww)
                im = cv2.resize(im, (int(ww * sc), int(hh * sc)), interpolation=cv2.INTER_AREA)
            stem = f"v5_{bucket}_{row['sha']}"
            lbl_txt = "\n".join(f"{b[0]} {b[1]:.6f} {b[2]:.6f} {b[3]:.6f} {b[4]:.6f}" for b in row["boxes"]) + "\n"
            dst_rgb = out / "images" / sp / f"{stem}.jpg"
            cv2.imwrite(str(dst_rgb), im, [cv2.IMWRITE_JPEG_QUALITY, 90])
            (out / "labels" / sp / f"{stem}.txt").write_text(lbl_txt, encoding="utf-8")
            if sp == "val":
                n_val += 1
            else:
                n_train += 1
                if len(day_calib_pool) < 60:
                    day_calib_pool.append(str(dst_rgb))
                # 75% Night-IR on surgical feeding/capped/diaper/pad/blanket scenes!
                ir_p = 0.75 if bucket != "v5_night_ir_monitor" else 0.25
                if rng.random() < ir_p:
                    ir_im = make_ipc_night_ir(im, np_rng)
                    dst_ir = out / "images" / "train" / f"{stem}_ipcir.jpg"
                    cv2.imwrite(str(dst_ir), ir_im, [cv2.IMWRITE_JPEG_QUALITY, 90])
                    (out / "labels" / "train" / f"{stem}_ipcir.txt").write_text(lbl_txt, encoding="utf-8")
                    n_ir += 1
                    if len(ir_calib_pool) < 60:
                        ir_calib_pool.append(str(dst_ir))
                if bucket in ("v5_nurse_feeding_occluded", "v5_capped_glass_bottle", "v5_diaper_confinement") and rng.random() < 0.30:
                    lr_im = make_daylight_ipc_lowres(im, np_rng)
                    cv2.imwrite(str(out / "images" / "train" / f"{stem}_ipclr.jpg"), lr_im, [cv2.IMWRITE_JPEG_QUALITY, 90])
                    (out / "labels" / "train" / f"{stem}_ipclr.txt").write_text(lbl_txt, encoding="utf-8")
                    n_lowres += 1

    # 3. Synthesize 1,600 person-hand-aware wide-angle room Copy-Paste images (50% ultra-dark Night-IR!)
    if cutout_pool and coco_room_pool and args.max_copypaste > 0:
        print(f"3. Synthesizing {args.max_copypaste} person-hand-aware Copy-Paste rooms from {len(cutout_pool)} cutouts (50% Night-IR)...", flush=True)
        for k in range(args.max_copypaste):
            rpath, rboxes = rng.choice(coco_room_pool)
            rim = cv2.imread(rpath)
            if rim is None:
                continue
            cim, cboxes = paste_cutouts_person_aware(rim, rboxes, cutout_pool, rng)
            is_ir = (k % 2 == 0)
            if is_ir:
                cim = make_ipc_night_ir(cim, np_rng)
            elif rng.random() < 0.30:
                cim = make_daylight_ipc_lowres(cim, np_rng)
            stem = f"v5_copypaste_{'ir' if is_ir else 'day'}_{k:04d}"
            cv2.imwrite(str(out / "images" / "train" / f"{stem}.jpg"), cim, [cv2.IMWRITE_JPEG_QUALITY, 88])
            (out / "labels" / "train" / f"{stem}.txt").write_text(
                "\n".join(f"{b[0]} {b[1]:.6f} {b[2]:.6f} {b[3]:.6f} {b[4]:.6f}" for b in cboxes) + "\n", encoding="utf-8"
            )
            n_cp += 1

    # 4. Write 120 interleaved 50% Night-IR / 50% Daylight letterbox-127 BPU calibration tensors!
    rng.shuffle(ir_calib_pool)
    rng.shuffle(day_calib_pool)
    n_calib = 0
    for i in range(60):
        for tag, pool in (("ir", ir_calib_pool), ("day", day_calib_pool)):
            if i < len(pool):
                im = cv2.imread(pool[i])
                if im is not None:
                    save_bpu_calib_letterbox_rgbchw(im, cal_dir / f"cal_{n_calib:03d}_{tag}.rgbchw")
                    n_calib += 1

    yaml_text = (
        f"path: {out}\n"
        f"train: images/train\n"
        f"val: images/val\n"
        f"nc: {len(CLASSES_V5)}\n"
        f"names:\n" + "".join(f"  {i}: {name}\n" for i, name in enumerate(CLASSES_V5))
    )
    (out / "dataset.yaml").write_text(yaml_text, encoding="utf-8")
    (out / "nursery_v5_vocab.json").write_text(json.dumps(CLASSES_V5, ensure_ascii=False, indent=2), encoding="utf-8")
    stats = {
        "nc": len(CLASSES_V5),
        "train_total": n_train + n_ir + n_lowres + n_cp,
        "train_rgb": n_train,
        "train_ipc_night_ir_q40_68": n_ir,
        "train_ipc_day_lowres": n_lowres,
        "train_copypaste_rooms": n_cp,
        "val_total": n_val,
        "bpu_calib_rgbchw": n_calib,
        "cutouts_used": len(cutout_pool),
        "class_box_counts": {CLASSES_V5[k]: int(class_counts[k]) for k in range(len(CLASSES_V5))},
    }
    (out / "dataset_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== V5 36-CLASS PRODUCT DATASET BUILD COMPLETE ===", flush=True)
    print(json.dumps(stats, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
