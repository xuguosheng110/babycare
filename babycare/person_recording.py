"""Experimental any-person archive control; observation never pauses with archive.

Unknown or stale evidence requests recording. Empty-scene control is separately
opted in; it is not infant identity, baby-event detection, or safety monitoring.
"""
import argparse
from dataclasses import replace
import fcntl
import json
import math
import multiprocessing
import os
from pathlib import Path
import signal
import threading
import time
from datetime import datetime, timezone

from .config import Config
from .storage import check_storage, write_json


def _number(value, *, positive=False):
    try:
        return (type(value) in (int, float) and math.isfinite(value)
                and (value > 0 if positive else value >= 0))
    except OverflowError:
        return False


class PersonRecordingPolicy:
    """Bounded state machine over explicitly healthy, current person observations."""
    def __init__(self, *, enable_absence=False, absence_seconds=30, max_gap_s=4, stale_seconds=5):
        if type(enable_absence) is not bool or not all(_number(x, positive=True)
                for x in (absence_seconds, max_gap_s, stale_seconds)):
            raise ValueError('Invalid person policy settings')
        self.enabled = enable_absence
        self.absence_seconds, self.max_gap_s, self.stale_seconds = absence_seconds, max_gap_s, stale_seconds
        self.epoch = None
        self.sequence = self.last_end = self.empty_since = self.last_observed = None
        self.last_now = None
        self.state, self.reason = 'unknown', 'awaiting_observation'

    def unknown(self, reason='observation_unknown'):
        self.empty_since = None
        self.state, self.reason = 'unknown', reason
        return self._result()

    def _result(self):
        return {'desired': 'pause' if self.enabled and self.state == 'absent' else 'record',
                'person_state': self.state, 'reason': self.reason,
                'absence_enabled': self.enabled, 'absence_seconds': self.absence_seconds,
                'semantic_quality_validated': False, 'person_mode': 'experimental_any_person'}

    def tick(self, now):
        if not _number(now) or (self.last_now is not None and now < self.last_now):
            self.unknown('invalid_local_clock')
            raise ValueError('Invalid monotonic clock')
        self.last_now = now
        if self.last_observed is None or now - self.last_observed > self.stale_seconds:
            return self.unknown('observation_stale')
        return self._result()

    def observe(self, observation, now):
        self.tick(now)
        if not isinstance(observation, dict):
            return self.unknown('invalid_observation')
        epoch, seq = observation.get('epoch'), observation.get('sequence')
        start, end = observation.get('start_pts'), observation.get('end_pts')
        observed = observation.get('observed_monotonic')
        decision = observation.get('decision')
        if (not isinstance(epoch, str) or not epoch or type(seq) is not int or seq < 0
                or not all(_number(x) for x in (start, end, observed))
                or end <= start or end - start > self.max_gap_s
                or observed > now or now - observed > self.stale_seconds
                or decision not in ('present', 'empty', 'unknown')):
            return self.unknown('invalid_or_stale_observation')
        changed_epoch = self.epoch != epoch
        if not changed_epoch and (self.sequence is not None and seq <= self.sequence
                                   or self.last_end is not None and end <= self.last_end):
            return self.unknown('replayed_observation')
        continuity = (not changed_epoch and self.sequence is not None and seq == self.sequence + 1
                      and self.last_end is not None and 0 <= start - self.last_end <= 0.05
                      and 0 < end - self.last_end <= self.max_gap_s)
        if not continuity:
            self.empty_since = None
        self.epoch, self.sequence, self.last_end = epoch, seq, end
        self.last_observed = observed
        if decision == 'present':
            self.empty_since = None
            self.state, self.reason = 'present', 'person_detected'
        elif (decision == 'empty' and observation.get('healthy') is True
              and observation.get('camera_stable') is True
              and type(observation.get('frames')) is int and observation['frames'] > 0):
            if self.empty_since is None:
                self.empty_since = start
            if end - self.empty_since >= self.absence_seconds:
                self.state, self.reason = 'absent', 'continuous_healthy_empty_scene'
            else:
                self.state, self.reason = 'empty_candidate', 'empty_confirmation_pending'
        else:
            self.unknown('observation_unknown_or_unhealthy')
        return self._result()


