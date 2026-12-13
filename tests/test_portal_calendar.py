"""Calendar and hour browsing use only synthetic finalized segment metadata."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from babycare.config import Config
from babycare.portal import Portal, PortalServer
from babycare.storage import StorageUnavailable


class PortalCalendarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / 'data'
        self.docs = self.root / 'docs'
        self.docs.mkdir()
        (self.docs / 'guide.md').write_text('# Guide\n')
        self.status = self.root / 'status.json'
        self.status.write_text('{}')
        self.evidence = self.root / 'evidence.json'
        self.evidence.write_text('{}')
        self.config = Config(source='usb', device_id='synthetic', storage_root=str(self.data),
                             required_mount=str(self.root), storage_uuid='TEST', min_free_gib=1)
        self.portal = Portal(self.config, self.docs, self.status, self.evidence,
                             storage_check=lambda _: 10**12)

    def add_session(self, session, segments):
        directory = self.data / 'continuous' / 'synthetic' / session
        directory.mkdir(parents=True)
        records = []
        for index, (start, end, size) in enumerate(segments):
            name = f'{index:06d}.mp4'
            records.append(f'{name},{start},{end}\n')
            (directory / name).write_bytes(b'x' * size)
        (directory / 'segments.csv').write_text(''.join(records))
        return directory

    @staticmethod
    def day(calendar, date):
        return next(day for day in calendar['days'] if day['date'] == date)

    def test_midnight_is_shanghai_and_duration_and_bytes_are_clipped(self):
        self.add_session('20261014T155930Z-0000000001', [(0, 90, 900)])
        result = self.portal.calendar('2026-10')
        before = self.day(result, '2026-10-14')
        after = self.day(result, '2026-10-15')
        self.assertEqual(result['timezone'], 'Asia/Shanghai')
        self.assertEqual(before['covered_seconds'], 30)
        self.assertEqual(before['bytes_estimate'], 300)
        self.assertEqual(before['hours'][23]['covered_seconds'], 30)
        self.assertEqual(after['covered_seconds'], 60)
        self.assertEqual(after['bytes_estimate'], 600)
        self.assertEqual(after['hours'][0]['covered_seconds'], 60)
        self.assertEqual(before['segment_count'], 1)
        self.assertEqual(after['segment_count'], 1)
        self.assertEqual(before['first_at'], '2026-10-14T23:59:30+08:00')
        self.assertEqual(before['last_at'], '2026-10-15T00:00:00+08:00')
        self.assertEqual(result['summary']['total_bytes'], 900)
        self.assertEqual(result['summary']['covered_seconds'], 90)
        self.assertEqual(result['summary']['first_date'], '2026-10-14')
        self.assertEqual(result['summary']['last_date'], '2026-10-15')
        self.assertFalse(result['effective_coverage_validated'])

    def test_overlapping_sessions_are_union_not_sum(self):
        self.add_session('20261014T100000Z-0000000001', [(0, 120, 1200)])
        self.add_session('20261014T100100Z-0000000002', [(0, 120, 2400)])
        result = self.portal.calendar('2026-10')
        day = self.day(result, '2026-10-14')
        self.assertEqual(day['covered_seconds'], 180)
        self.assertEqual(day['hours'][18]['covered_seconds'], 180)
        self.assertEqual(day['segment_count'], 2)
        self.assertEqual(day['bytes_estimate'], 3600)
        self.assertEqual(result['summary']['covered_seconds'], 180)

    def test_missing_interval_is_not_counted_as_wall_span(self):
        self.add_session('20261014T100000Z-0000000001', [(0, 60, 100), (120, 180, 200)])
        day = self.day(self.portal.calendar('2026-10'), '2026-10-14')
        self.assertEqual(day['covered_seconds'], 120)
        self.assertEqual(day['first_at'], '2026-10-14T18:00:00+08:00')
        self.assertEqual(day['last_at'], '2026-10-14T18:03:00+08:00')

    def test_hour_boundary_returns_overlapping_segment_in_both_hours(self):
        self.add_session('20261014T095930Z-0000000001', [(0, 60, 600), (60, 90, 300)])
        earlier = self.portal.recordings(date='2026-10-14', hour=17)
        later = self.portal.recordings(date='2026-10-14', hour='18')
        self.assertEqual([r['file'] for r in earlier['items']], ['000000.mp4'])
        self.assertEqual([r['file'] for r in later['items']], ['000001.mp4', '000000.mp4'])
        self.assertEqual(later['hour'], 18)
        self.assertEqual(self.portal.recordings(date='2026-10-14', hour=19)['items'], [])
        day = self.day(self.portal.calendar('2026-10'), '2026-10-14')
        self.assertEqual(day['hours'][17]['covered_seconds'], 30)
        self.assertEqual(day['hours'][18]['covered_seconds'], 60)
        self.assertEqual(day['segment_count'], 2)

    def test_midnight_filter_excludes_end_at_exact_start(self):
        self.add_session('20261014T155900Z-0000000001', [(0, 60, 600)])
        self.assertEqual(self.portal.recordings(date='2026-10-15')['items'], [])
        self.assertEqual(len(self.portal.recordings(date='2026-10-14')['items']), 1)
        summary = self.portal.calendar()['summary']
        self.assertEqual(summary['last_date'], '2026-10-14')

    def test_filtered_pagination_stays_inside_selected_date_and_hour(self):
        session = '20261014T100000Z-0000000001'
        self.add_session(session, [(0, 60, 10), (60, 120, 20), (3600, 3660, 30)])
        self.add_session('20261015T100000Z-0000000002', [(0, 60, 40)])
        first = self.portal.recordings(limit=1, date='2026-10-14', hour=18)
        second = self.portal.recordings(limit=1, before=first['next_before'],
                                        date='2026-10-14', hour=18)
        self.assertEqual([r['file'] for r in first['items']], ['000001.mp4'])
        self.assertEqual([r['file'] for r in second['items']], ['000000.mp4'])
        self.assertIsNone(second['next_before'])
        with self.assertRaises(ValueError):
            self.portal.recordings(before=session + '/000002.mp4', date='2026-10-14', hour=18)
        with self.assertRaises(ValueError):
            self.portal.recordings(before='../private', date='2026-10-14')

    def test_calendar_has_empty_days_and_twenty_four_hour_buckets(self):
        result = self.portal.calendar('2024-02')
        self.assertEqual(len(result['days']), 29)
        self.assertEqual(result['summary']['segment_count'], 0)
        self.assertIsNone(result['summary']['first_at'])
        for day in result['days']:
            self.assertEqual([hour['hour'] for hour in day['hours']], list(range(24)))
            self.assertEqual(day['covered_seconds'], 0)
            self.assertEqual(day['segment_count'], 0)
            self.assertEqual(day['bytes_estimate'], 0)
            self.assertIsNone(day['first_at'])

    def test_month_clipping_and_latest_month_default(self):
        self.add_session('20261031T155930Z-0000000001', [(0, 90, 900)])
        october = self.portal.calendar('2026-10')
        november = self.portal.calendar()
        self.assertEqual(november['month'], '2026-11')
        self.assertEqual(self.day(october, '2026-10-31')['covered_seconds'], 30)
        self.assertEqual(self.day(november, '2026-11-01')['covered_seconds'], 60)
        self.assertEqual(november['summary']['total_bytes'], 900)

    def test_bad_month_date_hour_and_cursor_are_rejected(self):
        for month in ('2026-00', '2026-13', '26-10', '2026-1', '9999-12', '../private', '', 202610):
            with self.subTest(month=month), self.assertRaises(ValueError):
                self.portal.calendar(month)
        for kwargs in ({'date': '2026-02-30'}, {'date': '9999-12-31'},
                       {'date': '9999-12-31', 'hour': 23}, {'date': '2026-1-01'}, {'date': ''},
                       {'date': '../private'}, {'hour': 1},
                       {'date': '2026-10-14', 'hour': -1}, {'date': '2026-10-14', 'hour': 24},
                       {'date': '2026-10-14', 'hour': True}, {'date': '2026-10-14', 'hour': '1.5'},
                       {'date': '2026-10-14', 'hour': ''}, {'before': ''}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.portal.recordings(**kwargs)

    def test_missing_symlink_and_unfinalized_files_are_not_counted(self):
        directory = self.add_session('20261014T100000Z-0000000001',
                                     [(0, 60, 10), (60, 120, 20), (120, 180, 30)])
        (directory / '000001.mp4').unlink()
        (directory / '000002.mp4').unlink()
        outside = self.root / 'private.mp4'
        outside.write_bytes(b'PRIVATE')
        (directory / '000002.mp4').symlink_to(outside)
        (directory / '000003.mp4').write_bytes(b'unfinalized')
        with (directory / 'segments.csv').open('a') as stream:
            stream.write('000003.mp4,180,24')
        result = self.portal.calendar('2026-10')
        self.assertEqual(result['summary']['segment_count'], 1)
        self.assertEqual(result['summary']['total_bytes'], 10)
        self.assertEqual([r['file'] for r in self.portal.recordings()['items']], ['000000.mp4'])
        with self.assertRaises(ValueError):
            self.portal.media_path(directory.name, '000002.mp4')

    def test_empty_or_submicrosecond_interval_is_not_a_playable_archive(self):
        self.add_session('20261014T100000Z-0000000001', [(0, 60, 0), (60, 60.00000001, 10)])
        self.assertEqual(self.portal.calendar()['summary']['segment_count'], 0)
        self.assertEqual(self.portal.recordings()['items'], [])

    def test_symlinked_csv_or_session_is_excluded(self):
        directory = self.add_session('20261014T100000Z-0000000001', [(0, 60, 10)])
        csv = directory / 'segments.csv'
        content = self.root / 'outside.csv'
        content.write_text(csv.read_text())
        csv.unlink()
        csv.symlink_to(content)
        other = directory.parent / '20261015T100000Z-0000000002'
        other.symlink_to(directory, target_is_directory=True)
        self.assertEqual(self.portal.calendar()['summary']['segment_count'], 0)

    def test_missing_bound_disk_invalidates_even_cached_calendar(self):
        self.add_session('20261014T100000Z-0000000001', [(0, 60, 10)])
        self.portal.calendar()
        def missing(_):
            raise StorageUnavailable('synthetic missing disk')
        self.portal.storage_check = missing
        with self.assertRaises(StorageUnavailable):
            self.portal.calendar()
        with self.assertRaises(StorageUnavailable):
            self.portal.recordings(date='2026-10-14')

    def test_listing_uses_single_index_without_per_item_media_lookup(self):
        self.add_session('20261014T100000Z-0000000001',
                         [(index * 60, (index + 1) * 60, 1) for index in range(100)])
        with patch.object(self.portal, 'media_path', side_effect=AssertionError('quadratic lookup')):
            result = self.portal.recordings(limit=100, date='2026-10-14')
        self.assertEqual(len(result['items']), 100)
        original_lstat = Path.lstat
        media_stats = []
        def tracked_lstat(path, *args, **kwargs):
            if path.suffix == '.mp4':
                media_stats.append(path)
            return original_lstat(path, *args, **kwargs)
        # Python 3.10 is_symlink uses lstat for the required ancestor checks.
        # Only repeated media-file stats would defeat the finalized index cache.
        with patch.object(Path, 'lstat', tracked_lstat), patch(
                'babycare.portal.time.monotonic', return_value=self.portal.cache[0] + 1):
            self.assertEqual(self.portal.calendar()['summary']['segment_count'], 100)
        self.assertEqual(media_stats, [])
        self.assertFalse(any(key.startswith('_') for key in result['items'][0]))

    def test_http_calendar_filters_and_invalid_queries(self):
        self.add_session('20261014T100000Z-0000000001', [(0, 60, 10)])
        server = PortalServer(('127.0.0.1', 0), self.portal, ['127.0.0.0/8'])
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for path, expected in (('/api/calendar?month=2026-10', 200),
                                   ('/api/recordings?date=2026-10-14&hour=18', 200),
                                   ('/api/calendar?month=2026-00', 404),
                                   ('/api/calendar?month=9999-12', 404),
                                   ('/api/recordings?date=9999-12-31&hour=23', 404),
                                   ('/api/calendar?month=2026-10&month=2026-11', 404),
                                   ('/api/recordings?hour=18', 404),
                                   ('/api/recordings?date=2026-10-14&hour=', 404)):
                with self.subTest(path=path):
                    connection = http.client.HTTPConnection(*server.server_address, timeout=3)
                    try:
                        connection.request('GET', path)
                        response = connection.getresponse()
                        body = json.loads(response.read())
                        self.assertEqual(response.status, expected)
                        self.assertNotIn(str(self.root), json.dumps(body))
                    finally:
                        connection.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
