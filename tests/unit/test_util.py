from __future__ import annotations

import pytest
from littleos.errors import LittleOSError
from littleos.util import (
    resolve_allowed_path,
    validate_package,
    validate_serial,
    version_at_least,
)


def test_path_traversal_rejected(tmp_path):
    allowed = tmp_path / "workspace"
    allowed.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("x")
    with pytest.raises(LittleOSError) as exc:
        resolve_allowed_path(outside, [allowed], root=tmp_path)
    assert exc.value.code == "PATH_NOT_ALLOWED"


def test_path_inside_allowed(tmp_path):
    allowed = tmp_path / "workspace"
    allowed.mkdir()
    apk = allowed / "app.apk"
    apk.write_text("x")
    assert resolve_allowed_path(apk, [allowed], root=tmp_path) == apk.resolve()


def test_serial_and_package_validation():
    assert validate_serial("ABC123") == "ABC123"
    with pytest.raises(LittleOSError):
        validate_serial("bad serial; rm -rf /")
    assert validate_package("org.littleos.app") == "org.littleos.app"
    with pytest.raises(LittleOSError):
        validate_package("org.littleos;reboot")


def test_version_compare():
    assert version_at_least("3.12.1", "3.12")
    assert version_at_least("1.10.5", "1.10")
    assert not version_at_least("3.11.9", "3.12")
    assert version_at_least("3.12", "3.12.0")
