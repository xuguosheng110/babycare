#!/usr/bin/env bash
# Hardware & service diagnostics for Waveshare 3.5" RPi LCD (F) + GT911 on RDK X5
set -u

echo "=== rdk-lcd35f Hardware & Service Status ==="
if [ -f /opt/rdk-lcd35f/VERSION ]; then
  echo "Installed version : $(cat /opt/rdk-lcd35f/VERSION)"
fi

echo -n "SPI device        : "
if [ -e /dev/spidev1.1 ]; then echo "OK (/dev/spidev1.1)"; else echo "MISSING (/dev/spidev1.1)"; fi

echo -n "I2C5 bus (GT911)  : "
if [ -e /dev/i2c-5 ]; then
  if command -v i2cdetect >/dev/null 2>&1; then
    hit=$(timeout 2 i2cdetect -y 5 0x5d 0x5d 2>/dev/null | grep -Eo '(^| )(5d|UU)( |$)' | tr '\n' ' ' || true)
    echo "OK (/dev/i2c-5, 0x5d=${hit:-not-probed/busy})"
  else
    echo "OK (/dev/i2c-5)"
  fi
else
  echo "MISSING (/dev/i2c-5)"
fi

echo -n "uinput module     : "
if [ -e /dev/uinput ]; then echo "OK (/dev/uinput)"; else echo "NOT LOADED"; fi

echo -n "X11 :0 geometry   : "
DISPLAY=:0 xrandr --current 2>/dev/null | grep -m1 'current ' || echo "unavailable"

echo "--- Systemd Units ---"
for u in rdk-lcd35f.service rdk-touch35f.service babycare-kiosk.service; do
  if systemctl list-unit-files "$u" >/dev/null 2>&1; then
    printf "  %-26s active=%-10s enabled=%s\n" \
      "$u" \
      "$(systemctl is-active "$u" 2>/dev/null || true)" \
      "$(systemctl is-enabled "$u" 2>/dev/null || true)"
  fi
done

echo "--- Overrides (/etc/default/rdk-lcd35f) ---"
if [ -f /etc/default/rdk-lcd35f ]; then
  grep -vE '^\s*#|^\s*$' /etc/default/rdk-lcd35f || echo "  (empty)"
else
  echo "  (using built-in defaults: 480x320, MADCTL=0x28, SPI=12MHz)"
fi

echo "--- Recent Logs ---"
journalctl -u rdk-lcd35f -u rdk-touch35f -n 8 --no-pager 2>/dev/null || true
