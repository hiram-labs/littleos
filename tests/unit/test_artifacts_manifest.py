from __future__ import annotations

import pytest
from littleos.artifacts.manifest import (
    collect_files,
    parse_checksums,
    verify_checksums,
    write_checksums,
)
from littleos.errors import LittleOSError


def test_checksums_roundtrip(tmp_path):
    (tmp_path / "images").mkdir()
    (tmp_path / "images" / "boot.img").write_bytes(b"boot")
    (tmp_path / "manifest.json").write_text("{}")
    files = collect_files(tmp_path)
    assert {entry["path"] for entry in files} == {"images/boot.img", "manifest.json"}
    checksums = write_checksums(tmp_path, files)
    parsed = parse_checksums(checksums)
    assert set(parsed) == {entry["path"] for entry in files}
    assert verify_checksums(tmp_path) == parsed


def test_checksum_tamper_detected(tmp_path):
    (tmp_path / "boot.img").write_bytes(b"boot")
    write_checksums(tmp_path, collect_files(tmp_path))
    (tmp_path / "boot.img").write_bytes(b"tampered")
    with pytest.raises(LittleOSError) as exc:
        verify_checksums(tmp_path)
    assert exc.value.code == "ARTIFACT_INTEGRITY_FAILED"


def test_missing_checksums(tmp_path):
    (tmp_path / "boot.img").write_bytes(b"boot")
    with pytest.raises(LittleOSError):
        verify_checksums(tmp_path)
