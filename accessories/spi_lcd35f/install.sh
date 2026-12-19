#!/usr/bin/env bash
# Babycare optional accessory installer:
#   1) Installs reusable third-party driver library (third_party/rdk-lcd35f)
#   2) Installs Babycare 480x320 GTK3+WebKit2 touch kiosk & desktop shortcut
#
# Usage:
#   sudo bash accessories/spi_lcd35f/install.sh
#   sudo ENABLE_KIOSK=1 APPLY_XFCE_TUNE=1 bash accessories/spi_lcd35f/install.sh
set -euo pipefail

ACC_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$ACC_DIR/../.." && pwd)"
DRIVER_LIB="$REPO_ROOT/third_party/rdk-lcd35f"
PREFIX="${PREFIX:-/opt/rdk-lcd35f}"
ENABLE_KIOSK="${ENABLE_KIOSK:-0}"
APPLY_XFCE_TUNE="${APPLY_XFCE_TUNE:-0}"

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run as root: sudo bash $0" >&2
  exit 1
fi

if [ ! -f "$DRIVER_LIB/scripts/install.sh" ]; then
  echo "Missing third-party driver library at $DRIVER_LIB" >&2
  exit 1
fi

# Step 1: Install vendored third-party SPI LCD + GT911 driver library
PREFIX="$PREFIX" APPLY_XFCE_TUNE="$APPLY_XFCE_TUNE" bash "$DRIVER_LIB/scripts/install.sh"

# Step 2: Install Babycare Kiosk client & cold-boot DRM/X11 resilience drop-ins
install -m 0755 "$ACC_DIR/kiosk_app.py" "$PREFIX/kiosk_app.py"
install -m 0644 "$ACC_DIR/kiosk_native.py" "$PREFIX/kiosk_native.py"
install -m 0644 "$ACC_DIR/babycare-kiosk.service.example" /etc/systemd/system/babycare-kiosk.service

# Prevent RDK X5 cold-boot race where Xorg aborts before vs-drm registers /dev/dri/card0,
# which otherwise forces LightDM to abandon autologin and leave the SPI screen dark.
mkdir -p /etc/systemd/system/lightdm.service.d /etc/systemd/system/rdk-lcd35f.service.d /etc/systemd/system/babycare-kiosk.service.d
cat >/etc/systemd/system/lightdm.service.d/10-wait-drm.conf <<'EOF'
[Unit]
After=systemd-udev-settle.service

[Service]
ExecStartPre=/bin/sh -c 'for i in $(seq 1 40); do [ -e /dev/dri/card0 ] && sleep 1 && exit 0; sleep 0.5; done; exit 0'
EOF
cat >/etc/systemd/system/rdk-lcd35f.service.d/10-wait-x11.conf <<'EOF'
[Service]
Environment=XAUTHORITY=/home/sunrise/.Xauthority
ExecStartPre=
ExecStartPre=/bin/sh -c 'for i in $(seq 1 40); do DISPLAY=:0 XAUTHORITY=/home/sunrise/.Xauthority xset q >/dev/null 2>&1 && break; sleep 0.5; done; DISPLAY=:0 XAUTHORITY=/home/sunrise/.Xauthority xset s off -dpms s noblank >/dev/null 2>&1 || true; DISPLAY=:0 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$(id -u)/bus xfconf-query -c xfwm4 -p /general/use_compositing -s false >/dev/null 2>&1 || true'
ExecStartPre=-/opt/rdk-lcd35f/rdk-screen35f auto
EOF
cat >/etc/systemd/system/babycare-kiosk.service.d/10-wait-x11.conf <<'EOF'
[Service]
Environment=XAUTHORITY=/home/sunrise/.Xauthority
ExecStartPre=/bin/sh -c 'for i in $(seq 1 60); do DISPLAY=:0 XAUTHORITY=/home/sunrise/.Xauthority xset q >/dev/null 2>&1 && exit 0; sleep 0.5; done; exit 0'
EOF
systemctl daemon-reload

# Step 3: Create 1-tap trusted XFCE desktop shortcut for sunrise user
if [ -d /home/sunrise/Desktop ]; then
  install -m 0755 -o sunrise -g sunrise \
    "$ACC_DIR/babycare-kiosk.desktop.example" \
    /home/sunrise/Desktop/Babycare触控看板.desktop
  sudo -u sunrise DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u sunrise)/bus" \
    gio set /home/sunrise/Desktop/Babycare触控看板.desktop metadata::trusted true 2>/dev/null || true
fi

if [ "$ENABLE_KIOSK" = "1" ]; then
  systemctl enable --now babycare-kiosk.service
  echo "[OK] Babycare SPI LCD accessory + Auto-Kiosk enabled."
else
  echo "[OK] Babycare SPI LCD accessory installed (Kiosk optional)."
  echo "     Tap desktop icon 'Babycare 触控看板' or run: sudo systemctl enable --now babycare-kiosk"
fi
