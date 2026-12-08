"""Host inspection, preparation and verification."""
from __future__ import annotations

import getpass
import json
import os
import platform
import shutil
from pathlib import Path
from typing import Any

from ..errors import CheckResult, LittleOSError
from ..executor import Executor
from ..paths import scripts_dir
from ..util import sha256_file, version_at_least

_TOOL_COMMANDS: dict[str, list[str]] = {
    "python3": ["--version"],
    "java": ["-version"],
    "git": ["--version"],
    "repo": ["--version"],
    "adb": ["version"],
    "fastboot": ["--version"],
    "terraform": ["version"],
    "aws": ["--version"],
    "node": ["--version"],
}


def read_os_release() -> dict[str, str]:
    data: dict[str, str] = {}
    path = Path("/etc/os-release")
    if not path.exists():
        return data
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        data[key.strip()] = value.strip().strip('"')
    return data


def os_identifier() -> str:
    data = read_os_release()
    name = data.get("ID", platform.system().lower())
    version = data.get("VERSION_ID", "")
    return f"{name}-{version}" if version else name


def ram_gb() -> float:
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        return round(pages * page_size / (1024**3), 1)
    except (ValueError, OSError, AttributeError):
        return 0.0


def disk_free_gb(path: Path) -> float:
    target = path
    while not target.exists() and target != target.parent:
        target = target.parent
    try:
        usage = shutil.disk_usage(target)
        return round(usage.free / (1024**3), 1)
    except OSError:
        return 0.0


def free_inodes(path: Path) -> int:
    target = path
    while not target.exists() and target != target.parent:
        target = target.parent
    try:
        stats = os.statvfs(target)
        return stats.f_favail
    except OSError:
        return 0


