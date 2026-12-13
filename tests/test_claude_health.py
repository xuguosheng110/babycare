import contextlib
import importlib.util
import io
import json
import stat
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'claude_health', Path(__file__).parents[1] / 'deploy/claude_health.py')
health = importlib.util.module_from_spec(spec)
spec.loader.exec_module(health)

SECRET = 'test-secret-not-real'


def success_payload(result='结论：心跳正常，无自动操作。', model_usage=None):
    return json.dumps({
        'is_error': False,
        'subtype': 'success',
        'result': result,
        'modelUsage': (model_usage if model_usage is not None
                       else {'qwen3.8-max': {'costUSD': 0.0123, 'inputTokens': 100}}),
        'total_cost_usd': 0.0123,
    })


class ClaudeHealthTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.workspace = self.root / 'work'
        self.output = self.root / 'out'
        now = datetime.now(timezone.utc).isoformat()
        state = {'state': 'capturing_unverified', 'code': 0,
                 'updated_at': now, 'last_progress_at': now,
                 'monitoring_validated': False, 'event_detection': 'disabled',
                 'rtsp_password': 'excluded-secret',
                 'private_media_path': '/mnt/excluded-media'}
        (self.root / 'state.json').write_text(json.dumps(state))
        config = {'launcher': str(self.root / 'babycare-claude'),
                  'state_file': str(self.root / 'state.json'),
                  'workspace': str(self.workspace),
                  'output_dir': str(self.output),
                  'timeout_seconds': 120}
        self.config_path = self.root / 'config.json'
        self.config_path.write_text(json.dumps(config))

    def tearDown(self):
        self._tmp.cleanup()

    def write_config(self, **overrides):
        config = json.loads(self.config_path.read_text())
        config.update(overrides)
        self.config_path.write_text(json.dumps(config))

    def run_main(self):
        with patch('sys.argv', ['claude_health', '--config', str(self.config_path)]), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            code = health.main()
        return code, printed.getvalue(), json.loads((self.output / 'latest.json').read_text())

    def report_text(self):
        return (self.output / 'latest.json').read_text()


class CommandConstructionTests(ClaudeHealthTestBase):
    def test_launcher_invoked_bare_tool_less_json_with_allowlisted_prompt(self):
        with patch.object(health.subprocess, 'run',
                          return_value=SimpleNamespace(returncode=0,
                                                       stdout=success_payload().encode(),
                                                       stderr=b'')) as run:
            code, _, report = self.run_main()
        self.assertEqual(code, 0)
        command = run.call_args.args[0]
        self.assertEqual(command[0], str(self.root / 'babycare-claude'))
        for flag in ('--bare', '--no-session-persistence'):
            self.assertIn(flag, command)
        self.assertEqual(command[command.index('--output-format') + 1], 'json')
        self.assertEqual(command[command.index('--tools') + 1], '')
        prompt = command[command.index('-p') + 1]
        self.assertIn('capturing_unverified', prompt)
        joined = repr(command)
        self.assertNotIn('excluded-secret', joined)
        self.assertNotIn('/mnt/excluded-media', joined)
        self.assertNotIn(SECRET, joined)
        self.assertEqual(run.call_args.kwargs['cwd'], str(self.workspace))
        self.assertLessEqual(run.call_args.kwargs['timeout'], 120)
        self.assertEqual(report['status'], 'generated')
        self.assertTrue(report['advisory_only'])
        self.assertFalse(report['automatic_actions'])
        self.assertEqual(report['conclusion'], '结论：心跳正常，无自动操作。')

    def test_timeout_is_capped_at_120_seconds(self):
        self.write_config(timeout_seconds=600)
        with patch.object(health.subprocess, 'run',
                          return_value=SimpleNamespace(returncode=0,
                                                       stdout=success_payload().encode(),
                                                       stderr=b'')) as run:
            self.run_main()
        self.assertEqual(run.call_args.kwargs['timeout'], 120)

    def test_non_empty_workspace_refuses_to_invoke_launcher(self):
        self.workspace.mkdir(parents=True)
        (self.workspace / 'leftover.txt').write_text('x')
        with patch.object(health.subprocess, 'run') as run:
            code, _, report = self.run_main()
        run.assert_not_called()
        self.assertEqual(code, 1)
        self.assertEqual(report['status'], 'failed')
        self.assertEqual(report['failure_reason'], 'workspace_not_empty')


