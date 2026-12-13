"""Portable scene profiles for moving Babycare across rooms (home <-> maternity center).

Each named profile (e.g. ``home_bedroom``, ``maternity_center``) stores its own
camera source (including IPC hardware MAC for DHCP IP auto-discovery), bed
``sleep_roi``, and low-light parameters. Switching locations preserves old
profiles untouched.

Also provides ``CameraShiftDetector`` to detect when a tripod/portable camera
has been bumped or relocated so parents are alerted to re-draw ``sleep_roi``.
"""
import json
import os
import re
import subprocess
import time

import numpy as np

PROFILE_NAME_RE = re.compile(r'^[a-zA-Z0-9_-]{1,48}$')
MAC_RE = re.compile(r'^[0-9a-f]{2}(:[0-9a-f]{2}){5}$')


def normalize_mac(mac):
    if not mac:
        return None
    cleaned = mac.strip().lower().replace('-', ':')
    return cleaned if MAC_RE.fullmatch(cleaned) else None


def parse_arp_table(text):
    """Parse Linux ``/proc/net/arp`` or ``ip neigh`` output into {mac: ip}."""
    mapping = {}
    for line in (text or '').splitlines():
        parts = line.split()
        if not parts:
            continue
        # /proc/net/arp: IP HW_type Flags MAC Mask Device
        if len(parts) >= 4 and MAC_RE.fullmatch(parts[3].lower()):
            mac = parts[3].lower()
            if mac != '00:00:00:00:00:00':
                mapping[mac] = parts[0]
            continue
        # ip neigh: IP dev DEV lladdr MAC STATE
        if 'lladdr' in parts:
            idx = parts.index('lladdr')
            if idx + 1 < len(parts):
                mac = parts[idx + 1].lower()
                if MAC_RE.fullmatch(mac) and mac != '00:00:00:00:00:00':
                    mapping[mac] = parts[0]
    return mapping


def discover_ip_by_mac(mac, arp_text=None):
    """Resolve current LAN IP of a portable IPC from its hardware MAC address."""
    target = normalize_mac(mac)
    if not target:
        return None
    if arp_text is not None:
        return parse_arp_table(arp_text).get(target)
    try:
        with open('/proc/net/arp', encoding='utf-8') as f:
            found = parse_arp_table(f.read()).get(target)
            if found:
                return found
    except OSError:
        pass
    try:
        r = subprocess.run(['ip', 'neigh'], capture_output=True, text=True, timeout=3)
        if r.returncode == 0:
            return parse_arp_table(r.stdout).get(target)
    except (OSError, subprocess.SubprocessError):
        pass
    return None


class SceneProfileStore:
    """File-backed store under ``<etc_dir>/profiles/<name>.json``."""

    def __init__(self, etc_dir='/etc/babycare'):
        self.etc_dir = etc_dir
        self.profiles_dir = os.path.join(etc_dir, 'profiles')
        self.active_path = os.path.join(etc_dir, 'active-profile.json')

    def _path(self, name):
        if not PROFILE_NAME_RE.fullmatch(name or ''):
            raise ValueError(f'Invalid profile name: {name!r}')
        return os.path.join(self.profiles_dir, f'{name}.json')

    def list_profiles(self):
        if not os.path.isdir(self.profiles_dir):
            return []
        names = []
        for fn in sorted(os.listdir(self.profiles_dir)):
            if fn.endswith('.json'):
                names.append(fn[:-5])
        return names

    def get(self, name):
        with open(self._path(name), encoding='utf-8') as f:
            return json.load(f)

    def save(self, name, data):
        os.makedirs(self.profiles_dir, exist_ok=True)
        payload = dict(data)
        payload['name'] = name
        payload['updated_ts'] = time.time()
        if payload.get('ipc_mac'):
            payload['ipc_mac'] = normalize_mac(payload['ipc_mac'])
        path = self._path(name)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return payload

    def active_name(self):
        try:
            with open(self.active_path, encoding='utf-8') as f:
                return json.load(f).get('active')
        except (OSError, json.JSONDecodeError, TypeError):
            return None

    def activate(self, name):
        profile = self.get(name)
        os.makedirs(self.etc_dir, exist_ok=True)
        tmp = self.active_path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'active': name, 'activated_ts': time.time()}, f, indent=2)
        os.replace(tmp, self.active_path)
        return profile


class CameraShiftDetector:
    """Detects sustained camera relocation / bump via low-res frame correlation.

    Meant to be fed only when the scene is EMPTY (no person blocking the view),
    or periodically on static background regions. Uses normalized zero-mean
    correlation so lighting/IR brightness shifts alone do not trigger false alarms.
    """

    def __init__(self, corr_threshold=0.72, required_hits=5, grid=(32, 18)):
        self.corr_threshold = float(corr_threshold)
        self.required_hits = int(required_hits)
        self.grid = grid
        self.reference = None
        self._low_hits = 0
        self.shifted = False

    def _thumb(self, frame_bgr):
        gray = frame_bgr.mean(axis=2).astype(np.float32) if frame_bgr.ndim == 3 else frame_bgr.astype(np.float32)
        h, w = gray.shape
        gh, gw = self.grid[1], self.grid[0]
        ys = np.linspace(0, h - 1, gh).astype(int)
        xs = np.linspace(0, w - 1, gw).astype(int)
        small = gray[np.ix_(ys, xs)]
        small = small - float(small.mean())
        norm = float(np.linalg.norm(small))
        return small / norm if norm > 1e-5 else None

    def set_reference(self, frame_bgr):
        t = self._thumb(frame_bgr)
        if t is not None:
            self.reference = t
            self._low_hits = 0
            self.shifted = False
        return t is not None

    def check(self, frame_bgr):
        """Return (shifted_bool, correlation_float_or_None)."""
        t = self._thumb(frame_bgr)
        if t is None:
            return self.shifted, None
        if self.reference is None:
            self.reference = t
            return False, 1.0
        corr = float(np.sum(self.reference * t))
        if corr < self.corr_threshold:
            self._low_hits += 1
            if self._low_hits >= self.required_hits:
                self.shifted = True
        else:
            self._low_hits = 0
            self.shifted = False
        return self.shifted, round(corr, 3)
