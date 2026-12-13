import calendar
import json
import os
import shutil
from datetime import datetime
from pathlib import Path


class StorageUnavailable(RuntimeError):
    pass


def check_storage(c):
    mount = Path(c.required_mount).resolve()
    root = Path(c.storage_root).resolve()
    if not os.path.ismount(mount):
        raise StorageUnavailable("Required data disk is not mounted; no system-disk fallback")
    if c.storage_uuid:
        device = Path("/dev/disk/by-uuid") / c.storage_uuid
        if not device.exists() or device.stat().st_rdev != mount.stat().st_dev:
            raise StorageUnavailable("Mounted disk does not match configured UUID")
    if root == mount or mount not in root.parents:
        raise StorageUnavailable("Storage must be a directory below the required mount")
    probe = root
    while not probe.exists():
        probe = probe.parent
    if probe.stat().st_dev != mount.stat().st_dev:
        raise StorageUnavailable("Storage points to a different filesystem")
    free = shutil.disk_usage(probe).free
    if free < c.min_free_gib * 1024**3:
        raise StorageUnavailable("Data disk below reserve; expand storage before further recording")
    return free


def expires_at(recorded_at: datetime, months: int = 2):
    """Calendar-month expiry; preserves timezone and clamps invalid month-end dates."""
    if recorded_at.tzinfo is None or recorded_at.utcoffset() is None:
        raise ValueError("Timezone-aware time required")
    if months < 1:
        raise ValueError("Positive retention months required")
    index = recorded_at.year * 12 + recorded_at.month - 1 + months
    year, month0 = divmod(index, 12)
    month = month0 + 1
    return recorded_at.replace(year=year, month=month,
                               day=min(recorded_at.day, calendar.monthrange(year, month)[1]))


def write_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temporary, path)
