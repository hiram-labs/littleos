"""Device profile completeness gates shared by build and flash workflows."""
from __future__ import annotations

from typing import Any

from .errors import LittleOSError

_COMMON = [
    "name",
    "codename",
]

_BUILD_REQUIRED = [
    "build.lunch_target",
    "build.product",
    "sources.device_tree.url",
    "sources.device_tree.revision",
    "sources.device_tree.path",
    "sources.kernel.url",
    "sources.kernel.revision",
    "sources.kernel.path",
]

_FLASH_REQUIRED = [
    "firmware.required_version",
    "firmware.verification",
    "partitions.layout",
    "partitions.slots",
    "partitions.dynamic_partitions",
    "partitions.mappings",
    "verification.expected_fingerprint_pattern",
    "verification.expected_android_version",
]


def _lookup(data: dict[str, Any], path: str) -> Any:
    node: Any = data
    for part in path.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def _image_values(profile: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    for index, image in enumerate(profile.get("images", [])):
        if not image.get("name"):
            missing.append(f"images[{index}].name")
    return missing


def _vendor_values(profile: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    for index, package in enumerate(profile.get("vendor", {}).get("packages", [])):
        for field in ("url", "version", "sha256"):
            if not package.get(field):
                missing.append(f"vendor.packages[{index}].{field}")
    return missing


def _flash_values(profile: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    flash = profile.get("flash", {})
    if not flash.get("strategy"):
        missing.append("flash.strategy")
    steps = flash.get("steps", [])
    if not steps:
        missing.append("flash.steps")
    else:
        for index, step in enumerate(steps):
            if step.get("kind") in {"flash", "erase"} and not step.get("partition"):
                missing.append(f"flash.steps[{index}].partition")
            if step.get("kind") == "flash" and not step.get("image"):
                missing.append(f"flash.steps[{index}].image")
    if not profile.get("verification", {}).get("checks"):
        missing.append("verification.checks")
    unlock = profile.get("unlock", {})
    if unlock.get("enabled") and not unlock.get("command"):
        missing.append("unlock.command")
    factory = profile.get("factory_restore", {})
    if factory.get("available") and not factory.get("procedure"):
        missing.append("factory_restore.procedure")
    return missing


def missing_values(profile: dict[str, Any], *, purpose: str = "build") -> list[str]:
    if purpose not in {"build", "flash"}:
        raise ValueError(f"unknown device profile purpose: {purpose}")
    required = _COMMON + (_BUILD_REQUIRED if purpose == "build" else _FLASH_REQUIRED)
    missing = [path for path in required if _lookup(profile, path) in (None, "")]
    if purpose == "build":
        missing.extend(_image_values(profile))
        missing.extend(_vendor_values(profile))
    else:
        missing.extend(_flash_values(profile))
    return missing


def require_complete(profile: dict[str, Any], *, purpose: str) -> None:
    missing = missing_values(profile, purpose=purpose)
    if missing:
        raise LittleOSError(
            "DEVICE_PROFILE_INCOMPLETE",
            f"device profile is incomplete for {purpose}: missing {', '.join(missing)}",
            next_action=(
                "establish these values from authoritative device-specific sources "
                "and update the device profile"
            ),
            details={"missing": missing},
        )


def require_lunch_target(profile: dict[str, Any]) -> str:
    target = profile.get("build", {}).get("lunch_target")
    if not target:
        raise LittleOSError(
            "BUILD_TARGET_UNVERIFIED",
            "the lunch/product target is not established from a verified device profile",
            next_action="set build.lunch_target from authoritative device documentation",
        )
    return str(target)


def effective_lunch_target(profile: dict[str, Any], variant: str) -> str:
    target = require_lunch_target(profile)
    for candidate in ("userdebug", "eng", "user"):
        suffix = f"-{candidate}"
        if target.endswith(suffix):
            return f"{target[: -len(suffix)]}-{variant}"
    raise LittleOSError(
        "BUILD_TARGET_UNVERIFIED",
        f"lunch target {target} does not end with a build variant",
        next_action="set build.lunch_target to <product>-user, <product>-userdebug or <product>-eng",
    )
