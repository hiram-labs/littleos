"""Local build workflow, output verification, manifest and checksums."""
from __future__ import annotations

import json
import os
import platform
import shutil
import threading
from datetime import UTC
from pathlib import Path
from typing import Any

from ..artifacts.manifest import collect_files, write_checksums
from ..device_profile import effective_lunch_target, require_complete
from ..errors import LittleOSError
from ..host.service import os_identifier
from ..logging import attach_file_handler, utc_now
from ..paths import scripts_dir
from ..source.service import SourceService, VendorService
from ..state import BuildRecord, new_id
from ..util import canonical_hash

IGNORED_IMAGES = {"checksums.sha256", "manifest.json"}


class BuildService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.executor = ctx.executor
        self.config = ctx.config
        self.workspace = ctx.workspace
        self.artifacts_dir = self.workspace / "artifacts"
        self.out_dir = self.workspace / "out"
        self.source = SourceService(ctx)
        self.vendor = VendorService(ctx)

    def device_profile(self) -> dict[str, Any]:
        if self.config.device_profile is not None:
            return self.config.device_profile
        from ..config import load_device_profile

        _, profile = load_device_profile(self.config.root, str(self.config.get("device.profile")))
        self.config.device_profile = profile
        return profile

    def _jobs(self, override: int | None) -> int:
        if override and override > 0:
            return override
        configured = int(self.config.get("host.build_jobs") or 0)
        return configured if configured > 0 else (os.cpu_count() or 1)

    def plan(self, *, jobs: int | None = None, mode: str = "local") -> dict[str, Any]:
        profile = self.device_profile()
        variant = str(self.config.get("android.build_variant"))
        target = effective_lunch_target(profile, variant)
        return {
            "mode": mode,
            "device": profile.get("codename"),
            "lunch_target": target,
            "variant": variant,
            "jobs": self._jobs(jobs),
            "source_directory": str(self.source.source_dir),
            "out_directory": str(self.out_dir),
            "bundle_directory": str(self.artifacts_dir / "<build_id>"),
        }

    def _ensure_profile(self) -> tuple[dict[str, Any], str]:
        profile = self.device_profile()
        require_complete(profile, purpose="build")
        variant = str(self.config.get("android.build_variant"))
        lunch = effective_lunch_target(profile, variant)
        return profile, lunch

    def build(
        self,
        *,
        mode: str = "local",
        jobs: int | None = None,
        detach: bool = False,
        plan: bool = False,
    ) -> dict[str, Any]:
        if plan:
            return self.plan(jobs=jobs, mode=mode)
        if mode == "remote":
            return self._build_remote(jobs=jobs, detach=detach)
        if detach:
            raise LittleOSError(
                "CONFIG_INVALID",
                "--detach is only supported for remote builds; local builds attach by default",
                next_action="use --remote for a detached cloud build",
            )
        return self._build_local(jobs=jobs)

    def _build_remote(self, *, jobs: int | None, detach: bool) -> dict[str, Any]:
        from ..cloud.remote import RemoteRunner

        profile, lunch = self._ensure_profile()
        runner = RemoteRunner(self.ctx)
        return runner.start_build(
            device_profile=profile,
            lunch_target=lunch,
            jobs=self._jobs(jobs),
            detach=detach,
        )

    def _build_local(self, *, jobs: int | None) -> dict[str, Any]:
        profile, lunch = self._ensure_profile()
        source_lock = self.ctx.state.load_source_lock()
        if source_lock is None:
            raise LittleOSError(
                "SOURCE_SYNC_FAILED",
                "no source lock exists; sync and lock the source before building",
                next_action="run 'littleos source sync'",
            )
        self.source.verify()
        self.vendor.verify()

        from ..locks import workspace_lock

        operation_id = None
        if self.ctx.operation is not None:
            operation_id = self.ctx.operation.id
        with workspace_lock(self.workspace, operation_id):
            return self._run_local_build(profile, lunch, source_lock, self._jobs(jobs))

    def _run_local_build(
        self,
        profile: dict[str, Any],
        lunch: str,
        source_lock: dict[str, Any],
        jobs: int,
    ) -> dict[str, Any]:
        build_id = self._allocate_build_id()
        log_path = self.ctx.state.build_log_path(build_id)
        bundle_dir = self.artifacts_dir / build_id
        record = BuildRecord(
            build_id=build_id,
            project=str(self.config.get("project.name")),
            mode="local",
            status="running",
            phase="building",
            started_at=utc_now(),
            device_codename=str(profile.get("codename")),
            product_target=lunch,
            android_release=self.config.get("android.release"),
            variant=str(self.config.get("android.build_variant")),
            profile=self.config.profile_name,
            source_lock_hash=canonical_hash(source_lock),
            effective_config_hash=self.config.hash(),
            device_profile_hash=self.config.device_profile_hash(),
            log_path=str(log_path),
        )
        record.outputs = {"pid": os.getpid()}
        record.heartbeat()
        self.ctx.state.save_build(record)
        self.ctx.state.update_state(last_build=record.to_dict())
        handler = attach_file_handler(self.ctx.logger, log_path)
        stop = threading.Event()
        heartbeat = threading.Thread(
            target=self._heartbeat_loop,
            args=(record, stop),
            daemon=True,
        )
        heartbeat.start()
        try:
            result = self._invoke_build(lunch, jobs)
            with log_path.open("a", encoding="utf-8") as log_handle:
                log_handle.write(result.stdout)
                log_handle.write(result.stderr)
                log_handle.flush()
            if result.returncode != 0:
                record.status = "failed"
                record.finished_at = utc_now()
                record.exit_code = result.returncode
                record.error_code = "BUILD_FAILED"
                record.error_message = (
                    (result.stderr or result.stdout).strip().splitlines()[-1:]
                    or ["build failed"]
                )[0]
                self.ctx.state.save_build(record)
                raise LittleOSError(
                    "BUILD_FAILED",
                    f"build failed with exit code {result.returncode}",
                    details=result.to_dict(),
                )
            record.phase = "verifying"
            self.ctx.state.save_build(record)
            images = self._discover_images(profile)
            self._stage_bundle(bundle_dir, images, log_path)
            manifest = self._manifest(record, profile, lunch, source_lock, bundle_dir)
            self._write_manifest(bundle_dir, manifest)
            record.status = "completed"
            record.phase = "completed"
            record.finished_at = utc_now()
            record.exit_code = 0
            record.heartbeat()
            record.manifest_path = str(bundle_dir / "manifest.json")
            record.checksums_path = str(bundle_dir / "checksums.sha256")
            record.outputs = {
                "pid": os.getpid(),
                "images": [str(p) for p in images.values()],
                "bundle": str(bundle_dir),
            }
            self.ctx.state.save_build(record)
            self.ctx.state.update_state(last_build=record.to_dict())
            return {"build_id": build_id, "record": record.to_dict()}
        except LittleOSError:
            if record.status not in {"failed", "cancelled", "interrupted"}:
                record.status = "failed"
                record.finished_at = record.finished_at or utc_now()
                self.ctx.state.save_build(record)
            raise
        finally:
            stop.set()
            heartbeat.join(timeout=5)
            self.ctx.logger.removeHandler(handler)
            handler.close()

    def _heartbeat_loop(self, record: BuildRecord, stop: threading.Event) -> None:
        interval = int(self.config.get("build.heartbeat_interval_seconds", 30))
        while not stop.wait(interval):
            record.heartbeat()
            try:
                self.ctx.state.save_build(record)
            except OSError:
                continue

    def _invoke_build(self, lunch: str, jobs: int) -> Any:
        script = scripts_dir(self.config.root) / "android" / "build.sh"
        ccache = self.config.get("android.ccache", {})
        args = [
            "bash",
            str(script),
            str(self.source.source_dir),
            lunch,
            str(jobs),
            str(self.out_dir),
            "1" if ccache.get("enabled") else "0",
            str(self._resolve(ccache.get("directory", ""))),
            str(ccache.get("max_size_gb", 0)),
        ]
        return self.executor.run(args, timeout=86400, fail_code="BUILD_FAILED")

    def _resolve(self, value: str) -> Path:
        path = Path(value)
        if not path.is_absolute():
            path = self.config.root / path
        return path

    def _product_dir(self, profile: dict[str, Any]) -> Path:
        product = profile.get("build", {}).get("product")
        return self.out_dir / "target" / "product" / str(product)

    def _discover_images(self, profile: dict[str, Any]) -> dict[str, Path]:
        product_dir = self._product_dir(profile)
        images: dict[str, Path] = {}
        declared = [
            image for image in profile.get("images", []) if image.get("required", True)
        ]
        if declared:
            missing: list[str] = []
            for image in declared:
                name = str(image.get("name"))
                path = product_dir / name
                if path.exists():
                    images[name] = path
                else:
                    missing.append(name)
            if missing:
                raise LittleOSError(
                    "BUILD_OUTPUT_MISSING",
                    f"expected build outputs are missing: {', '.join(missing)}",
                    details={"product_directory": str(product_dir), "missing": missing},
                )
        else:
            images = {
                path.name: path
                for path in sorted(product_dir.glob("*.img"))
                if path.is_file()
            }
        if not images:
            raise LittleOSError(
                "BUILD_OUTPUT_MISSING",
                f"no build images found in {product_dir}",
                details={"product_directory": str(product_dir)},
            )
        return images

    def _stage_bundle(self, bundle_dir: Path, images: dict[str, Path], log_path: Path) -> None:
        images_dir = bundle_dir / "images"
        metadata_dir = bundle_dir / "metadata"
        logs_dir = bundle_dir / "logs"
        for directory in (images_dir, metadata_dir, logs_dir):
            directory.mkdir(parents=True, exist_ok=True)
        for name, source in images.items():
            destination = images_dir / name
            if destination.exists():
                destination.unlink()
            try:
                os.link(source, destination)
            except OSError:
                shutil.copy2(source, destination)
        if log_path.exists():
            shutil.copy2(log_path, logs_dir / log_path.name)

    def _manifest(
        self,
        record: BuildRecord,
        profile: dict[str, Any],
        lunch: str,
        source_lock: dict[str, Any],
        bundle_dir: Path,
    ) -> dict[str, Any]:
        metadata_dir = bundle_dir / "metadata"
        host_metadata = {
            "os": os_identifier(),
            "python": platform.python_version(),
            "ami_id": self.config.get("cloud.ami_id"),
            "tools": {
                "terraform": self.config.get("host.tools.terraform.version"),
            },
        }
        (metadata_dir / "host.json").write_text(
            json.dumps(host_metadata, indent=2) + "\n", encoding="utf-8"
        )
        vendor_packages = (profile.get("vendor", {}) or {}).get("packages", [])
        vendor_metadata = [
            {"name": p.get("name"), "version": p.get("version"), "sha256": p.get("sha256")}
            for p in vendor_packages
        ]
        artifacts = collect_files(bundle_dir)
        return {
            "schema_version": 1,
            "build_id": record.build_id,
            "project": record.project,
            "device_codename": record.device_codename,
            "product_target": lunch,
            "android_release": self.config.get("android.release"),
            "android_tag": self.config.get("android.tag"),
            "manifest_revision": self.config.get("android.manifest_revision"),
            "projects": source_lock.get("projects", {}),
            "device_profile_hash": record.device_profile_hash,
            "effective_config_hash": record.effective_config_hash,
            "variant": record.variant,
            "profile": record.profile,
            "command": [lunch, record.variant],
            "release_signed": False,
            "host": host_metadata,
            "vendor": vendor_metadata,
            "artifacts": artifacts,
            "started_at": record.started_at,
            "finished_at": record.finished_at or utc_now(),
            "result": "success",
            "warnings": [],
        }

    def _write_manifest(self, bundle_dir: Path, manifest: dict[str, Any]) -> None:
        manifest_path = bundle_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        files = collect_files(bundle_dir)
        write_checksums(bundle_dir, files)

    def _allocate_build_id(self) -> str:
        assigned = os.environ.get("LITTLEOS_BUILD_ID")
        if assigned:
            return assigned
        for _ in range(50):
            candidate = new_id()
            if not self.ctx.state.build_path(candidate).exists():
                return candidate
        raise LittleOSError("INTERNAL_ERROR", "unable to allocate a unique build ID")

    def status(self, build_id: str | None = None) -> dict[str, Any]:
        if build_id is None:
            record = self.ctx.state.latest_build()
            if record is None:
                raise LittleOSError("BUILD_LOST", "no builds have been recorded")
        else:
            record = self.ctx.state.load_build(build_id)
        stale = int(self.config.get("build.heartbeat_stale_seconds", 180))
        age = None
        if record.heartbeat_epoch is not None:
            from datetime import datetime

            age = round(datetime.now(UTC).timestamp() - record.heartbeat_epoch, 1)
        status = record.status
        if record.mode == "remote" and status not in {
            "completed",
            "failed",
            "cancelled",
            "interrupted",
        }:
            from ..cloud.remote import RemoteRunner

            status = RemoteRunner(self.ctx).effective_status(record, stale)
        return {
            "build_id": record.build_id,
            "status": status,
            "phase": record.phase,
            "mode": record.mode,
            "heartbeat_age_seconds": age,
            "log_path": record.log_path,
            "record": record.to_dict(),
        }
