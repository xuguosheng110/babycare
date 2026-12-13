"""Dual-path Babycare real-time alert engine (LAN 8088 SSE + Feishu outbound bot).

Monitors:
  1. Confirmed infant cry events (``/run/babycare/cry-status.json``)
  2. Audio / gate service heartbeat stalls (> stall_s)
  3. IPC camera frame-grab failures (go2rtc loopback health)
  4. Recording disk unmount or low space (< min_free_gib)

Every triggered alert is persisted into unified ``babycare.sqlite`` (``alerts``
and ``event_log``), which immediately drives 8088 LAN SSE popups/chimes even
with internet unplugged, and asynchronously pushes a card to Feishu Webhook
when configured.
"""
import argparse
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import time
import urllib.request

from ..analytics import StructuredEventLogger
from ..gate import intervals
from ..sysmon import read_lan_ip
from .feishu_bot import FeishuWebhookBot

log = logging.getLogger('babycare.alerts')

DEFAULTS = {
    'enabled': True,
    'feishu_webhook': '',
    'feishu_secret': '',
    'lan_portal_url': '',
    'poll_s': 2.0,
    'cry_cooldown_s': 60.0,
    'fault_cooldown_s': 300.0,
    'heartbeat_stall_s': 45.0,
    'min_free_gib': 50.0,
    'camera_fail_threshold': 5,
    'go2rtc_frame_url': 'http://127.0.0.1:1984/api/frame.jpeg?src=ipc_sub',
}


def load_alerts_config(path='/etc/babycare/alerts.json'):
    cfg = dict(DEFAULTS)
    if path and os.path.isfile(path):
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg.update({k: data[k] for k in cfg if k in data})
        except (OSError, json.JSONDecodeError, TypeError):
            pass
    if not cfg.get('lan_portal_url'):
        ip = read_lan_ip()
        cfg['lan_portal_url'] = f'http://{ip}:8088' if ip and ip != '127.0.0.1' else 'http://192.168.1.100:8088'
    return cfg


def _read_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError, TypeError):
        return None


