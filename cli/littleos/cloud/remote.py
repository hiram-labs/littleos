"""Detached remote build protocol over SSM/systemd."""
from __future__ import annotations

import base64
import json
import shlex
from typing import Any, Protocol

from ..errors import LittleOSError
from ..logging import utc_now
from ..state import BuildRecord, classify_build, new_id
from ..util import canonical_hash, tail_text
from .aws import AwsCli

INSTANCE_SCRIPTS = "/opt/littleos/scripts/cloud"


class RemoteAdapter(Protocol):
    def start_build(self, build_id: str, request: dict[str, Any]) -> None: ...
    def status(self, build_id: str) -> dict[str, Any]: ...
    def read_log(self, build_id: str, offset: int, limit: int) -> dict[str, Any]: ...
    def terminate_build(self, build_id: str, *, kill: bool) -> None: ...
    def list_active_builds(self) -> list[str]: ...
    def idle_state(self) -> dict[str, Any]: ...
    def prepare(self, config_b64: str) -> None: ...


class SsmRemoteAdapter:
    def __init__(self, ctx: Any, *, aws: AwsCli | None = None, instance_id: str | None = None) -> None:
        self.ctx = ctx
        self.aws = aws or AwsCli(ctx)
        self._instance_id = instance_id

    def instance_id(self) -> str:
        if self._instance_id:
            return self._instance_id
        state = self.ctx.state.load_cloud_state() or {}
        instance_id = state.get("instance_id")
        if not instance_id:
            raise LittleOSError(
                "CLOUD_INSTANCE_NOT_READY",
                "no cloud instance is recorded; run 'littleos cloud up'",
            )
        return str(instance_id)

    def _call(self, command: str, *, timeout: int = 120) -> dict[str, Any]:
        details = self.aws.send_command(
            self.instance_id(),
            command,
            timeout_seconds=max(timeout, 60),
            poll_timeout=timeout,
        )
        status = details.get("Status")
        if status != "Success":
            stderr = str(details.get("StandardErrorContent") or "").strip()
            stdout = str(details.get("StandardOutputContent") or "").strip()
            command_id = details.get("CommandId")
            message = f"remote command failed ({status})"
            if command_id:
                message += f" [{command_id}]"
            if stderr:
                message += f": {stderr.splitlines()[-1]}"
            raise LittleOSError(
                "CLOUD_INSTANCE_NOT_READY",
                message,
                details={
                    "command_id": command_id,
                    "status": status,
                    "stderr_tail": tail_text(stderr),
                    "stdout_tail": tail_text(stdout),
                },
            )
        return details

    def start_build(self, build_id: str, request: dict[str, Any]) -> None:
        payload = base64.b64encode(json.dumps(request).encode("utf-8")).decode("ascii")
        command = f"bash {INSTANCE_SCRIPTS}/start_build.sh {shlex.quote(build_id)} {payload}"
        self._call(command, timeout=180)

    def status(self, build_id: str) -> dict[str, Any]:
        command = f"bash {INSTANCE_SCRIPTS}/status_build.sh {shlex.quote(build_id)}"
        details = self._call(command)
        raw = details.get("StandardOutputContent", "").strip()
        return json.loads(raw or "{}")

    def read_log(self, build_id: str, offset: int, limit: int) -> dict[str, Any]:
        command = (
            f"bash {INSTANCE_SCRIPTS}/read_log.sh {shlex.quote(build_id)} {offset} {limit}"
        )
        details = self._call(command)
        raw = details.get("StandardOutputContent", "").strip()
        payload = json.loads(raw or "{}")
        text = base64.b64decode(payload.get("data", "")).decode("utf-8", "replace")
        return {
            "text": text,
            "next_offset": int(payload.get("next_offset", offset)),
            "eof": bool(payload.get("eof", True)),
        }

    def terminate_build(self, build_id: str, *, kill: bool) -> None:
        flag = "kill" if kill else "term"
        command = f"bash {INSTANCE_SCRIPTS}/cancel_build.sh {shlex.quote(build_id)} {flag}"
        self._call(command, timeout=180)

    def list_active_builds(self) -> list[str]:
        details = self._call(f"bash {INSTANCE_SCRIPTS}/list_builds.sh")
        return [
            line.strip()
            for line in details.get("StandardOutputContent", "").splitlines()
            if line.strip()
        ]

    def idle_state(self) -> dict[str, Any]:
        details = self._call(f"bash {INSTANCE_SCRIPTS}/idle_state.sh")
        raw = details.get("StandardOutputContent", "").strip()
        return json.loads(raw or "{}")

    def prepare(self, config_b64: str) -> None:
        command = f"bash {INSTANCE_SCRIPTS}/prepare_instance.sh {config_b64}"
        self._call(command, timeout=3600)

    def exec_cli(self, args: list[str]) -> str:
        quoted = " ".join(shlex.quote(part) for part in args)
        command = (
            "env LITTLEOS_ROOT=/opt/littleos "
            "LITTLEOS_CONFIG=/etc/littleos/config-snapshot.json "
            f"/opt/littleos/.venv/bin/littleos {quoted}"
        )
        details = self._call(command, timeout=86400)
        return details.get("StandardOutputContent", "")

    def deploy_runner(self, command: str) -> None:
        self._call(f"bash -c {shlex.quote(command)}", timeout=7200)


