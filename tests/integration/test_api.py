from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from littleos.device.adb import Device
from littleos.errors import LittleOSError
from littleos.state import StateStore
from littleos_device_api.main import create_app

TOKEN = "test-token"
ORIGIN = "http://127.0.0.1:5173"


class FakeConfig:
    def get(self, key: str, default=None):
        values = {
            "device_manager.host": "127.0.0.1",
            "device_manager.port": 8765,
            "device_manager.allowed_origin": ORIGIN,
            "device_manager.max_log_buffer_kb": 128,
        }
        return values.get(key, default)


class FakeDeviceService:
    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace

    def list_devices(self, enrich: bool = True):
        return [Device(serial="S1", state="device", codename="testdevice", operable=True)]

    def get_device_info(self, serial: str):
        return {"serial": serial, "state": "device", "properties": {"ro.product.device": "testdevice"}}

    def list_packages(self, serial: str, filter_text=None):
        return ["org.littleos.app"]

    def install_apk(self, serial: str, path: str, **kwargs):
        if path.endswith("bad.apk"):
            raise LittleOSError("PATH_NOT_ALLOWED", "not allowed")
        return {"serial": serial, "package": "org.littleos.app", "version": "1.0"}

    def uninstall_package(self, serial: str, package: str):
        return {"serial": serial, "package": package, "uninstalled": True}

    def launch_package(self, serial: str, package: str):
        return {"serial": serial, "package": package, "activity": "x/y"}

    def stop_package(self, serial: str, package: str):
        return {"serial": serial, "package": package, "stopped": True}

    def capture_screenshot(self, serial: str, destination: Path):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"\x89PNG\r\n")
        return destination

    def stream_logcat(self, serial: str, package=None):
        yield "line1"
        yield "line2"

    def reboot(self, serial: str, mode=None):
        return {"serial": serial, "mode": mode or "system", "rebooted": True}


@pytest.fixture
def client(repo):
    workspace = repo / "workspace"
    workspace.mkdir()
    ctx = SimpleNamespace(
        config=FakeConfig(),
        root=repo,
        workspace=workspace,
        state=StateStore(workspace),
        executor=None,
        logger=None,
        operation=None,
    )
    app = create_app(
        ctx=ctx,
        service=FakeDeviceService(workspace),
        config=FakeConfig(),
        token=TOKEN,
        allowed_hosts={"testserver"},
        allowed_origin=ORIGIN,
    )
    return TestClient(app)


def auth():
    return {"X-LittleOS-Token": TOKEN}


def test_health_is_open(client):
    assert client.get("/api/v1/health").status_code == 200


def test_token_required(client):
    assert client.get("/api/v1/devices").status_code == 401
    assert client.get("/api/v1/devices", headers=auth()).status_code == 200


def test_host_header_validation(client):
    response = client.get(
        "/api/v1/devices", headers={**auth(), "Host": "evil.example"}
    )
    assert response.status_code == 400


def test_origin_required_for_mutation(client):
    response = client.post(
        "/api/v1/devices/S1/packages/install",
        json={"path": "workspace/apps/app.apk"},
        headers=auth(),
    )
    assert response.status_code == 403
    response = client.post(
        "/api/v1/devices/S1/packages/install",
        json={"path": "workspace/apps/app.apk"},
        headers={**auth(), "Origin": ORIGIN},
    )
    assert response.status_code == 200


def test_install_rejects_path(client):
    response = client.post(
        "/api/v1/devices/S1/packages/install",
        json={"path": "bad.apk"},
        headers={**auth(), "Origin": ORIGIN},
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "PATH_NOT_ALLOWED"


def test_uninstall_confirmation_flow(client):
    response = client.post(
        "/api/v1/devices/S1/packages/uninstall",
        json={"package": "org.littleos.app"},
        headers={**auth(), "Origin": ORIGIN},
    )
    assert response.status_code == 400
    confirmation = client.post(
        "/api/v1/confirmations",
        json={"serial": "S1", "action": "uninstall", "target": "org.littleos.app"},
        headers={**auth(), "Origin": ORIGIN},
    )
    token_value = confirmation.json()["token"]
    response = client.post(
        "/api/v1/devices/S1/packages/uninstall",
        json={"package": "org.littleos.app", "confirmation_token": token_value},
        headers={**auth(), "Origin": ORIGIN},
    )
    assert response.status_code == 200


def test_reboot_confirmation_flow(client):
    confirmation = client.post(
        "/api/v1/confirmations",
        json={"serial": "S1", "action": "reboot"},
        headers={**auth(), "Origin": ORIGIN},
    )
    token_value = confirmation.json()["token"]
    response = client.post(
        "/api/v1/devices/S1/reboot",
        json={"confirmation_token": token_value},
        headers={**auth(), "Origin": ORIGIN},
    )
    assert response.status_code == 200


def test_screenshot_served_safely(client):
    response = client.post(
        "/api/v1/devices/S1/screenshot", headers={**auth(), "Origin": ORIGIN}
    )
    assert response.status_code == 200
    url = response.json()["url"]
    image = client.get(url, headers=auth())
    assert image.status_code == 200
    assert client.get("/api/v1/screenshots/not-a-valid-id", headers=auth()).status_code == 400