class SnapshotAndHeartbeatTests(ClaudeHealthTestBase):
    def test_heartbeat_treats_naive_invalid_future_and_old_as_stale(self):
        observed = datetime(2026, 10, 9, 12, 0, 0, tzinfo=timezone.utc)
        fresh = (observed - timedelta(seconds=5)).isoformat()
        old = (observed - timedelta(seconds=31)).isoformat()
        future = (observed + timedelta(seconds=60)).isoformat()
        naive = datetime(2026, 10, 9, 11, 59, 55).isoformat()
        self.assertFalse(health.heartbeat_stale(fresh, observed))
        self.assertTrue(health.heartbeat_stale(old, observed))
        self.assertTrue(health.heartbeat_stale(future, observed))
        self.assertTrue(health.heartbeat_stale(naive, observed))
        self.assertTrue(health.heartbeat_stale('not-a-timestamp', observed))
        self.assertTrue(health.heartbeat_stale(None, observed))
        self.assertTrue(health.heartbeat_stale(12345, observed))

    def test_snapshot_is_explicit_allowlist(self):
        observed = datetime.now(timezone.utc)
        snapshot = health.build_snapshot(
            {'updated_at': observed.isoformat(), 'rtsp_password': SECRET,
             'private_media_path': '/mnt/excluded-media'}, observed)
        self.assertEqual(sorted(snapshot), sorted(health.SNAPSHOT_KEYS + ('heartbeat_stale',)))
        self.assertNotIn('rtsp_password', snapshot)
        self.assertFalse(snapshot['heartbeat_stale'])

    def test_missing_state_file_yields_stale_snapshot_not_crash(self):
        self.write_config(state_file=str(self.root / 'absent.json'))
        with patch.object(health.subprocess, 'run',
                          return_value=SimpleNamespace(returncode=0,
                                                       stdout=success_payload().encode(),
                                                       stderr=b'')) as run:
            code, _, report = self.run_main()
        self.assertEqual(code, 0)
        self.assertIsNone(report['snapshot']['state'])
        self.assertTrue(report['snapshot']['heartbeat_stale'])
        prompt = run.call_args.args[0][run.call_args.args[0].index('-p') + 1]
        self.assertIn('"heartbeat_stale": true', prompt)


class OutputSchemaTests(ClaudeHealthTestBase):
    def test_valid_payload_records_model_names_but_never_costs(self):
        payload = success_payload(model_usage={'qwen3.8-max': {'costUSD': 0.5, 'inputTokens': 3}})
        with patch.object(health.subprocess, 'run',
                          return_value=SimpleNamespace(returncode=0,
                                                       stdout=payload.encode(), stderr=b'')):
            code, _, report = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(report['model_names'], ['qwen3.8-max'])
        text = self.report_text()
        self.assertNotIn('costUSD', text)
        self.assertNotIn('total_cost_usd', text)
        self.assertNotIn('0.0123', text)

    def test_is_error_true_is_rejected(self):
        status, conclusion, names, reason = health.interpret_output(
            json.dumps({'is_error': True, 'result': 'x'}))
        self.assertEqual(status, 'failed')
        self.assertIsNone(conclusion)
        self.assertEqual(names, [])
        self.assertEqual(reason, 'model_reported_error')

    def test_non_boolean_is_error_is_rejected(self):
        _, _, _, reason = health.interpret_output(json.dumps({'is_error': 'false', 'result': 'x'}))
        self.assertEqual(reason, 'model_reported_error')

    def test_missing_empty_or_non_string_result_is_rejected(self):
        for payload in ({'is_error': False},
                        {'is_error': False, 'result': ''},
                        {'is_error': False, 'result': '   '},
                        {'is_error': False, 'result': 42}):
            status, conclusion, _, reason = health.interpret_output(json.dumps(payload))
            self.assertEqual(status, 'failed')
            self.assertIsNone(conclusion)
            self.assertEqual(reason, 'missing_actual_result')

    def test_unparsable_or_non_object_output_is_rejected(self):
        self.assertEqual(health.interpret_output('not json')[3], 'unparsable_json_output')
        self.assertEqual(health.interpret_output('[1, 2]')[3], 'unexpected_output_schema')

    def test_schema_failure_end_to_end_marks_failed_without_model_text(self):
        payload = json.dumps({'is_error': False, 'result': ''})
        with patch.object(health.subprocess, 'run',
                          return_value=SimpleNamespace(returncode=0,
                                                       stdout=payload.encode(), stderr=b'')):
            code, _, report = self.run_main()
        self.assertEqual(code, 1)
        self.assertEqual(report['status'], 'failed')
        self.assertEqual(report['failure_reason'], 'missing_actual_result')
        self.assertNotIn('conclusion', report)


