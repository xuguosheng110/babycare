#!/usr/bin/env bash
# Download official D-Robotics DOSOD RDK X5 BPU model (.bin, zero ROS2)
# and optionally enable `/etc/babycare/dosod.json`.
#
# Usage:
#   sudo bash scripts/download_dosod_model.sh              # default: dosod_mlp3x_s_rep-int8.bin (12.4 MB, ~31 FPS)
#   sudo bash scripts/download_dosod_model.sh --variant m  # dosod_mlp3x_m_rep-int8.bin (26.9 MB, ~20 FPS)
#   sudo bash scripts/download_dosod_model.sh --enable     # also write /etc/babycare/dosod.json & restart gate
set -euo pipefail

VARIANT="s"
QUANT="int8"
ENABLE=0
MODEL_DIR="${BABYCARE_DOSOD_DIR:-/opt/babycare/models/dosod}"
ETC_DIR="${BABYCARE_ETC:-/etc/babycare}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --variant) VARIANT="$2"; shift ;;
    --quant)   QUANT="$2"; shift ;;
    --enable)  ENABLE=1 ;;
    -h|--help)
      echo "Usage: sudo bash $0 [--variant s|m|l] [--quant int8|int16] [--enable]"
      exit 0 ;;
    *) echo "Unknown arg: $1" >&2; exit 2 ;;
  esac
  shift
done

FNAME="dosod_mlp3x_${VARIANT}_rep-${QUANT}.bin"
TARGET="${MODEL_DIR}/${FNAME}"
mkdir -p "$MODEL_DIR"

if [[ -s "$TARGET" ]]; then
  echo "[dosod] 模型已存在: $TARGET ($(du -h "$TARGET" | cut -f1))"
else
  URLS=(
    "https://hf-mirror.com/D-Robotics/DOSOD/resolve/main/rdkx5/${FNAME}"
    "https://huggingface.co/D-Robotics/DOSOD/resolve/main/rdkx5/${FNAME}"
  )
  TMP="${TARGET}.part"
  rm -f "$TMP"
  OK=0
  for U in "${URLS[@]}"; do
    echo "[dosod] 正在下载 ${FNAME} <- ${U}"
    if curl -fL --connect-timeout 15 --max-time 300 -o "$TMP" "$U"; then
      if [[ $(stat -c%s "$TMP" 2>/dev/null || wc -c < "$TMP") -gt 5000000 ]]; then
        mv "$TMP" "$TARGET"
        OK=1
        break
      fi
    fi
    rm -f "$TMP"
  done
  if [[ $OK -ne 1 ]]; then
    echo "[dosod] 下载失败，请检查网络或手动从 https://huggingface.co/D-Robotics/DOSOD/tree/main/rdkx5 下载 ${FNAME} 放入 ${MODEL_DIR}" >&2
    exit 1
  fi
  echo "[dosod] 下载完成: $TARGET ($(du -h "$TARGET" | cut -f1))"
fi

if [[ $ENABLE -eq 1 ]]; then
  mkdir -p "$ETC_DIR"
  cat > "${ETC_DIR}/dosod.json" <<EOF
{
  "enabled": true,
  "model_path": "${TARGET}",
  "vocab_path": "",
  "score_threshold": 0.25,
  "iou_threshold": 0.45,
  "top_k": 50,
  "nursery_only": true,
  "interval_s": 0.8,
  "window_s": 20.0,
  "min_hits": 2,
  "emit_cooldown_s": 45.0,
  "require_trigger": true,
  "require_hoi": true
}
EOF
  chown babycare:babycare "${ETC_DIR}/dosod.json" 2>/dev/null || true
  chmod 0644 "${ETC_DIR}/dosod.json"
  echo "[dosod] 已写入 ${ETC_DIR}/dosod.json"
  if command -v systemctl >/dev/null 2>&1 && systemctl is-enabled babycare-gate.service >/dev/null 2>&1; then
    systemctl restart babycare-gate.service
    echo "[dosod] 已重启 babycare-gate.service 使 DOSOD 补充检测生效"
  fi
fi
