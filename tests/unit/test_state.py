from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from littleos.errors import LittleOSError
from littleos.state import (
    BuildRecord,
    Operation,
    StateStore,
    atomic_write_json,
    classify_build,
    read_json,
)


def test_atomic_write_and_read(tmp_path):
    path = tmp_path / "state.json"
    atomic_write_json(path, {"schema_version": 1, "value": 3})
    assert read_json(path)["value"] == 3


def test_unsupported_state_version(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"schema_version": 99}))
    with pytest.raises(LittleOSError) as exc:
        read_json(path)
    assert exc.value.code == "STATE_VERSION_UNSUPPORTED"


def test_operation_transitions():
    op = Operation(id="20260101T000000Z-abcdef12", command="build", args=[], effective_config_hash="x")
    op.transition("validating")
    op.transition("running")
    op.transition("completed")
    assert op.finished_at is not None
    with pytest.raises(LittleOSError):
        op.transition("running")


def test_state_store_operations(tmp_path):
    store = StateStore(tmp_path / "workspace")
    store.init_state("littleos")
    op = store.create_operation("host prepare", ["host", "prepare"], effective_config_hash="abc")
    loaded = store.load_operation(op.id)
    assert loaded.command == "host prepare"
    assert store.list_operations()[0].id == op.id
    with pytest.raises(LittleOSError) as exc:
        store.load_operation("20260101T000000Z-deadbeef")
    assert exc.value.code == "OPERATION_NOT_FOUND"


def test_build_heartbeat_classification(tmp_path):
    record = BuildRecord(
        build_id="20260101T000000Z-abcdef12",
        project="littleos",
        mode="remote",
        status="running",
        started_at="2026-01-01T00:00:00Z",
        device_codename="testdevice",
        variant="userdebug",
        profile="development",
        source_lock_hash="a",
        effective_config_hash="b",
        device_profile_hash="c",
        log_path="log",
    )
    record.heartbeat_epoch = datetime.now(UTC).timestamp()
    assert classify_build(record, unit_active=True, stale_seconds=180) == "running"
    assert classify_build(record, unit_active=False, stale_seconds=180) == "interrupted"
    record.heartbeat_epoch = datetime.now(UTC).timestamp() - 1000
    assert classify_build(record, unit_active=True, stale_seconds=180) == "interrupted"
    record.status = "completed"
    assert classify_build(record, unit_active=False, stale_seconds=180) == "completed"
