from __future__ import annotations

import json
from pathlib import Path

from littleos.errors import ERROR_CODES, exit_code_for

SRC = Path(__file__).resolve().parents[2]


def test_error_codes_match_contract() -> None:
    contract = json.loads((SRC / "contracts" / "error-codes.json").read_text())
    codes = contract["codes"]
    assert set(codes) == set(ERROR_CODES)
    for code, info in codes.items():
        assert info["exit_code"] == ERROR_CODES[code].exit_code
        assert info["category"] == ERROR_CODES[code].category


def test_exit_code_mapping_matches_spec() -> None:
    expected = {
        1: ["INTERNAL_ERROR"],
        3: ["CONFIG_INVALID", "CONFIG_INCOMPLETE", "STATE_VERSION_UNSUPPORTED", "PATH_NOT_ALLOWED"],
        4: ["HOST_UNSUPPORTED", "HOST_DEPENDENCY_MISSING", "HOST_RESOURCES_INSUFFICIENT"],
        5: ["SOURCE_SYNC_FAILED", "SOURCE_DIRTY", "VENDOR_RESOURCE_MISSING", "VENDOR_CHECKSUM_MISMATCH"],
        6: [
            "DEVICE_PROFILE_INCOMPLETE",
            "BUILD_TARGET_UNVERIFIED",
            "BUILD_FAILED",
            "BUILD_OUTPUT_MISSING",
            "BUILD_LOST",
        ],
        7: [
            "AWS_AUTH_FAILED",
            "AWS_PERMISSION_DENIED",
            "TERRAFORM_BACKEND_MISSING",
            "TERRAFORM_PLAN_FAILED",
            "CLOUD_INSTANCE_NOT_READY",
            "CLOUD_QUOTA_INSUFFICIENT",
            "CLOUD_BUILD_ACTIVE",
        ],
        8: ["ARTIFACT_INTEGRITY_FAILED", "ARTIFACT_EXISTS"],
        9: [
            "DEVICE_NOT_FOUND",
            "MULTIPLE_DEVICES",
            "DEVICE_MISMATCH",
            "DEVICE_BUSY",
            "BOOTLOADER_LOCKED",
            "FLASH_PRECONDITION_FAILED",
            "FLASH_FAILED",
            "ADB_COMMAND_FAILED",
        ],
        10: ["CONFIRMATION_REQUIRED", "CONFIRMATION_DECLINED"],
        11: ["OPERATION_NOT_FOUND", "OPERATION_NOT_RESUMABLE"],
    }
    for exit_code, codes in expected.items():
        for code in codes:
            assert exit_code_for(code) == exit_code
    assert sum(len(codes) for codes in expected.values()) == len(ERROR_CODES)
