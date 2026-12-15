#!/usr/bin/env bash
# babycare colleague install on a stock RDK X5 (RDK OS 3.5.x / Ubuntu 22.04 aarch64).
# Usage:
#   sudo ./install.sh                 # install deps, models, units (capture NOT enabled)
#   sudo ./install.sh --dry-run       # print actions only
#   sudo ./install.sh --enable-capture  # also enable go2rtc+audio (after clap calibration)
#   sudo ./install.sh --enable-panel  # also enable babycare-panel (8090, LAN)
#   sudo ./install.sh --uninstall     # remove units/files this script installed (keeps data)
#
# Never touches: cam-service, babycare-portal, recording disk contents, babycare-daily.timer.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
PREFIX="${BABYCARE_PREFIX:-/opt/babycare}"
ETC="${BABYCARE_ETC:-/etc/babycare}"
STATE="${BABYCARE_STATE:-/var/lib/babycare}"
VENV="$PREFIX/venv"
APP="$PREFIX/app"
MODELS="$PREFIX/models"
TP="$PREFIX/third_party"
GO2RTC_VER=v1.9.14
DRY=0
ENABLE_PANEL=0
UNINSTALL=0
ENABLE_CAPTURE=0
APT_PACKAGES=(ffmpeg python3-venv python3-pip python3-numpy python3-scipy libasound2 curl ca-certificates)

log() { printf '[install] %s\n' "$*"; }
run() {
  if [[ $DRY -eq 1 ]]; then log "DRY: $*"; return 0; fi
  log "+ $*"
  "$@"
}

need_root() {
  if [[ ${EUID:-$(id -u)} -ne 0 && $DRY -eq 0 ]]; then
    echo "请用 sudo 运行（或加 --dry-run）" >&2; exit 1
  fi
}

arch_ok() {
  local a; a=$(uname -m)
  [[ $a == aarch64 || $a == arm64 ]] || { echo "需要 aarch64，当前 $a" >&2; exit 1; }
}

parse() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --dry-run) DRY=1 ;;
      --enable-panel) ENABLE_PANEL=1 ;;
      --uninstall) UNINSTALL=1 ;;
      --enable-capture) ENABLE_CAPTURE=1 ;;
      -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
      *) echo "未知参数: $1" >&2; exit 1 ;;
    esac
    shift
  done
}

sha_file() { sha256sum "$1" | awk '{print $1}'; }

download_check() {
  # download_check URL DEST EXPECTED_SHA256
  local url=$1 dest=$2 expect=$3
  if [[ -f $dest ]] && [[ $(sha_file "$dest") == "$expect" ]]; then
    log "已存在且校验通过: $dest"; return 0
  fi
  run mkdir -p "$(dirname "$dest")"
  local tmp="${dest}.partial"
  if [[ $DRY -eq 1 ]]; then log "DRY: curl $url -> $dest"; return 0; fi
  curl -fsSL --retry 3 --max-time 600 -o "$tmp" "$url"
  local got; got=$(sha_file "$tmp")
  if [[ $got != "$expect" ]]; then
    rm -f "$tmp"; echo "SHA256 不匹配 $dest: got $got expect $expect" >&2; exit 1
  fi
  mv -f "$tmp" "$dest"
  chmod 755 "$dest" 2>/dev/null || true
}

install_apt() {
  if command -v apt-get >/dev/null; then
    run apt-get update -qq
    run apt-get install -y --no-install-recommends "${APT_PACKAGES[@]}"
  else
    log "无 apt-get，跳过系统包（请自行保证 ffmpeg/python3/numpy/scipy/libasound2 可用）"
  fi
}

