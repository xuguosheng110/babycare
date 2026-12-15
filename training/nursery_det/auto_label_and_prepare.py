"""Auto-label & prepare multi-source real nursery dataset for Babycare YOLO11n training.

Combines:
  1. Human-annotated Google Open Images V7 bounding boxes (diaper, crib, milk-cooccurring bottles, cup hard negatives)
  2. Curated real Wikimedia Commons nursery photos (bottle feeding, pacifiers, diaper changes,
     sleeping/crying babies, cribs, coffee cups & office chair hard negatives) auto-labeled
     on RTX GPU via GroundingDINO (`IDEA-Research/grounding-dino-base`) with strict category gating.
  3. Night-vision IR grayscale + ISO grain augmentation on 25% of training images so the trained
     model works reliably in both daytime color and nighttime infrared nursery cameras.

Outputs standard Ultralytics YOLO dataset directory (`images/{train,val}`, `labels/{train,val}`, `dataset.yaml`)
plus 120 calibration images for RDK X5 BPU INT8 quantization (`calib_images/`).
"""
import argparse
import hashlib
import inspect
import json
import os
import random
import shutil
from pathlib import Path

import cv2
import numpy as np
import torch
from PIL import Image
from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor

CLASSES = [
    "baby bottle",
    "pacifier",
    "diaper",
    "crib",
]
CLS_TO_ID = {c: i for i, c in enumerate(CLASSES)}

# Role-tailored GroundingDINO prompts & strict allowed classes:
# Focuses 100% of YOLO11n capacity on the 4 core nursery props COCO-80 misses
# (`baby bottle`, `pacifier`, `diaper`, `crib`). Images of babies/parents without
# those props (`baby_sleep`, `baby_awake`) plus adult cups/chairs act as clean
# hard negatives so blankets, hands, coffee mugs & empty chairs never false-trigger!
ROLE_PROMPTS = {
    "baby_bottle": "baby bottle. feeding bottle.",
    "oi_bottle_milk": "baby bottle. milk bottle.",
    "pacifier": "pacifier.",
    "diaper": "diaper. baby diaper.",
    "oi_diaper": "diaper. baby diaper.",
    "crib": "baby crib.",
    "oi_crib": "baby crib.",
    "baby_sleep": "",       # clean nursery hard negative (baby + blanket, no bottle/diaper)
    "baby_awake": "",       # clean nursery hard negative (baby + caregiver hands)
    "hard_neg_cup": "",     # strict empty label: adult coffee cups/mugs
    "hard_neg_chair": "",   # strict empty label: empty office chairs
}
LABEL_MAP = {
    "baby bottle": 0,
    "feeding bottle": 0,
    "milk bottle": 0,
    "bottle": 0,
    "pacifier": 1,
    "baby diaper": 2,
    "diaper": 2,
    "baby crib": 3,
    "crib": 3,
}
ROLE_ALLOWED_IDS = {
    "baby_bottle": {0},
    "oi_bottle_milk": {0},
    "pacifier": {1},
    "diaper": {2},
    "oi_diaper": {2},
    "crib": {3},
    "oi_crib": {3},
    "baby_sleep": set(),
    "baby_awake": set(),
    "hard_neg_cup": set(),
    "hard_neg_chair": set(),
}
CLASS_MIN_SCORE = {
    0: 0.28,  # baby bottle
    1: 0.34,  # pacifier
    2: 0.28,  # diaper
    3: 0.34,  # crib
}


def _post_process_gdino(processor, outputs, input_ids, box_thr, text_thr, target_sizes):
    fn = processor.post_process_grounded_object_detection
    sig = inspect.signature(fn).parameters
    kwargs = {"text_threshold": text_thr, "target_sizes": target_sizes}
    if "threshold" in sig:
        kwargs["threshold"] = box_thr
    else:
        kwargs["box_threshold"] = box_thr
    return fn(outputs, input_ids, **kwargs)


