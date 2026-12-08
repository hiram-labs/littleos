"""AOSP Repo source synchronisation and vendor resources."""
from __future__ import annotations

import json
import subprocess  # noqa: F401  (kept for type transparency)
import time
from pathlib import Path
from typing import Any

from ..errors import LittleOSError
from ..logging import utc_now
from ..util import download_verified, sha256_file


class SourceService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.executor = ctx.executor
        self.root = ctx.root
        self.config = ctx.config
        configured = self.config.get("android.source_directory", "workspace/android")
        path = Path(configured)
        if not path.is_absolute():
            path = self.root / path
        self.source_dir = path.resolve()

    def _repo(self) -> str:
        path = self.config.get("host.tools.repo.path")
        return path or self.executor.which("repo") or "repo"

    def _revision(self) -> str:
        revision = self.config.get("android.manifest_revision") or self.config.get(
            "android.manifest_branch"
        )
        if not revision:
            raise LittleOSError(
                "CONFIG_INCOMPLETE",
                "android.manifest_revision or android.manifest_branch must be configured",
                next_action="set an explicit immutable revision (preferred) or branch",
            )
        return str(revision)

    def _run(self, args: list[str], *, check_code: str = "SOURCE_SYNC_FAILED", **kwargs: Any) -> Any:
        return self.executor.run(args, cwd=self.source_dir, fail_code=check_code, **kwargs)

    def is_initialized(self) -> bool:
        return (self.source_dir / ".repo").exists()

    def plan_sync(self) -> dict[str, Any]:
        return {
            "source_directory": str(self.source_dir),
            "manifest_url": self.config.get("android.manifest_url"),
            "revision": self.config.get("android.manifest_revision")
            or self.config.get("android.manifest_branch"),
            "jobs": self.config.get("host.build_jobs") or 0,
            "initialized": self.is_initialized(),
            "retries": self.config.get("source.sync_retries", 3),
        }

    def init(self) -> None:
        if self.is_initialized():
            return
        self.source_dir.mkdir(parents=True, exist_ok=True)
        args = [
            self._repo(),
            "init",
            "-u",
            str(self.config.require("android.manifest_url")),
            "-b",
            self._revision(),
        ]
        self._run(args, timeout=1800, check=True)
        if not self.is_initialized():
            raise LittleOSError(
                "SOURCE_SYNC_FAILED",
                f"repo init did not create {self.source_dir / '.repo'}",
            )

    def is_dirty(self) -> tuple[bool, list[str]]:
        if not self.is_initialized():
            return False, []
        result = self._run([self._repo(), "status", "--porcelain"], timeout=300)
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        return bool(lines), lines

    def sync(self, *, discard_local_changes: bool = False, plan: bool = False) -> dict[str, Any]:
        revision = self._revision()
        if plan:
            payload = self.plan_sync()
            payload["discard_local_changes"] = discard_local_changes
            return payload
        self.source_dir.mkdir(parents=True, exist_ok=True)
        self.init()
        dirty, lines = self.is_dirty()
        if dirty and not discard_local_changes:
            raise LittleOSError(
                "SOURCE_DIRTY",
                f"source tree has {len(lines)} local modification(s); refusing to sync",
                next_action="commit/stash local changes or rerun with --discard-local-changes",
            )
        jobs = int(self.config.get("host.build_jobs") or 0)
        args = [self._repo(), "sync", "-c"]
        if jobs > 0:
            args += ["-j", str(jobs)]
        if discard_local_changes:
            args.append("--force-sync")
        retries = int(self.config.get("source.sync_retries", 3))
        backoff = float(self.config.get("source.sync_retry_backoff_seconds", 30))
        last_error: LittleOSError | None = None
        for attempt in range(retries + 1):
            result = self._run(args, timeout=86400)
            if result.returncode == 0:
                break
            last_error = LittleOSError(
                "SOURCE_SYNC_FAILED",
                f"repo sync failed with exit code {result.returncode}",
                details=result.to_dict(),
            )
            if attempt < retries:
                self.ctx.logger.warning(
                    "repo sync attempt %d failed; retrying in %.1fs", attempt + 1, backoff
                )
                time.sleep(backoff)
        else:
            assert last_error is not None
            raise last_error
        lock = self.lock(allow_dirty=discard_local_changes)
        return {"revision": revision, "lock": lock, "source_directory": str(self.source_dir)}

    def _manifest_commit(self) -> str | None:
        manifests = self.source_dir / ".repo" / "manifests"
        if not manifests.exists():
            return None
        result = self.executor.run(
            ["git", "-C", str(manifests), "rev-parse", "HEAD"], timeout=60
        )
        return result.stdout.strip() if result.returncode == 0 else None

    def _project_revisions(self) -> dict[str, str | None]:
        if not self.is_initialized():
            return {}
        result = self._run(
            [self._repo(), "forall", "-c", 'printf "%s\\t%s\\n" "$REPO_PATH" "$REPO_REVISION"'],
            timeout=1800,
        )
        projects: dict[str, str | None] = {}
        for line in result.stdout.splitlines():
            if "\t" not in line:
                continue
            path, _, revision = line.partition("\t")
            path = path.strip()
            if path:
                projects[path] = revision.strip() or None
        return projects

    def lock(self, *, allow_dirty: bool = False) -> dict[str, Any]:
        if not self.is_initialized():
            raise LittleOSError(
                "SOURCE_SYNC_FAILED",
                "source tree is not initialised; run 'littleos source sync'",
            )
        dirty, lines = self.is_dirty()
        if dirty and not allow_dirty:
            raise LittleOSError(
                "SOURCE_DIRTY",
                "source tree has local modifications; lock requires a clean tree",
                next_action="commit/stash changes or pass --allow-dirty",
            )
        data = {
            "schema_version": 1,
            "created_at": utc_now(),
            "manifest_url": self.config.get("android.manifest_url"),
            "manifest_branch": self.config.get("android.manifest_branch"),
            "manifest_revision": self.config.get("android.manifest_revision"),
            "manifest_commit": self._manifest_commit(),
            "projects": self._project_revisions(),
            "dirty": dirty,
        }
        self.ctx.state.save_source_lock(data)
        return data

    def status(self) -> dict[str, Any]:
        initialized = self.is_initialized()
        lock = self.ctx.state.load_source_lock()
        dirty, lines = self.is_dirty() if initialized else (False, [])
        current = self._project_revisions() if initialized else {}
        drift: list[str] = []
        if lock:
            for path, revision in lock.get("projects", {}).items():
                if current.get(path) != revision:
                    drift.append(path)
        return {
            "initialized": initialized,
            "manifest_commit": self._manifest_commit() if initialized else None,
            "projects": current,
            "dirty_projects": lines,
            "dirty": dirty,
            "lock_present": lock is not None,
            "drift": drift,
        }

    def verify(self, *, strict: bool | None = None) -> dict[str, Any]:
        if not self.is_initialized():
            raise LittleOSError(
                "SOURCE_SYNC_FAILED", "source tree is not initialised; run 'littleos source sync'"
            )
        lock = self.ctx.state.load_source_lock()
        if lock is None:
            raise LittleOSError(
                "SOURCE_SYNC_FAILED",
                "no source lock exists; run 'littleos source lock'",
                next_action="run 'littleos source lock' after a clean sync",
            )
        strict = self.config.get("source.strict_verify", True) if strict is None else strict
        current = self._project_revisions()
        drift = [
            path
            for path, revision in lock.get("projects", {}).items()
            if current.get(path) != revision
        ]
        if drift and strict:
            raise LittleOSError(
                "SOURCE_SYNC_FAILED",
                f"source drift detected in {len(drift)} project(s): {', '.join(drift[:5])}",
                next_action="run 'littleos source sync' to the locked revision",
                details={"drift": drift},
            )
        return {"drift": drift, "strict": strict, "projects": current}


