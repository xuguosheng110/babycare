#!/bin/bash
# One-shot soak metrics for babycare-company W1 main capture.
# Usage: ssh babycare-company /opt/babycare/dev/soak_status.sh
#        /opt/babycare/dev/soak_status.sh --json
set -euo pipefail
JSON=0
[[ ${1:-} == --json ]] && JSON=1
OUT=${GATE_OUT:-/mnt/babycare-data/babycare/gate-clips}
AUDIO_STATUS=${AUDIO_STATUS:-/run/babycare/audio-status.json}
PIXY_BY_ID=$(ls /dev/v4l/by-id/usb-EMEET_EMEET_PIXY_*-video-index0 2>/dev/null | head -1 || true)

python3 - "$JSON" "$OUT" "$AUDIO_STATUS" "$PIXY_BY_ID" <<'PY'
import json, os, sqlite3, subprocess, sys, time
from datetime import datetime, timezone, timedelta

want_json = sys.argv[1] == "1"
out_dir, audio_status, pixy = sys.argv[2], sys.argv[3], sys.argv[4]
CST = timezone(timedelta(hours=8))
now = datetime.now(CST)

def sh(*args):
    try:
        return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL).strip()
    except subprocess.CalledProcessError:
        return ""

def unit(name):
    return {
        "active": sh("systemctl", "is-active", name) or "unknown",
        "enabled": sh("systemctl", "is-enabled", name) or "unknown",
        "active_enter": sh("systemctl", "show", "-p", "ActiveEnterTimestamp", "--value", name),
        "n_restarts": int(sh("systemctl", "show", "-p", "NRestarts", "--value", name) or "0"),
    }

units = {u: unit(u) for u in (
    "babycare-go2rtc", "babycare-audio", "babycare-gate", "babycare-feedback",
    "cam-service", "babycare-portal")}

audio = None
if os.path.exists(audio_status):
    with open(audio_status) as f:
        audio = json.load(f)

clips = snaps = 0
du_out = du_clips = du_snaps = 0
if os.path.isdir(out_dir):
    clips = len([n for n in os.listdir(os.path.join(out_dir, "clips")) if n.endswith(".mp4")]) if os.path.isdir(os.path.join(out_dir, "clips")) else 0
    snaps = len([n for n in os.listdir(os.path.join(out_dir, "snapshots")) if n.endswith(".jpg")]) if os.path.isdir(os.path.join(out_dir, "snapshots")) else 0
    def du(p):
        try:
            return int(subprocess.check_output(["du", "-sb", p], text=True).split()[0])
        except Exception:
            return 0
    du_out, du_clips, du_snaps = du(out_dir), du(os.path.join(out_dir, "clips")), du(os.path.join(out_dir, "snapshots"))

intervals = []
open_states = []
snap_db = []
dbp = os.path.join(out_dir, "babycare.sqlite")
if os.path.exists(dbp):
    db = sqlite3.connect(dbp)
    intervals = [{"state": s, "count": c, "duration_s": d}
                 for s, c, d in db.execute(
                     "select state, count(*), round(sum(coalesce(duration_s,0)),1) from intervals group by state")]
    open_states = [{"state": s, "count": c}
                   for s, c in db.execute(
                       "select state, count(*) from intervals where end_ts is null group by state")]
    snap_db = [{"state": s, "count": c}
               for s, c in db.execute("select state, count(*) from snapshots group by state")]

df = sh("df", "-B1", "/mnt/babycare-data").splitlines()[-1].split()
disk = {"device": df[0], "size_b": int(df[1]), "used_b": int(df[2]), "avail_b": int(df[3]), "use_pct": df[4]} if len(df) >= 5 else {}

pixy_real = os.path.realpath(pixy) if pixy else None
segs = 0
vdir = "/dev/shm/babycare/video"
if os.path.isdir(vdir):
    segs = len([n for n in os.listdir(vdir) if n.endswith(".ts")])

report = {
    "ts_beijing": now.strftime("%Y-%m-%d %H:%M:%S CST"),
    "ts_epoch": time.time(),
    "units": units,
    "audio": {
        "gap_count": (audio or {}).get("continuity", {}).get("gap_count"),
        "total_gap_ms": (audio or {}).get("continuity", {}).get("total_gap_ms"),
        "duration_s": (audio or {}).get("continuity", {}).get("duration_s"),
        "usable_window_ratio": (audio or {}).get("continuity", {}).get("usable_window_ratio"),
        "xruns": (audio or {}).get("xruns"),
        "max_jitter_ms": (audio or {}).get("max_jitter_ms"),
        "error": (audio or {}).get("error"),
        "started": (audio or {}).get("started"),
    } if audio else None,
    "camera": {"by_id": pixy or None, "realpath": pixy_real, "present": bool(pixy and os.path.exists(pixy))},
    "gate_out": out_dir,
    "clips_mp4": clips,
    "snapshots_jpg": snaps,
    "du_gate_out_b": du_out,
    "du_clips_b": du_clips,
    "du_snapshots_b": du_snaps,
    "intervals": intervals,
    "open_intervals": open_states,
    "snapshots_db": snap_db,
    "shm_video_segments": segs,
    "disk": disk,
    "video_latency_s": None,
}
try:
    with open("/etc/babycare/av.json") as f:
        report["video_latency_s"] = json.load(f).get("video_latency_s")
except Exception:
    pass

if want_json:
    print(json.dumps(report, indent=2, ensure_ascii=False))
else:
    print("soak_status", report["ts_beijing"])
    print("units:", ", ".join("%s=%s(r%s)" % (k, v["active"], v["n_restarts"]) for k, v in units.items()))
    if report["audio"]:
        a = report["audio"]
        print("audio: duration_s=%.1f gaps=%s xruns=%s usable=%s jitter_ms=%s err=%s" % (
            a["duration_s"] or 0, a["gap_count"], a["xruns"], a["usable_window_ratio"],
            a["max_jitter_ms"], a["error"]))
    print("camera: present=%s %s -> %s" % (report["camera"]["present"], pixy, pixy_real))
    print("gate_out: clips=%d snaps=%d du=%dB intervals=%s open=%s" % (
        clips, snaps, du_out, intervals, open_states))
    print("disk_used_b=%s shm_ts=%d latency_s=%s" % (disk.get("used_b"), segs, report["video_latency_s"]))
PY
