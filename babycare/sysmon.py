"""Board hardware telemetry & developer log center for Babycare (stdlib-only).

Reads Linux ``/sys`` & ``/proc`` metrics directly (thermal zones, CPU delta %,
load average, RAM/swap, active NIC RX/TX live bandwidth + Wi-Fi RSSI, disk usage,
uptime, and per-service systemd RSS/restarts) with zero third-party deps and
safe fallback when running unit tests on non-Linux hosts.

Also provides a strictly whitelisted, secret-redacted ``journalctl`` reader for
post-mortem developer diagnostics on LAN ``:8088``.
"""
import glob
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import threading
import time

LOG_UNITS = {
    'all': [
        'babycare-gate', 'babycare-audio', 'babycare-go2rtc', 'babycare-continuous',
        'babycare-alerts', 'babycare-ipc-watchdog', 'babycare-portal',
        'babycare-panel', 'babycare-retention', 'babycare-daily-digest',
    ],
    'gate': ['babycare-gate'],
    'continuous': ['babycare-continuous'],
    'audio': ['babycare-audio'],
    'go2rtc': ['babycare-go2rtc'],
    'alerts': ['babycare-alerts'],
    'watchdog': ['babycare-ipc-watchdog'],
    'portal': ['babycare-portal'],
    'panel': ['babycare-panel'],
    'retention': ['babycare-retention'],
    'digest': ['babycare-daily-digest'],
}

MONITORED_SERVICES = (
    'babycare-go2rtc.service',
    'babycare-audio.service',
    'babycare-gate.service',
    'babycare-continuous.service',
    'babycare-portal.service',
    'babycare-panel.service',
    'babycare-alerts.service',
    'babycare-ipc-watchdog.timer',
    'babycare-retention.timer',
    'babycare-daily-digest.timer',
)

_SECRET_PATTERNS = (
    (re.compile(r'(rtsp://)([^@\s/]+)@', re.I), r'\1***@'),
    (re.compile(r'\bsk-[A-Za-z0-9_-]{8,}\b'), 'sk-***'),
    (re.compile(r'(hook/)[A-Za-z0-9_-]{8,}', re.I), r'\1***'),
    (re.compile(r'(Authorization:\s*Bearer\s+)\S+', re.I), r'\1***'),
    (re.compile(r'(password["\']?\s*[:=]\s*["\']?)[^"\'\s,}]+', re.I), r'\1***'),
)

_ERR_RE = re.compile(r'\b(ERR|ERROR|CRIT|CRITICAL|FATAL|Traceback|Exception|Failed)\b', re.I)
_WARN_RE = re.compile(r'\b(WRN|WARN|WARNING|ERR|ERROR|CRIT|CRITICAL|FATAL|Traceback|Exception|Failed|timeout|broken pipe)\b', re.I)


def redact_secrets(text):
    """Mask RTSP credentials, API keys, webhook tokens, and passwords in log lines."""
    out = str(text or '')
    for rx, rep in _SECRET_PATTERNS:
        out = rx.sub(rep, out)
    return out


