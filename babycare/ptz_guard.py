"""ONVIF PTZ Home-Preset Guard for Babycare 2.0 (pure Python stdlib).

Prevents PTZ cameras (such as TP-LINK IPC on port 2020) from drifting off the
baby crib due to accidental auto-tracking, bumps, or reboot homing:
  * ``set_home_preset()`` saves current physical pan/tilt angle into ONVIF
    preset (default token '1') AND captures a visual reference frame.
  * ``goto_home_preset()`` commands the camera back to the saved crib preset.
  * ``PtzAutoRecenter`` rate-limits automatic recovery when ``CameraShiftDetector``
    reports sustained geometric drift, preventing motor hunting loops.
"""
import base64
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
import re
import time
import urllib.parse
import urllib.request

log = logging.getLogger('babycare.ptz_guard')

DEFAULTS = {
    'enabled': True,
    'onvif_port': 2020,
    'profile_token': 'profile_1',
    'home_preset_token': '1',
    'home_preset_name': 'babycare_crib',
    'auto_recenter': True,
    'recenter_cooldown_s': 60.0,
    'go2rtc_config': '/etc/babycare/go2rtc.yaml',
    'ref_frame_path': '/var/lib/babycare/camera-ref.jpg',
    'shift_status_path': '/run/babycare/camera-shift.json',
}


def load_ptz_config(path='/etc/babycare/ptz.json'):
    cfg = dict(DEFAULTS)
    if path and os.path.isfile(path):
        try:
            data = json.loads(open(path, encoding='utf-8').read())
            if isinstance(data, dict):
                cfg.update({k: data[k] for k in cfg if k in data})
        except (OSError, json.JSONDecodeError, TypeError):
            pass
    return cfg


def parse_ipc_creds_from_go2rtc(go2rtc_yaml_path='/etc/babycare/go2rtc.yaml'):
    """Extract (host, user, password) from local 0600 go2rtc.yaml (never logged)."""
    try:
        txt = open(go2rtc_yaml_path, encoding='utf-8').read()
    except OSError:
        return None, None, None
    m = re.search(r'rtsp://([^:@\s"\']+):([^@\s"\']+)@([^:/\s"\']+):', txt)
    if not m:
        return None, None, None
    return m.group(3), urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2))


def build_wsse_envelope(user, password, body_xml, nonce=None, created=None):
    raw_nonce = os.urandom(16) if nonce is None else nonce
    ts_str = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ') if created is None else created
    digest = base64.b64encode(
        hashlib.sha1(raw_nonce + ts_str.encode('utf-8') + password.encode('utf-8')).digest()
    ).decode('ascii')
    nonce_b64 = base64.b64encode(raw_nonce).decode('ascii')
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"'
        ' xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"'
        ' xmlns:wsu="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd">'
        '<s:Header><wsse:Security s:mustUnderstand="1"><wsse:UsernameToken>'
        f'<wsse:Username>{user}</wsse:Username>'
        '<wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">'
        f'{digest}</wsse:Password>'
        '<wsse:Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">'
        f'{nonce_b64}</wsse:Nonce>'
        f'<wsu:Created>{ts_str}</wsu:Created>'
        '</wsse:UsernameToken></wsse:Security></s:Header>'
        f'<s:Body>{body_xml}</s:Body></s:Envelope>'
    )


