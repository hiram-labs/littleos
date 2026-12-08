"""Global commands: install, init, config, doctor, plan, status, operations, locks."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import sys
from datetime import UTC, datetime
from typing import Any

from ..artifacts.service import ArtifactService
from ..cloud.aws import AwsCli
from ..config import load_config
from ..device.service import DeviceService
from ..errors import DOCTOR_FAIL_EXIT, CheckResult, LittleOSError
from ..host.service import HostService
from ..locks import clear_lock, list_locks
from ..paths import config_dir
from ..source.service import SourceService
from ..state import TERMINAL_STATUSES, utc_now
from .planning import build_plan


def cmd_install(ctx: Any) -> int:
    root = ctx.root
    venv_dir = root / ".venv"
    if getattr(ctx.args, "uninstall", False):
        if venv_dir.exists():
            shutil.rmtree(venv_dir)
        ctx.emit({"uninstalled": True, "venv": str(venv_dir)}, f"Removed {venv_dir}")
        return 0
    lock = root / "requirements" / "lock.txt"
    if not lock.exists():
        raise LittleOSError(
            "HOST_DEPENDENCY_MISSING",
            f"hashed lockfile not found: {lock}",
            next_action="regenerate requirements/lock.txt with hashed pins",
        )
    venv_python = venv_dir / "bin" / "python"
    if not venv_python.exists():
        ctx.executor.run(
            [sys.executable, "-m", "venv", str(venv_dir)],
            check=True,
            missing_code="HOST_DEPENDENCY_MISSING",
        )
    ctx.executor.run(
        [str(venv_python), "-m", "pip", "install", "--require-hashes", "-r", str(lock)],
        check=True,
        timeout=1800,
        fail_code="HOST_DEPENDENCY_MISSING",
    )
    ctx.executor.run(
        [str(venv_python), "-m", "pip", "install", "--no-deps", "-e", str(root)],
        check=True,
        timeout=600,
        fail_code="HOST_DEPENDENCY_MISSING",
    )
    entrypoint = venv_dir / "bin" / "littleos"
    if not entrypoint.exists():
        raise LittleOSError(
            "HOST_DEPENDENCY_MISSING", f"expected entrypoint was not created: {entrypoint}"
        )
    return 0


def cmd_init(ctx: Any) -> int:
    force = bool(getattr(ctx.args, "force", False))
    root = ctx.root
    workspace = ctx.workspace
    created: list[str] = []
    backups: list[str] = []
    for name in ("android", "vendor", "out", "artifacts", "cache", "logs", "state", "terraform"):
        path = workspace / name
        if not path.exists():
            path.mkdir(parents=True, exist_ok=True)
            created.append(str(path))
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    device_profile = str(ctx.config.get("device.profile") or "device")
    targets = [
        (config_dir(root) / "project.example.json", config_dir(root) / "project.json"),
        (
            config_dir(root) / "devices" / "device.example.json",
            config_dir(root) / "devices" / f"{device_profile}.json",
        ),
    ]
    for source, destination in targets:
        if destination.exists():
            if not force:
                continue
            backup = destination.with_name(f"{destination.name}.bak-{stamp}")
            shutil.copy2(destination, backup)
            backups.append(str(backup))
        shutil.copy2(source, destination)
        created.append(str(destination))
    ctx.state.init_state(str(ctx.config.get("project.name")))
    payload = {"created": created, "backups": backups, "workspace": str(workspace)}
    ctx.emit(payload, "Initialised LittleOS project:\n" + "\n".join(created))
    return 0


def cmd_config_validate(ctx: Any) -> int:
    load_config(
        root=ctx.root,
        config_path=getattr(ctx.args, "config", None),
        profile=getattr(ctx.args, "profile", None),
    )
    ctx.emit({"valid": True}, "Configuration is valid.")
    return 0


def cmd_config_show(ctx: Any) -> int:
    payload = {"config": ctx.config.redacted(), "layers": ctx.config.layers}
    ctx.emit(payload, json.dumps(payload["config"], indent=2))
    return 0


def cmd_config_explain(ctx: Any) -> int:
    key = ctx.args.key
    from ..logging import redact

    value, layer = ctx.config.explain(key)
    payload = {"key": key, "value": redact(value, key.split(".")[-1]), "layer": layer}
    ctx.emit(payload, f"{key} = {json.dumps(payload['value'])} (layer: {layer or 'unset'})")
    return 0


def cmd_doctor(ctx: Any) -> int:
    checks: list[CheckResult] = []
    try:
        checks.append(CheckResult("config.schema", "PASS", "configuration validated"))
    except LittleOSError as exc:
        checks.append(CheckResult("config.schema", "FAIL", exc.message, exc.next_action))

    host = HostService(ctx)
    try:
        checks.extend(host.verify())
    except LittleOSError as exc:
        checks.append(CheckResult("host", "FAIL", exc.message, exc.next_action))

    try:
        source = SourceService(ctx)
        if source.is_initialized():
            status = source.status()
            checks.append(
                CheckResult(
                    "source",
                    "PASS" if not status["dirty"] else "WARN",
                    f"manifest {status['manifest_commit'] or 'unknown'}; dirty={status['dirty']}",
                    None if not status["dirty"] else "commit or stash local changes",
                )
            )
        else:
            checks.append(CheckResult("source", "SKIP", "source is not synced"))
    except LittleOSError as exc:
        checks.append(CheckResult("source", "WARN", exc.message, exc.next_action))

    if ctx.config.get("cloud.enabled", False):
        aws = AwsCli(ctx)
        try:
            identity = aws.identity()
            checks.append(
                CheckResult("cloud.identity", "PASS", str(identity.get("Arn", "authenticated")))
            )
            instance_type = ctx.config.get("cloud.instance_type")
            if instance_type:
                quota = aws.vcpu_quota()
                needed = aws.instance_vcpus(str(instance_type))
                quota_status = "PASS" if needed <= quota else "FAIL"
                checks.append(
                    CheckResult(
                        "cloud.vcpu_quota",
                        quota_status,
                        f"needs {needed} vCPUs, quota {quota}",
                        None if quota_status == "PASS" else "request a vCPU quota increase",
                    )
                )
            else:
                checks.append(CheckResult("cloud.instance", "SKIP", "instance_type not configured"))
        except LittleOSError as exc:
            checks.append(CheckResult("cloud.identity", "FAIL", exc.message, exc.next_action))
    else:
        checks.append(CheckResult("cloud", "SKIP", "cloud is disabled"))

    try:
        devices = DeviceService(ctx).list_devices()
        if devices:
            checks.append(
                CheckResult(
                    "device",
                    "PASS",
                    f"{len(devices)} device(s): {', '.join(d.serial for d in devices)}",
                )
            )
        else:
            checks.append(CheckResult("device", "SKIP", "no device connected"))
    except LittleOSError as exc:
        checks.append(CheckResult("device", "SKIP", exc.message))

    summary = {"pass": 0, "warn": 0, "fail": 0, "skip": 0}
    for check in checks:
        summary[check.status.lower()] += 1
    payload = {
        "checks": [
            {"id": c.id, "status": c.status, "reason": c.reason, "remediation": c.remediation}
            for c in checks
        ],
        "summary": summary,
    }
    if ctx.json_mode:
        ctx.emit(payload)
    else:
        for check in checks:
            line = f"[{check.status}] {check.id}: {check.reason}"
            if check.remediation:
                line += f" -> {check.remediation}"
            print(line)
        print(
            f"Summary: {summary['pass']} pass, {summary['warn']} warn, "
            f"{summary['fail']} fail, {summary['skip']} skip"
        )
    return DOCTOR_FAIL_EXIT if summary["fail"] else 0


def cmd_plan(ctx: Any) -> int:
    target = list(getattr(ctx.args, "target", []) or [])
    if not target:
        raise LittleOSError("CONFIG_INVALID", "plan requires a command path, e.g. 'littleos plan build'")
    plan = build_plan(ctx, target)
    if ctx.json_mode:
        ctx.emit(plan)
    else:
        print(f"Plan for: {plan['command']}")
        for action in plan["actions"]:
            marker = "MUTATES" if action["mutates"] else "read-only"
            print(f"  - {action['id']} [{marker}] {action['description']}")
            if action.get("confirm_phrase"):
                print(f"      confirm phrase: {action['confirm_phrase']}")
    return 0


def cmd_status(ctx: Any) -> int:
    state: dict[str, Any] | None = None
    try:
        state = ctx.state.load_state()
    except LittleOSError:
        state = None
    source = None
    try:
        source = SourceService(ctx).status()
    except LittleOSError:
        source = {"initialized": False}
    builds = [b.to_dict() for b in ctx.state.list_builds()[:5]]
    cloud = ctx.state.load_cloud_state()
    devices: list[dict[str, Any]] = []
    try:
        devices = [d.to_dict() for d in DeviceService(ctx).list_devices(enrich=False)]
    except LittleOSError:
        devices = []
    artifacts: list[dict[str, Any]] = []
    try:
        artifacts = ArtifactService(ctx).list()[:5]
    except LittleOSError:
        artifacts = []
    payload = {
        "workspace": str(ctx.workspace),
        "initialised": state is not None,
        "source": source,
        "builds": builds,
        "artifacts": artifacts,
        "cloud": cloud,
        "devices": devices,
    }
    if ctx.json_mode:
        ctx.emit(payload)
    else:
        print(f"Workspace: {payload['workspace']}")
        print(f"Source initialised: {source.get('initialized')}")
        print(f"Recent builds: {len(builds)}")
        print(f"Cloud instance: {(cloud or {}).get('instance_id', 'none')}")
        print(f"Devices: {', '.join(d['serial'] for d in devices) or 'none'}")
    return 0


def cmd_operations_list(ctx: Any) -> int:
    operations = ctx.state.list_operations()
    payload = {
        "operations": [
            {
                "id": op.id,
                "command": op.command,
                "status": op.status,
                "started_at": op.started_at,
                "finished_at": op.finished_at,
            }
            for op in operations
        ]
    }
    if ctx.json_mode:
        ctx.emit(payload)
    else:
        for op in operations:
            print(f"{op.id}  {op.status:<12} {op.command}")
    return 0


def cmd_operations_show(ctx: Any) -> int:
    op = ctx.state.load_operation(ctx.args.operation_id)
    payload = {"operation": op.to_dict(), "log_path": op.log_path}
    ctx.emit(payload, json.dumps(op.to_dict(), indent=2))
    return 0


def cmd_operations_resume(ctx: Any) -> int:
    op = ctx.state.load_operation(ctx.args.operation_id)
    if not op.resumable:
        raise LittleOSError(
            "OPERATION_NOT_RESUMABLE",
            f"operation {op.id} is not marked resumable",
            next_action="rerun the original command; it is idempotent where documented",
        )
    raise LittleOSError(
        "OPERATION_NOT_RESUMABLE",
        "no checkpointed resume implementation is available for this operation",
    )


def cmd_operations_cancel(ctx: Any) -> int:
    op = ctx.state.load_operation(ctx.args.operation_id)
    if op.status in TERMINAL_STATUSES:
        ctx.emit({"operation": op.to_dict()}, f"Operation {op.id} is already {op.status}.")
        return 0
    pid = op.inputs.get("pid") if isinstance(op.inputs, dict) else None
    if isinstance(pid, int):
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)
    op.status = "cancelled"
    op.finished_at = utc_now()
    ctx.state.save_operation(op)
    ctx.emit({"operation": op.to_dict()}, f"Cancelled operation {op.id}.")
    return 0


def cmd_locks_list(ctx: Any) -> int:
    holders = [holder.to_dict() for holder in list_locks(ctx.workspace)]
    if ctx.json_mode:
        ctx.emit({"locks": holders})
    else:
        for holder in holders:
            alive = "alive" if holder.get("pid") and _pid_alive(holder["pid"]) else "stale"
            print(f"{holder['name']}: operation={holder['operation_id']} pid={holder['pid']} ({alive})")
    return 0


def cmd_locks_clear(ctx: Any) -> int:
    clear_lock(ctx.workspace, ctx.args.name)
    ctx.emit({"cleared": ctx.args.name}, f"Cleared lock {ctx.args.name}.")
    return 0


def _pid_alive(pid: int) -> bool:
    from ..locks import pid_alive

    return pid_alive(pid)