def _detector_process(connection, settings):
    try:
        from .person_detector import PersonDetector
        detector = PersonDetector.from_settings(settings)
        while True:
            request = connection.recv()
            if request is None:
                break
            try:
                result = detector.analyze_chunk(request['path'], source=request['source'])
                connection.send({'result': result})
            except Exception:
                connection.send({'error': 'detector_failed'})
    except (Exception, KeyboardInterrupt):
        try:
            connection.send({'error': 'detector_initialization_failed'})
        except (OSError, EOFError):
            pass
    finally:
        connection.close()


class DetectionWorker:
    """One spawned BPU worker; deadline and termination remain in the parent."""
    def __init__(self, settings, *, timeout_s=5, clock=time.monotonic):
        self.clock, self.timeout_s = clock, timeout_s
        context = multiprocessing.get_context('spawn')
        self.connection, child = context.Pipe()
        self.process = context.Process(target=_detector_process, args=(child, settings), daemon=True)
        self.process.start()
        child.close()
        self.pending = None

    def submit(self, path, source):
        if self.pending is not None:
            raise RuntimeError('Detector already busy')
        self.pending = self.clock()
        self.connection.send({'path': str(path), 'source': source})

    def poll(self):
        if self.pending is None:
            return None
        if self.clock() - self.pending > self.timeout_s:
            self.close()
            return {'error': 'detector_timeout'}
        try:
            if self.connection.poll():
                result = self.connection.recv()
                self.pending = None
                return result
        except (OSError, EOFError):
            self.pending = None
            return {'error': 'detector_lost'}
        if not self.process.is_alive():
            self.pending = None
            return {'error': 'detector_lost'}
        return None

    def close(self):
        self.pending = None
        if self.process.is_alive():
            self.process.terminate()
        self.process.join(timeout=1)
        if self.process.is_alive():
            self.process.kill()
            self.process.join(timeout=1)
        self.connection.close()


def load_settings(path):
    settings = json.loads(Path(path).read_text())
    allowed = {'capture_config', 'state_dir', 'spool_parent', 'detector', 'enable_absence',
               'absence_seconds', 'max_gap_s', 'stale_seconds', 'detector_timeout_s', 'segment_seconds'}
    if not isinstance(settings, dict) or set(settings) - allowed:
        raise ValueError('Invalid person runtime settings')
    for field in ('capture_config', 'state_dir', 'spool_parent'):
        if not isinstance(settings.get(field), str) or not Path(settings[field]).is_absolute():
            raise ValueError('Absolute runtime paths required')
    if not isinstance(settings.get('detector'), dict):
        raise ValueError('Private detector settings required')
    enabled = settings.get('enable_absence', False)
    PersonRecordingPolicy(enable_absence=enabled, absence_seconds=settings.get('absence_seconds', 30),
                          max_gap_s=settings.get('max_gap_s', 4), stale_seconds=settings.get('stale_seconds', 5))
    timeout = settings.get('detector_timeout_s', 5)
    segment = settings.get('segment_seconds', 600)
    if not _number(timeout, positive=True) or timeout > 5 or type(segment) is not int or not 1 <= segment <= 3600:
        raise ValueError('Invalid detector deadline or segment length')
    return settings


