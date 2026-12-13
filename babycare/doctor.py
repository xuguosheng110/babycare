"""One-command diagnostic tool (`babycare doctor`) for Babycare edge deployments.

Prints a clear PASS/WARN/FAIL checklist covering hardware/BPU, network/Wi-Fi AP,
2TB recording disk, go2rtc/RTSP stream, YAMNet audio model, systemd services,
and optional accessories (Waveshare 3.5" SPI LCD + Touch Kiosk).
"""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import urllib.request

from . import sysmon, wifi_manager


def _check_go2rtc(url='http://127.0.0.1:1984/api/streams'):
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            data = json.loads(r.read().decode('utf-8'))
        names = sorted(data.keys())
        return True, f'在线 ({len(names)} 路: {", ".join(names[:4])})'
    except Exception as e:
        return False, f'不可达 ({e})'


def run_doctor(data_root='/mnt/babycare-data/babycare/gate-clips',
               etc_dir='/etc/babycare', run_dir='/run/babycare',
               go2rtc_api='http://127.0.0.1:1984/api/streams'):
    checks = []

    def add(name, level, detail, fix=''):
        checks.append({'name': name, 'level': level, 'detail': detail, 'fix': fix})

    # 1. Platform & Python
    arch = platform.machine()
    pyver = f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}'
    add('运行环境', 'PASS', f'{platform.system()} {arch} · Python {pyver}')

    # 2. Board thermal / CPU / BPU
    mon = sysmon.BoardMonitor(data_root=data_root, cache_s=0.0)
    hw = mon.sample()
    bpu = hw.get('bpu') or {}
    th = hw.get('thermal') or {}
    if bpu.get('available'):
        add('BPU 与温度', 'PASS',
            f"BPU {bpu.get('pct')}% ({bpu.get('cur_freq_mhz')}/{bpu.get('max_freq_mhz')} MHz) · "
            f"CPU {th.get('cpu_c')}°C / BPU {th.get('bpu_c')}°C")
    else:
        add('BPU 与温度', 'WARN', '未检测到 /sys/devices/system/bpu（非 RDK 板卡或开发机环境）')

    # 3. Network & Offline Wi-Fi AP
    ap_cfg_path = os.path.join(etc_dir, 'wifi-ap.json')
    ap_cfg = wifi_manager.load_wifi_ap_config(ap_cfg_path)
    wst = wifi_manager.get_wifi_status(ap_cfg)
    ip = wst.get('ip') or hw.get('lan_ip') or '127.0.0.1'
    trig_s = int(round(float(ap_cfg.get('offline_trigger_s', 90.0))))
    ap_url = f"http://{wst['ap_ip']}:{ap_cfg.get('portal_port', 8088)}/wifi"
    if wst.get('ap_active'):
        add('网络与配网热点', 'WARN',
            f"当前处于离线配网热点模式：{wst['ap_ssid']} · 密码 {wst['ap_password']} (IP {wst['ap_ip']})",
            fix=f"手机连热点后打开 {ap_url} 配置新 Wi-Fi")
    elif wst.get('online'):
        add('网络与配网热点', 'PASS',
            f"模式={wst['mode']} · SSID={wst.get('ssid') or '-'} · IP={ip} · 无网 {trig_s}s 自动启热点({wst['ap_ssid']})")
    else:
        add('网络与配网热点', 'WARN', f"未检测到活跃网络连接 (IP={ip}，断网 {trig_s}s 将自动启热点 {wst['ap_ssid']})",
            fix='立即手动开启: sudo babycare-wifi ap-start')

    # 4. Data disk
    dd = (hw.get('disks') or {}).get('data')
    bk = (hw.get('disks') or {}).get('breakdown') or {}
    if dd and dd.get('total_gib', 0) > 0:
        lvl = 'WARN' if dd.get('low_space') else 'PASS'
        add('录像数据盘', lvl,
            f"{data_root} · 已用 {bk.get('data_human', dd.get('used_human'))} · 余 {dd['free_gib']}/{dd['total_gib']} GiB · "
            f"事件录像 {bk.get('clips_count', 0)}段 · 定时抓拍 {bk.get('snapshots_count', 0)}张",
            fix='检查 2TB 外接盘是否已通过 /etc/fstab 挂载到 /mnt/babycare-data' if lvl != 'PASS' else '')
    else:
        add('录像数据盘', 'FAIL', f'路径不可用：{data_root}',
            fix='挂载数据盘并设置 BABYCARE_DATA_ROOT 或在 install 时指定数据目录')

    # 5. go2rtc & RTSP
    ok_g, msg_g = _check_go2rtc(go2rtc_api)
    add('go2rtc 视频中继', 'PASS' if ok_g else 'FAIL', msg_g,
        fix='' if ok_g else '编辑 /etc/babycare/go2rtc.yaml 填入摄像头 RTSP 后执行 sudo systemctl restart babycare-go2rtc')

    # 6. YAMNet Audio Model & Cry Status
    yamnet_path = '/opt/babycare/models/yamnet/yamnet_classification.tflite'
    cry_st_path = Path(run_dir) / 'cry-status.json'
    if os.path.isfile(yamnet_path):
        extra = ''
        if cry_st_path.is_file():
            try:
                cs = json.loads(cry_st_path.read_text(encoding='utf-8'))
                extra = f" · 主方案={cs.get('active_scheme')} · 推理={round(cs.get('invoke_ms_p50') or 0, 1)}ms"
            except Exception:
                pass
        add('多场景声学模型', 'PASS', f'YAMNet 521 类就绪{extra}')
    else:
        add('多场景声学模型', 'WARN', f'未找到模型文件：{yamnet_path}',
            fix='运行 sudo bash scripts/quickstart.sh 自动下载并校验模型')

    # 7. Core systemd services
    svcs = hw.get('services') or []
    if svcs:
        active = [s for s in svcs if s.get('active')]
        inactive = [s['unit'] for s in svcs if not s.get('active')]
        lvl = 'PASS' if not inactive else ('WARN' if len(active) >= 6 else 'FAIL')
        add('核心守护服务', lvl,
            f"{len(active)}/{len(svcs)} 运行中" + (f" · 未运行: {', '.join(inactive)}" if inactive else ''),
            fix=f"sudo systemctl restart {' '.join(inactive)}" if inactive else '')
    else:
        add('核心守护服务', 'WARN', '非 systemd 主机（跳过服务检查）')

    # 8. Optional accessories & recording add-ons
    opt_units = ('babycare-continuous.service', 'rdk-lcd35f.service', 'rdk-touch35f.service', 'babycare-kiosk.service', 'babycare-wifi-ap.service')
    if shutil.which('systemctl'):
        import subprocess
        acc_st = []
        for u in opt_units:
            r = subprocess.run(['systemctl', 'is-active', u], capture_output=True, text=True)
            acc_st.append(f"{u.replace('.service', '')}={r.stdout.strip() or 'off'}")
        add('可选配件模块', 'PASS', ' · '.join(acc_st))

    passed = all(c['level'] != 'FAIL' for c in checks)
    return {
        'ok': passed,
        'lan_ip': ip,
        'urls': {
            'portal': f'http://{ip}:8088/',
            'wifi': f'http://{ip}:8088/wifi',
            'kiosk': f'http://{ip}:8088/kiosk',
            'panel': f'http://{ip}:8090/',
        },
        'offline_ap': {
            'enabled': bool(ap_cfg.get('enabled', True)),
            'ap_active': bool(wst.get('ap_active')),
            'ap_ssid': wst.get('ap_ssid'),
            'ap_password': wst.get('ap_password'),
            'ap_ip': wst.get('ap_ip'),
            'offline_trigger_s': trig_s,
            'wifi_url': ap_url,
            'portal_url': f"http://{wst['ap_ip']}:{ap_cfg.get('portal_port', 8088)}/",
            'config_path': ap_cfg_path,
        },
        'checks': checks,
    }


