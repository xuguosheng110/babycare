#!/usr/bin/env python3
"""Ultra-fast Native GTK3 + Cairo 480x320 Touch Kiosk for Babycare RDK X5 SPI LCD.

Replaces heavy software-rendered WebKit2GTK (~257 MB RAM, ~150-250 ms/tap) with a
single-process native Cairo 2D canvas (~28 MB RAM, ~5-15 ms/frame):
  * Zero browser engine, zero multi-process IPC, zero emoji-font tofu boxes.
  * Instant touch-down (<button-press-event>) switching for nav tabs, sub-tabs,
    theme toggle, and Wi-Fi soft keyboard keys.
  * Localized dirty-rect invalidation (`queue_draw_area`) paired with 25 MHz
    16-bit tight-bbox SPI flush in `rdk-lcd35f` for ~15-30 ms press feedback.
  * Non-blocking background HTTP poller against local `http://127.0.0.1:8088/api/*`.
  * Sets `WM_WINDOW_ROLE=rdk-touch-direct` when fullscreen so `rdk-touch35f`
    delivers raw touch-down immediately while preserving XFCE desktop long-press.
"""
from datetime import datetime
import json
import math
import os
import re
import signal
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

KIOSK_SOCK = '/tmp/babycare-kiosk.sock'


def try_activate_existing():
    """If an existing Babycare Kiosk is running, bring it to front and return True."""
    if not os.path.exists(KIOSK_SOCK):
        return False
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(0.6)
        s.connect(KIOSK_SOCK)
        s.sendall(b'SHOW')
        s.close()
        return True
    except OSError:
        return False

import cairo
import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('Pango', '1.0')
gi.require_version('PangoCairo', '1.0')

from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo  # noqa: E402


# ---------------------------------------------------------------------------
# Color Palettes (Dark Night-Safe Default + Crisp Day Light)
# ---------------------------------------------------------------------------
def _hex(h):
    h = h.lstrip('#')
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)


THEMES = {
    'dark': {
        'bg': _hex('#090e14'), 'card': _hex('#131d28'), 'card2': _hex('#1b2838'),
        'ink': _hex('#f1f5f9'), 'muted': _hex('#94a8be'), 'line': _hex('#243447'),
        'teal': _hex('#2dd4bf'), 'teal_bg': (0.176, 0.831, 0.749, 0.17), 'teal_bd': (0.176, 0.831, 0.749, 0.48),
        'sky': _hex('#38bdf8'), 'sky_bg': (0.220, 0.741, 0.973, 0.17), 'sky_bd': (0.220, 0.741, 0.973, 0.46),
        'amber': _hex('#fbbf24'), 'amber_bg': (0.984, 0.749, 0.141, 0.18), 'amber_bd': (0.984, 0.749, 0.141, 0.50),
        'rose': _hex('#fb7185'), 'rose_bg': (0.984, 0.443, 0.522, 0.20), 'rose_bd': (0.984, 0.443, 0.522, 0.54),
        'indigo': _hex('#818cf8'), 'indigo_bg': (0.506, 0.549, 0.973, 0.19), 'indigo_bd': (0.506, 0.549, 0.973, 0.48),
        'sage': _hex('#34d399'), 'sage_bg': (0.204, 0.827, 0.600, 0.17), 'sage_bd': (0.204, 0.827, 0.600, 0.48),
        'plum': _hex('#c084fc'), 'plum_bg': (0.753, 0.518, 0.988, 0.17), 'plum_bd': (0.753, 0.518, 0.988, 0.48),
        'press_overlay': (1.0, 1.0, 1.0, 0.16),
        'term_bg': _hex('#070c12'), 'term_ink': _hex('#cbd5e1'),
        'toast_bg': (0.01, 0.024, 0.09, 0.96), 'toast_ink': _hex('#ffffff'),
    },
    'light': {
        'bg': _hex('#f4f2ec'), 'card': _hex('#ffffff'), 'card2': _hex('#efebe0'),
        'ink': _hex('#1c1917'), 'muted': _hex('#6b635c'), 'line': _hex('#dcd5c7'),
        'teal': _hex('#0d9488'), 'teal_bg': (0.051, 0.580, 0.533, 0.13), 'teal_bd': (0.051, 0.580, 0.533, 0.48),
        'sky': _hex('#0284c7'), 'sky_bg': (0.008, 0.518, 0.780, 0.12), 'sky_bd': (0.008, 0.518, 0.780, 0.44),
        'amber': _hex('#d97706'), 'amber_bg': (0.851, 0.467, 0.024, 0.14), 'amber_bd': (0.851, 0.467, 0.024, 0.50),
        'rose': _hex('#e11d48'), 'rose_bg': (0.882, 0.114, 0.282, 0.14), 'rose_bd': (0.882, 0.114, 0.282, 0.50),
        'indigo': _hex('#4f46e5'), 'indigo_bg': (0.310, 0.275, 0.898, 0.13), 'indigo_bd': (0.310, 0.275, 0.898, 0.45),
        'sage': _hex('#059669'), 'sage_bg': (0.020, 0.588, 0.412, 0.13), 'sage_bd': (0.020, 0.588, 0.412, 0.45),
        'plum': _hex('#7c3aed'), 'plum_bg': (0.486, 0.227, 0.929, 0.13), 'plum_bd': (0.486, 0.227, 0.929, 0.45),
        'press_overlay': (0.0, 0.0, 0.0, 0.10),
        'term_bg': _hex('#111827'), 'term_ink': _hex('#e5e7eb'),
        'toast_bg': (0.08, 0.11, 0.16, 0.96), 'toast_ink': _hex('#ffffff'),
    },
}

STATE_ZH = {
    'EMPTY': '暂不在床', 'STILL': '安静静置', 'ACTIVE': '活动',
    'ASLEEP': '安睡中', 'AWAKE': '清醒活动中', 'UNCERTAIN': '观察中',
    'NO_PERSON': '暂不在床', 'UNKNOWN': '守护监测中',
}
KIND_ZH = {
    'feed_bottle': '瓶喂', 'feed_breast': '亲喂', 'feed': '喂奶',
    'diaper_wet': '尿湿', 'diaper_dirty': '大便', 'diaper_both': '尿+便',
    'private': '私密时段', 'happy_moment': '开心瞬间', 'note': '备注',
    'holding_soothe': '抱哄', 'cry_soothe': '安抚',
}
EV_COL = {
    'cry': 'rose', 'sleep': 'indigo', 'care_log': 'sky',
    'caregiver': 'plum', 'sound': 'amber', 'clip': 'teal',
}
KB_LAYOUTS = [
    ['1234567890', 'qwertyuiop', 'asdfghjkl', 'zxcvbnm._-'],
    ['!@#$%^&*()', 'QWERTYUIOP', 'ASDFGHJKL', 'ZXCVBNM@+-'],
]
_EMOJI_RE = re.compile(r'[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]')


def strip_emoji(text):
    return re.sub(r'\s+', ' ', _EMOJI_RE.sub('', str(text or ''))).strip()


def fmt_t(ts):
    if not ts:
        return '--:--'
    try:
        return datetime.fromtimestamp(float(ts)).strftime('%H:%M')
    except Exception:
        return '--:--'


def fmt_dur(sec):
    if sec is None:
        return ''
    try:
        s = max(0, int(round(float(sec))))
    except Exception:
        return ''
    if s < 60:
        return f'{s}秒'
    m = s // 60
    if m < 60:
        return f'{m}分{s % 60}秒' if (m < 5 and s % 60) else f'{m}分'
    h, rm = m // 60, m % 60
    return f'{h}小时{rm}分' if rm else f'{h}小时'


def fmt_ago(ts, now_sec):
    if not ts:
        return None
    diff = max(0.0, float(now_sec or time.time()) - float(ts))
    if diff < 60:
        return '刚刚'
    m = int(diff // 60)
    if m < 60:
        return f'{m}分钟'
    h, rm = m // 60, m % 60
    return f'{h}小时{rm}分' if rm else f'{h}小时'


def describe_event(it):
    tp = it.get('type')
    if tp == 'cry':
        return f"哭声 {fmt_dur(it.get('duration_s'))}"
    if tp == 'sleep':
        st = STATE_ZH.get(it.get('state'), it.get('state') or '')
        return f"睡眠 → {st} {fmt_dur(it.get('duration_s'))}".strip()
    if tp == 'care_log':
        k = KIND_ZH.get(it.get('kind'), it.get('kind') or '')
        ml = f" {int(round(it['amount_ml']))}ml" if it.get('amount_ml') else ''
        note = strip_emoji(it.get('note'))
        return f'{k}{ml} {note}'.strip()
    if tp == 'caregiver':
        who = it.get('person_name') or '家人'
        act = '响应安抚' if it.get('kind') == 'cry_response' else '床边陪护'
        return f"{who} {act} {fmt_dur(it.get('duration_s'))}".strip()
    if tp == 'sound':
        a = strip_emoji(it.get('zh') or it.get('scene'))
        b = strip_emoji(it.get('top_zh') or it.get('top_label'))
        return f'{a} · {b}' if b else a
    if tp == 'clip':
        pin = ' [已收藏]' if it.get('pinned') else ''
        return f"事件录像 {fmt_dur(it.get('duration_s'))}{pin}"
    return str(tp or '')


# ---------------------------------------------------------------------------
# Lightweight Local HTTP Client (Zero-Block Background Worker)
# ---------------------------------------------------------------------------
class LocalApiClient:
    def __init__(self, base_url):
        u = urllib.parse.urlsplit(base_url or 'http://127.0.0.1:8088/kiosk')
        self.base = f'{u.scheme}://{u.netloc}'

    def get_json(self, path, timeout=3.0):
        req = urllib.request.Request(self.base + path, method='GET')
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode('utf-8'))

    def post_json(self, path, body=None, timeout=5.0):
        data = json.dumps(body if body is not None else {}).encode('utf-8')
        req = urllib.request.Request(
            self.base + path,
            data=data,
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode('utf-8'))

    def delete_json(self, path, timeout=3.0):
        req = urllib.request.Request(self.base + path, method='DELETE')
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode('utf-8')
            return json.loads(raw) if raw else {'ok': True}


# ---------------------------------------------------------------------------
# Crisp Cairo Drawing Primitives & Vector Icons (0..24 coordinate box)
# ---------------------------------------------------------------------------
def set_col(cr, col, alpha=None):
    if len(col) == 4:
        cr.set_source_rgba(col[0], col[1], col[2], col[3] if alpha is None else alpha)
    else:
        cr.set_source_rgba(col[0], col[1], col[2], 1.0 if alpha is None else alpha)


def rrect(cr, x, y, w, h, r):
    r = min(r, w / 2.0, h / 2.0)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.close_path()


