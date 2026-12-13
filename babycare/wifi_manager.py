"""Offline Wi-Fi provisioning & automatic AP hotspot fallback for Babycare.

When RDK X5 moves to a new network (e.g. maternity center / new home / first-time
open-source user) and has neither Ethernet nor a reachable saved Wi-Fi network
for ``offline_trigger_s`` (default 90 s), this module automatically raises a local
WPA2 hotspot (``Babycare-Setup-XXXX`` at ``10.42.0.1``) via NetworkManager so:

  1. Any smartphone can connect directly to the board's local LAN to BOTH view
     Babycare ``http://10.42.0.1:8088/`` AND configure new Wi-Fi at ``/wifi``.
  2. The optional 3.5" SPI touchscreen can scan nearby networks, display AP info,
     or enter Wi-Fi credentials directly via its on-screen keyboard.
  3. Failed Wi-Fi credentials automatically roll back to AP mode so the board is
     never stranded without SSH/serial access.

Zero third-party dependencies (stdlib + ``nmcli``). All commands use argv lists.
"""
import argparse
try:
    import grp
except ImportError:  # Windows host running unit tests
    grp = None
import json
import logging
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

log = logging.getLogger('babycare.wifi')

DEFAULT_AP_CONFIG = '/etc/babycare/wifi-ap.json'
DEFAULT_STATUS_PATH = '/run/babycare-wifi/wifi-status.json'
DEFAULT_SOCK_PATH = '/run/babycare-wifi/wifi.sock'
DEFAULT_AP_CONN = 'babycare-ap'
DEFAULT_AP_IP = '10.42.0.1'
DEFAULT_AP_PASS = 'babycare88'


def _default_mac_suffix(iface='wlan0'):
    try:
        mac = Path(f'/sys/class/net/{iface}/address').read_text(encoding='utf-8').strip()
        hex_only = re.sub(r'[^0-9A-Fa-f]', '', mac)
        if len(hex_only) >= 4:
            return hex_only[-4:].upper()
    except OSError:
        pass
    return 'X500'


def load_wifi_ap_config(path=None):
    iface = 'wlan0'
    cfg = {
        'enabled': True,
        'iface': iface,
        'ap_conn_name': DEFAULT_AP_CONN,
        'ap_ssid': f'Babycare-Setup-{_default_mac_suffix(iface)}',
        'ap_password': DEFAULT_AP_PASS,
        'ap_ip': DEFAULT_AP_IP,
        'offline_trigger_s': 90.0,
        'portal_port': 8088,
    }
    p = path or os.environ.get('BABYCARE_WIFI_AP_CONFIG') or DEFAULT_AP_CONFIG
    try:
        data = json.loads(Path(p).read_text(encoding='utf-8'))
        if isinstance(data, dict):
            for k in cfg:
                if k in data and data[k] not in (None, ''):
                    cfg[k] = data[k]
    except (OSError, json.JSONDecodeError, TypeError):
        pass
    return cfg


def _run_cmd(cmd, timeout=15.0, runner=None):
    if runner is not None:
        return runner(cmd, timeout=timeout)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout or '', p.stderr or ''
    except (OSError, subprocess.SubprocessError) as e:
        return 127, '', str(e)


def _split_nmcli_escaped(line):
    """Split nmcli `-t` colon-delimited line honoring `\\:` escapes."""
    fields, cur, esc = [], [], False
    for ch in line:
        if esc:
            cur.append(ch)
            esc = False
        elif ch == '\\':
            esc = True
        elif ch == ':':
            fields.append(''.join(cur))
            cur = []
        else:
            cur.append(ch)
    fields.append(''.join(cur))
    return fields


def _read_ipv4_for_iface(iface, runner=None):
    rc, out, _ = _run_cmd(['nmcli', '-t', '-f', 'IP4.ADDRESS', 'dev', 'show', iface], timeout=5.0, runner=runner)
    if rc == 0:
        for ln in out.splitlines():
            if ':' in ln:
                val = ln.split(':', 1)[1].strip()
                ip = val.split('/')[0].strip()
                if ip and not ip.startswith('127.'):
                    return ip
    return ''


