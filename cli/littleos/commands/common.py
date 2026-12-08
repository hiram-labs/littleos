"""Small helpers shared by command handlers."""
from __future__ import annotations

from typing import Any

from ..config import load_device_profile


def device_profile(ctx: Any) -> dict[str, Any]:
    if ctx.config.device_profile is not None:
        return ctx.config.device_profile
    _, profile = load_device_profile(
        ctx.config.root, str(ctx.config.get("device.profile"))
    )
    ctx.config.device_profile = profile
    return profile


def require_serial_or_config(ctx: Any, serial: str | None) -> str | None:
    return serial or ctx.config.get("device.serial")
