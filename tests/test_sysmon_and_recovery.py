"""Unit tests for board hardware telemetry, secret-redacted developer logs,
and AlertEngine automatic fault recovery + Feishu recovery card."""
import json
import os
import tempfile
import time
import unittest

from babycare.alerts.engine import AlertEngine
from babycare.sysmon import BoardMonitor, read_bpu_info, read_dev_logs, read_thermals, redact_secrets


class FakeBot:
    def __init__(self):
        self.configured = True
        self.cards = []

    def send_card(self, title, body, severity='high', lan_url=''):
        self.cards.append({'title': title, 'body': body, 'severity': severity, 'lan_url': lan_url})
        return {'ok': True, 'status': 'sent'}


class SysmonAndRecoveryTests(unittest.TestCase):
    def test_redact_secrets_masks_rtsp_api_keys_and_hooks(self):
        raw = (
            '2026-12-13 WRN url=rtsp://admin:SuperSecret123@192.0.2.50:554/stream2 '
            'key=sk-example0000000000 webhook=https://open.feishu.cn/open-apis/bot/v2/hook/00000000-0000-0000-0000 '
            'Authorization: Bearer tok_example_12345'
        )
        red = redact_secrets(raw)
        self.assertNotIn('SuperSecret123', red)
        self.assertNotIn('sk-example0000000000', red)
        self.assertNotIn('00000000-0000', red)
        self.assertNotIn('tok_example_12345', red)
        self.assertIn('rtsp://***@192.0.2.50:554/stream2', red)
        self.assertIn('sk-***', red)
        self.assertIn('hook/***', red)

    def test_read_dev_logs_filters_level_query_and_redacts(self):
        sample = '\n'.join([
            '2026-12-13T10:56:00+0800 babycare-edge gate: INFO steady ok',
            '2026-12-13T10:56:25+0800 babycare-edge go2rtc: WRN read timeout url=rtsp://admin:pw999@192.0.2.50:554/stream2',
            '2026-12-13T10:56:30+0800 babycare-edge gate: ERROR decode failed',
        ])
        res = read_dev_logs(unit='go2rtc', level='warn', lines=50, query='timeout', runner=lambda cmd: sample)
        self.assertTrue(res['ok'])
        self.assertEqual(res['count'], 1)
        self.assertEqual(res['lines'][0]['sev'], 'warn')
        self.assertNotIn('pw999', res['lines'][0]['text'])
        self.assertIn('rtsp://***@', res['lines'][0]['text'])

    def test_board_monitor_sample_returns_safe_structure(self):
        with tempfile.TemporaryDirectory() as d:
            mon = BoardMonitor(data_root=d, cache_s=0.0)
            s = mon.sample()
            self.assertIn('thermal', s)
            self.assertIn('cpu', s)
            self.assertIn('bpu', s)
            self.assertIn('disks', s)
            self.assertIsNotNone(s['disks']['data'])

    def test_read_bpu_info_and_pvt_temp_parses_rdk_sysfs(self):
        with tempfile.TemporaryDirectory() as d:
            bpu = os.path.join(d, 'bpu')
            bpu0 = os.path.join(bpu, 'bpu0')
            df = os.path.join(bpu0, 'devfreq', '3a000000.bpu')
            hw0 = os.path.join(d, 'hwmon', 'hwmon0')
            os.makedirs(df, exist_ok=True)
            os.makedirs(hw0, exist_ok=True)
            with open(os.path.join(bpu, 'core_num'), 'w') as f:
                f.write('1\n')
            with open(os.path.join(bpu0, 'ratio'), 'w') as f:
                f.write('4\n')
            with open(os.path.join(df, 'cur_freq'), 'w') as f:
                f.write('996000000\n')
            with open(os.path.join(df, 'max_freq'), 'w') as f:
                f.write('1000000000\n')
            with open(os.path.join(df, 'governor'), 'w') as f:
                f.write('performance\n')
            with open(os.path.join(bpu0, 'users'), 'w') as f:
                f.write('*User via BPU Core(0)*\nuser\t\tratio\n1138688\t\t4\n')
            with open(os.path.join(bpu0, 'fc_time'), 'w') as f:
                f.write(
                    'index\tid:hwid\tgroup\tprio\ts_time\te_time\tr_time\n'
                    '10\t5:5\t0:1\t0\t100000\t100037\t37000us\n'
                    '12\t6:6\t0:1\t0\t100050\t100062\t12000us\n'
                    '14\t7:7\t0:1\t0\t102000\t102038\t38000us\n'
                )
            with open(os.path.join(hw0, 'name'), 'w') as f:
                f.write('pvt\n')
            with open(os.path.join(hw0, 'temp2_input'), 'w') as f:
                f.write('45700\n')

            info = read_bpu_info(bpu_root=bpu, hwmon_root=os.path.join(d, 'hwmon'), uptime_s=102.5)
            self.assertTrue(info['available'])
            self.assertEqual(info['cores'], 1)
            self.assertEqual(info['ratio_pct'], 4)
            self.assertGreaterEqual(info['pct'], 4.0)
            self.assertEqual(info['cur_freq_mhz'], 996)
            self.assertEqual(info['max_freq_mhz'], 1000)
            self.assertEqual(info['governor'], 'performance')
            self.assertEqual(info['active_users'], 1)
            self.assertAlmostEqual(info['last_infer_ms'], 38.0, places=1)
            self.assertAlmostEqual(info['temp_c'], 45.7, places=1)

            # Stale fc_time (>15s behind uptime) should report duty_pct=0.0
            with open(os.path.join(bpu0, 'ratio'), 'w') as f:
                f.write('0\n')
            stale = read_bpu_info(bpu_root=bpu, hwmon_root=os.path.join(d, 'hwmon'), uptime_s=500.0)
            self.assertEqual(stale['duty_pct'], 0.0)
            self.assertEqual(stale['pct'], 0.0)

            # Thermal reader also picks up PVT BPU temperature
            th = read_thermals(thermal_root=os.path.join(d, 'no_thermal'), hwmon_root=os.path.join(d, 'hwmon'))
            self.assertAlmostEqual(th['bpu_c'], 45.7, places=1)

    def test_third_party_rdk_lcd35f_library_layout_and_lf_scripts(self):
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        lib = root / 'third_party' / 'rdk-lcd35f'
        required = [
            lib / 'VERSION',
            lib / 'Makefile',
            lib / 'README.md',
            lib / 'src' / 'rdk-lcd35f.c',
            lib / 'src' / 'rdk-touch35f.c',
            lib / 'tests' / 'test-touch.c',
            lib / 'systemd' / 'rdk-lcd35f.service',
            lib / 'systemd' / 'rdk-touch35f.service',
            lib / 'config' / 'rdk-lcd35f.env.example',
            lib / 'scripts' / 'rdk-screen35f',
            lib / 'scripts' / 'install.sh',
            lib / 'scripts' / 'uninstall.sh',
            lib / 'scripts' / 'status.sh',
            lib / 'scripts' / 'xfce-touch-tune.sh',
            root / 'accessories' / 'spi_lcd35f' / 'install.sh',
            root / 'accessories' / 'spi_lcd35f' / 'uninstall.sh',
            root / 'accessories' / 'spi_lcd35f' / 'kiosk_app.py',
        ]
        for p in required:
            self.assertTrue(p.is_file(), f'Missing {p}')
        # Ensure Makefile and all shell scripts use Unix LF (no CRLF)
        for p in [
            lib / 'Makefile',
            lib / 'scripts' / 'rdk-screen35f',
            lib / 'scripts' / 'install.sh',
            lib / 'scripts' / 'uninstall.sh',
            lib / 'scripts' / 'status.sh',
            lib / 'scripts' / 'xfce-touch-tune.sh',
            root / 'accessories' / 'spi_lcd35f' / 'install.sh',
            root / 'accessories' / 'spi_lcd35f' / 'uninstall.sh',
        ]:
            self.assertNotIn(b'\r\n', p.read_bytes(), f'CRLF found in {p}')

    def test_alert_engine_emits_recovery_card_and_auto_acks_fault(self):
        with tempfile.TemporaryDirectory() as d:
            run_dir = os.path.join(d, 'run')
            os.makedirs(run_dir, exist_ok=True)
            bot = FakeBot()
            state = {'cam_ok': False}
            eng = AlertEngine(
                d, run_dir=run_dir,
                cfg={'camera_fail_threshold': 2, 'fault_cooldown_s': 60.0, 'min_free_gib': 0.0},
                bot=bot,
                frame_probe=lambda: state['cam_ok'],
            )
            t0 = 1797100000.0
            # Fail 1 -> below threshold
            self.assertEqual(eng.check_once(now=t0), [])
            # Fail 2 -> fires fault_camera high alert
            ev1 = eng.check_once(now=t0 + 2)
            self.assertEqual(len(ev1), 1)
            self.assertEqual(ev1[0]['kind'], 'fault_camera')
            self.assertEqual(bot.cards[-1]['severity'], 'high')

            # Recover 75s later -> emits green recovery card & auto-acks open alert
            state['cam_ok'] = True
            ev2 = eng.check_once(now=t0 + 77)
            self.assertEqual(len(ev2), 1)
            self.assertEqual(ev2[0]['kind'], 'fault_camera_recovered')
            self.assertEqual(ev2[0]['duration_s'], 75)
            self.assertEqual(bot.cards[-1]['severity'], 'ok')
            self.assertIn('75 秒', bot.cards[-1]['body'])

            # Verify SQLite alert row was auto-acknowledged
            import sqlite3
            c = sqlite3.connect(os.path.join(d, 'babycare.sqlite'))
            row = c.execute('SELECT ack_ts FROM alerts WHERE kind="fault_camera"').fetchone()
            c.close()
            self.assertIsNotNone(row[0])

    def test_continuous_recorder_cmd_and_retention_evicts_old_continuous(self):
        from babycare.continuous_recorder import build_ffmpeg_cmd
        from babycare.retention import run_retention

        cmd = build_ffmpeg_cmd('rtsp://127.0.0.1:8554/ipc_main', '/tmp/cont', segment_s=600)
        self.assertIn('-c:v', cmd)
        self.assertIn('hvc1', cmd)
        self.assertIn('600', cmd)

        with tempfile.TemporaryDirectory() as d:
            cont_dir = os.path.join(d, 'continuous')
            os.makedirs(cont_dir, exist_ok=True)
            now = 1797200000.0
            old_p = os.path.join(cont_dir, 'cont-20261101-000000.mp4')
            active_p = os.path.join(cont_dir, 'cont-20261213-120000.mp4')
            for p, age in ((old_p, 20 * 86400), (active_p, 60)):
                with open(p, 'wb') as f:
                    f.write(b'x' * 1024)
                os.utime(p, (now - age, now - age))
            res = run_retention(d, continuous_days=14.0, now=now, free_bytes_fn=lambda: 500 * (1024 ** 3))
            self.assertEqual(res['deleted_continuous'], 1)
            self.assertFalse(os.path.exists(old_p))
            self.assertTrue(os.path.exists(active_p))


if __name__ == '__main__':
    unittest.main()