def _read_wifi_rssi(iface='wlan0'):
    try:
        txt = Path('/proc/net/wireless').read_text(encoding='utf-8')
        for ln in txt.splitlines()[2:]:
            if ':' not in ln:
                continue
            name, rest = ln.split(':', 1)
            if name.strip() == iface:
                cols = rest.split()
                if len(cols) >= 3:
                    return int(round(float(cols[2].rstrip('.'))))
    except (OSError, ValueError):
        pass
    return None


def get_wifi_status(cfg=None, runner=None):
    cfg = cfg or load_wifi_ap_config()
    iface = cfg['iface']
    ap_conn = cfg['ap_conn_name']
    port = int(cfg.get('portal_port', 8088))

    if runner is None and not shutil.which('nmcli'):
        return {
            'ok': True,
            'nmcli_available': False,
            'online': False,
            'mode': 'unavailable',
            'iface': iface,
            'ssid': '',
            'ip': '',
            'rssi_dbm': None,
            'ap_active': False,
            'ap_ssid': cfg['ap_ssid'],
            'ap_password': cfg['ap_password'],
            'ap_ip': cfg['ap_ip'],
            'offline_trigger_s': float(cfg.get('offline_trigger_s', 90.0)),
            'portal_url': f'http://{cfg["ap_ip"]}:{port}/',
            'wifi_portal_url': f'http://{cfg["ap_ip"]}:{port}/wifi',
            'wifi_qr_text': f'WIFI:T:WPA;S:{cfg["ap_ssid"]};P:{cfg["ap_password"]};;',
            'ts': time.time(),
        }

    rc, out, err = _run_cmd(['nmcli', '-t', '-f', 'DEVICE,TYPE,STATE,CONNECTION', 'dev'], timeout=6.0, runner=runner)
    eth_ip = ''
    wifi_state = 'disconnected'
    wifi_conn = ''
    if rc == 0:
        for ln in out.splitlines():
            parts = _split_nmcli_escaped(ln)
            if len(parts) < 4:
                continue
            dev, dtype, state, conn = parts[0], parts[1], parts[2], parts[3]
            if dtype == 'ethernet' and state == 'connected' and not eth_ip:
                eth_ip = _read_ipv4_for_iface(dev, runner=runner)
            if dev == iface:
                wifi_state = state
                wifi_conn = conn

    ap_active = (wifi_state == 'connected' and wifi_conn == ap_conn)
    wifi_ip = _read_ipv4_for_iface(iface, runner=runner) if wifi_state == 'connected' else ''

    # Determine active SSID when in client Wi-Fi mode
    active_ssid = ''
    if wifi_state == 'connected' and not ap_active:
        active_ssid = wifi_conn
        rc2, out2, _ = _run_cmd(['nmcli', '-t', '-f', 'ACTIVE,SSID', 'dev', 'wifi'], timeout=6.0, runner=runner)
        if rc2 == 0:
            for ln in out2.splitlines():
                p2 = _split_nmcli_escaped(ln)
                if len(p2) >= 2 and p2[0] == 'yes' and p2[1]:
                    active_ssid = p2[1]
                    break

    if ap_active:
        mode = 'ap'
        online = bool(eth_ip)
        ip = wifi_ip or cfg['ap_ip']
    elif wifi_state == 'connected' and wifi_ip:
        mode = 'wifi'
        online = True
        ip = wifi_ip
    elif eth_ip:
        mode = 'ethernet'
        online = True
        ip = eth_ip
    else:
        mode = 'offline'
        online = False
        ip = ''

    disp_ip = ip or cfg['ap_ip']
    return {
        'ok': True,
        'nmcli_available': True,
        'online': online,
        'mode': mode,
        'iface': iface,
        'ssid': cfg['ap_ssid'] if ap_active else active_ssid,
        'ip': ip,
        'eth_ip': eth_ip,
        'rssi_dbm': None if ap_active else _read_wifi_rssi(iface),
        'ap_active': ap_active,
        'ap_ssid': cfg['ap_ssid'],
        'ap_password': cfg['ap_password'],
        'ap_ip': cfg['ap_ip'],
        'offline_trigger_s': float(cfg.get('offline_trigger_s', 90.0)),
        'portal_url': f'http://{disp_ip}:{port}/',
        'wifi_portal_url': f'http://{disp_ip}:{port}/wifi',
        'wifi_qr_text': f'WIFI:T:WPA;S:{cfg["ap_ssid"]};P:{cfg["ap_password"]};;',
        'ts': time.time(),
    }


