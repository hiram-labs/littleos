from __future__ import annotations

import pytest
from littleos.artifacts.store import LocalStore
from littleos.errors import LittleOSError


def test_local_store_put_get_list(tmp_path):
    store = LocalStore(tmp_path / "store")
    source = tmp_path / "source.bin"
    source.write_bytes(b"payload")
    stored = store.put("projects/p/builds/d/1/images/boot.img", source)
    assert stored.size == 7
    assert store.exists("projects/p/builds/d/1/images/boot.img")
    destination = tmp_path / "out.bin"
    store.get("projects/p/builds/d/1/images/boot.img", destination)
    assert destination.read_bytes() == b"payload"
    assert store.list("projects/p")[0].key.endswith("boot.img")


def test_conditional_put(tmp_path):
    store = LocalStore(tmp_path / "store")
    source = tmp_path / "source.bin"
    source.write_bytes(b"payload")
    store.put("key", source, if_none_match=True)
    with pytest.raises(LittleOSError) as exc:
        store.put("key", source, if_none_match=True)
    assert exc.value.code == "ARTIFACT_EXISTS"


def test_store_rejects_traversal(tmp_path):
    store = LocalStore(tmp_path / "store")
    with pytest.raises(LittleOSError) as exc:
        store.put("../escape", tmp_path / "x")
    assert exc.value.code == "PATH_NOT_ALLOWED"
