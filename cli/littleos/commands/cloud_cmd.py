"""Cloud command handlers."""
from __future__ import annotations

import json
from typing import Any

from ..cloud.service import CloudService
from ..confirm import require_confirmation


def _service(ctx: Any) -> CloudService:
    return CloudService(ctx)


def cmd_cloud_bootstrap(ctx: Any) -> int:
    result = _service(ctx).bootstrap()
    ctx.emit(result, f"Terraform state backend ready: {result['bucket']}")
    return 0


def cmd_cloud_validate(ctx: Any) -> int:
    result = _service(ctx).validate()
    ctx.emit(result, json.dumps(result, indent=2))
    return 0


def cmd_cloud_plan(ctx: Any) -> int:
    result = _service(ctx).plan()
    if ctx.json_mode:
        ctx.emit(result)
    else:
        print(f"Plan saved: {result['plan_file']}")
        print(f"Changes: {result['changes']}")
    return 0


def cmd_cloud_up(ctx: Any) -> int:
    service = _service(ctx)
    planned = service.plan()
    cost = service.cost_summary()
    phrase = f"cloud up {ctx.config.get('cloud.environment')} {ctx.config.get('cloud.region')}"
    preamble = (
        "About to provision:\n"
        + json.dumps(cost, indent=2)
        + f"\nPlanned changes: {planned['changes']}"
    )
    require_confirmation(
        ctx,
        phrase=phrase,
        confirm=getattr(ctx.args, "confirm", None),
        preamble=preamble,
    )
    result = service.up()
    ctx.emit(result, f"Cloud environment ready: {result['outputs'].get('instance_id')}")
    return 0


def cmd_cloud_prepare(ctx: Any) -> int:
    result = _service(ctx).prepare()
    ctx.emit(result, f"Prepared cloud instance {result['instance_id']}.")
    return 0


def cmd_cloud_sync(ctx: Any) -> int:
    result = _service(ctx).sync_source()
    ctx.emit(result, f"Cloud source locked at {result['manifest_commit']}.")
    return 0


def cmd_cloud_status(ctx: Any) -> int:
    result = _service(ctx).status()
    if ctx.json_mode:
        ctx.emit(result)
    else:
        print(f"Environment: {result['environment']} ({result['region']})")
        print(f"Instance state: {result['instance_state']}")
        print(f"SSM ready: {result['ssm_ready']}")
        print(f"Active builds: {', '.join(result['active_build_units']) or 'none'}")
    return 0


def cmd_cloud_down(ctx: Any) -> int:
    stop_active = bool(getattr(ctx.args, "stop_active_build", False))
    if stop_active:
        require_confirmation(
            ctx,
            phrase=f"cloud down {ctx.config.get('cloud.environment')} stop active builds",
            confirm=getattr(ctx.args, "confirm", None),
            preamble="This will stop the instance even if a build unit is running.",
        )
    result = _service(ctx).down(stop_active_build=stop_active)
    ctx.emit(result, f"Cloud instance {result['instance_id']} {result['mode']} requested.")
    return 0


def cmd_cloud_destroy(ctx: Any) -> int:
    include_storage = bool(getattr(ctx.args, "include_storage", False))
    purge = bool(getattr(ctx.args, "purge", False))
    environment = ctx.config.get("cloud.environment")
    service = _service(ctx)
    if include_storage:
        phrase = f"cloud destroy {environment} including storage {service.artifact_bucket}"
    else:
        phrase = f"cloud destroy {environment}"
    require_confirmation(
        ctx,
        phrase=phrase,
        confirm=getattr(ctx.args, "confirm", None),
        preamble=(
            "Destroy will remove Terraform-managed compute."
            + (" Include storage and artifact bucket." if include_storage else " Storage is preserved.")
        ),
    )
    result = service.destroy(include_storage=include_storage, purge=purge)
    ctx.emit(result, f"Cloud destroy complete (include_storage={include_storage}).")
    if not ctx.json_mode:
        print(f"Terraform state bucket retained: {result['retained']['state_bucket']}")
        if not include_storage:
            print(f"Artifact bucket retained: {result['retained']['artifact_bucket']}")
    return 0


def cmd_cloud_recommend(ctx: Any) -> int:
    result = _service(ctx).recommend()
    ctx.emit(result, json.dumps(result, indent=2))
    return 0