def scan_wifi(cfg=None, rescan=True, runner=None):
    cfg = cfg or load_wifi_ap_config()
    iface = cfg['iface']
    if runner is None and not shutil.which('nmcli'):
        return {'ok': False, 'error': 'nmcli unavailable', 'networks': []}
    cmd = ['nmcli', '-t', '-f', 'SSID,SIGNAL,SECURITY,IN-USE', 'dev', 'wifi', 'list', 'ifname', iface]
    if rescan:
        cmd.extend(['--rescan', 'yes'])
    rc, out, err = _run_cmd(cmd, timeout=12.0, runner=runner)
    if rc != 0 and rescan:
        # Fallback without forcing rescan (useful while AP mode holds radio)
        rc, out, err = _run_cmd(
            ['nmcli', '-t', '-f', 'SSID,SIGNAL,SECURITY,IN-USE', 'dev', 'wifi', 'list', 'ifname', iface, '--rescan', 'no'],
            timeout=8.0, runner=runner,
        )
    if rc != 0:
        return {'ok': False, 'error': (err or out or 'scan failed').strip()[:200], 'networks': []}

    by_ssid = {}
    for ln in out.splitlines():
        parts = _split_nmcli_escaped(ln)
        if len(parts) < 4:
            continue
        ssid = parts[0].strip()
        if not ssid or ssid == '--' or ssid == cfg['ap_ssid']:
            continue
        try:
            sig = int(parts[1])
        except ValueError:
            sig = 0
        sec = parts[2].strip() or 'OPEN'
        in_use = parts[3].strip() == '*'
        prev = by_ssid.get(ssid)
        if prev is None or sig > prev['signal'] or in_use:
            by_ssid[ssid] = {'ssid': ssid, 'signal': sig, 'security': sec, 'in_use': in_use}

    nets = sorted(by_ssid.values(), key=lambda x: (not x['in_use'], -x['signal'], x['ssid']))
    return {'ok': True, 'count': len(nets), 'networks': nets[:25]}


def start_hotspot(cfg=None, runner=None):
    """Bring up WPA2 local AP hotspot via NetworkManager (10.42.0.1/24 + DHCP)."""
    cfg = cfg or load_wifi_ap_config()
    iface = cfg['iface']
    conn = cfg['ap_conn_name']
    ssid = str(cfg['ap_ssid']).strip()
    pwd = str(cfg['ap_password']).strip()
    ap_ip = str(cfg['ap_ip']).strip() or DEFAULT_AP_IP
    if len(pwd) < 8:
        return {'ok': False, 'error': 'AP password must be at least 8 characters'}

    # Recreate clean profile so SSID/password/IP always stay deterministic
    _run_cmd(['nmcli', 'con', 'delete', conn], timeout=6.0, runner=runner)
    rc, out, err = _run_cmd([
        'nmcli', 'con', 'add', 'type', 'wifi', 'ifname', iface, 'con-name', conn,
        'autoconnect', 'no', 'ssid', ssid,
        '802-11-wireless.mode', 'ap', '802-11-wireless.band', 'bg',
        'ipv4.method', 'shared', 'ipv4.addresses', f'{ap_ip}/24',
        'ipv6.method', 'ignore',
        'wifi-sec.key-mgmt', 'wpa-psk', 'wifi-sec.psk', pwd,
    ], timeout=10.0, runner=runner)
    if rc != 0:
        return {'ok': False, 'error': (err or out or 'create hotspot failed').strip()[:240]}

    rc2, out2, err2 = _run_cmd(['nmcli', '--wait', '15', 'con', 'up', conn], timeout=18.0, runner=runner)
    if rc2 != 0:
        return {'ok': False, 'error': (err2 or out2 or 'hotspot up failed').strip()[:240]}

    st = get_wifi_status(cfg, runner=runner)
    write_status_file(st)
    return {'ok': True, 'message': f'离线配网热点 {ssid} 已开启', 'status': st}


def stop_hotspot(cfg=None, runner=None):
    cfg = cfg or load_wifi_ap_config()
    conn = cfg['ap_conn_name']
    iface = cfg['iface']
    _run_cmd(['nmcli', 'con', 'down', conn], timeout=8.0, runner=runner)
    _run_cmd(['nmcli', '--wait', '15', 'dev', 'connect', iface], timeout=18.0, runner=runner)
    st = get_wifi_status(cfg, runner=runner)
    write_status_file(st)
    return {'ok': True, 'message': '已关闭热点并尝试恢复 Wi-Fi 连接', 'status': st}


