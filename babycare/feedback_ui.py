"""Local LAN feedback page for colleague trials.

Listens on a loopback or LAN address (default 0.0.0.0:8099). Serves a single
HTML page: recent events with 「正确 / 误报 / 漏报」buttons + note field, a
「报告漏报」form, FP stats, and a 「导出诊断包」button. No auth — bind to a
trusted network only (or 127.0.0.1). Clips are never served as video over the
page; only paths and pin status are shown.
"""
import argparse
import html
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from string import Template
from urllib.parse import parse_qs, urlsplit

from . import feedback as fb
from .diag_bundle import build_bundle

PAGE = Template('''<!doctype html><html lang=zh-CN><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>babycare 反馈</title>
<style>
body{font:14px/1.45 system-ui,sans-serif;margin:1rem auto;max-width:960px;padding:0 1rem;color:#222}
h1{font-size:1.25rem}h2{font-size:1.05rem;margin-top:1.5rem}
table{border-collapse:collapse;width:100%}th,td{border:1px solid #ddd;padding:.4rem .5rem;vertical-align:top}
th{background:#f5f5f5;text-align:left}tr:nth-child(even){background:#fafafa}
.btn{display:inline-block;margin:.15rem .15rem 0 0;padding:.25rem .55rem;border:1px solid #888;border-radius:4px;
 background:#fff;cursor:pointer;font:inherit}.btn:hover{background:#eee}
.btn.fp{border-color:#c44;color:#a22}.btn.ok{border-color:#2a6;color:#174}.btn.miss{border-color:#a60;color:#840}
.note{width:12rem}.muted{color:#666;font-size:.9rem}.stats td{text-align:right}.stats td:first-child{text-align:left}
.banner{background:#eef6ff;border:1px solid #bcd;padding:.6rem .8rem;border-radius:4px;margin-bottom:1rem}
input,select,textarea{font:inherit;padding:.2rem .35rem}
</style>
<body>
<div class=banner>试用反馈：点「正确 / 误报 / 漏报」会保留对应片段；诊断包默认不含大录像。本页无登录，仅在受信局域网使用。</div>
<h1>babycare 事件反馈</h1>
<p class=muted>库：$db · 数据根：$root · <a href=/stats>统计 JSON</a> ·
<form style="display:inline" method=post action=/diag><button class=btn type=submit>导出诊断包</button>
<label><input type=checkbox name=include_clips value=1> 附带已标记片段文件</label></form></p>
$flash
<h2>统计</h2>
$stats
<h2>最近事件</h2>
$events
<h2>报告漏报</h2>
<form method=post action=/missed>
<label>类型 <select name=kind><option>cry</option><option>enter</option><option>leave</option><option>still</option><option>fault</option></select></label>
<label>大概时间（本地，可空=现在） <input name=when placeholder="2026-10-21 22:30:00"></label>
<label>备注 <input class=note name=note></label>
<button class="btn miss" type=submit>漏报</button>
</form>
<p class=muted>漏报会新建一条 reviewer 事件并立即标记为 missed。</p>
''')


def _fmt_ts(ts):
    if ts is None:
        return ''
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts))


def _stats_html(db):
    s = fb.stats(db)
    if not s:
        return '<p class=muted>尚无评审。</p>'
    rows = ['<table class=stats><tr><th>类型</th><th>正确</th><th>误报</th><th>漏报</th><th>误报率</th><th>召回</th></tr>']
    for kind, k in sorted(s.items()):
        fp = '-' if k['false_positive_rate'] is None else '%.0f%%' % (100 * k['false_positive_rate'])
        rc = '-' if k['recall'] is None else '%.0f%%' % (100 * k['recall'])
        rows.append('<tr><td>%s</td><td>%d</td><td>%d</td><td>%d</td><td>%s</td><td>%s</td></tr>' % (
            html.escape(kind), k['correct'], k['false_positive'], k['missed'], fp, rc))
    rows.append('</table>')
    return ''.join(rows)


