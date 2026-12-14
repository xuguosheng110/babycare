"""Panel config store: whitelisted JSON configs with type-checked saves,
timestamped backups, one-click rollback, and staged (two-step) actions for
camera source changes and service restarts."""
import datetime
import json
import os
import re
import shutil
import subprocess
import time

EDITABLE = {            # name -> (file, service that must restart to pick it up)
    'perception': ('perception.json', 'babycare-gate'),
    'cry': ('cry.json', 'babycare-gate'),
    'sleep': ('sleep.json', 'babycare-gate'),
    'faceid': ('faceid.json', 'babycare-gate'),
    'dosod': ('dosod.json', 'babycare-gate'),
    'alerts': ('alerts.json', 'babycare-alerts'),
}
GO2RTC = 'go2rtc.yaml'
SERVICES = ('babycare-gate', 'babycare-go2rtc', 'babycare-alerts')
SRC_RE = re.compile(r'^(?P<ind>\s+)pixy:\s*(?P<src>\S.*)$', re.M)


def _ts():
    return datetime.datetime.now().strftime('%Y%m%d-%H%M%S')


def check_types(new, old, path=''):
    """Same keys may change value but not type (int<->float allowed). New keys
    allowed only where old is absent (file created from defaults)."""
    errs = []
    if old is None:
        return errs
    if isinstance(old, dict):
        if not isinstance(new, dict):
            return ['%s: 应为对象' % (path or '/')]
        for k, v in new.items():
            if k in old:
                errs += check_types(v, old[k], path + '/' + k)
        return errs
    num = (int, float)
    if isinstance(old, bool) or isinstance(new, bool):
        ok = isinstance(new, bool) == isinstance(old, bool) or old is None
    elif isinstance(old, num):
        ok = isinstance(new, num)
    elif isinstance(old, list):
        ok = isinstance(new, list) or new is None
    else:
        ok = new is None or isinstance(new, type(old))
    if not ok:
        errs.append('%s: 类型应为 %s' % (path, type(old).__name__))
    return errs


def validate_roi(roi):
    if roi is None:
        return None
    if (not isinstance(roi, list) or len(roi) != 4 or
            not all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in roi)):
        raise ValueError('ROI 需为 [x1,y1,x2,y2]，0..1')
    x1, y1, x2, y2 = roi
    if x2 - x1 < 0.02 or y2 - y1 < 0.02:
        raise ValueError('ROI 太小')
    return [round(float(v), 4) for v in roi]


