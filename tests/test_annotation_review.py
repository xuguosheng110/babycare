import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from babycare.config import Config
from babycare.storage import StorageUnavailable
from experiments.annotations import template
from experiments.review_annotations import ReviewSession, collect_review, digest


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'data'
        self.root.mkdir()
        self.batch = self.root / 'annotations'
        self.batch.mkdir()
        self.source = self.root / 'synthetic.mp4'
        self.source.write_bytes(b'unit-test-only-placeholder-not-family-media')
        self.record = template(digest(self.source), 2.0, 'b'*64)
        (self.batch / 'annotation-0.json').write_text(json.dumps(self.record))
        (self.batch / 'private-sources.json').write_text(json.dumps([str(self.source)]))
        self.config = Config(storage_root=str(self.root), required_mount=self.temp.name, storage_uuid='test')
        self.gate = patch('experiments.review_annotations.check_storage').start()
        self.addCleanup(patch.stopall)

    def session(self):
        return ReviewSession(self.config, self.batch, 0)

    def proposal(self):
        proposed = copy.deepcopy(self.record)
        proposed['review_status'] = 'reviewed'
        proposed['spans'][0]['events']['cry'] = 'positive'
        return proposed

    def test_inspect_is_read_only_and_summary_has_no_path_or_source_hash(self):
        before = sorted(self.batch.iterdir())
        summary = self.session().summary()
        self.assertEqual(before, sorted(self.batch.iterdir()))
        self.assertTrue(summary['source_verified'])
        self.assertFalse(summary['labels_written'])
        self.assertNotIn(str(self.source), json.dumps(summary))
        self.assertNotIn(self.record['source_sha256'], json.dumps(summary))

    def test_revision_preserves_original_and_unknown_dimensions(self):
        original = (self.batch / 'annotation-0.json').read_bytes()
        session = self.session()
        path, result = session.save(self.proposal(), 'test-operator')
        self.assertEqual((self.batch / 'annotation-0.json').read_bytes(), original)
        self.assertEqual(result['scored_seconds']['cry'], 2)
        self.assertEqual(result['scored_seconds']['finger_sucking'], 0)
        data = json.loads(path.read_text())
        self.assertEqual(data['review_audit']['base_annotation_sha256'], digest(self.batch / 'annotation-0.json'))
        self.assertFalse(data['review_audit']['event_quality_validated'])
        second, _ = session.save(self.proposal(), 'test-operator')
        self.assertNotEqual(path, second)
        self.assertEqual(len(list((self.batch / 'reviews').glob('*.json'))), 2)

    def test_reject_source_change_before_open_and_during_review(self):
        session = self.session()
        self.source.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            session.save(self.proposal(), 'tester')
        with self.assertRaises(ValueError):
            self.session()
        self.assertFalse((self.batch / 'reviews').exists())

    def test_reject_changed_mapping_and_base_without_writing(self):
        for filename in ('private-sources.json', 'annotation-0.json'):
            with self.subTest(filename=filename):
                p = self.batch / filename
                original = p.read_text()
                session = self.session()
                p.write_text(original+' ')
                with self.assertRaises(ValueError):
                    session.save(self.proposal(), 'tester')
                p.write_text(original)
        self.assertFalse((self.batch / 'reviews').exists())

    def test_reject_external_source_and_redirected_symlink(self):
        external = Path(self.temp.name) / 'outside.mp4'
        external.write_bytes(self.source.read_bytes())
        link = self.root / 'link.mp4'
        link.symlink_to(self.source)
        mapping = self.batch / 'private-sources.json'
        mapping.write_text(json.dumps([str(link)]))
        session = self.session()
        link.unlink()
        link.symlink_to(external)
        with self.assertRaises(ValueError):
            session.save(self.proposal(), 'tester')
        with self.assertRaises(ValueError):
            self.session()

    def test_reject_review_output_symlink_even_to_valid_disk_directory(self):
        (self.root / 'other').mkdir()
        (self.batch / 'reviews').symlink_to(self.root / 'other')
        with self.assertRaises(ValueError):
            self.session().save(self.proposal(), 'tester')
        self.assertEqual(list((self.root / 'other').iterdir()), [])

    def test_missing_disk_stops_playback_and_save(self):
        session = self.session()
        self.gate.side_effect = StorageUnavailable('missing')
        with self.assertRaises(StorageUnavailable):
            session.save(self.proposal(), 'tester')
        with patch('experiments.review_annotations.subprocess.run') as run:
            with self.assertRaises(StorageUnavailable):
                session.play(0, 1)
            run.assert_not_called()
        self.assertFalse((self.batch / 'reviews').exists())

    def test_reject_metadata_and_unknown_completion_changes(self):
        session = self.session()
        for key, val in [('source_sha256','c'*64), ('source_group_sha256','c'*64),
                         ('duration_s',3), ('split','test'), ('review_status','unreviewed')]:
            proposed = self.proposal()
            proposed[key] = val
            with self.subTest(key=key), self.assertRaises(ValueError):
                session.save(proposed, 'tester')
        with self.assertRaises(ValueError):
            session.save(self.proposal(), '../operator')
        proposed = self.proposal()
        proposed['spans'][0]['end_s'] = 1
        with self.assertRaises(ValueError):
            session.save(proposed, 'tester')

    def test_publish_failure_leaves_no_complete_revision_or_overwrite(self):
        session = self.session()
        with patch('experiments.review_annotations.os.link', side_effect=OSError('disk error')):
            with self.assertRaises(OSError):
                session.save(self.proposal(), 'tester')
        self.assertEqual(list((self.batch / 'reviews').iterdir()), [])
        self.assertEqual(json.loads((self.batch / 'annotation-0.json').read_text()), self.record)

    def test_playback_is_bounded_local_only_and_failure_propagates(self):
        session = self.session()
        with patch('experiments.review_annotations.subprocess.run') as run:
            session.play(.5, 1.5)
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[cmd.index('-protocol_whitelist')+1], 'file,pipe')
            self.assertEqual(cmd[-1], str(self.source))
            self.assertEqual(run.call_args.kwargs['timeout'], 31)
            run.side_effect = subprocess.CalledProcessError(1, ['ffplay'])
            with self.assertRaises(subprocess.CalledProcessError):
                session.play(0, 1)
        for start, end in ((-1,1),(0,3),(1,1),(0,float('nan')),(False,1)):
            with self.assertRaises(ValueError):
                session.play(start, end)

    def test_interactive_unknown_defaults_and_explicit_cancel(self):
        # No actual operator or real labels: all fixtures are synthetic.
        for confirmation in ('SAVE', 'cancel'):
            answers = iter(['', 'n'] + [''] * 10 + [confirmation])
            with patch('builtins.print'):
                result = collect_review(self.session(), lambda _: next(answers))
            if confirmation == 'SAVE':
                self.assertTrue(all(v == 'unknown' for v in result['spans'][0]['events'].values()))
            else:
                self.assertIsNone(result)
        self.assertFalse((self.batch / 'reviews').exists())

    def test_interactive_partitions_source_and_does_not_propagate_labels(self):
        answers = iter(['1', 'n', 'adult', '', ''] + ['positive'] + [''] * 6 +
                       ['', 'n'] + [''] * 10 + ['SAVE'])
        with patch('builtins.print'):
            result = collect_review(self.session(), lambda _: next(answers))
        self.assertEqual([(s['start_s'], s['end_s']) for s in result['spans']], [(0,1),(1,2)])
        self.assertEqual(result['spans'][0]['events']['cry'], 'positive')
        self.assertEqual(result['spans'][1]['events']['cry'], 'unknown')
        self.assertEqual(result['spans'][1]['subject'], 'unknown')


if __name__ == '__main__':
    unittest.main()
