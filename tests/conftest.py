from __future__ import annotations

import json
import shutil
from argparse import Namespace
from pathlib import Path
from typing import Any

import pytest
from littleos.config import load_config
from littleos.context import build_context
from littleos.executor import CommandResult, Executor

SRC = Path(__file__).resolve().parents[1]


def _ignore(directory: str, names: list[str]) -> set[str]:
    path = Path(directory)
    ignored: set[str] = set()
    if path.name == "config":
        ignored.add("project.json")
    if path.name == "devices":
        ignored |= {name for name in names if not name.endswith(".example.json")}
    return ignored


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    for name in ("contracts", "scripts"):
        shutil.copytree(SRC / name, root / name)
    shutil.copytree(SRC / "config", root / "config", ignore=_ignore)
    (root / "requirements").mkdir()
    return root


def write_project(root: Path, data: dict[str, Any]) -> Path:
    path = root / "config" / "project.json"
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def make_config(root: Path, **kwargs: Any):
    kwargs.setdefault("env", {})
    return load_config(root=root, **kwargs)


def make_ctx(root: Path, **kwargs: Any):
    config = kwargs.pop("config", None) or make_config(root, **kwargs)
    args = Namespace(_config=config, _root=root, json=False, verbose=False, log_json=False)
    ctx = build_context(args)
    ctx.state.init_state(str(config.get("project.name")))
    return ctx


COMPLETE_DEVICE = {
    "schema_version": 1,
    "name": "Test Tablet",
    "codename": "testdevice",
    "build": {"lunch_target": "aosp_testdevice-userdebug", "product": "testdevice"},
    "sources": {
        "device_tree": {"url": "https://example.invalid/device", "revision": "abc123", "path": "device/test"},
        "kernel": {"url": "https://example.invalid/kernel", "revision": "def456", "path": "kernel/test"},
    },
    "vendor": {"packages": []},
    "firmware": {"required_version": "1.0", "verification": "radio version check"},
    "partitions": {
        "layout": "a/b",
        "slots": ["a", "b"],
        "dynamic_partitions": ["system", "vendor"],
        "mappings": {"boot": "boot_a"},
    },
    "images": [
        {"name": "boot.img", "partition": "boot", "slot": "a", "required": True},
        {"name": "system.img", "partition": "system", "slot": "a", "required": True},
    ],
    "unlock": {
        "enabled": True,
        "prerequisites": ["enable OEM unlocking"],
        "warning": "All user data will be erased.",
        "command": "flashing unlock",
    },
    "flash": {
        "strategy": "fastboot",
        "steps": [
            {"kind": "flash", "image": "boot.img", "partition": "boot", "args": []},
            {"kind": "flash", "image": "system.img", "partition": "system", "args": []},
            {"kind": "reboot", "image": None, "partition": None, "args": []},
        ],
        "reboot_after": True,
    },
    "verification": {
        "expected_fingerprint_pattern": "aosp_testdevice",
        "expected_android_version": "14",
        "checks": ["boot_completed"],
    },
    "factory_restore": {"available": True, "procedure": "flash factory image"},
}


@pytest.fixture
def complete_device(repo: Path) -> dict[str, Any]:
    (repo / "config" / "devices" / "device.json").write_text(
        json.dumps(COMPLETE_DEVICE, indent=2) + "\n", encoding="utf-8"
    )
    write_project(
        repo,
        {
            "device": {"profile": "device"},
        },
    )
    return COMPLETE_DEVICE


class RecordingExecutor(Executor):
    """Executor that records calls and returns scripted results."""

    def __init__(self, responses: dict[tuple[str, ...], CommandResult] | None = None) -> None:
        super().__init__(dry_run=True)
        self.calls: list[list[str]] = []
        self.responses = responses or {}
        self.available = set()

    def which(self, name: str) -> str | None:
        if name in self.available:
            return f"/usr/bin/{name}"
        return None

    def run(self, args, **kwargs):  # type: ignore[override]
        argv = [str(a) for a in args]
        self.calls.append(argv)
        for key, result in self.responses.items():
            if tuple(argv[: len(key)]) == key:
                return result
        return CommandResult(argv, 0)

    def find(self, *prefix: str) -> list[str] | None:
        for call in self.calls:
            if tuple(call[: len(prefix)]) == prefix:
                return call
        return None