def connect_wifi(ssid, password='', cfg=None, fallback_ap=True, runner=None):
    """Connect to target Wi-Fi SSID; automatically rolls back to AP mode on failure."""
    cfg = cfg or load_wifi_ap_config()
    ssid = str(ssid or '').strip()
    password = str(password or '')
    if not ssid or len(ssid) > 64 or any(ord(c) < 32 for c in ssid):
        return {'ok': False, 'error': 'SSID 格式无效'}
    if any(ord(c) < 32 for c in password):
        return {'ok': False, 'error': 'Wi-Fi 密码含非法控制字符'}

    iface = cfg['iface']
    conn = cfg['ap_conn_name']
    # Tear down hotspot first if active so radio switches cleanly to station mode
    _run_cmd(['nmcli', 'con', 'down', conn], timeout=6.0, runner=runner)

    cmd = ['nmcli', '--wait', '20', 'dev', 'wifi', 'connect', ssid, 'ifname', iface]
    if password:
        cmd.extend(['password', password])
    rc, out, err = _run_cmd(cmd, timeout=25.0, runner=runner)
    if rc == 0:
        st = get_wifi_status(cfg, runner=runner)
        if st.get('mode') == 'wifi' and st.get('ip'):
            write_status_file(st)
            return {'ok': True, 'message': f'已成功连接 {ssid}（IP: {st["ip"]}）', 'status': st}

    err_msg = (err or out or '连接失败，请核对 Wi-Fi 密码').strip()[:200]
    rolled_back = False
    if fallback_ap:
        ap_res = start_hotspot(cfg, runner=runner)
        rolled_back = bool(ap_res.get('ok'))
    st = get_wifi_status(cfg, runner=runner)
    write_status_file(st)
    return {
        'ok': False,
        'error': err_msg,
        'rolled_back_to_ap': rolled_back,
        'status': st,
    }


def write_status_file(status, path=DEFAULT_STATUS_PATH):
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = str(p) + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(status, f, ensure_ascii=False)
        os.replace(tmp, p)
    except OSError:
        pass


class OfflineAPWatchdog:
    """Monitors connectivity and brings up AP mode only after sustained offline."""

    def __init__(self, cfg=None, runner=None, status_path=DEFAULT_STATUS_PATH):
        self.cfg = cfg or load_wifi_ap_config()
        self.runner = runner
        self.status_path = status_path
        self.offline_since = None

    def tick(self, now=None):
        now = time.monotonic() if now is None else float(now)
        st = get_wifi_status(self.cfg, runner=self.runner)
        write_status_file(st, path=self.status_path)
        if not self.cfg.get('enabled', True):
            return {'action': 'disabled', 'status': st}
        if st.get('online') or st.get('ap_active'):
            self.offline_since = None
            return {'action': 'none', 'status': st}
        if self.offline_since is None:
            self.offline_since = now
            return {'action': 'offline_grace', 'elapsed_s': 0.0, 'status': st}
        elapsed = now - self.offline_since
        trigger = float(self.cfg.get('offline_trigger_s', 90.0))
        if elapsed < trigger:
            return {'action': 'offline_grace', 'elapsed_s': round(elapsed, 1), 'status': st}
        # First attempt a quick reconnect to saved profiles before starting AP
        _run_cmd(['nmcli', '--wait', '10', 'dev', 'connect', self.cfg['iface']], timeout=12.0, runner=self.runner)
        st2 = get_wifi_status(self.cfg, runner=self.runner)
        if st2.get('online'):
            self.offline_since = None
            write_status_file(st2, path=self.status_path)
            return {'action': 'reconnected', 'status': st2}
        log.warning('Offline for %.0fs; starting auto-provisioning AP %s', elapsed, self.cfg['ap_ssid'])
        ap_res = start_hotspot(self.cfg, runner=self.runner)
        self.offline_since = None
        return {'action': 'started_ap', 'ap_result': ap_res, 'status': ap_res.get('status', st2)}


