"""Device Manager install/start/stop/status commands."""
from __future__ import annotations

import contextlib
import os
import secrets
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from ..errors import LittleOSError
from ..logging import utc_now
from ..paths import device_manager_dir
from ..state import atomic_write_json, read_json


def _ui_state_path(ctx: Any) -> Path:
    return ctx.workspace / "state" / "ui.json"


def _backend_dir(ctx: Any) -> Path:
    return device_manager_dir(ctx.root) / "backend"


def _frontend_dir(ctx: Any) -> Path:
    return device_manager_dir(ctx.root) / "frontend"


def _is_loopback(host: str) -> bool:
    return host in {"127.0.0.1", "::1", "localhost"}


def cmd_ui_install(ctx: Any) -> int:
    lock = ctx.root / "requirements" / "ui-lock.txt"
    if not lock.exists():
        raise LittleOSError(
            "HOST_DEPENDENCY_MISSING",
            f"UI hashed lockfile not found: {lock}",
            next_action="regenerate requirements/ui-lock.txt",
        )
    backend = _backend_dir(ctx)
    venv = backend / ".venv"
    python = venv / "bin" / "python"
    if not python.exists():
        ctx.executor.run(
            [sys.executable, "-m", "venv", str(venv)],
            check=True,
            missing_code="HOST_DEPENDENCY_MISSING",
        )
    ctx.executor.run(
        [str(python), "-m", "pip", "install", "--require-hashes", "-r", str(lock)],
        check=True,
        timeout=1800,
        fail_code="HOST_DEPENDENCY_MISSING",
    )
    ctx.executor.run(
        [str(python), "-m", "pip", "install", "--no-deps", "-e", str(backend)],
        check=True,
        fail_code="HOST_DEPENDENCY_MISSING",
    )
    ctx.executor.run(
        [str(python), "-m", "pip", "install", "--no-deps", "-e", str(ctx.root)],
        check=True,
        fail_code="HOST_DEPENDENCY_MISSING",
    )
    frontend = _frontend_dir(ctx)
    if not (frontend / "dist" / "index.html").exists():
        if ctx.executor.which("npm") is None:
            raise LittleOSError(
                "HOST_DEPENDENCY_MISSING",
                "npm is required to build the Device Manager frontend",
                next_action="install Node.js 22+ and npm",
            )
        ctx.executor.run(["npm", "ci"], cwd=frontend, check=True, timeout=1800, fail_code="HOST_DEPENDENCY_MISSING")
        ctx.executor.run(["npm", "run", "build"], cwd=frontend, check=True, timeout=1800, fail_code="HOST_DEPENDENCY_MISSING")
    ctx.emit({"installed": True, "backend": str(backend), "frontend": str(frontend)}, "Device Manager installed.")
    return 0


def cmd_ui_start(ctx: Any) -> int:
    if not ctx.config.get("device_manager.enabled", False):
        raise LittleOSError("CONFIG_INCOMPLETE", "device_manager.enabled is false")
    host = str(ctx.config.get("device_manager.host", "127.0.0.1"))
    port = int(ctx.config.get("device_manager.port", 8765))
    token = secrets.token_urlsafe(32)
    if not _is_loopback(host):
        if not getattr(ctx.args, "allow_remote", False):
            raise LittleOSError(
                "CONFIG_INVALID",
                "refusing to bind Device Manager to a non-loopback address without --allow-remote",
            )
        if not os.environ.get("LITTLEOS_UI_AUTH_TOKEN"):
            raise LittleOSError(
                "CONFIG_INVALID",
                "non-loopback binding requires an authentication token in LITTLEOS_UI_AUTH_TOKEN",
            )
        token = os.environ["LITTLEOS_UI_AUTH_TOKEN"]
    python = _backend_dir(ctx) / ".venv" / "bin" / "python"
    if not python.exists():
        raise LittleOSError(
            "HOST_DEPENDENCY_MISSING",
            "Device Manager backend is not installed; run 'littleos ui install'",
        )
    state_path = _ui_state_path(ctx)
    if state_path.exists():
        existing = read_json(state_path)
        if _alive(existing.get("pid")):
            raise LittleOSError(
                "DEVICE_BUSY",
                f"Device Manager already running (pid {existing.get('pid')})",
            )
    log_path = ctx.workspace / "logs" / "device-manager.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["LITTLEOS_ROOT"] = str(ctx.root)
    env["LITTLEOS_UI_TOKEN"] = token
    env["LITTLEOS_CONFIG"] = str(ctx.config.config_path) if ctx.config.config_path else ""
    with log_path.open("ab") as log:
        process = subprocess.Popen(  # noqa: S603
            [
                str(python),
                "-m",
                "uvicorn",
                "littleos_device_api.main:app",
                "--host",
                host,
                "--port",
                str(port),
            ],
            cwd=str(_backend_dir(ctx)),
            env=env,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
    state = {
        "schema_version": 1,
        "pid": process.pid,
        "host": host,
        "port": port,
        "token": token,
        "started_at": utc_now(),
        "log_path": str(log_path),
    }
    atomic_write_json(state_path, state)
    with contextlib.suppress(OSError):
        os.chmod(state_path, 0o600)
    if not _wait_for_health(host, port, attempts=30):
        with contextlib.suppress(OSError):
            os.kill(process.pid, signal.SIGTERM)
        raise LittleOSError(
            "CLOUD_INSTANCE_NOT_READY",
            f"Device Manager did not become healthy; see {log_path}",
        )
    ctx.emit(
        {"pid": process.pid, "host": host, "port": port, "url": f"http://{host}:{port}"},
        f"Device Manager running at http://{host}:{port} (pid {process.pid})",
    )
    return 0


def _wait_for_health(host: str, port: int, attempts: int) -> bool:
    for _ in range(attempts):
        try:
            with urllib.request.urlopen(f"http://{host}:{port}/api/v1/health", timeout=2) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            time.sleep(0.5)
    return False


def _alive(pid: Any) -> bool:
    if not isinstance(pid, int):
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def cmd_ui_stop(ctx: Any) -> int:
    state_path = _ui_state_path(ctx)
    if not state_path.exists():
        ctx.emit({"running": False}, "Device Manager is not running.")
        return 0
    state = read_json(state_path)
    pid = state.get("pid")
    if _alive(pid):
        with contextlib.suppress(OSError):
            os.kill(int(str(pid)), signal.SIGTERM)
        for _ in range(20):
            if not _alive(pid):
                break
            time.sleep(0.25)
    state_path.unlink(missing_ok=True)
    ctx.emit({"running": False}, "Device Manager stopped.")
    return 0


def cmd_ui_status(ctx: Any) -> int:
    state_path = _ui_state_path(ctx)
    if not state_path.exists():
        ctx.emit({"running": False})
        return 0
    state = read_json(state_path)
    host, port = state.get("host"), state.get("port")
    healthy = _wait_for_health(str(host), int(str(port)), attempts=1) if _alive(state.get("pid")) else False
    payload = {
        "running": _alive(state.get("pid")),
        "healthy": healthy,
        "host": host,
        "port": port,
        "pid": state.get("pid"),
    }
    if ctx.json_mode:
        ctx.emit(payload)
    else:
        print(f"Running: {payload['running']}  Healthy: {payload['healthy']}  http://{host}:{port}")
    return 0
