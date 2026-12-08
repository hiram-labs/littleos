from __future__ import annotations

import pytest
from littleos.device.adb import Device
from littleos.device.flash import FlashService
from littleos.device.service import DeviceService
from littleos.errors import LittleOSError
from littleos.executor import CommandResult

from tests.conftest import make_ctx, write_project


class FakeAdapter:
    def __init__(self, devices, *, system_packages=()):
        self.devices = devices
        self.system_packages = set(system_packages)
        self.calls: list[list[str]] = []

    def list_all(self):
        return self.devices

    def enrich(self, device):
        return device

    def get_props(self, serial):
        return {"ro.product.device": "testdevice"}

    def shell(self, serial, args, timeout=60):
        self.calls.append([serial, *args])
        return CommandResult([serial, *args], 0, "")

    def is_system_package(self, serial, package):
        return package in self.system_packages

    def uninstall(self, serial, package):
        self.calls.append(["uninstall", serial, package])
        return CommandResult([], 0, "Success")

    def install(self, serial, path, reinstall=True):
        return CommandResult([], 0, "Success")

    def package_version(self, serial, package):
        return "1.0"


def test_multiple_devices_require_serial(repo):
    ctx = make_ctx(repo)
    adapter = FakeAdapter(
        [
            Device(serial="A", state="device", operable=True, codename="testdevice"),
            Device(serial="B", state="device", operable=True, codename="testdevice"),
        ]
    )
    service = DeviceService(ctx, adapter=adapter)
    with pytest.raises(LittleOSError) as exc:
        service.select_serial(None)
    assert exc.value.code == "MULTIPLE_DEVICES"
    assert service.select_serial("B") == "B"


def test_single_device_selected(repo):
    ctx = make_ctx(repo)
    adapter = FakeAdapter([Device(serial="A", state="device", operable=True)])
    assert DeviceService(ctx, adapter=adapter).select_serial(None) == "A"


def test_missing_device(repo):
    ctx = make_ctx(repo)
    adapter = FakeAdapter([Device(serial="A", state="device", operable=False, note="wireless-disallowed")])
    service = DeviceService(ctx, adapter=adapter)
    with pytest.raises(LittleOSError) as exc:
        service.select_serial(None)
    assert exc.value.code == "DEVICE_NOT_FOUND"


def test_uninstall_refuses_system_and_protected(repo):
    ctx = make_ctx(repo)
    adapter = FakeAdapter(
        [Device(serial="A", state="device", operable=True)],
        system_packages={"com.system.app"},
    )
    service = DeviceService(ctx, adapter=adapter)
    with pytest.raises(LittleOSError):
        service.uninstall_package("A", "com.system.app")

    write_project(repo, {"apps": {"protected_packages": ["org.littleos.keep"]}})
    ctx2 = make_ctx(repo)
    adapter2 = FakeAdapter([Device(serial="A", state="device", operable=True)])
    service2 = DeviceService(ctx2, adapter=adapter2)
    with pytest.raises(LittleOSError):
        service2.uninstall_package("A", "org.littleos.keep")


def test_flash_blocked_for_incomplete_profile(repo):
    ctx = make_ctx(repo)
    with pytest.raises(LittleOSError) as exc:
        FlashService(ctx).plan("20260101T000000Z-abcdef12", "SERIAL")
    assert exc.value.code == "DEVICE_PROFILE_INCOMPLETE"
