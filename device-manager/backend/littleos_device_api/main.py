"""FastAPI Device Manager backend over the shared LittleOS device service."""
from __future__ import annotations

import base64
import os
import re
import secrets
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__

_SCREENSHOT_RE = re.compile(r"^[0-9a-f]{32}$")


def _bootstrap_root() -> Path:
    root = os.environ.get("LITTLEOS_ROOT")
    if root:
        return Path(root)
    return Path(__file__).resolve().parents[3]


def _load_littleos(root: Path) -> Any:
    cli = str(root / "cli")
    if cli not in sys.path:
        sys.path.insert(0, cli)
    from littleos.config import load_config  # noqa: PLC0415

    return load_config(
        root=root,
        config_path=os.environ.get("LITTLEOS_CONFIG") or None,
        validate=True,
    )


class ConfirmationStore:
    def __init__(self) -> None:
        self._tokens: dict[str, dict[str, Any]] = {}

    def issue(self, serial: str, action: str, target: str | None) -> str:
        token = secrets.token_hex(16)
        self._tokens[token] = {
            "serial": serial,
            "action": action,
            "target": target,
            "expires": time.time() + 120,
        }
        return token

    def consume(self, token: str, *, serial: str, action: str, target: str | None) -> None:
        entry = self._tokens.pop(token, None)
        if not entry:
            raise HTTPException(status_code=400, detail="invalid confirmation token")
        if entry["expires"] < time.time():
            raise HTTPException(status_code=400, detail="confirmation token expired")
        if entry["serial"] != serial or entry["action"] != action:
            raise HTTPException(status_code=400, detail="confirmation token does not match")
        if target is not None and entry["target"] != target:
            raise HTTPException(status_code=400, detail="confirmation token target mismatch")


