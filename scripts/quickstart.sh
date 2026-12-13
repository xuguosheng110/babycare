#!/usr/bin/env bash
# Babycare One-Command Quickstart Installer for RDK X5 (Ubuntu 22.04 aarch64)
#
# Examples:
#   sudo bash scripts/quickstart.sh --enable-all --with-wifi-ap
#   sudo bash scripts/quickstart.sh --enable-all --with-wifi-ap --with-lcd35f
#   sudo bash scripts/quickstart.sh --wifi-only
#   bash scripts/quickstart.sh --dry-run
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PREFIX="${BABYCARE_PREFIX:-/opt/babycare}"
ETC="${BABYCARE_ETC:-/etc/babycare}"
DRY=0
ENABLE_ALL=0
WITH_WIFI_AP=0
WITH_LCD35F=0
WIFI_ONLY=0

usage() {
  cat <<'EOF'
Babycare Quickstart Installer

Usage:
  sudo bash scripts/quickstart.sh [options]

Options:
  --enable-all     安装核心依赖、模型与全部守护服务（8088 主站 / 8090 面板 / 事件无损+定时抓拍 / 视觉音频）
  --with-wifi-ap   安装无网自动热点配网守护（babycare-wifi-ap）与网页/触控屏配网权限
  --with-lcd35f    安装可选微雪 3.5寸 SPI 触控屏第三方驱动库与床头看板
  --wifi-only      仅安装/更新无网自动热点配网组件（不重装核心依赖）
  --dry-run        仅打印执行步骤，不改动系统
  -h, --help       显示本帮助信息
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --enable-all)   ENABLE_ALL=1 ;;
    --with-wifi-ap) WITH_WIFI_AP=1 ;;
    --with-lcd35f)  WITH_LCD35F=1 ;;
    --wifi-only)    WIFI_ONLY=1; WITH_WIFI_AP=1 ;;
    --dry-run)      DRY=1 ;;
    -h|--help)      usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 2 ;;
  esac
  shift
done

run() {
  if [[ $DRY -eq 1 ]]; then
    printf '[quickstart][DRY] %s\n' "$*"
    return 0
  fi
  printf '[quickstart] + %s\n' "$*"
  "$@"
}

if [[ $DRY -eq 0 && ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "请使用 root 权限运行：sudo bash $0 --enable-all --with-wifi-ap" >&2
  exit 1
fi

install_cli_wrappers() {
  if [[ $DRY -eq 1 ]]; then
    echo "[quickstart][DRY] install /usr/local/bin/babycare-doctor & babycare-wifi"
    return 0
  fi
  cat > /usr/local/bin/babycare-doctor <<EOF
#!/usr/bin/env bash
export PYTHONPATH="$PREFIX/app"
exec "$PREFIX/venv/bin/python3" -m babycare doctor "\$@"
EOF
  cat > /usr/local/bin/babycare-wifi <<EOF
#!/usr/bin/env bash
export PYTHONPATH="$PREFIX/app"
exec "$PREFIX/venv/bin/python3" -m babycare wifi "\$@"
EOF
  chmod 0755 /usr/local/bin/babycare-doctor /usr/local/bin/babycare-wifi
}

install_wifi_ap_stack() {
  echo "[quickstart] 配置离线自动热点配网守护与本地安全 RPC 套接字（/run/babycare/wifi.sock）..."
  run mkdir -p "$ETC"
  if [[ ! -f "$ETC/wifi-ap.json" && $DRY -eq 0 ]]; then
    cat > "$ETC/wifi-ap.json" <<'EOF'
{
  "enabled": true,
  "iface": "wlan0",
  "ap_conn_name": "babycare-ap",
  "ap_password": "babycare88",
  "ap_ip": "10.42.0.1",
  "offline_trigger_s": 90,
  "portal_port": 8088
}
EOF
    chmod 0644 "$ETC/wifi-ap.json"
  fi
  run install -m 0644 "$ROOT/deploy/babycare-wifi-ap.service.example" /etc/systemd/system/babycare-wifi-ap.service
  run systemctl daemon-reload
  run systemctl enable --now babycare-wifi-ap.service
}

if [[ $WIFI_ONLY -eq 0 ]]; then
  INSTALL_ARGS=()
  [[ $DRY -eq 1 ]] && INSTALL_ARGS+=(--dry-run)
  [[ $ENABLE_ALL -eq 1 ]] && INSTALL_ARGS+=(--enable-capture --enable-panel)
  run bash "$ROOT/install.sh" "${INSTALL_ARGS[@]}"

  # Ensure starter go2rtc template exists if user hasn't configured one yet
  if [[ $DRY -eq 0 && ! -f "$ETC/go2rtc.yaml" ]]; then
    install -m 0600 "$ROOT/deploy/go2rtc/go2rtc-ipc.yaml.example" "$ETC/go2rtc.yaml"
    echo "[quickstart] 已生成初始模板 $ETC/go2rtc.yaml，请将 @IPC_USER@/@IPC_PASS@/@IPC_HOST@ 替换为你的摄像头参数。"
  fi
fi

install_cli_wrappers

if [[ $WITH_WIFI_AP -eq 1 ]]; then
  install_wifi_ap_stack
fi

if [[ $WITH_LCD35F -eq 1 ]]; then
  echo "[quickstart] 安装微雪 3.5寸 SPI 触控屏第三方驱动库与床头看板..."
  if [[ $DRY -eq 1 ]]; then
    echo "[quickstart][DRY] bash $ROOT/accessories/spi_lcd35f/install.sh"
  else
    ENABLE_KIOSK=1 bash "$ROOT/accessories/spi_lcd35f/install.sh"
  fi
fi

echo ""
echo "============================================================"
echo "  Babycare 安装完成！接下来建议执行："
echo "    1. 查看系统体检报告 : babycare-doctor"
echo "    2. 配置摄像头 RTSP  : sudo nano $ETC/go2rtc.yaml"
echo "    3. 局域网打开主站   : http://<板卡IP>:8088/"
echo "    4. 查看离线配网指引 : babycare-wifi guide"
echo "------------------------------------------------------------"
echo "  【无网 / 换新环境（月子中心/新家）自动配网速记】"
echo "    • 自动机制 : 无网线且无可用 Wi-Fi 持续 90 秒自动开启热点（已联网时静默待命）"
echo "    • 热点名称 : Babycare-Setup-<板卡wlan0 MAC后4位>（默认密码: babycare88）"
echo "    • 配网网址 : 手机连上热点后打开 http://10.42.0.1:8088/wifi"
echo "    • 改热点密 : sudo nano $ETC/wifi-ap.json && sudo systemctl restart babycare-wifi-ap"
echo "============================================================"
if [[ $DRY -eq 0 && -x /usr/local/bin/babycare-doctor ]]; then
  /usr/local/bin/babycare-doctor || true
fi
