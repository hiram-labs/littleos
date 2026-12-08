"""Device and application command handlers."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..confirm import require_confirmation
from ..device.flash import FlashService
from ..device.service import DeviceService
from ..errors import LittleOSError
from ..util import validate_package
from .common import require_serial_or_config


def cmd_device_detect(ctx: Any) -> int:
    devices = [d.to_dict() for d in DeviceService(ctx).list_devices()]
    payload = {"devices": devices}
    if ctx.json_mode:
        ctx.emit(payload)
    else:
        if not devices:
            print("No devices detected.")
        for device in devices:
            print(
                f"{device['serial']}  {device['state']}  {device['transport']}  "
                f"{device['codename'] or '-'}  {device['note'] or ''}".rstrip()
            )
    return 0


def cmd_device_inspect(ctx: Any) -> int:
    serial = require_serial_or_config(ctx, getattr(ctx.args, "serial", None))
    service = DeviceService(ctx)
    info = service.get_device_info(service.select_serial(serial))
    ctx.emit(info, json.dumps(info, indent=2))
    return 0


def cmd_device_unlock(ctx: Any) -> int:
    serial = require_serial_or_config(ctx, getattr(ctx.args, "serial", None))
    result = FlashService(ctx).unlock(serial, confirm=getattr(ctx.args, "confirm", None))
    ctx.emit(result, f"Unlock command sent to {result['serial']}.")
    return 0


def cmd_device_flash(ctx: Any) -> int:
    serial = require_serial_or_config(ctx, getattr(ctx.args, "serial", None))
    result = FlashService(ctx).flash(
        ctx.args.build_id, serial, confirm=getattr(ctx.args, "confirm", None)
    )
    ctx.emit(result, f"Flashed {result['build_id']} to {result['serial']}.")
    return 0


def cmd_device_verify(ctx: Any) -> int:
    serial = require_serial_or_config(ctx, getattr(ctx.args, "serial", None))
    result = FlashService(ctx).verify(serial)
    ctx.emit(result, json.dumps(result, indent=2))
    return 0


def cmd_app_list(ctx: Any) -> int:
    serial = require_serial_or_config(ctx, getattr(ctx.args, "serial", None))
    service = DeviceService(ctx)
    selected = service.select_serial(serial)
    filter_text = getattr(ctx.args, "filter", None)
    if filter_text is None and getattr(ctx.args, "namespace", False):
        filter_text = ctx.config.get("apps.namespace")
    packages = service.list_packages(selected, filter_text)
    payload = {"serial": selected, "packages": packages}
    if ctx.json_mode:
        ctx.emit(payload)
    else:
        print("\n".join(packages))
    return 0


def _resolve_apk(ctx: Any, name: str) -> tuple[str, bool]:
    candidate = Path(name).expanduser()
    if candidate.suffix.lower() == ".apk":
        return str(candidate), False
    app_dir = ctx.root / "apps" / name
    manifest = app_dir / "app.json"
    if manifest.exists():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        apk = data.get("apk")
        if apk:
            path = Path(apk)
            return str(path if path.is_absolute() else app_dir / path), True
    for directory in ctx.config.get("device_manager.allowed_apk_directories", []):
        base = Path(directory)
        if not base.is_absolute():
            base = ctx.root / base
        direct = base / f"{name}.apk"
        if direct.exists():
            return str(direct), True
        matches = sorted(base.glob(f"*{name}*.apk"))
        if matches:
            return str(matches[0]), True
    raise LittleOSError(
        "PATH_NOT_ALLOWED",
        f"could not resolve an APK for {name!r}",
        next_action="pass an explicit .apk path under an allowed directory",
    )


def cmd_app_install(ctx: Any) -> int:
    serial = require_serial_or_config(ctx, getattr(ctx.args, "serial", None))
    service = DeviceService(ctx)
    selected = service.select_serial(serial)
    apk, trusted = _resolve_apk(ctx, ctx.args.name)
    result = service.install_apk(
        selected,
        apk,
        allow_path=trusted or bool(getattr(ctx.args, "allow_path", False)),
        reinstall=not getattr(ctx.args, "update", False),
    )
    ctx.emit(result, f"Installed {result['package']} {result['version']} on {selected}.")
    return 0


def cmd_app_update(ctx: Any) -> int:
    ctx.args.update = True
    return cmd_app_install(ctx)


def cmd_app_uninstall(ctx: Any) -> int:
    serial = require_serial_or_config(ctx, getattr(ctx.args, "serial", None))
    service = DeviceService(ctx)
    selected = service.select_serial(serial)
    package = validate_package(ctx.args.package)
    require_confirmation(
        ctx,
        phrase=f"uninstall {package} from {selected}",
        confirm=getattr(ctx.args, "confirm", None),
        interactive_only=True,
        preamble=f"Uninstall {package} from {selected}. App data will be removed.",
    )
    result = service.uninstall_package(selected, package)
    ctx.emit(result, f"Uninstalled {package} from {selected}.")
    return 0


def cmd_app_launch(ctx: Any) -> int:
    serial = require_serial_or_config(ctx, getattr(ctx.args, "serial", None))
    service = DeviceService(ctx)
    selected = service.select_serial(serial)
    result = service.launch_package(selected, validate_package(ctx.args.package))
    ctx.emit(result, f"Launched {result['package']} ({result['activity']}).")
    return 0


def cmd_app_stop(ctx: Any) -> int:
    serial = require_serial_or_config(ctx, getattr(ctx.args, "serial", None))
    service = DeviceService(ctx)
    selected = service.select_serial(serial)
    result = service.stop_package(selected, validate_package(ctx.args.package))
    ctx.emit(result, f"Stopped {result['package']}.")
    return 0


def cmd_app_logs(ctx: Any) -> int:
    serial = require_serial_or_config(ctx, getattr(ctx.args, "serial", None))
    service = DeviceService(ctx)
    selected = service.select_serial(serial)
    package = validate_package(ctx.args.package) if ctx.args.package else None
    try:
        for line in service.stream_logcat(selected, package=package):
            print(line)
    except KeyboardInterrupt:
        return 130
    return 0
