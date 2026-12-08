"""ADB/Fastboot executable adapter with argument arrays and typed errors."""
from __future__ import annotations

import subprocess
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from ..errors import LittleOSError
from ..executor import CommandResult, Executor
from ..util import validate_package, validate_serial


@dataclass
class Device:
    serial: str
    state: str
    transport: str = "usb"
    model: str | None = None
    product: str | None = None
    codename: str | None = None
    android_version: str | None = None
    fingerprint: str | None = None
    operable: bool = True
    note: str | None = None
    extra: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "serial": self.serial,
            "state": self.state,
            "transport": self.transport,
            "model": self.model,
            "product": self.product,
            "codename": self.codename,
            "android_version": self.android_version,
            "fingerprint": self.fingerprint,
            "operable": self.operable,
            "note": self.note,
        }


class AdbAdapter:
    def __init__(self, ctx: Any, *, executor: Executor | None = None) -> None:
        self.ctx = ctx
        self.executor = executor or ctx.executor
        self.adb_path = (
            ctx.config.get("device_manager.adb_path")
            or ctx.config.get("host.tools.adb.path")
            or "adb"
        )
        self.fastboot_path = (
            ctx.config.get("device_manager.fastboot_path")
            or ctx.config.get("host.tools.fastboot.path")
            or "fastboot"
        )
        self.allow_wireless = bool(ctx.config.get("device_manager.allow_wireless_adb", False))

    def _adb(self, args: list[str], *, timeout: float = 60, check: bool = False) -> CommandResult:
        return self.executor.run(
            [self.adb_path, *args],
            timeout=timeout,
            check=check,
            missing_code="ADB_COMMAND_FAILED",
            fail_code="ADB_COMMAND_FAILED",
        )

    def _fastboot(self, args: list[str], *, timeout: float = 120, check: bool = False) -> CommandResult:
        return self.executor.run(
            [self.fastboot_path, *args],
            timeout=timeout,
            check=check,
            missing_code="ADB_COMMAND_FAILED",
            fail_code="FLASH_FAILED",
        )

    def _transport(self, serial: str) -> str:
        return "wireless" if ":" in serial else "usb"

    def list_adb(self) -> list[Device]:
        result = self._adb(["devices", "-l"], timeout=30)
        if result.returncode != 0:
            raise LittleOSError(
                "ADB_COMMAND_FAILED",
                "adb devices failed",
                details=result.to_dict(),
            )
        devices: list[Device] = []
        for line in result.stdout.splitlines()[1:]:
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            serial, state = parts[0], parts[1]
            extra = {}
            for token in parts[2:]:
                if ":" in token:
                    key, _, value = token.partition(":")
                    extra[key] = value
            transport = self._transport(serial)
            operable = state == "device" and (transport == "usb" or self.allow_wireless)
            note = None
            if transport == "wireless" and not self.allow_wireless:
                note = "wireless-disallowed"
            elif state not in {"device"}:
                note = state
            devices.append(
                Device(
                    serial=serial,
                    state=state,
                    transport=transport,
                    model=extra.get("model"),
                    product=extra.get("product"),
                    codename=extra.get("device"),
                    operable=operable,
                    note=note,
                    extra=extra,
                )
            )
        return devices

    def list_fastboot(self) -> list[Device]:
        result = self._fastboot(["devices"], timeout=30)
        if result.returncode != 0:
            return []
        devices = []
        for line in result.stdout.splitlines():
            parts = line.split()
            if not parts:
                continue
            serial = parts[0]
            transport = self._transport(serial)
            devices.append(
                Device(
                    serial=serial,
                    state="fastboot",
                    transport=transport,
                    operable=transport == "usb" or self.allow_wireless,
                    note=None if transport == "usb" or self.allow_wireless else "wireless-disallowed",
                )
            )
        return devices

    def list_all(self) -> list[Device]:
        devices = {d.serial: d for d in self.list_adb()}
        for device in self.list_fastboot():
            if device.serial in devices:
                devices[device.serial].state = "fastboot"
            else:
                devices[device.serial] = device
        return list(devices.values())

    def enrich(self, device: Device) -> Device:
        if device.state != "device":
            return device
        props = self.get_props(device.serial)
        device.codename = props.get("ro.product.device") or device.codename
        device.product = props.get("ro.product.name") or device.product
        device.model = props.get("ro.product.model") or device.model
        device.android_version = props.get("ro.build.version.release")
        device.fingerprint = props.get("ro.build.fingerprint")
        return device

    def get_props(self, serial: str) -> dict[str, str]:
        validate_serial(serial)
        result = self._adb(["-s", serial, "shell", "getprop"], timeout=30)
        if result.returncode != 0:
            raise LittleOSError(
                "ADB_COMMAND_FAILED", f"failed to read properties from {serial}"
            )
        props: dict[str, str] = {}
        for line in result.stdout.splitlines():
            line = line.strip()
            if line.startswith("[") and "]" in line:
                key, _, rest = line[1:].partition("]: [")
                props[key] = rest[:-1] if rest.endswith("]") else rest
        return props

    def getprop(self, serial: str, prop: str) -> str | None:
        validate_serial(serial)
        result = self._adb(["-s", serial, "shell", "getprop", prop], timeout=30)
        value = result.stdout.strip()
        return value or None

    def shell(self, serial: str, args: list[str], *, timeout: float = 60) -> CommandResult:
        validate_serial(serial)
        return self._adb(["-s", serial, "shell", *args], timeout=timeout)

    def fastboot(self, serial: str, args: list[str], *, timeout: float = 300) -> CommandResult:
        validate_serial(serial)
        return self._fastboot(["-s", serial, *args], timeout=timeout)

    def install(self, serial: str, apk_path: str, *, reinstall: bool = True) -> CommandResult:
        validate_serial(serial)
        args = ["-s", serial, "install"]
        if reinstall:
            args.append("-r")
        args.append(apk_path)
        return self._adb(args, timeout=600)

    def uninstall(self, serial: str, package: str) -> CommandResult:
        validate_serial(serial)
        validate_package(package)
        return self._adb(["-s", serial, "uninstall", package], timeout=300)

    def package_version(self, serial: str, package: str) -> str | None:
        validate_package(package)
        result = self.shell(serial, ["dumpsys", "package", package], timeout=60)
        if result.returncode != 0:
            return None
        import re

        match = re.search(r"versionName=(\S+)", result.stdout)
        return match.group(1) if match else None

    def is_system_package(self, serial: str, package: str) -> bool:
        result = self.shell(serial, ["pm", "list", "packages", "-s"], timeout=60)
        return f"package:{package}" in result.stdout

    def stream_logcat(self, serial: str, *, package: str | None = None) -> Iterator[str]:
        validate_serial(serial)
        if package:
            validate_package(package)
        args = [self.adb_path, "-s", serial, "logcat", "-v", "threadtime"]
        if package:
            args += ["--pid", self._pid_for(serial, package)]
        process = subprocess.Popen(  # noqa: S603
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        assert process.stdout is not None
        try:
            for line in process.stdout:
                yield line.rstrip("\n")
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()

    def _pid_for(self, serial: str, package: str) -> str:
        result = self.shell(serial, ["pidof", package], timeout=30)
        pid = result.stdout.strip().split()[0] if result.stdout.strip() else ""
        if not pid:
            raise LittleOSError(
                "ADB_COMMAND_FAILED", f"no running process found for package {package}"
            )
        return pid
