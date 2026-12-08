from __future__ import annotations

import pytest
from littleos.confirm import require_confirmation
from littleos.errors import LittleOSError

from tests.conftest import make_ctx, write_project


class TtyStdin:
    def __init__(self, value: str) -> None:
        self.value = value

    def isatty(self) -> bool:
        return True

    def __call__(self) -> str:
        return self.value


def test_non_tty_without_confirm_fails(repo, monkeypatch):
    ctx = make_ctx(repo)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(LittleOSError) as exc:
        require_confirmation(ctx, phrase="do it")
    assert exc.value.code == "CONFIRMATION_REQUIRED"


def test_non_tty_with_exact_confirm(repo, monkeypatch):
    ctx = make_ctx(repo)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    require_confirmation(ctx, phrase="do it", confirm="do it")
    with pytest.raises(LittleOSError) as exc:
        require_confirmation(ctx, phrase="do it", confirm="nope")
    assert exc.value.code == "CONFIRMATION_DECLINED"


def test_interactive_only_requires_tty(repo, monkeypatch):
    ctx = make_ctx(repo)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(LittleOSError) as exc:
        require_confirmation(ctx, phrase="flash", interactive_only=True)
    assert exc.value.code == "CONFIRMATION_REQUIRED"


def test_interactive_typed_value(repo, monkeypatch):
    ctx = make_ctx(repo)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "flash now")
    require_confirmation(ctx, phrase="flash now", interactive_only=True)


def test_confirmation_disabled_rejected_for_destructive(repo):
    write_project(repo, {"deployment": {"require_confirmation": False}})
    ctx = make_ctx(repo)
    with pytest.raises(LittleOSError) as exc:
        require_confirmation(ctx, phrase="destroy")
    assert exc.value.code == "CONFIG_INVALID"
