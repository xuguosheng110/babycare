"""Read-only LAN review of finalized media and versioned documents."""
import argparse
from calendar import monthrange
from dataclasses import asdict
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
from pathlib import Path
import re
import stat
import threading
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlsplit
from zoneinfo import ZoneInfo

from .config import Config
from .storage import check_storage
from .timeline import parse_snapshot

SESSION = re.compile(r'[0-9]{8}T[0-9]{6}Z-[a-f0-9]{10}')
MEDIA = re.compile(r'[0-9]{6,}\.mp4')
LOCAL_TIME = ZoneInfo('Asia/Shanghai')
TIMESTAMP_BASIS = 'host_session_estimate_not_sensor_clock'
COVERAGE_BASIS = 'union_of_finalized_segments_not_effective_coverage'


def _union_seconds(intervals):
    total, previous = 0.0, float('-inf')
    for start, end in sorted(intervals):
        total += max(0.0, end - max(start, previous))
        previous = max(previous, end)
    return round(total, 3)


def _local_stamp(value):
    return datetime.fromtimestamp(value, LOCAL_TIME).isoformat()


def _query(text, allowed):
    values = parse_qs(text, keep_blank_values=True)
    if set(values) - set(allowed) or any(len(v) != 1 or not v[0] for v in values.values()):
        raise ValueError('Invalid query')
    return {key: value[0] for key, value in values.items()}


def byte_range(header, size):
    if size <= 0:
        raise ValueError('Empty media')
    if header is None:
        return 0, size - 1
    match = re.fullmatch(r'bytes=([0-9]*)-([0-9]*)', header)
    if not match or not any(match.groups()):
        raise ValueError('Unsupported range')
    left, right = match.groups()
    if not left:
        length = int(right)
        if length <= 0:
            raise ValueError('Invalid suffix')
        return max(0, size - length), size - 1
    start = int(left)
    end = min(int(right), size - 1) if right else size - 1
    if start >= size or start > end:
        raise ValueError('Unsatisfiable range')
    return start, end


