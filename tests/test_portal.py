"""Read-only portal boundaries; fixtures contain no real recordings or secrets."""
import contextlib
import http.client
import json
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from babycare.config import Config
from babycare.portal import Portal, PortalServer, byte_range
from babycare.storage import StorageUnavailable


class ByteRangeTests(unittest.TestCase):
    def test_complete_open_ended_and_suffix_requests(self):
        self.assertEqual(byte_range(None, 10), (0, 9))
        self.assertEqual(byte_range('bytes=2-4', 10), (2, 4))
        self.assertEqual(byte_range('bytes=7-', 10), (7, 9))
        self.assertEqual(byte_range('bytes=-3', 10), (7, 9))
        self.assertEqual(byte_range('bytes=2-999', 10), (2, 9))
        self.assertEqual(byte_range('bytes=-100', 10), (0, 9))

    def test_bad_or_unsatisfiable_ranges_are_rejected(self):
        for header in ('bytes=10-', 'bytes=5-4', 'bytes=-0', 'bytes=-',
                       'bytes=0-1,4-5', 'items=0-1', 'bytes=NaN-3',
                       'bytes=+1-2', 'bytes=0--1'):
            with self.subTest(header=header), self.assertRaises(ValueError):
                byte_range(header, 10)


class PortalFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.docs = self.root / 'docs'
        self.docs.mkdir()
        (self.docs / 'requirements.md').write_text('# Approved requirements\n', encoding='utf-8')
        (self.docs / 'algorithm-readiness.md').write_text('# Algorithms\nPending\n', encoding='utf-8')
        (self.docs / 'provider.json').write_text('PRIVATE_PROVIDER_SENTINEL', encoding='utf-8')
        self.config = Config(source='usb', device_id='company-pixy',
                             storage_root=str(self.root / 'data'),
                             required_mount=str(self.root), storage_uuid='TEST',
                             min_free_gib=1)
        self.session = '20261014T100000Z-0123456789'
        self.session_dir = self.root / 'data' / 'continuous' / 'company-pixy' / self.session
        self.session_dir.mkdir(parents=True)
        self.csv = self.session_dir / 'segments.csv'
        self.csv.write_bytes(b'000000.mp4,0,60\n000001.mp4,60,120\n000002.mp4,120,18')
        self.media = b'0123456789'
        for name in ('000000.mp4', '000001.mp4', '000002.mp4'):
            (self.session_dir / name).write_bytes(self.media)
        (self.session_dir / 'session.json').write_text(json.dumps({
            'session_id': self.session, 'device_id': 'company-pixy',
            'status': 'recording', 'started_at': '2026-10-14T10:00:00+00:00',
            'verification': 'pending', 'private_extra': 'PRIVATE_SESSION_SENTINEL'}))
        self.status_path = self.root / 'status.json'
        self.write_status(datetime.now(timezone.utc).isoformat())
        self.evidence_path = self.root / 'evidence.json'
        self.evidence_path.write_text(json.dumps({
            'updated_at': '2026-10-14', 'standards': [], 'algorithms': [], 'feishu': []}))
        self.portal = Portal(self.config, self.docs, self.status_path,
                             self.evidence_path, storage_check=lambda c: 10**12)

    def write_status(self, timestamp):
        self.status_path.write_text(json.dumps({
            'state': 'capturing_unverified', 'updated_at': timestamp,
            'last_progress_at': timestamp, 'session_id': self.session,
            'monitoring_validated': False, 'event_detection': 'not_enabled',
            'private_extra': 'PRIVATE_STATUS_SENTINEL'}))

    @contextlib.contextmanager
    def running_server(self, allowed_networks=None):
        networks = ['127.0.0.0/8'] if allowed_networks is None else allowed_networks
        server = PortalServer(('127.0.0.1', 0), self.portal, allowed_networks=networks)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=2)

    def request(self, server, path, method='GET', headers=None):
        connection = http.client.HTTPConnection(*server.server_address, timeout=3)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()


