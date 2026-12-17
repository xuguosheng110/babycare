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

## Product-Grade V7 & V7.1 Balanced-Calibration Workflow (36 Classes · RDK X5 Champion)

V7 benchmarks 6 real RDK X5 `bayes-e` BPU models (`YOLO11s`, `YOLO11m`, `YOLO26s o2o/o2m`, `YOLO26m o2o/o2m`) head-to-head on zero-leakage screened OOD (`eval_screened.json`, 1,136 images) and 57 Pigeon bottles across 320 / 100 / 48 px scales.

**Pre-compiled V7.1 BPU `.bin`, 6-head FP32 `.onnx`, PyTorch `best.pt`, OpenExplorer `v1.2.8` configs & hardware reports** are hosted on Baidu Netdisk (version-isolated, `V8` will live in its own subfolder):
- 🔗 **Baidu Netdisk (`babycare_release`)**: <https://pan.baidu.com/s/5GCW0t0hullM4NdQcmhEXEQ>

### Real RDK X5 Hardware Scoreboard (`score_thr=0.28`, Screened 1,136 OOD + 57 Pigeon)

| Model (`bayes-e` BPU `.bin`) | Size | BPU Latency | `bottle_IR` | `formula` | `HH5` Retention | `cup+thermos` FPR (↓) | `chair` FPR (↓) | Pigeon `48px` S1 | Pigeon `48px` + Wrist Zoom |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `V6-YOLO11s` (Fast Edition) | 9.9 MB | **15.9 ms** | 44.4% | 92.0% | 75.8% | 5.3% | **0.0%** | 31.6% | 80.7% |
| `V7-YOLO26m-o2m` (DFL-free) | 20.0 MB | 48.2 ms | 54.8% | 92.0% | 75.8% | **2.5%** | **0.0%** | **64.9%** | 87.7% |
| `V7-YOLO11m` (Orig Bottle-Skewed Cal) | 20.2 MB | 44.9 ms | 56.2% | 92.0% | 80.0% | 4.5% | **0.0%** | 40.4% | 91.2% |
| **`V7.1-YOLO11m-BalCal` (12-Class 50/50 Cal)** | 20.2 MB | 44.9 ms | 58.5% | **96.0%** | 81.1% | **3.8%** | **0.0%** | 57.9% | 98.2% (4/5 CN) |
| `V7.1-YOLO26m-o2m-BalCal` (12-Class 50/50 Cal) | 20.0 MB | 42.3 ms | 72.3% / 53.8% | 86.0% | 77.4% | 4.5% | 2.5% | 66.7% | 87.7% |
| `V8-YOLO26m-o2m-BalCal` (18.9k Clean · DFL-free) | 20.1 MB | **38.1 ms** | 73.1% / 55.4% | 76.0% | 74.2% | 7.1% | 2.5% | 56.1% | 91.2% (5/5 CN) |
| 🏆 **`V8-YOLO11m-BalCal` (18.9k Clean + Small-Scale CP)** | 20.2 MB | 40.0 ms | **79.2% / 59.2%** | 92.0% | **82.1%** | **4.5%** (@0.35) | **0.0%** (@0.35) | **75.4%** | **98.2% (5/5 CN)** |

> **Why `YOLO26m` wins FP32 (`mAP50 0.5633` vs `0.5548`) yet `V8-YOLO11m` wins on RDK X5 `bayes-e` INT8 BPU**: Under identical 18,927-image `yolo_dataset_v8` training and identical 120 balanced (60 RGB + 60 IR) calibration tensors, `YOLO26m`'s DFL-free 4-channel box head and wider classification activation range (`30.97` vs `18.88`) incur **+35%–54% higher INT8 L1 quantization drift** (`cls_80/40/20 L1 = 1.05/1.13/1.20` vs `0.78/0.87/0.78` on `YOLO11m`). Thus the optimal RDK X5 heterogeneous pair is **`YOLO26m-Pose`** (person tracking + wrists) + **`V8-YOLO11m-BalCal`** (36-class nursery props, `5/8` hard gates, real TP-LINK Pigeon white-cap bottle caught in **Stage-1 at `0.650`**). `V8-YOLO26m-o2m-BalCal` (`diaper_IR 60.2%`, `pacifier_RGB 100%`) is shipped right beside it in `v8/` for 1-line switching.