class OnvifPtzClient:
    """Minimal ONVIF PTZ preset controller (TP-LINK port 2020 & standard ONVIF)."""

    def __init__(self, host, user, password, *, port=2020, profile_token='profile_1',
                 service_path='/onvif/service', timeout_s=5.0, opener=None):
        self.host = host
        self.user = user
        self.password = password
        self.port = int(port)
        self.profile_token = profile_token
        self.service_path = service_path
        self.timeout_s = float(timeout_s)
        self._opener = opener or urllib.request.urlopen

    @classmethod
    def from_config(cls, cfg=None):
        c = cfg if isinstance(cfg, dict) else load_ptz_config(cfg)
        host, user, pwd = parse_ipc_creds_from_go2rtc(c.get('go2rtc_config', '/etc/babycare/go2rtc.yaml'))
        if not (host and user and pwd):
            return None
        return cls(host, user, pwd, port=c.get('onvif_port', 2020),
                   profile_token=c.get('profile_token', 'profile_1'))

    def _post(self, body_xml, path=None):
        url = f'http://{self.host}:{self.port}{path or self.service_path}'
        env = build_wsse_envelope(self.user, self.password, body_xml)
        req = urllib.request.Request(
            url, data=env.encode('utf-8'),
            headers={'Content-Type': 'application/soap+xml; charset=utf-8'},
            method='POST',
        )
        with self._opener(req, timeout=self.timeout_s) as r:
            return r.status, r.read().decode('utf-8', 'replace')

    def get_presets(self):
        body = (
            '<GetPresets xmlns="http://www.onvif.org/ver20/ptz/wsdl">'
            f'<ProfileToken>{self.profile_token}</ProfileToken></GetPresets>'
        )
        _, xml = self._post(body)
        return re.findall(r'Preset[^>]*token="([^"]+)"[^>]*>.*?<[^>]*Name[^>]*>([^<]*)<', xml, re.S)

    def set_preset(self, token='1', name='babycare_crib'):
        body = (
            '<SetPreset xmlns="http://www.onvif.org/ver20/ptz/wsdl">'
            f'<ProfileToken>{self.profile_token}</ProfileToken>'
            f'<PresetName>{name}</PresetName>'
            f'<PresetToken>{token}</PresetToken></SetPreset>'
        )
        st, xml = self._post(body)
        m = re.search(r'<[^>]*PresetToken[^>]*>([^<]+)<', xml)
        return {'ok': st == 200, 'preset_token': m.group(1) if m else str(token)}

    def goto_preset(self, token='1'):
        body = (
            '<GotoPreset xmlns="http://www.onvif.org/ver20/ptz/wsdl">'
            f'<ProfileToken>{self.profile_token}</ProfileToken>'
            f'<PresetToken>{token}</PresetToken></GotoPreset>'
        )
        st, _ = self._post(body)
        return {'ok': st == 200, 'preset_token': str(token)}


class PtzAutoRecenter:
    """Rate-limited automatic ONVIF recenter triggered when visual drift persists."""

    def __init__(self, cfg=None, client=None):
        self.cfg = cfg if isinstance(cfg, dict) else load_ptz_config(cfg)
        self._client = client
        self.last_recenter_ts = -1e9
        self.recenter_count = 0

    def _get_client(self):
        if self._client is None:
            self._client = OnvifPtzClient.from_config(self.cfg)
        return self._client

    def maybe_recenter(self, shifted, now=None):
        """Return {'attempted': bool, 'ok': bool, 'reason': str}."""
        t = time.time() if now is None else float(now)
        if not shifted:
            return {'attempted': False, 'ok': True, 'reason': 'aligned'}
        if not (self.cfg.get('enabled') and self.cfg.get('auto_recenter')):
            return {'attempted': False, 'ok': False, 'reason': 'disabled'}
        cooldown = float(self.cfg.get('recenter_cooldown_s', 60.0))
        if (t - self.last_recenter_ts) < cooldown:
            return {'attempted': False, 'ok': False, 'reason': 'cooldown'}
        cli = self._get_client()
        if cli is None:
            return {'attempted': False, 'ok': False, 'reason': 'no_credentials'}
        self.last_recenter_ts = t
        try:
            res = cli.goto_preset(self.cfg.get('home_preset_token', '1'))
            if res.get('ok'):
                self.recenter_count += 1
                log.warning('Camera drift detected -> ONVIF GotoPreset(%s) sent (#%d)',
                            self.cfg.get('home_preset_token', '1'), self.recenter_count)
                return {'attempted': True, 'ok': True, 'reason': 'goto_preset_sent'}
            return {'attempted': True, 'ok': False, 'reason': 'onvif_rejected'}
        except Exception as e:
            log.warning('ONVIF auto-recenter failed: %s', e)
            return {'attempted': True, 'ok': False, 'reason': str(e)}