class RemoteRunner:
    def __init__(self, ctx: Any, *, adapter: RemoteAdapter | None = None) -> None:
        self.ctx = ctx
        self.config = ctx.config
        self.adapter = adapter or SsmRemoteAdapter(ctx)

    def _unit_name(self, build_id: str) -> str:
        return f"littleos-build-{build_id}"

    def start_build(
        self,
        *,
        device_profile: dict[str, Any],
        lunch_target: str,
        jobs: int,
        detach: bool,
    ) -> dict[str, Any]:
        from ..source.service import SourceService

        source = SourceService(self.ctx)
        source_lock = self.ctx.state.load_source_lock()
        if source_lock is None:
            raise LittleOSError(
                "SOURCE_SYNC_FAILED",
                "no source lock exists; sync and lock the source before building",
            )
        build_id = new_id()
        log_path = self.ctx.state.build_log_path(build_id)
        record = BuildRecord(
            build_id=build_id,
            project=str(self.config.get("project.name")),
            mode="remote",
            status="queued",
            phase="starting",
            started_at=utc_now(),
            device_codename=str(device_profile.get("codename")),
            product_target=lunch_target,
            android_release=self.config.get("android.release"),
            variant=str(self.config.get("android.build_variant")),
            profile=self.config.profile_name,
            source_lock_hash=canonical_hash(source_lock),
            effective_config_hash=self.config.hash(),
            device_profile_hash=self.config.device_profile_hash(),
            log_path=str(log_path),
            remote={"unit": self._unit_name(build_id)},
        )
        record.heartbeat()
        self.ctx.state.save_build(record)
        self.ctx.state.update_state(last_build=record.to_dict())
        request = {
            "build_id": build_id,
            "lunch_target": lunch_target,
            "variant": str(self.config.get("android.build_variant")),
            "jobs": jobs,
            "profile": self.config.profile_name,
            "source_directory": str(source.source_dir),
            "out_directory": str(self.ctx.workspace / "out"),
            "device_codename": record.device_codename,
        }
        try:
            self.adapter.start_build(build_id, request)
        except LittleOSError:
            record.status = "failed"
            record.error_code = "CLOUD_INSTANCE_NOT_READY"
            record.finished_at = utc_now()
            self.ctx.state.save_build(record)
            raise
        record.status = "running"
        record.phase = "building"
        record.heartbeat()
        self.ctx.state.save_build(record)
        return {
            "build_id": build_id,
            "record": record.to_dict(),
            "detached": True,
            "unit": self._unit_name(build_id),
        }

    def effective_status(self, record: BuildRecord, stale_seconds: int) -> str:
        try:
            remote = self.adapter.status(record.build_id)
        except LittleOSError:
            return classify_build(record, unit_active=False, stale_seconds=stale_seconds)
        active = bool(remote.get("active"))
        remote_record = remote.get("record") or {}
        heartbeat = remote_record.get("heartbeat_epoch")
        if heartbeat is not None:
            record.heartbeat_epoch = float(heartbeat)
            record.heartbeat_at = remote_record.get("heartbeat_at")
        status = classify_build(
            record, unit_active=active, stale_seconds=stale_seconds
        )
        for field in ("status", "phase", "finished_at", "exit_code", "error_code"):
            if remote_record.get(field) is not None:
                setattr(record, field, remote_record[field])
        if status == "interrupted":
            record.status = "interrupted"
            record.error_code = "BUILD_LOST"
            record.error_message = "build unit is inactive or heartbeat is stale"
            record.finished_at = record.finished_at or utc_now()
        self.ctx.state.save_build(record)
        return status

    def logs(self, build_id: str, *, since_offset: int = 0) -> dict[str, Any]:
        chunk = int(self.config.get("build.log_chunk_bytes", 65536))
        return self.adapter.read_log(build_id, since_offset, chunk)

    def cancel(self, build_id: str) -> dict[str, Any]:
        record = self.ctx.state.load_build(build_id)
        if record.status in {"completed", "failed", "cancelled", "interrupted"}:
            return {"build_id": build_id, "status": record.status}
        grace = int(self.config.get("build.cancel_grace_seconds", 60))
        self.adapter.terminate_build(build_id, kill=False)
        import time

        time.sleep(min(grace, 60))
        try:
            remote = self.adapter.status(build_id)
            if remote.get("active"):
                self.adapter.terminate_build(build_id, kill=True)
        except LittleOSError:
            pass
        record.status = "cancelled"
        record.finished_at = utc_now()
        record.error_code = None
        self.ctx.state.save_build(record)
        return {"build_id": build_id, "status": "cancelled"}

    def publish(self, build_id: str) -> dict[str, Any]:
        exec_cli = getattr(self.adapter, "exec_cli", None)
        if exec_cli is None:
            raise LittleOSError(
                "ARTIFACT_INTEGRITY_FAILED",
                "remote adapter does not support remote publishing",
            )
        output = exec_cli(["artifacts", "publish", build_id, "--json"])
        return json.loads(output or "{}")

    def active_units(self) -> list[str]:
        return self.adapter.list_active_builds()

    def idle_state(self) -> dict[str, Any]:
        return self.adapter.idle_state()
