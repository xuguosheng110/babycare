#!/usr/bin/env bash
# Standalone installer for third_party/rdk-lcd35f (Waveshare 3.5" RPi LCD F + GT911 on RDK X5)
# Usage:
#   sudo bash scripts/install.sh                # build, test, install & enable systemd units
#   sudo APPLY_XFCE_TUNE=1 bash scripts/install.sh  # also apply XFCE touch & 480x320 font tweaks
set -euo pipefail

LIB_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PREFIX="${PREFIX:-/opt/rdk-lcd35f}"
APPLY_XFCE_TUNE="${APPLY_XFCE_TUNE:-0}"
INSTALL_DEPS="${INSTALL_DEPS:-1}"

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run as root: sudo bash $0" >&2
  exit 1
fi

echo "[rdk-lcd35f] Library root: $LIB_DIR (version $(cat "$LIB_DIR/VERSION"))"

# Verify build dependencies (install via apt only if missing and allowed)
missing_pkgs=()
command -v gcc >/dev/null 2>&1 || missing_pkgs+=(gcc)
command -v make >/dev/null 2>&1 || missing_pkgs+=(make)
command -v pkg-config >/dev/null 2>&1 || missing_pkgs+=(pkg-config)
pkg-config --exists libgpiod 2>/dev/null || missing_pkgs+=(libgpiod-dev)
pkg-config --exists pixman-1 2>/dev/null || missing_pkgs+=(libpixman-1-dev)
pkg-config --exists x11 2>/dev/null || missing_pkgs+=(libx11-dev)
[ -e /usr/lib/aarch64-linux-gnu/libXdamage.so.1 ] || [ -e /usr/lib/x86_64-linux-gnu/libXdamage.so.1 ] || missing_pkgs+=(libxdamage-dev)
[ -e /usr/lib/aarch64-linux-gnu/libXfixes.so.3 ] || [ -e /usr/lib/x86_64-linux-gnu/libXfixes.so.3 ] || missing_pkgs+=(libxfixes-dev)
[ -e /usr/lib/aarch64-linux-gnu/libXtst.so.6 ] || [ -e /usr/lib/x86_64-linux-gnu/libXtst.so.6 ] || missing_pkgs+=(libxtst-dev)

if [ "${#missing_pkgs[@]}" -gt 0 ]; then
  if [ "$INSTALL_DEPS" = "1" ] && command -v apt-get >/dev/null 2>&1; then
    echo "[rdk-lcd35f] Installing missing build deps: ${missing_pkgs[*]}"
    apt-get update -qq
    apt-get install -y "${missing_pkgs[@]}"
  else
    echo "[rdk-lcd35f] Missing build deps: ${missing_pkgs[*]}" >&2
    exit 1
  fi
fi

# Build and verify C unit tests in a clean temp build directory so repo stays clean
BUILD_TMP="$(mktemp -d /tmp/rdk-lcd35f-build.XXXXXX)"
trap 'rm -rf "$BUILD_TMP"' EXIT

make -C "$LIB_DIR" BUILD_DIR="$BUILD_TMP" all check
make -C "$LIB_DIR" BUILD_DIR="$BUILD_TMP" PREFIX="$PREFIX" install

# Also keep source archive in PREFIX/src for on-board reference/rebuild
install -d "$PREFIX/src" "$PREFIX/tests" /etc/tmpfiles.d
install -m 0644 "$LIB_DIR/src/rdk-lcd35f.c" "$LIB_DIR/src/rdk-touch35f.c" "$PREFIX/src/"
install -m 0644 "$LIB_DIR/tests/test-touch.c" "$PREFIX/tests/"
install -m 0644 "$LIB_DIR/Makefile" "$PREFIX/Makefile"
if [ -f "$LIB_DIR/config/rdk-lcd35f-debug.conf" ]; then
  install -m 0644 "$LIB_DIR/config/rdk-lcd35f-debug.conf" /etc/tmpfiles.d/rdk-lcd35f-debug.conf
  systemd-tmpfiles --create /etc/tmpfiles.d/rdk-lcd35f-debug.conf 2>/dev/null || true
fi
if [ ! -f /etc/default/rdk-lcd35f ] && [ -f "$LIB_DIR/config/rdk-lcd35f.env.example" ]; then
  install -m 0644 "$LIB_DIR/config/rdk-lcd35f.env.example" /etc/default/rdk-lcd35f
fi

systemctl daemon-reload
systemctl enable --now rdk-lcd35f.service
systemctl enable --now rdk-touch35f.service

if [ "$APPLY_XFCE_TUNE" = "1" ]; then
  bash "$LIB_DIR/scripts/xfce-touch-tune.sh" --apply || true
fi

echo "[OK] rdk-lcd35f v$(cat "$LIB_DIR/VERSION") installed to $PREFIX"
echo "     Run 'rdk-lcd35f-status' to verify hardware & service health."