class PortalBoundaryTests(PortalFixture):
    def test_only_completed_segments_are_accessible(self):
        self.assertEqual(self.portal.media_path(self.session, '000000.mp4'),
                         self.session_dir / '000000.mp4')
        with self.assertRaises(ValueError):
            self.portal.media_path(self.session, '000002.mp4')
        with self.assertRaises(ValueError):
            self.portal.media_path(self.session, '999999.mp4')

    def test_partial_csv_tail_is_not_in_listing(self):
        serialized = json.dumps(self.portal.recordings())
        self.assertIn('000000.mp4', serialized)
        self.assertIn('000001.mp4', serialized)
        self.assertNotIn('000002.mp4', serialized)
        self.assertNotIn('PRIVATE_SESSION_SENTINEL', serialized)

    def test_paginated_recordings_do_not_repeat_or_skip_finalized_segments(self):
        newest = self.portal.recordings(limit=1)
        self.assertEqual([row['file'] for row in newest['items']], ['000001.mp4'])
        older = self.portal.recordings(limit=1, before=newest['next_before'])
        self.assertEqual([row['file'] for row in older['items']], ['000000.mp4'])
        self.assertIsNone(older['next_before'])

    def test_invalid_listing_cursor_and_unbounded_page_size_are_rejected(self):
        for limit in (0, -1, 101, True, 1.5):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.portal.recordings(limit=limit)
        with self.assertRaises(ValueError):
            self.portal.recordings(before='../private')

    def test_csv_append_publishes_only_after_newline(self):
        with self.assertRaises(ValueError):
            self.portal.media_path(self.session, '000002.mp4')
        self.csv.write_bytes(self.csv.read_bytes() + b'0\n')
        with patch('babycare.portal.time.monotonic', return_value=time.monotonic() + 4):
            self.assertEqual(self.portal.media_path(self.session, '000002.mp4'),
                             self.session_dir / '000002.mp4')

    def test_paths_cannot_escape_media_tree(self):
        for session, filename in (('../', '000000.mp4'),
                                  (self.session, '../provider.json'),
                                  (self.session, '/etc/passwd'),
                                  ('../' + self.session, '000000.mp4'),
                                  (self.session, 'session.json')):
            with self.subTest(session=session, filename=filename), self.assertRaises(ValueError):
                self.portal.media_path(session, filename)

    def test_finalized_symlink_cannot_expose_outside_file(self):
        outside = self.root / 'private.mp4'
        outside.write_bytes(b'PRIVATE_MEDIA_SENTINEL')
        path = self.session_dir / '000000.mp4'
        path.unlink()
        path.symlink_to(outside)
        with self.assertRaises(ValueError):
            self.portal.media_path(self.session, path.name)

    def test_missing_disk_does_not_serve_existing_fallback_file(self):
        def missing_disk(_):
            raise StorageUnavailable('Required disk missing')
        portal = Portal(self.config, self.docs, self.status_path,
                        self.evidence_path, storage_check=missing_disk)
        with self.assertRaises((StorageUnavailable, ValueError)):
            portal.media_path(self.session, '000000.mp4')

    def test_documents_are_allowlisted_and_symlink_safe(self):
        self.assertIn('Approved requirements', self.portal.document('requirements.md'))
        for name in ('provider.json', '../status.json', '/etc/passwd', 'private.md'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.portal.document(name)
        (self.docs / 'requirements.md').unlink()
        (self.docs / 'requirements.md').symlink_to(self.status_path)
        with self.assertRaises(ValueError):
            self.portal.document('requirements.md')

    def test_status_does_not_return_private_fields_or_claim_monitoring(self):
        serialized = json.dumps(self.portal.snapshot())
        self.assertNotIn('PRIVATE_STATUS_SENTINEL', serialized)
        self.assertNotIn('PRIVATE_SESSION_SENTINEL', serialized)
        self.assertNotIn(str(self.root), serialized)
        self.assertNotIn('"monitoring_validated": true', serialized)

    def test_stale_capture_status_is_unknown(self):
        self.write_status('2020-01-01T00:00:00+00:00')
        self.assertEqual(self.portal.snapshot()['recording']['state'], 'unknown')

    def test_paused_archive_requires_fresh_live_source_and_person_observation(self):
        now = datetime.now(timezone.utc)
        status = {'state': 'observing_no_person', 'archive_actual': 'paused',
                  'person_state': 'absent', 'absence_enabled': True, 'segment_seconds': 600,
                  'last_progress_at': now.isoformat(), 'last_observation_at': now.isoformat()}
        self.status_path.write_text(json.dumps(status))
        result = self.portal.snapshot()['recording']
        self.assertEqual(result['state'], 'observing_no_person')
        self.assertEqual(result['policy']['segment_seconds'], 600)
        for change in ({'last_observation_at': (now - timedelta(seconds=10)).isoformat()},
                       {'last_progress_at': (now - timedelta(seconds=60)).isoformat()},
                       {'archive_actual': 'failed'}, {'person_state': 'unknown'},
                       {'absence_enabled': False}):
            with self.subTest(change=change):
                self.status_path.write_text(json.dumps(dict(status, **change)))
                self.assertEqual(self.portal.snapshot()['recording']['state'], 'unknown')

    def write_user_pause(self):
        requested = datetime.now(timezone.utc) - timedelta(days=2)
        stopped = requested + timedelta(seconds=30)
        confirmed = stopped + timedelta(seconds=10)
        evidence = json.loads(self.evidence_path.read_text())
        evidence['operation_pause'] = {
            'requested_at': requested.isoformat(), 'confirmed_at': confirmed.isoformat(),
            'reason': 'user_requested', 'runtime_services_stopped': True,
            'daily_development_paused': True, 'private_extra': 'PRIVATE_PAUSE_SENTINEL'}
        self.evidence_path.write_text(json.dumps(evidence))
        status = {'state': 'stopped', 'archive_actual': 'stopped',
                  'updated_at': stopped.isoformat(), 'last_progress_at': stopped.isoformat(),
                  'absence_enabled': True, 'segment_seconds': 600}
        self.status_path.write_text(json.dumps(status))
        return evidence, status

    def test_explicit_user_pause_remains_reviewable_without_new_heartbeats(self):
        self.write_user_pause()
        result = self.portal.snapshot()
        self.assertEqual(result['recording']['state'], 'user_paused')
        self.assertEqual(result['recording']['policy']['archive_actual'], 'stopped')
        self.assertTrue(result['operation_pause']['status_matches'])
        self.assertTrue(result['operation_pause']['daily_development_paused'])
        self.assertEqual(result['recording']['segments'], 2)
        self.assertNotIn('PRIVATE_PAUSE_SENTINEL', json.dumps(result))

    def test_unavailable_disk_does_not_hide_pause_or_prevent_document_review(self):
        self.write_user_pause()
        def missing_disk(_):
            raise StorageUnavailable('Required disk missing')
        self.portal.storage_check = missing_disk
        result = self.portal.snapshot()
        self.assertEqual(result['recording']['state'], 'user_paused')
        self.assertFalse(result['storage']['bound_disk_verified'])
        self.assertIsNone(result['storage']['available_gib'])
        self.assertIn('requirements.md', [item['name'] for item in result['documents']])
        self.assertIn('Approved requirements', self.portal.document('requirements.md'))

    def test_missing_or_contradictory_runtime_cannot_confirm_user_pause(self):
        _, stopped = self.write_user_pause()
        for change in ({'state': 'capturing_unverified', 'archive_actual': 'recording',
                        'last_progress_at': datetime.now(timezone.utc).isoformat()},
                       {'state': 'observing_no_person', 'archive_actual': 'paused'},
                       {'archive_actual': 'failed'},
                       {'updated_at': '2020-01-01T00:00:00+00:00'},
                       {'updated_at': datetime.now(timezone.utc).isoformat()},
                       {'updated_at': None}):
            with self.subTest(change=change):
                self.status_path.write_text(json.dumps(dict(stopped, **change)))
                result = self.portal.snapshot()
                self.assertEqual(result['recording']['state'], 'unknown')
                self.assertFalse(result['operation_pause']['status_matches'])
        self.status_path.unlink()
        result = self.portal.snapshot()
        self.assertEqual(result['recording']['state'], 'unknown')
        self.assertFalse(result['operation_pause']['status_matches'])

    def test_stopped_without_valid_user_decision_is_not_user_paused(self):
        evidence, _ = self.write_user_pause()
        valid_pause = evidence['operation_pause']
        invalid = [None, [], {}, dict(valid_pause, reason='no_person'),
                   dict(valid_pause, runtime_services_stopped=False),
                   dict(valid_pause, requested_at='PRIVATE_BAD_TIME_SENTINEL'),
                   dict(valid_pause, confirmed_at='2099-01-01T00:00:00+00:00'),
                   dict(valid_pause, requested_at='2020-01-01T00:00:00')]
        for pause in invalid:
            with self.subTest(pause=pause):
                self.evidence_path.write_text(json.dumps(dict(evidence, operation_pause=pause)))
                result = self.portal.snapshot()
                self.assertEqual(result['recording']['state'], 'unknown')
                self.assertIsNone(result['operation_pause'])
                self.assertNotIn('PRIVATE_BAD_TIME_SENTINEL', json.dumps(result))

    def test_progress_updated_during_snapshot_remains_current(self):
        start = datetime(2026, 10, 14, 10, 0, tzinfo=timezone.utc)
        self.write_status((start + timedelta(seconds=0.5)).isoformat())
        with patch('babycare.portal.datetime', wraps=datetime) as clock:
            clock.now.side_effect = [start, start + timedelta(seconds=1)]
            snapshot = self.portal.snapshot()
        self.assertEqual(snapshot['recording']['state'], 'recording_unverified')

    def test_pause_observation_updated_during_disk_scan_remains_current(self):
        start = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
        update = (start + timedelta(seconds=0.5)).isoformat()
        self.status_path.write_text(json.dumps({
            'state': 'observing_no_person', 'archive_actual': 'paused',
            'person_state': 'absent', 'absence_enabled': True,
            'last_progress_at': update, 'last_observation_at': update}))
        with patch('babycare.portal.datetime', wraps=datetime) as clock:
            clock.now.side_effect = [start, start + timedelta(seconds=1)]
            result = self.portal.snapshot()
        self.assertEqual(result['recording']['state'], 'observing_no_person')

    def test_wrong_status_json_type_is_unknown(self):
        self.status_path.write_text(json.dumps(['PRIVATE_STATUS_SENTINEL']))
        snapshot = self.portal.snapshot()
        self.assertEqual(snapshot['recording']['state'], 'unknown')
        self.assertIsNone(snapshot['recording']['last_progress_at'])
        self.assertNotIn('PRIVATE_STATUS_SENTINEL', json.dumps(snapshot))

    def test_invalid_progress_timestamp_is_not_echoed(self):
        self.write_status('PRIVATE_INVALID_TIMESTAMP_SENTINEL')
        snapshot = self.portal.snapshot()
        self.assertEqual(snapshot['recording']['state'], 'unknown')
        self.assertIsNone(snapshot['recording']['last_progress_at'])
        self.assertNotIn('PRIVATE_INVALID_TIMESTAMP_SENTINEL', json.dumps(snapshot))


class PortalHttpTests(PortalFixture):
    def test_range_and_head_support_browser_seeking(self):
        with self.running_server() as server:
            path = f'/media/{self.session}/000000.mp4'
            status, headers, data = self.request(server, path, headers={'Range': 'bytes=2-5'})
            self.assertEqual(status, 206)
            self.assertEqual(headers.get('Content-Range'), 'bytes 2-5/10')
            self.assertEqual(headers.get('Content-Length'), '4')
            self.assertEqual(data, b'2345')
            status, headers, data = self.request(server, path, method='HEAD')
            self.assertEqual(status, 200)
            self.assertEqual(headers.get('Content-Length'), '10')
            self.assertEqual(data, b'')
            self.assertNotIn('Access-Control-Allow-Origin', headers)

    def test_unsatisfiable_range_has_416_and_full_size(self):
        with self.running_server() as server:
            status, headers, _ = self.request(server, f'/media/{self.session}/000000.mp4',
                                              headers={'Range': 'bytes=99-'})
            self.assertEqual(status, 416)
            self.assertEqual(headers.get('Content-Range'), 'bytes */10')

    def test_unknown_open_segment_and_encoded_escape_denied(self):
        with self.running_server() as server:
            for path in (f'/media/{self.session}/000002.mp4',
                         '/docs/provider.json', '/docs/%2e%2e/status.json',
                         f'/media/{self.session}/%2e%2e/session.json',
                         '/capture.json', '/api/config'):
                with self.subTest(path=path):
                    status, _, data = self.request(server, path)
                    self.assertIn(status, (400, 403, 404))
                    self.assertNotIn(b'PRIVATE_', data)

    def test_client_outside_allowed_network_cannot_read(self):
        with self.running_server(['192.0.2.0/24']) as server:
            status, _, data = self.request(server, '/api/status')
            self.assertEqual(status, 403)
            self.assertNotIn(b'PRIVATE_', data)

    def test_unrelated_host_cannot_rebind_browser_to_portal(self):
        with self.running_server() as server:
            status, _, _ = self.request(server, '/api/status',
                                         headers={'Host': 'unrelated.example'})
            self.assertIn(status, (400, 403))

    def test_mutating_methods_are_unavailable(self):
        original = self.csv.read_bytes()
        with self.running_server() as server:
            for method in ('POST', 'PUT', 'DELETE'):
                with self.subTest(method=method):
                    status, _, _ = self.request(server, '/api/recordings', method=method)
                    self.assertIn(status, (405, 501))
        self.assertEqual(self.csv.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
