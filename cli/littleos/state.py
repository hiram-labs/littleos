"""Atomic, versioned JSON state and operation records."""
from __future__ import annotations

import json
import os
import secrets
import tempfile
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .errors import LittleOSError
from .logging import utc_now

STATE_SCHEMA_VERSION = 1
OPERATION_STATUSES = {
    "pending",
    "validating",
    "running",
    "verifying",
    "completed",
    "failed",
    "cancelled",
    "interrupted",
}
TERMINAL_STATUSES = {"completed", "failed", "cancelled", "interrupted"}
BUILD_STATUSES = {
    "queued",
    "running",
    "verifying",
    "completed",
    "failed",
    "cancelled",
    "interrupted",
}
_OPERATION_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"validating", "running", "failed", "cancelled", "interrupted"},
    "validating": {"running", "failed", "cancelled", "interrupted"},
    "running": {"verifying", "completed", "failed", "cancelled", "interrupted"},
    "verifying": {"completed", "failed", "cancelled", "interrupted"},
    "completed": set(),
    "failed": set(),
    "cancelled": set(),
    "interrupted": set(),
}


def new_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{secrets.token_hex(4)}"


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        _fsync_dir(path.parent)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def read_json(path: Path, *, require_version: bool = True) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        raise LittleOSError("INTERNAL_ERROR", f"state file not found: {path}") from None
    except json.JSONDecodeError as exc:
        raise LittleOSError(
            "STATE_VERSION_UNSUPPORTED",
            f"state file is not valid JSON: {path}: {exc.msg}",
        ) from None
    if not isinstance(data, dict):
        raise LittleOSError("STATE_VERSION_UNSUPPORTED", f"state file is not an object: {path}")
    if require_version:
        version = data.get("schema_version")
        if version != STATE_SCHEMA_VERSION:
            raise LittleOSError(
                "STATE_VERSION_UNSUPPORTED",
                f"state file {path} has schema_version {version!r}; supported is {STATE_SCHEMA_VERSION}",
                next_action="use a LittleOS version that supports this state or migrate explicitly",
            )
    return data


@dataclass
class Operation:
    id: str
    command: str
    args: list[str]
    status: str = "pending"
    started_at: str = field(default_factory=utc_now)
    finished_at: str | None = None
    effective_config_hash: str = ""
    inputs: dict[str, Any] = field(default_factory=dict)
    outputs: list[str] = field(default_factory=list)
    exit_code: int | None = None
    log_path: str = ""
    error_code: str | None = None
    error_message: str | None = None
    resumable: bool = False
    steps: list[dict[str, Any]] = field(default_factory=list)
    schema_version: int = STATE_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Operation:
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})

    def transition(self, status: str) -> None:
        if status not in OPERATION_STATUSES:
            raise LittleOSError("INTERNAL_ERROR", f"invalid operation status {status!r}")
        allowed = _OPERATION_TRANSITIONS.get(self.status, set())
        if status != self.status and status not in allowed:
            raise LittleOSError(
                "INTERNAL_ERROR",
                f"invalid operation transition {self.status} -> {status}",
            )
        self.status = status
        if status in TERMINAL_STATUSES:
            self.finished_at = self.finished_at or utc_now()


@dataclass
class BuildRecord:
    build_id: str
    project: str
    mode: str
    status: str
    started_at: str
    device_codename: str
    variant: str
    profile: str
    source_lock_hash: str
    effective_config_hash: str
    device_profile_hash: str
    log_path: str
    phase: str | None = None
    finished_at: str | None = None
    heartbeat_at: str | None = None
    heartbeat_epoch: float | None = None
    product_target: str | None = None
    android_release: str | None = None
    exit_code: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    manifest_path: str | None = None
    checksums_path: str | None = None
    outputs: dict[str, Any] = field(default_factory=dict)
    remote: dict[str, Any] | None = None
    schema_version: int = STATE_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BuildRecord:
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})

    def heartbeat(self) -> None:
        now = datetime.now(UTC)
        self.heartbeat_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        self.heartbeat_epoch = now.timestamp()


def classify_build(
    record: BuildRecord,
    *,
    unit_active: bool,
    stale_seconds: int,
    now_epoch: float | None = None,
) -> str:
    """Return the effective status, downgrading lost builds to interrupted."""
    if record.status in TERMINAL_STATUSES:
        return record.status
    if not unit_active:
        return "interrupted"
    now = now_epoch if now_epoch is not None else datetime.now(UTC).timestamp()
    if record.heartbeat_epoch is not None and now - record.heartbeat_epoch > stale_seconds:
        return "interrupted"
    return record.status


