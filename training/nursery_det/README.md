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

## Product-Grade V3 Workflow (28 Household + Nursery Classes -> Native RDK X5 BPU `.bin`)

For production RDK X5 deployment, use the V3 multi-source 28-class pipeline (`YOLO11s` 640×640 NV12, compiled to native RDK X5 `bayes-e` BPU `.bin`, **~16.4 ms BPU / 60.8 FPS** with 0% CPU inference load):

- **9 core nursery care props**: `baby bottle`, `pacifier`, `diaper`, `wet wipes`, `formula can`, `bib`, `bottle warmer`, `crib`, `stroller`
- **4 sleep-safety & comfort props**: `blanket`, `pillow`, `towel`, `teddy bear`
- **15 retained everyday household classes** (context + explicit negative-class competition against `baby bottle`): `person`, `bed`, `chair`, `couch`, `dining table`, `wardrobe`, `bottle`, `cup`, `bowl`, `spoon`, `cell phone`, `laptop`, `tv`, `book`, `backpack`

```bash
# 1. Build 28-class dual-teacher cross-labeled dataset + wide-angle Copy-Paste + Night-IR + 120 BPU .rgbchw
python3 training/nursery_det/build_v3_product_dataset.py \
  --manifest ~/babycare-nursery-train/v3_raw/manifest_v3.json \
  --out-dir ~/babycare-nursery-train/yolo_dataset_v3

# 2. Train YOLO11s (640x640) on GPU & export official D-Robotics 6-head BPU ONNX + YAML
python3 training/nursery_det/export_rdk_x5_bpu.py \
  --weights ~/babycare-nursery-train/runs_v3/nursery_v3_yolo11s/weights/best.pt \
  --out-dir ~/babycare-nursery-train/runs_v3/export_bpu \
  --imgsz 640

# 3. Compile INT8 bayes-e BPU .bin inside official OpenExplorer v1.2.8 Docker & strip 3 bbox dequant nodes
docker run --rm -v "$PWD:/work" -w /work openexplorer/ai_toolchain_ubuntu_20_x5_cpu:v1.2.8 bash -c '
  hb_mapper makertbin --model-type onnx --config /work/rdk_x5_v3_bpu.yaml &&
  cd /work/bpu_build_v3 &&
  hb_model_modifier babycare_nursery_v3_yolo11s_bayese_640x640_nv12.bin \
    -r /model.23/cv2.0/cv2.0.2/Conv_output_0_HzDequantize \
    -r /model.23/cv2.1/cv2.1.2/Conv_output_0_HzDequantize \
    -r /model.23/cv2.2/cv2.2.2/Conv_output_0_HzDequantize
'
```

`babycare-gate` automatically detects 6-head YOLO `.bin` models via `YoloBpu6HeadDetector` (`hobot_dnn.pyeasy_dnn`), lighting up all **5/5** Babycare prop groups (`feeding_prop`, `diaper_prop`, `soothe_prop`, `sleep_safety_prop`, `crib_anchor`).

## Product-Grade V6 Workflow (36 Classes · 15.87 ms / 62.9 FPS on RDK X5 BPU)

`build_v4_product_dataset.py` + `build_v5_product_dataset.py` expand the 28-class V3 taxonomy to **36 classes** by adding:
- **6 new nursery care classes**: `breast pump`, `changing pad`, `high chair`, `thermometer`, `baby sleeping bag`, `bed rail`
- **2 explicit hard-negative competitors**: `thermos` (vs `baby bottle`) and `tissue box` (vs `wet wipes`)

Key verified training & OpenExplorer v1.2.8 BPU lessons baked into `export_rdk_x5_bpu.py`:
1. **Lock `AdamW` explicitly** (`optimizer="AdamW"`) when training sets exceed 10,000 images (prevents Ultralytics `optimizer="auto"` from switching to under-converged `SGD`).
2. **Lock `calibration_type: 'max'`, `max_percentile: 0.99995`, `per_channel: False`** (`--precision int8_max`, now the default in `export_rdk_x5_bpu.py`) with 120 interleaved 50% Night-IR / 50% Daylight letterbox-127 `.rgbchw` frames — prevents `hb_mapper` from falling into `kl` (which inflates `cls_40` Chebyshev error 11×) and yields **15.87 ms (62.9 FPS)** single-subgraph BPU inference with **0.0% `cup_trap` & 0.0% `chair_trap` FPR** on zero-overlap `Babycare-Eval-V1` (1,151 images).
3. Run objective real-hardware grading on RDK X5 with `accept_bpu_model.py` before promoting any candidate `.bin` to production.

## Optional: Compile V2 ONNX to RDK X5 BPU `.bin`

Inside the official D-Robotics OpenExplorer Docker image (`openexplorer/ai_toolchain_ubuntu_20_x5_cpu`):

```bash
cd runs/export
cp -r ~/babycare-nursery-train/yolo_dataset/calib_images ./calib_images
hb_mapper makertbin --config rdk_x5_hb_mapper_config.yaml --model-type onnx
```
