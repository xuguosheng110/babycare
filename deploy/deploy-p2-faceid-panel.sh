#!/usr/bin/env bash
# Targeted P2 deploy (face plugin + babycare-panel 8090) on a running board.
# Does NOT restart go2rtc/audio/gate/feedback/portal/cam-service. The face
# plugin stays OFF (faceid.json enabled=false) until a separate, approved
# `systemctl restart babycare-gate` after setting enabled=true.
#   sudo deploy/deploy-p2-faceid-panel.sh [--dry-run]   (run from repo root on the board)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DRY=0; [[ ${1:-} == --dry-run ]] && DRY=1
run() { echo "+ $*"; [[ $DRY -eq 1 ]] || "$@"; }
TS=$(date +%Y%m%d-%H%M%S); BK=/opt/babycare/backup-p2-$TS
APP=/opt/babycare/app; M=/opt/babycare/models/faceid
run mkdir -p "$BK"
run cp -a "$APP" "$BK/app"
[[ -f /etc/babycare/faceid.json ]] && run cp -a /etc/babycare/faceid.json "$BK/"
run rsync -a --delete --exclude __pycache__ --exclude .git --exclude experiments --exclude '*.so' \
  "$ROOT/babycare" "$ROOT/deploy" "$ROOT/configs" "$ROOT/models" "$ROOT/docs" "$APP/"
run mkdir -p "$M" /opt/babycare/lib
fetch() {  # url dest sha
  if [[ -f $2 ]] && [[ $(sha256sum "$2" | awk '{print $1}') == "$3" ]]; then echo "ok $2"; return; fi
  run curl -fsSL -m 120 -o "$2.part" "$1"
  [[ $DRY -eq 1 ]] || { [[ $(sha256sum "$2.part" | awk '{print $1}') == "$3" ]] || { echo "sha256 mismatch $1" >&2; exit 1; }; mv "$2.part" "$2"; }
}
eval "$(python3 - "$ROOT/models/manifest.json" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
for k in ('faceid', 'yunet'):
    print('fetch %s /opt/babycare/models/%s %s' % (m[k]['url'], m[k]['path'], m[k]['sha256']))
PY
)"
run g++ -O2 -shared -fPIC "$ROOT/babycare/plugins/faceid/native/faceid_roi.cc" -o /opt/babycare/lib/libfaceid_roi.so -ldnn
run chown -R root:babycare "$APP" /opt/babycare/models /opt/babycare/lib
run chmod -R u=rwX,g=rX,o=rX "$APP" /opt/babycare/models /opt/babycare/lib
run install -d -m 0700 -o babycare -g babycare /var/lib/babycare/faceid
run install -d -m 0700 /var/lib/babycare/panel /var/lib/babycare/panel/backups
[[ -f /etc/babycare/faceid.json ]] || run install -m 0644 "$ROOT/configs/faceid.example.json" /etc/babycare/faceid.json
if [[ ! -f /etc/babycare/panel.secret ]]; then
  run env PYTHONPATH="$APP" /opt/babycare/venv/bin/python3 -c 'import sys; from babycare.panel.server import ensure_secret; ensure_secret(sys.argv[1])' /etc/babycare/panel.secret
fi
run install -m 0644 "$ROOT/deploy/babycare-panel.service.example" /etc/systemd/system/babycare-panel.service
run systemctl daemon-reload
run systemctl enable --now babycare-panel.service
echo "backup: $BK"
echo "rollback: systemctl disable --now babycare-panel; rm /etc/systemd/system/babycare-panel.service; systemctl daemon-reload; rm -rf $APP && cp -a $BK/app $APP"