class FailurePrivacyTests(ClaudeHealthTestBase):
    def test_nonzero_returncode_redacts_stderr_and_stdout(self):
        with patch.object(health.subprocess, 'run',
                          return_value=SimpleNamespace(returncode=1, stdout=b'ignored',
                                                       stderr=SECRET.encode())):
            code, printed, report = self.run_main()
        self.assertEqual(code, 1)
        self.assertEqual(report['status'], 'failed')
        self.assertEqual(report['failure_reason'], 'launcher_returncode_nonzero')
        self.assertNotIn('conclusion', report)
        self.assertNotIn(SECRET, self.report_text())
        self.assertNotIn(SECRET, printed)
        self.assertFalse(report['automatic_actions'])

    def test_timeout_marks_timeout_and_keeps_output_out_of_report(self):
        with patch.object(health.subprocess, 'run',
                          side_effect=subprocess.TimeoutExpired(cmd=['launcher'], timeout=120,
                                                                stderr=SECRET.encode())):
            code, printed, report = self.run_main()
        self.assertEqual(code, 1)
        self.assertEqual(report['status'], 'timeout')
        self.assertFalse(report['automatic_actions'])
        self.assertTrue(report['advisory_only'])
        self.assertNotIn(SECRET, self.report_text())
        self.assertEqual(json.loads(printed)['status'], 'timeout')

    def test_missing_launcher_binary_is_failed_not_crash(self):
        with patch.object(health.subprocess, 'run', side_effect=OSError('no exec')):
            code, _, report = self.run_main()
        self.assertEqual(code, 1)
        self.assertEqual(report['status'], 'failed')
        self.assertEqual(report['failure_reason'], 'launcher_not_executable')


class ReportFileTests(ClaudeHealthTestBase):
    def test_report_is_atomic_and_mode_0600(self):
        with patch.object(health.subprocess, 'run',
                          return_value=SimpleNamespace(returncode=0,
                                                       stdout=success_payload().encode(),
                                                       stderr=b'')):
            self.run_main()
        latest = self.output / 'latest.json'
        self.assertEqual(stat.S_IMODE(latest.stat().st_mode), 0o600)
        self.assertFalse((self.output / 'latest.json.tmp').exists())
        json.loads(latest.read_text())

    def test_excluded_state_fields_never_reach_report(self):
        with patch.object(health.subprocess, 'run',
                          return_value=SimpleNamespace(returncode=0,
                                                       stdout=success_payload().encode(),
                                                       stderr=b'')):
            self.run_main()
        text = self.report_text()
        self.assertNotIn('excluded-secret', text)
        self.assertNotIn('/mnt/excluded-media', text)


if __name__ == '__main__':
    unittest.main()
