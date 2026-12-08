from __future__ import annotations

import pytest
from littleos.errors import LittleOSError
from littleos.locks import FileLock, clear_lock, device_lock, list_locks


def test_lock_excludes_second_holder(tmp_path):
    path = tmp_path / "workspace.lock"
    first = FileLock(path, name="workspace", operation_id="op-1")
    first.acquire()
    second = FileLock(path, name="workspace", operation_id="op-2")
    with pytest.raises(LittleOSError) as exc:
        second.acquire()
    assert exc.value.details["operation_id"] == "op-1"
    first.release()
    second.acquire()
    second.release()


def test_device_lock_reports_busy_code(tmp_path):
    lock = device_lock(tmp_path, "SERIAL123", "op-1")
    lock.acquire()
    try:
        with pytest.raises(LittleOSError) as exc:
            device_lock(tmp_path, "SERIAL123", "op-2").acquire()
        assert exc.value.code == "DEVICE_BUSY"
    finally:
        lock.release()


def test_locks_list_and_clear(tmp_path):
    lock = FileLock(tmp_path / "state" / "locks" / "workspace.lock", name="workspace", operation_id="op")
    lock.acquire()
    holders = list_locks(tmp_path)
    assert holders and holders[0].operation_id == "op"
    lock.release()
    clear_lock(tmp_path, "workspace")
    assert list_locks(tmp_path) == []
