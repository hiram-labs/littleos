"""Shared typed device service used by the CLI and Device Manager API."""
from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..errors import LittleOSError
from ..locks import device_lock
from ..util import resolve_allowed_path, validate_package
from .adb import AdbAdapter, Device


class DeviceService:
    def __init__(self, ctx: Any, *, adapter: AdbAdapter | None = None) -> None:
        self.ctx = ctx
        self.adapter = adapter or AdbAdapter(ctx)
        self.allow_wireless = bool(ctx.config.get("device_manager.allow_wireless_adb", False))

    @contextmanager
    def _locked(self, serial: str) -> Iterator[None]:
        operation_id = self.ctx.operation.id if self.ctx.operation else None
        with device_lock(self.ctx.workspace, serial, operation_id):
            yield

    def list_devices(self, *, enrich: bool = True) -> list[Device]:
        devices = self.adapter.list_all()
        if enrich:
            for device in devices:
                if device.state == "device" and device.operable:
                    try:
                        self.adapter.enrich(device)
                    except LittleOSError:
                        device.operable = False
                        device.note = "properties-unavailable"
        return devices

    def _resolve(self, serial: str | None) -> Device:
        devices = self.list_devices()
        operable = [d for d in devices if d.operable]
        if serial:
            for device in devices:
                if device.serial == serial:
                    if not device.operable:
                        note = device.note or device.state
                        raise LittleOSError(
                            "DEVICE_NOT_FOUND",
                            f"device {serial} is not operable ({note})",
                        )
                    return device
            raise LittleOSError("DEVICE_NOT_FOUND", f"device {serial} is not connected")
        if not operable:
            raise LittleOSError(
                "DEVICE_NOT_FOUND",
                "no operable device is connected",
                next_action="connect a device over USB and verify 'adb devices'",
            )
        if len(operable) > 1:
            raise LittleOSError(
                "MULTIPLE_DEVICES",
                f"multiple devices are connected: {', '.join(d.serial for d in operable)}",
                next_action="select a device with --serial",
            )
        return operable[0]

    def select_serial(self, serial: str | None = None) -> str:
        return self._resolve(serial).serial

    def get_device_info(self, serial: str) -> dict[str, Any]:
        device = self._resolve(serial)
        info = device.to_dict()
        if device.state == "device":
            props = self.adapter.get_props(serial)
            info["properties"] = props
            info["battery"] = self.get_battery(serial)
            info["storage"] = self.get_storage(serial)
            info["display"] = self.get_display(serial)
            info["packages"] = self.list_packages(serial)
            info["bootloader"] = {
                "unlocked": props.get("ro.boot.flash.locked") == "0",
                "verified_boot_state": props.get("ro.boot.verifiedbootstate"),
            }
        return info

    def get_display(self, serial: str) -> dict[str, str]:
        result: dict[str, str] = {}
        for key, args in (("size", ["wm", "size"]), ("density", ["wm", "density"])):
            response = self.adapter.shell(serial, args, timeout=30)
            if response.returncode == 0:
                result[key] = response.stdout.strip()
        return result

    def get_device_properties(self, serial: str) -> dict[str, str]:
        self._resolve(serial)
        return self.adapter.get_props(serial)

    def get_battery(self, serial: str) -> dict[str, Any]:
        self._resolve(serial)
        result = self.adapter.shell(serial, ["dumpsys", "battery"], timeout=30)
        data: dict[str, Any] = {}
        for line in result.stdout.splitlines():
            line = line.strip()
            if ":" in line:
                key, _, value = line.partition(":")
                key, value = key.strip(), value.strip()
                if key:
                    data[key] = int(value) if value.isdigit() else value
        return data

    def get_storage(self, serial: str) -> dict[str, Any]:
        self._resolve(serial)
        result = self.adapter.shell(serial, ["df", "-k", "/data"], timeout=30)
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        if len(lines) < 2:
            return {}
        header = lines[0].split()
        values = lines[-1].split()
        return dict(zip(header, values, strict=False))

    def list_packages(self, serial: str, filter_text: str | None = None) -> list[str]:
        self._resolve(serial)
        result = self.adapter.shell(serial, ["pm", "list", "packages"], timeout=60)
        packages = []
        for line in result.stdout.splitlines():
            if line.startswith("package:"):
                package = line.split(":", 1)[1].strip()
                if filter_text is None or filter_text in package:
                    packages.append(package)
        return sorted(packages)

    def install_apk(
        self,
        serial: str,
        path: str,
        *,
        allow_path: bool = False,
        reinstall: bool = True,
    ) -> dict[str, Any]:
        device = self._resolve(serial)
        serial = device.serial
        if allow_path:
            apk = Path(path).expanduser().resolve()
            if not apk.exists():
                raise LittleOSError("PATH_NOT_ALLOWED", f"APK not found: {path}")
        else:
            apk = resolve_allowed_path(
                path,
                self.ctx.config.get("device_manager.allowed_apk_directories", []),
                root=self.ctx.root,
            )
        if apk.suffix.lower() != ".apk":
            raise LittleOSError("PATH_NOT_ALLOWED", f"not an APK file: {apk}")
        before = set(self.list_packages(serial))
        with self._locked(serial):
            result = self.adapter.install(serial, str(apk), reinstall=reinstall)
        if result.returncode != 0 or "Success" not in (result.stdout + result.stderr):
            raise LittleOSError(
                "ADB_COMMAND_FAILED",
                f"APK install failed: {(result.stderr or result.stdout).strip().splitlines()[-1:] or ['unknown error']}",
                details=result.to_dict(),
            )
        package = self._apk_package(apk)
        if package is None:
            new_packages = set(self.list_packages(serial)) - before
            if len(new_packages) == 1:
                package = new_packages.pop()
        if package is None:
            raise LittleOSError(
                "ADB_COMMAND_FAILED",
                "APK installed but its package name could not be determined; install aapt or apkanalyzer",
            )
        version = self.adapter.package_version(serial, package)
        if version is None:
            raise LittleOSError(
                "ADB_COMMAND_FAILED",
                f"APK installed but version for {package} could not be verified",
            )
        return {"serial": serial, "package": package, "version": version, "path": str(apk)}

    def _apk_package(self, apk: Path) -> str | None:
        candidates = [
            (["aapt", "dump", "badging", str(apk)], r"package: name='([^']+)'"),
            (["aapt2", "dump", "packagename", str(apk)], r"^([A-Za-z0-9_.]+)$"),
            (["apkanalyzer", "manifest", "application-id", str(apk)], r"^([A-Za-z0-9_.]+)$"),
        ]
        for args, pattern in candidates:
            if self.adapter.executor.which(args[0]) is None:
                continue
            try:
                result = self.adapter.executor.run(args, timeout=60)
            except LittleOSError:
                continue
            if result.returncode != 0:
                continue
            match = re.search(pattern, result.stdout, re.MULTILINE)
            if match:
                return match.group(1)
        return None

    def uninstall_package(self, serial: str, package: str) -> dict[str, Any]:
        device = self._resolve(serial)
        serial = device.serial
        validate_package(package)
        protected = set(self.ctx.config.get("apps.protected_packages", []))
        if package in protected:
            raise LittleOSError(
                "ADB_COMMAND_FAILED", f"package {package} is protected and cannot be uninstalled"
            )
        if self.adapter.is_system_package(serial, package):
            raise LittleOSError(
                "ADB_COMMAND_FAILED", f"package {package} is a system package and cannot be uninstalled"
            )
        with self._locked(serial):
            result = self.adapter.uninstall(serial, package)
        if result.returncode != 0 or "Success" not in (result.stdout + result.stderr):
            raise LittleOSError(
                "ADB_COMMAND_FAILED",
                f"failed to uninstall {package}",
                details=result.to_dict(),
            )
        return {"serial": serial, "package": package, "uninstalled": True}

    def launch_package(self, serial: str, package: str) -> dict[str, Any]:
        device = self._resolve(serial)
        serial = device.serial
        validate_package(package)
        resolved = self.adapter.shell(
            serial,
            ["cmd", "package", "resolve-activity", "--brief", package],
            timeout=30,
        )
        activity = None
        for line in reversed(resolved.stdout.splitlines()):
            line = line.strip()
            if "/" in line and not line.startswith("priority"):
                activity = line
                break
        if not activity:
            raise LittleOSError(
                "ADB_COMMAND_FAILED", f"no launchable activity found for {package}"
            )
        with self._locked(serial):
            result = self.adapter.shell(serial, ["am", "start", "-n", activity], timeout=30)
        if result.returncode != 0 or "Error" in result.stdout:
            raise LittleOSError(
                "ADB_COMMAND_FAILED", f"failed to launch {package}", details=result.to_dict()
            )
        return {"serial": serial, "package": package, "activity": activity}

    def stop_package(self, serial: str, package: str) -> dict[str, Any]:
        device = self._resolve(serial)
        serial = device.serial
        validate_package(package)
        with self._locked(serial):
            result = self.adapter.shell(serial, ["am", "force-stop", package], timeout=30)
        if result.returncode != 0:
            raise LittleOSError(
                "ADB_COMMAND_FAILED", f"failed to stop {package}", details=result.to_dict()
            )
        return {"serial": serial, "package": package, "stopped": True}

    def capture_screenshot(self, serial: str, destination: Path) -> Path:
        device = self._resolve(serial)
        serial = device.serial
        destination.parent.mkdir(parents=True, exist_ok=True)
        remote = f"/data/local/tmp/littleos-{serial.replace(':', '_')}.png"
        try:
            self.adapter.shell(serial, ["screencap", "-p", remote], timeout=60)
            result = self.adapter.executor.run(
                [self.adapter.adb_path, "-s", serial, "pull", remote, str(destination)],
                timeout=120,
                missing_code="ADB_COMMAND_FAILED",
                fail_code="ADB_COMMAND_FAILED",
            )
            if result.returncode != 0:
                raise LittleOSError("ADB_COMMAND_FAILED", "screenshot pull failed")
        finally:
            self.adapter.shell(serial, ["rm", "-f", remote], timeout=30)
        return destination

    def stream_logcat(self, serial: str, *, package: str | None = None) -> Iterator[str]:
        device = self._resolve(serial)
        return self.adapter.stream_logcat(device.serial, package=package)

    def reboot(self, serial: str, mode: str | None = None) -> dict[str, Any]:
        device = self._resolve(serial)
        serial = device.serial
        args = ["-s", serial, "reboot"]
        if mode:
            args.append(mode)
        with self._locked(serial):
            result = self.adapter.executor.run(
                [self.adapter.adb_path, *args],
                timeout=120,
                missing_code="ADB_COMMAND_FAILED",
                fail_code="ADB_COMMAND_FAILED",
            )
        if result.returncode != 0:
            raise LittleOSError(
                "ADB_COMMAND_FAILED", f"reboot failed for {serial}", details=result.to_dict()
            )
        return {"serial": serial, "mode": mode or "system", "rebooted": True}
