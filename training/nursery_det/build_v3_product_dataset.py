"""Product-grade 28-class Babycare Nursery + Everyday Household dataset builder.

Solves 4 real-world production gaps at once:
  1. Large-scale multi-source data (6,000+ raw photos):
     - COCO 2017 indoor home images with human-annotated GT boxes for 15 everyday objects
       (person, bed, chair, couch, dining table, bottle, cup, bowl, spoon, teddy bear,
       cell phone, laptop, tv, book, backpack)
     - Real Chinese multi-brand nursery + e-commerce scenes (BingCN: capped wide-neck PPSU
       baby bottles, diapers, wet wipes, pacifiers, formula cans, bibs, bottle warmers,
       cribs, strollers, baby blankets, pillows, towels, wardrobes, mugs/thermoses)
     - OpenImages V7 + Wikimedia Commons curated nursery photos
  2. Dual-teacher unified cross-labeling (eliminates missing-label penalty!):
     - Pretrained `yolo11m.pt` (COCO) fills all 15 everyday COCO labels on nursery photos
     - `GroundingDINO-tiny` fills the 13 nursery/bedroom labels (including blanket/pillow/wardrobe
       on COCO bedrooms!) with strict conflict resolution (`baby bottle` overrides overlapping
       generic `bottle`/`cup` in nursery roles; `cup`/`bottle` stay explicit in non-nursery roles!).
  3. Anti-white-background & wide-angle small-object Copy-Paste synthesis:
     - Extracts clean nursery prop cutouts (especially Chinese capped wide-neck bottles, diapers,
       wet wipes, pacifiers, formula cans) and pastes them at realistic wide-angle scales
       (4%-16% width) and 0-75 deg feeding angles onto real COCO indoor bedrooms/desks.
  4. Night-IR grayscale + ISO grain augmentation (20% of train split) + 120 official
     D-Robotics `rdk_model_zoo` 640x640 float32 `.rgbchw` BPU INT8 calibration tensors!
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

CLASSES = [
    "baby bottle",    # 0
    "pacifier",       # 1
    "diaper",         # 2
    "wet wipes",      # 3
    "formula can",    # 4
    "bib",            # 5
    "bottle warmer",  # 6
    "crib",           # 7
    "stroller",       # 8
    "blanket",        # 9
    "pillow",         # 10
    "towel",          # 11
    "teddy bear",     # 12
    "person",         # 13
    "bed",            # 14
    "chair",          # 15
    "couch",          # 16
    "dining table",   # 17
    "wardrobe",       # 18
    "bottle",         # 19
    "cup",            # 20
    "bowl",           # 21
    "spoon",          # 22
    "cell phone",     # 23
    "laptop",         # 24
    "tv",             # 25
    "book",           # 26
    "backpack",       # 27
]

# COCO-80 index -> our 28-class ID
COCO80_TO_V3 = {
    0: 13,   # person
    39: 19,  # bottle
    41: 20,  # cup
    44: 22,  # spoon
    45: 21,  # bowl
    56: 15,  # chair
    57: 16,  # couch
    59: 14,  # bed
    60: 17,  # dining table
    62: 25,  # tv
    63: 24,  # laptop
    67: 23,  # cell phone
    73: 26,  # book
    77: 12,  # teddy bear
    24: 27,  # backpack
}

ROLE_PROMPTS = {
    "baby_bottle": ("baby bottle. feeding bottle.", {0}),
    "oi_bottle_milk": ("baby bottle. milk bottle.", {0}),
    "pacifier": ("pacifier.", {1}),
    "diaper": ("diaper. baby diaper.", {2}),
    "oi_diaper": ("diaper. baby diaper.", {2}),
    "wet_wipes": ("baby wipes pack. wet wipes.", {3}),
    "formula_can": ("baby formula can. milk powder tin.", {4}),
    "bib": ("baby bib.", {5}),
    "bottle_warmer": ("baby bottle warmer. electric kettle warmer.", {6}),
    "crib": ("baby crib. blanket. pillow.", {7, 9, 10}),
    "oi_crib": ("baby crib. blanket. pillow.", {7, 9, 10}),
    "stroller": ("baby stroller.", {8}),
    "blanket": ("blanket. quilt. baby sleeping bag.", {9}),
    "pillow": ("pillow.", {10}),
    "towel": ("towel. bath towel.", {11}),
    "wardrobe": ("wardrobe. closet cabinet.", {18}),
    "baby_sleep": ("blanket. pillow. baby crib.", {7, 9, 10}),
    "baby_awake": ("blanket. pillow.", {9, 10}),
    "coco_indoor": ("blanket. pillow. wardrobe. towel.", {9, 10, 11, 18}),
    "cn_cup_bottle": ("", set()),
    "hard_neg_cup": ("", set()),
    "hard_neg_chair": ("", set()),
}

LABEL_MAP = {
    "baby bottle": 0, "feeding bottle": 0, "milk bottle": 0,
    "pacifier": 1,
    "baby diaper": 2, "diaper": 2,
    "baby wipes": 3, "wet wipes": 3,
    "formula can": 4, "milk powder": 4, "tin": 4,
    "bib": 5,
    "bottle warmer": 6, "warmer": 6, "kettle": 6,
    "baby crib": 7, "crib": 7,
    "stroller": 8,
    "blanket": 9, "quilt": 9, "sleeping bag": 9,
    "pillow": 10,
    "towel": 11,
    "wardrobe": 18, "closet": 18, "cabinet": 18,
}

CLASS_MIN_SCORE = {
    0: 0.28, 1: 0.34, 2: 0.28, 3: 0.30, 4: 0.30, 5: 0.32,
    6: 0.30, 7: 0.34, 8: 0.34, 9: 0.35, 10: 0.36, 11: 0.36, 18: 0.38,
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


def map_gdino_label(raw_lbl):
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


def is_uniform_white_bg(img_bgr):
    """Detect studio/e-commerce product shots with clean bright uniform borders."""
    h, w = img_bgr.shape[:2]
    b = max(4, min(h, w) // 25)
    border = np.concatenate([
        img_bgr[:b, :, :].reshape(-1, 3),
        img_bgr[-b:, :, :].reshape(-1, 3),
        img_bgr[:, :b, :].reshape(-1, 3),
        img_bgr[:, -b:, :].reshape(-1, 3),
    ], axis=0)
    return float(border.mean()) > 232.0 and float(border.std()) < 22.0


def extract_clean_cutout(img_bgr, yolo_box):
    """Extract RGBA cutout from a studio white-background prop image for realistic room pasting."""
    h, w = img_bgr.shape[:2]
    cx, cy, bw, bh = yolo_box
    x1 = max(0, int((cx - bw / 2) * w) - 4)
    y1 = max(0, int((cy - bh / 2) * h) - 4)
    x2 = min(w, int((cx + bw / 2) * w) + 4)
    y2 = min(h, int((cy + bh / 2) * h) + 4)
    crop = img_bgr[y1:y2, x1:x2]
    if crop.shape[0] < 32 or crop.shape[1] < 32:
        return None
    # Background color estimated from crop corners
    corners = np.vstack([crop[:4, :4].reshape(-1, 3), crop[:4, -4:].reshape(-1, 3),
                         crop[-4:, :4].reshape(-1, 3), crop[-4:, -4:].reshape(-1, 3)])
    bg = np.median(corners, axis=0).astype(np.float32)
    dist = np.linalg.norm(crop.astype(np.float32) - bg, axis=2)
    mask = (dist > 22.0).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    # Fill interior holes via largest contour
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None
    biggest = max(cnts, key=cv2.contourArea)
    area_ratio = cv2.contourArea(biggest) / float(crop.shape[0] * crop.shape[1])
    if area_ratio < 0.18 or area_ratio > 0.96:
        return None
    clean_mask = np.zeros_like(mask)
    cv2.drawContours(clean_mask, [biggest], -1, 255, thickness=cv2.FILLED)
    clean_mask = cv2.GaussianBlur(clean_mask, (3, 3), 0)
    return crop, clean_mask


def paste_cutouts_onto_room(room_bgr, room_boxes, cutout_pool, rng, np_rng):
    """Paste 1-3 realistic small/medium nursery props onto a real COCO indoor room photo."""
    out = room_bgr.copy()
    rh, rw = out.shape[:2]
    new_boxes = list(room_boxes)
    n_paste = rng.choice([1, 1, 2, 2, 3])
    for _ in range(n_paste):
        cid, crop, mask = rng.choice(cutout_pool)
        # Random rotation (especially 0-75 deg feeding tilt for baby bottles!)
        if cid in (0, 1, 2):
            ang = rng.uniform(-65.0, 65.0)
        else:
            ang = rng.uniform(-18.0, 18.0)
        ch, cw = crop.shape[:2]
        M = cv2.getRotationMatrix2D((cw / 2.0, ch / 2.0), ang, 1.0)
        cos_a, sin_a = abs(M[0, 0]), abs(M[0, 1])
        nw, nh = int(ch * sin_a + cw * cos_a), int(ch * cos_a + cw * sin_a)
        M[0, 2] += (nw - cw) / 2.0
        M[1, 2] += (nh - ch) / 2.0
        rcrop = cv2.warpAffine(crop, M, (nw, nh), borderMode=cv2.BORDER_REPLICATE)
        rmask = cv2.warpAffine(mask, M, (nw, nh), borderValue=0)

        # Wide-angle realistic room scale: 4.5% to 20% of room min-dim (solves distant IPC bottle!)
        target_side = int(min(rw, rh) * rng.uniform(0.055, 0.22))
        sc = target_side / float(max(nw, nh))
        tw, th = max(14, int(nw * sc)), max(14, int(nh * sc))
        if tw >= rw - 8 or th >= rh - 8:
            continue
        rcrop = cv2.resize(rcrop, (tw, th), interpolation=cv2.INTER_AREA)
        rmask = cv2.resize(rmask, (tw, th), interpolation=cv2.INTER_AREA)

        # Subtle lighting match to target room brightness
        room_luma = float(cv2.cvtColor(out, cv2.COLOR_BGR2GRAY).mean())
        prop_luma = max(1.0, float(cv2.cvtColor(rcrop, cv2.COLOR_BGR2GRAY).mean()))
        gain = np.clip((room_luma / prop_luma) * rng.uniform(0.85, 1.15), 0.55, 1.35)
        rcrop = np.clip(rcrop.astype(np.float32) * gain, 0, 255).astype(np.uint8)
        if rng.random() < 0.35:
            rcrop = cv2.GaussianBlur(rcrop, (3, 3), 0)

        px = rng.randint(4, rw - tw - 4)
        py = rng.randint(4, rh - th - 4)
        # Soft drop shadow + feathered alpha mask prevents border-artifact shortcut learning!
        k_blur = rng.choice([3, 5])
        soft_mask = cv2.GaussianBlur(rmask, (k_blur, k_blur), 0)
        sx, sy = min(rw - tw - 1, px + rng.randint(2, 4)), min(rh - th - 1, py + rng.randint(2, 5))
        shad_alpha = (cv2.GaussianBlur(rmask, (9, 9), 0).astype(np.float32) / 255.0)[:, :, None] * rng.uniform(0.18, 0.35)
        sroi = out[sy:sy + th, sx:sx + tw].astype(np.float32)
        out[sy:sy + th, sx:sx + tw] = np.clip(sroi * (1.0 - shad_alpha), 0, 255).astype(np.uint8)

        alpha = (soft_mask.astype(np.float32) / 255.0)[:, :, None]
        roi = out[py:py + th, px:px + tw].astype(np.float32)
        out[py:py + th, px:px + tw] = np.clip(rcrop.astype(np.float32) * alpha + roi * (1.0 - alpha), 0, 255).astype(np.uint8)

        ys, xs = np.where(rmask > 40)
        if xs.size < 20:
            continue
        yb = xyxy_to_yolo(px + xs.min(), py + ys.min(), px + xs.max(), py + ys.max(), rw, rh)
        if yb:
            new_boxes.append((cid, *yb))
    return out, new_boxes


def make_night_ir(img_bgr, rng):
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    target_luma = float(rng.uniform(26.0, 50.0))
    dark = gray * (target_luma / max(1.0, float(gray.mean())))
    sigma = float(rng.uniform(5.0, 12.0))
    noisy = np.clip(dark + rng.normal(0.0, sigma, dark.shape), 0, 255).astype(np.uint8)
    return cv2.cvtColor(noisy, cv2.COLOR_GRAY2BGR)


def save_bpu_calib_rgbchw(img_bgr, dst_path, width=640, height=640):
    """Exact official rdk_model_zoo 640x640 NCHW RGB float32 calibration tensor (0..255)."""
    rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    rsz = cv2.resize(rgb, (width, height), interpolation=cv2.INTER_LINEAR)
    chw = np.transpose(rsz, (2, 0, 1))[None].astype(np.float32)
    chw.tofile(str(dst_path))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default=os.path.expanduser("~/babycare-nursery-train/v3_raw/manifest_v3.json"))
    ap.add_argument("--out-dir", default=os.path.expanduser("~/babycare-nursery-train/yolo_dataset_v3"))
    ap.add_argument("--gdino-dir", default=os.path.expanduser("~/babycare-nursery-train/gdino_tiny"))
    ap.add_argument("--coco-teacher", default=os.path.expanduser("~/babycare-nursery-train/weights/yolo11m.pt"))
    ap.add_argument("--max-copypaste", type=int, default=900)
    ap.add_argument("--val-ratio", type=float, default=0.12)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    m = json.load(open(args.manifest, encoding="utf-8"))
    items = []
    for x in m.get("coco_indoor", []):
        items.append({"file": x["file"], "role": "coco_indoor", "split_hint": x.get("split_hint", "train2017"), "coco_boxes": x.get("boxes", []), "src": "coco"})
    for x in m.get("cn_bing", []):
        items.append({"file": x["file"], "role": x["role"], "coco_boxes": [], "src": "cn_bing"})
    for x in m.get("openimages", []):
        oi_b = []
        for tag, xmin, xmax, ymin, ymax in x.get("boxes", []):
            cid = {"diaper": 2, "crib": 7}.get(tag)
            if cid is not None:
                oi_b.append([cid, xmin, ymin, xmax, ymax])
        items.append({"file": x["file"], "role": x["role"], "coco_boxes": oi_b, "src": "oi"})
    for x in m.get("wikimedia", []):
        items.append({"file": x["file"], "role": x["role"], "coco_boxes": [], "src": "wiki"})

    print(f"Total raw V3 items loaded: {len(items)}", flush=True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"Loading Dual Teachers on {device}: YOLO11m (COCO-15) + GroundingDINO-tiny (Nursery-13)...", flush=True)
    coco_yolo = YOLO(args.coco_teacher)
    processor = AutoProcessor.from_pretrained(args.gdino_dir)
    gdino = AutoModelForZeroShotObjectDetection.from_pretrained(args.gdino_dir).to(device)
    gdino.eval()

    out = Path(args.out_dir)
    if out.exists():
        shutil.rmtree(out)
    for sp in ("train", "val"):
        (out / "images" / sp).mkdir(parents=True, exist_ok=True)
        (out / "labels" / sp).mkdir(parents=True, exist_ok=True)
    (out / "calibration_data_rgb_f32_640").mkdir(parents=True, exist_ok=True)

    rng = random.Random(args.seed)
    np_rng = np.random.default_rng(args.seed)
    seen_sha = set()
    labeled_by_role = {}
    class_counts = Counter()
    cutout_pool = []  # (cid, crop_bgr, mask_u8) for realistic room copy-paste!
    coco_room_pool = []  # (img_path, boxes) for copy-paste backgrounds

    for idx, it in enumerate(items):
        fp = it["file"]
        if not os.path.isfile(fp):
            continue
        try:
            raw_bytes = open(fp, "rb").read()
        except OSError:
            continue
        sha = hashlib.sha256(raw_bytes).hexdigest()[:16]
        if sha in seen_sha:
            continue
        seen_sha.add(sha)

        img_bgr = cv2.imread(fp)
        if img_bgr is None or img_bgr.shape[0] < 160 or img_bgr.shape[1] < 160:
            continue
        if it["src"] == "wiki":
            sat = float(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)[:, :, 1].mean())
            if sat < 11.0:
                continue

        h, w = img_bgr.shape[:2]
        role = it["role"]
        boxes = []  # (cid, cx, cy, bw, bh)

        # 1. Ground-truth boxes from COCO 2017 / OpenImages V7
        for cid, x1n, y1n, x2n, y2n in it["coco_boxes"]:
            yb = xyxy_to_yolo(x1n * w, y1n * h, x2n * w, y2n * h, w, h)
            if yb:
                boxes.append((int(cid), *yb))

        # 2. GroundingDINO Teacher for Nursery + Bedroom-Specific Classes
        prompt, allowed = ROLE_PROMPTS.get(role, ("", set()))
        # Run GroundingDINO on ALL nursery photos + 35% of COCO indoor photos (for blanket/pillow/wardrobe!)
        run_gdino = bool(prompt and allowed) and (role != "coco_indoor" or rng.random() < 0.35)
        nursery_boxes = []
        if run_gdino:
            try:
                pil_im = Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB))
                inputs = processor(images=pil_im, text=prompt, return_tensors="pt").to(device)
                with torch.no_grad():
                    outputs = gdino(**inputs)
                res = _post_process_gdino(processor, outputs, inputs.input_ids, 0.27, 0.23, [(h, w)])[0]
                tlbls = res.get("text_labels") or res.get("labels") or []
                for bx, sc, raw_lbl in zip(res["boxes"].cpu().tolist(), res["scores"].cpu().tolist(), tlbls):
                    cid = map_gdino_label(raw_lbl)
                    if cid is None or cid not in allowed:
                        continue
                    if sc < CLASS_MIN_SCORE.get(cid, 0.30):
                        continue
                    yb = xyxy_to_yolo(bx[0], bx[1], bx[2], bx[3], w, h)
                    if not yb:
                        continue
                    if cid in (0, 1, 2, 3, 4, 5, 6) and (yb[2] * yb[3] > 0.82):
                        continue
                    if any(b[0] == cid and box_iou_yolo(b[1:], yb) > 0.55 for b in boxes):
                        continue
                    boxes.append((cid, *yb))
                    nursery_boxes.append((cid, *yb))
            except Exception:
                pass

        # 3. YOLO11m COCO Teacher on non-COCO images to fill all 15 everyday household classes!
        if it["src"] != "coco":
            try:
                yp = coco_yolo.predict(img_bgr, imgsz=640, conf=0.32, verbose=False)[0]
                if yp.boxes is not None and len(yp.boxes) > 0:
                    xyxys = yp.boxes.xyxy.cpu().tolist()
                    clss = yp.boxes.cls.cpu().tolist()
                    for bx, cc in zip(xyxys, clss):
                        mapped = COCO80_TO_V3.get(int(cc))
                        if mapped is None:
                            continue
                        yb = xyxy_to_yolo(bx[0], bx[1], bx[2], bx[3], w, h)
                        if not yb:
                            continue
                        # Conflict resolution: baby bottle (0) overrides overlapping generic bottle(19)/cup(20)!
                        if mapped in (19, 20) and any(nb[0] in (0, 4, 6) and box_iou_yolo(nb[1:], yb) > 0.30 for nb in nursery_boxes):
                            continue
                        if any(b[0] == mapped and box_iou_yolo(b[1:], yb) > 0.55 for b in boxes):
                            continue
                        boxes.append((mapped, *yb))
            except Exception:
                pass

        # Ensure primary nursery roles actually yielded their target prop (avoids noisy unboxed web images)
        if allowed and role not in ("coco_indoor", "baby_sleep", "baby_awake"):
            if not any(b[0] in allowed for b in boxes):
                continue
        if not boxes and role not in ("hard_neg_cup", "hard_neg_chair", "cn_cup_bottle"):
            continue

        # Harvest clean white-background studio cutouts for realistic room Copy-Paste!
        if len(cutout_pool) < 400 and role in ("baby_bottle", "pacifier", "diaper", "wet_wipes", "formula_can", "bottle_warmer"):
            if is_uniform_white_bg(img_bgr):
                for b in nursery_boxes:
                    if b[0] in (0, 1, 2, 3, 4, 6):
                        cut = extract_clean_cutout(img_bgr, b[1:])
                        if cut is not None:
                            cutout_pool.append((b[0], cut[0], cut[1]))
                            break

        labeled_by_role.setdefault(role, []).append({
            "file": fp, "role": role, "sha": sha, "boxes": boxes, "split_hint": it.get("split_hint"),
        })
        for b in boxes:
            class_counts[b[0]] += 1

        if (idx + 1) % 500 == 0 or (idx + 1) == len(items):
            print(f"  Cross-labeled {idx+1}/{len(items)} | cutouts={len(cutout_pool)} | baby_bottle={class_counts[0]} diaper={class_counts[2]} wipes={class_counts[3]} pacifier={class_counts[1]} crib={class_counts[7]} cup={class_counts[20]} bed={class_counts[14]}", flush=True)

    # Stratified train / val write + Night-IR aug + BPU 640 float32 .rgbchw calibration
    n_train = n_val = n_ir = n_cp = n_calib = 0
    for role, rows in sorted(labeled_by_role.items()):
        rng.shuffle(rows)
        val_k = max(2, int(round(len(rows) * args.val_ratio))) if len(rows) >= 10 else 1
        for i, row in enumerate(rows):
            if row.get("split_hint") == "val2017":
                split = "val"
            elif row.get("split_hint") == "train2017":
                split = "train"
            else:
                split = "val" if i < val_k else "train"

            img_bgr = cv2.imread(row["file"])
            if img_bgr is None:
                continue
            hh, ww = img_bgr.shape[:2]
            if max(hh, ww) > 960:
                sc = 960.0 / max(hh, ww)
                img_bgr = cv2.resize(img_bgr, (int(ww * sc), int(hh * sc)), interpolation=cv2.INTER_AREA)

            stem = f"{role}_{row['sha']}"
            lbl_lines = [f"{b[0]} {b[1]:.6f} {b[2]:.6f} {b[3]:.6f} {b[4]:.6f}" for b in row["boxes"]]
            lbl_txt = "\n".join(lbl_lines) + ("\n" if lbl_lines else "")

            dst_img = out / "images" / split / f"{stem}.jpg"
            cv2.imwrite(str(dst_img), img_bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])
            (out / "labels" / split / f"{stem}.txt").write_text(lbl_txt, encoding="utf-8")

            if split == "val":
                n_val += 1
            else:
                n_train += 1
                if role == "coco_indoor":
                    coco_room_pool.append((str(dst_img), row["boxes"]))
                # Balanced 120-image RDK X5 BPU INT8 calibration set (mix of nursery, indoor & night-IR)
                if n_calib < 100 and (role != "coco_indoor" or n_calib % 3 == 0):
                    save_bpu_calib_rgbchw(img_bgr, out / "calibration_data_rgb_f32_640" / f"cal_{n_calib:03d}_{role}.rgbchw")
                    n_calib += 1
                # Night-IR augmentation: 30% of nursery props + 12% of COCO rooms
                ir_p = 0.30 if role in ("baby_bottle", "pacifier", "diaper", "wet_wipes", "formula_can", "crib", "oi_crib", "oi_diaper") else 0.12
                if rng.random() < ir_p:
                    ir_img = make_night_ir(img_bgr, np_rng)
                    cv2.imwrite(str(out / "images" / "train" / f"{stem}_nightir.jpg"), ir_img, [cv2.IMWRITE_JPEG_QUALITY, 88])
                    (out / "labels" / "train" / f"{stem}_nightir.txt").write_text(lbl_txt, encoding="utf-8")
                    n_ir += 1
                    if n_calib < 120:
                        save_bpu_calib_rgbchw(ir_img, out / "calibration_data_rgb_f32_640" / f"cal_{n_calib:03d}_nightir.rgbchw")
                        n_calib += 1

    # Realistic Wide-Angle Indoor Copy-Paste Synthesis (anti-white-bg overfitting + small distant props!)
    if cutout_pool and coco_room_pool and args.max_copypaste > 0:
        print(f"Synthesizing {args.max_copypaste} wide-angle indoor room Copy-Paste images from {len(cutout_pool)} clean prop cutouts...", flush=True)
        for k in range(args.max_copypaste):
            room_path, room_boxes = rng.choice(coco_room_pool)
            room_im = cv2.imread(room_path)
            if room_im is None:
                continue
            comp_im, comp_boxes = paste_cutouts_onto_room(room_im, room_boxes, cutout_pool, rng, np_rng)
            if rng.random() < 0.25:
                comp_im = make_night_ir(comp_im, np_rng)
            stem = f"copypaste_room_{k:04d}"
            cv2.imwrite(str(out / "images" / "train" / f"{stem}.jpg"), comp_im, [cv2.IMWRITE_JPEG_QUALITY, 88])
            txt = "\n".join(f"{b[0]} {b[1]:.6f} {b[2]:.6f} {b[3]:.6f} {b[4]:.6f}" for b in comp_boxes) + "\n"
            (out / "labels" / "train" / f"{stem}.txt").write_text(txt, encoding="utf-8")
            n_cp += 1

    yaml_text = (
        f"path: {out}\n"
        f"train: images/train\n"
        f"val: images/val\n"
        f"nc: {len(CLASSES)}\n"
        f"names:\n" + "".join(f"  {i}: {name}\n" for i, name in enumerate(CLASSES))
    )
    (out / "dataset.yaml").write_text(yaml_text, encoding="utf-8")
    (out / "nursery_v3_vocab.json").write_text(json.dumps(CLASSES, ensure_ascii=False, indent=2), encoding="utf-8")
    stats = {
        "nc": len(CLASSES),
        "train_total": n_train + n_ir + n_cp,
        "train_rgb": n_train,
        "train_night_ir": n_ir,
        "train_copypaste_rooms": n_cp,
        "val_total": n_val,
        "bpu_calib_rgbchw": n_calib,
        "clean_cutouts_harvested": len(cutout_pool),
        "class_box_counts": {CLASSES[k]: int(class_counts[k]) for k in range(len(CLASSES))},
        "roles": {k: len(v) for k, v in sorted(labeled_by_role.items())},
    }
    (out / "dataset_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    # Save 16-tile QA grids for both real cross-labeled scenes & Copy-Paste composites
    def _render_grid(paths, dst_jpg):
        tw, th = 320, 240
        canvas = np.full((4 * th, 4 * tw, 3), 20, dtype=np.uint8)
        for i, p in enumerate(paths[:16]):
            im = cv2.imread(str(p))
            if im is None: continue
            im = cv2.resize(im, (tw, th), interpolation=cv2.INTER_AREA)
            lp = out / "labels" / "train" / f"{p.stem}.txt"
            if lp.is_file():
                for line in lp.read_text().splitlines():
                    ps = line.split()
                    if len(ps) != 5: continue
                    cid = int(ps[0]); cx, cy, bw, bh = map(float, ps[1:])
                    x1, y1, x2, y2 = int((cx-bw/2)*tw), int((cy-bh/2)*th), int((cx+bw/2)*tw), int((cy+bh/2)*th)
                    col = (56, 189, 248) if cid < 9 else ((250, 204, 21) if cid < 13 else (148, 163, 184))
                    cv2.rectangle(im, (x1, y1), (x2, y2), col, 2)
                    cv2.putText(im, CLASSES[cid], (max(2, x1), max(13, y1 - 2)), cv2.FONT_HERSHEY_SIMPLEX, 0.4, col, 1, cv2.LINE_AA)
            r, c = divmod(i, 4)
            canvas[r*th:(r+1)*th, c*tw:(c+1)*tw] = im
        cv2.imwrite(str(dst_jpg), canvas, [cv2.IMWRITE_JPEG_QUALITY, 86])

    tr_imgs = sorted((out / "images" / "train").glob("*.jpg"))
    real_pick = []
    for pref in ("baby_bottle_", "diaper_", "wet_wipes_", "pacifier_", "formula_can_", "bottle_warmer_", "crib_", "coco_indoor_"):
        real_pick.extend([p for p in tr_imgs if p.name.startswith(pref) and "_nightir" not in p.name][:2])
    _render_grid(real_pick, out / "qa_grid_v3_real.jpg")
    _render_grid([p for p in tr_imgs if p.name.startswith("copypaste_room_")][:16], out / "qa_grid_v3_copypaste.jpg")

    print("\n=== V3 PRODUCT DATASET BUILD COMPLETE ===", flush=True)
    print(json.dumps(stats, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
