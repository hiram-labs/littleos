"""Build command handlers."""
from __future__ import annotations

import json
import os
import signal
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..build.service import BuildService
from ..cloud.remote import RemoteRunner
from ..confirm import require_confirmation
from ..errors import LittleOSError
from ..state import TERMINAL_STATUSES
from ..util import validate_build_id


def cmd_build_run(ctx: Any) -> int:
    service = BuildService(ctx)
    plan = bool(getattr(ctx.args, "plan", False))
    mode = "remote" if getattr(ctx.args, "remote", False) else "local"
    result = service.build(
        mode=mode,
        jobs=getattr(ctx.args, "jobs", None),
        detach=bool(getattr(ctx.args, "detach", False)),
        plan=plan,
    )
    if plan:
        ctx.emit(result)
        return 0
    if mode == "remote":
        ctx.emit(
            result,
            f"Remote build {result['build_id']} started detached as {result['unit']}.",
        )
    else:
        record = result["record"]
        ctx.emit(
            result,
            f"Build {record['build_id']} completed: {record['outputs'].get('bundle')}",
        )
    return 0


def cmd_build_status(ctx: Any) -> int:
    result = BuildService(ctx).status(getattr(ctx.args, "build_id", None))
    if ctx.json_mode:
        ctx.emit(result)
    else:
        print(f"Build: {result['build_id']}")
        print(f"Status: {result['status']}  Phase: {result['phase']}")
        print(f"Mode: {result['mode']}  Heartbeat age: {result['heartbeat_age_seconds']}s")
        print(f"Log: {result['log_path']}")
    return 0


def cmd_build_logs(ctx: Any) -> int:
    build_id = validate_build_id(ctx.args.build_id)
    record = ctx.state.load_build(build_id)
    offset = int(getattr(ctx.args, "since_offset", 0) or 0)
    follow = bool(getattr(ctx.args, "follow", False))
    chunk = int(ctx.config.get("build.log_chunk_bytes", 65536))
    if record.mode == "remote":
        runner = RemoteRunner(ctx)
        while True:
            payload = runner.logs(build_id, since_offset=offset)
            if payload["text"]:
                print(payload["text"], end="")
            offset = payload["next_offset"]
            if not follow or payload["eof"]:
                break
            time.sleep(1)
        return 0
    path = Path(record.log_path)
    while True:
        text, offset, eof = _read_chunk(path, offset, chunk)
        if text:
            print(text, end="")
        if not follow or eof:
            break
        time.sleep(1)
    return 0


def cmd_build_attach(ctx: Any) -> int:
    ctx.args.follow = True
    return cmd_build_logs(ctx)


def _read_chunk(path: Path, offset: int, chunk: int) -> tuple[str, int, bool]:
    if not path.exists():
        return "", offset, True
    size = path.stat().st_size
    if offset >= size:
        return "", offset, True
    with path.open("rb") as handle:
        handle.seek(offset)
        data = handle.read(chunk)
    return data.decode("utf-8", "replace"), offset + len(data), offset + len(data) >= size


def cmd_build_cancel(ctx: Any) -> int:
    build_id = validate_build_id(ctx.args.build_id)
    record = ctx.state.load_build(build_id)
    if record.status in TERMINAL_STATUSES:
        ctx.emit({"build_id": build_id, "status": record.status}, f"Build is already {record.status}.")
        return 0
    if record.mode == "remote":
        result = RemoteRunner(ctx).cancel(build_id)
    else:
        pid = record.outputs.get("pid") if isinstance(record.outputs, dict) else None
        if isinstance(pid, int):
            for sig, wait in ((signal.SIGTERM, 5), (signal.SIGKILL, 0)):
                try:
                    os.kill(pid, sig)
                except OSError:
                    break
                if wait:
                    time.sleep(wait)
        record.status = "cancelled"
        record.finished_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        ctx.state.save_build(record)
        result = {"build_id": build_id, "status": "cancelled"}
    ctx.emit(result, f"Cancelled build {build_id}.")
    return 0


def cmd_build_clean(ctx: Any) -> int:
    scopes = [name for name in ("out", "ccache") if getattr(ctx.args, name, False)]
    if not scopes:
        raise LittleOSError(
            "CONFIG_INVALID",
            "build clean requires an explicit scope",
            next_action="pass --out, --ccache, or both",
        )
    targets = []
    if "out" in scopes:
        targets.append(ctx.workspace / "out")
    if "ccache" in scopes:
        ccache_dir = ctx.config.get("android.ccache.directory", "workspace/cache/ccache")
        path = Path(ccache_dir)
        targets.append(path if path.is_absolute() else ctx.root / path)
    phrase = "build clean " + " ".join(scopes)
    require_confirmation(
        ctx,
        phrase=phrase,
        confirm=getattr(ctx.args, "confirm", None),
        preamble="The following paths will be deleted:\n"
        + "\n".join(str(t) for t in targets),
    )
    import shutil

    removed = []
    for target in targets:
        if target.exists():
            shutil.rmtree(target)
            removed.append(str(target))
    ctx.emit({"removed": removed, "scopes": scopes}, "Removed:\n" + "\n".join(removed))
    return 0


def cmd_build_inspect(ctx: Any) -> int:
    service = BuildService(ctx)
    build_id = getattr(ctx.args, "build_id", None)
    result = service.status(build_id)
    record = result["record"]
    bundle = ctx.workspace / "artifacts" / record["build_id"]
    payload = {
        "build": record,
        "images": sorted(
            str(p.relative_to(bundle)) for p in (bundle / "images").glob("*")
        )
        if (bundle / "images").exists()
        else [],
        "manifest": None,
    }
    manifest_path = bundle / "manifest.json"
    if manifest_path.exists():
        payload["manifest"] = json.loads(manifest_path.read_text(encoding="utf-8"))
    if ctx.json_mode:
        ctx.emit(payload)
    else:
        print(json.dumps(payload, indent=2))
    return 0
