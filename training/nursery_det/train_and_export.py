"""Train custom Babycare Nursery YOLO11n detector on RTX GPU & export ONNX + RDK X5 BPU build kit.

Usage:
  python3 training/nursery_det/train_and_export.py \
      --data ~/babycare-nursery-train/yolo_dataset/dataset.yaml \
      --out ~/babycare-nursery-train/runs \
      --epochs 60 --imgsz 416
"""
import argparse
import glob
import json
import os
import shutil
from pathlib import Path

from ultralytics import YOLO

CLASSES = [
    "baby bottle",
    "pacifier",
    "diaper",
    "crib",
]

HB_MAPPER_YAML = """# D-Robotics RDK X5 (bayes-e BPU) OpenExplorer INT8 PTQ config for Babycare Nursery YOLO11n
model_parameters:
  onnx_model: './babycare_nursery_yolo11n_640.onnx'
  march: 'bayes-e'
  layer_out_dump: False
  working_dir: './bpu_build_output'
  output_model_file_prefix: 'babycare_nursery_yolo11n_bayese_640x640_nv12'

input_parameters:
  input_name: 'images'
  input_type_rt: 'nv12'
  input_type_train: 'rgb'
  input_layout_train: 'NCHW'
  input_shape: '1x3x640x640'
  norm_type: 'data_scale'
  scale_value: 0.003921568627451

calibration_parameters:
  cal_data_dir: './calib_images'
  cal_data_type: 'float32'
  calibration_type: 'default'
  max_percentile: 0.9999

compiler_parameters:
  compile_mode: 'latency'
  debug: False
  optimize_level: 'O3'
"""


def eval_hard_negatives(model, val_img_dir, val_lbl_dir, imgsz=416, conf=0.25):
    """Explicitly measure False Positive Rate on held-out hard negatives (cups & chairs)."""
    neg_total = 0
    neg_fp = 0
    fp_details = []
    for img_p in sorted(glob.glob(os.path.join(val_img_dir, "*.jpg"))):
        stem = Path(img_p).stem
        lbl_p = os.path.join(val_lbl_dir, f"{stem}.txt")
        is_neg = (not os.path.exists(lbl_p)) or (Path(lbl_p).read_text(encoding="utf-8").strip() == "")
        if not is_neg:
            continue
        neg_total += 1
        preds = model.predict(img_p, imgsz=imgsz, conf=conf, verbose=False)[0]
        if len(preds.boxes) > 0:
            neg_fp += 1
            dets = [(CLASSES[int(c)], round(float(s), 3)) for c, s in zip(preds.boxes.cls.tolist(), preds.boxes.conf.tolist())]
            fp_details.append({"file": os.path.basename(img_p), "dets": dets})
    fpr = round(100.0 * neg_fp / neg_total, 1) if neg_total else 0.0
    return {"hard_neg_total": neg_total, "hard_neg_fp": neg_fp, "hard_neg_fpr_pct": fpr, "fp_examples": fp_details[:10]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.path.expanduser("~/babycare-nursery-train/yolo_dataset/dataset.yaml"))
    ap.add_argument("--out", default=os.path.expanduser("~/babycare-nursery-train/runs"))
    ap.add_argument("--base", default="yolo11n.pt")
    ap.add_argument("--epochs", type=int, default=65)
    ap.add_argument("--imgsz", type=int, default=416)
    ap.add_argument("--batch", type=int, default=32)
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"=== Training {args.base} on {args.data} (epochs={args.epochs}, imgsz={args.imgsz}) ===", flush=True)
    model = YOLO(args.base)
    model.train(
        data=args.data,
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        project=str(out_dir),
        name="nursery_yolo11n",
        exist_ok=True,
        patience=25,
        cos_lr=True,
        lr0=0.005,
        hsv_h=0.015,
        hsv_s=0.5,
        hsv_v=0.45,
        degrees=18.0,
        fliplr=0.5,
        mosaic=0.85,
        mixup=0.1,
        close_mosaic=15,
        workers=4,
        verbose=True,
    )

    best_pt = out_dir / "nursery_yolo11n" / "weights" / "best.pt"
    best = YOLO(str(best_pt))
    metrics = best.val(data=args.data, imgsz=args.imgsz, verbose=False)

    data_root = Path(args.data).parent
    hn = eval_hard_negatives(best, str(data_root / "images" / "val"), str(data_root / "labels" / "val"), imgsz=args.imgsz, conf=0.25)

    # Export 1: Edge ONNX (416x416, opset=12, static) for immediate cross-platform / RDK X5 ONNX deployment
    export_dir = out_dir / "export"
    export_dir.mkdir(parents=True, exist_ok=True)
    onnx_416 = best.export(format="onnx", imgsz=args.imgsz, opset=12, simplify=False, dynamic=False)
    dst_416 = export_dir / f"babycare_nursery_yolo11n_{args.imgsz}.onnx"
    shutil.copy2(onnx_416, dst_416)

    # Export 2: 640x640 static ONNX + OpenExplorer hb_mapper config for RDK X5 BPU .bin compilation
    onnx_640 = best.export(format="onnx", imgsz=640, opset=12, simplify=False, dynamic=False)
    dst_640 = export_dir / "babycare_nursery_yolo11n_640.onnx"
    shutil.copy2(onnx_640, dst_640)
    (export_dir / "rdk_x5_hb_mapper_config.yaml").write_text(HB_MAPPER_YAML, encoding="utf-8")
    (export_dir / "nursery_vocab.json").write_text(json.dumps(CLASSES, ensure_ascii=False, indent=2), encoding="utf-8")

    per_class = {}
    for cid, ap50 in zip(list(metrics.ap_class_index), list(metrics.box.ap50)):
        per_class[CLASSES[int(cid)]] = round(float(ap50), 4)

    summary = {
        "base_model": args.base,
        "epochs": args.epochs,
        "imgsz": args.imgsz,
        "mAP50": round(float(metrics.box.map50), 4),
        "mAP50_95": round(float(metrics.box.map), 4),
        "precision": round(float(metrics.box.mp), 4),
        "recall": round(float(metrics.box.mr), 4),
        "per_class_ap50": per_class,
        "hard_negatives_val": hn,
        "onnx_edge_path": str(dst_416),
        "onnx_bpu_path": str(dst_640),
        "onnx_size_mb": round(dst_416.stat().st_size / (1024 * 1024), 2),
    }
    (export_dir / "train_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== TRAINING & EXPORT SUMMARY ===", flush=True)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