class Portal:
    def __init__(self, capture_config, docs_root, status_path, evidence_path,
                 storage_check=check_storage):
        self.config = capture_config
        self.docs = Path(docs_root).resolve()
        self.status_path = Path(status_path)
        self.evidence_path = Path(evidence_path)
        self.root = Path(capture_config.storage_root).resolve() / 'continuous' / capture_config.device_id
        self.storage_check = storage_check
        self.lock = threading.Lock()
        self.cache = (float('-inf'), [])
        self.lookup = {}

    def _storage(self):
        # Existing recordings remain reviewable below the recorder's free-space
        # reserve. Mount/UUID/filesystem checks still apply; nothing is written.
        values = asdict(self.config)
        values['min_free_gib'] = 0
        return self.storage_check(SimpleNamespace(**values))

    def _rows(self):
        self._storage()
        # Check the media-tree ancestors even when a cached index is reused.
        if self.root.is_symlink() or self.root.parent.is_symlink():
            raise ValueError('Invalid media tree')
        with self.lock:
            if time.monotonic() - self.cache[0] < 3:
                return self.cache[1]
            rows = []
            for csv in sorted(self.root.glob('*/segments.csv')):
                session = csv.parent.name
                if not SESSION.fullmatch(session) or csv.is_symlink() or csv.parent.is_symlink():
                    continue
                if not csv.resolve().is_relative_to(self.root):
                    continue
                try:
                    snapshot = parse_snapshot(csv.read_bytes())
                    stamp = datetime.strptime(session[:16], '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
                    for row in snapshot['rows']:
                        try:
                            path = csv.parent / row['file']
                            metadata = path.lstat()
                            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size <= 0:
                                continue
                            start = stamp + timedelta(seconds=row['start_s'])
                            end = stamp + timedelta(seconds=row['end_s'])
                            if end <= start:
                                continue
                            rows.append(dict(row, session=session, bytes=metadata.st_size,
                                             recorded_at=start.isoformat(), ended_at=end.isoformat(),
                                             url='/media/' + session + '/' + row['file'],
                                             _start=start.timestamp(), _end=end.timestamp()))
                        except (OSError, ValueError, OverflowError):
                            continue
                except (OSError, ValueError, OverflowError):
                    continue
            rows.sort(key=lambda r: (r['_start'], r['session'], r['file']), reverse=True)
            self.lookup = {(r['session'], r['file']): r for r in rows}
            self.cache = (time.monotonic(), rows)
            return rows

    def document(self, name):
        if not re.fullmatch(r'[A-Za-z0-9_-]+\.md', name):
            raise ValueError('Unknown document')
        path = self.docs / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError('Unknown document')
        return path.read_text()

    def media_path(self, session, filename):
        if not SESSION.fullmatch(session) or not MEDIA.fullmatch(filename):
            raise ValueError('Unknown recording')
        self._rows()
        if (session, filename) not in self.lookup:
            raise ValueError('Recording not finalized')
        path = self.root / session / filename
        if path.parent.is_symlink() or path.is_symlink() or not path.resolve().is_relative_to(self.root):
            raise ValueError('Unknown recording')
        if not path.is_file():
            raise ValueError('Recording missing')
        return path

    def recordings(self, limit=30, before=None, *, date=None, hour=None):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Invalid page size')
        window = None
        if date is not None:
            if not isinstance(date, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', date):
                raise ValueError('Invalid date')
            day = datetime.strptime(date, '%Y-%m-%d').replace(tzinfo=LOCAL_TIME)
            if hour is not None:
                if isinstance(hour, str) and re.fullmatch(r'[0-9]{1,2}', hour):
                    hour = int(hour)
                if type(hour) is not int or not 0 <= hour <= 23:
                    raise ValueError('Invalid hour')
                day += timedelta(hours=hour)
            try:
                window = (day.timestamp(), (day + timedelta(days=1) if hour is None else
                                            day + timedelta(hours=1)).timestamp())
            except OverflowError as exc:
                raise ValueError('Date outside supported calendar') from exc
        elif hour is not None:
            raise ValueError('Hour requires date')
        rows = self._rows()
        if window:
            rows = [r for r in rows if r['_start'] < window[1] and r['_end'] > window[0]]
        start = 0
        if before is not None:
            if not isinstance(before, str) or not re.fullmatch(SESSION.pattern + '/' + MEDIA.pattern, before):
                raise ValueError('Invalid cursor')
            for i, row in enumerate(rows):
                if before == row['session'] + '/' + row['file']:
                    start = i + 1
                    break
            else:
                raise ValueError('Invalid cursor')
        selected = rows[start:start + limit]
        items = [{k: v for k, v in row.items() if not k.startswith('_')} for row in selected]
        next_before = None
        if selected and start + limit < len(rows):
            next_before = selected[-1]['session'] + '/' + selected[-1]['file']
        return {'items': items, 'next_before': next_before,
                'date': date, 'hour': hour, 'timezone': 'Asia/Shanghai',
                'timestamp_basis': TIMESTAMP_BASIS}

    @staticmethod
    def _summary(rows):
        first = min((r['_start'] for r in rows), default=None)
        last = max((r['_end'] for r in rows), default=None)
        return {'first_at': _local_stamp(first) if first is not None else None,
                'last_at': _local_stamp(last) if last is not None else None,
                'first_date': _local_stamp(first)[:10] if first is not None else None,
                'last_date': _local_stamp(last - 0.000001)[:10] if last is not None else None,
                'segment_count': len(rows), 'total_bytes': sum(r['bytes'] for r in rows),
                'covered_seconds': _union_seconds((r['_start'], r['_end']) for r in rows)}

    def calendar(self, month=None):
        rows = self._rows()
        summary = self._summary(rows)
        if month is None:
            month = ((summary['last_date'] or datetime.now(LOCAL_TIME).date().isoformat())[:7])
        if not isinstance(month, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}', month):
            raise ValueError('Invalid month')
        begin = datetime.strptime(month, '%Y-%m').replace(tzinfo=LOCAL_TIME)
        days_count = monthrange(begin.year, begin.month)[1]
        try:
            finish = begin + timedelta(days=days_count)
        except OverflowError as exc:
            raise ValueError('Month outside supported calendar') from exc

        def bucket(**fields):
            return dict(fields, _intervals=[], _segments=set(), _bytes=0.0)

        days = [bucket(date=(begin + timedelta(days=n)).date().isoformat(),
                       hours=[bucket(hour=h) for h in range(24)]) for n in range(days_count)]
        by_date = {day['date']: day for day in days}
        month_start, month_end = begin.timestamp(), finish.timestamp()

        def add(target, row, start, end):
            target['_intervals'].append((start, end))
            target['_segments'].add((row['session'], row['file']))
            target['_bytes'] += row['bytes'] * (end-start) / (row['_end']-row['_start'])

        for row in rows:
            start, end = max(row['_start'], month_start), min(row['_end'], month_end)
            while start < end:
                local = datetime.fromtimestamp(start, LOCAL_TIME)
                hour_end = (local.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)).timestamp()
                stop = min(end, hour_end)
                day = by_date[local.date().isoformat()]
                add(day, row, start, stop)
                add(day['hours'][local.hour], row, start, stop)
                start = stop

        def finish_bucket(target):
            intervals = target.pop('_intervals')
            target.update(segment_count=len(target.pop('_segments')),
                          covered_seconds=_union_seconds(intervals),
                          bytes_estimate=round(target.pop('_bytes')),
                          first_at=_local_stamp(min(i[0] for i in intervals)) if intervals else None,
                          last_at=_local_stamp(max(i[1] for i in intervals)) if intervals else None)
            for hour in target.get('hours', []):
                finish_bucket(hour)

        for day in days:
            finish_bucket(day)
        return {'month': month, 'timezone': 'Asia/Shanghai', 'days': days, 'summary': summary,
                'timestamp_basis': TIMESTAMP_BASIS, 'coverage_basis': COVERAGE_BASIS,
                'bytes_basis': 'proportional_segment_duration_estimate',
                'effective_coverage_validated': False}

    def snapshot(self):
        now = datetime.now(timezone.utc)
        try:
            free = self._storage() / 1024**3
            rows = self._rows()
            storage_ok = True
        except (OSError, RuntimeError, ValueError):
            free, rows, storage_ok = None, [], False
        state, last = 'unknown', None
        health = {}
        policy = {'absence_enabled': False, 'segment_seconds': None,
                  'archive_actual': 'unknown', 'person_state': 'unknown'}
        try:
            health = json.loads(self.status_path.read_text())
            if not isinstance(health, dict):
                raise ValueError('Invalid health metadata')
            progress = datetime.fromisoformat(health.get('last_progress_at'))
            health_now = datetime.now(timezone.utc)
            age = (health_now - progress).total_seconds()
            last = progress.isoformat()
            if storage_ok and 0 <= age <= 30:
                if health.get('state') == 'capturing_unverified' and health.get('archive_actual', 'recording') == 'recording':
                    state = 'recording_unverified'
                elif (health.get('state') == 'observing_no_person'
                      and health.get('archive_actual') == 'paused'
                      and health.get('absence_enabled') is True
                      and health.get('person_state') == 'absent'):
                    observed = datetime.fromisoformat(health.get('last_observation_at'))
                    if 0 <= (health_now - observed).total_seconds() <= 5:
                        state = 'observing_no_person'
                if health.get('person_state') in ('present', 'empty_candidate', 'absent', 'unknown'):
                    policy['person_state'] = health['person_state']
                if health.get('archive_actual') in ('recording', 'paused', 'failed'):
                    policy['archive_actual'] = health['archive_actual']
            policy['absence_enabled'] = health.get('absence_enabled') is True
            segment_seconds = health.get('segment_seconds')
            if type(segment_seconds) is int and 1 <= segment_seconds <= 3600:
                policy['segment_seconds'] = segment_seconds
        except (OSError, ValueError, TypeError):
            pass
        evidence = json.loads(self.evidence_path.read_text())
        if not isinstance(evidence, dict):
            raise ValueError('Invalid evidence metadata')
        # A user pause is an explicit operational handoff, not an empty-scene
        # inference. Match its interval to the terminal recorder status so an
        # old marker cannot hide subsequently resumed or missing runtime state.
        operation_pause = None
        pause = evidence.get('operation_pause')
        if isinstance(pause, dict) and pause.get('reason') == 'user_requested' and pause.get('runtime_services_stopped') is True:
            try:
                requested = datetime.fromisoformat(pause.get('requested_at'))
                confirmed = datetime.fromisoformat(pause.get('confirmed_at'))
                if not requested.tzinfo or not confirmed.tzinfo or not requested <= confirmed <= now:
                    raise ValueError('Invalid pause interval')
                matches = False
                if isinstance(health, dict) and health.get('state') == 'stopped' and health.get('archive_actual') == 'stopped':
                    try:
                        stopped = datetime.fromisoformat(health.get('updated_at'))
                        matches = bool(stopped.tzinfo and requested <= stopped <= confirmed)
                    except (ValueError, TypeError):
                        pass
                operation_pause = {'requested_at': requested.isoformat(),
                                   'confirmed_at': confirmed.isoformat(),
                                   'daily_development_paused': pause.get('daily_development_paused') is True,
                                   'status_matches': matches}
                state = 'user_paused' if matches else 'unknown'
                policy['archive_actual'] = 'stopped' if matches else 'unknown'
                policy['person_state'] = 'unknown'
            except (ValueError, TypeError):
                pass
        docs = []
        for path in sorted(self.docs.glob('*.md'), reverse=True):
            try:
                title = self.document(path.name).splitlines()[0].lstrip('# ')
                docs.append({'name': path.name, 'title': title})
            except (OSError, ValueError, IndexError):
                continue
        return {'device_id': self.config.device_id, 'snapshot_at': now.isoformat(),
                'evidence_updated_at': evidence.get('updated_at'),
                'storage': {'available_gib': round(free, 1) if free is not None else None,
                            'bound_disk_verified': storage_ok},
                'recording': {'sessions': len({r['session'] for r in rows}), 'segments': len(rows),
                              'metadata_seconds': round(sum(r['end_s']-r['start_s'] for r in rows), 3),
                              'state': state, 'last_progress_at': last,
                              'policy': policy,
                              'latest_end_utc': datetime.fromtimestamp(max(r['_end'] for r in rows), timezone.utc).isoformat() if rows else None,
                              'archive_summary': self._summary(rows)},
                'operation_pause': operation_pause,
                'documents': docs, 'standards': evidence.get('standards', []),
                'algorithms': evidence.get('algorithms', []), 'feishu': evidence.get('feishu', [])}


class PortalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, portal, allowed_networks):
        self.portal = portal
        self.networks = [ipaddress.ip_network(n) for n in allowed_networks]
        self.downloads = threading.BoundedSemaphore(4)
        super().__init__(address, PortalHandler)


