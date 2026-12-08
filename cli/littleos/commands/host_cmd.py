"""Host command handlers."""
from __future__ import annotations

from typing import Any

from ..errors import LittleOSError
from ..host.service import HostService


def cmd_host_inspect(ctx: Any) -> int:
    info = HostService(ctx).inspect()
    ctx.emit(info, _format_inspect(info))
    return 0


def _format_inspect(info: dict[str, Any]) -> str:
    lines = [
        f"OS: {info['os']} ({info['architecture']})",
        f"CPUs: {info['cpu_count']}  RAM: {info['ram_gb']} GiB  Disk free: {info['disk_free_gb']} GiB",
        f"Python: {info['python']}",
        "Tools:",
    ]
    for name, tool in info["tools"].items():
        lines.append(f"  {name}: {tool['path'] or 'missing'} {tool['version'] or ''}".rstrip())
    return "\n".join(lines)


def cmd_host_prepare(ctx: Any) -> int:
    service = HostService(ctx)
    plan = service.plan_prepare()
    if getattr(ctx.args, "plan", False):
        ctx.emit(plan)
        return 0
    ctx.logger.info("Package plan: %s", ", ".join(plan["packages"]))
    result = service.prepare()
    ctx.emit(result, "Host preparation complete. A re-login may be required for USB group access.")
    return 0


def cmd_host_verify(ctx: Any) -> int:
    checks = HostService(ctx).verify()
    payload = {
        "checks": [
            {"id": c.id, "status": c.status, "reason": c.reason, "remediation": c.remediation}
            for c in checks
        ]
    }
    if ctx.json_mode:
        ctx.emit(payload)
    else:
        for check in checks:
            line = f"[{check.status}] {check.id}: {check.reason}"
            if check.remediation:
                line += f" -> {check.remediation}"
            print(line)
    return 4 if any(c.status == "FAIL" for c in checks) else 0


def cmd_host_cleanup(ctx: Any) -> int:
    scopes = [
        name
        for name in ("cache", "ccache", "out", "logs")
        if getattr(ctx.args, name, False)
    ]
    if not scopes:
        raise LittleOSError(
            "CONFIG_INVALID",
            "no cleanup scope selected",
            next_action="pass one or more of --cache --ccache --out --logs",
        )
    removed = HostService(ctx).cleanup(scopes)
    ctx.emit({"removed": removed}, "Removed:\n" + ("\n".join(removed) if removed else "nothing"))
    return 0
