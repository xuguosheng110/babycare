#!/usr/bin/env bash
# Cleanly disable and uninstall third_party/rdk-lcd35f services and binaries.
# Usage:
#   sudo bash scripts/uninstall.sh          # stop/disable services only (keeps /opt/rdk-lcd35f)
#   sudo bash scripts/uninstall.sh --purge  # also remove /opt/rdk-lcd35f, symlinks, and unit files
set -euo pipefail

PREFIX="${PREFIX:-/opt/rdk-lcd35f}"
PURGE=0
if [ "${1:-}" = "--purge" ]; then
  PURGE=1
fi

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run as root: sudo bash $0 [--purge]" >&2
  exit 1
fi

systemctl disable --now rdk-touch35f.service 2>/dev/null || true
systemctl disable --now rdk-lcd35f.service 2>/dev/null || true

if [ "$PURGE" = "1" ]; then
  rm -f /usr/local/bin/rdk-screen35f /usr/local/bin/rdk-lcd35f-status
  rm -f /etc/systemd/system/rdk-lcd35f.service /etc/systemd/system/rdk-touch35f.service
  rm -rf "$PREFIX"
  systemctl daemon-reload
  echo "[OK] rdk-lcd35f services and files purged."
else
  echo "[OK] rdk-lcd35f & rdk-touch35f stopped and disabled (backlight off)."
  echo "     Pass --purge to also remove files under $PREFIX."
fi
