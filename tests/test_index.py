import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from babycare.config import Config
from babycare.index import reconcile_session
from babycare.storage import StorageUnavailable


class IndexTests(unittest.TestCase):
    sid = '20261008T000000Z-0123456789'

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.c = Config(storage_root=str(self.root/'data'), required_mount=str(self.root), storage_uuid='TEST')
        self.session = Path(self.c.storage_root)/'continuous'/self.c.device_id/self.sid
        self.session.mkdir(parents=True)
        self.csv = self.session/'segments.csv'
        self.csv.write_bytes(b'000000.mp4,0,60\n')
        (self.session/'000000.mp4').write_bytes(b'synthetic file presence only')
        self.db = Path(self.c.storage_root)/'index/media.sqlite3'
        self.mock = patch('babycare.index.check_storage', return_value=10**12).start()
        self.addCleanup(patch.stopall)

    def reconcile(self):
        return reconcile_session(self.c, self.sid)

    def test_repeat_append_and_partial_tail(self):
        self.reconcile()
        self.reconcile()
        self.csv.write_bytes(self.csv.read_bytes()+b'000001.mp4,62,120\n000002.mp4,120,')
        r = self.reconcile()
        self.assertEqual(r['segments'], 2)
        self.assertEqual(r['file_states'], {'present': 1, 'missing': 1})
        self.assertEqual(r['gaps'], [{'start_s': 60.0, 'end_s': 62.0}])
        self.assertGreater(r['ignored_tail_bytes'], 0)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM segments').fetchone()[0], 2)
        self.assertFalse(r['decoded_coverage_validated'])

    def test_missing_empty_restored_changed_preserves_baseline(self):
        self.reconcile()
        media = self.session/'000000.mp4'
        media.unlink()
        self.assertEqual(self.reconcile()['file_states'], {'missing': 1})
        media.write_bytes(b'')
        self.assertEqual(self.reconcile()['file_states'], {'empty': 1})
        media.write_bytes(b'replacement')
        self.assertEqual(self.reconcile()['file_states'], {'changed': 1})
        self.assertEqual(self.reconcile()['file_states'], {'changed': 1})

    def test_first_missing_file_can_later_be_observed(self):
        (self.session/'000000.mp4').unlink()
        self.assertEqual(self.reconcile()['file_states'], {'missing': 1})
        (self.session/'000000.mp4').write_bytes(b'recovered')
        self.assertEqual(self.reconcile()['file_states'], {'present': 1})

    def test_changed_or_truncated_csv_does_not_replace_rows(self):
        self.reconcile()
        for replacement in [b'000000.mp4,0,61\n', b'', b'000000.mp4,0,60']:
            self.csv.write_bytes(replacement)
            with self.assertRaises(ValueError): self.reconcile()
            with sqlite3.connect(self.db) as db:
                self.assertEqual(db.execute('SELECT end_s FROM segments').fetchone()[0], 60)

    def test_transaction_rolls_back_when_disk_check_fails_at_commit(self):
        self.reconcile()
        self.csv.write_bytes(self.csv.read_bytes()+b'000001.mp4,60,120\n')
        self.mock.side_effect = [10**12, 10**12, 10**12, StorageUnavailable('injected')]
        with self.assertRaises(StorageUnavailable): self.reconcile()
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM segments').fetchone()[0], 1)
            self.assertEqual(json.loads(db.execute('SELECT summary_json FROM sessions').fetchone()[0])['segments'], 1)

    def test_no_disk_or_unbound_uuid_creates_no_index(self):
        self.mock.side_effect = StorageUnavailable('injected')
        with self.assertRaises(StorageUnavailable): self.reconcile()
        self.assertFalse(self.db.exists())
        self.mock.side_effect = None
        c = Config(storage_root=self.c.storage_root, required_mount=str(self.root))
        with self.assertRaises(StorageUnavailable): reconcile_session(c, self.sid)
        self.assertFalse(self.db.exists())

    def test_reject_path_escape_and_media_symlink(self):
        with self.assertRaises(ValueError): reconcile_session(self.c, self.sid, self.root/'escape.sqlite')
        p = self.session/'000000.mp4'; p.unlink(); p.symlink_to(self.csv)
        with self.assertRaises(ValueError): self.reconcile()
        self.assertFalse(self.db.exists())

    def test_foreign_database_not_modified(self):
        self.db.parent.mkdir()
        with sqlite3.connect(self.db) as db: db.execute('CREATE TABLE unrelated(x)')
        before = self.db.read_bytes()
        with self.assertRaises(ValueError): self.reconcile()
        self.assertEqual(before, self.db.read_bytes())


if __name__ == '__main__':
    unittest.main()
