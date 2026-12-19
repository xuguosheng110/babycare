#!/usr/bin/env bash
# Apply or restore XFCE touch-friendly & 480x320 readability preferences for user 'sunrise'.
# Usage:
#   bash scripts/xfce-touch-tune.sh --apply
#   bash scripts/xfce-touch-tune.sh --restore
set -euo pipefail

MODE="${1:---apply}"
TARGET_USER="${TARGET_USER:-sunrise}"

run_xfconf() {
  if [ "$(id -u)" -eq 0 ]; then
    sudo -u "$TARGET_USER" DISPLAY=:0 DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u "$TARGET_USER")/bus" xfconf-query "$@"
  else
    DISPLAY="${DISPLAY:-:0}" xfconf-query "$@"
  fi
}

case "$MODE" in
  --apply)
    # Single-tap open + relaxed double-click & drag thresholds for 3.5" touch
    run_xfconf -c xfce4-desktop -p /desktop-icons/single-click -n -t bool -s true
    run_xfconf -c thunar -p /misc-single-click -n -t bool -s true
    run_xfconf -c thunar -p /misc-single-click-timeout -n -t int -s 0
    run_xfconf -c xsettings -p /Net/DoubleClickTime -n -t int -s 550
    run_xfconf -c xsettings -p /Net/DoubleClickDistance -n -t int -s 16
    run_xfconf -c xsettings -p /Net/DndDragThreshold -n -t int -s 12
    run_xfconf -c xfwm4 -p /general/double_click_time -n -t int -s 550
    run_xfconf -c xfwm4 -p /general/double_click_distance -n -t int -s 16
    # Disable CPU software compositing so XDamage fires immediately on root for rdk-lcd35f
    run_xfconf -c xfwm4 -p /general/use_compositing -n -t bool -s false || true
    # Readable font & compact top bar for 480x320
    run_xfconf -c xsettings -p /Gtk/FontName -n -t string -s 'Sans 12'
    run_xfconf -c xfwm4 -p /general/title_font -n -t string -s 'Sans Bold 10'
    run_xfconf -c xfce4-panel -p /panels/panel-1/size -n -t int -s 32 || true
    run_xfconf -c xfce4-panel -p /panels/panel-2/autohide-behavior -n -t int -s 2 || true
    echo "[OK] Applied 3.5-inch XFCE touch & readability settings for $TARGET_USER."
    ;;
  --restore)
    run_xfconf -c xfce4-desktop -p /desktop-icons/single-click -r || true
    run_xfconf -c thunar -p /misc-single-click -r || true
    run_xfconf -c thunar -p /misc-single-click-timeout -r || true
    run_xfconf -c xsettings -p /Net/DoubleClickTime -s 400 || true
    run_xfconf -c xsettings -p /Net/DoubleClickDistance -s 5 || true
    run_xfconf -c xsettings -p /Net/DndDragThreshold -s 8 || true
    run_xfconf -c xfwm4 -p /general/double_click_time -s 250 || true
    run_xfconf -c xfwm4 -p /general/double_click_distance -s 5 || true
    run_xfconf -c xsettings -p /Gtk/FontName -s 'Sans 10' || true
    run_xfconf -c xfwm4 -p /general/title_font -s 'Sans Bold 9' || true
    run_xfconf -c xfce4-panel -p /panels/panel-1/size -s 26 || true
    run_xfconf -c xfce4-panel -p /panels/panel-1/icon-size -s 16 || true
    run_xfconf -c xfce4-panel -p /panels/panel-2/autohide-behavior -s 1 || true
    echo "[OK] Restored default XFCE desktop settings for $TARGET_USER."
    ;;
  *)
    echo "Usage: $0 [--apply|--restore]" >&2
    exit 2
    ;;
esac