def draw_icon(cr, name, x, y, size, col):
    """Draw a crisp 24x24-normalized Lucide-style stroke vector icon."""
    cr.save()
    cr.new_path()
    cr.translate(x, y)
    s = size / 24.0
    cr.scale(s, s)
    set_col(cr, col)
    cr.set_line_width(2.2)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)

    if name == 'baby':
        cr.arc(12, 12, 8.8, 0, 2 * math.pi)
        cr.stroke()
        cr.arc(9.2, 11.2, 0.9, 0, 2 * math.pi)
        cr.fill()
        cr.arc(14.8, 11.2, 0.9, 0, 2 * math.pi)
        cr.fill()
        cr.arc(12, 13.4, 3.2, 0.22 * math.pi, 0.78 * math.pi)
        cr.stroke()
        cr.move_to(11.5, 3.2)
        cr.curve_to(10.5, 5.5, 13.0, 6.2, 13.5, 5.2)
        cr.stroke()
    elif name == 'moon':
        cr.move_to(19.5, 13.5)
        cr.arc(12.2, 12.2, 8.2, 0.16 * math.pi, 1.56 * math.pi)
        cr.curve_to(10.2, 9.2, 14.2, 13.8, 19.5, 13.5)
        cr.close_path()
        cr.stroke()
    elif name == 'sun':
        cr.arc(12, 12, 4.0, 0, 2 * math.pi)
        cr.stroke()
        for a in range(0, 360, 45):
            rad = math.radians(a)
            cr.move_to(12 + 6.8 * math.cos(rad), 12 + 6.8 * math.sin(rad))
            cr.line_to(12 + 9.4 * math.cos(rad), 12 + 9.4 * math.sin(rad))
        cr.stroke()
    elif name == 'eye':
        cr.move_to(2.5, 12)
        cr.curve_to(6.2, 6.2, 17.8, 6.2, 21.5, 12)
        cr.curve_to(17.8, 17.8, 6.2, 17.8, 2.5, 12)
        cr.close_path()
        cr.stroke()
        cr.arc(12, 12, 3.0, 0, 2 * math.pi)
        cr.stroke()
    elif name == 'cry':
        cr.arc(12, 12, 8.8, 0, 2 * math.pi)
        cr.stroke()
        cr.arc(9.2, 10.2, 0.9, 0, 2 * math.pi)
        cr.fill()
        cr.arc(14.8, 10.2, 0.9, 0, 2 * math.pi)
        cr.fill()
        cr.move_to(9.0, 16.5)
        cr.curve_to(10.6, 14.5, 13.4, 14.5, 15.0, 16.5)
        cr.move_to(7.8, 12.5)
        cr.line_to(7.8, 15.2)
        cr.move_to(16.2, 12.5)
        cr.line_to(16.2, 15.2)
        cr.stroke()
    elif name == 'crib':
        cr.move_to(3, 6.5); cr.line_to(3, 18.5)
        cr.move_to(21, 6.5); cr.line_to(21, 18.5)
        cr.move_to(3, 10); cr.line_to(21, 10)
        cr.move_to(3, 15); cr.line_to(21, 15)
        for bx in (7.5, 12, 16.5):
            cr.move_to(bx, 10); cr.line_to(bx, 15)
        cr.stroke()
    elif name == 'bottle':
        cr.move_to(10, 2.5); cr.line_to(14, 2.5); cr.line_to(14, 5.5)
        cr.line_to(16.2, 7.5); cr.line_to(16.2, 19.5)
        cr.arc(14.2, 19.5, 2.0, 0, math.pi / 2)
        cr.line_to(9.8, 21.5)
        cr.arc(9.8, 19.5, 2.0, math.pi / 2, math.pi)
        cr.line_to(7.8, 7.5); cr.line_to(10, 5.5); cr.close_path()
        cr.stroke()
        cr.move_to(8.0, 11.2); cr.line_to(16.0, 11.2)
        cr.move_to(10.0, 15.0); cr.line_to(13.2, 15.0)
        cr.stroke()
    elif name == 'heart':
        cr.move_to(12, 20.2)
        cr.curve_to(4.2, 15.2, 2.5, 9.5, 6.2, 6.0)
        cr.curve_to(8.8, 3.8, 11.2, 5.5, 12, 7.4)
        cr.curve_to(12.8, 5.5, 15.2, 3.8, 17.8, 6.0)
        cr.curve_to(21.5, 9.5, 19.8, 15.2, 12, 20.2)
        cr.close_path()
        cr.stroke()
    elif name == 'drop':
        cr.move_to(12, 3.0)
        cr.curve_to(16.8, 8.8, 18.2, 12.2, 18.2, 14.8)
        cr.arc(12, 14.8, 6.2, 0, math.pi)
        cr.curve_to(5.8, 12.2, 7.2, 8.8, 12, 3.0)
        cr.close_path()
        cr.stroke()
    elif name == 'diaper':
        cr.move_to(4, 6.5); cr.line_to(20, 6.5); cr.line_to(20, 11.0)
        cr.arc(12, 11.0, 8.0, 0, math.pi)
        cr.close_path()
        cr.stroke()
        cr.move_to(4.2, 11.0); cr.line_to(8.0, 11.0)
        cr.move_to(16.0, 11.0); cr.line_to(19.8, 11.0)
        cr.stroke()
    elif name == 'lock':
        rrect(cr, 5, 11, 14, 10, 2.2)
        cr.stroke()
        cr.arc(12, 8.0, 3.6, math.pi, 2 * math.pi)
        cr.line_to(15.6, 11)
        cr.move_to(8.4, 8.0); cr.line_to(8.4, 11)
        cr.stroke()
    elif name == 'sparkle':
        cr.move_to(12, 3); cr.line_to(14.0, 9.8); cr.line_to(20.8, 12)
        cr.line_to(14.0, 14.2); cr.line_to(12, 21); cr.line_to(10.0, 14.2)
        cr.line_to(3.2, 12); cr.line_to(10.0, 9.8); cr.close_path()
        cr.stroke()
    elif name == 'wifi':
        cr.arc(12, 19.2, 1.3, 0, 2 * math.pi); cr.fill()
        cr.arc(12, 19.2, 5.2, -0.78 * math.pi, -0.22 * math.pi); cr.stroke()
        cr.arc(12, 19.2, 9.4, -0.78 * math.pi, -0.22 * math.pi); cr.stroke()
        cr.arc(12, 19.2, 13.5, -0.76 * math.pi, -0.24 * math.pi); cr.stroke()
    elif name == 'wifiOff':
        cr.arc(12, 19.2, 1.3, 0, 2 * math.pi); cr.fill()
        cr.arc(12, 19.2, 5.8, -0.76 * math.pi, -0.24 * math.pi); cr.stroke()
        cr.move_to(3.5, 3.5); cr.line_to(20.5, 20.5); cr.stroke()
    elif name == 'hotspot':
        cr.arc(12, 12, 2.0, 0, 2 * math.pi); cr.fill()
        for r in (5.6, 9.2):
            cr.arc(12, 12, r, -0.28 * math.pi, 0.28 * math.pi); cr.stroke()
            cr.arc(12, 12, r, 0.72 * math.pi, 1.28 * math.pi); cr.stroke()
    elif name == 'shield':
        cr.move_to(12, 3); cr.line_to(19, 5.8); cr.line_to(19, 11.6)
        cr.curve_to(19, 16.2, 15.8, 19.2, 12, 21.0)
        cr.curve_to(8.2, 19.2, 5, 16.2, 5, 11.6)
        cr.line_to(5, 5.8); cr.close_path()
        cr.stroke()
    elif name == 'list':
        for ly in (6.5, 12, 17.5):
            cr.arc(4.5, ly, 1.1, 0, 2 * math.pi); cr.fill()
            cr.move_to(8.5, ly); cr.line_to(20.2, ly); cr.stroke()
    elif name == 'gear':
        cr.arc(12, 12, 3.4, 0, 2 * math.pi); cr.stroke()
        for a in range(0, 360, 45):
            rad = math.radians(a)
            cr.move_to(12 + 6.4 * math.cos(rad), 12 + 6.4 * math.sin(rad))
            cr.line_to(12 + 9.2 * math.cos(rad), 12 + 9.2 * math.sin(rad))
        cr.stroke()
    elif name == 'bell':
        cr.arc(12, 9.5, 5.5, math.pi, 2 * math.pi)
        cr.line_to(17.5, 14.5); cr.line_to(19.5, 16.8); cr.line_to(4.5, 16.8)
        cr.line_to(6.5, 14.5); cr.close_path(); cr.stroke()
        cr.arc(12, 19.2, 1.6, 0, math.pi); cr.stroke()
    elif name == 'bellOff':
        cr.arc(12, 9.5, 5.2, 1.15 * math.pi, 2 * math.pi)
        cr.line_to(17.2, 16.5); cr.line_to(4.8, 16.5); cr.stroke()
        cr.move_to(3.5, 3.5); cr.line_to(20.5, 20.5); cr.stroke()
    elif name == 'check':
        cr.move_to(4.8, 12.6); cr.line_to(9.8, 17.6); cr.line_to(19.5, 6.8)
        cr.stroke()
    elif name == 'refresh':
        cr.arc(12, 12, 7.5, 0.2 * math.pi, 1.85 * math.pi); cr.stroke()
        cr.move_to(19.2, 4.8); cr.line_to(19.5, 9.8); cr.line_to(14.5, 9.5); cr.stroke()
    elif name == 'pin':
        cr.move_to(12, 16.5); cr.line_to(12, 21.5)
        cr.move_to(8, 4); cr.line_to(16, 4); cr.line_to(15, 9.5)
        cr.line_to(18, 13); cr.line_to(6, 13); cr.line_to(9, 9.5); cr.close_path()
        cr.stroke()
    elif name == 'target':
        cr.arc(12, 12, 8.0, 0, 2 * math.pi); cr.stroke()
        cr.arc(12, 12, 3.0, 0, 2 * math.pi); cr.stroke()
        cr.move_to(12, 2); cr.line_to(12, 5); cr.move_to(12, 19); cr.line_to(12, 22)
        cr.move_to(2, 12); cr.line_to(5, 12); cr.move_to(19, 12); cr.line_to(22, 12)
        cr.stroke()
    cr.restore()


