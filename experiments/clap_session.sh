#!/bin/bash
# Clap A/V calibration session on the X5 (dev tree, transient units only).
# Records one clip through go2rtc + audio service + spooler, then runs
# babycare.capture.clap --window 3.  Main-capture units are never touched.
#   sudo experiments/clap_session.sh [OUT_DIR]      (run detached, e.g. systemd-run)
# Env: CLAP_WINDOW_S (150) clap window, W1 (/opt/babycare/dev/w1), PY (dev venv).
set -uo pipefail
WIN=${CLAP_WINDOW_S:-150}
W1=${W1:-/opt/babycare/dev/w1}
PY=${PY:-/opt/babycare/dev/w1-env/bin/python3}
G2R=${G2R:-/opt/babycare/third_party/go2rtc/v1.9.14/go2rtc}
OUT=${1:-/opt/babycare/dev/clap-$(date +%Y%m%d-%H%M%S)}
RUN=/run/babycare-dev; SHM=/dev/shm/babycare-dev
mkdir -p "$OUT" "$RUN" "$SHM"
cd "$W1"

cat <<TXT | tee "$OUT/INSTRUCTIONS.txt"
=== 拍手校准 ${WIN} 秒 ===
- 录制开始后约 5 秒起拍，窗口 ${WIN} 秒（开始时间见 start.epoch）
- 单次响亮拍手 8-10 下，每下间隔 >= 6 秒（心里数 6 下再拍）
- 不说话、不打字、周围安静
- 双手在胸前高度，完整在画面内；拍完双手静止放下
TXT

DEV="$(deploy/pixy-device.sh)" || { echo "ABORT: PIXY not found" | tee "$OUT/ERROR"; exit 1; }
if fuser "$(readlink -f "$DEV")" >/dev/null 2>&1; then
  echo "ABORT: $DEV busy" | tee "$OUT/ERROR"; exit 1
fi
echo "device $DEV -> $(readlink -f "$DEV")" | tee "$OUT/device.txt"
deploy/pixy-device.sh render deploy/go2rtc/go2rtc.yaml "$RUN/go2rtc.yaml"

cleanup() {
  systemctl stop babycare-dev-audio babycare-dev-go2rtc 2>/dev/null
  systemctl reset-failed babycare-dev-audio babycare-dev-go2rtc 2>/dev/null
  rm -rf "$SHM" "$RUN/go2rtc.yaml"
}
trap cleanup EXIT

systemd-run --unit=babycare-dev-audio -p Restart=always -p WorkingDirectory="$W1" "$PY" -m babycare.audio.server \
  --socket "$RUN/audio.sock" --status "$RUN/audio-status.json" --status-interval 2 --spool-dir "$SHM/audio" >/dev/null 2>&1
systemd-run --unit=babycare-dev-go2rtc -p Restart=always -p WorkingDirectory="$W1" "$G2R" -config "$RUN/go2rtc.yaml" >/dev/null 2>&1
sleep 2
date +%s > "$OUT/start.epoch"
"$PY" -m babycare.capture.spooler --video-dir "$SHM/video" --audio-dir "$SHM/audio" --out-dir "$OUT" \
  --seconds $((WIN + 40)) --schedule "5:$((WIN + 5))" > "$OUT/spooler.out" 2>&1
cp "$RUN/audio-status.json" "$OUT/" 2>/dev/null
cleanup; trap - EXIT
date +%s > "$OUT/end.epoch"
journalctl -k --since "@$(cat "$OUT/start.epoch")" --no-pager 2>/dev/null | grep -i -e disconnect -e "usb 1-1" > "$OUT/usb-events.txt" || true
echo recorded > "$OUT/RECORDED"
nice "$PY" -m babycare.capture.clap "$OUT/ev01-p01.mp4" --window 3 > "$OUT/clap.json" 2> "$OUT/clap.err"
echo done > "$OUT/DONE"
