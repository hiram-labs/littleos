"""Local and S3 artifact storage backends with integrity checks."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path
from typing import Any

from ..errors import LittleOSError
from ..executor import Executor
from ..util import sha256_file


def artifact_prefix(
    project: str, device: str, android_release: str | None, build_id: str, root: str = ""
) -> str:
    release = (android_release or "unknown").replace("/", "_")
    parts = [p for p in (root.strip("/"), "projects", project, "builds", device, release, build_id) if p]
    return "/".join(parts)


@dataclass
class StoredObject:
    key: str
    size: int
    sha256: str | None = None


class LocalStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents and path != self.root.resolve():
            raise LittleOSError("PATH_NOT_ALLOWED", f"artifact key escapes store: {key}")
        return path

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def put(
        self,
        key: str,
        source: Path,
        *,
        if_none_match: bool = False,
        checksum: bool = True,
    ) -> StoredObject:
        destination = self._path(key)
        if if_none_match and destination.exists():
            raise LittleOSError("ARTIFACT_EXISTS", f"object already exists: {key}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=destination.parent, prefix=f".{destination.name}.")
        os.close(fd)
        tmp = Path(tmp_name)
        shutil.copyfile(source, tmp)
        os.replace(tmp, destination)
        return StoredObject(key, destination.stat().st_size, sha256_file(destination) if checksum else None)

    def put_bytes(self, key: str, data: bytes, *, if_none_match: bool = False) -> StoredObject:
        destination = self._path(key)
        if if_none_match and destination.exists():
            raise LittleOSError("ARTIFACT_EXISTS", f"object already exists: {key}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=destination.parent, prefix=f".{destination.name}.")
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, destination)
        return StoredObject(key, len(data), hashlib.sha256(data).hexdigest())

    def get(self, key: str, destination: Path) -> Path:
        source = self._path(key)
        if not source.exists():
            raise LittleOSError("ARTIFACT_INTEGRITY_FAILED", f"object not found: {key}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        return destination

    def head(self, key: str) -> StoredObject | None:
        path = self._path(key)
        if not path.exists():
            return None
        return StoredObject(key, path.stat().st_size, sha256_file(path))

    def delete(self, key: str) -> None:
        path = self._path(key)
        if path.exists():
            path.unlink()

    def list(self, prefix: str) -> list[StoredObject]:
        base = self._path(prefix)
        results: list[StoredObject] = []
        if base.is_file():
            return [StoredObject(prefix, base.stat().st_size, sha256_file(base))]
        if not base.exists():
            return []
        for path in sorted(base.rglob("*")):
            if path.is_file():
                key = path.relative_to(self.root).as_posix()
                results.append(StoredObject(key, path.stat().st_size, sha256_file(path)))
        return results


class S3Store:
    """S3 backend using the AWS CLI with server-side checksum validation."""

    def __init__(
        self,
        bucket: str,
        prefix: str,
        *,
        executor: Executor | None = None,
        region: str | None = None,
        sse: str = "AES256",
        kms_key_id: str | None = None,
        multipart_threshold_mb: int = 64,
        object_lock_mode: str | None = None,
        object_lock_days: int | None = None,
    ) -> None:
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        self.executor = executor or Executor()
        self.region = region
        self.sse = sse
        self.kms_key_id = kms_key_id
        self.multipart_threshold = multipart_threshold_mb * 1024 * 1024
        self.object_lock_mode = object_lock_mode
        self.object_lock_days = object_lock_days

    def _key(self, key: str) -> str:
        return f"{self.prefix}/{key}" if self.prefix else key

    def _aws(self, args: list[str], *, fail_code: str = "ARTIFACT_INTEGRITY_FAILED") -> Any:
        base = ["aws", *args]
        if self.region:
            base += ["--region", self.region]
        return self.executor.run(base, fail_code=fail_code)

    def exists(self, key: str) -> bool:
        return self.head(key) is not None

    def head(self, key: str) -> StoredObject | None:
        result = self._aws(
            ["s3api", "head-object", "--bucket", self.bucket, "--key", self._key(key)]
        )
        if result.returncode != 0:
            return None
        data = json.loads(result.stdout)
        metadata = data.get("Metadata", {})
        return StoredObject(
            key,
            int(data.get("ContentLength", 0)),
            metadata.get("littleos-sha256"),
        )

    def put(
        self,
        key: str,
        source: Path,
        *,
        if_none_match: bool = False,
        checksum: bool = True,
    ) -> StoredObject:
        size = source.stat().st_size
        digest = sha256_file(source)
        s3_key = self._key(key)
        if size > self.multipart_threshold:
            return self._put_large(key, source, digest, if_none_match=if_none_match)
        args = [
            "s3api",
            "put-object",
            "--bucket",
            self.bucket,
            "--key",
            s3_key,
            "--body",
            str(source),
            "--metadata",
            f"littleos-sha256={digest}",
        ]
        if self.sse == "aws:kms":
            args += ["--server-side-encryption", "aws:kms"]
            if self.kms_key_id:
                args += ["--sse-kms-key-id", self.kms_key_id]
        else:
            args += ["--server-side-encryption", "AES256"]
        if self.object_lock_mode and self.object_lock_days:
            args += [
                "--object-lock-mode",
                self.object_lock_mode,
                "--object-lock-retain-until-date",
                _retain_until(self.object_lock_days),
            ]
        if if_none_match:
            args += ["--if-none-match", "*"]
        if size <= self.multipart_threshold and checksum:
            args += [
                "--checksum-algorithm",
                "SHA256",
                "--checksum-sha256",
                base64.b64encode(bytes.fromhex(digest)).decode("ascii"),
            ]
        result = self._aws(args)
        if result.returncode != 0:
            stderr = result.stderr or ""
            if "PreconditionFailed" in stderr or "412" in stderr:
                raise LittleOSError("ARTIFACT_EXISTS", f"object already exists: {key}")
            raise LittleOSError(
                "ARTIFACT_INTEGRITY_FAILED",
                f"failed to upload {key}: {stderr.strip().splitlines()[-1:] or ['unknown error']}",
            )
        return StoredObject(key, size, digest)

    def _put_large(
        self, key: str, source: Path, digest: str, *, if_none_match: bool
    ) -> StoredObject:
        s3_key = self._key(key)
        if if_none_match and self.exists(key):
            raise LittleOSError("ARTIFACT_EXISTS", f"object already exists: {key}")
        args = [
            "s3",
            "cp",
            str(source),
            f"s3://{self.bucket}/{s3_key}",
            "--no-progress",
            "--only-show-errors",
            "--metadata",
            f"littleos-sha256={digest}",
        ]
        if self.sse == "aws:kms":
            args += ["--sse", "aws:kms"]
            if self.kms_key_id:
                args += ["--sse-kms-key-id", self.kms_key_id]
        else:
            args += ["--sse", "AES256"]
        result = self._aws(args)
        if result.returncode != 0:
            raise LittleOSError(
                "ARTIFACT_INTEGRITY_FAILED",
                f"failed to upload {key}: {(result.stderr or '').strip().splitlines()[-1:] or ['unknown error']}",
            )
        self._verify_download(s3_key, digest)
        return StoredObject(key, source.stat().st_size, digest)

    def put_bytes(self, key: str, data: bytes, *, if_none_match: bool = False) -> StoredObject:
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            handle.write(data)
            temp = Path(handle.name)
        try:
            return self.put(key, temp, if_none_match=if_none_match)
        finally:
            temp.unlink(missing_ok=True)

    def get(self, key: str, destination: Path) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        result = self._aws(
            [
                "s3api",
                "get-object",
                "--bucket",
                self.bucket,
                "--key",
                self._key(key),
                str(destination),
            ]
        )
        if result.returncode != 0:
            raise LittleOSError(
                "ARTIFACT_INTEGRITY_FAILED", f"failed to download {key}"
            )
        return destination

    def delete(self, key: str) -> None:
        self._aws(
            ["s3api", "delete-object", "--bucket", self.bucket, "--key", self._key(key)]
        )

    def list(self, prefix: str) -> list[StoredObject]:
        result = self._aws(
            [
                "s3api",
                "list-objects-v2",
                "--bucket",
                self.bucket,
                "--prefix",
                self._key(prefix),
            ]
        )
        if result.returncode != 0:
            return []
        data = json.loads(result.stdout or "{}")
        objects = []
        for item in data.get("Contents", []):
            key = item["Key"]
            if self.prefix and key.startswith(self.prefix + "/"):
                key = key[len(self.prefix) + 1 :]
            objects.append(StoredObject(key, int(item.get("Size", 0)), None))
        return objects

    def _verify_download(self, s3_key: str, expected: str) -> None:
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            temp = Path(handle.name)
        try:
            result = self._aws(
                [
                    "s3api",
                    "get-object",
                    "--bucket",
                    self.bucket,
                    "--key",
                    s3_key,
                    str(temp),
                ]
            )
            if result.returncode != 0:
                raise LittleOSError(
                    "ARTIFACT_INTEGRITY_FAILED", f"unable to verify uploaded object {s3_key}"
                )
            actual = sha256_file(temp)
            if actual != expected:
                raise LittleOSError(
                    "ARTIFACT_INTEGRITY_FAILED",
                    f"uploaded object integrity mismatch for {s3_key}: {actual} != {expected}",
                )
        finally:
            temp.unlink(missing_ok=True)


def _retain_until(days: int) -> str:
    from datetime import datetime, timedelta

    return (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_store(ctx: Any) -> LocalStore | S3Store:
    config = ctx.config
    bucket = config.get("cloud.artifact_bucket")
    if not bucket and config.get("cloud.enabled", False):
        from ..cloud.aws import AwsCli
        from ..cloud.naming import artifact_bucket_name

        bucket = artifact_bucket_name(
            str(config.get("cloud.region") or ""),
            str(config.get("cloud.environment") or "development"),
            AwsCli(ctx).account_id(),
        )
    if bucket:
        sse = config.get("artifacts.sse", {})
        return S3Store(
            bucket,
            str(config.get("artifacts.prefix") or ""),
            executor=ctx.executor,
            region=config.get("cloud.region"),
            sse="aws:kms" if sse.get("type") == "kms" else "AES256",
            kms_key_id=sse.get("kms_key_id"),
            multipart_threshold_mb=int(config.get("artifacts.multipart_threshold_mb", 64)),
            object_lock_mode=config.get("artifacts.object_lock.mode"),
            object_lock_days=config.get("artifacts.object_lock.retention_days"),
        )
    return LocalStore(ctx.workspace / "artifacts")