class HostService:
    def __init__(self, ctx: Any, executor: Executor | None = None) -> None:
        self.ctx = ctx
        self.executor = executor or ctx.executor
        self.root = ctx.root
        self.config = ctx.config
        self.workspace = ctx.workspace

    def _tool_version(self, name: str) -> dict[str, str | None]:
        path = self.executor.which(name)
        if not path:
            return {"path": None, "version": None}
        try:
            result = self.executor.run(
                [path, *_TOOL_COMMANDS.get(name, ["--version"])], timeout=15
            )
        except LittleOSError:
            return {"path": path, "version": None}
        lines = (result.stdout or result.stderr or "").strip().splitlines()
        version = lines[0] if lines else None
        return {"path": path, "version": version}

    def inspect(self) -> dict[str, Any]:
        tools = {name: self._tool_version(name) for name in _TOOL_COMMANDS}
        return {
            "os": os_identifier(),
            "os_version": read_os_release().get("VERSION_ID", ""),
            "architecture": platform.machine(),
            "cpu_count": os.cpu_count() or 0,
            "ram_gb": ram_gb(),
            "disk_free_gb": disk_free_gb(self.workspace),
            "inodes_free": free_inodes(self.workspace),
            "tools": tools,
            "python": platform.python_version(),
        }

    def _elevated(self, args: list[str]) -> list[str]:
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            return args
        return ["sudo", *args]

    def plan_prepare(self) -> dict[str, Any]:
        packages = list(self.config.get("host.packages", []))
        usb = self.config.get("host.usb_access", {})
        return {
            "packages": packages,
            "package_manager": self.config.get("host.package_manager"),
            "install_udev_rules": bool(usb.get("install_udev_rules")),
            "udev_rules_path": usb.get("rules_path"),
            "group": usb.get("group"),
            "vendor_ids": usb.get("vendor_ids", []),
        }

    def prepare(self) -> dict[str, Any]:
        supported = self.config.get("host.supported_os", [])
        current = os_identifier()
        if supported and current not in supported:
            raise LittleOSError(
                "HOST_UNSUPPORTED",
                f"host OS {current} is not supported; supported: {', '.join(supported)}",
                next_action="run on a supported Ubuntu LTS host",
            )
        plan = self.plan_prepare()
        script = scripts_dir(self.root) / "host" / "prepare_packages.sh"
        packages = plan["packages"]
        if packages:
            self.executor.run(
                self._elevated(["bash", str(script), *packages]),
                timeout=3600,
                check=True,
                fail_code="HOST_DEPENDENCY_MISSING",
            )
        usb = self.config.get("host.usb_access", {})
        if usb.get("install_udev_rules"):
            udev_script = scripts_dir(self.root) / "host" / "install_udev_rules.sh"
            vendor_ids = usb.get("vendor_ids", [])
            self.executor.run(
                self._elevated(
                    [
                        "bash",
                        str(udev_script),
                        str(usb.get("rules_path")),
                        str(usb.get("group")),
                        *vendor_ids,
                    ]
                ),
                check=True,
                fail_code="HOST_DEPENDENCY_MISSING",
            )
            group_script = scripts_dir(self.root) / "host" / "add_group_member.sh"
            user = getpass.getuser()
            self.executor.run(
                self._elevated(["bash", str(group_script), str(usb.get("group")), user]),
                check=False,
            )
        info = self.inspect()
        tool_state = self.workspace / "state" / "host-tools.json"
        tool_state.parent.mkdir(parents=True, exist_ok=True)
        tool_state.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
        failures = [check for check in self.verify() if check.status == "FAIL"]
        if failures:
            raise LittleOSError(
                "HOST_DEPENDENCY_MISSING",
                "host preparation postconditions failed: "
                + "; ".join(f"{check.id}: {check.reason}" for check in failures),
                next_action="install missing tools or set their configured paths and rerun",
                state_changed=True,
            )
        return {"plan": plan, "host": info}

    def verify(self) -> list[CheckResult]:
        checks: list[CheckResult] = []
        supported = self.config.get("host.supported_os", [])
        current = os_identifier()
        if supported and current not in supported:
            checks.append(
                CheckResult(
                    "host.os",
                    "FAIL",
                    f"host OS {current} is not supported",
                    f"use one of: {', '.join(supported)}",
                )
            )
        else:
            checks.append(CheckResult("host.os", "PASS", current))

        minimum_python = self.config.get("host.minimum_python", "3.12")
        actual_python = platform.python_version()
        if version_at_least(actual_python, minimum_python):
            checks.append(CheckResult("host.python", "PASS", actual_python))
        else:
            checks.append(
                CheckResult(
                    "host.python",
                    "FAIL",
                    f"Python {actual_python} is below required {minimum_python}",
                    f"install Python {minimum_python} or newer",
                )
            )

        minimum_ram = int(self.config.get("host.minimum_ram_gb", 0))
        actual_ram = ram_gb()
        if minimum_ram and actual_ram < minimum_ram:
            checks.append(
                CheckResult(
                    "host.ram",
                    "FAIL",
                    f"{actual_ram} GiB RAM is below minimum {minimum_ram} GiB",
                    "add RAM or use the cloud build host",
                )
            )
        else:
            checks.append(CheckResult("host.ram", "PASS", f"{actual_ram} GiB"))

        minimum_disk = int(self.config.get("host.minimum_free_disk_gb", 0))
        actual_disk = disk_free_gb(self.workspace)
        if minimum_disk and actual_disk < minimum_disk:
            checks.append(
                CheckResult(
                    "host.disk",
                    "FAIL",
                    f"{actual_disk} GiB free is below minimum {minimum_disk} GiB",
                    "free disk space or use the cloud build host",
                )
            )
        else:
            checks.append(CheckResult("host.disk", "PASS", f"{actual_disk} GiB free"))

        tools = self.config.get("host.tools", {})
        for name, spec in tools.items():
            checks.append(self._verify_tool(name, spec))

        usb = self.config.get("host.usb_access", {})
        if usb.get("install_udev_rules"):
            rules = Path(usb.get("rules_path", ""))
            if rules.exists():
                checks.append(CheckResult("host.usb_rules", "PASS", str(rules)))
            else:
                checks.append(
                    CheckResult(
                        "host.usb_rules",
                        "FAIL",
                        f"udev rules not found: {rules}",
                        "run 'littleos host prepare'",
                    )
                )
        return checks

    def _verify_tool(self, name: str, spec: dict[str, Any]) -> CheckResult:
        configured_path = spec.get("path")
        path = configured_path or self.executor.which(name)
        if not path or not Path(path).exists():
            return CheckResult(
                f"host.tool.{name}",
                "FAIL",
                f"{name} not found",
                f"install {name} or set host.tools.{name}.path",
            )
        if spec.get("source") == "package" and spec.get("package"):
            result = self.executor.run(
                ["dpkg-query", "-W", "-f=${Status}", str(spec["package"])], timeout=15
            )
            if result.returncode != 0 or "install ok installed" not in result.stdout:
                return CheckResult(
                    f"host.tool.{name}",
                    "FAIL",
                    f"package {spec['package']} is not installed",
                    f"install {spec['package']}",
                )
        version_output = self._tool_version(name)
        expected_version = spec.get("version")
        if expected_version and version_output["version"] and expected_version not in str(
            version_output["version"]
        ):
                return CheckResult(
                    f"host.tool.{name}",
                    "FAIL",
                    f"{name} version does not match pinned {expected_version}",
                    f"install {name} {expected_version}",
                )
        expected_hash = spec.get("sha256")
        if expected_hash:
            actual_hash = sha256_file(Path(path))
            if actual_hash != expected_hash:
                return CheckResult(
                    f"host.tool.{name}",
                    "FAIL",
                    f"{name} checksum mismatch: got {actual_hash}",
                    "reinstall the pinned binary from its configured source",
                )
        if spec.get("source") in {"download", "repo"} and not expected_hash:
            return CheckResult(
                f"host.tool.{name}",
                "WARN",
                f"{name} provenance checksum is not configured",
                f"set host.tools.{name}.sha256 from the authoritative source",
            )
        resolved_version = version_output["version"] or "present"
        return CheckResult(f"host.tool.{name}", "PASS", resolved_version)

    def cleanup(self, scopes: list[str]) -> list[str]:
        targets = {
            "cache": self.workspace / "cache",
            "ccache": self.workspace / "cache" / "ccache",
            "out": self.workspace / "out",
            "logs": self.workspace / "logs",
        }
        removed: list[str] = []
        for scope in scopes:
            target = targets.get(scope)
            if target is None:
                raise LittleOSError(
                    "CONFIG_INVALID",
                    f"unknown cleanup scope: {scope}",
                    next_action="choose from cache, ccache, out, logs",
                )
            if target.exists():
                shutil.rmtree(target)
                removed.append(str(target))
        return removed