def handle_rpc_request(req, cfg=None, runner=None):
    """Execute a strictly whitelisted JSON Wi-Fi RPC command."""
    cfg = cfg or load_wifi_ap_config()
    cmd = str((req or {}).get('cmd') or '').strip()
    if cmd == 'status':
        return get_wifi_status(cfg, runner=runner)
    if cmd == 'scan':
        return scan_wifi(cfg, runner=runner)
    if cmd == 'ap-start':
        return start_hotspot(cfg, runner=runner)
    if cmd == 'ap-stop':
        return stop_hotspot(cfg, runner=runner)
    if cmd == 'connect':
        return connect_wifi(
            req.get('ssid', ''), req.get('password', ''),
            cfg=cfg, fallback_ap=bool(req.get('fallback_ap', True)), runner=runner,
        )
    return {'ok': False, 'error': f'unsupported wifi rpc: {cmd}'}


def rpc_call(req, sock_path=DEFAULT_SOCK_PATH, timeout=32.0):
    """Client helper used by unprivileged portal_v2 (compatible with NoNewPrivileges=yes)."""
    if not hasattr(socket, 'AF_UNIX') or not os.path.exists(sock_path):
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(sock_path)
        s.sendall((json.dumps(req, ensure_ascii=False) + '\n').encode('utf-8'))
        s.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            b = s.recv(16384)
            if not b:
                break
            chunks.append(b)
        raw = b''.join(chunks).decode('utf-8', errors='replace').strip()
        return json.loads(raw) if raw.startswith('{') else {'ok': False, 'error': 'invalid rpc response'}
    except OSError as e:
        return {'ok': False, 'error': f'wifi socket error: {e}'}
    finally:
        s.close()


def start_rpc_server(cfg=None, sock_path=DEFAULT_SOCK_PATH, group='babycare', runner=None):
    """Start local AF_UNIX JSON RPC server (0660 root:babycare) inside root watchdog."""
    if not hasattr(socket, 'AF_UNIX'):
        return None
    p = Path(sock_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(str(p.parent), 0o755)
    except OSError:
        pass
    try:
        if p.exists():
            p.unlink()
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(p))
    if grp is not None:
        try:
            gid = grp.getgrnam(group).gr_gid
            os.chown(str(p), 0, gid)
        except (KeyError, OSError, PermissionError):
            pass
    try:
        os.chmod(str(p), 0o660)
    except OSError:
        pass
    srv.listen(8)

    def _serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                break
            def _handle(c):
                try:
                    c.settimeout(10.0)
                    data = b''
                    while len(data) < 8192:
                        chunk = c.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                        if b'\n' in chunk:
                            break
                    req = json.loads(data.decode('utf-8', errors='replace').strip() or '{}')
                    res = handle_rpc_request(req, cfg=cfg, runner=runner)
                except Exception as e:
                    res = {'ok': False, 'error': str(e)}
                try:
                    c.sendall((json.dumps(res, ensure_ascii=False) + '\n').encode('utf-8'))
                except OSError:
                    pass
                finally:
                    c.close()
            threading.Thread(target=_handle, args=(conn,), daemon=True).start()

    threading.Thread(target=_serve, name='wifi-rpc', daemon=True).start()
    return srv


