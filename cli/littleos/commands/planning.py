"""Read-only action planning for `littleos plan`."""
from __future__ import annotations

from typing import Any


def _action(
    action_id: str,
    description: str,
    *,
    mutates: bool,
    preconditions: list[str] | None = None,
    outputs: list[str] | None = None,
    confirm_phrase: str | None = None,
) -> dict[str, Any]:
    return {
        "id": action_id,
        "description": description,
        "mutates": mutates,
        "preconditions": preconditions or [],
        "outputs": outputs or [],
        "confirm_phrase": confirm_phrase,
    }


def build_plan(ctx: Any, target: list[str]) -> dict[str, Any]:
    if not target:
        raise ValueError("a command path is required")
    command = " ".join(target)
    cfg = ctx.config
    environment = cfg.get("cloud.environment")
    region = cfg.get("cloud.region")

    if command == "host prepare":
        return _plan(command, [
            _action("inspect-host", "Inspect OS, architecture and existing tools", mutates=False),
            _action("install-packages", "Install configured AOSP packages via apt", mutates=True),
            _action("install-usb-rules", "Install udev USB access rules and group membership", mutates=True),
            _action("verify-host", "Verify packages, resources and tool provenance", mutates=False),
        ])
    if command == "source sync":
        return _plan(command, [
            _action("verify-config", "Verify manifest URL and immutable revision", mutates=False),
            _action("repo-init", "Initialise the Repo workspace if absent", mutates=True),
            _action("repo-sync", "Sync projects with configured jobs and retries", mutates=True),
            _action("source-lock", "Record manifest and project revisions", mutates=True),
        ])
    if command == "build":
        return _plan(command, [
            _action("verify-device-profile", "Require a complete verified device profile", mutates=False),
            _action("verify-source", "Verify source revisions against the lock", mutates=False),
            _action("verify-vendor", "Verify vendor resource checksums", mutates=False),
            _action("invoke-build", "Run the AOSP build", mutates=True, outputs=["out/target/product/*"]),
            _action("verify-outputs", "Check expected images exist", mutates=False),
            _action("write-manifest", "Generate manifest.json and checksums.sha256", mutates=True),
        ])
    if command == "cloud up":
        phrase = f"cloud up {environment} {region}"
        return _plan(command, [
            _action("terraform-plan", "Render and review the Terraform plan", mutates=False),
            _action("terraform-apply", "Apply the reviewed plan", mutates=True, confirm_phrase=phrase),
            _action("wait-instance", "Wait for EC2 running and SSM online", mutates=False),
            _action("record-state", "Persist resource identifiers", mutates=True),
        ])
    if command == "cloud destroy":
        phrase = f"cloud destroy {environment}"
        return _plan(command, [
            _action("destroy-plan", "Render the Terraform destroy plan", mutates=False),
            _action("destroy-apply", "Apply the destroy plan", mutates=True, confirm_phrase=phrase),
        ])
    if command == "cloud down":
        return _plan(command, [
            _action("check-builds", "Refuse if a build unit is active", mutates=False),
            _action("stop-or-terminate", "Stop or terminate compute per cloud.down_mode", mutates=True),
        ])
    if command == "artifacts publish":
        return _plan(command, [
            _action("verify-bundle", "Verify local manifest and checksums", mutates=False),
            _action("upload", "Upload objects with conditional writes", mutates=True),
            _action("verify-uploads", "Verify uploaded object checksums", mutates=False),
            _action("catalogue", "Write the catalogue entry last", mutates=True),
        ])
    if command == "artifacts pull":
        return _plan(command, [
            _action("download", "Download the bundle to a temporary directory", mutates=True),
            _action("verify", "Verify all checksums", mutates=False),
            _action("promote", "Atomically promote to the local artifact directory", mutates=True),
        ])
    if command == "artifacts delete":
        return _plan(command, [
            _action("confirm", "Require the exact build ID", mutates=False),
            _action("delete", "Delete remote objects and the local bundle", mutates=True),
        ])
    if command == "device flash":
        return _plan(command, [
            _action("verify-profile", "Require a complete device profile", mutates=False),
            _action("verify-artifact", "Verify artifact checksums and device match", mutates=False),
            _action("verify-device", "Verify device identity and unlocked bootloader", mutates=False),
            _action("flash", "Execute the configured flash steps", mutates=True, confirm_phrase="flash BUILD_ID to SERIAL"),
        ])
    if command == "device unlock":
        return _plan(command, [
            _action("warn", "Show data-wipe warning", mutates=False),
            _action("unlock", "Run the verified unlock procedure", mutates=True, confirm_phrase="unlock SERIAL and erase all user data"),
        ])
    if command == "app uninstall":
        return _plan(command, [
            _action("check-protected", "Refuse system and protected packages", mutates=False),
            _action("uninstall", "Uninstall the exact package", mutates=True),
        ])
    return _plan(command, [
        _action("execute", f"Execute {command}", mutates=True)
    ])


def _plan(command: str, actions: list[dict[str, Any]]) -> dict[str, Any]:
    return {"command": command, "actions": actions}