# ---------------------------------------------------------------------------
# Native GTK3 + Cairo Kiosk Canvas & Controller
# ---------------------------------------------------------------------------
class NativeKioskApp:
    def __init__(self, url='http://127.0.0.1:8088/kiosk', width=480, height=320, windowed=False):
        self.url = url
        self.w = int(width)
        self.h = int(height)
        self.windowed = bool(windowed)
        self.api = LocalApiClient(url)

        self.theme_name = 'dark'
        self.tab = 'ov'          # ov | logs | quick | cfg
        self.log_mode = 'ev'     # cand | ev | sys
        self.sys_warn_only = False
        self.log_scroll = 0
        self.wifi_scroll = 0

        self.modal = None        # None | 'wifi' | 'kb'
        self.kb_ssid = ''
        self.kb_val = ''
        self.kb_mode = 0
        self.wifi_busy_msg = ''

        # Background data state (locked for cross-thread safety)
        self._lock = threading.Lock()
        self.status = {}
        self.overlay = {}
        self.summary = {}
        self.system = {}
        self.wifi = {}
        self.wifi_nets = []
        self.timeline = []
        self.candidates = []
        self.pending_cnt = 0
        self.sys_logs = []
        self._stop = threading.Event()
        self._poll_wake = threading.Event()

        # Toast & Touch state
        self.toast_msg = ''
        self.toast_undo_id = None
        self.toast_until = 0.0
        self.hitboxes = []       # list[(id, (x,y,w,h), instant, callback)]
        self.pressed_id = None
        self.pressed_rect = None
        self.pressed_cb = None
        self.press_xy = (0, 0)
        self.drag_start_y = None
        self._clip = None
        self._fonts = {}
        self._data_ver = 0
        self._last_fp = None
        self._surf_cache = {}
        self._prewarmed = False
        self._build_windows()

    def _font(self, size, bold=False, mono=False):
        key = (size, bold, mono)
        fd = self._fonts.get(key)
        if fd is None:
            fam = 'DejaVu Sans Mono' if mono else 'Noto Sans CJK SC'
            w = 'Bold' if bold else 'Regular'
            fd = Pango.FontDescription(f'{fam} {w} {size}px')
            self._fonts[key] = fd
        return fd

    def _hide_cursor(self, widget):
        try:
            win = widget.get_window()
            if win:
                cur = Gdk.Cursor.new_for_display(win.get_display(), Gdk.CursorType.BLANK_CURSOR)
                win.set_cursor(cur)
        except Exception:
            pass

    def _text(self, cr, text, x, y, max_w, size, col, bold=False, align='left', mono=False):
        if self._clip is not None:
            cx1, cy1, cx2, cy2 = self._clip
            tw_est = max_w if max_w > 0 else self.w
            if (x + tw_est) < cx1 or x > cx2 or (y + size * 1.8) < cy1 or y > cy2:
                return 0, int(size * 1.3)
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(self._font(size, bold=bold, mono=mono))
        layout.set_text(str(text), -1)
        if max_w > 0:
            layout.set_width(int(max_w * Pango.SCALE))
            layout.set_ellipsize(Pango.EllipsizeMode.END)
        if align == 'center':
            layout.set_alignment(Pango.Alignment.CENTER)
        elif align == 'right':
            layout.set_alignment(Pango.Alignment.RIGHT)
        set_col(cr, col)
        cr.move_to(x, y)
        PangoCairo.show_layout(cr, layout)
        _, log_ext = layout.get_pixel_extents()
        return log_ext.width, log_ext.height

    def _build_windows(self):
        css = Gtk.CssProvider()
        css.load_from_data(b"""
            window.kiosk-main { background-color: #090e14; }
            window.kiosk-pill { background-color: transparent; }
            button.return-pill {
                background: #0d9488; color: #ffffff; font-weight: 800; font-size: 13px;
                border-radius: 14px; border: 2px solid #5eead4; padding: 3px 10px;
            }
            button.return-pill:active { background: #0f766e; }
        """)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        # 1. Main 480x320 Kiosk Window
        self.win = Gtk.Window(title='Babycare 触控看板')
        if not self.windowed:
            self.win.set_role('rdk-touch-direct')
        self.win.get_style_context().add_class('kiosk-main')
        self.win.set_default_size(self.w, self.h)
        self.win.set_decorated(False)
        self.win.connect('destroy', self._on_quit)
        self.win.connect('key-press-event', self._on_key)

        self.area = Gtk.DrawingArea()
        self.area.set_size_request(self.w, self.h)
        self.area.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        self.area.connect('draw', self._on_draw)
        self.area.connect('button-press-event', self._on_press)
        self.area.connect('motion-notify-event', self._on_motion)
        self.area.connect('button-release-event', self._on_release)
        if not self.windowed:
            self.area.connect('realize', self._hide_cursor)
        self.win.add(self.area)

        # 2. Floating desktop return pill ("◀ 返回看板")
        self.pill_win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL, title='返回Babycare')
        self.pill_win.get_style_context().add_class('kiosk-pill')
        self.pill_win.set_decorated(False)
        self.pill_win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.pill_win.set_keep_above(True)
        self.pill_win.set_skip_taskbar_hint(True)
        self.pill_win.set_skip_pager_hint(True)
        self.pill_win.set_accept_focus(False)
        self.pill_win.stick()
        self.pill_win.set_default_size(116, 34)
        pill_btn = Gtk.Button(label='◀ 返回看板')
        pill_btn.get_style_context().add_class('return-pill')
        pill_btn.connect('clicked', self.show_kiosk)
        self.pill_win.add(pill_btn)

    def show_desktop(self):
        self.win.hide()
        scr = Gdk.Screen.get_default()
        sw = scr.get_width() if scr else self.w
        self.pill_win.move(max(4, sw - 122), 36)
        self.pill_win.show_all()

    def show_kiosk(self, _btn=None):
        self.pill_win.hide()
        self.win.show_all()
        if not self.windowed:
            self.win.fullscreen()
        self.win.present()
        self.redraw_full()

    def _on_key(self, _w, ev):
        if ev.keyval == Gdk.KEY_Escape:
            self.show_desktop()
            return True
        if ev.keyval in (Gdk.KEY_q, Gdk.KEY_Q) and (ev.state & Gdk.ModifierType.CONTROL_MASK):
            self._on_quit()
            return True
        return False

    def _on_quit(self, *_args):
        self._stop.set()
        self._poll_wake.set()
        Gtk.main_quit()

    def redraw_full(self):
        self.area.queue_draw()

    def redraw_rect(self, rect):
        if not rect:
            self.area.queue_draw()
            return
        x, y, w, h = rect
        self.area.queue_draw_area(max(0, int(x) - 2), max(0, int(y) - 2), int(w) + 4, int(h) + 4)

    def show_toast(self, msg, undo_id=None, duration=2.8):
        self.toast_msg = msg
        self.toast_undo_id = undo_id
        self.toast_until = time.monotonic() + (5.2 if undo_id else duration)
        self.redraw_rect((10, self.h - 94, self.w - 20, 40))
        GLib.timeout_add(int((5.3 if undo_id else duration + 0.1) * 1000), self._expire_toast)

    def _expire_toast(self):
        if time.monotonic() >= self.toast_until and self.toast_msg:
            self.toast_msg = ''
            self.toast_undo_id = None
            self.redraw_rect((10, self.h - 94, self.w - 20, 40))
        return False

    # -----------------------------------------------------------------------
    # Background Poller & Async Action Runner
    # -----------------------------------------------------------------------
    def _run_bg(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    def _data_fingerprint(self):
        with self._lock:
            st = self.status
            ov = self.overlay
            sm = self.summary
            sy = self.system
            wf = self.wifi
            return (
                (st.get('sleep') or {}).get('state'),
                int(round(float((st.get('sleep') or {}).get('duration_s') or 0) / 60.0)),
                st.get('gate_state'),
                bool((st.get('cry') or {}).get('open')),
                int(st.get('open_alerts') or 0),
                bool(st.get('private_mode_active')),
                (st.get('faceid') or {}).get('last_person'),
                (st.get('last_care') or {}).get('feed_ts'),
                (st.get('last_care') or {}).get('diaper_ts'),
                ov.get('persons'),
                (sm.get('sleep') or {}).get('total_sleep_s'),
                (sm.get('sleep') or {}).get('night_wake_count'),
                (sm.get('care') or {}).get('feed_count'),
                (sm.get('care') or {}).get('feed_ml_total'),
                (sm.get('care') or {}).get('diaper_wet_count'),
                (sm.get('care') or {}).get('diaper_dirty_count'),
                (sm.get('cry') or {}).get('cry_count'),
                (sm.get('away') or {}).get('away_count'),
                (sy.get('thermal') or {}).get('cpu_c'),
                (sy.get('bpu') or {}).get('pct'),
                (sy.get('cpu') or {}).get('pct'),
                (sy.get('memory') or {}).get('used_pct'),
                (sy.get('network') or {}).get('rx_mbps'),
                wf.get('online'), wf.get('ap_active'), wf.get('ssid'), wf.get('rssi_dbm'),
                self.pending_cnt,
                len(self.timeline),
                (self.timeline[0].get('ts') if self.timeline else None),
                len(self.candidates),
                len(self.sys_logs),
                (self.sys_logs[-1].get('text') if self.sys_logs else None),
            )

    def _bump_if_changed(self, force=False):
        fp = self._data_fingerprint()
        if force or fp != self._last_fp:
            self._last_fp = fp
            self._data_ver += 1
            self._surf_cache.clear()
            GLib.idle_add(self.redraw_full)
            if not self._prewarmed:
                self._prewarmed = True
                GLib.idle_add(self._prewarm_tabs)

    def _prewarm_tabs(self):
        if self.modal is not None:
            return False
        saved = self.tab
        for t in ('ov', 'quick', 'logs', 'cfg'):
            if t != saved:
                self.tab = t
                self._get_cached_surface(datetime.now().strftime('%H:%M'))
        self.tab = saved
        return False

    def _poll_loop(self):
        last_fast = 0.0
        last_slow = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            fetched = False
            if now - last_fast >= 8.0:
                last_fast = now
                for key, path in (
                    ('status', '/api/status'),
                    ('overlay', '/api/overlay'),
                    ('system', '/api/system'),
                    ('wifi', '/api/wifi/status'),
                ):
                    try:
                        val = self.api.get_json(path, timeout=2.5)
                        with self._lock:
                            setattr(self, key, val)
                        fetched = True
                    except Exception:
                        pass
            if now - last_slow >= 16.0:
                last_slow = now
                try:
                    val = self.api.get_json('/api/summary', timeout=3.0)
                    with self._lock:
                        self.summary = val
                    fetched = True
                except Exception:
                    pass
                try:
                    tl = self.api.get_json('/api/timeline', timeout=3.0)
                    cand = self.api.get_json('/api/action_candidates', timeout=3.0)
                    with self._lock:
                        self.timeline = (tl.get('items') or [])[:25]
                        self.candidates = [c for c in (cand.get('candidates') or []) if not c.get('verified_action')][:10]
                        self.pending_cnt = int(cand.get('pending_count') or 0)
                    fetched = True
                except Exception:
                    pass
                if self.tab == 'logs' and self.log_mode == 'sys':
                    self._fetch_sys_logs_sync()
                    fetched = True
            if fetched:
                self._bump_if_changed()
            self._poll_wake.wait(1.0)
            self._poll_wake.clear()

    def _fetch_sys_logs_sync(self):
        lv = 'warn' if self.sys_warn_only else 'all'
        try:
            r = self.api.get_json(f'/api/dev/logs?unit=all&level={lv}&lines=30&since=6h%20ago', timeout=4.0)
            with self._lock:
                self.sys_logs = r.get('lines') or []
        except Exception as e:
            with self._lock:
                self.sys_logs = [{'sev': 'err', 'text': f'加载日志失败: {e}'}]

    def _refresh_now(self, show_msg=False):
        def _job():
            for key, path in (
                ('status', '/api/status'),
                ('overlay', '/api/overlay'),
                ('summary', '/api/summary'),
                ('system', '/api/system'),
                ('wifi', '/api/wifi/status'),
            ):
                try:
                    val = self.api.get_json(path, timeout=3.0)
                    with self._lock:
                        setattr(self, key, val)
                except Exception:
                    pass
            try:
                tl = self.api.get_json('/api/timeline', timeout=3.0)
                cand = self.api.get_json('/api/action_candidates', timeout=3.0)
                with self._lock:
                    self.timeline = (tl.get('items') or [])[:25]
                    self.candidates = [c for c in (cand.get('candidates') or []) if not c.get('verified_action')][:10]
                    self.pending_cnt = int(cand.get('pending_count') or 0)
            except Exception:
                pass
            if self.tab == 'logs' and self.log_mode == 'sys':
                self._fetch_sys_logs_sync()
            self._bump_if_changed(force=show_msg)
            if show_msg:
                GLib.idle_add(self.show_toast, '已刷新全部状态与日志')
        self._run_bg(_job)

    # -----------------------------------------------------------------------
    # User Actions (All Instant Feedback + Async HTTP)
    # -----------------------------------------------------------------------
    def act_switch_tab(self, tab):
        if self.tab != tab or self.modal is not None:
            self.tab = tab
            self.modal = None
            self.log_scroll = 0
            self.redraw_full()
            if tab == 'logs' and self.log_mode == 'sys':
                self._run_bg(lambda: (self._fetch_sys_logs_sync(), self._bump_if_changed(force=True)))

    def act_log_mode(self, mode):
        self.log_mode = mode
        self.log_scroll = 0
        self.redraw_full()
        if mode == 'sys':
            self._run_bg(lambda: (self._fetch_sys_logs_sync(), self._bump_if_changed(force=True)))

    def act_toggle_theme(self):
        self.theme_name = 'light' if self.theme_name == 'dark' else 'dark'
        self._surf_cache.clear()
        self.redraw_full()

    def act_care_log(self, kind, ml=None, note='', priv=False):
        lbl = KIND_ZH.get(kind, kind) + (f' {ml}ml' if ml else '')
        def _job():
            try:
                j = self.api.post_json('/api/care_log', {
                    'kind': kind, 'amount_ml': ml, 'note': note,
                    'is_private': priv, 'reviewer': '触控屏',
                })
                if j.get('ok'):
                    GLib.idle_add(self.show_toast, f'已记录 {lbl}', j.get('log_id'))
                    self._refresh_now(False)
                else:
                    GLib.idle_add(self.show_toast, j.get('error') or '记录失败')
            except Exception:
                GLib.idle_add(self.show_toast, '记录请求失败')
        self._run_bg(_job)

    def act_undo_log(self, lid):
        self.toast_msg = ''
        self.toast_undo_id = None
        self.redraw_full()
        def _job():
            try:
                self.api.delete_json(f'/api/care_log/{lid}')
                GLib.idle_add(self.show_toast, '已撤销刚才记录')
                self._refresh_now(False)
            except Exception:
                GLib.idle_add(self.show_toast, '撤销失败')
        self._run_bg(_job)

    def act_confirm_cand(self, cand, action, ml=None):
        cid = cand.get('cand_id')
        start_ts = cand.get('start_ts')
        clip_file = cand.get('clip_file') or ''
        # Optimistically remove card immediately for zero-lag feel
        with self._lock:
            self.candidates = [c for c in self.candidates if c.get('cand_id') != cid]
            self.pending_cnt = max(0, self.pending_cnt - 1)
        self._data_ver += 1
        self._surf_cache.clear()
        self.redraw_full()
        def _job():
            try:
                j = self.api.post_json('/api/action_candidates/confirm', {
                    'cand_id': cid, 'verified_action': action, 'amount_ml': ml,
                    'start_ts': start_ts, 'clip_file': clip_file, 'reviewer': '触控屏',
                })
                msg = '已忽略该候选' if action == 'ignored' else f"已确认：{j.get('label') or KIND_ZH.get(action, action)}"
                GLib.idle_add(self.show_toast, msg)
                self._refresh_now(False)
            except Exception:
                GLib.idle_add(self.show_toast, '确认失败')
                self._refresh_now(False)
        self._run_bg(_job)

    def act_simple_post(self, path, payload, ok_msg, fail_msg):
        def _job():
            try:
                j = self.api.post_json(path, payload)
                GLib.idle_add(self.show_toast, ok_msg if j.get('ok', True) else fail_msg)
                self._refresh_now(False)
            except Exception:
                GLib.idle_add(self.show_toast, fail_msg)
        self._run_bg(_job)

    def act_run_audit(self):
        self.show_toast('正在执行 7 项健康自检…')
        def _job():
            try:
                r = self.api.get_json('/api/soak_audit?hours=24', timeout=8.0)
                checks = r.get('checks') or []
                ok_n = sum(1 for c in checks if c.get('pass'))
                msg = f'7项自检全绿 ({ok_n}/{len(checks)})' if r.get('passed') else f'自检 {ok_n}/{len(checks)} 通过'
                GLib.idle_add(self.show_toast, msg)
            except Exception:
                GLib.idle_add(self.show_toast, '自检请求失败')
        self._run_bg(_job)

    def act_open_wifi(self):
        self.modal = 'wifi'
        self.wifi_scroll = 0
        self.wifi_busy_msg = '正在扫描周边 Wi-Fi…'
        self.redraw_full()
        self.act_scan_wifi()

    def act_scan_wifi(self):
        self.wifi_busy_msg = '正在扫描周边 Wi-Fi…'
        self.redraw_full()
        def _job():
            try:
                w = self.api.get_json('/api/wifi/status', timeout=3.0)
                r = self.api.get_json('/api/wifi/scan', timeout=12.0)
                with self._lock:
                    self.wifi = w
                    self.wifi_nets = (r.get('networks') or [])[:16]
                    self.wifi_busy_msg = '' if self.wifi_nets else '未发现可用 Wi-Fi（可点「开热点」配网）'
            except Exception:
                with self._lock:
                    self.wifi_busy_msg = '扫描失败，请重试'
            self._data_ver += 1
            self._surf_cache.clear()
            GLib.idle_add(self.redraw_full)
        self._run_bg(_job)

    def act_toggle_ap(self, enable):
        self.show_toast('正在开启离线配网热点…' if enable else '正在切回已保存 Wi-Fi…')
        path = '/api/wifi/ap/start' if enable else '/api/wifi/ap/stop'
        def _job():
            try:
                j = self.api.post_json(path, {}, timeout=15.0)
                GLib.idle_add(self.show_toast, j.get('message') or ('切换成功' if j.get('ok') else '切换失败'))
                time.sleep(1.5)
                self._refresh_now(False)
            except Exception:
                GLib.idle_add(self.show_toast, '无线切换指令已发送')
        self._run_bg(_job)

    def act_open_kb(self, ssid):
        self.kb_ssid = ssid
        self.kb_val = ''
        self.kb_mode = 0
        self.modal = 'kb'
        self.redraw_full()

    def act_kb_key(self, ch):
        self.kb_val += ch
        self.redraw_rect((6, 30, self.w - 12, 34))

    def act_kb_back(self):
        self.kb_val = self.kb_val[:-1]
        self.redraw_rect((6, 30, self.w - 12, 34))

    def act_kb_submit(self):
        ssid, pwd = self.kb_ssid, self.kb_val
        self.modal = 'wifi'
        self.wifi_busy_msg = f'正在连接「{ssid}」，等待 DHCP 分配 IPv4（约 5–20 秒）…'
        self.redraw_full()
        def _job():
            try:
                j = self.api.post_json('/api/wifi/connect', {'ssid': ssid, 'password': pwd}, timeout=62.0)
                if j.get('ok'):
                    ip = (j.get('status') or {}).get('ip') or ''
                    with self._lock:
                        self.wifi_busy_msg = f'已连接「{ssid}」 · IP {ip or "-"} · 手机 http://{ip or "-"}:8088'
                    GLib.idle_add(self.show_toast, f'已连上 {ssid}')
                else:
                    err = j.get('error') or '请核对密码'
                    rb = '（已回退配网热点）' if j.get('rolled_back_to_ap') else ''
                    with self._lock:
                        self.wifi_busy_msg = f'连接失败：{err}{rb}'
                    GLib.idle_add(self.show_toast, f'连接失败：{err[:22]}')
                self._refresh_now(False)
            except Exception:
                with self._lock:
                    self.wifi_busy_msg = '切换等待超时，正在刷新状态…'
                GLib.idle_add(self.show_toast, '切换等待超时')
                self._refresh_now(False)
        self._run_bg(_job)

    # -----------------------------------------------------------------------
    # Hitbox Registration & Direct Touch Input Handling
    # -----------------------------------------------------------------------
    def _reg(self, bid, rect, cb, instant=False):
        self.hitboxes.append((bid, rect, instant, cb))

    def _hit(self, x, y, pad=0):
        # Iterate reversed so top-most overlays / toast win first
        for bid, (rx, ry, rw, rh), instant, cb in reversed(self.hitboxes):
            if (rx - pad) <= x <= (rx + rw + pad) and (ry - pad) <= y <= (ry + rh + pad):
                return bid, (rx, ry, rw, rh), instant, cb
        return None, None, False, None

    def _on_press(self, _w, ev):
        if ev.button != 1:
            return False
        x, y = ev.x, ev.y
        self.press_xy = (x, y)
        self.drag_start_y = y
        bid, rect, instant, cb = self._hit(x, y, pad=2)
        if not bid:
            return True
        if instant:
            # Execute immediately on touch-down (zero lift delay!)
            self.pressed_id = None
            self.pressed_rect = None
            self.pressed_cb = None
            cb()
            return True
        self.pressed_id = bid
        self.pressed_rect = rect
        self.pressed_cb = cb
        self.redraw_rect(rect)
        return True

    def _on_motion(self, _w, ev):
        if self.drag_start_y is not None and not self.pressed_id:
            dy = ev.y - self.drag_start_y
            if abs(dy) >= 28:
                step = -1 if dy > 0 else 1
                self.drag_start_y = ev.y
                if self.modal == 'wifi':
                    self.wifi_scroll = max(0, self.wifi_scroll + step)
                    self.redraw_full()
                elif self.tab == 'logs':
                    self.log_scroll = max(0, self.log_scroll + step)
                    self.redraw_full()
        return True

    def _on_release(self, _w, ev):
        if ev.button != 1:
            return False
        pid, prect, pcb = self.pressed_id, self.pressed_rect, self.pressed_cb
        self.pressed_id = None
        self.pressed_rect = None
        self.pressed_cb = None
        self.drag_start_y = None
        if pid and prect:
            self.redraw_rect(prect)
            rx, ry, rw, rh = prect
            # 16px thumb forgiveness so slight nighttime finger wobble still confirms
            if (rx - 16) <= ev.x <= (rx + rw + 16) and (ry - 16) <= ev.y <= (ry + rh + 16):
                if pcb:
                    pcb()
        return True

    # -----------------------------------------------------------------------
    # Cairo Painting (480x320)
    # -----------------------------------------------------------------------
    def _draw_btn(self, cr, bid, rect, bg, bd, radius=10, instant=False, cb=None):
        x, y, w, h = rect
        if cb is not None:
            self._reg(bid, rect, cb, instant=instant)
        rrect(cr, x, y, w, h, radius)
        set_col(cr, bg)
        cr.fill_preserve()
        if self.pressed_id == bid:
            set_col(cr, THEMES[self.theme_name]['press_overlay'])
            cr.fill_preserve()
            set_col(cr, THEMES[self.theme_name]['teal'])
            cr.set_line_width(2.2)
            cr.stroke()
        else:
            set_col(cr, bd)
            cr.set_line_width(1.1)
            cr.stroke()

    def _cache_key(self, clock_hm):
        return (
            self.theme_name, self.tab, self.log_mode, self.sys_warn_only,
            self.log_scroll, self.modal, self.kb_mode, self.kb_ssid,
            self.kb_val, self.wifi_scroll, self.wifi_busy_msg,
            clock_hm, self._data_ver,
        )

    def _get_cached_surface(self, clock_hm):
        key = self._cache_key(clock_hm)
        hit = self._surf_cache.get(key)
        if hit is not None:
            return hit
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, self.w, self.h)
        cr = cairo.Context(surf)
        saved_pressed = self.pressed_id
        self.pressed_id = None
        self._clip = None
        self.hitboxes = []
        self._render_scene(cr, THEMES[self.theme_name])
        self.pressed_id = saved_pressed
        boxes = list(self.hitboxes)
        if len(self._surf_cache) >= 10:
            self._surf_cache.clear()
        self._surf_cache[key] = (surf, boxes)
        return surf, boxes

    def _on_draw(self, _widget, cr):
        T = THEMES[self.theme_name]
        surf, boxes = self._get_cached_surface(datetime.now().strftime('%H:%M'))
        self.hitboxes = list(boxes)
        cr.set_source_surface(surf, 0, 0)
        cr.paint()
        if self.pressed_rect:
            px, py, pw, ph = self.pressed_rect
            rrect(cr, px, py, pw, ph, 10)
            set_col(cr, T['press_overlay'])
            cr.fill_preserve()
            set_col(cr, T['teal'])
            cr.set_line_width(2.2)
            cr.stroke()
        self._clip = None
        self._draw_toast(cr, T)
        return False

    def _render_scene(self, cr, T):
        with self._lock:
            st = dict(self.status)
            ov = dict(self.overlay)
            sm = dict(self.summary)
            sy = dict(self.system)
            wf = dict(self.wifi)
            wnets = list(self.wifi_nets)
            tl = list(self.timeline)
            cands = list(self.candidates)
            pend = self.pending_cnt
            slogs = list(self.sys_logs)

        # Background
        set_col(cr, T['bg'])
        cr.paint()

        if self.modal == 'kb':
            self._draw_kb_modal(cr, T)
            return
        if self.modal == 'wifi':
            self._draw_wifi_modal(cr, T, wf, wnets)
            return

        # 1. Top 32px Care & Network Bar
        self._draw_top_bar(cr, T, st, wf)

        # 2. Optional Offline/AP Banner (22px)
        body_y = 32
        if wf and (wf.get('ap_active') or not wf.get('online', True)):
            r = (0, 32, self.w, 22)
            self._reg('ap_banner', r, self.act_open_wifi, instant=True)
            set_col(cr, _hex('#b45309'))
            cr.rectangle(*r)
            cr.fill()
            if wf.get('ap_active'):
                btxt = f"离线热点已开：{wf.get('ap_ssid','')} · 密码 {wf.get('ap_password','')} · 点此配网"
            else:
                btxt = f"未联网（90秒自动开热点 {wf.get('ap_ssid','')}）· 点此配网"
            self._text(cr, btxt, 6, 35, self.w - 12, 11, (1, 1, 1), bold=True, align='center')
            body_y = 54

        body_h = self.h - 52 - body_y

        # 3. Main Page Content
        if self.tab == 'ov':
            self._draw_page_home(cr, T, body_y, body_h, st, ov, sm, sy, wf, tl, pend)
        elif self.tab == 'logs':
            self._draw_page_logs(cr, T, body_y, body_h, cands, pend, tl, slogs)
        elif self.tab == 'quick':
            self._draw_page_quick(cr, T, body_y, body_h)
        elif self.tab == 'cfg':
            self._draw_page_cfg(cr, T, body_y, body_h, sy)

        # 4. Bottom 52px Caregiver Nav Bar (Instant Touch-Down Switch!)
        self._draw_bottom_nav(cr, T, pend)

    def _draw_top_bar(self, cr, T, st, wf):
        set_col(cr, T['card'])
        cr.rectangle(0, 0, self.w, 32)
        cr.fill()
        set_col(cr, T['line'])
        cr.set_line_width(1.0)
        cr.move_to(0, 31.5); cr.line_to(self.w, 31.5); cr.stroke()

        health = st.get('health') or {}
        ok = bool(health.get('audio_online', True) and health.get('gate_online', True))
        cr.arc(13, 16, 4.2, 0, 2 * math.pi)
        set_col(cr, T['sage'] if ok else T['rose'])
        cr.fill()
        self._text(cr, 'Babycare', 22, 8, 72, 13, T['ink'], bold=True)

        # Clickable Network Pill (1 tap -> Wi-Fi modal)
        if wf.get('ap_active'):
            nbg, nbd, nfg, nico = T['amber_bg'], T['amber_bd'], T['amber'], 'hotspot'
            ntxt = f"热点 {wf.get('ap_ssid', '')}"
        elif wf and not wf.get('online', True):
            nbg, nbd, nfg, nico = T['rose_bg'], T['rose_bd'], T['rose'], 'wifiOff'
            ntxt = '离线 · 点此配网'
        elif wf:
            nbg, nbd, nfg, nico = T['sage_bg'], T['sage_bd'], T['sage'], 'wifi'
            sig = f" {wf['rssi_dbm']}dBm" if wf.get('rssi_dbm') is not None else ''
            ntxt = f"{wf.get('ssid') or '已联网'}{sig}"
        else:
            nbg, nbd, nfg, nico = T['card2'], T['line'], T['muted'], 'wifi'
            ntxt = '连接中…'
        nrect = (96, 5, 166, 22)
        self._draw_btn(cr, 'net_pill', nrect, nbg, nbd, radius=11, instant=True, cb=self.act_open_wifi)
        draw_icon(cr, nico, 104, 10, 12, nfg)
        self._text(cr, ntxt, 119, 9, 138, 11, nfg, bold=True)

        # Clock + Theme Toggle + Desktop Exit
        now_hm = datetime.now().strftime('%H:%M')
        self._text(cr, now_hm, 344, 7, 50, 14, T['ink'], bold=True, align='right')

        trect = (398, 4, 28, 24)
        self._draw_btn(cr, 'top_theme', trect, T['card2'], T['line'], radius=7, instant=True, cb=self.act_toggle_theme)
        draw_icon(cr, 'moon' if self.theme_name == 'dark' else 'sun', 406, 10, 12, T['ink'])

        drect = (430, 4, 44, 24)
        self._draw_btn(cr, 'top_desk', drect, T['card2'], T['line'], radius=7, instant=False, cb=self.show_desktop)
        self._text(cr, '桌面', 430, 9, 44, 11, T['ink'], bold=True, align='center')

    def _draw_page_home(self, cr, T, by, bh, st, ov, sm, sy, wf, tl, pend):
        pad = 8
        cw = self.w - pad * 2
        y = by + 5
        hero_h = 74
        glance_h = 44
        gap = 5
        rhythm_h = max(62, bh - 10 - hero_h - glance_h - gap * 2)

        # --- 1. Hero Baby Status Card ---
        sleep = st.get('sleep') or {}
        cry = st.get('cry') or {}
        ss = sleep.get('state') or st.get('gate_state') or 'UNKNOWN'
        cry_open = bool(cry.get('open'))
        open_alerts = int(st.get('open_alerts') or 0)
        now_s = float(st.get('ts') or time.time())

        if cry_open:
            accent, tint, hico, htitle = T['rose'], T['rose_bg'], 'cry', '宝宝哭闹中'
            cd = max(0.0, now_s - float(cry['open_since'])) if cry.get('open_since') else 0.0
            hdur = fmt_dur(cd) if cd >= 5 else '刚触发'
        elif ss == 'ASLEEP':
            accent, tint, hico, htitle = T['indigo'], T['indigo_bg'], 'moon', '安睡中'
            hdur = fmt_dur(sleep.get('duration_s')) or '刚入睡'
        elif ss == 'AWAKE':
            accent, tint, hico, htitle = T['amber'], T['amber_bg'], 'eye', '清醒活动中'
            hdur = fmt_dur(sleep.get('duration_s')) or '刚醒'
        elif ss == 'NO_PERSON' or st.get('gate_state') == 'EMPTY':
            accent, tint, hico, htitle = T['muted'], T['card2'], 'crib', '暂不在床'
            gd = max(0.0, now_s - float(st['gate_since'])) if st.get('gate_since') else None
            hdur = fmt_dur(gd) if gd is not None else '--'
        else:
            accent, tint, hico, htitle = T['teal'], T['teal_bg'], 'baby', STATE_ZH.get(ss, ss)
            hdur = fmt_dur(sleep.get('duration_s')) or '--'

        # Hero container with left ambient wash + crisp accent stripe
        rrect(cr, pad, y, cw, hero_h, 12)
        pat = cairo.LinearGradient(pad, y, pad + cw * 0.65, y)
        pat.add_color_stop_rgba(0, tint[0], tint[1], tint[2], tint[3] if len(tint) == 4 else 0.25)
        pat.add_color_stop_rgba(1, T['card'][0], T['card'][1], T['card'][2], 1.0)
        cr.set_source(pat)
        cr.fill_preserve()
        set_col(cr, T['line'])
        cr.set_line_width(1.1)
        cr.stroke()

        cr.save()
        rrect(cr, pad, y, cw, hero_h, 12)
        cr.clip()
        set_col(cr, accent)
        cr.rectangle(pad, y, 4, hero_h)
        cr.fill()
        cr.restore()

        # Hero icon badge + title + duration pill
        rrect(cr, pad + 11, y + 8, 28, 28, 8)
        set_col(cr, tint)
        cr.fill()
        draw_icon(cr, hico, pad + 16, y + 13, 18, accent)
        tw, _ = self._text(cr, htitle, pad + 46, y + 10, 150, 17, T['ink'], bold=True)
        # Duration pill
        px = pad + 46 + tw + 8
        dw = max(40, len(hdur) * 11 + 14)
        rrect(cr, px, y + 11, dw, 21, 10)
        set_col(cr, tint)
        cr.fill()
        self._text(cr, hdur, px, y + 14, dw, 12.5, accent, bold=True, align='center')

        # Sub-line (alerts / caregiver / sound)
        parts = []
        health = st.get('health') or {}
        if open_alerts > 0:
            parts.append(f'[告警] {open_alerts}条未消警')
        elif health and not (health.get('audio_online', True) and health.get('gate_online', True)):
            parts.append('[断流] 音视频待恢复')
        if st.get('private_mode_active'):
            parts.append('[私密] 跳过云复核')
        fid = st.get('faceid') or {}
        if fid.get('last_person'):
            parts.append(f"{fid['last_person']} {fmt_t(fid.get('last_seen_ts'))}陪护")
        elif ov.get('persons'):
            parts.append(f"画面 {ov['persons']} 人")
        top_lbl = ((cry.get('top_labels') or [None])[0]) or {}
        if cry_open:
            parts.append('持续哭声')
        elif top_lbl.get('score', 0) >= 0.12 and top_lbl.get('label') != 'Silence':
            parts.append(f"声音：{top_lbl.get('zh') or top_lbl.get('label')}")
        else:
            parts.append('房间安静')
        self._text(cr, ' · '.join(parts) or '全天候静默守护中', pad + 11, y + 39, cw - 114, 11, T['ink'], bold=True)

        if tl:
            meta_txt = f"最新 {fmt_t(tl[0].get('ts'))} · {describe_event(tl[0])}"
        else:
            meta_txt = '今日暂无事件动态 · 宝宝安稳守护中'
        self._text(cr, meta_txt, pad + 11, y + 55, cw - 114, 10.5, T['muted'], bold=True)

        # Context CTA Button on Hero right
        cta_rect = (pad + cw - 96, y + 9, 86, 56)
        if cry_open or open_alerts > 0:
            self._draw_btn(cr, 'hero_cta', cta_rect, T['rose_bg'], T['rose_bd'], radius=11,
                           cb=lambda: self.act_simple_post('/api/alerts/ack', {}, '全部告警已消警', '消警失败'))
            draw_icon(cr, 'check', cta_rect[0] + 34, cta_rect[1] + 9, 18, T['rose'])
            self._text(cr, f'消警({open_alerts})' if open_alerts else '消警',
                       cta_rect[0], cta_rect[1] + 33, 86, 12, T['rose'], bold=True, align='center')
        elif pend > 0:
            self._draw_btn(cr, 'hero_cta', cta_rect, T['amber_bg'], T['amber_bd'], radius=11,
                           instant=True, cb=lambda: (self.act_switch_tab('logs'), self.act_log_mode('cand')))
            draw_icon(cr, 'sparkle', cta_rect[0] + 34, cta_rect[1] + 9, 18, T['amber'])
            self._text(cr, f'确认({pend})', cta_rect[0], cta_rect[1] + 33, 86, 12, T['amber'], bold=True, align='center')
        else:
            self._draw_btn(cr, 'hero_cta', cta_rect, T['teal_bg'], T['teal_bd'], radius=11,
                           instant=True, cb=lambda: self.act_switch_tab('quick'))
            draw_icon(cr, 'bottle', cta_rect[0] + 34, cta_rect[1] + 9, 18, T['teal'])
            self._text(cr, '记一笔', cta_rect[0], cta_rect[1] + 33, 86, 12, T['teal'], bold=True, align='center')

        # --- 2. Cross-Midnight Care Rhythm Twin Cards (Feed & Diaper) ---
        y += hero_h + gap
        half_w = (cw - 6) // 2
        lc = st.get('last_care') or {}
        care = sm.get('care') or {}

        # Feed card
        f_ts, f_kind, f_ml = lc.get('feed_ts'), lc.get('feed_kind'), lc.get('feed_ml')
        ml_tot = int(round(float(care.get('feed_ml_total') or 0)))
        f_cnt = int(care.get('feed_count') or 0)
        f_bg, f_bd, f_tag_bg, f_tag_fg = T['card'], T['line'], T['card2'], T['ink']
        if f_ts:
            hrs = (now_s - float(f_ts)) / 3600.0
            f_val = fmt_ago(f_ts, now_s)
            ml_s = f' {int(round(float(f_ml)))}ml' if f_ml else ''
            f_sub = f"上次 {fmt_t(f_ts)} · {KIND_ZH.get(f_kind, '喂奶')}{ml_s}"
            if hrs >= 3.5:
                f_bg, f_bd, f_tag_bg, f_tag_fg = T['rose_bg'], T['rose_bd'], T['rose_bg'], T['rose']
                f_tag = '超3.5h 留意饿了'
            elif hrs >= 2.5:
                f_bg, f_bd, f_tag_bg, f_tag_fg = T['amber_bg'], T['amber_bd'], T['amber_bg'], T['amber']
                f_tag = '快到喂奶点'
            else:
                f_tag = f'今日 {ml_tot}ml' if ml_tot else f'今日 {f_cnt}次'
        else:
            f_val = '暂无记录'
            f_sub = '点此 3 秒记一次喂奶 →'
            f_tag = f'今日 {ml_tot}ml' if ml_tot else '今日 0次'

        f_rect = (pad, y, half_w, rhythm_h)
        self._draw_btn(cr, 'card_feed', f_rect, f_bg, f_bd, radius=12,
                       instant=True, cb=lambda: self.act_switch_tab('quick'))
        draw_icon(cr, 'bottle', pad + 10, y + 8, 14, T['sky'])
        self._text(cr, '距上次喂奶', pad + 27, y + 8, 86, 11.5, T['muted'], bold=True)
        tw = min(104, len(f_tag) * 9 + 14)
        rrect(cr, pad + half_w - tw - 8, y + 7, tw, 18, 9)
        set_col(cr, f_tag_bg); cr.fill()
        self._text(cr, f_tag, pad + half_w - tw - 8, y + 9, tw, 10, f_tag_fg, bold=True, align='center')
        self._text(cr, f_val, pad + 10, y + int(rhythm_h * 0.34), half_w - 20, 20, T['ink'], bold=True)
        self._text(cr, f_sub, pad + 10, y + rhythm_h - 21, half_w - 20, 10.5, T['muted'], bold=True)

        # Diaper card
        d_ts, d_kind = lc.get('diaper_ts'), lc.get('diaper_kind')
        d_tag = f"尿{care.get('diaper_wet_count', 0)} · 便{care.get('diaper_dirty_count', 0)}"
        d_bg, d_bd = T['card'], T['line']
        if d_ts:
            hrs = (now_s - float(d_ts)) / 3600.0
            d_val = fmt_ago(d_ts, now_s)
            if hrs >= 3.0:
                d_bg, d_bd = T['amber_bg'], T['amber_bd']
                d_sub = f"上次 {fmt_t(d_ts)} · 建议摸摸尿布"
            else:
                d_sub = f"上次 {fmt_t(d_ts)} · {KIND_ZH.get(d_kind, '换片')}"
        else:
            d_val = '暂无记录'
            d_sub = '点此 3 秒记一次换片 →'

        dx = pad + half_w + 6
        d_rect = (dx, y, cw - half_w - 6, rhythm_h)
        dw = d_rect[2]
        self._draw_btn(cr, 'card_diaper', d_rect, d_bg, d_bd, radius=12,
                       instant=True, cb=lambda: self.act_switch_tab('quick'))
        draw_icon(cr, 'drop', dx + 10, y + 8, 14, T['teal'])
        self._text(cr, '距上次换片', dx + 27, y + 8, 86, 11.5, T['muted'], bold=True)
        rrect(cr, dx + dw - 76, y + 7, 68, 18, 9)
        set_col(cr, T['card2']); cr.fill()
        self._text(cr, d_tag, dx + dw - 76, y + 9, 68, 10, T['ink'], bold=True, align='center')
        self._text(cr, d_val, dx + 10, y + int(rhythm_h * 0.34), dw - 20, 20, T['ink'], bold=True)
        self._text(cr, d_sub, dx + 10, y + rhythm_h - 21, dw - 20, 10.5, T['muted'], bold=True)

        # --- 3. Compact Care & Health Glance Strip ---
        y += rhythm_h + gap
        gw1 = 156
        gw2 = 140
        gw3 = cw - gw1 - gw2 - 12

        slp = sm.get('sleep') or {}
        slp_h = float(slp.get('total_sleep_s') or 0) / 3600.0
        g1 = (pad, y, gw1, glance_h)
        self._draw_btn(cr, 'g_sleep', g1, T['card'], T['line'], radius=10,
                       instant=True, cb=lambda: (self.act_switch_tab('logs'), self.act_log_mode('ev')))
        draw_icon(cr, 'moon', g1[0] + 8, y + 6, 12, T['indigo'])
        self._text(cr, '今日睡眠', g1[0] + 23, y + 5, gw1 - 28, 10, T['muted'], bold=True)
        self._text(cr, f"{slp_h:.1f}h · 夜醒 {slp.get('night_wake_count', 0)}", g1[0] + 8, y + 22, gw1 - 16, 12.5, T['ink'], bold=True)

        g2 = (pad + gw1 + 6, y, gw2, glance_h)
        self._draw_btn(cr, 'g_cry', g2, T['card'], T['line'], radius=10,
                       instant=True, cb=lambda: (self.act_switch_tab('logs'), self.act_log_mode('ev')))
        draw_icon(cr, 'bell', g2[0] + 8, y + 6, 12, T['rose'])
        self._text(cr, '哭闹 / 抱离', g2[0] + 23, y + 5, gw2 - 28, 10, T['muted'], bold=True)
        cry_n = (sm.get('cry') or {}).get('cry_count', 0)
        away_n = (sm.get('away') or {}).get('away_count', 0)
        self._text(cr, f'{cry_n}次 / {away_n}次', g2[0] + 8, y + 22, gw2 - 16, 12.5, T['ink'], bold=True)

        g3 = (g2[0] + gw2 + 6, y, gw3, glance_h)
        offline_or_ap = bool(wf and (wf.get('ap_active') or not wf.get('online', True)))
        self._draw_btn(cr, 'g_link', g3, T['card'], T['line'], radius=10,
                       instant=True, cb=(self.act_open_wifi if offline_or_ap else lambda: self.act_switch_tab('cfg')))
        draw_icon(cr, 'shield', g3[0] + 8, y + 6, 12, T['sage'])
        self._text(cr, '守护与网络', g3[0] + 23, y + 5, gw3 - 28, 10, T['muted'], bold=True)
        th = (sy.get('thermal') or {}).get('cpu_c')
        t_str = f'{th}°C' if th is not None else '--°C'
        svcs = sy.get('services') or []
        svc_ok = bool(svcs) and all(s.get('active') for s in svcs)
        st_ok = bool(health.get('audio_online', True) and health.get('gate_online', True))
        if wf.get('ap_active'):
            dcol, htxt = T['amber'], f'热点 · {t_str}'
        elif wf and not wf.get('online', True):
            dcol, htxt = T['rose'], f'未联网 · {t_str}'
        elif svc_ok and st_ok:
            dcol, htxt = T['sage'], f'正常 · {t_str}'
        else:
            dcol, htxt = T['amber'], f'巡检 · {t_str}'
        cr.arc(g3[0] + 12, y + 30, 4.0, 0, 2 * math.pi)
        set_col(cr, dcol); cr.fill()
        self._text(cr, htxt, g3[0] + 21, y + 22, gw3 - 26, 12.5, T['ink'], bold=True)

    def _draw_page_logs(self, cr, T, by, bh, cands, pend, tl, slogs):
        pad = 8
        cw = self.w - pad * 2
        y = by + 5

        # Top segmented bar (26px)
        tabs = [
            ('cand', f'待确认({pend})' if pend else '待确认', 94 if pend else 74),
            ('ev', '守护动态', 80),
            ('sys', '系统日志', 80),
        ]
        x = pad
        for mode, lbl, w in tabs:
            on = (self.log_mode == mode)
            is_alert = (mode == 'cand' and pend > 0)
            bg = T['amber_bg'] if (on and is_alert) else (T['teal_bg'] if on else T['card'])
            bd = T['amber'] if (on and is_alert) else (T['teal'] if on else (T['amber_bd'] if is_alert else T['line']))
            fg = T['amber'] if is_alert else (T['teal'] if on else T['muted'])
            self._draw_btn(cr, f'seg_{mode}', (x, y, w, 26), bg, bd, radius=8,
                           instant=True, cb=lambda m=mode: self.act_log_mode(m))
            self._text(cr, lbl, x, y + 6, w, 11.5, fg, bold=True, align='center')
            x += w + 5

        if self.log_mode == 'sys':
            wbg = T['teal_bg'] if self.sys_warn_only else T['card']
            wbd = T['teal'] if self.sys_warn_only else T['line']
            wfg = T['teal'] if self.sys_warn_only else T['muted']
            self._draw_btn(cr, 'seg_warn', (x, y, 56, 26), wbg, wbd, radius=8, instant=True,
                           cb=lambda: (setattr(self, 'sys_warn_only', not self.sys_warn_only), self.act_log_mode('sys')))
            self._text(cr, '仅告警', x, y + 6, 56, 11, wfg, bold=True, align='center')

        # Scroll & Refresh controls on right
        rx = self.w - pad - 48
        self._draw_btn(cr, 'log_ref', (rx, y, 48, 26), T['card2'], T['line'], radius=8,
                       instant=True, cb=lambda: self._refresh_now(True))
        self._text(cr, '刷新', rx, y + 6, 48, 11, T['ink'], bold=True, align='center')

        up_x, dn_x = rx - 62, rx - 32
        self._draw_btn(cr, 'log_up', (up_x, y, 26, 26), T['card2'], T['line'], radius=7, instant=True,
                       cb=lambda: (setattr(self, 'log_scroll', max(0, self.log_scroll - 2)), self.redraw_full()))
        self._text(cr, '▲', up_x, y + 6, 26, 10, T['ink'], bold=True, align='center')
        self._draw_btn(cr, 'log_dn', (dn_x, y, 26, 26), T['card2'], T['line'], radius=7, instant=True,
                       cb=lambda: (setattr(self, 'log_scroll', self.log_scroll + 2), self.redraw_full()))
        self._text(cr, '▼', dn_x, y + 6, 26, 10, T['ink'], bold=True, align='center')

        ly = y + 32
        lh = bh - 42

        if self.log_mode == 'cand':
            if not cands:
                rrect(cr, pad, ly, cw, 34, 9)
                set_col(cr, T['card']); cr.fill_preserve()
                set_col(cr, T['line']); cr.stroke()
                self._text(cr, '当日照护候选已全部核验完毕，暂无待确认项。', pad + 10, ly + 10, cw - 20, 11.5, T['muted'], bold=True)
                return
            card_h = 74
            start = min(self.log_scroll, max(0, len(cands) - 2))
            self.log_scroll = start
            cur_y = ly
            for idx, c in enumerate(cands[start:]):
                if cur_y + card_h > ly + lh + 2:
                    break
                rrect(cr, pad, cur_y, cw, card_h, 10)
                set_col(cr, T['card']); cr.fill_preserve()
                set_col(cr, T['line']); cr.stroke()
                set_col(cr, T['amber'])
                cr.rectangle(pad, cur_y + 4, 3, card_h - 8); cr.fill()

                title = strip_emoji(c.get('title'))
                self._text(cr, title, pad + 10, cur_y + 5, cw - 66, 11.5, T['ink'], bold=True)
                self._text(cr, fmt_t(c.get('start_ts')), pad + cw - 52, cur_y + 5, 44, 11, T['muted'], bold=True, align='right')

                ev = strip_emoji(c.get('dosod_evidence') or ' · '.join(c.get('hints') or []))
                self._text(cr, ev or '点击下方按钮 1 秒确认并入库', pad + 10, cur_y + 22, cw - 20, 10.5, T['sky'], bold=True)

                sug = c.get('suggested_action') or 'feed_bottle'
                acts = [
                    ('瓶喂90', 'feed_bottle', 90), ('亲喂', 'feed_breast', None),
                    ('尿湿', 'diaper_wet', None), ('大便', 'diaper_dirty', None),
                    ('抱哄', 'holding_soothe', None), ('忽略', 'ignored', None),
                ]
                bw = (cw - 16 - 5 * 4) // 6
                bx = pad + 8
                for albl, act_k, aml in acts:
                    is_no = (act_k == 'ignored')
                    is_pri = (act_k == sug or (sug == 'cry_soothe' and act_k == 'holding_soothe'))
                    abg = T['rose_bg'] if is_no else (T['teal_bg'] if is_pri else T['card2'])
                    abd = T['rose_bd'] if is_no else (T['teal_bd'] if is_pri else T['line'])
                    afg = T['rose'] if is_no else (T['teal'] if is_pri else T['ink'])
                    self._draw_btn(cr, f'ca_{idx}_{act_k}', (bx, cur_y + 41, bw, 27), abg, abd, radius=7,
                                   cb=lambda cc=c, ak=act_k, am=aml: self.act_confirm_cand(cc, ak, am))
                    self._text(cr, albl, bx, cur_y + 47, bw, 11, afg, bold=True, align='center')
                    bx += bw + 4
                cur_y += card_h + 6

        elif self.log_mode == 'ev':
            if not tl:
                rrect(cr, pad, ly, cw, 34, 9)
                set_col(cr, T['card']); cr.fill_preserve()
                set_col(cr, T['line']); cr.stroke()
                self._text(cr, '今日暂无守护动态，系统持续静默监测中…', pad + 10, ly + 10, cw - 20, 11.5, T['muted'], bold=True)
                return
            row_h = 28
            max_rows = max(1, lh // (row_h + 4))
            start = min(self.log_scroll, max(0, len(tl) - max_rows))
            self.log_scroll = start
            cur_y = ly
            for it in tl[start:start + max_rows]:
                rrect(cr, pad, cur_y, cw, row_h, 8)
                set_col(cr, T['card']); cr.fill_preserve()
                set_col(cr, T['line']); cr.stroke()
                dcol = T.get(EV_COL.get(it.get('type'), 'teal'), T['teal'])
                cr.arc(pad + 13, cur_y + row_h / 2, 4.0, 0, 2 * math.pi)
                set_col(cr, dcol); cr.fill()
                self._text(cr, fmt_t(it.get('ts')), pad + 24, cur_y + 7, 42, 11, T['muted'], bold=True)
                self._text(cr, describe_event(it), pad + 68, cur_y + 6, cw - 76, 11.5, T['ink'], bold=True)
                cur_y += row_h + 4

        else:  # sys logs
            rrect(cr, pad, ly, cw, lh, 9)
            set_col(cr, T['term_bg']); cr.fill_preserve()
            set_col(cr, T['line']); cr.stroke()
            lines = slogs if slogs else [{'sev': 'info', 'text': '近 6 小时无匹配日志（运行健康）。'}]
            line_h = 16
            max_l = max(1, (lh - 10) // line_h)
            start = max(0, len(lines) - max_l - self.log_scroll)
            cur_y = ly + 5
            for ln in lines[start:start + max_l]:
                sev = ln.get('sev')
                col = _hex('#fda4af') if sev == 'err' else (_hex('#fde68a') if sev == 'warn' else T['term_ink'])
                self._text(cr, ln.get('text', ''), pad + 8, cur_y, cw - 16, 10.5, col, mono=True)
                cur_y += line_h

    def _draw_page_quick(self, cr, T, by, bh):
        pad = 8
        gap = 7
        cw = self.w - pad * 2
        ch = bh - 10
        tw = (cw - gap * 3) // 4
        th = (ch - gap) // 2

        items = [
            ('feed60', 'bottle', '60ml', '瓶喂', 'sky', lambda: self.act_care_log('feed_bottle', 60)),
            ('feed90', 'bottle', '90ml', '瓶喂', 'sky', lambda: self.act_care_log('feed_bottle', 90)),
            ('feed120', 'bottle', '120ml', '瓶喂', 'sky', lambda: self.act_care_log('feed_bottle', 120)),
            ('breast', 'heart', '亲喂', '记录一次', 'sky', lambda: self.act_care_log('feed_breast', None)),
            ('wet', 'drop', '尿湿', '一点即记', 'teal', lambda: self.act_care_log('diaper_wet', None)),
            ('dirty', 'diaper', '大便', '金黄软便', 'amber', lambda: self.act_care_log('diaper_dirty', None, '金黄软便')),
            ('priv', 'lock', '私密', '30分跳过云', 'plum', lambda: self.act_care_log('private', None, '30分钟私密', True)),
            ('happy', 'sparkle', '开心', '收藏瞬间', 'sage', lambda: self.act_care_log('happy_moment', None, '开心瞬间')),
        ]
        for i, (bid, ico, lbl, sub, cname, cb) in enumerate(items):
            r_idx, c_idx = divmod(i, 4)
            x = pad + c_idx * (tw + gap)
            y = by + 5 + r_idx * (th + gap)
            self._draw_btn(cr, f'qk_{bid}', (x, y, tw, th), T[f'{cname}_bg'], T[f'{cname}_bd'], radius=13, cb=cb)
            fg = T[cname]
            draw_icon(cr, ico, x + (tw - 26) // 2, y + 16, 26, fg)
            self._text(cr, lbl, x, y + 48, tw, 15.5, fg, bold=True, align='center')
            self._text(cr, sub, x, y + 70, tw, 10.5, T['muted'], bold=True, align='center')

    def _draw_page_cfg(self, cr, T, by, bh, sy):
        pad = 8
        y0 = by + 5
        ch = bh - 10
        left_w = 258
        right_x = pad + left_w + 8
        right_w = self.w - pad - right_x

        th = sy.get('thermal') or {}
        bpu = sy.get('bpu') or {}
        cpu = sy.get('cpu') or {}
        mem = sy.get('memory') or {}
        net = sy.get('network') or {}
        dd = (sy.get('disks') or {}).get('data') or {}
        bk = (sy.get('disks') or {}).get('breakdown') or {}
        svcs = sy.get('services') or []
        act_cnt = sum(1 for s in svcs if s.get('active'))
        ip = sy.get('lan_ip') or '127.0.0.1'

        cards = [
            ('板卡温度', f"{th.get('cpu_c', '--')}°C", f"BPU {th.get('bpu_c','--')}° · DDR {th.get('ddr_c','--')}°"),
            ('BPU 算力', f"{bpu.get('pct', 0)}%" if bpu.get('available') else 'N/A',
             f"{bpu.get('cur_freq_mhz','-')}MHz · {bpu.get('last_infer_ms','-')}ms"),
            ('CPU 占用', f"{cpu.get('pct', '--')}%",
             f"负载 {cpu['load_avg'][0]:.2f}" if cpu.get('load_avg') else '-'),
            ('内存占用', f"{mem.get('used_pct', '--')}%",
             f"{mem['used_mib']/1024:.1f}/{mem['total_mib']/1024:.1f}G" if mem.get('used_mib') else '-'),
            ('Wi-Fi/带宽', f"↓{net['rx_mbps']}M" if net.get('rx_mbps') is not None else '-',
             f"Wi-Fi {net['wifi']['rssi_dbm']}dBm" if net.get('wifi') else ip),
            ('2TB 硬盘', bk.get('data_human') or '-',
             f"余 {dd.get('free_gib','-')}G · {bk.get('clips_count',0)}段"),
        ]
        bw = (left_w - 5) // 2
        bh_c = 54
        for idx, (lbl, val, sub) in enumerate(cards):
            ri, ci = divmod(idx, 2)
            cx = pad + ci * (bw + 5)
            cy = y0 + ri * (bh_c + 5)
            rrect(cr, cx, cy, bw, bh_c, 9)
            set_col(cr, T['card']); cr.fill_preserve()
            set_col(cr, T['line']); cr.stroke()
            self._text(cr, lbl, cx + 7, cy + 4, bw - 14, 10, T['muted'], bold=True)
            self._text(cr, val, cx + 7, cy + 18, bw - 14, 14, T['ink'], bold=True)
            self._text(cr, sub, cx + 7, cy + 37, bw - 14, 9.5, T['muted'], bold=True)

        sy_y = y0 + 3 * (bh_c + 5)
        sy_h = max(28, ch - 3 * (bh_c + 5))
        rrect(cr, pad, sy_y, left_w, sy_h, 9)
        set_col(cr, T['card']); cr.fill_preserve()
        set_col(cr, T['line']); cr.stroke()
        self._text(cr, f"服务 {act_cnt}/{len(svcs)} 在线 · 运行 {sy.get('uptime_human') or '-'}",
                   pad + 8, sy_y + 6, left_w - 16, 10.5, T['sage'] if act_cnt == len(svcs) else T['amber'], bold=True)
        self._text(cr, f"手机主站 http://{ip}:8088",
                   pad + 8, sy_y + 23, left_w - 16, 10.5, T['ink'], bold=True)

        # Right 2x4 Controls
        ctrls = [
            ('wifi', 'wifi', 'Wi-Fi配网', 'teal', True, self.act_open_wifi),
            ('mute', 'bellOff', '静音15分', 'amber', False,
             lambda: self.act_simple_post('/api/alerts/mute', {'minutes': 15}, '已静音 15 分钟', '静音失败')),
            ('ack', 'check', '告警消警', None, False,
             lambda: self.act_simple_post('/api/alerts/ack', {}, '全部告警已消警', '消警失败')),
            ('audit', 'shield', '7项自检', 'teal', False, self.act_run_audit),
            ('lock', 'pin', '锁定机位', None, False,
             lambda: self.act_simple_post('/api/camera/lock_home', {}, '婴儿床机位已锁定', '锁定失败')),
            ('home', 'target', '云台归位', None, False,
             lambda: self.act_simple_post('/api/camera/goto_home', {}, '已发送云台归位', '归位失败')),
            ('theme', 'moon', '日夜主题', None, True, self.act_toggle_theme),
            ('ref', 'refresh', '刷新全部', None, True, lambda: self._refresh_now(True)),
        ]
        cw_b = (right_w - 5) // 2
        ch_b = (ch - 15) // 4
        for idx, (cid, ico, lbl, cname, inst, cb) in enumerate(ctrls):
            ri, ci = divmod(idx, 2)
            bx = right_x + ci * (cw_b + 5)
            by_b = y0 + ri * (ch_b + 5)
            bg = T[f'{cname}_bg'] if cname else T['card']
            bd = T[f'{cname}_bd'] if cname else T['line']
            fg = T[cname] if cname else T['ink']
            self._draw_btn(cr, f'ctl_{cid}', (bx, by_b, cw_b, ch_b), bg, bd, radius=10, instant=inst, cb=cb)
            draw_icon(cr, ico, bx + 8, by_b + (ch_b - 13) // 2, 13, fg)
            self._text(cr, lbl, bx + 24, by_b + (ch_b - 15) // 2, cw_b - 28, 11.5, fg, bold=True)

    def _draw_bottom_nav(self, cr, T, pend):
        ny = self.h - 52
        set_col(cr, T['card'])
        cr.rectangle(0, ny, self.w, 52)
        cr.fill()
        set_col(cr, T['line'])
        cr.set_line_width(1.0)
        cr.move_to(0, ny + 0.5); cr.line_to(self.w, ny + 0.5); cr.stroke()

        tabs = [
            ('ov', 'baby', '宝宝'),
            ('logs', 'list', '动态'),
            ('quick', 'bottle', '快记'),
            ('cfg', 'gear', '设备'),
        ]
        tw = self.w // 4
        for i, (tid, ico, lbl) in enumerate(tabs):
            x = i * tw
            rect = (x, ny, tw, 52)
            self._reg(f'nav_{tid}', rect, lambda t=tid: self.act_switch_tab(t), instant=True)
            active = (self.tab == tid)
            if active:
                set_col(cr, T['teal_bg'])
                cr.rectangle(x, ny, tw, 52); cr.fill()
                set_col(cr, T['teal'])
                cr.rectangle(x, ny, tw, 2.5); cr.fill()
            fg = T['teal'] if active else T['muted']
            draw_icon(cr, ico, x + (tw - 19) // 2, ny + 8, 19, fg)
            self._text(cr, lbl, x, ny + 31, tw, 11.5, fg, bold=True, align='center')
            if tid == 'logs' and pend > 0:
                rrect(cr, x + tw - 42, ny + 5, 18, 15, 7.5)
                set_col(cr, T['rose']); cr.fill()
                self._text(cr, str(min(99, pend)), x + tw - 42, ny + 6, 18, 10, (1, 1, 1), bold=True, align='center')

    def _draw_wifi_modal(self, cr, T, wf, wnets):
        pad = 8
        cw = self.w - pad * 2
        draw_icon(cr, 'wifi', pad, 9, 15, T['teal'])
        self._text(cr, 'Wi-Fi 与离线热点配网', pad + 20, 8, 175, 13, T['ink'], bold=True)

        btns = [
            ('ws', '扫描', 'teal', 48, True, self.act_scan_wifi),
            ('wa', '开热点', 'amber', 56, False, lambda: self.act_toggle_ap(True)),
            ('wc', '连WiFi', None, 56, False, lambda: self.act_toggle_ap(False)),
            ('wx', '关闭', 'rose', 48, True, lambda: (setattr(self, 'modal', None), self.redraw_full())),
        ]
        bx = self.w - pad
        for bid, lbl, cname, bw, inst, cb in reversed(btns):
            bx -= bw
            bg = T[f'{cname}_bg'] if cname else T['card2']
            bd = T[f'{cname}_bd'] if cname else T['line']
            fg = T[cname] if cname else T['ink']
            self._draw_btn(cr, bid, (bx, 5, bw, 25), bg, bd, radius=8, instant=inst, cb=cb)
            self._text(cr, lbl, bx, 10, bw, 11, fg, bold=True, align='center')
            bx -= 5

        # Status pair
        hw = (cw - 6) // 2
        rrect(cr, pad, 36, hw, 42, 9)
        set_col(cr, T['card']); cr.fill_preserve()
        set_col(cr, T['line']); cr.stroke()
        if wf.get('ap_active'):
            l1 = '[热点模式] 离线配网中'
            l2 = f"IP: {wf.get('ip') or wf.get('ap_ip', '10.42.0.1')}"
        else:
            st_t = '[已联网]' if wf.get('online') else '[离线]'
            l1 = f"{st_t} {wf.get('ssid') or '-'}"
            sig = f" {wf['rssi_dbm']}dBm" if wf.get('rssi_dbm') is not None else ''
            l2 = f"IP: {wf.get('ip') or '-'}{sig}"
        self._text(cr, l1, pad + 8, 41, hw - 16, 11.5, T['ink'], bold=True)
        self._text(cr, l2, pad + 8, 59, hw - 16, 11, T['muted'], bold=True)

        ax = pad + hw + 6
        rrect(cr, ax, 36, cw - hw - 6, 42, 9)
        set_col(cr, T['card']); cr.fill_preserve()
        set_col(cr, T['line']); cr.stroke()
        self._text(cr, '手机连热点配网', ax + 8, 41, cw - hw - 22, 11.5, T['ink'], bold=True)
        self._text(cr, f"{wf.get('ap_ssid', '-')} · 密码 {wf.get('ap_password', '-')}",
                   ax + 8, 59, cw - hw - 22, 11, T['teal'], bold=True)

        # Network list / status message
        ly = 84
        if self.wifi_busy_msg:
            rrect(cr, pad, ly, cw, 44, 9)
            set_col(cr, T['card']); cr.fill_preserve()
            set_col(cr, T['teal_bd']); cr.stroke()
            self._text(cr, self.wifi_busy_msg, pad + 10, ly + 13, cw - 20, 11.5, T['ink'], bold=True)
            return

        row_h = 34
        max_r = (self.h - ly - 8) // (row_h + 5)
        start = min(self.wifi_scroll, max(0, len(wnets) - max_r))
        self.wifi_scroll = start
        cur_y = ly
        for i, n in enumerate(wnets[start:start + max_r]):
            ssid = n.get('ssid') or ''
            sec = '纯WPA3' if n.get('wpa3_only') else (n.get('security') if n.get('security') and n.get('security') != 'OPEN' else '开放')
            self._draw_btn(cr, f'wn_{i}', (pad, cur_y, cw, row_h), T['card'], T['line'], radius=9,
                           cb=lambda s=ssid: self.act_open_kb(s))
            prefix = '[当前] ' if n.get('in_use') else ''
            self._text(cr, f'{prefix}{ssid}', pad + 10, cur_y + 9, cw - 120, 12.5, T['ink'], bold=True)
            self._text(cr, f"{sec}  {n.get('signal', 0)}%", pad + cw - 110, cur_y + 10, 100, 11, T['muted'], bold=True, align='right')
            cur_y += row_h + 5

    def _draw_kb_modal(self, cr, T):
        pad = 6
        cw = self.w - pad * 2
        self._text(cr, f'连接 Wi-Fi：{self.kb_ssid}', pad, 6, 290, 12.5, T['ink'], bold=True)
        self._draw_btn(cr, 'kb_case', (self.w - 146, 3, 84, 24), T['card2'], T['line'], radius=7, instant=True,
                       cb=lambda: (setattr(self, 'kb_mode', (self.kb_mode + 1) % len(KB_LAYOUTS)), self.redraw_full()))
        self._text(cr, '大小写/符号', self.w - 146, 8, 84, 10.5, T['ink'], bold=True, align='center')
        self._draw_btn(cr, 'kb_cancel', (self.w - 58, 3, 52, 24), T['rose_bg'], T['rose_bd'], radius=7, instant=True,
                       cb=lambda: (setattr(self, 'modal', 'wifi'), self.redraw_full()))
        self._text(cr, '取消', self.w - 58, 8, 52, 11, T['rose'], bold=True, align='center')

        # Password box
        rrect(cr, pad, 31, cw, 32, 8)
        set_col(cr, T['card']); cr.fill_preserve()
        set_col(cr, T['teal']); cr.set_line_width(1.2); cr.stroke()
        ptxt = self.kb_val if self.kb_val else '（点击下方按键输入密码，空密码可直接连接）'
        self._text(cr, ptxt, pad + 10, 39, cw - 72, 13, T['ink'] if self.kb_val else T['muted'], bold=True)
        self._draw_btn(cr, 'kb_bs', (self.w - pad - 54, 34, 50, 26), T['card2'], T['line'], radius=7,
                       instant=True, cb=self.act_kb_back)
        self._text(cr, '退格', self.w - pad - 54, 40, 50, 11, T['ink'], bold=True, align='center')

        # 4 Keyboard Rows (Instant Touch-Down Keystrokes!)
        rows = KB_LAYOUTS[self.kb_mode]
        ky = 69
        kh = (self.h - ky - 6 - 3 * 4) // 4
        for r_idx, row_chars in enumerate(rows):
            n_cols = len(row_chars) + (2 if r_idx == len(rows) - 1 else 0)
            kw = (cw - (n_cols - 1) * 3) / float(n_cols)
            kx = float(pad)
            for c_idx, ch in enumerate(row_chars):
                rect = (int(kx), ky, int(kw), kh)
                self._draw_btn(cr, f'k_{r_idx}_{c_idx}', rect, T['card'], T['line'], radius=7,
                               instant=True, cb=lambda c=ch: self.act_kb_key(c))
                self._text(cr, ch, rect[0], ky + (kh - 16) // 2, rect[2], 14, T['ink'], bold=True, align='center')
                kx += kw + 3
            if r_idx == len(rows) - 1:
                sub_w = self.w - pad - int(kx)
                rect = (int(kx), ky, sub_w, kh)
                self._draw_btn(cr, 'kb_go', rect, T['teal'], T['teal'], radius=7,
                               cb=self.act_kb_submit)
                self._text(cr, '连接', rect[0], ky + (kh - 16) // 2, rect[2], 13, _hex('#042f2e'), bold=True, align='center')
            ky += kh + 4

    def _draw_toast(self, cr, T):
        if not self.toast_msg or time.monotonic() > self.toast_until:
            return
        ty = self.h - 90
        has_undo = self.toast_undo_id is not None
        tw = min(self.w - 28, len(self.toast_msg) * 12 + (88 if has_undo else 34))
        tx = (self.w - tw) // 2
        rrect(cr, tx, ty, tw, 32, 16)
        set_col(cr, T['toast_bg']); cr.fill_preserve()
        set_col(cr, T['teal_bd']); cr.set_line_width(1.2); cr.stroke()
        self._text(cr, self.toast_msg, tx + 14, ty + 8, tw - (78 if has_undo else 28), 12, T['toast_ink'], bold=True)
        if has_undo:
            urect = (tx + tw - 58, ty + 4, 50, 24)
            lid = self.toast_undo_id
            self._draw_btn(cr, 'toast_undo', urect, T['teal'], T['teal'], radius=12,
                           instant=True, cb=lambda i=lid: self.act_undo_log(i))
            self._text(cr, '撤销', urect[0], ty + 9, 50, 11.5, _hex('#042f2e'), bold=True, align='center')

    # -----------------------------------------------------------------------
    # Offscreen Micro-Benchmark & Main Entrypoint
    # -----------------------------------------------------------------------
    def _start_ipc_server(self):
        if self.windowed:
            return
        try:
            if os.path.exists(KIOSK_SOCK):
                os.unlink(KIOSK_SOCK)
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(KIOSK_SOCK)
            srv.listen(4)
            srv.settimeout(1.0)
        except OSError:
            return

        def _serve():
            try:
                while not self._stop.is_set():
                    try:
                        conn, _ = srv.accept()
                    except socket.timeout:
                        continue
                    except OSError:
                        break
                    try:
                        data = conn.recv(32)
                        conn.close()
                        if data.startswith(b'SHOW'):
                            GLib.idle_add(self.show_kiosk)
                    except OSError:
                        pass
            finally:
                try:
                    srv.close()
                    if os.path.exists(KIOSK_SOCK):
                        os.unlink(KIOSK_SOCK)
                except OSError:
                    pass

        threading.Thread(target=_serve, daemon=True).start()

    def run_benchmark(self):
        """Measure cold paint + warm cached tab-switch + button-press highlight latency (ms)."""
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, self.w, self.h)
        cr = cairo.Context(surf)
        times = {}
        self._surf_cache.clear()
        for tab in ('ov', 'logs', 'quick', 'cfg'):
            self.tab = tab
            t0 = time.perf_counter()
            self._on_draw(self.area, cr)
            times[f'{tab}_cold'] = round((time.perf_counter() - t0) * 1000.0, 2)
        # Warm cached tab switching (exact real user experience!)
        t0 = time.perf_counter()
        for _ in range(20):
            for tab in ('ov', 'logs', 'quick', 'cfg'):
                self.tab = tab
                self._on_draw(self.area, cr)
        times['tab_switch_cached_avg'] = round((time.perf_counter() - t0) * 1000.0 / 80.0, 2)
        # Button press highlight over cached surface
        self.tab = 'quick'
        self.pressed_rect = (8, 37, 110, 106)
        cr.save()
        cr.rectangle(8, 37, 110, 106)
        cr.clip()
        t0 = time.perf_counter()
        for _ in range(40):
            self._on_draw(self.area, cr)
        times['button_press_cached'] = round((time.perf_counter() - t0) * 1000.0 / 40.0, 2)
        cr.restore()
        self.pressed_rect = None
        return times

    def run(self):
        self._start_ipc_server()
        threading.Thread(target=self._poll_loop, daemon=True).start()
        # Tick clock every 15s (localized top-bar redraw only when minute changes)
        GLib.timeout_add_seconds(15, lambda: (self.redraw_rect((340, 0, 60, 32)), True)[1])
        self.win.show_all()
        if not self.windowed:
            self.win.fullscreen()
        signal.signal(signal.SIGINT, lambda *_: GLib.idle_add(self._on_quit))
        signal.signal(signal.SIGTERM, lambda *_: GLib.idle_add(self._on_quit))
        Gtk.main()
        return 0
