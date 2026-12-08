"""Repository and generated-path resolution."""
from __future__ import annotations

import os
from pathlib import Path


def repo_root() -> Path:
    override = os.environ.get("LITTLEOS_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parents[2]


def contracts_dir(root: Path | None = None) -> Path:
    return (root or repo_root()) / "contracts"


def config_dir(root: Path | None = None) -> Path:
    return (root or repo_root()) / "config"


def scripts_dir(root: Path | None = None) -> Path:
    return (root or repo_root()) / "scripts"


def infrastructure_dir(root: Path | None = None) -> Path:
    return (root or repo_root()) / "infrastructure" / "aws"


def device_manager_dir(root: Path | None = None) -> Path:
    return (root or repo_root()) / "device-manager"


def resolve_workspace(root: Path, configured: str) -> Path:
    path = Path(configured).expanduser()
    if not path.is_absolute():
        path = root / path
    return path.resolve()