### Key Verified Engineering Lessons (V6 → V7 → V7.1)

1. **12-Class Balanced 50% Day / 50% IR Calibration (`BalCal`)**: Replacing bottle-skewed calibration tensors (110/120 from `baby bottle`) with 12 classes × 10 images (60 Day + 60 IR) lifted 48px Pigeon Stage-1 recall by **+17.5%** (`40.4% → 57.9%`), `bottle_IR` by **+2.3%**, `formula` by **+4.0%**, and cut `cup+thermos` FPR to **3.8%** with **zero retraining**.
2. **Pose-Guided Wrist-Zone Stage-2 Zoom (`pose_wrist_zoom`)**: Coupling `YOLO26m-Pose` wrist keypoints (`#9/#10`) with a `220×220` Stage-2 crop rescales tiny 48px handheld bottles to ~140px in the 640×640 BPU input, raising 57-bottle Pigeon recall to **98.2% (56/57)**.
3. **Dual-Head YOLO26 Export Fix**: Always set `head.end2end = True` (`--head one2one`) or `False` (`--head one2many`) **before** `pt_model.fuse()` in `export_rdk_x5_bpu.py`.
4. **Fail-Closed Acceptance (`accept_bpu_model.py`)**: All mandatory daylight, Night-IR, hard-negative, household, and `--user-bottle-img` buckets fail closed if empty or missing; pass `--manifest /path/to/eval_screened.json` for zero-leakage evaluation.

### Reproduce V7.1 BPU Compilation from `.pt` / `.onnx`

```bash
# 1. Export 6-head BPU-compatible ONNX (opset 11, C-dim Softmax attention)
python3 training/nursery_det/export_rdk_x5_bpu.py \
  --weights babycare_nursery_v7_yolo11m_best.pt \
  --out-dir ./export_v71 \
  --prefix babycare_nursery_v7_yolo11m_balcal_bayese_640x640_nv12 \
  --precision int8_max

# 2. Place 120 balanced float32 NCHW (0..255, 60 Day + 60 IR) .rgbchw tensors in
#    ./export_v71/calibration_data_rgb_f32_640/ and compile via OpenExplorer v1.2.8:
docker run --rm -v "$PWD/export_v71:/work" \
  openexplorer/ai_toolchain_ubuntu_20_x5_cpu:v1.2.8 \
  bash /work/compile_balcal.sh

# 3. Grade on real RDK X5 hardware against screened zero-leakage OOD suite:
PYTHONPATH=/opt/babycare/app python3 training/nursery_det/accept_bpu_model.py \
  --model ./export_v71/babycare_nursery_v7_yolo11m_balcal_bayese_640x640_nv12.bin \
  --vocab ./export_v71/nursery_v7_vocab.json \
  --eval-dir /tmp/eval_v1_ood \
  --manifest /tmp/eval_v1_ood/eval_screened.json \
  --user-bottle-img /path/to/real_ipc_bottle.jpg \
  --name V7.1-YOLO11m-BalCal
```

## Optional: Compile V2 ONNX to RDK X5 BPU `.bin`

Inside the official D-Robotics OpenExplorer Docker image (`openexplorer/ai_toolchain_ubuntu_20_x5_cpu`):

```bash
cd runs/export
cp -r ~/babycare-nursery-train/yolo_dataset/calib_images ./calib_images
hb_mapper makertbin --config rdk_x5_hb_mapper_config.yaml --model-type onnx
```
