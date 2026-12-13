"""babycare-panel (8090): LAN-only admin panel. stdlib http.server, no deps
beyond numpy/cv2/hobot_dnn already on the board.

  python3 -m babycare.panel.server --host 0.0.0.0 --port 8090 \
      --etc /etc/babycare --secret /etc/babycare/panel.secret [--allow-actions]

Without --allow-actions, staged camera/restart actions are dry-run only.
"""
import argparse
import base64
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.request
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

from ..plugins.faceid import DEFAULTS as FACE_DEFAULTS, load_faceid_config
from ..plugins.faceid.db import FaceDB, ROLES
from ..profiles import SceneProfileStore, discover_ip_by_mac
from .configs import ConfigStore, test_rtsp

log = logging.getLogger('babycare.panel')
HERE = os.path.dirname(os.path.abspath(__file__))
SESSION_S = 8 * 3600
MAX_BODY = 8 << 20
LAN_NETS = [ipaddress.ip_network(n) for n in
            ('127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '::1/128')]


def ensure_secret(path):
    """Create a random admin password (0600) on first run; return it."""
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as f:
            f.write(secrets.token_urlsafe(12) + '\n')
    os.chmod(path, 0o600)
    with open(path) as f:
        return f.read().strip()


class Enroller:
    """Lazy-loaded detector+embedder for enrolment (separate from the gate)."""
    def __init__(self, cfg, db, frame_url):
        self.cfg, self.db, self.frame_url = cfg, db, frame_url
        self._det = self._emb = None
        self.lock = threading.Lock()

    def _load(self):
        if self._det is None:
            from ..plugins.faceid.detect import FaceDetector
            from ..plugins.faceid.embed import FaceEmbedder
            self._det = FaceDetector(self.cfg['detect_model'], self.cfg['detect_score'],
                                     self.cfg.get('detect_sha256'), max_side=640)
            self._emb = FaceEmbedder(self.cfg['embed_model'], self.cfg.get('embed_sha256'))

    def grab(self):
        import cv2
        with urllib.request.urlopen(self.frame_url, timeout=5) as r:
            data = r.read()
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError('抓帧失败')
        return img

    def analyse(self, img):
        from ..plugins.faceid.detect import assess
        with self.lock:
            self._load()
            faces = self._det.detect(img)
            crops = [assess(img, f, self.cfg['quality']) for f in faces]
        return faces, crops

    def _store(self, pid, face, crop, source):
        import cv2
        with self.lock:
            feat = self._emb.embed([crop])[0]
        ok, jpg = cv2.imencode('.jpg', crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
        return self.db.add_template(pid, feat, face.quality['score'], source, jpg.tobytes() if ok else None)

    def enroll_image(self, pid, img, source='upload'):
        faces, crops = self.analyse(img)
        if not faces:
            return {'ok': False, 'error': '未检测到人脸', 'faces': []}
        i = max(range(len(faces)), key=lambda k: (faces[k].box[2] - faces[k].box[0]))
        f = faces[i]
        res = {'faces': [x.quality for x in faces], 'chosen': f.quality}
        if len(faces) > 1:
            res['warning'] = '图中有 %d 张脸，已取最大的一张' % len(faces)
        if not f.ok:
            res.update(ok=False, error='质量不合格: %s' % ','.join(f.quality['reasons']))
            return res
        res.update(ok=True, template_id=self._store(pid, f, crops[i], source))
        return res

    def capture(self, pid, seconds=10.0, want=8, fps=3.0):
        """Grab live frames, keep the best `want` qualified faces (largest per
        frame), spread over time, skip near-duplicates (cos>0.97)."""
        cands, t_end, n = [], time.time() + seconds, 0
        while time.time() < t_end:
            t0 = time.time()
            img = self.grab()
            n += 1
            faces, crops = self.analyse(img)
            if faces:
                i = max(range(len(faces)), key=lambda k: faces[k].box[2] - faces[k].box[0])
                if faces[i].ok:
                    cands.append((faces[i].quality['score'], faces[i], crops[i]))
            time.sleep(max(0.0, 1.0 / fps - (time.time() - t0)))
        cands.sort(key=lambda c: -c[0])
        kept, feats = [], []
        for score, f, crop in cands:
            with self.lock:
                fe = self._emb.embed([crop])[0]
            if any(float(fe @ g) > 0.97 for g in feats):
                continue
            feats.append(fe)
            kept.append(self._store(pid, f, crop, 'live'))
            if len(kept) >= want:
                break
        return {'ok': bool(kept), 'frames': n, 'qualified': len(cands), 'saved': len(kept),
                'template_ids': kept, 'scores': [round(c[0], 3) for c in cands[:want]],
                'error': None if kept else '没有合格人脸（请正对摄像头、光线充足、靠近一些）'}

    def preview(self):
        import cv2
        img = self.grab()
        faces, crops = self.analyse(img)
        qlist = []
        for f, crop in zip(faces, crops):
            q = dict(f.quality)
            match_info = None
            if f.ok:
                try:
                    with self.lock:
                        feat = self._emb.embed([crop])[0]
                    pid, role, s1, _ = self.db.match(
                        feat, self.cfg.get('match_thres', 0.70), self.cfg.get('match_margin', 0.03))
                    match_info = {
                        'matched': pid is not None,
                        'person_id': pid,
                        'name': self.db.person_name(pid) if pid is not None else None,
                        'role': role,
                        'sim': round(float(s1), 3),
                    }
                except Exception:
                    match_info = None
            q['match'] = match_info
            qlist.append(q)
            x1, y1, x2, y2 = [int(v) for v in f.box]
            c = (0, 210, 90) if f.ok else (0, 60, 235)
            cv2.rectangle(img, (x1, y1), (x2, y2), c, 2)
            for kx, ky in f.kps:
                cv2.circle(img, (int(round(kx)), int(round(ky))), 2, (0, 230, 255), -1)
            lbl = 'q=%.2f' % f.quality['score']
            if match_info:
                lbl += (' ID#%d %.2f' % (match_info['person_id'], match_info['sim'])
                        if match_info['matched'] else ' ? %.2f' % match_info['sim'])
            cv2.putText(img, lbl, (x1, max(14, y1 - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, c, 2)
        h, w = img.shape[:2]
        s = min(1.0, 960.0 / w)
        img = cv2.resize(img, (int(w * s), int(h * s)))
        ok, jpg = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return {'faces': qlist, 'jpg': base64.b64encode(jpg.tobytes()).decode()}


class Panel:
    def __init__(self, args):
        self.args = args
        self.password = ensure_secret(args.secret)
        fcfg = load_faceid_config(os.path.join(args.etc, 'faceid.json'))
        if args.db:
            fcfg['db_path'] = args.db
        for k in ('embed_model', 'detect_model'):
            v = getattr(args, k)
            if v:
                fcfg[k] = v
        self.fcfg = fcfg
        self.db = FaceDB(fcfg['db_path'])
        self.cfgs = ConfigStore(args.etc, args.backup_dir, args.allow_actions,
                                defaults={'faceid': dict(FACE_DEFAULTS)})
        self.profiles = SceneProfileStore(args.etc)
        self.enroller = Enroller(fcfg, self.db, args.frame_url)
        self.sessions = {}
        self.fails = {}
        self.lock = threading.Lock()

    def reload_face_config(self):
        fcfg = load_faceid_config(os.path.join(self.args.etc, 'faceid.json'))
        if self.args.db:
            fcfg['db_path'] = self.args.db
        for k in ('embed_model', 'detect_model'):
            v = getattr(self.args, k)
            if v:
                fcfg[k] = v
        self.fcfg = fcfg
        self.enroller.cfg = fcfg
        return fcfg

    def login(self, ip, pw):
        now = time.time()
        with self.lock:
            f = [t for t in self.fails.get(ip, []) if t > now - 300]
            if len(f) >= 5:
                return None, '失败次数过多，5 分钟后再试'
            if not hmac.compare_digest(pw.encode(), self.password.encode()):
                f.append(now)
                self.fails[ip] = f
                return None, '密码错误'
            self.fails.pop(ip, None)
            sid, csrf = secrets.token_urlsafe(24), secrets.token_urlsafe(16)
            self.sessions = {k: v for k, v in self.sessions.items() if v['exp'] > now}
            self.sessions[sid] = {'csrf': csrf, 'exp': now + SESSION_S}
            return (sid, csrf), None

    def session(self, sid):
        s = self.sessions.get(sid or '')
        return s if s and s['exp'] > time.time() else None


def make_handler(panel):
    routes = []

    def route(method, pattern, auth=True):
        def deco(fn):
            routes.append((method, re.compile('^%s$' % pattern), auth, fn))
            return fn
        return deco

    class H(BaseHTTPRequestHandler):
        server_version = 'babycare-panel'

        def log_message(self, fmt, *a):
            log.info('%s %s', self.client_address[0], fmt % a)

        def _send(self, code, body, ctype='application/json; charset=utf-8', extra=None):
            if not isinstance(body, (bytes, bytearray)):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('X-Content-Type-Options', 'nosniff')
            for k, v in (extra or []):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            n = int(self.headers.get('Content-Length') or 0)
            if n > MAX_BODY:
                raise ValueError('请求太大')
            return self.rfile.read(n) if n else b''

        def _json(self):
            b = self._body()
            return json.loads(b) if b else {}

        def _sid(self):
            c = cookies.SimpleCookie(self.headers.get('Cookie') or '')
            return c['bc_sid'].value if 'bc_sid' in c else None

        def _dispatch(self, method):
            ip = self.client_address[0]
            if not any(ipaddress.ip_address(ip) in n for n in LAN_NETS):
                return self._send(403, {'error': 'LAN only'})
            path = self.path.split('?', 1)[0]
            for m, rx, auth, fn in routes:
                mt = rx.match(path)
                if m != method or not mt:
                    continue
                if auth:
                    s = panel.session(self._sid())
                    if not s:
                        return self._send(401, {'error': '请先登录'})
                    if method != 'GET' and not hmac.compare_digest(
                            self.headers.get('X-CSRF', ''), s['csrf']):
                        return self._send(403, {'error': 'CSRF'})
                try:
                    return fn(self, *mt.groups())
                except (ValueError, KeyError, FileNotFoundError) as e:
                    return self._send(400, {'error': str(e)})
                except Exception as e:
                    log.exception('handler error')
                    return self._send(500, {'error': '%s: %s' % (type(e).__name__, e)})
            self._send(404, {'error': 'not found'})

        def do_GET(self):
            self._dispatch('GET')

        def do_POST(self):
            self._dispatch('POST')

        def do_DELETE(self):
            self._dispatch('DELETE')

        def audit(self, action, detail=''):
            panel.db.audit(self.client_address[0], action, detail)

    # ---- pages / auth
    @route('GET', '/', auth=False)
    def index(h):
        with open(os.path.join(HERE, 'index.html'), 'rb') as f:
            h._send(200, f.read(), 'text/html; charset=utf-8')

    @route('POST', '/api/login', auth=False)
    def login(h):
        r, err = panel.login(h.client_address[0], str(h._json().get('password', '')))
        if err:
            h.audit('login_fail')
            return h._send(401, {'error': err})
        sid, csrf = r
        h.audit('login')
        h._send(200, {'ok': True, 'csrf': csrf},
                extra=[('Set-Cookie', 'bc_sid=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=%d' % (sid, SESSION_S))])

    @route('GET', '/api/me')
    def me(h):
        h._send(200, {'ok': True, 'csrf': panel.session(h._sid())['csrf'], 'dry_run': not panel.cfgs.allow_actions})

    @route('POST', '/api/logout')
    def logout(h):
        panel.sessions.pop(h._sid(), None)
        h._send(200, {'ok': True}, extra=[('Set-Cookie', 'bc_sid=; Max-Age=0; Path=/')])

    # ---- persons / faces
    @route('GET', '/api/persons')
    def persons(h):
        fcfg = panel.reload_face_config()
        ps = panel.db.persons(fcfg['baby_refresh_days'])
        for p in ps:
            p['template_list'] = panel.db.templates(p['id'])
        h._send(200, {'persons': ps, 'roles': ROLES, 'plugin_enabled': bool(fcfg.get('enabled'))})

    @route('POST', '/api/faceid/toggle')
    def toggle_faceid(h):
        d = h._json()
        want = bool(d.get('enabled', True))
        cur = panel.cfgs.read('faceid')['data']
        cur['enabled'] = want
        bak = panel.cfgs.save('faceid', cur)
        panel.reload_face_config()
        applied = None
        if d.get('apply_now', True) and panel.cfgs.allow_actions:
            pends = [a for a in panel.cfgs.pending() if a.get('service') == 'babycare-gate']
            if pends:
                applied = panel.cfgs.apply(pends[-1]['id'])
        h.audit('faceid_toggle', 'enabled=%s applied=%s' % (want, bool(applied)))
        h._send(200, {'ok': True, 'enabled': want, 'backup': bak and os.path.basename(bak), 'applied': applied})

    @route('POST', '/api/persons')
    def add_person(h):
        d = h._json()
        if not d.get('consent'):
            raise ValueError('需勾选同意录入')
        pid = panel.db.add_person(str(d.get('name', '')).strip(), d.get('role'), True, str(d.get('note', ''))[:200])
        h.audit('person_add', '%s %s' % (pid, d.get('role')))
        h._send(200, {'ok': True, 'id': pid})

    @route('POST', r'/api/persons/(\d+)')
    def upd_person(h, pid):
        d = h._json()
        panel.db.update_person(int(pid), **{k: d[k] for k in ('name', 'role', 'note') if k in d})
        h.audit('person_update', pid)
        h._send(200, {'ok': True})

    @route('DELETE', r'/api/persons/(\d+)')
    def del_person(h, pid):
        panel.db.delete_person(int(pid))
        h.audit('person_delete', pid)
        h._send(200, {'ok': True})

    @route('POST', r'/api/persons/(\d+)/upload')
    def upload(h, pid):
        import cv2
        img = cv2.imdecode(np.frombuffer(h._body(), np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError('无法解析图片')
        if max(img.shape[:2]) > 1920:
            s = 1920.0 / max(img.shape[:2])
            img = cv2.resize(img, (int(img.shape[1] * s), int(img.shape[0] * s)))
        r = panel.enroller.enroll_image(int(pid), img)
        h.audit('enroll_upload', '%s ok=%s' % (pid, r['ok']))
        h._send(200, r)

    @route('POST', r'/api/persons/(\d+)/capture')
    def capture(h, pid):
        d = h._json()
        r = panel.enroller.capture(int(pid), min(30.0, float(d.get('seconds', 10))), min(10, int(d.get('want', 8))))
        h.audit('enroll_live', '%s saved=%s' % (pid, r['saved']))
        h._send(200, r)

    @route('DELETE', r'/api/templates/(\d+)')
    def del_tpl(h, tid):
        panel.db.delete_template(int(tid))
        h.audit('template_delete', tid)
        h._send(200, {'ok': True})

    @route('GET', r'/api/templates/(\d+)\.jpg')
    def thumb(h, tid):
        b = panel.db.thumb(int(tid))
        h._send(200 if b else 404, b or b'', 'image/jpeg')

    @route('POST', '/api/faces/wipe')
    def wipe(h):
        if h._json().get('confirm') != 'WIPE':
            raise ValueError('需确认')
        panel.db.wipe()
        h.audit('wipe')
        h._send(200, {'ok': True})

    @route('GET', '/api/live')
    def live(h):
        h._send(200, panel.enroller.preview())

    @route('GET', '/api/frame.jpg')
    def frame(h):
        with urllib.request.urlopen(panel.args.frame_url, timeout=5) as r:
            h._send(200, r.read(), 'image/jpeg')

    @route('GET', '/api/events')
    def events(h):
        h._send(200, {'events': panel.db.events(time.time() - 86400), 'audit': panel.db.audits(50)})

    # ---- configs
    @route('GET', r'/api/config/(\w+)')
    def get_cfg(h, name):
        r = panel.cfgs.read(name)
        r['backups'] = panel.cfgs.backups(name)
        h._send(200, r)

    @route('POST', r'/api/config/(\w+)')
    def save_cfg(h, name):
        b = panel.cfgs.save(name, h._json().get('data'))
        if name == 'faceid':
            panel.reload_face_config()
        h.audit('config_save', '%s backup=%s' % (name, b))
        h._send(200, {'ok': True, 'backup': b and os.path.basename(b)})

    @route('POST', r'/api/config/(\w+)/rollback')
    def rollback(h, name):
        f = h._json().get('backup', '')
        b = panel.cfgs.rollback(name, f)
        if name == 'faceid':
            panel.reload_face_config()
        h.audit('config_rollback', '%s <- %s' % (name, f))
        h._send(200, {'ok': True, 'backup': b and os.path.basename(b)})

    @route('POST', '/api/roi')
    def roi(h):
        b = panel.cfgs.set_roi(h._json().get('roi'))
        h.audit('roi_save', str(b))
        h._send(200, {'ok': True, 'backup': b and os.path.basename(b)})

    @route('GET', '/api/profiles')
    def list_profiles(h):
        names = panel.profiles.list_profiles()
        active = panel.profiles.active_name()
        items = []
        for n in names:
            try:
                p = panel.profiles.get(n)
                mac = p.get('ipc_mac')
                p['discovered_ip'] = discover_ip_by_mac(mac) if mac else None
                items.append(p)
            except Exception:
                continue
        h._send(200, {'active': active, 'profiles': items})

    @route('POST', '/api/profiles/save')
    def save_profile(h):
        d = h._json()
        name = str(d.get('name') or '').strip()
        sleep_data = panel.cfgs.read('sleep')['data']
        payload = {
            'label': str(d.get('label') or name).strip()[:64],
            'sleep_roi': sleep_data.get('sleep_roi'),
            'ipc_mac': str(d.get('ipc_mac') or '').strip() or None,
            'note': str(d.get('note') or '').strip()[:200],
        }
        saved = panel.profiles.save(name, payload)
        h.audit('profile_save', name)
        h._send(200, {'ok': True, 'profile': saved})

    @route('POST', '/api/profiles/activate')
    def activate_profile(h):
        d = h._json()
        name = str(d.get('name') or '').strip()
        prof = panel.profiles.activate(name)
        bak = None
        if 'sleep_roi' in prof:
            bak = panel.cfgs.set_roi(prof.get('sleep_roi'))
        h.audit('profile_activate', name)
        h._send(200, {'ok': True, 'active': name, 'profile': prof,
                      'backup': bak and os.path.basename(bak)})

    @route('GET', '/api/camera')
    def camera(h):
        from .configs import _mask
        src = panel.cfgs.camera()
        h._send(200, {'src': _mask(src or ''), 'backups': panel.cfgs.backups('go2rtc')})

    @route('POST', '/api/camera/test')
    def cam_test(h):
        url = str(h._json().get('url', ''))
        snap = os.path.join(panel.args.backup_dir, 'rtsp-test.jpg')
        if os.path.exists(snap):
            os.remove(snap)
        r = test_rtsp(url, snapshot=snap)
        if r.get('snapshot'):
            with open(snap, 'rb') as f:
                r['jpg'] = base64.b64encode(f.read()).decode()
            os.remove(snap)
        h.audit('camera_test', 'ok=%s' % r['ok'])
        h._send(200, r)

    @route('POST', '/api/camera/stage')
    def cam_stage(h):
        panel.cfgs.stage_camera(str(h._json().get('src', '')))
        h.audit('camera_stage')
        h._send(200, {'ok': True, 'pending': panel.cfgs.pending_public()})

    @route('GET', '/api/pending')
    def pending(h):
        h._send(200, {'pending': panel.cfgs.pending_public(), 'dry_run': not panel.cfgs.allow_actions})

    @route('POST', r'/api/pending/(\d+)/apply')
    def apply(h, aid):
        if h._json().get('confirm') != 'APPLY':
            raise ValueError('需二次确认')
        r = panel.cfgs.apply(aid)
        h.audit('pending_apply', json.dumps(r, ensure_ascii=False))
        h._send(200, r)

    @route('POST', r'/api/pending/(\d+)/discard')
    def discard(h, aid):
        panel.cfgs.discard(aid)
        h.audit('pending_discard', aid)
        h._send(200, {'ok': True})

    return H


def build_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--host', default='0.0.0.0')
    p.add_argument('--port', type=int, default=8090)
    p.add_argument('--etc', default='/etc/babycare')
    p.add_argument('--secret', default='/etc/babycare/panel.secret')
    p.add_argument('--backup-dir', default='/var/lib/babycare/panel/backups')
    p.add_argument('--db', default=None, help='override faceid db_path')
    p.add_argument('--embed-model', default=None)
    p.add_argument('--detect-model', default=None)
    p.add_argument('--frame-url', default='http://127.0.0.1:1984/api/frame.jpeg?src=pixy')
    p.add_argument('--allow-actions', action='store_true', help='really restart services on apply')
    return p.parse_args(argv)


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
    args = build_args(argv)
    panel = Panel(args)
    srv = ThreadingHTTPServer((args.host, args.port), make_handler(panel))
    log.info('panel on %s:%d etc=%s secret=%s dry_run=%s', args.host, args.port, args.etc, args.secret,
             not args.allow_actions)
    srv.serve_forever()


if __name__ == '__main__':
    main()
