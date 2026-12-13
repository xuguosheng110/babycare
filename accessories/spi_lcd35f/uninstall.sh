#!/usr/bin/env bash
# Disable Babycare Kiosk accessory (and optionally stop the underlying rdk-lcd35f driver).
# Usage:
#   sudo bash accessories/spi_lcd35f/uninstall.sh                # stop kiosk only
#   sudo bash accessories/spi_lcd35f/uninstall.sh --with-driver  # also stop SPI LCD + touch driver
set -euo pipefail

ACC_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$ACC_DIR/../.." && pwd)"
DRIVER_LIB="$REPO_ROOT/third_party/rdk-lcd35f"
WITH_DRIVER=0
if [ "${1:-}" = "--with-driver" ]; then
  WITH_DRIVER=1
fi

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run as root: sudo bash $0 [--with-driver]" >&2
  exit 1
fi

systemctl disable --now babycare-kiosk.service 2>/dev/null || true
rm -f /etc/systemd/system/babycare-kiosk.service
rm -f /opt/rdk-lcd35f/kiosk_app.py
rm -f /home/sunrise/Desktop/Babycare触控看板.desktop
systemctl daemon-reload

if [ "$WITH_DRIVER" = "1" ] && [ -f "$DRIVER_LIB/scripts/uninstall.sh" ]; then
  bash "$DRIVER_LIB/scripts/uninstall.sh"
fi

echo "[OK] Babycare SPI Kiosk accessory uninstalled."