install_tree() {
  run mkdir -p "$PREFIX" "$ETC" "$STATE/diag" "$STATE/clips" "$MODELS" "$TP" /dev/shm/babycare
  # App: copy package tree (not a git clone into /opt) so install works from any checkout.
  if [[ $DRY -eq 1 ]]; then log "DRY: rsync repo -> $APP"; return 0; fi
  mkdir -p "$APP"
  rsync -a --delete \
    --exclude '.git' --exclude '__pycache__' --exclude '*.pyc' --exclude 'experiments' \
    --exclude '.venv' --exclude 'venv' \
    "$ROOT/babycare" "$ROOT/deploy" "$ROOT/models" "$ROOT/configs" "$ROOT/docs" \
    "$ROOT/pyproject.toml" "$ROOT/README.md" "$ROOT/AGENTS.md" \
    "$APP/"
  # Keep a pointer back to the source checkout for operators.
  printf '%s\n' "$ROOT" > "$PREFIX/install-source.txt"
  date -Is > "$PREFIX/installed-at.txt"
  if git -C "$ROOT" rev-parse HEAD > "$PREFIX/installed-git.txt" 2>/dev/null; then
    :
  elif [[ -n "${BABYCARE_GIT_REV:-}" ]]; then
    printf '%s\n' "$BABYCARE_GIT_REV" > "$PREFIX/installed-git.txt"
  else
    printf 'unknown\n' > "$PREFIX/installed-git.txt"
  fi
}

install_venv() {
  if [[ ! -x $VENV/bin/python3 ]]; then
    run python3 -m venv --system-site-packages "$VENV"
  fi
  # tflite-runtime is optional on hosts that already have it system-wide.
  if [[ $DRY -eq 1 ]]; then log "DRY: pip install tflite-runtime"; return 0; fi
  if ! "$VENV/bin/python3" -c 'import tflite_runtime' 2>/dev/null; then
    "$VENV/bin/pip" install -q --upgrade pip
    "$VENV/bin/pip" install -q tflite-runtime || \
      log "警告: tflite-runtime 安装失败；若系统已有则可忽略"
  fi
  "$VENV/bin/python3" -c 'import numpy,scipy; print("venv ok", numpy.__version__)'
}

install_models() {
  local man="$ROOT/models/manifest.json"
  [[ -f $man ]] || { echo "缺少 $man" >&2; exit 1; }
  # Minimal JSON parse without jq dependency.
  local y_url y_sha y_path g_url g_sha
  y_url=$(python3 -c "import json;print(json.load(open('$man'))['yamnet']['url'])")
  y_sha=$(python3 -c "import json;print(json.load(open('$man'))['yamnet']['sha256'])")
  y_path=$(python3 -c "import json;print(json.load(open('$man'))['yamnet']['path'])")
  g_url=$(python3 -c "import json;print(json.load(open('$man'))['go2rtc']['url'])")
  g_sha=$(python3 -c "import json;print(json.load(open('$man'))['go2rtc']['sha256'])")
  download_check "$y_url" "$MODELS/$y_path" "$y_sha"
  download_check "$g_url" "$TP/go2rtc/$GO2RTC_VER/go2rtc" "$g_sha"
  # P1 pose verification: yolov8s-pose (X5 BPU) + pinned rdk_model_zoo runtime files.
  while IFS='|' read -r spec_url spec_dest spec_sha; do
    download_check "$spec_url" "$MODELS/$spec_dest" "$spec_sha"
  done < <(python3 - "$man" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
p = m['yolov8s_pose']
print('%s|%s|%s' % (p['url'], p['path'], p['sha256']))
r = m['yolov8s_pose_runtime']
for f in r['files']:
    print('%s%s|%s/%s|%s' % (r['url_prefix'], f['path'], r['root'], f['path'], f['sha256']))
PY
)
  # Face plugin models (plugin stays disabled until faceid.json enabled=true).
  while IFS='|' read -r spec_url spec_dest spec_sha; do
    download_check "$spec_url" "$MODELS/$spec_dest" "$spec_sha"
  done < <(python3 - "$man" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
for k in ('faceid', 'yunet'):
    print('%s|%s|%s' % (m[k]['url'], m[k]['path'], m[k]['sha256']))
PY
)
  if [[ $DRY -eq 0 ]]; then
    ln -sfn "$GO2RTC_VER" "$TP/go2rtc/current"
    chmod 755 "$TP/go2rtc/$GO2RTC_VER/go2rtc"
    "$TP/go2rtc/current/go2rtc" -version || true
  fi
}

install_user() {
  if ! id babycare >/dev/null 2>&1; then
    run useradd --system --home "$STATE" --shell /usr/sbin/nologin \
      --groups audio,video,misc babycare || run useradd --system --home "$STATE" --shell /usr/sbin/nologin babycare
  fi
  if [[ $DRY -eq 0 ]]; then
    usermod -aG audio,video,misc babycare 2>/dev/null || true
    chown -R babycare:babycare "$STATE"
    # App/models readable by service user.
    chown -R root:babycare "$APP" "$MODELS" "$TP"
    chmod -R u=rwX,g=rX,o=rX "$APP" "$MODELS" "$TP"
  fi
}

