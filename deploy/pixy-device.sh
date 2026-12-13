#!/bin/bash
# Print the stable V4L2 path of the EMEET PIXY capture node.
# The kernel number (/dev/videoN) changes when the camera re-enumerates (seen
# 2026-10-22: video0 -> video1 after a USB disconnect); the by-id link does not.
# Usage: deploy/pixy-device.sh            -> path on stdout, exit 1 if absent
#        deploy/pixy-device.sh render IN OUT  -> copy IN to OUT replacing @PIXY_VIDEO@
set -euo pipefail
find_pixy() {
  local c
  for c in /dev/v4l/by-id/usb-EMEET_EMEET_PIXY_*-video-index0; do
    [[ -e $c ]] && { printf '%s\n' "$c"; return 0; }
  done
  return 1
}
if [[ ${1:-} == render ]]; then
  dev="$(find_pixy)" || { echo "pixy-device: no EMEET PIXY under /dev/v4l/by-id" >&2; exit 1; }
  sed "s#@PIXY_VIDEO@#${dev}#g" "$2" > "$3"
  exit 0
fi
find_pixy || { echo "pixy-device: no EMEET PIXY under /dev/v4l/by-id" >&2; exit 1; }
