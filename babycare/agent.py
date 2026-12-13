"""Device capture supervisor. Capture progress is not semantic monitoring success."""
import argparse
import fcntl
import json
import os
import queue
import signal
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .adapters import record_command
from .config import Config
from .recorder import _drain
from .storage import check_storage, write_json


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def load_settings(path):
    data = json.loads(Path(path).read_text())
    if set(data) - {"capture_config", "state_dir", "retry_seconds", "modules"}:
        raise ValueError("Unknown agent setting")
    for key in ("capture_config", "state_dir"):
        if not Path(data[key]).is_absolute():
            raise ValueError("Agent paths must be absolute")
    retry = data.get("retry_seconds", 5)
    if type(retry) is not int or not 1 <= retry <= 300:
        raise ValueError("Invalid retry interval")
    modules = data.get("modules", ["capture"])
    if not isinstance(modules, list) or len(set(modules)) != len(modules) or set(modules) - {"capture"}:
        raise ValueError("Only the implemented capture module can be enabled")
    return data


class Agent:
    def __init__(self, settings, stop=None):
        self.settings = settings
        self.stop = stop or threading.Event()
        self.state_dir = Path(settings["state_dir"])
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.status = {"schema_version": 1, "state": "starting", "code": None,
                       "session_id": None, "monitoring_validated": False,
                       "event_detection": "not_enabled", "last_progress_at": None}
        self.lock = None

    def update(self, state, code=None, **extra):
        changed = (state, code) != (self.status["state"], self.status["code"])
        self.status.update(state=state, code=code, updated_at=utcnow(), **extra)
        write_json(self.state_dir / "status.json", self.status)
        if changed:
            log = self.state_dir / "health.jsonl"
            if log.exists() and log.stat().st_size > 1024 * 1024:
                os.replace(log, self.state_dir / "health.previous.jsonl")
            fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(json.dumps(self.status) + "\n")

    def recover_sessions(self, c):
        """An open session after process loss is unverified, never silently complete."""
        check_storage(c)
        root = Path(c.storage_root) / "continuous" / c.device_id
        for path in root.glob("*/session.json"):
            value = json.loads(path.read_text())
            if value.get("status") == "recording":
                value.update(status="interrupted_unverified", end_time_known=False,
                             recovered_at=utcnow(), code="previous_process_lost")
                check_storage(c)
                write_json(path, value)

    def capture(self, c, deadline):
        check_storage(c)
        self.recover_sessions(c)
        session_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:10]
        root = Path(c.storage_root) / "continuous" / c.device_id / session_id
        command = record_command(c, root, None)
        check_storage(c)
        root.mkdir(parents=True, mode=0o700)
        session = {"schema_version": 1, "session_id": session_id, "device_id": c.device_id,
                   "started_at": utcnow(), "status": "recording", "verification": "pending",
                   "timestamp_basis": "host_session_not_sensor_time", "auto_delete_enabled": False,
                   "retention_months": 2, "motion_archive": "pending", "code": None}
        write_json(root / "session.json", session)
        self.update("connecting", session_id=session_id, last_progress_at=None)
        p = None
        code = "capture_start_failed"
        reader = None
        try:
            p = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 text=True, start_new_session=True)
            progress = queue.Queue()
            reader = threading.Thread(target=_drain, args=(p.stdout, progress), daemon=True)
            reader.start()
            last, pts = time.monotonic(), -1
            while not self.stop.is_set() and (deadline is None or time.monotonic() < deadline):
                check_storage(c)
                now = time.monotonic()
                changed = False
                while not progress.empty():
                    value = progress.get_nowait()
                    if value > pts:
                        pts, last, changed = value, now, True
                if changed:
                    self.status["last_progress_at"] = utcnow()
                if p.poll() is not None:
                    code = "capture_exited"
                    break
                if now - last > c.stall_seconds:
                    code = "capture_stalled"
                    break
                self.update("capturing_unverified" if pts > 0 else "connecting")
                self.stop.wait(0.5)
            else:
                code = "stopped"
        except (RuntimeError, OSError, ValueError):
            code = "capture_or_storage_failed"
        finally:
            if p is not None and p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGINT)
                except ProcessLookupError:
                    pass
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait(timeout=3)
            if reader is not None:
                reader.join(timeout=2)
            # Never write session state into an unmounted data-disk directory.
            try:
                check_storage(c)
                session.update(status="stopped_unverified" if code == "stopped" else "failed_unverified",
                               ended_at=utcnow(), code=code)
                write_json(root / "session.json", session)
            except (RuntimeError, OSError):
                pass  # The next successful mount recovery will mark interruption.
            self.update("stopped" if code == "stopped" else "degraded", code=code)
        return code

    def run(self, max_seconds=None):
        if max_seconds is not None and (type(max_seconds) is not int or max_seconds < 1):
            raise ValueError("Invalid bounded validation duration")
        deadline = time.monotonic() + max_seconds if max_seconds is not None else None
        self.lock = (self.state_dir / "agent.lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            raise RuntimeError("Agent already active")
        try:
            self.update("starting")
            while not self.stop.is_set() and (deadline is None or time.monotonic() < deadline):
                try:
                    c = Config.load(self.settings["capture_config"])
                    if "capture" not in self.settings.get("modules", ["capture"]):
                        self.update("disabled", code="capture_disabled")
                    elif not c.storage_uuid:
                        self.update("waiting_disk", code="disk_uuid_not_bound")
                    else:
                        check_storage(c)
                        code = self.capture(c, deadline)
                        if code == "stopped":
                            break
                except (RuntimeError, OSError, ValueError, TypeError):
                    self.update("waiting_configuration_or_storage", code="preflight_failed")
                wait = self.settings.get("retry_seconds", 5)
                if deadline is not None:
                    wait = min(wait, max(0, deadline-time.monotonic()))
                self.stop.wait(wait)
        finally:
            self.update("stopped", code="agent_exit")
            fcntl.flock(self.lock, fcntl.LOCK_UN)
            self.lock.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--max-seconds", type=int)
    args = parser.parse_args()
    os.umask(0o077)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        Agent(load_settings(args.config), stop).run(args.max_seconds)
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as error:
        print(json.dumps({"state": "failed", "error_type": type(error).__name__}))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
