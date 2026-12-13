"""Single live input with volatile HLS buffering and an independent archive sink.

Only this source opens capture devices. Pausing the archive never stops it.
HLS program dates are host estimates, not calibrated camera timestamps. This
module provides transport, not person detection, absence proof, or alarms.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from fractions import Fraction
import json
import os
from pathlib import Path
import queue
import re
import selectors
import stat
import subprocess
import threading
import time
import uuid

from .adapters import ADAPTERS
from .storage import check_storage, write_json


MAX_RAM_BYTES = 128 * 1024 * 1024
MAX_CHUNK_BYTES = 8 * 1024 * 1024
MAX_PLAYLIST_BYTES = 64 * 1024


class LiveArchiveError(RuntimeError):
    pass


def _fingerprint(path):
    value = path.stat()
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)


def _tmpfs(path):
    """Resolve the actual longest mountpoint, including nested mounts."""
    selected = None
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        left, right = line.split(' - ', 1)
        fields = left.split()
        mount = Path(re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), fields[4]))
        if path == mount or mount in path.parents:
            if selected is None or len(mount.parts) > selected[0]:
                selected = (len(mount.parts), right.split()[0])
    return selected is not None and selected[1] == 'tmpfs'


@dataclass(frozen=True)
class Chunk:
    epoch: str
    sequence: int
    path: Path
    source_start_s: float
    source_end_s: float
    duration_s: float
    started_at: datetime
    observed_monotonic_s: float
    fingerprint: tuple


def parse_playlist(data):
    """Parse only our bounded, local, completed HLS MPEG-TS playlist."""
    if not isinstance(data, bytes) or len(data) > MAX_PLAYLIST_BYTES:
        raise LiveArchiveError('playlist_budget')
    try:
        lines = data.decode('utf-8', errors='strict').splitlines()
    except UnicodeDecodeError as exc:
        raise LiveArchiveError('playlist_encoding') from exc
    if not lines or lines[0] != '#EXTM3U':
        raise LiveArchiveError('playlist_header')
    sequence, duration, started = None, None, None
    rows = []
    for line in lines[1:]:
        if line.startswith('#EXT-X-MEDIA-SEQUENCE:'):
            value = line.partition(':')[2]
            if sequence is not None or not re.fullmatch(r'[0-9]{1,12}', value):
                raise LiveArchiveError('playlist_sequence')
            sequence = int(value)
        elif line.startswith('#EXTINF:'):
            value = line.partition(':')[2].split(',', 1)[0]
            if duration is not None or not re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]{1,9})?', value):
                raise LiveArchiveError('playlist_duration')
            duration = Fraction(value)
            if not 0 < duration <= 10:
                raise LiveArchiveError('playlist_duration')
        elif line.startswith('#EXT-X-PROGRAM-DATE-TIME:'):
            if started is not None:
                raise LiveArchiveError('playlist_duplicate_date')
            try:
                value = line.partition(':')[2]
                if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}'
                                    r'(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):?[0-5][0-9])', value):
                    raise ValueError('Invalid program date syntax')
                # FFmpeg 4.4 emits +0800, which Python 3.10 fromisoformat rejects.
                value = re.sub(r'([+-][0-9]{2})([0-9]{2})$', r'\1:\2', value).replace('Z', '+00:00')
                started = datetime.fromisoformat(value)
                if started.tzinfo is None:
                    raise ValueError('Missing timezone')
                started = started.astimezone(timezone.utc)
            except (ValueError, OverflowError) as exc:
                raise LiveArchiveError('playlist_date') from exc
        elif line.startswith(('#EXT-X-DISCONTINUITY', '#EXT-X-KEY', '#EXT-X-BYTERANGE', '#EXT-X-MAP')):
            raise LiveArchiveError('playlist_unsupported_timeline')
        elif line.startswith('#') or not line:
            continue
        else:
            match = re.fullmatch(r'chunk-([0-9]{10})\.ts', line)
            if not match or sequence is None or duration is None or started is None:
                raise LiveArchiveError('playlist_incomplete_chunk')
            number = sequence + len(rows)
            if int(match[1]) != number:
                raise LiveArchiveError('playlist_sequence_gap')
            if rows:
                expected = rows[-1]['started_at'] + timedelta(seconds=float(rows[-1]['duration']))
                # FFmpeg prints PDT with millisecond precision.
                if abs((started - expected).total_seconds()) > .002:
                    raise LiveArchiveError('playlist_clock_gap')
            rows.append({'sequence': number, 'name': line, 'duration': duration, 'started_at': started})
            if len(rows) > 20:
                raise LiveArchiveError('playlist_chunk_budget')
            duration, started = None, None
    if sequence is None or duration is not None or started is not None:
        raise LiveArchiveError('playlist_incomplete')
    return rows


def read_chunk(chunk):
    """Read one immutable completed RAM chunk without following links."""
    try:
        fd = os.open(chunk.path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as stream:
            before = os.fstat(stream.fileno())
            fp = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
            if not stat.S_ISREG(before.st_mode) or fp != chunk.fingerprint or not 0 < before.st_size <= MAX_CHUNK_BYTES:
                raise LiveArchiveError('chunk_changed_or_oversize')
            data = stream.read(MAX_CHUNK_BYTES + 1)
            if len(data) != before.st_size or _fingerprint(chunk.path) != fp:
                raise LiveArchiveError('chunk_changed')
            return data
    except OSError as exc:
        raise LiveArchiveError('chunk_unavailable') from exc


def source_command(config, spool):
    adapter = ADAPTERS[config.source]()
    command = ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'warning', '-n']
    command += adapter.args(config) + adapter.maps()
    if config.source == 'usb' and config.audio_device:
        command += ['-map', '1:a:0']
    command += ['-vf', f'fps={config.fps}', '-c:v', 'libx264', '-preset', 'ultrafast',
                '-crf', '28', '-threads', '2', '-pix_fmt', 'yuv420p', '-r', str(config.fps),
                '-g', str(config.fps * 2), '-keyint_min', str(config.fps * 2),
                '-sc_threshold', '0', '-force_key_frames', 'expr:gte(t,n_forced*2)',
                '-c:a', 'aac', '-b:a', '64k', '-f', 'hls', '-hls_time', '2',
                '-hls_list_size', '16', '-hls_delete_threshold', '2',
                '-hls_flags', 'delete_segments+temp_file+program_date_time+independent_segments',
                '-hls_segment_type', 'mpegts', '-start_number', '0',
                '-hls_segment_filename', str(spool / 'chunk-%010d.ts'), str(spool / 'live.m3u8')]
    return command


class LiveSource:
    def __init__(self, config, ram_parent, *, max_bytes=MAX_RAM_BYTES):
        if type(max_bytes) is not int or not 2 * MAX_CHUNK_BYTES <= max_bytes <= MAX_RAM_BYTES:
            raise ValueError('Invalid volatile buffer budget')
        self.config, self.ram_parent, self.max_bytes = config, Path(ram_parent), max_bytes
        self.epoch = uuid.uuid4().hex
        self.spool = None
        self.process = None
        self._known = {}
        self._last_sequence = -1
        self._last_new_at = None
        self._origin = None
        self._chunks = []

    def start(self):
        if self.process is not None:
            raise LiveArchiveError('source_already_started')
        if self.ram_parent.is_symlink():
            raise LiveArchiveError('ram_parent_symlink')
        parent = self.ram_parent.resolve(strict=True)
        if not parent.is_dir() or not _tmpfs(parent):
            raise LiveArchiveError('volatile_tmpfs_required')
        self.spool = parent / ('babycare-live-' + self.epoch)
        self.spool.mkdir(mode=0o700, exist_ok=False)
        if not _tmpfs(self.spool) or self.spool.stat().st_dev != parent.stat().st_dev:
            raise LiveArchiveError('volatile_mount_changed')
        try:
            self.process = subprocess.Popen(source_command(self.config, self.spool),
                                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL)
        except (OSError, ValueError) as exc:
            self.stop()
            raise LiveArchiveError('source_start_failed') from exc
        return self.epoch

    def poll(self):
        if self.process is None or self.process.poll() is not None:
            raise LiveArchiveError('source_not_running')
        files = list(self.spool.iterdir())
        size, invalid = 0, False
        for path in files:
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue  # HLS atomically rotates/deletes only its RAM files.
            invalid |= not stat.S_ISREG(info.st_mode)
            size += info.st_size
        if len(files) > 48 or invalid or size > self.max_bytes - MAX_CHUNK_BYTES:
            self.stop()
            raise LiveArchiveError('volatile_buffer_budget')
        playlist = self.spool / 'live.m3u8'
        if not playlist.exists():
            return []
        try:
            with playlist.open('rb') as stream:
                data = stream.read(MAX_PLAYLIST_BYTES + 1)
            rows = parse_playlist(data)
            if rows and self._last_sequence >= 0 and rows[0]['sequence'] > self._last_sequence + 1:
                raise LiveArchiveError('source_poll_gap')
            now = time.monotonic()
            chunks = []
            for row in rows:
                seq = row['sequence']
                path = self.spool / row['name']
                fp = _fingerprint(path)
                if path.is_symlink() or not path.is_file() or not 0 < fp[2] <= MAX_CHUNK_BYTES:
                    raise LiveArchiveError('invalid_chunk_file')
                if self._origin is None:
                    self._origin = row['started_at']
                start = (row['started_at'] - self._origin).total_seconds()
                duration = float(row['duration'])
                old = self._known.get(seq)
                if old:
                    if old.fingerprint != fp or old.started_at != row['started_at'] or old.duration_s != duration:
                        raise LiveArchiveError('completed_chunk_changed')
                    chunk = old
                else:
                    if seq <= self._last_sequence:
                        raise LiveArchiveError('source_sequence_rewind')
                    if self._last_sequence >= 0 and seq != self._last_sequence + 1:
                        raise LiveArchiveError('source_sequence_gap')
                    previous = self._known.get(self._last_sequence)
                    if previous and abs(start - previous.source_end_s) > .002:
                        raise LiveArchiveError('source_timeline_gap')
                    chunk = Chunk(self.epoch, seq, path, start, start + duration, duration,
                                  row['started_at'], now, fp)
                    self._last_sequence, self._last_new_at = seq, now
                    self._known[seq] = chunk
                chunks.append(chunk)
            self._known = {chunk.sequence: chunk for chunk in chunks}
            self._chunks = chunks
            return list(chunks)
        except OSError as exc:
            raise LiveArchiveError('playlist_or_chunk_unavailable') from exc

    def latest_chunk(self):
        chunks = self.poll()
        return chunks[-1] if chunks else None

    def healthy(self, now=None):
        now = time.monotonic() if now is None else now
        return (self.process is not None and self.process.poll() is None
                and self._last_new_at is not None and 0 <= now - self._last_new_at <= 8)

    def stop(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        # Only this epoch's new RAM files are eligible; archives are never touched.
        if self.spool is not None and self.spool.is_dir() and _tmpfs(self.spool):
            for path in self.spool.iterdir():
                if (re.fullmatch(r'chunk-[0-9]{10}\.ts(?:\.tmp)?', path.name)
                        or path.name in ('live.m3u8', 'live.m3u8.tmp')) and not path.is_dir():
                    path.unlink(missing_ok=True)
            try:
                self.spool.rmdir()
            except OSError:
                pass


class ArchiveSink:
    def __init__(self, config, source, *, segment_seconds=600, write_timeout_s=5,
                 finalize_timeout_s=5):
        if type(segment_seconds) is not int or not 1 <= segment_seconds <= 3600:
            raise ValueError('Invalid archive segment duration')
        if not 0 < write_timeout_s <= 10 or not 0 < finalize_timeout_s <= 5:
            raise ValueError('Invalid archive timeout')
        self.config, self.source = config, source
        self.segment_seconds = segment_seconds
        self.write_timeout_s, self.finalize_timeout_s = write_timeout_s, finalize_timeout_s
        self.session_id = None
        self.process = None
        self._queue = queue.Queue(maxsize=32)
        self._closing = threading.Event()
        self._abort = threading.Event()
        self._error = None
        self._thread = None
        self._last_sequence = -1
        self._last_progress = None
        self._state = 'stopped'

    def start(self):
        if self.process is not None:
            raise LiveArchiveError('sink_already_used')
        chunks = self.source.poll()
        if not chunks:
            raise LiveArchiveError('awaiting_completed_chunk')
        chosen, seconds = [], 0
        for chunk in reversed(chunks):
            chosen.append(chunk)
            seconds += chunk.duration_s
            if seconds >= 10:
                break
        chosen.reverse()
        if not self.config.storage_uuid:
            raise LiveArchiveError('bound_uuid_required')
        check_storage(self.config)
        self._epoch = self.source.epoch
        self.session_id = chosen[0].started_at.strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:10]
        self.root = Path(self.config.storage_root) / 'continuous' / self.config.device_id / self.session_id
        if not self.root.resolve().is_relative_to(Path(self.config.storage_root).resolve()):
            raise LiveArchiveError('archive_path_escaped')
        ancestor = self.root.parent
        while not ancestor.exists():
            ancestor = ancestor.parent
        if ancestor.stat().st_dev != Path(self.config.required_mount).stat().st_dev:
            raise LiveArchiveError('archive_mount_changed')
        self.root.mkdir(parents=True, mode=0o700, exist_ok=False)
        if self.root.stat().st_dev != Path(self.config.required_mount).stat().st_dev:
            raise LiveArchiveError('archive_mount_changed')
        check_storage(self.config)
        self._session = {'schema_version': 1, 'session_id': self.session_id,
                         'device_id': self.config.device_id, 'started_at': chosen[0].started_at.isoformat(),
                         'status': 'recording', 'verification': 'pending', 'timestamp_basis': 'host_hls_estimate_not_sensor_time',
                         'source_epoch': self._epoch, 'prebuffer_seconds': seconds,
                         'prebuffer_target_seconds': 10, 'auto_delete_enabled': False,
                         'retention_months': 2, 'motion_archive': 'pending', 'code': None}
        write_json(self.root / 'session.json', self._session)
        audio_map = '0:a:0' if self.config.source == 'synthetic' or self.config.source == 'usb' and self.config.audio_device else '0:a:0?'
        command = ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'warning', '-n',
                   '-f', 'mpegts', '-i', 'pipe:0', '-map', '0:v:0', '-map', audio_map, '-c', 'copy',
                   '-f', 'segment', '-reference_stream', 'v:0', '-segment_time', str(self.segment_seconds),
                   '-segment_time_delta', str(.5 / self.config.fps), '-reset_timestamps', '1',
                   '-segment_format', 'mp4', '-segment_format_options', 'movflags=+faststart',
                   '-segment_list', str(self.root / 'segments.csv'), '-segment_list_type', 'csv',
                   str(self.root / '%06d.mp4')]
        try:
            self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL, bufsize=0)
        except OSError as exc:
            self._session.update(status='failed_unverified', code='archive_start_failed')
            write_json(self.root / 'session.json', self._session)
            raise LiveArchiveError('archive_start_failed') from exc
        os.set_blocking(self.process.stdin.fileno(), False)
        self._state = 'recording'
        for chunk in chosen:
            self._enqueue(chunk)
        self._thread = threading.Thread(target=self._write, daemon=True)
        self._thread.start()
        return self.session_id

    def _enqueue(self, chunk):
        if chunk.epoch != self._epoch or (self._last_sequence >= 0 and chunk.sequence != self._last_sequence + 1):
            raise LiveArchiveError('archive_chunk_gap')
        try:
            self._queue.put_nowait(chunk)
        except queue.Full as exc:
            raise LiveArchiveError('archive_backpressure') from exc
        self._last_sequence = chunk.sequence

    def _write(self):
        try:
            while not self._abort.is_set():
                try:
                    chunk = self._queue.get(timeout=.1)
                except queue.Empty:
                    if self._closing.is_set():
                        break
                    continue
                check_storage(self.config)
                data = read_chunk(chunk)
                deadline = time.monotonic() + self.write_timeout_s
                offset = 0
                with selectors.DefaultSelector() as selector:
                    selector.register(self.process.stdin, selectors.EVENT_WRITE)
                    while offset < len(data):
                        if self._abort.is_set() or time.monotonic() > deadline:
                            raise LiveArchiveError('archive_write_timeout')
                        if self.process.poll() is not None:
                            raise LiveArchiveError('archive_exited')
                        if not selector.select(.1):
                            continue
                        try:
                            offset += os.write(self.process.stdin.fileno(), data[offset:offset + 65536])
                        except BlockingIOError:
                            continue
                self._last_progress = datetime.now(timezone.utc).isoformat()
        except (OSError, RuntimeError, ValueError) as exc:
            self._error = str(exc) if isinstance(exc, LiveArchiveError) else 'archive_io_failed'
        finally:
            try:
                self.process.stdin.close()
            except OSError:
                pass

    def poll(self):
        if self.process is None or self._state == 'stopped':
            return {'state': 'stopped', 'session_id': self.session_id, 'last_progress_at': self._last_progress}
        if self._error or self.process.poll() is not None:
            self._state = 'failed'
            raise LiveArchiveError(self._error or 'archive_exited')
        if not self._closing.is_set():
            for chunk in self.source.poll():
                if chunk.sequence > self._last_sequence:
                    self._enqueue(chunk)
        return {'state': self._state, 'session_id': self.session_id,
                'last_progress_at': self._last_progress, 'media_verified': False}

    def stop(self, finalize=True):
        deadline = time.monotonic() + self.finalize_timeout_s
        grace_deadline = deadline - min(.5, self.finalize_timeout_s / 4)
        self._closing.set()
        if not finalize:
            self._abort.set()
        if self._thread is not None:
            self._thread.join(timeout=max(0, grace_deadline - time.monotonic()) if finalize else .1)
        failed = bool(self._error or not finalize or self._thread is not None and self._thread.is_alive())
        if self.process is not None:
            if failed and self.process.poll() is None:
                self._abort.set()
                self.process.kill()
            try:
                self.process.wait(timeout=max(.001, grace_deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                failed = True
                self._abort.set()
                self.process.kill()
                try:
                    self.process.wait(timeout=max(.001, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    self._error = 'archive_process_stuck'
            if self.process.returncode:
                failed = True
            if self._thread is not None:
                self._thread.join(timeout=max(0, deadline - time.monotonic()))
            csv = self.root / 'segments.csv'
            if not csv.is_file() or csv.stat().st_size == 0 or not any(self.root.glob('*.mp4')):
                failed = True
            check_storage(self.config)
            self._session.update(status='failed_unverified' if failed else 'stopped_unverified',
                                 ended_at=datetime.now(timezone.utc).isoformat(),
                                 code=self._error or ('archive_finalize_failed' if failed else 'archive_paused'))
            write_json(self.root / 'session.json', self._session)
        self._state = 'failed' if failed else 'stopped'
        if failed:
            raise LiveArchiveError(self._error or 'archive_finalize_failed')
        return {'state': self._state, 'session_id': self.session_id, 'media_verified': False}
