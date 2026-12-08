"""Shared helpers: hashing, safe paths, validation and downloads."""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.request
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .errors import LittleOSError

_SERIAL_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$")
_BUILD_ID_RE = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def canonical_hash(data: Any) -> str:
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256_bytes(encoded)


def validate_serial(serial: str) -> str:
    if not _SERIAL_RE.match(serial or ""):
        raise LittleOSError("DEVICE_NOT_FOUND", f"invalid device serial: {serial!r}")
    return serial


def validate_package(package: str) -> str:
    if not _PACKAGE_RE.match(package or ""):
        raise LittleOSError("ADB_COMMAND_FAILED", f"invalid package name: {package!r}")
    return package


def validate_build_id(build_id: str) -> str:
    if not _BUILD_ID_RE.match(build_id or ""):
        raise LittleOSError("ARTIFACT_INTEGRITY_FAILED", f"invalid build ID: {build_id!r}")
    return build_id


def resolve_allowed_path(
    path: str | Path,
    allowed_directories: Iterable[str | Path],
    *,
    root: Path,
    must_exist: bool = True,
) -> Path:
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    candidate = candidate.resolve()
    allowed_roots = []
    for directory in allowed_directories:
        entry = Path(directory).expanduser()
        if not entry.is_absolute():
            entry = root / entry
        allowed_roots.append(entry.resolve())
    if not any(candidate == base or base in candidate.parents for base in allowed_roots):
        raise LittleOSError(
            "PATH_NOT_ALLOWED",
            f"path is outside allowed directories: {path}",
            next_action="place the file under an allowed directory or pass --allow-path explicitly",
        )
    if must_exist and not candidate.exists():
        raise LittleOSError("PATH_NOT_ALLOWED", f"path does not exist: {path}")
    return candidate


def download_verified(url: str, destination: Path, expected_sha256: str | None, timeout: float = 120) -> str:
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310
            data = response.read()
    except OSError as exc:
        raise LittleOSError(
            "HOST_DEPENDENCY_MISSING",
            f"failed to download {url}: {exc}",
        ) from None
    digest = sha256_bytes(data)
    if expected_sha256 and digest != expected_sha256:
        raise LittleOSError(
            "HOST_DEPENDENCY_MISSING",
            f"downloaded artifact checksum mismatch for {url}: got {digest}, expected {expected_sha256}",
        )
    destination.write_bytes(data)
    return digest


def tail_text(text: str, limit: int = 4000) -> str:
    if len(text) <= limit:
        return text
    return "...\n" + text[-limit:]


def format_bytes(value: float) -> str:
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    size = float(value)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{value:.1f} B"


def version_at_least(actual: str, minimum: str) -> bool:
    def parts(text: str) -> list[int]:
        out = []
        for piece in re.split(r"[.\-+]", text):
            if piece.isdigit():
                out.append(int(piece))
            else:
                break
        return out

    a, b = parts(actual), parts(minimum)
    length = max(len(a), len(b))
    a += [0] * (length - len(a))
    b += [0] * (length - len(b))
    return a >= b


def ensure_executable(path: str | None, fallback: str) -> str:
    return path or fallback


def file_sha256_or_none(path: Path) -> str | None:
    try:
        return sha256_file(path)
    except OSError:
        return None


def path_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for base, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(base) / name).stat().st_size
            except OSError:
                continue
    return total