class AlertEngine:
    def __init__(self, data_root, run_dir='/run/babycare', cfg=None, bot=None, frame_probe=None):
        self.data_root = Path(data_root)
        self.db_path = self.data_root / 'babycare.sqlite'
        self.logs_dir = self.data_root / 'logs'
        self.run_dir = Path(run_dir)
        self.cfg = dict(DEFAULTS, **(cfg or {}))
        self.bot = bot or FeishuWebhookBot(
            self.cfg.get('feishu_webhook', ''), self.cfg.get('feishu_secret', ''))
        self._frame_probe = frame_probe or self._default_probe
        self._last_fired = {}     # kind -> ts
        self._open_faults = {}    # kind -> started_ts (for auto-recovery notification & auto-ack)
        self._cry_was_open = False
        self._cam_fails = 0

    def _default_probe(self):
        url = self.cfg.get('go2rtc_frame_url')
        if not url:
            return True
        try:
            with urllib.request.urlopen(url, timeout=3.0) as r:
                return r.status == 200 and len(r.read(16)) >= 2
        except Exception:
            return False

    def _can_fire(self, kind, cooldown_s, now):
        last = self._last_fired.get(kind, -1e9)
        return (now - last) >= float(cooldown_s)

    def _emit(self, db, kind, severity, title, body, now, event_id=None):
        self._last_fired[kind] = now
        fs_status = 'unconfigured'
        if self.bot.configured:
            res = self.bot.send_card(title, body, severity=severity, lan_url=self.cfg.get('lan_portal_url', ''))
            fs_status = res.get('status', 'failed')
        cur = db.execute(
            'INSERT INTO alerts(kind, severity, event_id, title, body, created_ts, feishu_status) '
            'VALUES (?,?,?,?,?,?,?)',
            (kind, severity, event_id, title, body, now, fs_status))
        db.commit()
        StructuredEventLogger(db, log_dir=str(self.logs_dir)).emit(
            'alert', kind, now, source='alerts', subject=severity,
            payload={'alert_id': cur.lastrowid, 'title': title, 'feishu_status': fs_status})
        log.warning('ALERT [%s/%s] %s (feishu=%s)', severity, kind, title, fs_status)
        return {'alert_id': cur.lastrowid, 'kind': kind, 'severity': severity, 'title': title, 'feishu_status': fs_status}

    def _resolve_fault(self, db, kind, title, detail, now):
        started = self._open_faults.pop(kind, None)
        if started is None:
            return None
        dur_s = max(1, int(round(now - started)))
        db.execute('UPDATE alerts SET ack_ts=? WHERE kind=? AND ack_ts IS NULL', (now, kind))
        db.commit()
        body = f'{detail}（本次中断约 {dur_s} 秒，历史故障告警已自动消警）。'
        fs_status = 'unconfigured'
        if self.bot.configured:
            res = self.bot.send_card(title, body, severity='ok', lan_url=self.cfg.get('lan_portal_url', ''))
            fs_status = res.get('status', 'failed')
        StructuredEventLogger(db, log_dir=str(self.logs_dir)).emit(
            'alert', f'{kind}_recovered', now, source='alerts', subject='ok', duration_s=dur_s,
            payload={'title': title, 'duration_s': dur_s, 'feishu_status': fs_status})
        log.info('RECOVERED [%s] %s (%ds, feishu=%s)', kind, title, dur_s, fs_status)
        return {'kind': f'{kind}_recovered', 'severity': 'ok', 'title': title,
                'duration_s': dur_s, 'feishu_status': fs_status}

    def check_once(self, now=None):
        t = time.time() if now is None else float(now)
        emitted = []
        os.makedirs(self.data_root, exist_ok=True)
        db = intervals.connect(str(self.db_path))
        try:
            # 1. Confirmed cry edge detection
            cry = _read_json(self.run_dir / 'cry-status.json')
            cry_open = bool(cry and cry.get('open'))
            if cry_open and not self._cry_was_open:
                if self._can_fire('cry', self.cfg['cry_cooldown_s'], t):
                    score = cry.get('last_score')
                    emitted.append(self._emit(
                        db, 'cry', 'high', '😭 检测到宝宝持续哭闹',
                        f'YAMNet 连续窗口确认婴儿哭声（得分 {score}），已自动触发录像与本地提醒。', t))
            self._cry_was_open = cry_open

            # 2. Audio / Gate heartbeat stall detection
            stall = float(self.cfg['heartbeat_stall_s'])
            audio = _read_json(self.run_dir / 'audio-status.json')
            if audio and (t - float(audio.get('updated', 0))) > stall:
                if self._can_fire('fault_audio', self.cfg['fault_cooldown_s'], t):
                    self._open_faults.setdefault('fault_audio', t)
                    emitted.append(self._emit(
                        db, 'fault_audio', 'high', '⚠️ 音频采集心跳超时',
                        f'babycare-audio 已超过 {int(t - float(audio.get("updated", 0)))} 秒未更新状态，请检查 IPC 音频流。', t))
            elif audio and 'fault_audio' in self._open_faults:
                rec = self._resolve_fault(db, 'fault_audio', '✅ 音频采集已自动恢复', 'babycare-audio 心跳已恢复正常', t)
                if rec:
                    emitted.append(rec)

            sleep = _read_json(self.run_dir / 'sleep-status.json')
            if sleep and (t - float(sleep.get('ts', 0))) > stall:
                if self._can_fire('fault_gate', self.cfg['fault_cooldown_s'], t):
                    self._open_faults.setdefault('fault_gate', t)
                    emitted.append(self._emit(
                        db, 'fault_gate', 'high', '⚠️ 视觉门控进程心跳超时',
                        f'babycare-gate 已超过 {int(t - float(sleep.get("ts", 0)))} 秒未刷新状态，严禁误认为宝宝安静入睡！', t))
            elif sleep and 'fault_gate' in self._open_faults:
                rec = self._resolve_fault(db, 'fault_gate', '✅ 视觉门控已自动恢复', 'babycare-gate 实时检测心跳已恢复正常', t)
                if rec:
                    emitted.append(rec)

            # 3. Camera stream health (with auto-recovery card & auto-ack)
            if self._frame_probe():
                self._cam_fails = 0
                if 'fault_camera' in self._open_faults:
                    rec = self._resolve_fault(
                        db, 'fault_camera', '✅ 摄像头画面已自动恢复',
                        'IPC 视频流拉取已恢复正常，录制与 AI 守护继续运行', t)
                    if rec:
                        emitted.append(rec)
            else:
                self._cam_fails += 1
                if self._cam_fails >= int(self.cfg['camera_fail_threshold']):
                    if self._can_fire('fault_camera', self.cfg['fault_cooldown_s'], t):
                        self._open_faults.setdefault('fault_camera', t)
                        emitted.append(self._emit(
                            db, 'fault_camera', 'high', '⚠️ 摄像头画面断流',
                            f'连续 {self._cam_fails} 次拉取 IPC 画面失败，看门狗将自动尝试重连。', t))

            # 3b. Camera PTZ drift / shift detection (only fires if still shifted after auto-recenter grace)
            shift = _read_json(self.run_dir / 'camera-shift.json')
            if shift and shift.get('shifted') and shift.get('shifted_since'):
                if (t - float(shift['shifted_since'])) >= 20.0:
                    if self._can_fire('fault_camera_shifted', self.cfg['fault_cooldown_s'], t):
                        emitted.append(self._emit(
                            db, 'fault_camera_shifted', 'high', '🎯 摄像头机位发生跑偏',
                            f'检测到画面几何偏移（相关系数 {shift.get("corr")}）且自动归位未恢复，请点开 8088「一键云台归位」或在 TP-LINK App 关闭移动追踪。', t))

            # 4. Disk low-space protection
            try:
                du = shutil.disk_usage(self.data_root)
                free_gib = du.free / (1024 ** 3)
                if free_gib < float(self.cfg['min_free_gib']):
                    if self._can_fire('fault_disk', self.cfg['fault_cooldown_s'], t):
                        emitted.append(self._emit(
                            db, 'fault_disk', 'warn', '💾 录像盘剩余空间偏低',
                            f'路径 {self.data_root} 剩余空间 {free_gib:.1f} GiB（低于阈值 {self.cfg["min_free_gib"]} GiB），请确认自动清理正常。', t))
            except OSError:
                if self._can_fire('fault_disk', self.cfg['fault_cooldown_s'], t):
                    emitted.append(self._emit(
                        db, 'fault_disk', 'high', '💾 录像盘异常或已掉盘',
                        f'无法访问录像目录 {self.data_root}，请立即检查 USB 2TB 硬盘连接。', t))
        finally:
            db.close()
        return emitted


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', default='/mnt/babycare-data/babycare/gate-clips')
    p.add_argument('--run-dir', default='/run/babycare')
    p.add_argument('--config', default='/etc/babycare/alerts.json')
    p.add_argument('--once', action='store_true')
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(levelname)s %(message)s')
    cfg = load_alerts_config(a.config)
    eng = AlertEngine(a.data_root, run_dir=a.run_dir, cfg=cfg)
    if a.once:
        print(json.dumps(eng.check_once(), ensure_ascii=False))
        return 0
    log.info('Babycare AlertEngine started (feishu_configured=%s)', eng.bot.configured)
    while True:
        try:
            eng.check_once()
        except Exception:
            log.exception('AlertEngine poll error')
        time.sleep(max(1.0, float(cfg.get('poll_s', 2.0))))


if __name__ == '__main__':
    sys.exit(main())
