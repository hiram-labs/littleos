from __future__ import annotations

import json

import jsonschema
import pytest
from littleos.artifacts.manifest import verify_checksums
from littleos.build.service import BuildService
from littleos.errors import LittleOSError
from littleos.source.service import SourceService, VendorService

from tests.conftest import make_ctx


def _fake_build_script(repo):
    script = repo / "scripts" / "android" / "build.sh"
    script.write_text(
        """#!/usr/bin/env bash
set -Eeuo pipefail
out="$4"
mkdir -p "${out}/target/product/testdevice"
printf 'boot' > "${out}/target/product/testdevice/boot.img"
printf 'system' > "${out}/target/product/testdevice/system.img"
"""
    )


def test_local_build_produces_manifest_and_checksums(repo, complete_device, monkeypatch):
    _fake_build_script(repo)
    ctx = make_ctx(repo)
    ctx.state.ensure_dirs()
    ctx.state.save_source_lock(
        {
            "schema_version": 1,
            "created_at": "2026-01-01T00:00:00Z",
            "manifest_url": "https://example.invalid/manifest",
            "manifest_branch": None,
            "manifest_revision": "refs/tags/x",
            "manifest_commit": "abc",
            "projects": {"platform/build": "deadbeef"},
            "dirty": False,
        }
    )
    monkeypatch.setattr(SourceService, "verify", lambda self, **kwargs: {"drift": []})
    monkeypatch.setattr(VendorService, "verify", lambda self: {"packages": []})
    result = BuildService(ctx).build(jobs=2)
    build_id = result["build_id"]
    bundle = ctx.workspace / "artifacts" / build_id
    manifest = json.loads((bundle / "manifest.json").read_text())
    schema = json.loads((repo / "contracts" / "build-manifest.schema.json").read_text())
    jsonschema.Draft202012Validator(schema).validate(manifest)
    assert manifest["build_id"] == build_id
    assert manifest["device_codename"] == "testdevice"
    assert {a["path"] for a in manifest["artifacts"]} >= {
        "images/boot.img",
        "images/system.img",
    }
    assert verify_checksums(bundle)
    record = ctx.state.load_build(build_id)
    assert record.status == "completed"
    assert ctx.state.load_state()["last_build"]["build_id"] == build_id


def test_build_blocked_for_incomplete_profile(repo):
    ctx = make_ctx(repo)
    with pytest.raises(LittleOSError) as exc:
        BuildService(ctx).build()
    assert exc.value.code == "DEVICE_PROFILE_INCOMPLETE"


def test_build_plan_is_read_only(repo, complete_device):
    ctx = make_ctx(repo)
    plan = BuildService(ctx).build(plan=True)
    assert plan["lunch_target"] == "aosp_testdevice-userdebug"
    assert not (ctx.workspace / "artifacts").exists() or not any(
        (ctx.workspace / "artifacts").iterdir()
    )


def test_build_discovers_images_when_profile_list_is_empty(repo, complete_device):
    ctx = make_ctx(repo)
    service = BuildService(ctx)
    product = service.out_dir / "target" / "product" / "testdevice"
    product.mkdir(parents=True)
    (product / "boot.img").write_text("boot")
    (product / "system.img").write_text("system")
    profile = dict(complete_device)
    profile["images"] = []
    images = service._discover_images(profile)
    assert set(images) == {"boot.img", "system.img"}


def test_build_plan_applies_selected_profile_variant(repo, complete_device):
    ctx = make_ctx(repo, profile="production")
    plan = BuildService(ctx).build(plan=True)
    assert plan["variant"] == "user"
    assert plan["lunch_target"] == "aosp_testdevice-user"