class PersonRecordingRuntime:
    def __init__(self, settings, stop=None, *, source_factory=None, sink_factory=None,
                 worker_factory=None, storage_check=check_storage, clock=time.monotonic):
        self.settings, self.stop = settings, stop or threading.Event()
        self.clock, self.storage_check = clock, storage_check
        self.state_dir = Path(settings['state_dir'])
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if source_factory is None or sink_factory is None:
            from .live_archive import LiveSource, ArchiveSink
            source_factory = source_factory or LiveSource
            sink_factory = sink_factory or ArchiveSink
        self.source_factory, self.sink_factory = source_factory, sink_factory
        self.worker_factory = worker_factory or DetectionWorker
        self.status = {'schema_version': 2, 'state': 'starting', 'archive_actual': 'failed',
                       'archive_desired': 'record', 'person_state': 'unknown',
                       'person_reason': 'awaiting_observation', 'person_mode': 'experimental_any_person',
                       'monitoring_validated': False, 'semantic_quality_validated': False,
                       'event_detection': 'not_enabled', 'last_progress_at': None,
                       'last_observation_at': None, 'session_id': None,
                       'absence_enabled': settings.get('enable_absence', False),
                       'segment_seconds': settings.get('segment_seconds', 600)}
        self.source = self.sink = self.worker = None
        self.pending_observation = None
        self.policy = self._policy()
        self._last_transition = None

    def _policy(self):
        return PersonRecordingPolicy(enable_absence=self.settings.get('enable_absence', False),
                                     absence_seconds=self.settings.get('absence_seconds', 30),
                                     max_gap_s=self.settings.get('max_gap_s', 4),
                                     stale_seconds=self.settings.get('stale_seconds', 5))

    def _publish(self, state=None, code=None):
        if state is not None:
            self.status['state'] = state
        self.status.update(updated_at=datetime.now(timezone.utc).isoformat(), code=code)
        write_json(self.state_dir / 'status.json', self.status)
        fields = ('state', 'code', 'archive_actual', 'archive_desired', 'person_state',
                  'person_reason', 'session_id', 'source_epoch')
        transition = tuple(self.status.get(field) for field in fields)
        if transition != self._last_transition:
            event = {field: self.status.get(field) for field in fields}
            event['observed_at'] = self.status['updated_at']
            fd = os.open(self.state_dir / 'health.jsonl', os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, 'w') as stream:
                stream.write(json.dumps(event) + '\n')
            self._last_transition = transition

    def _stop_sink(self):
        sink = self.sink
        if sink is None:
            return
        try:
            sink.stop(finalize=True)
        except (RuntimeError, OSError, ValueError):
            # Retain ownership until abort has stopped both process and writer.
            try:
                sink.stop(finalize=False)
            except (RuntimeError, OSError, ValueError):
                pass
            process = getattr(sink, 'process', None)
            writer = getattr(sink, '_thread', None)
            if ((process is None or process.poll() is not None)
                    and (writer is None or not writer.is_alive())):
                self.sink = None
            raise
        else:
            self.sink = None

    def _stop_worker(self):
        worker, self.worker = self.worker, None
        self.pending_observation = None
        if worker is not None:
            worker.close()

    def _cleanup(self):
        try:
            self._stop_worker()
        finally:
            try:
                self._stop_sink()
            finally:
                source, self.source = self.source, None
                if source is not None:
                    source.stop()

    def _observe(self, latest, now):
        if (latest is not None and self.pending_observation is not None
                and latest.epoch != self.pending_observation['epoch']):
            self.policy.unknown('source_epoch_changed')
            self._stop_worker()
        if self.worker is not None:
            message = self.worker.poll()
            if message is not None:
                if message.get('error') or not isinstance(message.get('result'), dict):
                    self.policy.unknown('detector_failed_or_timed_out')
                    self._stop_worker()
                else:
                    observation = dict(message['result'], **self.pending_observation)
                    self.pending_observation = None
                    self.policy.observe(observation, now)
                    self.status['last_observation_at'] = datetime.now(timezone.utc).isoformat()
        if latest is None or self.pending_observation is not None:
            return
        key = (latest.epoch, latest.sequence)
        if key == getattr(self, 'last_submitted', None):
            return
        if now - latest.observed_monotonic_s > self.policy.stale_seconds:
            self.policy.unknown('source_chunk_stale')
            return
        if self.worker is None:
            detector_settings = dict(self.settings['detector'], source_root=str(latest.path.parent))
            self.worker = self.worker_factory(detector_settings,
                    timeout_s=self.settings.get('detector_timeout_s', 5), clock=self.clock)
        source = {'epoch': latest.epoch, 'sequence': latest.sequence,
                  'start_pts': latest.source_start_s, 'end_pts': latest.source_end_s}
        self.pending_observation = dict(source, observed_monotonic=latest.observed_monotonic_s)
        self.worker.submit(latest.path, source)
        self.last_submitted = key

    def _cycle(self, c, deadline):
        self.policy = self._policy()
        self.last_submitted = None
        self.pending_observation = None
        self.source = self.source_factory(c, self.settings['spool_parent'])
        self.source.start()
        self.status.update(last_progress_at=None, last_observation_at=None, session_id=None,
                           source_epoch=getattr(self.source, 'epoch', None), archive_actual='failed')
        self._publish('connecting', 'awaiting_source')
        source_started = self.clock()
        saw_source_chunk = False
        last_source, retry_at, published = None, 0.0, float('-inf')
        while not self.stop.is_set() and (deadline is None or self.clock() < deadline):
            chunks = self.source.poll()
            # poll publishes fresh monotonic timestamps; read now afterwards.
            now = self.clock()
            latest = chunks[-1] if chunks else None
            saw_source_chunk = saw_source_chunk or latest is not None
            if not self.source.healthy(now) and (saw_source_chunk or now - source_started > 10):
                raise RuntimeError('Source unavailable')
            if latest is not None and (latest.epoch, latest.sequence) != last_source:
                last_source = (latest.epoch, latest.sequence)
                self.status['last_progress_at'] = datetime.now(timezone.utc).isoformat()
                self.status['source_epoch'] = latest.epoch
            try:
                self._observe(latest, now)
            except (RuntimeError, OSError, ValueError, TypeError):
                self.policy.unknown('detector_unavailable')
                self._stop_worker()
            intent = self.policy.tick(now)
            self.status.update(archive_desired=intent['desired'], person_state=intent['person_state'],
                               person_reason=intent['reason'])
            code = None
            if intent['desired'] == 'pause':
                try:
                    self._stop_sink()
                    self.status['archive_actual'] = 'paused'
                except (RuntimeError, OSError, ValueError):
                    self.policy.unknown('archive_finalize_failed')
                    self.status['archive_actual'] = 'failed'
                    code = 'archive_finalize_failed'
            else:
                try:
                    self.storage_check(c)
                    if self.sink is None and latest is not None and now >= retry_at:
                        self.sink = self.sink_factory(c, self.source, segment_seconds=c.segment_seconds)
                        self.status['session_id'] = self.sink.start()
                    if self.sink is not None:
                        sink_state = self.sink.poll()
                        if not isinstance(sink_state, dict) or sink_state.get('state') != 'recording':
                            raise RuntimeError('Archive failed')
                        self.status['archive_actual'] = 'recording'
                    else:
                        self.status['archive_actual'] = 'failed'
                        code = 'waiting_for_source_or_archive'
                except (RuntimeError, OSError, ValueError):
                    try:
                        self._stop_sink()
                    except (RuntimeError, OSError, ValueError):
                        pass
                    self.policy.unknown('archive_or_storage_unavailable')
                    self.status['archive_actual'] = 'failed'
                    retry_at = now + 1
                    code = 'archive_or_storage_unavailable'
            current_intent = self.policy.tick(now)
            self.status.update(archive_desired=current_intent['desired'],
                               person_state=current_intent['person_state'],
                               person_reason=current_intent['reason'])
            actual = self.status['archive_actual']
            state = ('capturing_unverified' if actual == 'recording' else
                     'observing_no_person' if actual == 'paused' else 'observing_archive_unavailable')
            if now - published >= 1 or state != self.status['state'] or code != self.status.get('code'):
                self._publish(state, code)
                published = now
            self.stop.wait(0.2)

    def run(self, max_seconds=None):
        if max_seconds is not None and (type(max_seconds) is not int or max_seconds < 1):
            raise ValueError('Invalid runtime budget')
        deadline = self.clock() + max_seconds if max_seconds is not None else None
        with (self.state_dir / 'agent.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError('Capture owner already active') from exc
            try:
                c = replace(Config.load(self.settings['capture_config']),
                            segment_seconds=self.settings.get('segment_seconds', 600))
                if not c.storage_uuid:
                    raise ValueError('Bound storage UUID required')
                self._publish('starting')
                while not self.stop.is_set() and (deadline is None or self.clock() < deadline):
                    try:
                        self._cycle(c, deadline)
                    except (RuntimeError, OSError, ValueError):
                        self.policy.unknown('source_or_runtime_unavailable')
                        self._publish('degraded', 'source_or_runtime_unavailable')
                    finally:
                        try:
                            self._cleanup()
                        except (RuntimeError, OSError, ValueError):
                            self._publish('degraded', 'shutdown_unverified')
                    if not self.stop.is_set() and (deadline is None or self.clock() < deadline):
                        self.stop.wait(1)
            finally:
                shutdown_failed = self.status.get('code') == 'shutdown_unverified'
                self.status['archive_actual'] = 'failed' if shutdown_failed else 'stopped'
                self._publish('stopped_unverified' if shutdown_failed else 'stopped',
                              'shutdown_unverified' if shutdown_failed else 'runtime_exit')
                fcntl.flock(lock, fcntl.LOCK_UN)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--max-seconds', type=int)
    args = parser.parse_args()
    os.umask(0o077)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        PersonRecordingRuntime(load_settings(args.config), stop).run(args.max_seconds)
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as error:
        print(json.dumps({'state': 'failed', 'error_type': type(error).__name__}))
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