def format_wifi_guide(cfg=None, st=None, config_path=DEFAULT_AP_CONFIG):
    """Human-readable offline provisioning card printed by `babycare-wifi guide`."""
    cfg = cfg or load_wifi_ap_config(config_path)
    st = st or get_wifi_status(cfg)
    trig = int(round(float(cfg.get('offline_trigger_s', 90.0))))
    port = int(cfg.get('portal_port', 8088))
    ap_ip = st.get('ap_ip') or cfg.get('ap_ip') or DEFAULT_AP_IP
    ap_ssid = st.get('ap_ssid') or cfg.get('ap_ssid')
    ap_pass = st.get('ap_password') or cfg.get('ap_password') or DEFAULT_AP_PASS
    mode_zh = (
        '📡 热点模式运行中（离线配网可用）' if st.get('ap_active')
        else (f"🟢 已联网（{st.get('mode')} · {st.get('ssid') or '-'} · IP {st.get('ip') or '-'}），热点自动待命中"
              if st.get('online')
              else f'🔴 当前离线（持续 {trig} 秒未连网将自动拉起热点）')
    )
    return '\n'.join([
        '============================================================',
        '  Babycare 离线自动配网 & 换环境操作指南',
        '============================================================',
        f'  当前网络状态 : {mode_zh}',
        f'  自动触发机制 : babycare-wifi-ap 守护进程常驻；同时无网线且无可用 Wi-Fi',
        f'                 持续 {trig} 秒后自动拉起局域网 WPA2 热点（已联网时静默待命）',
        '------------------------------------------------------------',
        f'  离线热点名称 : {ap_ssid}',
        f'  热点 WPA2密码: {ap_pass}',
        f'  固定配网地址 : http://{ap_ip}:{port}/wifi',
        f'  纯离线看护页 : http://{ap_ip}:{port}/',
        '------------------------------------------------------------',
        '  【无网 / 搬到月子中心 / 新家怎么操作？】',
        f'  方式 A（无屏，手机直连）:',
        f'    1. 板卡通电开机，等待约 {trig} 秒（无已知 Wi-Fi 时自动开热点）',
        f'    2. 手机 Wi-Fi 搜并连接 "{ap_ssid}"，输入密码 "{ap_pass}"',
        f'    3. 手机浏览器输入固定地址 http://{ap_ip}:{port}/wifi 选新 Wi-Fi 输密码',
        '       (若密码填错自动回退热点，永不失联；现场无路由器也可直接打开 :8088/ 离线看护)',
        '  方式 B（带 3.5 寸 SPI 触控屏）:',
        '    • 断网开热点时屏幕顶部会自动弹出热点名与密码提示条；',
        '    • 也可直接点底栏「⚙️ 配置/硬件 → 📶 Wi-Fi配网」用屏幕软键盘连新 Wi-Fi，无需手机！',
        '------------------------------------------------------------',
        '  【如何自定义热点名 / 密码 / 触发秒数？】',
        f'    sudo nano {config_path}',
        '    # 可改 ap_ssid / ap_password(>=8位) / offline_trigger_s(默认90)',
        '    sudo systemctl restart babycare-wifi-ap',
        '  【常用排查命令】',
        '    babycare-wifi guide         # 查看本配网指引卡（含热点密码）',
        '    babycare-wifi status        # 输出 JSON 状态（供脚本调用）',
        '    sudo babycare-wifi ap-start # 立即手动开启离线热点',
        '    sudo babycare-wifi ap-stop  # 关闭热点并重连已保存 Wi-Fi',
        '============================================================',
    ])


def main(argv=None):
    p = argparse.ArgumentParser(description='Babycare offline Wi-Fi & AP hotspot manager')
    p.add_argument('cmd', choices=['guide', 'status', 'scan', 'ap-start', 'ap-stop', 'connect', 'watchdog'])
    p.add_argument('--ssid', default='')
    p.add_argument('--password', default='')
    p.add_argument('--no-fallback', action='store_true')
    p.add_argument('--interval', type=float, default=15.0)
    p.add_argument('--config', default=None)
    a = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(levelname)s %(message)s')
    cfg = load_wifi_ap_config(a.config)

    if a.cmd == 'guide':
        print(format_wifi_guide(cfg, config_path=a.config or DEFAULT_AP_CONFIG))
        return 0
    if a.cmd == 'status':
        print(json.dumps(get_wifi_status(cfg), ensure_ascii=False))
        return 0
    if a.cmd == 'scan':
        print(json.dumps(scan_wifi(cfg), ensure_ascii=False))
        return 0
    if a.cmd == 'ap-start':
        res = start_hotspot(cfg)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get('ok') else 1
    if a.cmd == 'ap-stop':
        res = stop_hotspot(cfg)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get('ok') else 1
    if a.cmd == 'connect':
        res = connect_wifi(a.ssid, a.password, cfg=cfg, fallback_ap=not a.no_fallback)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get('ok') else 1
    if a.cmd == 'watchdog':
        _rpc_srv = start_rpc_server(cfg=cfg)
        wd = OfflineAPWatchdog(cfg)
        log.info('Babycare Offline Wi-Fi AP watchdog + RPC socket started (iface=%s, ap=%s, trigger=%ss)',
                 cfg['iface'], cfg['ap_ssid'], cfg['offline_trigger_s'])
        while True:
            try:
                wd.tick()
            except Exception:
                log.exception('watchdog tick error')
            time.sleep(max(5.0, a.interval))


if __name__ == '__main__':
    sys.exit(main())
