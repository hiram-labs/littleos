"""Artifact command handlers."""
from __future__ import annotations

import json
from typing import Any

from ..artifacts.service import ArtifactService
from ..confirm import require_confirmation
from ..util import validate_build_id


def cmd_artifacts_list(ctx: Any) -> int:
    entries = [
        {
            "build_id": entry.get("build_id"),
            "device": entry.get("device"),
            "android_release": entry.get("android_release"),
            "variant": entry.get("variant"),
            "created_at": entry.get("created_at"),
            "status": entry.get("status"),
            "s3_prefix": entry.get("s3_prefix"),
        }
        for entry in ArtifactService(ctx).list()
    ]
    payload = {"artifacts": entries}
    if ctx.json_mode:
        ctx.emit(payload)
    else:
        for entry in entries:
            print(
                f"{entry.get('build_id')}  {entry.get('device')}  "
                f"{entry.get('android_release')}  {entry.get('status')}  {entry.get('s3_prefix')}"
            )
    return 0


def cmd_artifacts_inspect(ctx: Any) -> int:
    result = ArtifactService(ctx).inspect(validate_build_id(ctx.args.build_id))
    ctx.emit(result, json.dumps(result, indent=2))
    return 0


def cmd_artifacts_publish(ctx: Any) -> int:
    result = ArtifactService(ctx).publish(validate_build_id(ctx.args.build_id))
    ctx.emit(result, f"Published {result['build_id']} to {result['prefix']}.")
    return 0


def cmd_artifacts_pull(ctx: Any) -> int:
    result = ArtifactService(ctx).pull(
        validate_build_id(ctx.args.build_id),
        force=bool(getattr(ctx.args, "force", False)),
    )
    ctx.emit(result, f"Pulled {result['build_id']} to {result['path']}.")
    return 0


def cmd_artifacts_verify(ctx: Any) -> int:
    result = ArtifactService(ctx).verify(validate_build_id(ctx.args.build_id))
    ctx.emit(result, f"Verified {result['build_id']} ({result['files']} files, {result['location']}).")
    return 0


def cmd_artifacts_delete(ctx: Any) -> int:
    build_id = validate_build_id(ctx.args.build_id)
    require_confirmation(
        ctx,
        phrase=f"delete {build_id}",
        confirm=getattr(ctx.args, "confirm", None),
        preamble=f"Deleting artifact build {build_id} (remote objects and local bundle).",
    )
    result = ArtifactService(ctx).delete(build_id)
    ctx.emit(result, f"Deleted {build_id} ({result['deleted_objects']} objects).")
    return 0


def cmd_artifacts_prune(ctx: Any) -> int:
    dry_run = bool(getattr(ctx.args, "dry_run", False))
    if not dry_run:
        retention = ctx.config.get("artifacts.retention_days")
        require_confirmation(
            ctx,
            phrase=f"prune artifacts older than {retention} days",
            confirm=getattr(ctx.args, "confirm", None),
            preamble=f"Retention is {retention} days.",
        )
    result = ArtifactService(ctx).prune(dry_run=dry_run)
    ctx.emit(result, f"Expired builds: {', '.join(result['expired']) or 'none'}")
    return 0