install_config() {
  if [[ ! -f $ETC/go2rtc.yaml ]]; then
    local pixy
    if pixy="$("$ROOT/deploy/pixy-device.sh" 2>/dev/null)"; then
      log "PIXY 设备: $pixy"
    else
      pixy=/dev/video0
      log "警告: /dev/v4l/by-id 下未找到 EMEET PIXY，go2rtc.yaml 暂用 $pixy；插好摄像头后重跑 install.sh 前先删掉 $ETC/go2rtc.yaml"
    fi
    if [[ $DRY -eq 1 ]]; then log "DRY: render go2rtc.yaml (video=$pixy) -> $ETC/go2rtc.yaml"; else
      sed "s#@PIXY_VIDEO@#${pixy}#g" "$ROOT/deploy/go2rtc/go2rtc.yaml" > "$ETC/go2rtc.yaml"
      chmod 0644 "$ETC/go2rtc.yaml"
    fi
  else
    log "保留已有 $ETC/go2rtc.yaml"
    if grep -q '/dev/video[0-9]' "$ETC/go2rtc.yaml" 2>/dev/null; then
      log "警告: $ETC/go2rtc.yaml 写死了 /dev/videoN，摄像头重新枚举后会失效；建议改为 $("$ROOT/deploy/pixy-device.sh" 2>/dev/null || echo "/dev/v4l/by-id/usb-EMEET_EMEET_PIXY_*-video-index0")"
    fi
  fi
  if [[ ! -f $ETC/cry.json ]]; then
    if [[ $DRY -eq 1 ]]; then log "DRY: write $ETC/cry.json"; else
      cat > "$ETC/cry.json" <<'JSON'
{
  "enabled": true,
  "variant": "max_baby_crying",
  "threshold": 0.08,
  "k": 2,
  "n": 4,
  "refractory_s": 10.0,
  "hop_s": 0.5,
  "end_quiet_n": 10,
  "record_on_cry": true,
  "model_path": "/opt/babycare/models/yamnet/yamnet_classification.tflite",
  "threads": 1,
  "rate": 16000,
  "energy_gate": {
    "enabled": true,
    "min_db": -65.0,
    "margin_db": 4.0,
    "hangover_s": 10.0,
    "band_min_ratio": 0.06
  },
  "note": "Validated 16 kHz IPC defaults: max_baby_crying @ 0.08 (2/4) — 100% cry recall & low home FPR"
}
JSON
      chmod 0644 "$ETC/cry.json"
    fi
  fi
  if [[ ! -f $ETC/sleep.json ]]; then
    if [[ $DRY -eq 1 ]]; then log "DRY: write $ETC/sleep.json"; else
      install -m 0644 "$ROOT/configs/sleep.example.json" "$ETC/sleep.json"
    fi
  fi
  if [[ ! -f $ETC/perception.json ]]; then
    if [[ $DRY -eq 1 ]]; then log "DRY: write $ETC/perception.json"; else
      install -m 0644 "$ROOT/configs/perception.example.json" "$ETC/perception.json"
    fi
  fi
  if [[ ! -f $ETC/action.json ]]; then
    if [[ $DRY -eq 1 ]]; then log "DRY: write $ETC/action.json"; else
      install -m 0644 "$ROOT/configs/action.example.json" "$ETC/action.json"
    fi
  fi
  if [[ ! -f $ETC/install-flags.json ]]; then
    if [[ $DRY -eq 1 ]]; then log "DRY: write install-flags"; else
      printf '{"enable_capture": %s, "capture_pending_clap_calibration": true}\n' \
        "$([[ $ENABLE_CAPTURE -eq 1 ]] && echo true || echo false)" > "$ETC/install-flags.json"
    fi
  fi
  if [[ ! -f $ETC/av.json ]]; then
    if [[ $DRY -eq 1 ]]; then log "DRY: write $ETC/av.json"; else
      install -m 0644 "$ROOT/configs/av.example.json" "$ETC/av.json"
    fi
  else
    log "保留已有 $ETC/av.json"
  fi
  # Directory must be traversable by service user; keep secret files 0600.
  if [[ $DRY -eq 0 ]]; then
    chgrp babycare "$ETC" 2>/dev/null || true
    chmod 0750 "$ETC"
    chmod 0644 "$ETC/cry.json" "$ETC/install-flags.json" "$ETC/av.json" "$ETC/sleep.json" "$ETC/action.json" "$ETC/perception.json" 2>/dev/null || true
  fi
}

