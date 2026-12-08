"""Stable error codes, exit codes and structured errors."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class CodeInfo:
    exit_code: int
    category: str
    description: str


# Authoritative copy; tests assert parity with contracts/error-codes.json.
ERROR_CODES: dict[str, CodeInfo] = {
    "CONFIG_INVALID": CodeInfo(3, "configuration", "Configuration is structurally or semantically invalid."),
    "CONFIG_INCOMPLETE": CodeInfo(3, "configuration", "A required configuration value is missing."),
    "STATE_VERSION_UNSUPPORTED": CodeInfo(3, "configuration", "A persisted state file uses an unsupported schema version."),
    "PATH_NOT_ALLOWED": CodeInfo(3, "configuration", "A filesystem path is outside the allowed directories."),
    "HOST_UNSUPPORTED": CodeInfo(4, "host", "The host OS, architecture or required version is unsupported."),
    "HOST_DEPENDENCY_MISSING": CodeInfo(4, "host", "A required host tool or package is missing or unverified."),
    "HOST_RESOURCES_INSUFFICIENT": CodeInfo(4, "host", "The host lacks required RAM, disk space or inodes."),
    "SOURCE_SYNC_FAILED": CodeInfo(5, "source", "AOSP source synchronisation failed."),
    "SOURCE_DIRTY": CodeInfo(5, "source", "The source tree has local modifications."),
    "VENDOR_RESOURCE_MISSING": CodeInfo(5, "source", "A required vendor resource is missing or unverified."),
    "VENDOR_CHECKSUM_MISMATCH": CodeInfo(5, "source", "A vendor resource failed checksum verification."),
    "DEVICE_PROFILE_INCOMPLETE": CodeInfo(6, "build", "The device profile lacks values required for a verified build or flash."),
    "BUILD_TARGET_UNVERIFIED": CodeInfo(6, "build", "The build/lunch target is not established from a verified device profile."),
    "BUILD_FAILED": CodeInfo(6, "build", "The build command failed."),
    "BUILD_OUTPUT_MISSING": CodeInfo(6, "build", "An expected build output is missing."),
    "BUILD_LOST": CodeInfo(6, "build", "A build stopped reporting and is not running; it is classified interrupted."),
    "AWS_AUTH_FAILED": CodeInfo(7, "cloud", "AWS authentication failed."),
    "AWS_PERMISSION_DENIED": CodeInfo(7, "cloud", "AWS denied a required permission."),
    "TERRAFORM_BACKEND_MISSING": CodeInfo(7, "cloud", "The Terraform remote state backend is not configured."),
    "TERRAFORM_PLAN_FAILED": CodeInfo(7, "cloud", "Terraform init/validate/plan failed."),
    "CLOUD_INSTANCE_NOT_READY": CodeInfo(7, "cloud", "The build instance or SSM agent did not become ready."),
    "CLOUD_QUOTA_INSUFFICIENT": CodeInfo(7, "cloud", "The AWS service quota is insufficient for the configured instance type."),
    "CLOUD_BUILD_ACTIVE": CodeInfo(7, "cloud", "A build unit is active on the cloud instance."),
    "ARTIFACT_INTEGRITY_FAILED": CodeInfo(8, "artifact", "An artifact checksum or upload verification failed."),
    "ARTIFACT_EXISTS": CodeInfo(8, "artifact", "An artifact build ID already exists and cannot be overwritten."),
    "DEVICE_NOT_FOUND": CodeInfo(9, "device", "No matching connected device was found."),
    "MULTIPLE_DEVICES": CodeInfo(9, "device", "Multiple devices are connected and no explicit serial was selected."),
    "DEVICE_MISMATCH": CodeInfo(9, "device", "The connected device does not match the expected identity."),
    "DEVICE_BUSY": CodeInfo(9, "device", "The device is locked by another operation."),
    "BOOTLOADER_LOCKED": CodeInfo(9, "device", "The bootloader is locked and the operation requires it unlocked."),
    "FLASH_PRECONDITION_FAILED": CodeInfo(9, "device", "A flash precondition failed."),
    "FLASH_FAILED": CodeInfo(9, "device", "A flash command failed."),
    "ADB_COMMAND_FAILED": CodeInfo(9, "device", "An ADB or Fastboot command failed."),
    "CONFIRMATION_REQUIRED": CodeInfo(10, "confirmation", "Explicit confirmation is required and was not provided."),
    "CONFIRMATION_DECLINED": CodeInfo(10, "confirmation", "The operator declined the confirmation prompt."),
    "OPERATION_NOT_FOUND": CodeInfo(11, "operation", "The operation ID does not exist."),
    "OPERATION_NOT_RESUMABLE": CodeInfo(11, "operation", "The operation is not marked resumable."),
    "INTERNAL_ERROR": CodeInfo(1, "internal", "An unexpected internal failure occurred."),
}

INTERRUPTED_EXIT = 130
TERMINATED_EXIT = 143
DOCTOR_FAIL_EXIT = 12


def exit_code_for(code: str) -> int:
    info = ERROR_CODES.get(code)
    return info.exit_code if info else ERROR_CODES["INTERNAL_ERROR"].exit_code


class LittleOSError(Exception):
    """A failure with a stable code, exit status and actionable context."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        next_action: str | None = None,
        state_changed: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        if code not in ERROR_CODES:
            raise ValueError(f"unknown error code {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_action = next_action
        self.state_changed = state_changed
        self.details: dict[str, Any] = details or {}

    @property
    def exit_code(self) -> int:
        return exit_code_for(self.code)

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "category": ERROR_CODES[self.code].category,
                "exit_code": self.exit_code,
                "state_changed": self.state_changed,
                "next_action": self.next_action,
                "details": self.details,
            }
        }


@dataclass
class CheckResult:
    id: str
    status: str
    reason: str
    remediation: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


def require(condition: bool, code: str, message: str, *, next_action: str | None = None) -> None:
    if not condition:
        raise LittleOSError(code, message, next_action=next_action)
