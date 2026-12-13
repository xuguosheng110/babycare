# EMEET PIXY auto-tracking (babycare)

## Official gesture (vendor)

Source: https://emeet.com/pages/pixy-wireless-faq (FAQ #9) and
https://emeet.com/blogs/content/master-professional-livestreaming-with-emeet-pixy-complete-ptz-camera-setup-guide-amp-tips

- **On**: open palm beside face/body in frame, hold ~2 s. Indicator flashes blue twice, then solid blue = tracking.
- **Off**: same gesture again; flashes blue twice, leaves solid blue (returns to standard / solid green per guide).
- Also controllable in EMEET STUDIO (Tracking Mode). Gesture can be disabled under Camera Settings > Accessibility > Gesture Control.

## Linux HID (unofficial)

USB `328f:00c0`. Reports are **32 bytes**, report id `0x09`.

SET tracking: `09 01 01 00 00 01 00 01 01` then commit/query `09 01 01 01`.
Reply mode byte (offset 8): `00` standard, `01` tracking, `02` privacy.

Sources:
- https://gist.github.com/branzo/de238cfe001fa4a834ca21ac43dca580
- https://raw.githubusercontent.com/nille/omarchy-emeet-pixy/main/docs/PROTOCOL.md

## Default-on on this board

- Script: `/opt/babycare/bin/pixy-tracking-on` (query first; set only if not already `01`)
- Unit: `babycare-pixy-tracking.service` (oneshot, WantedBy=multi-user.target)
- Udev: `/etc/udev/rules.d/99-babycare-pixy-tracking.rules` → SYSTEMD_WANTS on hidraw add

## Rollback

```bash
systemctl disable --now babycare-pixy-tracking.service
rm -f /etc/systemd/system/babycare-pixy-tracking.service
rm -f /etc/udev/rules.d/99-babycare-pixy-tracking.rules
rm -f /opt/babycare/bin/pixy-tracking-on
udevadm control --reload-rules
systemctl daemon-reload
# optional: turn tracking off via HID (mode 00) — not done automatically
```