install_faceid_panel() {
  # libfaceid_roi.so: faceID.hbm is a resizer model -> hbDNNRoiInfer via ctypes.
  run mkdir -p "$PREFIX/lib"
  run g++ -O2 -shared -fPIC "$ROOT/babycare/plugins/faceid/native/faceid_roi.cc" -o "$PREFIX/lib/libfaceid_roi.so" -ldnn
  run install -d -m 0700 -o babycare -g babycare "$STATE/faceid"
  run install -d -m 0700 "$STATE/panel" "$STATE/panel/backups"
  if [[ ! -f $ETC/faceid.json ]]; then
    run install -m 0644 "$ROOT/configs/faceid.example.json" "$ETC/faceid.json"
  fi
  if [[ $DRY -eq 0 && ! -f $ETC/panel.secret ]]; then
    PYTHONPATH="$APP" "$VENV/bin/python3" -c 'import sys; from babycare.panel.server import ensure_secret; ensure_secret(sys.argv[1])' "$ETC/panel.secret"
    log "面板初始密码已生成: $ETC/panel.secret (0600，自行 cat 查看)"
  fi
  if [[ $ENABLE_PANEL -eq 1 ]]; then
    run install -m 0644 "$ROOT/deploy/babycare-panel.service.example" /etc/systemd/system/babycare-panel.service
    if [[ $DRY -eq 0 ]]; then systemctl daemon-reload; fi
    run systemctl enable --now babycare-panel.service
  fi
}

install_udev() {
  if [[ -f $ROOT/deploy/99-babycare-pixy.rules ]]; then
    run install -m 0644 "$ROOT/deploy/99-babycare-pixy.rules" /etc/udev/rules.d/99-babycare-pixy.rules
  fi
  if [[ -f $ROOT/deploy/99-babycare-pixy-tracking.rules ]]; then
    run install -m 0644 "$ROOT/deploy/99-babycare-pixy-tracking.rules" /etc/udev/rules.d/99-babycare-pixy-tracking.rules
  fi
  if [[ $DRY -eq 0 ]]; then udevadm control --reload-rules; udevadm trigger --subsystem-match=sound --subsystem-match=video4linux --subsystem-match=hidraw || true; fi
}

install_pixy_tracking() {
  # Default-on auto-tracking via vendor HID. Isolated oneshot; does not touch go2rtc/gate/audio/portal.
  run install -d "$PREFIX/bin"
  if [[ -f $ROOT/deploy/bin/pixy-tracking-on ]]; then
    run install -m 0755 "$ROOT/deploy/bin/pixy-tracking-on" "$PREFIX/bin/pixy-tracking-on"
  fi
  if [[ -f $ROOT/deploy/babycare-pixy-tracking.service.example ]]; then
    run install -m 0644 "$ROOT/deploy/babycare-pixy-tracking.service.example" /etc/systemd/system/babycare-pixy-tracking.service
    if [[ $DRY -eq 0 ]]; then
      systemctl daemon-reload
      systemctl enable babycare-pixy-tracking.service
      # Do not start here during install — board may already be tracking; boot/udev will fire later.
    fi
  fi
  if [[ -f $ROOT/deploy/babycare-pixy-tracking.timer.example ]]; then
    run install -m 0644 "$ROOT/deploy/babycare-pixy-tracking.timer.example" /etc/systemd/system/babycare-pixy-tracking.timer
    if [[ $DRY -eq 0 ]]; then
      systemctl daemon-reload
      systemctl enable --now babycare-pixy-tracking.timer
    fi
  fi
}

