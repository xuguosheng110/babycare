"""Synthetic policy evidence and fake media lifecycle; no real person labels."""
import fcntl
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from babycare.person_recording import PersonRecordingPolicy, PersonRecordingRuntime, DetectionWorker, load_settings
from babycare.storage import StorageUnavailable


def observation(seq, decision='empty', **changes):
    value = {'epoch': 'synthetic-epoch', 'sequence': seq, 'start_pts': seq * 2,
             'end_pts': (seq + 1) * 2, 'observed_monotonic': (seq + 1) * 2,
             'decision': decision, 'healthy': True, 'camera_stable': True, 'frames': 6}
    value.update(changes)
    return value


class PersonPolicyTests(unittest.TestCase):
    def test_initial_and_default_disabled_always_request_recording(self):
        policy = PersonRecordingPolicy()
        self.assertEqual(policy.tick(0)['desired'], 'record')
        for seq in range(20):
            result = policy.observe(observation(seq), (seq + 1) * 2)
        self.assertEqual(result['desired'], 'record')
        self.assertFalse(result['absence_enabled'])
        self.assertFalse(result['semantic_quality_validated'])

    def test_pause_requires_thirty_seconds_contiguous_healthy_empty(self):
        policy = PersonRecordingPolicy(enable_absence=True)
        for seq in range(15):
            result = policy.observe(observation(seq), (seq + 1) * 2)
            self.assertEqual(result['desired'], 'pause' if seq == 14 else 'record')
        self.assertEqual(result['person_state'], 'absent')

    def test_any_person_immediately_resumes_after_confirmed_empty(self):
        policy = PersonRecordingPolicy(enable_absence=True, absence_seconds=4)
        policy.observe(observation(0), 2)
        self.assertEqual(policy.observe(observation(1), 4)['desired'], 'pause')
        result = policy.observe(observation(2, 'present', healthy=False, camera_stable=False), 6)
        self.assertEqual(result['desired'], 'record')
        self.assertEqual(result['person_state'], 'present')

    def test_unknown_or_unhealthy_never_pauses(self):
        for fields in ({'decision': 'unknown'}, {'healthy': False}, {'camera_stable': False},
                       {'healthy': 1}, {'camera_stable': None}, {'frames': 0}, {'frames': True}):
            with self.subTest(fields=fields):
                policy = PersonRecordingPolicy(enable_absence=True, absence_seconds=4)
                policy.observe(observation(0), 2)
                result = policy.observe(observation(1, **fields), 4)
                self.assertEqual(result['desired'], 'record')
                self.assertEqual(result['person_state'], 'unknown')
                self.assertEqual(policy.observe(observation(2), 6)['desired'], 'record')

    def test_periodic_tick_ages_out_confirmed_empty_without_new_model_result(self):
        policy = PersonRecordingPolicy(enable_absence=True, absence_seconds=4)
        policy.observe(observation(0), 2)
        policy.observe(observation(1), 4)
        self.assertEqual(policy.tick(9)['desired'], 'pause')
        result = policy.tick(9.001)
        self.assertEqual(result['desired'], 'record')
        self.assertEqual(result['reason'], 'observation_stale')

    def test_epoch_change_and_skipped_sequence_reset_empty_duration(self):
        for fields in ({'epoch': 'new-epoch'}, {'sequence': 3}, {'start_pts': 4.1, 'end_pts': 6.1}):
            with self.subTest(fields=fields):
                policy = PersonRecordingPolicy(enable_absence=True, absence_seconds=4)
                policy.observe(observation(0), 2)
                self.assertEqual(policy.observe(observation(1), 4)['desired'], 'pause')
                result = policy.observe(observation(2, **fields), 6)
                self.assertEqual(result['desired'], 'record')
                self.assertEqual(result['person_state'], 'empty_candidate')

    def test_repeated_reversed_or_future_evidence_cannot_reuse_empty_state(self):
        for changed in ({'sequence': 1}, {'start_pts': 0, 'end_pts': 2},
                        {'observed_monotonic': 7}, {'observed_monotonic': 0},
                        {'end_pts': float('nan')}, {'sequence': True}, {'frames': 0}):
            with self.subTest(changed=changed):
                policy = PersonRecordingPolicy(enable_absence=True, absence_seconds=4)
                policy.observe(observation(0), 2)
                policy.observe(observation(1), 4)
                self.assertEqual(policy.observe(observation(2, **changed), 6)['desired'], 'record')

    def test_long_sample_span_does_not_bypass_absence_confirmation(self):
        policy = PersonRecordingPolicy(enable_absence=True)
        result = policy.observe(observation(0, end_pts=30), 2)
        self.assertEqual(result['desired'], 'record')

    def test_invalid_local_clock_returns_to_record_before_error(self):
        policy = PersonRecordingPolicy(enable_absence=True, absence_seconds=4)
        policy.observe(observation(0), 2)
        policy.observe(observation(1), 4)
        with self.assertRaises(ValueError):
            policy.tick(3)
        self.assertEqual(policy.tick(4)['desired'], 'record')

    def test_invalid_policy_settings_rejected(self):
        for changes in ({'enable_absence': 1}, {'absence_seconds': 0}, {'max_gap_s': True},
                        {'stale_seconds': float('inf')}, {'absence_seconds': 10 ** 400}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                PersonRecordingPolicy(**changes)


class FakeClock:
    def __init__(self):
        self.now = 0.0
    def __call__(self):
        return self.now


class FakeStop:
    def __init__(self, clock):
        self.clock, self.stopped = clock, False
    def is_set(self):
        return self.stopped
    def wait(self, seconds):
        self.clock.now += seconds
        return self.stopped


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        config = self.root / 'capture.json'
        config.write_text(json.dumps({'storage_root': str(self.root / 'media'),
                                     'required_mount': str(self.root), 'storage_uuid': 'TEST'}))
        self.settings = {'capture_config': str(config), 'state_dir': str(self.root / 'state'),
                         'spool_parent': str(self.root / 'ram'), 'detector': {},
                         'enable_absence': True, 'absence_seconds': 4}
        self.clock = FakeClock()
        self.stop = FakeStop(self.clock)
        self.events, self.statuses = [], []
        self.decision = lambda seq: 'empty' if seq < 3 else 'present'
        owner = self

        class Source:
            def __init__(self, config, root):
                self.running = False
                owner.events.append(('source-created', config.segment_seconds))
            def start(self):
                self.running = True
                owner.events.append(('source-start', owner.clock()))
            def poll(self):
                if owner.clock() < 2:
                    return []
                seq = int(owner.clock() / 2) - 1
                return [SimpleNamespace(epoch='fake-epoch', sequence=seq,
                    source_start_s=seq * 2, source_end_s=(seq + 1) * 2,
                    path=owner.root / 'ram' / f'{seq}.ts', observed_monotonic_s=(seq + 1) * 2)]
            def healthy(self, now=None):
                return self.running
            def stop(self):
                owner.events.append(('source-stop', owner.clock()))
                self.running = False

        class Sink:
            def __init__(self, config, source, *, segment_seconds):
                self.source = source
                owner.events.append(('sink-config', segment_seconds))
            def start(self):
                if not self.source.running:
                    raise AssertionError('archive cannot restart the source')
                owner.events.append(('sink-start', owner.clock()))
                return f'synthetic-session-{len(owner.events)}'
            def poll(self):
                return {'state': 'recording'}
            def stop(self, finalize=True):
                owner.events.append(('sink-stop', owner.clock(), finalize, self.source.running))

        class Worker:
            def __init__(self, settings, **kwargs):
                self.result = None
                owner.events.append(('worker-start', owner.clock()))
            def submit(self, path, source):
                decision = owner.decision(source['sequence'])
                self.result = (None if decision == 'hang' else
                               {'error': 'detector_timeout'} if decision == 'error' else
                               {'result': {'decision': decision, 'healthy': True,
                                           'camera_stable': True, 'frames': 6}})
            def poll(self):
                result, self.result = self.result, None
                return result
            def close(self):
                owner.events.append(('worker-stop', owner.clock()))
        self.Source, self.Sink, self.Worker = Source, Sink, Worker

    def make_runtime(self, **kwargs):
        return PersonRecordingRuntime(self.settings, self.stop, source_factory=self.Source,
                                      sink_factory=self.Sink, worker_factory=self.Worker,
                                      clock=self.clock, storage_check=kwargs.get('storage_check', lambda _: 10**12))

    def run_runtime(self, seconds=10, **kwargs):
        runtime = self.make_runtime(**kwargs)
        def save(path, status):
            self.statuses.append(dict(status))
        with patch('babycare.person_recording.write_json', side_effect=save):
            runtime.run(seconds)
        return runtime

    def test_pause_keeps_unique_source_open_and_person_resumes_new_archive(self):
        self.run_runtime()
        self.assertEqual(sum(event[0] == 'source-start' for event in self.events), 1)
        self.assertEqual(sum(event[0] == 'source-stop' for event in self.events), 1)
        self.assertEqual(sum(event[0] == 'sink-start' for event in self.events), 2)
        self.assertIn(('source-created', 600), self.events)
        self.assertTrue(all(event[3] for event in self.events if event[0] == 'sink-stop'))
        self.assertTrue(any(status['state'] == 'observing_no_person' for status in self.statuses))
        resumed = [status for status in self.statuses if status['person_state'] == 'present']
        self.assertTrue(any(status['archive_actual'] == 'recording' for status in resumed))
        self.assertFalse(any(status['monitoring_validated'] for status in self.statuses))

    def test_startup_grace_waits_for_first_completed_chunk(self):
        clock = self.clock
        with patch.object(self.Source, 'healthy', lambda source, now=None: source.running and clock() >= 2):
            self.run_runtime(6)
        self.assertEqual(sum(event[0] == 'source-start' for event in self.events), 1)
        self.assertTrue(any(event[0] == 'sink-start' for event in self.events))

    def test_health_clock_is_sampled_after_source_publishes_new_chunk(self):
        original_poll = self.Source.poll
        clock = self.clock
        def publish(source):
            chunks = original_poll(source)
            clock.now += 0.001
            source.published_at = clock()
            return chunks
        def healthy(source, now=None):
            return source.running and now >= source.published_at
        with patch.object(self.Source, 'poll', publish), patch.object(self.Source, 'healthy', healthy):
            self.run_runtime(6)
        self.assertEqual(sum(event[0] == 'source-start' for event in self.events), 1)
        self.assertTrue(any(event[0] == 'sink-start' for event in self.events))

    def test_startup_grace_is_bounded_when_source_never_progresses(self):
        with patch.object(self.Source, 'healthy', return_value=False), patch.object(self.Source, 'poll', return_value=[]):
            self.run_runtime(12)
        self.assertGreaterEqual(sum(event[0] == 'source-start' for event in self.events), 2)
        self.assertFalse(any(event[0] == 'sink-start' for event in self.events))

    def test_detector_error_resumes_archive_without_restarting_source(self):
        self.decision = lambda seq: 'empty' if seq < 2 else 'error'
        self.run_runtime(8)
        self.assertEqual(sum(event[0] == 'source-start' for event in self.events), 1)
        self.assertGreaterEqual(sum(event[0] == 'sink-start' for event in self.events), 2)
        self.assertTrue(any(status['person_state'] == 'unknown'
                            and status['archive_actual'] == 'recording' for status in self.statuses))

    def test_periodic_runtime_tick_resumes_while_inference_is_hung(self):
        self.decision = lambda seq: 'empty' if seq < 2 else 'hang'
        self.run_runtime(12)
        self.assertEqual(sum(event[0] == 'source-start' for event in self.events), 1)
        self.assertGreaterEqual(sum(event[0] == 'sink-start' for event in self.events), 2)
        self.assertTrue(any(status['person_reason'] == 'observation_stale'
                            and status['archive_actual'] == 'recording' for status in self.statuses))

    def test_disabled_absence_never_closes_sink_during_observation(self):
        self.settings['enable_absence'] = False
        self.decision = lambda seq: 'empty'
        self.run_runtime(8)
        self.assertEqual(sum(event[0] == 'sink-start' for event in self.events), 1)
        self.assertEqual(sum(event[0] == 'sink-stop' for event in self.events), 1)
        self.assertFalse(any(status['state'] == 'observing_no_person' for status in self.statuses))

    def test_missing_storage_never_starts_archive_but_observer_runs(self):
        def missing(_):
            raise StorageUnavailable('synthetic missing bound disk')
        self.settings['enable_absence'] = False
        self.run_runtime(6, storage_check=missing)
        self.assertFalse(any(event[0] == 'sink-start' for event in self.events))
        self.assertTrue(any(event[0] == 'worker-start' for event in self.events))
        self.assertFalse((self.root / 'media').exists())

    def test_transition_log_keeps_pause_resume_evidence_without_per_tick_duplicates(self):
        self.run_runtime(10)
        events = [json.loads(line) for line in (self.root / 'state' / 'health.jsonl').read_text().splitlines()]
        self.assertTrue(any(event['state'] == 'observing_no_person' for event in events))
        self.assertTrue(any(event['person_state'] == 'present' for event in events))
        keys = [tuple((key, value) for key, value in event.items() if key != 'observed_at') for event in events]
        self.assertTrue(all(a != b for a, b in zip(keys, keys[1:])))
        self.assertNotIn(str(self.root), json.dumps(events))
        self.assertIn(('sink-config', 600), self.events)

    def test_failed_finalize_attempts_abort_and_retains_live_child_ownership(self):
        runtime = self.make_runtime()
        class LiveFailedSink:
            process = SimpleNamespace(poll=lambda: None)
            _thread = SimpleNamespace(is_alive=lambda: True)
            calls = []
            def stop(self, finalize=True):
                self.calls.append(finalize)
                raise RuntimeError('synthetic shutdown failure')
        sink = runtime.sink = LiveFailedSink()
        with self.assertRaises(RuntimeError):
            runtime._stop_sink()
        self.assertEqual(sink.calls, [True, False])
        self.assertIs(runtime.sink, sink)

    def test_same_agent_lock_rejects_second_usb_owner_without_touching_status(self):
        runtime = self.make_runtime()
        with (runtime.state_dir / 'agent.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch('babycare.person_recording.write_json') as write:
                with self.assertRaises(RuntimeError):
                    runtime.run(2)
                write.assert_not_called()
        self.assertEqual(self.events, [])

    def test_unbound_disk_configuration_prevents_source_launch(self):
        path = Path(self.settings['capture_config'])
        config = json.loads(path.read_text())
        config['storage_uuid'] = ''
        path.write_text(json.dumps(config))
        with self.assertRaises(ValueError):
            self.run_runtime(2)
        self.assertFalse(any(event[0] == 'source-start' for event in self.events))

    def test_settings_require_private_absolute_paths_and_safe_defaults(self):
        path = self.root / 'settings.json'
        settings = dict(self.settings)
        settings.pop('enable_absence')
        path.write_text(json.dumps(settings))
        self.assertNotIn('enable_absence', load_settings(path))
        for changes in ({'state_dir': 'relative'}, {'enable_absence': 1},
                        {'detector_timeout_s': 6}, {'segment_seconds': True}, {'unexpected': True}):
            with self.subTest(changes=changes):
                path.write_text(json.dumps(dict(settings, **changes)))
                with self.assertRaises(ValueError):
                    load_settings(path)


class DetectionDeadlineTests(unittest.TestCase):
    def test_deadline_is_checked_without_waiting_for_worker_reply(self):
        worker = DetectionWorker.__new__(DetectionWorker)
        worker.clock = lambda: 6
        worker.timeout_s, worker.pending = 5, 0
        with patch.object(worker, 'close') as close:
            self.assertEqual(worker.poll(), {'error': 'detector_timeout'})
            close.assert_called_once()