def _read_text(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read()
    except OSError:
        return ''


def _fmt_uptime(sec):
    s = max(0, int(sec))
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    if d:
        return f'{d}天 {h}小时 {m}分'
    if h:
        return f'{h}小时 {m}分'
    return f'{m}分'


def _read_pvt_bpu_temp(hwmon_root='/sys/class/hwmon'):
    """Read RDK X5 PVT BPU temperature sensor (hwmon/pvt temp2_input) if present."""
    for h in sorted(glob.glob(os.path.join(hwmon_root, 'hwmon*'))):
        if _read_text(os.path.join(h, 'name')).strip().lower() == 'pvt':
            raw = _read_text(os.path.join(h, 'temp2_input')).strip()
            try:
                v = float(raw)
                return round(v / 1000.0 if abs(v) > 200 else v, 1)
            except ValueError:
                continue
    return None


def read_thermals(thermal_root='/sys/class/thermal', hwmon_root='/sys/class/hwmon'):
    zones = {}
    for z in sorted(glob.glob(os.path.join(thermal_root, 'thermal_zone*'))):
        ztype = _read_text(os.path.join(z, 'type')).strip() or os.path.basename(z)
        raw = _read_text(os.path.join(z, 'temp')).strip()
        try:
            c = round(float(raw) / 1000.0 if abs(float(raw)) > 200 else float(raw), 1)
            zones[ztype] = c
        except ValueError:
            continue
    bpu_c = next((v for k, v in zones.items() if 'bpu' in k.lower()), None)
    if bpu_c is None:
        bpu_c = _read_pvt_bpu_temp(hwmon_root)
        if bpu_c is not None:
            zones['thermal-bpu'] = bpu_c
    vals = list(zones.values())
    max_c = max(vals) if vals else None
    cpu_c = next((v for k, v in zones.items() if 'cpu' in k.lower() or 'soc' in k.lower()), max_c)
    ddr_c = next((v for k, v in zones.items() if 'ddr' in k.lower()), None)
    status = 'unknown' if max_c is None else ('hot' if max_c >= 78.0 else 'warm' if max_c >= 68.0 else 'ok')
    return {'cpu_c': cpu_c, 'ddr_c': ddr_c, 'bpu_c': bpu_c, 'max_c': max_c, 'status': status, 'zones': zones}


def read_bpu_info(bpu_root='/sys/devices/system/bpu', hwmon_root='/sys/class/hwmon', uptime_s=None):
    """Read RDK/Horizon BPU utilization, frequency, active users, and recent fc_time latency."""
    if not os.path.isdir(bpu_root):
        return {
            'available': False, 'cores': 0, 'pct': None, 'ratio_pct': None,
            'duty_pct': None, 'cur_freq_mhz': None, 'max_freq_mhz': None,
            'governor': None, 'active_users': 0, 'last_infer_ms': None,
            'avg_infer_ms': None, 'temp_c': None,
        }

    core_dirs = sorted(glob.glob(os.path.join(bpu_root, 'bpu[0-9]*')))
    core_num_raw = _read_text(os.path.join(bpu_root, 'core_num')).strip()
    cores = int(core_num_raw) if core_num_raw.isdigit() else len(core_dirs)

    ratios = []
    for cd in core_dirs:
        r_raw = _read_text(os.path.join(cd, 'ratio')).strip()
        try:
            ratios.append(int(float(r_raw)))
        except ValueError:
            pass
    if not ratios:
        r_raw = _read_text(os.path.join(bpu_root, 'ratio')).strip()
        try:
            ratios.append(int(float(r_raw)))
        except ValueError:
            pass
    ratio_pct = max(ratios) if ratios else 0

    cur_mhz = max_mhz = None
    governor = None
    for cd in core_dirs:
        df_dirs = sorted(glob.glob(os.path.join(cd, 'devfreq', '*')))
        if not df_dirs:
            continue
        df = df_dirs[0]
        cf = _read_text(os.path.join(df, 'cur_freq')).strip()
        mf = _read_text(os.path.join(df, 'max_freq')).strip()
        gv = _read_text(os.path.join(df, 'governor')).strip()
        try:
            if cf:
                cur_mhz = int(round(float(cf) / 1e6)) if float(cf) > 1e5 else int(round(float(cf)))
        except ValueError:
            pass
        try:
            if mf:
                max_mhz = int(round(float(mf) / 1e6)) if float(mf) > 1e5 else int(round(float(mf)))
        except ValueError:
            pass
        if gv:
            governor = gv
        break

    # Count active BPU client handles (lines like: "1138688\t0")
    users_txt = ''
    if core_dirs:
        users_txt = _read_text(os.path.join(core_dirs[0], 'users'))
    if not users_txt:
        users_txt = _read_text(os.path.join(bpu_root, 'users'))
    active_users = len(re.findall(r'^\s*\d+\s+\d+', users_txt, re.M))

    # Parse recent hardware fc_time records to smooth periodic burst inference (e.g. 0.5 Hz YOLO/FaceID)
    last_infer_ms = avg_infer_ms = duty_pct = None
    if core_dirs:
        fc_txt = _read_text(os.path.join(core_dirs[0], 'fc_time'))
        entries = []
        for ln in fc_txt.splitlines():
            m = re.match(r'^\s*\d+\s+\S+\s+\S+\s+\d+\s+(\d+)\s+(\d+)\s+(\d+)us\s*$', ln)
            if m:
                entries.append((int(m.group(1)), int(m.group(2)), int(m.group(3))))
        if entries:
            tail = entries[-12:]
            last_infer_ms = round(tail[-1][2] / 1000.0, 1)
            avg_infer_ms = round(sum(e[2] for e in tail) / len(tail) / 1000.0, 1)
            latest_e_ms = tail[-1][1]
            # Check freshness against board uptime (ms) when available
            fresh = True
            if uptime_s is not None and uptime_s > 0:
                uptime_ms = uptime_s * 1000.0
                if abs(uptime_ms - latest_e_ms) > 15000.0:
                    fresh = False
            if fresh:
                span_ms = max(1000.0, float(tail[-1][1] - tail[0][0]))
                busy_ms = sum(e[2] for e in tail) / 1000.0
                duty_pct = round(min(100.0, busy_ms * 100.0 / span_ms), 1)
            else:
                duty_pct = 0.0

    effective_pct = round(max(float(ratio_pct), float(duty_pct or 0.0)), 1)
    return {
        'available': True,
        'cores': cores,
        'pct': effective_pct,
        'ratio_pct': ratio_pct,
        'duty_pct': duty_pct,
        'cur_freq_mhz': cur_mhz,
        'max_freq_mhz': max_mhz,
        'governor': governor,
        'active_users': active_users,
        'last_infer_ms': last_infer_ms,
        'avg_infer_ms': avg_infer_ms,
        'temp_c': _read_pvt_bpu_temp(hwmon_root),
    }


def read_meminfo():
    txt = _read_text('/proc/meminfo')
    vals = {}
    for line in txt.splitlines():
        m = re.match(r'^(\w+):\s+(\d+)\s+kB', line)
        if m:
            vals[m.group(1)] = int(m.group(2))
    total_kb = vals.get('MemTotal', 0)
    avail_kb = vals.get('MemAvailable', vals.get('MemFree', 0))
    if not total_kb:
        return None
    used_kb = max(0, total_kb - avail_kb)
    swap_tot = vals.get('SwapTotal', 0)
    swap_used = max(0, swap_tot - vals.get('SwapFree', 0))
    return {
        'total_mib': round(total_kb / 1024.0, 1),
        'used_mib': round(used_kb / 1024.0, 1),
        'avail_mib': round(avail_kb / 1024.0, 1),
        'used_pct': round(used_kb * 100.0 / total_kb, 1),
        'swap_used_mib': round(swap_used / 1024.0, 1),
    }


def _read_cpu_totals():
    first = _read_text('/proc/stat').splitlines()
    if not first or not first[0].startswith('cpu '):
        return None
    parts = [int(x) for x in first[0].split()[1:]]
    idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
    return idle, sum(parts)


def _read_net_dev():
    txt = _read_text('/proc/net/dev')
    stats = {}
    for line in txt.splitlines()[2:]:
        if ':' not in line:
            continue
        iface, rest = line.split(':', 1)
        iface = iface.strip()
        if iface == 'lo' or iface.startswith(('veth', 'docker', 'br-')):
            continue
        cols = rest.split()
        if len(cols) >= 9:
            stats[iface] = (int(cols[0]), int(cols[8]))  # rx_bytes, tx_bytes
    return stats


def read_lan_ip():
    """Return primary LAN IPv4 address without sending packets."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(('10.255.255.255', 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith('127.'):
                return ip
        finally:
            s.close()
    except OSError:
        pass
    return '127.0.0.1'


def read_wifi_signal():
    txt = _read_text('/proc/net/wireless')
    for line in txt.splitlines()[2:]:
        if ':' not in line:
            continue
        iface, rest = line.split(':', 1)
        cols = rest.split()
        if len(cols) >= 3:
            try:
                qual = float(cols[1].rstrip('.'))
                rssi = float(cols[2].rstrip('.'))
                return {'iface': iface.strip(), 'quality': int(round(qual)), 'rssi_dbm': int(round(rssi))}
            except ValueError:
                continue
    return None


def _dir_usage(path, ext=None):
    total_b, count = 0, 0
    try:
        with os.scandir(path) as it:
            for e in it:
                if not e.is_file(follow_symlinks=False):
                    continue
                if ext and not e.name.endswith(ext):
                    continue
                try:
                    total_b += e.stat(follow_symlinks=False).st_size
                    count += 1
                except OSError:
                    pass
    except OSError:
        pass
    return total_b, count


def fmt_bytes(n):
    v = float(max(0, n or 0))
    for unit in ('B', 'KB', 'MB', 'GiB', 'TiB'):
        if v < 1024.0 or unit == 'TiB':
            return f'{v:.1f} {unit}' if unit not in ('B', 'KB') else f'{int(round(v))} {unit}'
        v /= 1024.0
    return f'{v:.1f} TiB'


def read_storage_breakdown(data_root, shm_root='/dev/shm/babycare'):
    root = Path(data_root)
    cont_b, cont_n = _dir_usage(root / 'continuous', '.mp4')
    clip_b, clip_n = _dir_usage(root / 'clips', '.mp4')
    snap_b, snap_n = _dir_usage(root / 'snapshots', '.jpg')
    log_b, _ = _dir_usage(root / 'logs')
    db_b = 0
    try:
        db_b = (root / 'babycare.sqlite').stat().st_size
    except OSError:
        pass
    shm_v, _ = _dir_usage(Path(shm_root) / 'video')
    shm_a, _ = _dir_usage(Path(shm_root) / 'audio')
    data_b = cont_b + clip_b + snap_b + log_b + db_b
    return {
        'data_bytes': data_b,
        'data_human': fmt_bytes(data_b),
        'continuous_count': cont_n,
        'continuous_human': fmt_bytes(cont_b),
        'clips_count': clip_n,
        'clips_human': fmt_bytes(clip_b),
        'snapshots_count': snap_n,
        'snapshots_human': fmt_bytes(snap_b),
        'shm_ring_human': fmt_bytes(shm_v + shm_a),
    }


def read_disk_info(path):
    try:
        du = shutil.disk_usage(path)
        return {
            'path': str(path),
            'total_gib': round(du.total / (1024 ** 3), 1),
            'used_gib': round(du.used / (1024 ** 3), 1),
            'used_mib': round(du.used / (1024 ** 2), 1),
            'used_human': fmt_bytes(du.used),
            'free_gib': round(du.free / (1024 ** 3), 1),
            'used_pct': round(du.used * 100.0 / du.total, 2) if du.total else 0.0,
            'low_space': du.free < 50 * (1024 ** 3),
        }
    except OSError:
        return None


def read_services_summary():
    if not shutil.which('systemctl'):
        return []
    out = []
    for unit in MONITORED_SERVICES:
        try:
            r = subprocess.run(
                ['systemctl', 'show', unit, '-p', 'ActiveState,MainPID,MemoryCurrent,NRestarts'],
                capture_output=True, text=True, timeout=1.5,
            )
            kv = {}
            for line in (r.stdout or '').splitlines():
                if '=' in line:
                    k, v = line.split('=', 1)
                    kv[k] = v.strip()
            mem_raw = kv.get('MemoryCurrent', '')
            rss_mib = None
            if mem_raw.isdigit():
                val = int(mem_raw)
                if 0 < val < (1 << 50):
                    rss_mib = round(val / (1024 * 1024), 1)
            restarts = int(kv['NRestarts']) if kv.get('NRestarts', '').isdigit() else 0
            out.append({
                'unit': unit.replace('.service', ''),
                'active': kv.get('ActiveState') == 'active',
                'state': kv.get('ActiveState', 'unknown'),
                'pid': int(kv['MainPID']) if kv.get('MainPID', '').isdigit() else 0,
                'rss_mib': rss_mib,
                'restarts': restarts,
            })
        except (OSError, subprocess.SubprocessError):
            continue
    return out


class BoardMonitor:
    """Thread-safe hardware telemetry sampler with delta CPU% and NIC bandwidth."""

    def __init__(self, data_root='/mnt/babycare-data/babycare/gate-clips', cache_s=2.0):
        self.data_root = Path(data_root)
        self.cache_s = float(cache_s)
        self._lock = threading.Lock()
        self._prev_cpu = _read_cpu_totals()
        self._prev_net = _read_net_dev()
        self._prev_ts = time.monotonic()
        self._last_sample = None
        self._last_sample_ts = 0.0

    def sample(self):
        now_m = time.monotonic()
        with self._lock:
            if self._last_sample is not None and (now_m - self._last_sample_ts) < self.cache_s:
                return self._last_sample

            dt = max(0.2, now_m - self._prev_ts)
            # CPU %
            cpu_pct = None
            cur_cpu = _read_cpu_totals()
            if cur_cpu and self._prev_cpu:
                d_idle = cur_cpu[0] - self._prev_cpu[0]
                d_tot = cur_cpu[1] - self._prev_cpu[1]
                if d_tot > 0:
                    cpu_pct = round(max(0.0, min(100.0, (1.0 - d_idle / d_tot) * 100.0)), 1)
            self._prev_cpu = cur_cpu

            # Load average
            load_avg = None
            la_txt = _read_text('/proc/loadavg').split()
            if len(la_txt) >= 3:
                try:
                    load_avg = [float(la_txt[0]), float(la_txt[1]), float(la_txt[2])]
                except ValueError:
                    load_avg = None

            # Network delta throughput
            cur_net = _read_net_dev()
            net_info = None
            if cur_net:
                # Prefer wlan0 / eth0 or highest-traffic interface
                pref = next((k for k in ('wlan0', 'eth0') if k in cur_net), None)
                iface = pref or max(cur_net.keys(), key=lambda k: cur_net[k][0] + cur_net[k][1])
                rx, tx = cur_net[iface]
                prx, ptx = self._prev_net.get(iface, (rx, tx))
                rx_bps = max(0.0, (rx - prx) / dt)
                tx_bps = max(0.0, (tx - ptx) / dt)
                net_info = {
                    'iface': iface,
                    'rx_kbps': round(rx_bps / 1024.0, 1),
                    'tx_kbps': round(tx_bps / 1024.0, 1),
                    'rx_mbps': round(rx_bps * 8.0 / 1e6, 2),
                    'tx_mbps': round(tx_bps * 8.0 / 1e6, 2),
                    'rx_total_gib': round(rx / (1024 ** 3), 2),
                    'tx_total_gib': round(tx / (1024 ** 3), 2),
                    'wifi': read_wifi_signal(),
                }
            self._prev_net = cur_net
            self._prev_ts = now_m

            # Uptime
            up_txt = _read_text('/proc/uptime').split()
            uptime_s = float(up_txt[0]) if up_txt else None

            res = {
                'ts': time.time(),
                'lan_ip': read_lan_ip(),
                'thermal': read_thermals(),
                'cpu': {
                    'pct': cpu_pct,
                    'cores': os.cpu_count() or 1,
                    'load_avg': load_avg,
                },
                'bpu': read_bpu_info(uptime_s=uptime_s),
                'memory': read_meminfo(),
                'network': net_info,
                'disks': {
                    'data': read_disk_info(self.data_root),
                    'root': read_disk_info('/'),
                    'breakdown': read_storage_breakdown(self.data_root),
                },
                'uptime_s': round(uptime_s, 1) if uptime_s is not None else None,
                'uptime_human': _fmt_uptime(uptime_s) if uptime_s is not None else '-',
                'services': read_services_summary(),
            }
            self._last_sample = res
            self._last_sample_ts = now_m
            return res


def read_dev_logs(unit='all', level='all', lines=150, query='', since='24h ago', runner=None):
    """Fetch whitelisted, secret-redacted systemd journal logs for developer diagnostics."""
    unit_key = unit if unit in LOG_UNITS else 'all'
    limit = max(10, min(int(lines or 150), 500))
    level_key = level if level in ('all', 'warn', 'err') else 'all'
    since_safe = since if re.fullmatch(r'[0-9A-Za-z :_-]{1,32}', str(since or '')) else '24h ago'

    if runner is None and not shutil.which('journalctl'):
        return {
            'ok': True, 'unit': unit_key, 'level': level_key, 'count': 0,
            'lines': [], 'note': 'journalctl unavailable on this host',
        }

    cmd = ['journalctl', '--no-pager', '-o', 'short-iso', '-n', str(min(limit * 3, 1200)), '--since', since_safe]
    for u in LOG_UNITS[unit_key]:
        cmd.extend(['-u', u])

    try:
        if runner is not None:
            raw_out = runner(cmd)
        else:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=4.0)
            raw_out = p.stdout or p.stderr or ''
    except (OSError, subprocess.SubprocessError) as e:
        return {'ok': False, 'unit': unit_key, 'level': level_key, 'count': 0, 'lines': [], 'error': str(e)}

    q_low = (query or '').strip().lower()
    entries = []
    for raw_line in raw_out.splitlines():
        line = redact_secrets(raw_line).strip()
        if not line or line.startswith('-- '):
            continue
        if level_key == 'err' and not _ERR_RE.search(line):
            continue
        if level_key == 'warn' and not _WARN_RE.search(line):
            continue
        if q_low and q_low not in line.lower():
            continue
        sev = 'err' if _ERR_RE.search(line) else ('warn' if _WARN_RE.search(line) else 'info')
        entries.append({'sev': sev, 'text': line})

    trimmed = entries[-limit:]
    return {
        'ok': True,
        'unit': unit_key,
        'level': level_key,
        'count': len(trimmed),
        'total_matched': len(entries),
        'lines': trimmed,
    }