class ConfigStore:
    def __init__(self, etc_dir, backup_dir, allow_actions=False, defaults=None):
        self.etc, self.bak = etc_dir, backup_dir
        os.makedirs(backup_dir, mode=0o700, exist_ok=True)
        self.allow_actions = allow_actions
        self.defaults = defaults or {}
        self.pending_path = os.path.join(backup_dir, 'pending.json')

    def path(self, name):
        if name == 'go2rtc':
            return os.path.join(self.etc, GO2RTC)
        if name not in EDITABLE:
            raise KeyError(name)
        return os.path.join(self.etc, EDITABLE[name][0])

    def read(self, name):
        p = self.path(name)
        if not os.path.exists(p):
            return {'exists': False, 'data': self.defaults.get(name)}
        with open(p) as f:
            return {'exists': True, 'data': json.load(f)}

    def backup(self, name):
        p = self.path(name)
        if not os.path.exists(p):
            return None
        dst = os.path.join(self.bak, '%s.%s' % (os.path.basename(p), _ts()))
        n = 0
        while os.path.exists(dst):
            n += 1
            dst = '%s.%d' % (dst.rsplit('.', 1)[0] if n > 1 else dst, n)
        shutil.copy2(p, dst)
        return dst

    def backups(self, name):
        base = os.path.basename(self.path(name)) + '.'
        return sorted((f for f in os.listdir(self.bak) if f.startswith(base)), reverse=True)

    def _write(self, p, text):
        tmp = p + '.panel-tmp'
        with open(tmp, 'w') as f:
            f.write(text)
        if os.path.exists(p):
            shutil.copymode(p, tmp)
        os.replace(tmp, p)

    def save(self, name, data):
        cur = self.read(name)
        old = cur['data'] if cur['exists'] else self.defaults.get(name)
        errs = check_types(data, old)
        if name == 'sleep' and isinstance(data, dict) and 'sleep_roi' in data:
            data['sleep_roi'] = validate_roi(data['sleep_roi'])
        if errs:
            raise ValueError('; '.join(errs))
        b = self.backup(name)
        self._write(self.path(name), json.dumps(data, ensure_ascii=False, indent=2) + '\n')
        self.stage({'type': 'restart', 'service': EDITABLE[name][1], 'reason': '%s 已保存' % name})
        return b

    def set_roi(self, roi):
        cur = self.read('sleep')
        data = cur['data'] or {}
        data['sleep_roi'] = validate_roi(roi)
        return self.save('sleep', data)

    def rollback(self, name, backup_file):
        if '/' in backup_file or not backup_file.startswith(os.path.basename(self.path(name)) + '.'):
            raise ValueError('bad backup name')
        src = os.path.join(self.bak, backup_file)
        if not os.path.exists(src):
            raise FileNotFoundError(backup_file)
        b = self.backup(name)
        shutil.copy2(src, self.path(name))
        svc = EDITABLE[name][1] if name in EDITABLE else 'babycare-go2rtc'
        self.stage({'type': 'restart', 'service': svc, 'reason': '%s 已回滚到 %s' % (name, backup_file)})
        return b

    # camera source (go2rtc.yaml `pixy:` line)
    def camera(self):
        with open(self.path('go2rtc')) as f:
            m = SRC_RE.search(f.read())
        return m.group('src').strip() if m else None

    def stage_camera(self, src):
        src = src.strip()
        if not (src.startswith('rtsp://') or src.startswith('v4l2:') or src.startswith('ffmpeg:')):
            raise ValueError('仅支持 rtsp:// 、v4l2: 或 ffmpeg: 源')
        if any(c in src for c in '\n\r"\''):
            raise ValueError('非法字符')
        with open(self.path('go2rtc')) as f:
            text = f.read()
        if not SRC_RE.search(text):
            raise ValueError('go2rtc.yaml 中未找到 pixy 源')
        new = SRC_RE.sub(lambda m: '%spixy: %s' % (m.group('ind'), src), text, count=1)
        pend = os.path.join(self.bak, 'go2rtc.yaml.pending')
        with open(pend, 'w') as f:
            f.write(new)
        os.chmod(pend, 0o600)
        self.stage({'type': 'camera', 'service': 'babycare-go2rtc', 'src': src,
                    'reason': '摄像头源改为 %s' % _mask(src)})

    # pending actions (need second confirmation)
    def pending(self):
        if not os.path.exists(self.pending_path):
            return []
        with open(self.pending_path) as f:
            return json.load(f)

    def pending_public(self):
        return [dict(a, src=_mask(a['src'])) if 'src' in a else a for a in self.pending()]

    def stage(self, act):
        acts = [a for a in self.pending() if not (a['type'] == act['type'] and a['service'] == act['service'])]
        act = dict(act, id='%d' % (time.time() * 1000), staged=time.time())
        acts.append(act)
        with open(self.pending_path, 'w') as f:
            json.dump(acts, f, ensure_ascii=False)
        os.chmod(self.pending_path, 0o600)
        return act

    def discard(self, aid):
        acts = [a for a in self.pending() if a['id'] != aid]
        with open(self.pending_path, 'w') as f:
            json.dump(acts, f, ensure_ascii=False)

    def apply(self, aid, runner=None):
        """Apply a staged action. Without allow_actions it is a dry-run that
        reports what would be executed (used during board self-tests)."""
        acts = self.pending()
        act = next((a for a in acts if a['id'] == aid), None)
        if act is None:
            raise KeyError(aid)
        if act['service'] not in SERVICES:
            raise ValueError('service not allowed')
        steps = []
        if act['type'] == 'camera':
            steps.append('backup+replace %s' % self.path('go2rtc'))
        steps.append('systemctl restart %s' % act['service'])
        result = {'dry_run': not self.allow_actions, 'steps': steps}
        if self.allow_actions:
            if act['type'] == 'camera':
                result['backup'] = self.backup('go2rtc')
                shutil.copy2(os.path.join(self.bak, 'go2rtc.yaml.pending'), self.path('go2rtc'))
            run = runner or (lambda cmd: subprocess.run(cmd, capture_output=True, text=True, timeout=60))
            r = run(['systemctl', 'restart', act['service']])
            result['rc'] = r.returncode
            result['stderr'] = (r.stderr or '')[-500:]
        self.discard(aid)
        return result


def _mask(src):
    return re.sub(r'//([^:/@]+):([^@]+)@', r'//\1:***@', src)


def test_rtsp(url, timeout_s=8, snapshot=None):
    """ffprobe the URL (TCP), optionally grab one JPEG. Never touches go2rtc."""
    if not url.startswith('rtsp://'):
        raise ValueError('需要 rtsp:// 地址')
    # ffmpeg 4.4: for RTSP `-timeout` means *listen* mode; `-stimeout` is the socket timeout (us).
    cmd = ['ffprobe', '-v', 'error', '-rtsp_transport', 'tcp', '-stimeout', str(timeout_s * 1000000),
           '-select_streams', 'v:0', '-show_entries', 'stream=codec_name,width,height,avg_frame_rate',
           '-of', 'json', url]
    t0 = time.monotonic()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s + 4)
    except subprocess.TimeoutExpired:
        return {'ok': False, 'error': '超时', 'ms': int((time.monotonic() - t0) * 1000)}
    out = {'ok': r.returncode == 0, 'ms': int((time.monotonic() - t0) * 1000)}
    if r.returncode == 0:
        st = (json.loads(r.stdout or '{}').get('streams') or [{}])[0]
        out.update(st)
        if snapshot:
            s = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-rtsp_transport', 'tcp',
                                '-stimeout', str(timeout_s * 1000000), '-i', url,
                                '-frames:v', '1', '-y', snapshot], capture_output=True, timeout=timeout_s + 4)
            out['snapshot'] = s.returncode == 0
    else:
        out['error'] = _mask((r.stderr or '').strip()[-300:])
    return out
