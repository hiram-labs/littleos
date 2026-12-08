"""Profile-driven flash, unlock and post-flash verification."""
from __future__ import annotations

import json
import re
import shlex
from pathlib import Path
from typing import Any

from ..artifacts.manifest import verify_checksums
from ..confirm import require_confirmation
from ..device_profile import require_complete
from ..errors import LittleOSError
from ..locks import device_lock
from ..util import validate_build_id
from .service import DeviceService


class FlashService:
    def __init__(self, ctx: Any, *, device_service: DeviceService | None = None) -> None:
        self.ctx = ctx
        self.config = ctx.config
        self.service = device_service or DeviceService(ctx)
        self.adapter = self.service.adapter
        self.bundle_root = ctx.workspace / "artifacts"

    def _profile(self) -> dict[str, Any]:
        if self.config.device_profile is None:
            from ..config import load_device_profile

            _, profile = load_device_profile(
                self.config.root, str(self.config.get("device.profile"))
            )
            self.config.device_profile = profile
        return self.config.device_profile

    def _manifest(self, build_id: str) -> tuple[dict[str, Any], Path]:
        validate_build_id(build_id)
        bundle = self.bundle_root / build_id
        manifest_path = bundle / "manifest.json"
        if not manifest_path.exists():
            raise LittleOSError(
                "ARTIFACT_INTEGRITY_FAILED",
                f"no local artifact bundle for build {build_id}",
                next_action="pull or build the artifact before flashing",
            )
        return json.loads(manifest_path.read_text(encoding="utf-8")), bundle

    def plan(self, build_id: str, serial: str | None) -> dict[str, Any]:
        profile = self._profile()
        require_complete(profile, purpose="flash")
        record = self.ctx.state.load_build(build_id)
        if record.status != "completed":
            raise LittleOSError(
                "FLASH_PRECONDITION_FAILED", f"build {build_id} is not completed"
            )
        selected = self.service.select_serial(serial)
        manifest, bundle = self._manifest(build_id)
        verify_checksums(bundle)
        if manifest.get("device_codename") != profile.get("codename"):
            raise LittleOSError(
                "DEVICE_MISMATCH",
                "build manifest device does not match the selected device profile",
            )
        steps = self._resolve_steps(profile, manifest, bundle)
        return {
            "serial": selected,
            "build_id": build_id,
            "device": profile.get("codename"),
            "steps": steps,
            "confirm_phrase": self._phrase(build_id, selected),
        }

    def _phrase(self, build_id: str, serial: str) -> str:
        return f"flash {build_id} to {serial}"

    def _resolve_steps(
        self, profile: dict[str, Any], manifest: dict[str, Any], bundle: Path
    ) -> list[dict[str, Any]]:
        image_files = {Path(a["path"]).name: a["path"] for a in manifest.get("artifacts", [])}
        resolved: list[dict[str, Any]] = []
        for step in profile.get("flash", {}).get("steps", []):
            kind = step.get("kind")
            if kind == "flash":
                image_name = str(step.get("image"))
                if image_name not in image_files:
                    raise LittleOSError(
                        "FLASH_PRECONDITION_FAILED",
                        f"flash step references image not present in the build: {image_name}",
                    )
                path = bundle / image_files[image_name]
                resolved.append(
                    {
                        "kind": "flash",
                        "partition": step.get("partition"),
                        "image": str(path),
                        "args": ["flash", str(step.get("partition")), str(path)],
                    }
                )
            elif kind == "erase":
                resolved.append(
                    {
                        "kind": "erase",
                        "partition": step.get("partition"),
                        "image": None,
                        "args": ["erase", str(step.get("partition"))],
                    }
                )
            elif kind == "reboot":
                resolved.append(
                    {"kind": "reboot", "partition": None, "image": None, "args": ["reboot"]}
                )
            else:
                resolved.append(
                    {
                        "kind": "command",
                        "partition": step.get("partition"),
                        "image": None,
                        "args": list(step.get("args", [])),
                    }
                )
        return resolved

    def flash(self, build_id: str, serial: str | None, *, confirm: str | None = None) -> dict[str, Any]:
        plan = self.plan(build_id, serial)
        selected = plan["serial"]
        require_confirmation(
            self.ctx,
            phrase=plan["confirm_phrase"],
            confirm=confirm,
            interactive_only=True,
            preamble=(
                f"Flashing build {build_id} to device {selected}. "
                "Every partition write is listed by 'littleos plan device flash'."
            ),
        )
        operation_id = self.ctx.operation.id if self.ctx.operation else None
        with device_lock(self.ctx.workspace, selected, operation_id):
            self._verify_identity(selected)
            self._require_unlocked(selected)
            log: list[dict[str, Any]] = []
            for step in plan["steps"]:
                result = self.adapter.fastboot(selected, step["args"], timeout=1800)
                output = (result.stdout + result.stderr).strip()
                log.append(
                    {
                        "args": step["args"],
                        "returncode": result.returncode,
                        "output": output,
                    }
                )
                if result.returncode != 0:
                    raise LittleOSError(
                        "FLASH_FAILED",
                        f"flash step failed: {' '.join(step['args'])}",
                        details={"steps": log},
                    )
        return {"build_id": build_id, "serial": selected, "steps": log, "flashed": True}

    def _verify_identity(self, serial: str) -> None:
        profile = self._profile()
        expected = str(profile.get("codename"))
        product = None
        try:
            result = self.adapter.fastboot(serial, ["getvar", "product"], timeout=60)
            text = (result.stdout + result.stderr).strip()
            match = re.search(r"product:\s*(\S+)", text)
            if match:
                product = match.group(1)
        except LittleOSError:
            pass
        if product is None:
            try:
                props = self.adapter.get_props(serial)
                product = props.get("ro.product.device")
            except LittleOSError:
                product = None
        if product is None:
            raise LittleOSError(
                "FLASH_PRECONDITION_FAILED",
                "unable to read device identity before flashing",
            )
        if product != expected:
            raise LittleOSError(
                "DEVICE_MISMATCH",
                f"device reports {product!r} but the profile expects {expected!r}",
            )

    def _require_unlocked(self, serial: str) -> None:
        unlocked = False
        try:
            result = self.adapter.fastboot(serial, ["getvar", "unlocked"], timeout=60)
            text = (result.stdout + result.stderr).lower()
            if "unlocked: yes" in text or "unlocked: 1" in text:
                unlocked = True
        except LittleOSError:
            pass
        if not unlocked:
            try:
                value = self.adapter.getprop(serial, "ro.boot.flash.locked")
                unlocked = value == "0"
            except LittleOSError:
                pass
        if not unlocked:
            raise LittleOSError(
                "BOOTLOADER_LOCKED",
                "the bootloader is locked; unlock it through the verified procedure first",
            )

    def unlock(self, serial: str | None, *, confirm: str | None = None) -> dict[str, Any]:
        profile = self._profile()
        unlock = profile.get("unlock", {})
        if not unlock.get("enabled"):
            raise LittleOSError(
                "FLASH_PRECONDITION_FAILED",
                "the device profile does not enable a verified unlock procedure",
            )
        if not self.config.get("deployment.allow_bootloader_unlock", False):
            raise LittleOSError(
                "FLASH_PRECONDITION_FAILED",
                "deployment.allow_bootloader_unlock is false",
            )
        selected = self.service.select_serial(serial)
        require_confirmation(
            self.ctx,
            phrase=f"unlock {selected} and erase all user data",
            confirm=confirm,
            interactive_only=True,
            preamble=str(unlock.get("warning") or "Unlocking erases all user data."),
        )
        command = unlock.get("command")
        if not command:
            raise LittleOSError(
                "DEVICE_PROFILE_INCOMPLETE", "unlock.command is not configured"
            )
        args = shlex.split(str(command))
        with device_lock(
            self.ctx.workspace, selected, self.ctx.operation.id if self.ctx.operation else None
        ):
            result = self.adapter.fastboot(selected, args, timeout=300)
        if result.returncode != 0:
            raise LittleOSError(
                "FLASH_FAILED", "unlock command failed", details=result.to_dict()
            )
        return {"serial": selected, "unlocked": True}

    def verify(self, serial: str | None) -> dict[str, Any]:
        profile = self._profile()
        selected = self.service.select_serial(serial)
        props = self.adapter.get_props(selected)
        results: list[dict[str, Any]] = []
        boot = self.adapter.shell(selected, ["getprop", "sys.boot_completed"], timeout=30)
        results.append(
            {
                "check": "boot_completed",
                "ok": boot.stdout.strip() == "1",
                "value": boot.stdout.strip(),
            }
        )
        expected_version = profile.get("verification", {}).get("expected_android_version")
        if expected_version:
            actual = props.get("ro.build.version.release")
            results.append(
                {
                    "check": "android_version",
                    "ok": actual == expected_version,
                    "expected": expected_version,
                    "value": actual,
                }
            )
        pattern = profile.get("verification", {}).get("expected_fingerprint_pattern")
        if pattern:
            fingerprint = props.get("ro.build.fingerprint", "")
            results.append(
                {
                    "check": "fingerprint",
                    "ok": bool(re.search(pattern, fingerprint)),
                    "pattern": pattern,
                    "value": fingerprint,
                }
            )
        codename = props.get("ro.product.device")
        results.append(
            {
                "check": "device_identity",
                "ok": codename == profile.get("codename"),
                "expected": profile.get("codename"),
                "value": codename,
            }
        )
        failures = [r for r in results if not r["ok"]]
        if failures:
            raise LittleOSError(
                "FLASH_PRECONDITION_FAILED",
                "post-flash verification failed: "
                + ", ".join(str(f["check"]) for f in failures),
                details={"results": results},
            )
        return {"serial": selected, "checks": results, "passed": True}
