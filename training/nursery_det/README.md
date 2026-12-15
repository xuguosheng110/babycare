# Babycare Nursery Object Detector Training Kit (`Babycare-Nursery-YOLO11n`)

Why train a dedicated nursery prop detector?

- Official precompiled `DOSOD` BPU `.bin` weights (`dosod_mlp3x_{s,m,l}_rep-int8.bin`) ship with **COCO-80** vocabularies, which have **no** `diaper`, `pacifier`, `wet wipes`, or `crib` classes, and exhibit near-0% recall on horizontal/handheld baby bottles during feeding while falsely triggering on adult coffee cups.
- This lightweight training pipeline fine-tunes `YOLO11n` on a real, multi-source nursery dataset with **hard-negative adult cup/chair suppression** and **25% Night-IR grayscale/ISO-grain augmentation**, exporting:
  1. `babycare_nursery_yolo11n_416.onnx` (~10 MB) — runs directly in `Babycare` via `NurseryOnnxDetector` (`onnxruntime` or OpenCV DNN zero-dep fallback) on RDK X5, Raspberry Pi, Orange Pi, Jetson, and x86.
  2. `babycare_nursery_yolo11n_640.onnx` + `rdk_x5_hb_mapper_config.yaml` + `calib_images/` — ready for D-Robotics OpenExplorer `hb_mapper makertbin` INT8 compilation to RDK X5 `bayes-e` BPU `.bin`.

## Target Classes (`nursery_vocab.json`)

| ID | Label | Babycare Prop Group | Suggested Action |
|---:|---|---|---|
| 0 | `baby bottle` | `feeding_prop` (`奶瓶`) | `feed_bottle` |
| 1 | `pacifier` | `soothe_prop` (`安抚奶嘴`) | `holding_soothe` |
| 2 | `diaper` | `diaper_prop` (`纸尿裤`) | `diaper_wet` |
| 3 | `crib` | `crib_anchor` (`婴儿床`) | `None` (crib anchor) |

> People/babies are already tracked at 20–30 fps by `YOLO26M` + `YOLOv8s-Pose` on the RDK X5 BPU, so dedicating 100% of `Babycare-Nursery-YOLO11n` capacity to the 4 core nursery props maximizes recall and eliminates adult-as-baby false positives.

## Quick Start (Linux / WSL2 with NVIDIA GPU)

```bash
# 1. Auto-label raw dataset (OpenImages V7 GT + curated nursery photos + 25% Night-IR aug)
#    Tip: in mainland China, set HF_ENDPOINT=https://hf-mirror.com
python3 training/nursery_det/auto_label_and_prepare.py \
  --raw-dir ~/babycare-nursery-train/raw_data \
  --out-dir ~/babycare-nursery-train/yolo_dataset

# 2. Train YOLO11n + evaluate held-out hard-negative FPR + export ONNX & RDK X5 BPU kit
python3 training/nursery_det/train_and_export.py \
  --data ~/babycare-nursery-train/yolo_dataset/dataset.yaml \
  --out ~/babycare-nursery-train/runs \
  --epochs 65 --imgsz 416 --batch 32
```

## Deploy ONNX Immediately on RDK X5 (or Any Board)

```bash
sudo mkdir -p /opt/babycare/models/nursery
sudo cp runs/export/babycare_nursery_yolo11n_416.onnx /opt/babycare/models/nursery/
sudo cp runs/export/nursery_vocab.json /opt/babycare/models/nursery/
```

Update `/etc/babycare/dosod.json`:

```json
{
  "enabled": true,
  "model_path": "/opt/babycare/models/nursery/babycare_nursery_yolo11n_416.onnx",
  "vocab_path": "/opt/babycare/models/nursery/nursery_vocab.json",
  "score_threshold": 0.28,
  "nursery_only": true
}
```

`babycare-gate` automatically detects the `.onnx` suffix and routes inference to `NurseryOnnxDetector`.

## Optional: Compile to RDK X5 BPU `.bin` (~10–15 ms)

Inside the official D-Robotics OpenExplorer Docker image (`openexplorer/ai_toolchain_ubuntu_20_x5_cpu`):

```bash
cd runs/export
cp -r ~/babycare-nursery-train/yolo_dataset/calib_images ./calib_images
hb_mapper makertbin --config rdk_x5_hb_mapper_config.yaml --model-type onnx
```
