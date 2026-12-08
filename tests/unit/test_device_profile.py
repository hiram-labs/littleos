from __future__ import annotations

import pytest
from littleos.device_profile import effective_lunch_target, missing_values
from littleos.errors import LittleOSError


def test_null_identity_is_incomplete(complete_device):
    profile = dict(complete_device)
    profile["name"] = None
    profile["codename"] = None
    missing = missing_values(profile)
    assert "name" in missing
    assert "codename" in missing


def test_complete_profile_has_no_missing_values(complete_device):
    assert missing_values(complete_device) == []


def test_build_gate_ignores_flash_only_fields(complete_device):
    profile = dict(complete_device)
    for key in ("firmware", "partitions", "unlock", "flash", "verification", "factory_restore"):
        profile.pop(key)
    assert missing_values(profile, purpose="build") == []
    assert missing_values(profile, purpose="flash")


def test_build_gate_allows_undeclared_images(complete_device):
    profile = dict(complete_device)
    profile["images"] = []
    assert missing_values(profile, purpose="build") == []


def test_flash_gate_ignores_build_only_fields(complete_device):
    profile = dict(complete_device)
    for key in ("build", "sources", "vendor", "images"):
        profile.pop(key)
    assert missing_values(profile, purpose="flash") == []
    assert missing_values(profile, purpose="build")


def test_effective_lunch_target_uses_selected_variant(complete_device):
    assert effective_lunch_target(complete_device, "user") == "aosp_testdevice-user"
    assert effective_lunch_target(complete_device, "userdebug") == "aosp_testdevice-userdebug"


def test_effective_lunch_target_requires_variant_suffix(complete_device):
    profile = dict(complete_device)
    profile["build"] = {"lunch_target": "aosp_testdevice", "product": "testdevice"}
    with pytest.raises(LittleOSError) as exc:
        effective_lunch_target(profile, "user")
    assert exc.value.code == "BUILD_TARGET_UNVERIFIED"
