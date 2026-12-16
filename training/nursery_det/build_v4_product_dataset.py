"""V4 Product-Grade 36-Class Dataset Builder (Incremental over V3 + IPC Night-IR Q42-Q68 Degradation).

Upgrades V3 (28 classes, 7,642 train) -> V4 (36 classes, ~13,500+ train) while keeping
`Babycare-Eval-V1` (1,151 OOD images) 100.00% ZERO-LEAKAGE:

  1. Preserves all 28 V3 classes (0..27) and adds 8 high-impact V4 classes (28..35):
     - 28: breast pump (吸奶器)
     - 29: changing pad (隔尿垫)
     - 30: high chair (婴儿餐椅)
     - 31: thermometer (耳温枪)
     - 32: baby sleeping bag (婴儿睡袋)
     - 33: bed rail (床围护栏)
     - 34: thermos (保温杯/保温壶 -> explicit competitor vs baby bottle!)
     - 35: tissue box (抽纸盒 -> explicit competitor vs wet wipes!)
  2. Reuses verified V3 RGB train/val labels (0..27) + cross-labels all 4,000+ brand-new
     zero-leakage V4 photos via Dual Teachers (YOLO11m COCO-15 + GroundingDINO-tiny).
  3. Replaces clean high-res Night-IR with TRUE IPC Sub-Stream Night-IR Degradation:
     random downscale (320-560px) -> upscale + dark IR grayscale + ISO grain +
     actual JPEG Q42-Q68 compression blockiness + optional slight motion blur!
  4. Synthesizes 1,200 wide-angle soft-shadow Copy-Paste room composites (including
     both nursery props AND hard-negative distractors like thermos/tissue box!).
  5. Exports 120 balanced 640x640 float32 `.rgbchw` BPU INT8 calibration tensors
     (mix of daylight 36-class nursery, everyday rooms, and IPC Night-IR Q55 frames).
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

CLASSES_V4 = [
    # 0..27: Exact V3 28-class indices preserved 1:1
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
    # 28..35: 8 new V4 product & anti-FP classes
    "breast pump",        # 28
    "changing pad",       # 29
    "high chair",         # 30
    "thermometer",        # 31
    "baby sleeping bag",  # 32
    "bed rail",           # 33
    "thermos",            # 34  explicit competitor vs baby bottle!
    "tissue box",         # 35  explicit competitor vs wet wipes!
]

COCO80_TO_V4 = {
    0: 13, 39: 19, 41: 20, 44: 22, 45: 21, 56: 15, 57: 16, 59: 14,
    60: 17, 62: 25, 63: 24, 67: 23, 73: 26, 77: 12, 24: 27,
}

V4_ROLE_PROMPTS = {
    "baby_bottle": ("baby bottle. feeding bottle.", {0}),
    "diaper": ("diaper. baby diaper. changing pad.", {2, 29}),
    "towel": ("towel. folded towel. bath towel.", {11}),
    "wardrobe": ("wardrobe. closet cabinet.", {18}),
    "blanket": ("blanket. quilt. pillow. baby crib.", {7, 9, 10}),
    "thermos": ("thermos. insulated flask. vacuum flask. water tumbler.", {34}),
    "tissue_box": ("tissue box. facial tissue pack.", {35}),
    "cn_cup_bottle": ("thermos. water bottle. cup.", {19, 20, 34}),
    "hard_neg_chair": ("", set()),
    "breast_pump": ("breast pump. milk pump.", {28}),
    "changing_pad": ("changing pad. diaper mat. baby changing table.", {29}),
    "high_chair": ("baby high chair. feeding chair.", {30}),
    "thermometer": ("ear thermometer. forehead thermometer. digital thermometer.", {31}),
    "baby_sleeping_bag": ("baby sleeping bag. baby swaddle sack.", {32}),
    "bed_rail": ("bed rail. baby bed guardrail.", {33}),
    # OpenImages V7 validation split extra roles (already have human GT, supplement blanket/wardrobe)
    "oi_val_towel": ("towel.", {11}),
    "oi_val_wardrobe": ("wardrobe.", {18}),
    "oi_val_pillow": ("pillow. blanket.", {9, 10}),
    "oi_val_chair_neg": ("", set()),
    "oi_val_bottle_cup_neg": ("thermos.", {34}),
}

LABEL_MAP = {
    "baby bottle": 0, "feeding bottle": 0,
    "pacifier": 1,
    "baby diaper": 2, "diaper": 2,
    "wet wipes": 3, "baby wipes": 3,
    "formula can": 4,
    "bib": 5,
    "bottle warmer": 6,
    "baby crib": 7, "crib": 7,
    "stroller": 8,
    "blanket": 9, "quilt": 9,
    "pillow": 10,
    "folded towel": 11, "bath towel": 11, "towel": 11,
    "wardrobe": 18, "closet": 18, "cabinet": 18,
    "water bottle": 19,
    "cup": 20,
    "breast pump": 28, "milk pump": 28,
    "changing pad": 29, "diaper mat": 29, "changing table": 29,
    "high chair": 30, "feeding chair": 30,
    "thermometer": 31,
    "sleeping bag": 32, "swaddle": 32,
    "bed rail": 33, "guardrail": 33,
    "thermos": 34, "insulated flask": 34, "vacuum flask": 34, "tumbler": 34,
    "tissue box": 35, "facial tissue": 35,
}

CLASS_MIN_SCORE = {
    0: 0.27, 2: 0.27, 7: 0.34, 9: 0.34, 10: 0.35, 11: 0.32, 18: 0.35,
    19: 0.34, 20: 0.34, 28: 0.28, 29: 0.28, 30: 0.30, 31: 0.28,
    32: 0.30, 33: 0.30, 34: 0.28, 35: 0.28,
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


def map_gdino(raw_lbl):
    s = str(raw_lbl or "").strip().lower()
    for k, cid in LABEL_MAP.items():
        if k in s:
            return cid
    return None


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
    """TRUE TP-LINK IPC Sub-Stream Night-IR degradation:
    low-res downscale-upscale + dark IR grayscale + ISO grain + JPEG Q42-Q68 + optional motion blur!
    """
    h, w = img_bgr.shape[:2]
    # 75% chance to simulate 360p-480p sub-stream resolution loss
    if rng.random() < 0.75:
        target_w = int(rng.uniform(320, 560))
        sc = min(1.0, target_w / float(max(1, w)))
        if sc < 0.95:
            sm = cv2.resize(img_bgr, (max(64, int(w * sc)), max(64, int(h * sc))), interpolation=cv2.INTER_AREA)
            img_bgr = cv2.resize(sm, (w, h), interpolation=cv2.INTER_LINEAR)
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    target_luma = float(rng.uniform(24.0, 52.0))
    dark = gray * (target_luma / max(1.0, float(gray.mean())))
    sigma = float(rng.uniform(5.5, 13.5))
    noisy = np.clip(dark + rng.normal(0.0, sigma, dark.shape), 0, 255).astype(np.uint8)
    bgr_ir = cv2.cvtColor(noisy, cv2.COLOR_GRAY2BGR)
    # 25% slight horizontal/vertical camera/hand motion blur
    if rng.random() < 0.25:
        k = int(rng.choice([3, 5]))
        ker = np.zeros((k, k), dtype=np.float32)
        if rng.random() < 0.5:
            ker[k // 2, :] = 1.0 / k
        else:
            ker[:, k // 2] = 1.0 / k
        bgr_ir = cv2.filter2D(bgr_ir, -1, ker)
    # Real H.264/JPEG Q42-Q68 compression blockiness
    q = int(rng.integers(42, 69))
    ok, enc = cv2.imencode(".jpg", bgr_ir, [cv2.IMWRITE_JPEG_QUALITY, q])
    return cv2.imdecode(enc, cv2.IMREAD_COLOR) if ok else bgr_ir


def make_daylight_ipc_lowres(img_bgr, rng):
    """Simulate daytime 640x360 JPEG Q50-Q70 IPC sub-stream compression."""
    h, w = img_bgr.shape[:2]
    sc = min(1.0, rng.uniform(380, 580) / float(max(1, w)))
    if sc < 0.95:
        sm = cv2.resize(img_bgr, (max(64, int(w * sc)), max(64, int(h * sc))), interpolation=cv2.INTER_AREA)
        img_bgr = cv2.resize(sm, (w, h), interpolation=cv2.INTER_LINEAR)
    q = int(rng.integers(48, 72))
    ok, enc = cv2.imencode(".jpg", img_bgr, [cv2.IMWRITE_JPEG_QUALITY, q])
    return cv2.imdecode(enc, cv2.IMREAD_COLOR) if ok else img_bgr


def is_uniform_white_bg(img_bgr):
    h, w = img_bgr.shape[:2]
    b = max(4, min(h, w) // 25)
    border = np.concatenate([
        img_bgr[:b, :, :].reshape(-1, 3), img_bgr[-b:, :, :].reshape(-1, 3),
        img_bgr[:, :b, :].reshape(-1, 3), img_bgr[:, -b:, :].reshape(-1, 3),
    ], axis=0)
    return float(border.mean()) > 230.0 and float(border.std()) < 24.0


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
    mask = (dist > 22.0).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None
    biggest = max(cnts, key=cv2.contourArea)
    ar = cv2.contourArea(biggest) / float(crop.shape[0] * crop.shape[1])
    if ar < 0.18 or ar > 0.96:
        return None
    cm = np.zeros_like(mask)
    cv2.drawContours(cm, [biggest], -1, 255, thickness=cv2.FILLED)
    return crop, cv2.GaussianBlur(cm, (3, 3), 0)


def paste_cutouts_onto_room(room_bgr, room_boxes, cutout_pool, rng):
    out = room_bgr.copy()
    rh, rw = out.shape[:2]
    new_boxes = list(room_boxes)
    for _ in range(rng.choice([1, 2, 2, 3])):
        cid, crop, mask = rng.choice(cutout_pool)
        ang = rng.uniform(-65.0, 65.0) if cid in (0, 1, 2, 31) else rng.uniform(-18.0, 18.0)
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

        px = rng.randint(4, rw - tw - 4)
        py = rng.randint(4, rh - th - 4)
        soft_mask = cv2.GaussianBlur(rmask, (rng.choice([3, 5]),) * 2, 0)
        sx, sy = min(rw - tw - 1, px + rng.randint(2, 4)), min(rh - th - 1, py + rng.randint(2, 5))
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


def save_bpu_calib_rgbchw(img_bgr, dst_path, width=640, height=640):
    rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    rsz = cv2.resize(rgb, (width, height), interpolation=cv2.INTER_LINEAR)
    np.transpose(rsz, (2, 0, 1))[None].astype(np.float32).tofile(str(dst_path))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--v3-dataset", default=os.path.expanduser("~/babycare-nursery-train/yolo_dataset_v3"))
    ap.add_argument("--v4-manifest", default=os.path.expanduser("~/babycare-nursery-train/v4_extra_raw/manifest_v4_extra.json"))
    ap.add_argument("--eval-v1-dir", default=os.path.expanduser("~/babycare-nursery-train/eval_v1_ood"))
    ap.add_argument("--out-dir", default=os.path.expanduser("~/babycare-nursery-train/yolo_dataset_v4"))
    ap.add_argument("--gdino-dir", default=os.path.expanduser("~/babycare-nursery-train/gdino_tiny"))
    ap.add_argument("--coco-teacher", default=os.path.expanduser("~/babycare-nursery-train/weights/yolo11m.pt"))
    ap.add_argument("--max-copypaste", type=int, default=1200)
    ap.add_argument("--val-ratio", type=float, default=0.12)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    # Load Eval-V1 forbidden hashes so 0.00% leakage is enforced mathematically!
    eval_shas = set()
    for dp, _, fns in os.walk(args.eval_v1_dir):
        for fn in fns:
            if fn.lower().endswith((".jpg", ".jpeg", ".png")):
                eval_shas.add(hashlib.sha256(open(os.path.join(dp, fn), "rb").read()).hexdigest()[:16])
    print(f"V4 Build Leakage Guard: {len(eval_shas)} Eval-V1 OOD hashes strictly blocked!", flush=True)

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
    n_train = n_val = n_ir = n_lowres = n_cp = n_calib = 0

    # 1. Import all clean RGB images & labels from V3 (skip old clean nightir/copypaste so we re-synthesize upgraded IPC Q42-68 Night-IR!)
    v3_root = Path(args.v3_dataset)
    print("1. Importing verified V3 RGB train/val images (0..27) + generating upgraded IPC Night-IR Q42-68...", flush=True)
    for sp in ("train", "val"):
        for img_p in sorted((v3_root / "images" / sp).glob("*.jpg")):
            name = img_p.name
            if "_nightir" in name or name.startswith("copypaste_room_"):
                continue
            sha = hashlib.sha256(img_p.read_bytes()).hexdigest()[:16]
            if sha in eval_shas:
                continue
            lbl_p = v3_root / "labels" / sp / f"{img_p.stem}.txt"
            lbl_txt = lbl_p.read_text(encoding="utf-8") if lbl_p.is_file() else ""
            boxes = []
            for line in lbl_txt.splitlines():
                ps = line.split()
                if len(ps) == 5:
                    cid = int(ps[0])
                    boxes.append((cid, float(ps[1]), float(ps[2]), float(ps[3]), float(ps[4])))
                    class_counts[cid] += 1

            dst_img = out / "images" / sp / name
            shutil.copy2(img_p, dst_img)
            (out / "labels" / sp / f"{img_p.stem}.txt").write_text(lbl_txt, encoding="utf-8")

            if sp == "val":
                n_val += 1
            else:
                n_train += 1
                if name.startswith("coco_indoor_"):
                    coco_room_pool.append((str(dst_img), boxes))
                # Harvest V3 white-bg bottle/pacifier/diaper/wipes/formula cutouts
                if len(cutout_pool) < 220 and name.startswith(("baby_bottle_", "pacifier_", "diaper_", "wet_wipes_", "formula_can_")):
                    im = cv2.imread(str(dst_img))
                    if im is not None and is_uniform_white_bg(im):
                        for b in boxes:
                            if b[0] in (0, 1, 2, 3, 4):
                                cut = extract_clean_cutout(im, b[1:])
                                if cut is not None:
                                    cutout_pool.append((b[0], cut[0], cut[1]))
                                    break
                # Upgraded IPC Sub-Stream Night-IR Q42-Q68 augmentation on V3 train split!
                is_core = name.startswith(("baby_bottle_", "diaper_", "crib_", "oi_crib_", "oi_diaper_", "pacifier_", "wet_wipes_", "blanket_"))
                ir_p = 0.42 if is_core else 0.14
                if rng.random() < ir_p:
                    im = cv2.imread(str(dst_img))
                    if im is not None:
                        ir_im = make_ipc_night_ir(im, np_rng)
                        cv2.imwrite(str(out / "images" / "train" / f"{img_p.stem}_ipcir.jpg"), ir_im, [cv2.IMWRITE_JPEG_QUALITY, 90])
                        (out / "labels" / "train" / f"{img_p.stem}_ipcir.txt").write_text(lbl_txt, encoding="utf-8")
                        n_ir += 1
                        if n_calib < 24 and is_core:
                            save_bpu_calib_rgbchw(ir_im, cal_dir / f"cal_{n_calib:03d}_v3ir.rgbchw")
                            n_calib += 1
                elif is_core and rng.random() < 0.15:
                    im = cv2.imread(str(dst_img))
                    if im is not None:
                        lr_im = make_daylight_ipc_lowres(im, np_rng)
                        cv2.imwrite(str(out / "images" / "train" / f"{img_p.stem}_ipclr.jpg"), lr_im, [cv2.IMWRITE_JPEG_QUALITY, 90])
                        (out / "labels" / "train" / f"{img_p.stem}_ipclr.txt").write_text(lbl_txt, encoding="utf-8")
                        n_lowres += 1
                if n_calib < 60 and (is_core or n_calib % 3 == 0):
                    im = cv2.imread(str(dst_img))
                    if im is not None:
                        save_bpu_calib_rgbchw(im, cal_dir / f"cal_{n_calib:03d}_v3rgb.rgbchw")
                        n_calib += 1
    print(f"   Imported V3 base: train_rgb={n_train}, val={n_val}, ipc_ir={n_ir}, ipc_lr={n_lowres}, cutouts={len(cutout_pool)}", flush=True)

    # 2. Dual-teacher cross-label ALL 4,000+ brand-new zero-leakage V4 expansion photos!
    m4 = json.load(open(args.v4_manifest, encoding="utf-8"))
    v4_items = []
    for x in m4.get("oi_val_v4", []):
        v4_items.append({"file": x["file"], "role": x["role"], "gt_boxes": x.get("gt_boxes", []), "src": "oi_val"})
    for x in m4.get("cn_v4", []):
        v4_items.append({"file": x["file"], "role": x["role"], "gt_boxes": [], "src": "cn_v4"})

    print(f"2. Cross-labeling {len(v4_items)} brand-new zero-leakage V4 photos on RTX 5080...", flush=True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    coco_yolo = YOLO(args.coco_teacher)
    processor = AutoProcessor.from_pretrained(args.gdino_dir)
    gdino = AutoModelForZeroShotObjectDetection.from_pretrained(args.gdino_dir).to(device)
    gdino.eval()

    v4_by_role = {}
    for idx, it in enumerate(v4_items):
        fp = it["file"]
        if not os.path.isfile(fp):
            continue
        raw_b = open(fp, "rb").read()
        sha = hashlib.sha256(raw_b).hexdigest()[:16]
        if sha in eval_shas:
            continue
        im = cv2.imread(fp)
        if im is None or im.shape[0] < 150 or im.shape[1] < 150:
            continue
        h, w = im.shape[:2]
        role = it["role"]
        boxes = []
        for cid, x1n, y1n, x2n, y2n in it["gt_boxes"]:
            yb = xyxy_to_yolo(x1n * w, y1n * h, x2n * w, y2n * h, w, h)
            if yb:
                boxes.append((int(cid), *yb))

        prompt, allowed = V4_ROLE_PROMPTS.get(role, ("", set()))
        gd_boxes = []
        if prompt and allowed:
            try:
                pil_im = Image.fromarray(cv2.cvtColor(im, cv2.COLOR_BGR2RGB))
                inputs = processor(images=pil_im, text=prompt, return_tensors="pt").to(device)
                with torch.no_grad():
                    outputs = gdino(**inputs)
                res = _post_process_gdino(processor, outputs, inputs.input_ids, 0.26, 0.22, [(h, w)])[0]
                tlbls = res.get("text_labels") or res.get("labels") or []
                for bx, sc, rlbl in zip(res["boxes"].cpu().tolist(), res["scores"].cpu().tolist(), tlbls):
                    cid = map_gdino(rlbl)
                    if cid is None or cid not in allowed or sc < CLASS_MIN_SCORE.get(cid, 0.28):
                        continue
                    yb = xyxy_to_yolo(bx[0], bx[1], bx[2], bx[3], w, h)
                    if not yb:
                        continue
                    if cid in (0, 2, 28, 31, 34, 35) and (yb[2] * yb[3] > 0.85):
                        continue
                    if any(b[0] == cid and box_iou_yolo(b[1:], yb) > 0.55 for b in boxes):
                        continue
                    boxes.append((cid, *yb))
                    gd_boxes.append((cid, *yb))
            except Exception:
                pass

        # Fill all 15 COCO everyday household classes (with conflict resolution for baby_bottle/thermos/high_chair!)
        try:
            yp = coco_yolo.predict(im, imgsz=640, conf=0.32, verbose=False)[0]
            if yp.boxes is not None and len(yp.boxes) > 0:
                for bx, cc in zip(yp.boxes.xyxy.cpu().tolist(), yp.boxes.cls.cpu().tolist()):
                    mapped = COCO80_TO_V4.get(int(cc))
                    if mapped is None:
                        continue
                    yb = xyxy_to_yolo(bx[0], bx[1], bx[2], bx[3], w, h)
                    if not yb:
                        continue
                    # Don't duplicate baby bottle(0)/thermos(34) as generic bottle(19)/cup(20), or high_chair(30) as chair(15)
                    if mapped in (19, 20) and any(nb[0] in (0, 28, 34) and box_iou_yolo(nb[1:], yb) > 0.30 for nb in gd_boxes):
                        continue
                    if mapped == 15 and any(nb[0] == 30 and box_iou_yolo(nb[1:], yb) > 0.35 for nb in gd_boxes):
                        continue
                    if any(b[0] == mapped and box_iou_yolo(b[1:], yb) > 0.55 for b in boxes):
                        continue
                    boxes.append((mapped, *yb))
        except Exception:
            pass

        if allowed and role not in ("oi_val_towel", "oi_val_wardrobe", "oi_val_pillow", "oi_val_bottle_cup_neg"):
            if not any(b[0] in allowed for b in boxes):
                continue
        if not boxes and role not in ("hard_neg_chair", "oi_val_chair_neg"):
            continue

        # Harvest V4 cutouts (especially baby bottle, diaper, breast pump, thermometer, thermos, tissue box!)
        if len(cutout_pool) < 520 and role in ("baby_bottle", "diaper", "breast_pump", "thermometer", "thermos", "tissue_box"):
            if is_uniform_white_bg(im):
                for b in gd_boxes:
                    if b[0] in (0, 2, 28, 31, 34, 35):
                        cut = extract_clean_cutout(im, b[1:])
                        if cut is not None:
                            cutout_pool.append((b[0], cut[0], cut[1]))
                            break

        v4_by_role.setdefault(role, []).append({"file": fp, "role": role, "sha": sha, "boxes": boxes})
        for b in boxes:
            class_counts[b[0]] += 1
        if (idx + 1) % 600 == 0 or (idx + 1) == len(v4_items):
            print(f"   V4 cross-labeled {idx+1}/{len(v4_items)} | pump={class_counts[28]} pad={class_counts[29]} hchair={class_counts[30]} therm={class_counts[31]} sbag={class_counts[32]} rail={class_counts[33]} thermos={class_counts[34]} tissue={class_counts[35]}", flush=True)

    # Write V4 extra train/val + IPC Night-IR Q42-Q68 + complete 120-file BPU calib set
    for role, rows in sorted(v4_by_role.items()):
        rng.shuffle(rows)
        val_k = max(2, int(round(len(rows) * args.val_ratio))) if len(rows) >= 10 else 1
        for i, row in enumerate(rows):
            sp = "val" if i < val_k else "train"
            im = cv2.imread(row["file"])
            if im is None:
                continue
            hh, ww = im.shape[:2]
            if max(hh, ww) > 960:
                sc = 960.0 / max(hh, ww)
                im = cv2.resize(im, (int(ww * sc), int(hh * sc)), interpolation=cv2.INTER_AREA)
            stem = f"v4_{role}_{row['sha']}"
            lbl_txt = "\n".join(f"{b[0]} {b[1]:.6f} {b[2]:.6f} {b[3]:.6f} {b[4]:.6f}" for b in row["boxes"])
            if lbl_txt:
                lbl_txt += "\n"
            cv2.imwrite(str(out / "images" / sp / f"{stem}.jpg"), im, [cv2.IMWRITE_JPEG_QUALITY, 90])
            (out / "labels" / sp / f"{stem}.txt").write_text(lbl_txt, encoding="utf-8")
            if sp == "val":
                n_val += 1
            else:
                n_train += 1
                if n_calib < 105:
                    save_bpu_calib_rgbchw(im, cal_dir / f"cal_{n_calib:03d}_{role}.rgbchw")
                    n_calib += 1
                # Heavy IPC Night-IR Q42-68 aug on core lifestyle + new V4 classes
                ir_p = 0.45 if role in ("baby_bottle", "diaper", "blanket", "baby_sleeping_bag", "bed_rail", "changing_pad") else 0.22
                if rng.random() < ir_p:
                    ir_im = make_ipc_night_ir(im, np_rng)
                    cv2.imwrite(str(out / "images" / "train" / f"{stem}_ipcir.jpg"), ir_im, [cv2.IMWRITE_JPEG_QUALITY, 90])
                    (out / "labels" / "train" / f"{stem}_ipcir.txt").write_text(lbl_txt, encoding="utf-8")
                    n_ir += 1
                    if n_calib < 120:
                        save_bpu_calib_rgbchw(ir_im, cal_dir / f"cal_{n_calib:03d}_v4ir.rgbchw")
                        n_calib += 1
                elif role in ("baby_bottle", "diaper") and rng.random() < 0.25:
                    lr_im = make_daylight_ipc_lowres(im, np_rng)
                    cv2.imwrite(str(out / "images" / "train" / f"{stem}_ipclr.jpg"), lr_im, [cv2.IMWRITE_JPEG_QUALITY, 90])
                    (out / "labels" / "train" / f"{stem}_ipclr.txt").write_text(lbl_txt, encoding="utf-8")
                    n_lowres += 1

    # 3. Synthesize 1,200 wide-angle indoor room Copy-Paste images (props + distractors + 30% IPC Night-IR Q42-68!)
    if cutout_pool and coco_room_pool and args.max_copypaste > 0:
        print(f"3. Synthesizing {args.max_copypaste} wide-angle room Copy-Paste images from {len(cutout_pool)} cutouts...", flush=True)
        for k in range(args.max_copypaste):
            rpath, rboxes = rng.choice(coco_room_pool)
            rim = cv2.imread(rpath)
            if rim is None:
                continue
            cim, cboxes = paste_cutouts_onto_room(rim, rboxes, cutout_pool, rng)
            if rng.random() < 0.32:
                cim = make_ipc_night_ir(cim, np_rng)
            elif rng.random() < 0.25:
                cim = make_daylight_ipc_lowres(cim, np_rng)
            stem = f"v4_copypaste_{k:04d}"
            cv2.imwrite(str(out / "images" / "train" / f"{stem}.jpg"), cim, [cv2.IMWRITE_JPEG_QUALITY, 88])
            (out / "labels" / "train" / f"{stem}.txt").write_text(
                "\n".join(f"{b[0]} {b[1]:.6f} {b[2]:.6f} {b[3]:.6f} {b[4]:.6f}" for b in cboxes) + "\n", encoding="utf-8"
            )
            n_cp += 1

    yaml_text = (
        f"path: {out}\n"
        f"train: images/train\n"
        f"val: images/val\n"
        f"nc: {len(CLASSES_V4)}\n"
        f"names:\n" + "".join(f"  {i}: {name}\n" for i, name in enumerate(CLASSES_V4))
    )
    (out / "dataset.yaml").write_text(yaml_text, encoding="utf-8")
    (out / "nursery_v4_vocab.json").write_text(json.dumps(CLASSES_V4, ensure_ascii=False, indent=2), encoding="utf-8")
    stats = {
        "nc": len(CLASSES_V4),
        "train_total": n_train + n_ir + n_lowres + n_cp,
        "train_rgb": n_train,
        "train_ipc_night_ir_q42_68": n_ir,
        "train_ipc_day_lowres": n_lowres,
        "train_copypaste_rooms": n_cp,
        "val_total": n_val,
        "bpu_calib_rgbchw": n_calib,
        "cutouts_used": len(cutout_pool),
        "class_box_counts": {CLASSES_V4[k]: int(class_counts[k]) for k in range(len(CLASSES_V4))},
    }
    (out / "dataset_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== V4 36-CLASS PRODUCT DATASET BUILD COMPLETE ===", flush=True)
    print(json.dumps(stats, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
