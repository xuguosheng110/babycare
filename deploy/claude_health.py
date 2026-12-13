"""Bounded Claude Code health interpretation; sends allowlisted operational fields only.

Replaces the retired DSH health probe (user decision 2026-10-09). Invokes the
private babycare-claude launcher with --bare -p, empty --tools,
--no-session-persistence and --output-format json inside a dedicated empty work
directory, with a hard timeout of at most 120 seconds. Parses the JSON reply,
requires is_error=false plus an actual result string, records only modelUsage
model names (costs are never trusted or written), redacts all launcher/provider
error output, and writes an atomic 0600 advisory report. Advisory only: this
module never takes automatic production actions.
"""
import argparse
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

SNAPSHOT_KEYS = ('state', 'code', 'updated_at', 'last_progress_at',
                 'monitoring_validated', 'event_detection')
HEARTBEAT_MAX_AGE_SECONDS = 30
MAX_TIMEOUT_SECONDS = 120
DEFAULT_TIMEOUT_SECONDS = 120
CONCLUSION_TEXT_LIMIT = 8000


def parse_timestamp(value):
    """Return an aware UTC datetime, or None for naive/invalid/non-string input."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def heartbeat_stale(updated_at, observed):
    """Missing, naive, invalid or future timestamps all count as stale."""
    parsed = parse_timestamp(updated_at)
    if parsed is None:
        return True
    age_seconds = (observed - parsed).total_seconds()
    if age_seconds < 0:
        return True
    return age_seconds > HEARTBEAT_MAX_AGE_SECONDS


def build_snapshot(current, observed):
    """Explicit allowlisted snapshot; unknown state fields never leave the device."""
    if not isinstance(current, dict):
        current = {}
    snapshot = {key: current.get(key) for key in SNAPSHOT_KEYS}
    snapshot['heartbeat_stale'] = heartbeat_stale(snapshot['updated_at'], observed)
    return snapshot


def build_prompt(snapshot):
    return ('只根据以下脱敏设备状态，用中文给出最多3条运维结论。不使用工具、不读取文件。'
            'capturing_unverified仅代表采集时间戳前进，不代表宝宝安全或完整监护。'
            'heartbeat_stale为true必须报告心跳过期。waiting_disk说明等待已绑定数据盘，不能建议格式化。'
            '不得宣称检测到宝宝事件，不做任何操作。状态：'
            + json.dumps(snapshot, ensure_ascii=False))


def build_command(launcher, prompt):
    return [launcher, '--bare', '-p', prompt, '--tools', '',
            '--no-session-persistence', '--output-format', 'json']


def resolve_timeout(config):
    try:
        requested = int(config.get('timeout_seconds', DEFAULT_TIMEOUT_SECONDS))
    except (TypeError, ValueError):
        requested = DEFAULT_TIMEOUT_SECONDS
    if requested <= 0:
        requested = DEFAULT_TIMEOUT_SECONDS
    return min(requested, MAX_TIMEOUT_SECONDS)


def prepare_workspace(workspace):
    """Ensure a dedicated empty 0700 work dir; a non-empty dir is a config error."""
    path = Path(workspace)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        path.chmod(0o700)
    except OSError:
        pass
    return not any(path.iterdir())


def interpret_payload(payload):
    """Classify parsed launcher JSON.

    Returns (status, conclusion, model_names, failure_reason). Only fixed
    failure reasons are returned; raw provider output is never propagated.
    """
    if not isinstance(payload, dict):
        return 'failed', None, [], 'unexpected_output_schema'
    if payload.get('is_error') is not False:
        return 'failed', None, [], 'model_reported_error'
    result = payload.get('result')
    if not isinstance(result, str) or not result.strip():
        return 'failed', None, [], 'missing_actual_result'
    usage = payload.get('modelUsage')
    model_names = []
    if isinstance(usage, dict):
        model_names = sorted(key for key in usage if isinstance(key, str))
    return 'generated', result[:CONCLUSION_TEXT_LIMIT], model_names, None


def interpret_output(stdout_text):
    try:
        payload = json.loads(stdout_text)
    except (TypeError, ValueError):
        return 'failed', None, [], 'unparsable_json_output'
    return interpret_payload(payload)


def load_state(state_file):
    try:
        return json.loads(Path(state_file).read_text())
    except (OSError, ValueError):
        return {}


def write_report(output_dir, result):
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = output / 'latest.json.tmp'
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    temporary.chmod(0o600)
    os.replace(temporary, output / 'latest.json')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text())
    observed = datetime.now(timezone.utc)
    snapshot = build_snapshot(load_state(config['state_file']), observed)
    base = {'observed_at': observed.isoformat(), 'snapshot': snapshot,
            'advisory_only': True, 'automatic_actions': False}

    if not prepare_workspace(config['workspace']):
        result = dict(base, status='failed', failure_reason='workspace_not_empty')
        write_report(config['output_dir'], result)
        print(json.dumps({'status': result['status'], 'automatic_actions': False}))
        return 1

    command = build_command(config['launcher'], build_prompt(snapshot))
    timeout_seconds = resolve_timeout(config)
    try:
        completed = subprocess.run(command, cwd=config['workspace'], env=os.environ,
                                   capture_output=True, timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        result = dict(base, status='timeout')
    except OSError:
        result = dict(base, status='failed', failure_reason='launcher_not_executable')
    else:
        if completed.returncode != 0:
            # Launcher/provider stdout and stderr are deliberately discarded (redaction).
            result = dict(base, status='failed', failure_reason='launcher_returncode_nonzero')
        else:
            status, conclusion, model_names, failure_reason = interpret_output(
                completed.stdout.decode(errors='replace'))
            result = dict(base, status=status)
            if status == 'generated':
                result['conclusion'] = conclusion
                result['model_names'] = model_names
            else:
                result['failure_reason'] = failure_reason
    write_report(config['output_dir'], result)
    print(json.dumps({'status': result['status'], 'automatic_actions': False}))
    return 0 if result['status'] == 'generated' else 1


if __name__ == '__main__':
    os.umask(0o077)
    raise SystemExit(main())
