"""Artifact publish, pull, verify, list, delete and prune."""
from __future__ import annotations

import json
import shutil
import tempfile
from datetime import UTC
from pathlib import Path
from typing import Any

import jsonschema

from ..errors import LittleOSError
from ..logging import utc_now
from ..util import sha256_file, validate_build_id
from .manifest import parse_checksums, verify_checksums, write_checksums
from .store import LocalStore, S3Store, artifact_prefix, get_store


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


class ArtifactService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.config = ctx.config
        self.workspace = ctx.workspace
        self.bundle_root = self.workspace / "artifacts"
        self.store: LocalStore | S3Store = get_store(ctx)

    def _bundle(self, build_id: str) -> Path:
        validate_build_id(build_id)
        return self.bundle_root / build_id

    def _key_prefix(self, build_id: str) -> str:
        try:
            record = self.ctx.state.load_build(build_id)
        except LittleOSError:
            record = None
        if record is not None:
            return artifact_prefix(
                record.project,
                record.device_codename,
                record.android_release,
                build_id,
                root="",
            )
        catalogue_key = self._catalogue_key(build_id)
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            temp = Path(handle.name)
        try:
            self.store.get(catalogue_key, temp)
            entry = _load_json(temp)
            return str(entry["s3_prefix"])
        finally:
            temp.unlink(missing_ok=True)

    def _catalogue_key(self, build_id: str) -> str:
        return f"indexes/{build_id}.json"

    def _build_for_publish(self, build_id: str) -> tuple[Any, Path]:
        record = self.ctx.state.load_build(build_id)
        if record.status != "completed":
            raise LittleOSError(
                "BUILD_OUTPUT_MISSING",
                f"build {build_id} is not completed (status {record.status})",
            )
        bundle = self._bundle(build_id)
        if not (bundle / "manifest.json").exists() or not (
            bundle / "checksums.sha256"
        ).exists():
            raise LittleOSError(
                "BUILD_OUTPUT_MISSING",
                f"build {build_id} lacks manifest.json or checksums.sha256",
            )
        return record, bundle

    def publish(self, build_id: str) -> dict[str, Any]:
        validate_build_id(build_id)
        existing = self.ctx.state.load_build(build_id)
        local_bundle = self._bundle(build_id)
        if existing.mode == "remote" and not (local_bundle / "manifest.json").exists():
            from ..cloud.remote import RemoteRunner

            runner = RemoteRunner(self.ctx)
            if hasattr(runner.adapter, "exec_cli"):
                return runner.publish(build_id)
            raise LittleOSError(
                "ARTIFACT_INTEGRITY_FAILED",
                "remote artifact bundle is not local and the remote adapter cannot publish",
            )
        record, bundle = self._build_for_publish(build_id)
        verify_checksums(bundle)
        manifest_path = bundle / "manifest.json"
        manifest = _load_json(manifest_path)
        for entry in manifest.get("artifacts", []):
            path = bundle / entry["path"]
            if not path.exists():
                raise LittleOSError(
                    "ARTIFACT_INTEGRITY_FAILED",
                    f"manifest references missing file: {entry['path']}",
                )
            if sha256_file(path) != entry["sha256"]:
                raise LittleOSError(
                    "ARTIFACT_INTEGRITY_FAILED",
                    f"checksum mismatch for {entry['path']}",
                )

        prefix = self._key_prefix(build_id)
        uploads: list[str] = []
        upload_logs = bool(self.config.get("artifacts.upload_logs", True))
        upload_metadata = bool(self.config.get("artifacts.upload_build_metadata", True))

        def upload(relative: str, *, conditional: bool = False) -> None:
            source = bundle / relative
            self.store.put(
                f"{prefix}/{relative}", source, if_none_match=conditional, checksum=True
            )
            uploads.append(relative)

        for entry in manifest.get("artifacts", []):
            relative = entry["path"]
            if relative.startswith("logs/") and not upload_logs:
                continue
            if relative.startswith("metadata/") and not upload_metadata:
                continue
            upload(relative)
        upload("checksums.sha256")
        upload("manifest.json", conditional=True)

        self._verify_uploaded(prefix, bundle)
        catalogue = self._catalogue_entry(record, bundle, prefix)
        self.store.put_bytes(
            self._catalogue_key(build_id),
            (json.dumps(catalogue, indent=2) + "\n").encode("utf-8"),
            if_none_match=True,
        )
        return {
            "build_id": build_id,
            "prefix": prefix,
            "catalogue": self._catalogue_key(build_id),
            "uploaded": uploads,
            "catalogue_entry": catalogue,
        }

    def _catalogue_entry(self, record: Any, bundle: Path, prefix: str) -> dict[str, Any]:
        manifest_path = bundle / "manifest.json"
        checksums_path = bundle / "checksums.sha256"
        manifest = _load_json(manifest_path)
        total_bytes = sum(int(e["size"]) for e in manifest.get("artifacts", []))
        entry = {
            "schema_version": 1,
            "build_id": record.build_id,
            "project": record.project,
            "device": record.device_codename,
            "android_release": record.android_release,
            "variant": record.variant,
            "created_at": utc_now(),
            "status": "published",
            "s3_prefix": prefix,
            "manifest_sha256": sha256_file(manifest_path),
            "checksums_sha256": sha256_file(checksums_path),
            "artifact_count": len(manifest.get("artifacts", [])),
            "total_bytes": total_bytes,
            "release_signed": bool(manifest.get("release_signed", False)),
            "warnings": list(manifest.get("warnings", [])),
        }
        self._validate("catalogue-entry.schema.json", entry)
        return entry

    def _validate(self, schema_name: str, data: dict[str, Any]) -> None:
        from ..config import load_schema

        schema = load_schema(self.ctx.root, schema_name)
        try:
            jsonschema.Draft202012Validator(schema).validate(data)
        except jsonschema.ValidationError as exc:
            raise LittleOSError(
                "ARTIFACT_INTEGRITY_FAILED",
                f"{schema_name} validation failed: {exc.message}",
            ) from None

    def _verify_uploaded(self, prefix: str, bundle: Path) -> None:
        checksums = parse_checksums(bundle / "checksums.sha256")
        for relative, expected in checksums.items():
            head = self.store.head(f"{prefix}/{relative}")
            if head is None:
                raise LittleOSError(
                    "ARTIFACT_INTEGRITY_FAILED", f"uploaded object missing: {relative}"
                )
            actual = head.sha256
            if actual is None and isinstance(self.store, S3Store):
                with tempfile.NamedTemporaryFile(delete=False) as handle:
                    temp = Path(handle.name)
                try:
                    self.store.get(f"{prefix}/{relative}", temp)
                    actual = sha256_file(temp)
                finally:
                    temp.unlink(missing_ok=True)
            if actual is not None and actual != expected:
                raise LittleOSError(
                    "ARTIFACT_INTEGRITY_FAILED",
                    f"uploaded object checksum mismatch: {relative}",
                )

    def pull(self, build_id: str, *, force: bool = False) -> dict[str, Any]:
        validate_build_id(build_id)
        prefix = self._key_prefix(build_id)
        destination = self._bundle(build_id)
        parent = destination.parent
        parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() and not force:
            raise LittleOSError(
                "ARTIFACT_EXISTS",
                f"local artifact directory already exists: {destination}",
                next_action="pass --force to back up and replace it",
            )
        temp_dir = Path(tempfile.mkdtemp(dir=parent, prefix=f".{build_id}.pull-"))
        try:
            self.store.get(f"{prefix}/manifest.json", temp_dir / "manifest.json")
            self.store.get(f"{prefix}/checksums.sha256", temp_dir / "checksums.sha256")
            manifest = _load_json(temp_dir / "manifest.json")
            for entry in manifest.get("artifacts", []):
                self.store.get(f"{prefix}/{entry['path']}", temp_dir / entry["path"])
            write_checksums(temp_dir)
            verify_checksums(temp_dir)
            backup = None
            if destination.exists():
                backup = parent / f".{build_id}.backup"
                if backup.exists():
                    shutil.rmtree(backup)
                destination.rename(backup)
            temp_dir.rename(destination)
            if backup is not None:
                shutil.rmtree(backup)
        except Exception:
            if temp_dir.exists():
                shutil.rmtree(temp_dir)
            raise
        return {"build_id": build_id, "path": str(destination)}

    def verify(self, build_id: str) -> dict[str, Any]:
        validate_build_id(build_id)
        local = self._bundle(build_id)
        if (local / "manifest.json").exists() and (local / "checksums.sha256").exists():
            expected = verify_checksums(local)
            return {"build_id": build_id, "location": "local", "files": len(expected)}
        prefix = self._key_prefix(build_id)
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            self.store.get(f"{prefix}/manifest.json", temp / "manifest.json")
            self.store.get(f"{prefix}/checksums.sha256", temp / "checksums.sha256")
            expected = parse_checksums(temp / "checksums.sha256")
            problems = []
            for relative, digest in expected.items():
                head = self.store.head(f"{prefix}/{relative}")
                if head is None:
                    problems.append(f"{relative}: missing")
                elif head.sha256 and head.sha256 != digest:
                    problems.append(f"{relative}: mismatch")
            if problems:
                raise LittleOSError(
                    "ARTIFACT_INTEGRITY_FAILED",
                    "remote artifact verification failed: " + "; ".join(problems[:5]),
                )
        return {"build_id": build_id, "location": "remote", "files": len(expected)}

    def list(self) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for obj in self.store.list("indexes"):
            if not obj.key.endswith(".json"):
                continue
            with tempfile.NamedTemporaryFile(delete=False) as handle:
                temp = Path(handle.name)
            try:
                self.store.get(obj.key, temp)
                entries.append(_load_json(temp))
            except LittleOSError:
                continue
            finally:
                temp.unlink(missing_ok=True)
        if entries:
            return sorted(entries, key=lambda e: e.get("created_at", ""), reverse=True)
        for record in self.ctx.state.list_builds():
            if record.status == "completed":
                entries.append(
                    {
                        "build_id": record.build_id,
                        "device": record.device_codename,
                        "android_release": record.android_release,
                        "variant": record.variant,
                        "created_at": record.started_at,
                        "status": "local",
                        "s3_prefix": str(self._bundle(record.build_id)),
                    }
                )
        return entries

    def inspect(self, build_id: str) -> dict[str, Any]:
        validate_build_id(build_id)
        local = self._bundle(build_id)
        if (local / "manifest.json").exists():
            return {
                "build_id": build_id,
                "source": "local",
                "manifest": _load_json(local / "manifest.json"),
                "files": sorted(
                    p.relative_to(local).as_posix()
                    for p in local.rglob("*")
                    if p.is_file()
                ),
            }
        prefix = self._key_prefix(build_id)
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp) / "manifest.json"
            self.store.get(f"{prefix}/manifest.json", temp)
            manifest = _load_json(temp)
        return {"build_id": build_id, "source": "remote", "manifest": manifest}

    def delete(self, build_id: str) -> dict[str, Any]:
        validate_build_id(build_id)
        prefix = self._key_prefix(build_id)
        deleted = 0
        for obj in self.store.list(prefix):
            self.store.delete(obj.key)
            deleted += 1
        if self.store.exists(self._catalogue_key(build_id)):
            self.store.delete(self._catalogue_key(build_id))
        local = self._bundle(build_id)
        if local.exists():
            shutil.rmtree(local)
        return {"build_id": build_id, "deleted_objects": deleted}

    def prune(self, *, dry_run: bool = False) -> dict[str, Any]:
        from datetime import datetime, timedelta

        retention = int(self.config.get("artifacts.retention_days", 365))
        cutoff = datetime.now(UTC) - timedelta(days=retention)
        expired = []
        for entry in self.list():
            created = entry.get("created_at")
            if not created:
                continue
            try:
                stamp = datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ").replace(
                    tzinfo=UTC
                )
            except ValueError:
                continue
            if stamp < cutoff:
                expired.append(entry["build_id"])
        if not dry_run:
            for build_id in expired:
                self.delete(build_id)
        return {"expired": expired, "dry_run": dry_run, "retention_days": retention}