def format_report(rep):
    icons = {'PASS': '[OK]  ', 'WARN': '[WARN]', 'FAIL': '[FAIL]'}
    lines = [
        '============================================================',
        '  Babycare Edge Doctor — 一键系统健康体检报告',
        '============================================================',
    ]
    for c in rep['checks']:
        lines.append(f"{icons.get(c['level'], '[INFO]')} {c['name']:<10} | {c['detail']}")
        if c.get('fix'):
            lines.append(f"         -> 修复建议: {c['fix']}")
    lines.append('------------------------------------------------------------')
    urls = rep['urls']
    lines.append(f"  家长实时看护主站 : {urls['portal']}")
    lines.append(f"  离线 Wi-Fi 配网  : {urls['wifi']}")
    lines.append(f"  3.5寸屏触控看板  : {urls['kiosk']}")
    lines.append(f"  高级管理面板     : {urls['panel']}")
    ap = rep.get('offline_ap') or {}
    if ap.get('ap_ssid'):
        lines.append('------------------------------------------------------------')
        lines.append('  无网 / 换环境（月子中心/新家）自动配网凭据（建议截图留存）：')
        lines.append(f"    自动拉起条件   : 无网线且无可用 Wi-Fi 持续 {ap.get('offline_trigger_s', 90)} 秒 → 自动开热点")
        lines.append(f"    离线配网热点   : {ap['ap_ssid']}")
        lines.append(f"    热点 WPA2 密码 : {ap.get('ap_password', 'babycare88')}")
        lines.append(f"    手机配网网址   : {ap.get('wifi_url', 'http://10.42.0.1:8088/wifi')}  (离线看护: {ap.get('portal_url', 'http://10.42.0.1:8088/')})")
        lines.append(f"    自定义配置路径 : {ap.get('config_path', '/etc/babycare/wifi-ap.json')}  (完整指引: babycare-wifi guide)")
    lines.append('============================================================')
    lines.append('总体结论: ' + ('✅ 核心链路健康，可直接使用' if rep['ok'] else '⚠️ 存在待处理项，请按上方修复建议操作'))
    return '\n'.join(lines)


def main(argv=None):
    p = argparse.ArgumentParser(description='Babycare one-command environment & service diagnostics')
    p.add_argument('--data-root', default=os.environ.get('BABYCARE_DATA_ROOT', '/mnt/babycare-data/babycare/gate-clips'))
    p.add_argument('--etc-dir', default=os.environ.get('BABYCARE_ETC', '/etc/babycare'))
    p.add_argument('--run-dir', default='/run/babycare')
    p.add_argument('--json', action='store_true', dest='as_json')
    a = p.parse_args(argv)
    rep = run_doctor(data_root=a.data_root, etc_dir=a.etc_dir, run_dir=a.run_dir)
    if a.as_json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(format_report(rep))
    return 0 if rep['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