class VendorService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.executor = ctx.executor
        self.config = ctx.config
        self.vendor_dir = ctx.workspace / "vendor"
        self.metadata_path = self.vendor_dir / "metadata.json"

    def _packages(self) -> list[dict[str, Any]]:
        profile = self.config.device_profile
        if profile is None:
            from ..config import load_device_profile

            _, profile = load_device_profile(
                self.config.root, str(self.config.get("device.profile"))
            )
            self.config.device_profile = profile
        return list(profile.get("vendor", {}).get("packages", []))

    def plan(self) -> dict[str, Any]:
        return {"vendor_directory": str(self.vendor_dir), "packages": self._packages()}

    def acquire(self) -> dict[str, Any]:
        self.vendor_dir.mkdir(parents=True, exist_ok=True)
        acquired = []
        for package in self._packages():
            name = package.get("name")
            url = package.get("url")
            version = package.get("version")
            checksum = package.get("sha256")
            if not url or not checksum:
                raise LittleOSError(
                    "VENDOR_RESOURCE_MISSING",
                    f"vendor package {name!r} lacks an authoritative URL or SHA-256",
                    next_action="supply verified source URL and checksum in the device profile",
                )
            destination = self.vendor_dir / "downloads" / f"{name}-{version or 'unversioned'}"
            actual = download_verified(str(url), destination, str(checksum))
            acquired.append(
                {
                    "name": name,
                    "version": version,
                    "url": url,
                    "sha256": actual,
                    "path": str(destination),
                    "license": package.get("license"),
                    "acquired_at": utc_now(),
                }
            )
            extract = package.get("extract_script")
            if extract:
                script = Path(extract)
                if not script.is_absolute():
                    script = self.ctx.root / script
                if not script.exists():
                    raise LittleOSError(
                        "VENDOR_RESOURCE_MISSING",
                        f"vendor extract script not found: {script}",
                    )
                self.executor.run(
                    ["bash", str(script), str(destination), str(self.vendor_dir)],
                    check=True,
                    fail_code="VENDOR_RESOURCE_MISSING",
                )
        metadata = {
            "schema_version": 1,
            "updated_at": utc_now(),
            "packages": acquired,
        }
        self.metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        return metadata

    def verify(self) -> dict[str, Any]:
        problems: list[str] = []
        verified = []
        for package in self._packages():
            name = package.get("name")
            checksum = package.get("sha256")
            if not checksum:
                problems.append(f"{name}: missing checksum")
                continue
            candidates = list((self.vendor_dir / "downloads").glob(f"{name}-*"))
            if not candidates:
                problems.append(f"{name}: not acquired")
                continue
            actual = sha256_file(candidates[0])
            if actual != checksum:
                raise LittleOSError(
                    "VENDOR_CHECKSUM_MISMATCH",
                    f"vendor package {name} checksum mismatch: got {actual}, expected {checksum}",
                )
            verified.append({"name": name, "sha256": actual})
        if problems:
            raise LittleOSError(
                "VENDOR_RESOURCE_MISSING",
                "vendor verification failed: " + "; ".join(problems),
                next_action="run 'littleos vendor acquire' with verified sources",
            )
        return {"packages": verified}
