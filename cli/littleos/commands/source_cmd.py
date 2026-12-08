"""Source and vendor command handlers."""
from __future__ import annotations

from typing import Any

from ..source.service import SourceService, VendorService


def cmd_source_sync(ctx: Any) -> int:
    result = SourceService(ctx).sync(
        discard_local_changes=bool(getattr(ctx.args, "discard_local_changes", False)),
        plan=bool(getattr(ctx.args, "plan", False)),
    )
    if getattr(ctx.args, "plan", False):
        ctx.emit(result)
    else:
        ctx.emit(result, f"Source synced at {result['revision']}.")
    return 0


def cmd_source_status(ctx: Any) -> int:
    status = SourceService(ctx).status()
    if ctx.json_mode:
        ctx.emit(status)
    else:
        print(f"Initialised: {status['initialized']}")
        print(f"Manifest commit: {status['manifest_commit']}")
        print(f"Projects: {len(status['projects'])}")
        print(f"Dirty: {status['dirty']}")
        if status["drift"]:
            print(f"Drift: {', '.join(status['drift'])}")
    return 0


def cmd_source_verify(ctx: Any) -> int:
    result = SourceService(ctx).verify()
    ctx.emit(result, f"Source verification passed ({len(result['projects'])} projects).")
    return 0


def cmd_source_lock(ctx: Any) -> int:
    lock = SourceService(ctx).lock(allow_dirty=bool(getattr(ctx.args, "allow_dirty", False)))
    ctx.emit(lock, f"Source locked: {len(lock['projects'])} projects ({lock['manifest_commit']}).")
    return 0


def cmd_vendor_acquire(ctx: Any) -> int:
    result = VendorService(ctx).acquire()
    ctx.emit(result, f"Acquired {len(result['packages'])} vendor package(s).")
    return 0


def cmd_vendor_verify(ctx: Any) -> int:
    result = VendorService(ctx).verify()
    ctx.emit(result, f"Verified {len(result['packages'])} vendor package(s).")
    return 0