def _save_qa_grid(out: Path, max_tiles: int = 16):
    """Render a 4x4 visual QA contact sheet with GT/teacher boxes drawn."""
    colors = [
        (56, 189, 248),   # 0 baby bottle (cyan-blue)
        (192, 132, 252),  # 1 pacifier (purple)
        (45, 212, 191),   # 2 diaper (teal)
        (250, 204, 21),   # 3 wet wipes (yellow)
        (129, 140, 248),  # 4 crib (indigo)
        (74, 222, 128),   # 5 baby (green)
    ]
    imgs = sorted((out / "images" / "train").glob("*.jpg"))
    # Pick balanced sample across prefixes (baby_bottle, diaper, pacifier, crib, nightir, hard_neg)
    picked = []
    for pref in ("baby_bottle_", "diaper_", "pacifier_", "oi_diaper_", "oi_crib_", "baby_sleep_", "baby_awake_", "hard_neg_cup_"):
        cand = [p for p in imgs if p.name.startswith(pref)]
        picked.extend(cand[:2])
    # Also include 2 night-IR samples
    ir_cand = [p for p in imgs if "_nightir.jpg" in p.name]
    picked.extend(ir_cand[:2])
    picked = picked[:max_tiles]
    if not picked:
        return
    tw, th = 320, 240
    cols = 4
    rows = (len(picked) + cols - 1) // cols
    canvas = np.full((rows * th, cols * tw, 3), 24, dtype=np.uint8)
    for i, img_p in enumerate(picked):
        im = cv2.imread(str(img_p))
        if im is None:
            continue
        im = cv2.resize(im, (tw, th), interpolation=cv2.INTER_AREA)
        lbl_p = out / "labels" / "train" / f"{img_p.stem}.txt"
        if lbl_p.is_file():
            for line in lbl_p.read_text(encoding="utf-8").splitlines():
                parts = line.strip().split()
                if len(parts) != 5:
                    continue
                cid = int(parts[0])
                cx, cy, bw, bh = map(float, parts[1:])
                x1, y1 = int((cx - bw / 2) * tw), int((cy - bh / 2) * th)
                x2, y2 = int((cx + bw / 2) * tw), int((cy + bh / 2) * th)
                c = colors[cid % len(colors)]
                cv2.rectangle(im, (x1, y1), (x2, y2), c, 2)
                cv2.putText(im, CLASSES[cid], (max(2, x1), max(14, y1 - 3)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.45, c, 1, cv2.LINE_AA)
        cv2.putText(im, img_p.stem[:26], (4, th - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (230, 230, 230), 1, cv2.LINE_AA)
        r, c_idx = divmod(i, cols)
        canvas[r * th:(r + 1) * th, c_idx * tw:(c_idx + 1) * tw] = im
    cv2.imwrite(str(out / "qa_grid_train.jpg"), canvas, [cv2.IMWRITE_JPEG_QUALITY, 88])


def xyxy_to_yolo(x1, y1, x2, y2, w, h):
    x1 = max(0.0, min(float(w), float(x1)))
    y1 = max(0.0, min(float(h), float(y1)))
    x2 = max(0.0, min(float(w), float(x2)))
    y2 = max(0.0, min(float(h), float(y2)))
    bw = (x2 - x1) / float(w)
    bh = (y2 - y1) / float(h)
    if bw < 0.015 or bh < 0.015 or bw > 0.98 or bh > 0.98:
        return None
    cx = (x1 + x2) * 0.5 / float(w)
    cy = (y1 + y2) * 0.5 / float(h)
    return (cx, cy, bw, bh)


def box_iou_yolo(a, b):
    ax1, ay1, ax2, ay2 = a[0] - a[2] / 2, a[1] - a[3] / 2, a[0] + a[2] / 2, a[1] + a[3] / 2
    bx1, by1, bx2, by2 = b[0] - b[2] / 2, b[1] - b[3] / 2, b[0] + b[2] / 2, b[1] + b[3] / 2
    ix = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    iy = max(0.0, min(ay2, by2) - max(ay1, by1))
    inter = ix * iy
    u = a[2] * a[3] + b[2] * b[3] - inter
    return inter / u if u > 0 else 0.0


def map_teacher_label(raw_lbl):
    s = str(raw_lbl or "").strip().lower()
    for k, cid in LABEL_MAP.items():
        if k in s:
            return cid
    return None


def make_night_ir(img_bgr, rng):
    """Simulate realistic night-vision infrared crib camera (low luma + sensor ISO grain)."""
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    target_luma = float(rng.uniform(28.0, 48.0))
    cur = max(1.0, float(gray.mean()))
    dark = gray * (target_luma / cur)
    sigma = float(rng.uniform(6.0, 13.0))
    noisy = np.clip(dark + rng.normal(0.0, sigma, dark.shape), 0, 255).astype(np.uint8)
    return cv2.cvtColor(noisy, cv2.COLOR_GRAY2BGR)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=os.path.expanduser("~/babycare-nursery-train/raw_data"))
    ap.add_argument("--out-dir", default=os.path.expanduser("~/babycare-nursery-train/yolo_dataset"))
    ap.add_argument("--model-id", default="IDEA-Research/grounding-dino-base")
    ap.add_argument("--box-thr", type=float, default=0.30)
    ap.add_argument("--text-thr", type=float, default=0.25)
    ap.add_argument("--val-ratio", type=float, default=0.18)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    manifest = json.load(open(os.path.join(args.raw_dir, "manifest.json"), encoding="utf-8"))
    items = []
    for x in manifest.get("openimages", []):
        items.append({"file": x["file"], "role": x["role"], "gt_boxes": x.get("boxes", []), "src": "oi"})
    for x in manifest.get("wikimedia", []):
        items.append({"file": x["file"], "role": x["role"], "gt_boxes": [], "src": "wiki", "title": x.get("title", "")})

    print(f"Total raw items loaded: {len(items)}", flush=True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"Loading GroundingDINO teacher ({args.model_id}) on {device}...", flush=True)
    processor = AutoProcessor.from_pretrained(args.model_id)
    model = AutoModelForZeroShotObjectDetection.from_pretrained(args.model_id).to(device)
    model.eval()

    out = Path(args.out_dir)
    if out.exists():
        shutil.rmtree(out)
    for sp in ("train", "val"):
        (out / "images" / sp).mkdir(parents=True, exist_ok=True)
        (out / "labels" / sp).mkdir(parents=True, exist_ok=True)
    (out / "calib_images").mkdir(parents=True, exist_ok=True)

    # Deduplicate by content hash & run teacher labeling
    rng = random.Random(args.seed)
    np_rng = np.random.default_rng(args.seed)
    seen_sha = set()
    labeled_by_role = {}
    class_counts = {i: 0 for i in range(len(CLASSES))}

    for idx, it in enumerate(items):
        fp = it["file"]
        if not os.path.isfile(fp):
            continue
        raw_bytes = open(fp, "rb").read()
        sha = hashlib.sha256(raw_bytes).hexdigest()[:16]
        if sha in seen_sha:
            continue
        seen_sha.add(sha)

        img_bgr = cv2.imread(fp)
        if img_bgr is None or img_bgr.shape[0] < 120 or img_bgr.shape[1] < 120:
            continue
        # Drop monochrome/vintage scans & printed ads on Wikimedia (mean HSV saturation < 11)
        if it["src"] == "wiki":
            sat = float(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)[:, :, 1].mean())
            if sat < 11.0:
                continue
        h, w = img_bgr.shape[:2]
        role = it["role"]
        allowed = ROLE_ALLOWED_IDS.get(role, set(range(len(CLASSES))))
        prompt_text = ROLE_PROMPTS.get(role, "baby bottle. pacifier. diaper. baby crib. baby.")

        final_boxes = []  # list of (cls_id, cx, cy, bw, bh)

        # 1. Start with OpenImages human-annotated GT boxes (diaper & crib)
        for tag, xmin, xmax, ymin, ymax in it["gt_boxes"]:
            cid = {"diaper": 2, "crib": 3}.get(tag)
            if cid is not None and cid in allowed:
                yb = xyxy_to_yolo(xmin * w, ymin * h, xmax * w, ymax * h, w, h)
                if yb:
                    final_boxes.append((cid, *yb))

        # 2. Run GroundingDINO teacher on positive categories (skip hard negatives -> pure empty labels!)
        if allowed and prompt_text:
            try:
                pil_im = Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB))
                inputs = processor(images=pil_im, text=prompt_text, return_tensors="pt").to(device)
                with torch.no_grad():
                    outputs = model(**inputs)
                res = _post_process_gdino(
                    processor, outputs, inputs.input_ids,
                    args.box_thr, args.text_thr, [(h, w)],
                )[0]
                text_labels = res.get("text_labels") or res.get("labels") or []
                for box, sc, raw_lbl in zip(res["boxes"].cpu().tolist(), res["scores"].cpu().tolist(), text_labels):
                    cid = map_teacher_label(raw_lbl)
                    if cid is None or cid not in allowed:
                        continue
                    if sc < CLASS_MIN_SCORE.get(cid, args.box_thr):
                        continue
                    yb = xyxy_to_yolo(box[0], box[1], box[2], box[3], w, h)
                    if not yb:
                        continue
                    # Reject degenerate huge full-frame boxes for small handheld props
                    if cid in (0, 1, 2) and (yb[2] * yb[3] > 0.72):
                        continue
                    # Deduplicate overlapping boxes of same class against OpenImages GT
                    if any(b[0] == cid and box_iou_yolo(b[1:], yb) > 0.55 for b in final_boxes):
                        continue
                    final_boxes.append((cid, *yb))
            except Exception as e:
                print(f"  WARN teacher on {os.path.basename(fp)}: {e}", flush=True)

        # Keep positive-category images only if at least 1 box was labeled; always keep hard negatives!
        if allowed and not final_boxes:
            continue

        labeled_by_role.setdefault(role, []).append({
            "file": fp, "role": role, "sha": sha, "boxes": final_boxes,
        })
        for b in final_boxes:
            class_counts[b[0]] += 1

        if (idx + 1) % 80 == 0:
            print(f"  Processed {idx+1}/{len(items)} images... boxes={class_counts}", flush=True)

    # Stratified train / val split per role + Night-IR augmentation on 25% of train split!
    n_train = n_val = n_ir = n_calib = 0
    for role, rows in sorted(labeled_by_role.items()):
        rng.shuffle(rows)
        val_k = max(1, int(round(len(rows) * args.val_ratio))) if len(rows) >= 4 else 0
        for i, row in enumerate(rows):
            split = "val" if i < val_k else "train"
            stem = f"{role}_{row['sha']}"
            img_bgr = cv2.imread(row["file"])
            # Resize overly large images to max 960px side for fast clean training
            hh, ww = img_bgr.shape[:2]
            if max(hh, ww) > 960:
                sc = 960.0 / max(hh, ww)
                img_bgr = cv2.resize(img_bgr, (int(ww * sc), int(hh * sc)), interpolation=cv2.INTER_AREA)

            dst_img = out / "images" / split / f"{stem}.jpg"
            dst_lbl = out / "labels" / split / f"{stem}.txt"
            cv2.imwrite(str(dst_img), img_bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])
            lbl_lines = [f"{b[0]} {b[1]:.6f} {b[2]:.6f} {b[3]:.6f} {b[4]:.6f}" for b in row["boxes"]]
            dst_lbl.write_text("\n".join(lbl_lines) + ("\n" if lbl_lines else ""), encoding="utf-8")

            if split == "val":
                n_val += 1
            else:
                n_train += 1
                if n_calib < 120:
                    cv2.imwrite(str(out / "calib_images" / f"{stem}.jpg"), img_bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])
                    n_calib += 1
                # Night-IR augmentation: 40% for handheld props (bottle/pacifier/diaper), 20% for others
                ir_prob = 0.40 if role in ("baby_bottle", "oi_bottle_milk", "pacifier", "diaper", "oi_diaper") else 0.20
                if rng.random() < ir_prob:
                    ir_img = make_night_ir(img_bgr, np_rng)
                    cv2.imwrite(str(out / "images" / "train" / f"{stem}_nightir.jpg"), ir_img, [cv2.IMWRITE_JPEG_QUALITY, 88])
                    (out / "labels" / "train" / f"{stem}_nightir.txt").write_text(
                        "\n".join(lbl_lines) + ("\n" if lbl_lines else ""), encoding="utf-8"
                    )
                    n_ir += 1

    yaml_text = (
        f"path: {out}\n"
        f"train: images/train\n"
        f"val: images/val\n"
        f"nc: {len(CLASSES)}\n"
        f"names:\n" + "".join(f"  {i}: {name}\n" for i, name in enumerate(CLASSES))
    )
    (out / "dataset.yaml").write_text(yaml_text, encoding="utf-8")
    stats = {
        "train_images": n_train + n_ir,
        "train_rgb": n_train,
        "train_night_ir_aug": n_ir,
        "val_images": n_val,
        "calib_images": n_calib,
        "class_box_counts": {CLASSES[k]: v for k, v in class_counts.items()},
        "roles": {k: len(v) for k, v in sorted(labeled_by_role.items())},
    }
    (out / "dataset_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    _save_qa_grid(out)
    print("\n=== DATASET PREPARATION COMPLETE ===", flush=True)
    print(json.dumps(stats, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