class StateStore:
    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.state_dir = workspace / "state"
        self.operations_dir = self.state_dir / "operations"
        self.builds_dir = self.state_dir / "builds"
        self.locks_dir = self.state_dir / "locks"
        self.logs_dir = workspace / "logs"
        self.state_file = self.state_dir / "state.json"
        self.cloud_file = self.state_dir / "cloud.json"
        self.source_lock_file = self.state_dir / "source-lock.json"

    def ensure_dirs(self) -> None:
        for directory in (
            self.state_dir,
            self.operations_dir,
            self.builds_dir,
            self.locks_dir,
            self.logs_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

    def init_state(self, project: str) -> dict[str, Any]:
        self.ensure_dirs()
        if self.state_file.exists():
            return read_json(self.state_file)
        data = {
            "schema_version": STATE_SCHEMA_VERSION,
            "project": project,
            "created_at": utc_now(),
            "updated_at": utc_now(),
        }
        atomic_write_json(self.state_file, data)
        return data

    def load_state(self) -> dict[str, Any]:
        if not self.state_file.exists():
            raise LittleOSError(
                "CONFIG_INCOMPLETE",
                "workspace state is not initialised",
                next_action="run 'littleos init'",
            )
        return read_json(self.state_file)

    def update_state(self, **updates: Any) -> dict[str, Any]:
        data = self.load_state()
        data.update(updates)
        data["updated_at"] = utc_now()
        atomic_write_json(self.state_file, data)
        return data

    def operation_log_path(self, operation_id: str) -> Path:
        return self.logs_dir / "operations" / f"{operation_id}.log"

    def build_log_path(self, build_id: str) -> Path:
        return self.logs_dir / "builds" / f"{build_id}.log"

    def create_operation(
        self,
        command: str,
        args: Iterable[str],
        *,
        effective_config_hash: str,
        resumable: bool = False,
        inputs: dict[str, Any] | None = None,
    ) -> Operation:
        self.ensure_dirs()
        operation_id = new_id()
        op = Operation(
            id=operation_id,
            command=command,
            args=list(args),
            effective_config_hash=effective_config_hash,
            resumable=resumable,
            inputs=inputs or {},
            log_path=str(self.operation_log_path(operation_id)),
        )
        self.save_operation(op)
        return op

    def operation_path(self, operation_id: str) -> Path:
        return self.operations_dir / f"{operation_id}.json"

    def save_operation(self, operation: Operation) -> None:
        atomic_write_json(self.operation_path(operation.id), operation.to_dict())

    def load_operation(self, operation_id: str) -> Operation:
        path = self.operation_path(operation_id)
        if not path.exists():
            raise LittleOSError(
                "OPERATION_NOT_FOUND", f"operation not found: {operation_id}"
            )
        return Operation.from_dict(read_json(path))

    def list_operations(self) -> list[Operation]:
        if not self.operations_dir.exists():
            return []
        operations = []
        for path in sorted(self.operations_dir.glob("*.json"), reverse=True):
            try:
                operations.append(Operation.from_dict(read_json(path)))
            except LittleOSError:
                continue
        return operations

    def build_path(self, build_id: str) -> Path:
        return self.builds_dir / f"{build_id}.json"

    def save_build(self, record: BuildRecord) -> None:
        atomic_write_json(self.build_path(record.build_id), record.to_dict())

    def load_build(self, build_id: str) -> BuildRecord:
        path = self.build_path(build_id)
        if not path.exists():
            raise LittleOSError("BUILD_LOST", f"build record not found: {build_id}")
        return BuildRecord.from_dict(read_json(path))

    def list_builds(self) -> list[BuildRecord]:
        if not self.builds_dir.exists():
            return []
        records = []
        for path in self.builds_dir.glob("*.json"):
            try:
                records.append(BuildRecord.from_dict(read_json(path)))
            except LittleOSError:
                continue
        return sorted(records, key=lambda r: r.started_at, reverse=True)

    def latest_build(self) -> BuildRecord | None:
        builds = self.list_builds()
        return builds[0] if builds else None

    def load_cloud_state(self) -> dict[str, Any] | None:
        if not self.cloud_file.exists():
            return None
        return read_json(self.cloud_file)

    def save_cloud_state(self, data: dict[str, Any]) -> None:
        data = dict(data)
        data.setdefault("schema_version", STATE_SCHEMA_VERSION)
        data["updated_at"] = utc_now()
        atomic_write_json(self.cloud_file, data)

    def load_source_lock(self) -> dict[str, Any] | None:
        if not self.source_lock_file.exists():
            return None
        return read_json(self.source_lock_file)

    def save_source_lock(self, data: dict[str, Any]) -> None:
        data = dict(data)
        data.setdefault("schema_version", STATE_SCHEMA_VERSION)
        atomic_write_json(self.source_lock_file, data)