install_units() {
  for u in babycare-go2rtc babycare-audio babycare-gate babycare-feedback; do
    run install -m 0644 "$ROOT/deploy/${u}.service.example" "/etc/systemd/system/${u}.service"
  done
  if [[ $DRY -eq 0 ]]; then systemctl daemon-reload; fi
  # Feedback UI is safe to enable: no device grab.
  run systemctl enable babycare-feedback.service
  run systemctl restart babycare-feedback.service || run systemctl start babycare-feedback.service
  if [[ $ENABLE_CAPTURE -eq 1 ]]; then
    log "启用主采集（go2rtc + audio + gate）。请确认已完成拍手校准并设置 video_latency_s。"
    run systemctl enable babycare-go2rtc.service babycare-audio.service babycare-gate.service
    run systemctl restart babycare-go2rtc.service babycare-audio.service babycare-gate.service
  else
    log "主采集单元已安装但未启用。启用：sudo ./install.sh --enable-capture"
    run systemctl disable babycare-go2rtc.service babycare-audio.service babycare-gate.service 2>/dev/null || true
  fi
}

self_check() {
  log "---- 自检 ----"
  [[ $DRY -eq 1 ]] && { log "DRY: skip live checks"; return 0; }
  "$TP/go2rtc/current/go2rtc" -version
  PYTHONPATH="$APP" "$VENV/bin/python3" -c 'from babycare.audio.cry_rule import DEFAULT_THRESHOLD, DEFAULT_K, DEFAULT_N; assert (DEFAULT_THRESHOLD, DEFAULT_K, DEFAULT_N)==(0.1,2,3)'
  PYTHONPATH="$APP" "$VENV/bin/python3" -c 'from babycare import feedback, feedback_ui, diag_bundle; print("imports ok")'
  systemctl is-active babycare-feedback.service || true
  systemctl is-enabled babycare-go2rtc.service babycare-audio.service babycare-feedback.service 2>&1 || true
  # Do not disturb existing services.
  systemctl is-active cam-service babycare-portal 2>&1 || true
  log "反馈页: http://$(hostname -I | awk '{print $1}'):8099/"
  log "卸载: sudo $ROOT/install.sh --uninstall"
  log "回滚主采集: sudo systemctl disable --now babycare-gate babycare-go2rtc babycare-audio"
}

uninstall() {
  log "卸载 babycare 安装产物（保留 $STATE 与录像盘）"
  run systemctl disable --now babycare-pixy-tracking.timer 2>/dev/null || true
  if [[ $DRY -eq 0 ]]; then rm -f /etc/systemd/system/babycare-pixy-tracking.timer; fi
  for u in babycare-go2rtc babycare-audio babycare-gate babycare-feedback babycare-pixy-tracking babycare-panel; do
    run systemctl disable --now "$u.service" 2>/dev/null || true
    if [[ $DRY -eq 0 ]]; then rm -f "/etc/systemd/system/${u}.service"; fi
  done
  if [[ $DRY -eq 0 ]]; then
    rm -f /etc/udev/rules.d/99-babycare-pixy.rules
    rm -f /etc/udev/rules.d/99-babycare-pixy-tracking.rules
    rm -f /opt/babycare/bin/pixy-tracking-on /opt/babycare/bin/pixy-tracking.md
    udevadm control --reload-rules || true
    systemctl daemon-reload
  fi
  # Keep /etc/babycare (may contain secrets/custom), keep state and recording disk.
  run rm -rf "$APP" "$VENV" "$MODELS" "$TP" "$PREFIX/install-source.txt" \
    "$PREFIX/installed-at.txt" "$PREFIX/installed-git.txt" "$PREFIX/bin"
  # Remove prefix if empty.
  if [[ $DRY -eq 0 ]]; then rmdir "$PREFIX" 2>/dev/null || true; fi
  log "未删除: $ETC, $STATE, cam-service, babycare-portal, 录像盘"
  log "完成"
}

main() {
  parse "$@"
  need_root
  arch_ok
  if [[ $UNINSTALL -eq 1 ]]; then uninstall; exit 0; fi
  log "源码: $ROOT"
  log "目标: $PREFIX (dry-run=$DRY enable-capture=$ENABLE_CAPTURE)"
  install_apt
  install_tree
  install_venv
  install_models
  install_user
  install_config
  install_faceid_panel
  install_udev
  install_pixy_tracking
  install_units
  self_check
  log "安装完成"
}

main "$@"