class PortalHandler(BaseHTTPRequestHandler):
    server_version = 'BabycareReview/1'
    sys_version = ''

    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def log_message(self, *args):
        pass  # Do not copy private recording paths into access logs.

    def _headers(self, status, length, content_type, extra=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(length))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; media-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, str(v))
        self.end_headers()

    def _reply(self, status, body, content_type='application/json; charset=utf-8', extra=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self._headers(status, len(body), content_type, extra)
        if self.command != 'HEAD':
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        peer = ipaddress.ip_address(self.client_address[0])
        host, port = self.server.server_address
        expected_host = f'{host}:{port}'
        if not any(peer in network for network in self.server.networks) or self.headers.get('Host') != expected_host:
            self._reply(403, {'error': '仅供授权局域网访问'})
            return
        try:
            route = urlsplit(self.path)
            path = unquote(route.path)
            portal = self.server.portal
            if path == '/':
                self._reply(200, Path(__file__).with_name('portal.html').read_bytes(), 'text/html; charset=utf-8')
            elif path == '/api/status':
                self._reply(200, portal.snapshot())
            elif path == '/api/recordings':
                query = _query(route.query, ('limit', 'before', 'date', 'hour'))
                self._reply(200, portal.recordings(int(query.get('limit', '30')), query.get('before'),
                                                   date=query.get('date'), hour=query.get('hour')))
            elif path == '/api/calendar':
                query = _query(route.query, ('month',))
                self._reply(200, portal.calendar(query.get('month')))
            elif path.startswith('/docs/'):
                self._reply(200, portal.document(path[6:]).encode(), 'text/plain; charset=utf-8')
            elif path.startswith('/media/'):
                parts = path.split('/')
                if len(parts) != 4:
                    raise ValueError('Invalid path')
                target = portal.media_path(parts[2], parts[3])
                if not self.server.downloads.acquire(blocking=False):
                    self._reply(503, {'error': '回看繁忙，请稍后重试'})
                    return
                try:
                    with target.open('rb') as stream:
                        size = target.stat().st_size
                        try:
                            start, end = byte_range(self.headers.get('Range'), size)
                        except ValueError:
                            self._reply(416, {'error': 'Invalid range'}, extra={'Content-Range': f'bytes */{size}'})
                            return
                        extra = {'Accept-Ranges': 'bytes'}
                        status = 206 if self.headers.get('Range') else 200
                        if status == 206:
                            extra['Content-Range'] = f'bytes {start}-{end}/{size}'
                        self._headers(status, end-start+1, 'video/mp4', extra)
                        if self.command != 'HEAD':
                            stream.seek(start)
                            left = end-start+1
                            while left:
                                data = stream.read(min(left, 65536))
                                if not data:
                                    break
                                self.wfile.write(data)
                                left -= len(data)
                finally:
                    self.server.downloads.release()
            else:
                self._reply(404, {'error': '未找到页面'})
        except (ValueError, FileNotFoundError):
            self._reply(404, {'error': '文档或已完成录像不存在'})
        except (OSError, RuntimeError):
            # Never expose local paths, config values or exception text.
            try:
                self._reply(503, {'error': '数据暂不可用，请检查绑定盘或服务状态'})
            except OSError:
                pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    args = parser.parse_args()
    settings = json.loads(Path(args.config).read_text())
    address = ipaddress.ip_address(settings['listen_host'])
    if address.version != 4 or not address.is_private or address.is_unspecified:
        raise ValueError('Bind an explicit private LAN IPv4 address')
    c = Config.load(settings['capture_config'])
    if not c.storage_uuid:
        raise ValueError('Bound storage UUID required')
    portal = Portal(c, settings['docs_root'], settings['status_path'], settings['evidence_path'])
    PortalServer((str(address), settings.get('port', 8088)), portal,
                 settings['allowed_networks']).serve_forever()


if __name__ == '__main__':
    main()
