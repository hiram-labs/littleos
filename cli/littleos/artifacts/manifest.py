"""Build bundle checksums and manifest helpers."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..errors import LittleOSError
from ..util import sha256_file


def collect_files(bundle_dir: Path) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    for path in sorted(bundle_dir.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(bundle_dir).as_posix()
        if relative == "checksums.sha256":
            continue
        files.append(
            {
                "path": relative,
                "size": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        )
    return files


def write_checksums(bundle_dir: Path, files: list[dict[str, Any]] | None = None) -> Path:
    files = files if files is not None else collect_files(bundle_dir)
    lines = [f"{entry['sha256']}  {entry['path']}\n" for entry in files]
    path = bundle_dir / "checksums.sha256"
    path.write_text("".join(lines), encoding="utf-8")
    return path


def parse_checksums(path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, _, name = line.partition("  ")
        name = name.strip()
        if not name:
            name = line.split(maxsplit=1)[-1].lstrip("*")
            digest = line.split(maxsplit=1)[0]
        if len(digest) != 64:
            raise LittleOSError(
                "ARTIFACT_INTEGRITY_FAILED", f"malformed checksum line: {line!r}"
            )
        entries[name] = digest
    return entries


def verify_checksums(bundle_dir: Path) -> dict[str, str]:
    checksum_file = bundle_dir / "checksums.sha256"
    if not checksum_file.exists():
        raise LittleOSError(
            "ARTIFACT_INTEGRITY_FAILED", f"checksums file missing: {checksum_file}"
        )
    expected = parse_checksums(checksum_file)
    if not expected:
        raise LittleOSError("ARTIFACT_INTEGRITY_FAILED", "checksums file is empty")
    problems: list[str] = []
    for relative, digest in expected.items():
        path = (bundle_dir / relative).resolve()
        if bundle_dir.resolve() not in path.parents and path != bundle_dir.resolve():
            problems.append(f"{relative}: path traversal")
            continue
        if not path.exists():
            problems.append(f"{relative}: missing")
            continue
        actual = sha256_file(path)
        if actual != digest:
            problems.append(f"{relative}: expected {digest}, got {actual}")
    if problems:
        raise LittleOSError(
            "ARTIFACT_INTEGRITY_FAILED",
            "artifact checksum verification failed: " + "; ".join(problems[:5]),
            details={"problems": problems},
        )
    return expected
