#!/usr/bin/env bash
# Freeze a rollback-ready production snapshot of Babycare 2.0 on the board.
# Usage: sudo /opt/babycare/app/deploy/freeze-release.sh v2.0.0
set -euo pipefail

TAG="${1:-v2.0.0}"
TS="$(date +%Y%m%d-%H%M%S)"
DEST="/opt/babycare/releases/${TAG}-${TS}"

mkdir -p "${DEST}"
chmod 0700 "${DEST}"
cp -a /opt/babycare/app "${DEST}/app"
cp -a /etc/babycare "${DEST}/etc"
mkdir -p "${DEST}/systemd"
cp -a /etc/systemd/system/babycare-*.service /etc/systemd/system/babycare-*.timer "${DEST}/systemd/" 2>/dev/null || true

cat >"${DEST}/rollback.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
systemctl stop babycare-gate babycare-portal babycare-alerts babycare-panel babycare-audio babycare-go2rtc || true
rm -rf /opt/babycare/app
cp -a "${DEST}/app" /opt/babycare/app
cp -a "${DEST}/etc/." /etc/babycare/
cp -a "${DEST}/systemd/." /etc/systemd/system/
systemctl daemon-reload
systemctl start babycare-go2rtc babycare-audio babycare-gate babycare-portal babycare-panel babycare-alerts
echo "Rolled back to ${TAG}-${TS}"
EOF
chmod 0700 "${DEST}/rollback.sh"
echo "Frozen release snapshot: ${DEST}"
echo "Rollback command: sudo ${DEST}/rollback.sh"
