import fcntl
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from babycare.index_worker import run_once
from babycare.storage import StorageUnavailable


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.config=self.root/'config.json';self.state=self.root/'state'
        self.config.write_text(json.dumps({'storage_root':str(self.root/'data'),
            'required_mount':str(self.root),'storage_uuid':'TEST'}))
        self.directory=self.root/'data/continuous/test-camera';self.directory.mkdir(parents=True)
        self.guard=patch('babycare.index_worker.check_storage',return_value=10**12).start()
        self.reconcile=patch('babycare.index_worker.reconcile_session',return_value={
            'segments':1,'file_states':{'present':1},'gaps':[],'overlaps':[],'ignored_tail_bytes':0}).start()
        self.addCleanup(patch.stopall)

    def make_session(self,i,ready=True):
        p=self.directory/f'20261008T000000Z-{i:010x}';p.mkdir()
        if ready:(p/'segments.csv').touch()
        return p.name

    def test_round_robin_bounded_and_resumes_across_calls(self):
        ids=[self.make_session(i) for i in range(3)]
        observed=[]
        for _ in range(4):
            r=run_once(self.config,self.state,max_sessions=1);observed.append(r['cursor'])
            self.assertEqual(len(r['sessions']),1);self.assertFalse(r['monitoring_validated'])
        self.assertEqual(observed,ids+[ids[0]])

    def test_failure_advances_cursor_so_other_sessions_are_not_starved(self):
        self.make_session(1);second=self.make_session(2)
        self.reconcile.side_effect=ValueError('private details never copied to status')
        r=run_once(self.config,self.state,1);self.assertEqual(r['state'],'degraded')
        self.assertNotIn('private details',(self.state/'status.json').read_text())
        self.reconcile.side_effect=None
        self.assertEqual(run_once(self.config,self.state,1)['cursor'],second)

    def test_no_disk_does_not_reconcile_or_create_data_index(self):
        self.guard.side_effect=StorageUnavailable('injected')
        self.assertEqual(run_once(self.config,self.state)['state'],'waiting_storage')
        self.reconcile.assert_not_called();self.assertFalse((self.root/'data/index').exists())

    def test_missing_empty_and_pending_are_not_healthy(self):
        self.make_session(1,False)
        self.assertEqual(run_once(self.config,self.state)['state'],'degraded')
        self.make_session(2)
        self.reconcile.return_value['file_states']={'missing':1}
        self.assertEqual(run_once(self.config,self.state)['state'],'degraded')
        self.reconcile.return_value.update(segments=0,file_states={})
        self.assertEqual(run_once(self.config,self.state)['state'],'degraded')

    def test_lock_prevents_second_writer_from_replacing_status(self):
        self.state.mkdir();(self.state/'status.json').write_text('{"sentinel":1}')
        with (self.state/'worker.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(RuntimeError):run_once(self.config,self.state)
        self.assertEqual((self.state/'status.json').read_text(),'{"sentinel":1}')

    def test_interrupted_pass_does_not_leave_previous_success_status(self):
        self.make_session(1)
        run_once(self.config,self.state)
        self.reconcile.side_effect=KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):run_once(self.config,self.state)
        self.assertEqual(json.loads((self.state/'status.json').read_text())['state'],'starting')

    def test_discovery_limit_counts_non_session_entries(self):
        with patch('babycare.index_worker.Path.iterdir',return_value=iter([self.config]*4097)):
            self.assertEqual(run_once(self.config,self.state)['state'],'failed')
        self.reconcile.assert_not_called()

    def test_source_symlink_is_refused(self):
        (self.directory/'escape').symlink_to(self.root,target_is_directory=True)
        self.assertEqual(run_once(self.config,self.state)['state'],'failed')
        self.reconcile.assert_not_called()


if __name__=='__main__':unittest.main()
