"""Advisory file locks for workspace, cloud and device resources."""
from __future__ import annotations

import errno
import fcntl
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import LittleOSError
from .logging import utc_now


@dataclass
class LockHolder:
    name: str
    operation_id: str | None
    pid: int | None
    acquired_at: str | None
    path: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "operation_id": self.operation_id,
            "pid": self.pid,
            "acquired_at": self.acquired_at,
            "path": self.path,
        }


def pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError as exc:
        return exc.errno == errno.EPERM
    return True


def read_holder(path: Path) -> LockHolder:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    return LockHolder(
        name=data.get("name", path.stem),
        operation_id=data.get("operation_id"),
        pid=data.get("pid"),
        acquired_at=data.get("acquired_at"),
        path=str(path),
    )


class FileLock:
    """Non-blocking exclusive flock with holder metadata."""

    def __init__(
        self,
        path: Path,
        *,
        name: str,
        operation_id: str | None = None,
        busy_code: str = "INTERNAL_ERROR",
    ) -> None:
        self.path = path
        self.name = name
        self.operation_id = operation_id
        self.busy_code = busy_code
        self._handle: Any = None
        self.holder: LockHolder | None = None

    def acquire(self) -> LockHolder:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+", encoding="utf-8")  # noqa: SIM115
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.seek(0)
            existing = read_holder(self.path)
            handle.close()
            holder_desc = (
                f"held by operation {existing.operation_id} (pid {existing.pid})"
                if existing.operation_id or existing.pid
                else "held by another process"
            )
            raise LittleOSError(
                self.busy_code,
                f"{self.name} lock is busy: {holder_desc}",
                next_action="wait for the holder to finish or investigate the recorded lock",
                details=existing.to_dict(),
            ) from None
        holder = LockHolder(
            name=self.name,
            operation_id=self.operation_id,
            pid=os.getpid(),
            acquired_at=utc_now(),
            path=str(self.path),
        )
        handle.seek(0)
        handle.truncate()
        json.dump(holder.to_dict(), handle)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
        self._handle = handle
        self.holder = holder
        return holder

    def release(self) -> None:
        if self._handle is None:
            return
        try:
            fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        finally:
            self._handle.close()
            self._handle = None

    def __enter__(self) -> LockHolder:
        return self.acquire()

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.release()


def workspace_lock_path(workspace: Path) -> Path:
    return workspace / "state" / "locks" / "workspace.lock"


def cloud_lock_path(workspace: Path) -> Path:
    return workspace / "state" / "locks" / "cloud.lock"


def device_lock_path(workspace: Path, serial: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in serial)
    return workspace / "state" / "locks" / f"device-{safe}.lock"


def workspace_lock(workspace: Path, operation_id: str | None = None) -> FileLock:
    return FileLock(workspace_lock_path(workspace), name="workspace", operation_id=operation_id)


def cloud_lock(workspace: Path, operation_id: str | None = None) -> FileLock:
    return FileLock(cloud_lock_path(workspace), name="cloud", operation_id=operation_id)


def device_lock(
    workspace: Path, serial: str, operation_id: str | None = None
) -> FileLock:
    return FileLock(
        device_lock_path(workspace, serial),
        name=f"device-{serial}",
        operation_id=operation_id,
        busy_code="DEVICE_BUSY",
    )


def list_locks(workspace: Path) -> list[LockHolder]:
    directory = workspace / "state" / "locks"
    if not directory.exists():
        return []
    holders = [read_holder(path) for path in sorted(directory.glob("*.lock"))]
    return holders


def clear_lock(workspace: Path, name: str) -> None:
    directory = workspace / "state" / "locks"
    path = directory / (name if name.endswith(".lock") else f"{name}.lock")
    if not path.exists():
        raise LittleOSError("OPERATION_NOT_FOUND", f"lock not found: {path.name}")
    handle = open(path, "a+", encoding="utf-8")  # noqa: SIM115
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise LittleOSError(
            "DEVICE_BUSY" if name.startswith("device") else "INTERNAL_ERROR",
            f"lock {path.name} is currently held and cannot be cleared",
        ) from None
    try:
        path.unlink()
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()