def _events_html(db):
    rows = ['<table><tr><th>时间</th><th>类型</th><th>分数</th><th>当前</th><th>片段</th><th>操作</th></tr>']
    for e in fb.list_recent(db, 80):
        clips = ', '.join(html.escape(c['path']) + (' ★' if c['pinned'] else '') for c in e['clips']) or '—'
        form = (
            '<form method=post action=/mark style="display:inline">'
            '<input type=hidden name=event_id value="%s">'
            '<input class=note name=note placeholder="备注" value="%s">'
            '<button class="btn ok" name=verdict value=correct>正确</button>'
            '<button class="btn fp" name=verdict value=false_positive>误报</button>'
            '<button class="btn miss" name=verdict value=missed>漏报</button>'
            '</form>' % (html.escape(e['event_id']), html.escape(e['note'])))
        rows.append(
            '<tr><td>%s<br><span class=muted>%s</span></td><td>%s</td><td>%s</td><td>%s</td>'
            '<td class=muted>%s</td><td>%s</td></tr>' % (
                _fmt_ts(e['start_ts']), html.escape(e['event_id']), html.escape(e['kind']),
                '' if e['score'] is None else '%.3f' % e['score'],
                html.escape(e['verdict'] or '—'), clips, form))
    rows.append('</table>')
    return ''.join(rows)


def _parse_when(text):
    text = (text or '').strip()
    if not text:
        return time.time()
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y/%m/%d %H:%M:%S'):
        try:
            return time.mktime(time.strptime(text, fmt))
        except ValueError:
            pass
    raise ValueError('bad time')


class Handler(BaseHTTPRequestHandler):
    db_path = None
    data_root = None
    bundle_dir = None
    server_version = 'babycare-feedback/1'

    def log_message(self, fmt, *args):
        pass

    def _db(self):
        return fb.connect(self.db_path)

    def _page(self, flash=''):
        db = self._db()
        body = PAGE.substitute(
            db=html.escape(self.db_path), root=html.escape(self.data_root or ''),
            flash=('<p><b>%s</b></p>' % html.escape(flash)) if flash else '',
            stats=_stats_html(db), events=_events_html(db))
        db.close()
        return body.encode()

    def _send(self, code, body, ctype='text/html; charset=utf-8', extra=None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ('/', '/index.html'):
            self._send(200, self._page())
        elif path == '/stats':
            db = self._db()
            body = json.dumps(fb.stats(db), indent=1).encode()
            db.close()
            self._send(200, body, 'application/json')
        elif path == '/events':
            db = self._db()
            body = json.dumps(fb.list_recent(db), indent=1).encode()
            db.close()
            self._send(200, body, 'application/json')
        else:
            self._send(404, b'not found')

    def do_POST(self):
        length = int(self.headers.get('Content-Length', 0))
        raw = self.rfile.read(length) if length else b''
        form = {k: v[0] for k, v in parse_qs(raw.decode('utf-8', 'replace'), keep_blank_values=True).items()}
        path = urlsplit(self.path).path
        try:
            if path == '/mark':
                db = self._db()
                fb.mark(db, form['event_id'], form['verdict'], note=form.get('note', '')[:500])
                db.commit()
                db.close()
                self._send(303, b'', extra={'Location': '/'})
            elif path == '/missed':
                db = self._db()
                when = _parse_when(form.get('when'))
                eid = 'missed-%d' % int(when * 1000)
                fb.report_missed(db, eid, form.get('kind', 'cry'), when, note=form.get('note', '')[:500])
                db.commit()
                db.close()
                self._send(303, b'', extra={'Location': '/'})
            elif path == '/diag':
                os.makedirs(self.bundle_dir, exist_ok=True)
                name = 'diag-%s.tar.gz' % time.strftime('%Y%m%d-%H%M%S')
                out = os.path.join(self.bundle_dir, name)
                build_bundle(out, self.db_path, self.data_root,
                             include_clips=form.get('include_clips') == '1')
                with open(out, 'rb') as f:
                    data = f.read()
                self._send(200, data, 'application/gzip',
                           {'Content-Disposition': 'attachment; filename="%s"' % name})
            else:
                self._send(404, b'not found')
        except (KeyError, ValueError) as e:
            self._send(400, self._page('错误：%s' % e))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db', default='/var/lib/babycare/feedback.sqlite')
    p.add_argument('--data-root', default='/var/lib/babycare')
    p.add_argument('--bundle-dir', default='/var/lib/babycare/diag')
    p.add_argument('--bind', default='0.0.0.0')
    p.add_argument('--port', type=int, default=8099)
    a = p.parse_args(argv)
    os.makedirs(os.path.dirname(a.db) or '.', exist_ok=True)
    os.makedirs(a.bundle_dir, exist_ok=True)
    fb.connect(a.db).close()
    Handler.db_path, Handler.data_root, Handler.bundle_dir = a.db, a.data_root, a.bundle_dir
    httpd = ThreadingHTTPServer((a.bind, a.port), Handler)
    print('feedback UI on http://%s:%d  db=%s' % (a.bind or '0.0.0.0', a.port, a.db), flush=True)
    httpd.serve_forever()


if __name__ == '__main__':
    main()