def create_app(
    *,
    ctx: Any | None = None,
    service: Any | None = None,
    config: Any | None = None,
    token: str | None = None,
    allowed_hosts: set[str] | None = None,
    allowed_origin: str | None = None,
) -> FastAPI:
    if config is None:
        config = _load_littleos(_bootstrap_root())
    from littleos.device.service import DeviceService  # noqa: PLC0415
    from littleos.executor import Executor  # noqa: PLC0415
    from littleos.logging import setup_logging  # noqa: PLC0415
    from littleos.paths import resolve_workspace  # noqa: PLC0415
    from littleos.state import StateStore  # noqa: PLC0415

    if ctx is None:
        root = config.root
        workspace = resolve_workspace(root, config.get("project.workspace"))
        ctx = SimpleNamespace(
            config=config,
            root=root,
            workspace=workspace,
            state=StateStore(workspace),
            executor=Executor(setup_logging()),
            logger=setup_logging(),
            operation=None,
        )
    if service is None:
        service = DeviceService(ctx)
    session_token = token or os.environ.get("LITTLEOS_UI_TOKEN") or secrets.token_urlsafe(32)
    host = str(config.get("device_manager.host", "127.0.0.1"))
    port = int(config.get("device_manager.port", 8765))
    origins = allowed_origin or str(config.get("device_manager.allowed_origin"))
    hosts = allowed_hosts or {
        f"{host}:{port}",
        f"127.0.0.1:{port}",
        f"localhost:{port}",
    }
    screenshots = ctx.workspace / "artifacts" / "screenshots"
    screenshots.mkdir(parents=True, exist_ok=True)
    confirmations = ConfirmationStore()

    app = FastAPI(title="LittleOS Device Manager", version=__version__)
    app.state.session_token = session_token
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origins],
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["X-LittleOS-Token", "Content-Type"],
    )

    def authorize(
        request: Request,
        x_littleos_token: str | None = Header(default=None),
    ) -> None:
        if request.url.path == "/api/v1/health":
            return
        host_header = request.headers.get("host", "")
        if host_header not in hosts:
            raise HTTPException(status_code=400, detail="invalid Host header")
        provided = x_littleos_token or request.headers.get("x-littleos-token")
        if not provided or not secrets.compare_digest(provided, session_token):
            raise HTTPException(status_code=401, detail="invalid or missing session token")
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            if origin != origins:
                raise HTTPException(status_code=403, detail="invalid Origin")

    dependency = [Depends(authorize)]

    @app.get("/api/v1/health")
    def health() -> dict[str, Any]:
        try:
            count = len(service.list_devices(enrich=False))
        except Exception:
            count = 0
        return {"status": "ok", "version": __version__, "devices": count}

    @app.get("/api/v1/devices", dependencies=dependency)
    def list_devices() -> dict[str, Any]:
        return {"devices": [d.to_dict() for d in service.list_devices()]}

    @app.get("/api/v1/devices/{serial}", dependencies=dependency)
    def get_device(serial: str) -> dict[str, Any]:
        try:
            return service.get_device_info(serial)
        except Exception as exc:
            raise _http_error(exc) from exc

    @app.get("/api/v1/devices/{serial}/packages", dependencies=dependency)
    def list_packages(serial: str, filter: str | None = None) -> dict[str, Any]:
        try:
            return {"packages": service.list_packages(serial, filter)}
        except Exception as exc:
            raise _http_error(exc) from exc

    @app.post("/api/v1/devices/{serial}/packages/install", dependencies=dependency)
    def install_package(serial: str, body: dict[str, Any]) -> dict[str, Any]:
        path = body.get("path")
        upload = body.get("content_base64")
        uploaded = False
        uploaded_path: Path | None = None
        filename = body.get("filename", "upload.apk")
        if upload:
            if not re.match(r"^[A-Za-z0-9_.-]+\.apk$", filename):
                raise HTTPException(status_code=400, detail="invalid upload filename")
            upload_dir = ctx.workspace / "cache" / "uploads"
            upload_dir.mkdir(parents=True, exist_ok=True)
            target = upload_dir / f"{uuid.uuid4().hex}-{filename}"
            try:
                data = base64.b64decode(upload, validate=True)
            except Exception as exc:
                raise HTTPException(status_code=400, detail="invalid base64 upload") from exc
            if len(data) > 512 * 1024 * 1024:
                raise HTTPException(status_code=400, detail="upload too large")
            target.write_bytes(data)
            path = str(target)
            uploaded = True
            uploaded_path = target
        if not path:
            raise HTTPException(status_code=400, detail="path or content_base64 is required")
        try:
            result = service.install_apk(serial, path, allow_path=uploaded)
        except Exception as exc:
            raise _http_error(exc) from exc
        finally:
            if uploaded_path is not None:
                uploaded_path.unlink(missing_ok=True)
        return _operation(result)

    @app.post("/api/v1/devices/{serial}/packages/uninstall", dependencies=dependency)
    def uninstall_package(serial: str, body: dict[str, Any]) -> dict[str, Any]:
        package = body.get("package")
        token_value = body.get("confirmation_token")
        if not package or not token_value:
            raise HTTPException(status_code=400, detail="package and confirmation_token are required")
        confirmations.consume(token_value, serial=serial, action="uninstall", target=package)
        try:
            result = service.uninstall_package(serial, package)
        except Exception as exc:
            raise _http_error(exc) from exc
        return _operation(result)

    @app.post("/api/v1/devices/{serial}/packages/{package}/launch", dependencies=dependency)
    def launch_package(serial: str, package: str) -> dict[str, Any]:
        try:
            result = service.launch_package(serial, package)
        except Exception as exc:
            raise _http_error(exc) from exc
        return _operation(result)

    @app.post("/api/v1/devices/{serial}/packages/{package}/stop", dependencies=dependency)
    def stop_package(serial: str, package: str) -> dict[str, Any]:
        try:
            result = service.stop_package(serial, package)
        except Exception as exc:
            raise _http_error(exc) from exc
        return _operation(result)

    @app.post("/api/v1/devices/{serial}/screenshot", dependencies=dependency)
    def screenshot(serial: str) -> dict[str, Any]:
        identifier = uuid.uuid4().hex
        destination = screenshots / f"{identifier}.png"
        try:
            service.capture_screenshot(serial, destination)
        except Exception as exc:
            raise _http_error(exc) from exc
        retention = int(config.get("device_manager.screenshot_retention_days", 7))
        cutoff = time.time() - retention * 86400
        for stale in screenshots.glob("*.png"):
            try:
                if stale.stat().st_mtime < cutoff:
                    stale.unlink()
            except OSError:
                continue
        return {"id": identifier, "url": f"/api/v1/screenshots/{identifier}"}

    @app.get("/api/v1/screenshots/{identifier}", dependencies=dependency)
    def get_screenshot(identifier: str) -> FileResponse:
        if not _SCREENSHOT_RE.match(identifier):
            raise HTTPException(status_code=400, detail="invalid screenshot id")
        path = (screenshots / f"{identifier}.png").resolve()
        if screenshots.resolve() not in path.parents or not path.exists():
            raise HTTPException(status_code=404, detail="screenshot not found")
        return FileResponse(path, media_type="image/png")

    @app.get("/api/v1/devices/{serial}/logs", dependencies=dependency)
    def logs(serial: str, package: str | None = None) -> StreamingResponse:
        max_lines = int(config.get("device_manager.max_log_buffer_kb", 1024))

        def generate():
            try:
                for count, line in enumerate(
                    service.stream_logcat(serial, package=package), start=1
                ):
                    yield f"data: {line}\n\n"
                    if count > max_lines:
                        break
            except Exception as exc:  # noqa: BLE001
                yield f"event: error\ndata: {exc}\n\n"

        return StreamingResponse(generate(), media_type="text/event-stream")

    @app.post("/api/v1/devices/{serial}/reboot", dependencies=dependency)
    def reboot(serial: str, body: dict[str, Any]) -> dict[str, Any]:
        token_value = body.get("confirmation_token")
        if not token_value:
            raise HTTPException(status_code=400, detail="confirmation_token is required")
        mode = body.get("mode")
        confirmations.consume(token_value, serial=serial, action="reboot", target=mode)
        try:
            result = service.reboot(serial, mode)
        except Exception as exc:
            raise _http_error(exc) from exc
        return _operation(result)

    @app.post("/api/v1/confirmations", dependencies=dependency)
    def create_confirmation(body: dict[str, Any]) -> dict[str, Any]:
        serial = body.get("serial")
        action = body.get("action")
        if not serial or action not in {"uninstall", "reboot"}:
            raise HTTPException(status_code=400, detail="serial and a supported action are required")
        issued = confirmations.issue(serial, action, body.get("target"))
        return {"token": issued, "expires_at": str(int(time.time() + 120))}

    frontend_dist = Path(ctx.root) / "device-manager" / "frontend" / "dist"
    if frontend_dist.exists():
        app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="ui")

    return app


def _operation(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "operation_id": uuid.uuid4().hex,
        "status": "completed",
        "message": "operation completed",
        "result": result,
    }


def _http_error(exc: Exception) -> HTTPException:
    from littleos.errors import LittleOSError  # noqa: PLC0415

    if isinstance(exc, LittleOSError):
        status = 404 if exc.code in {"DEVICE_NOT_FOUND"} else 409 if exc.code == "DEVICE_BUSY" else 400
        return HTTPException(status_code=status, detail={"code": exc.code, "message": exc.message})
    return HTTPException(status_code=500, detail="internal error")


app = create_app()
