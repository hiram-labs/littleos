from __future__ import annotations

import json
import shutil

import pytest
from littleos.artifacts.manifest import collect_files, verify_checksums, write_checksums
from littleos.artifacts.service import ArtifactService
from littleos.errors import LittleOSError
from littleos.state import BuildRecord, utc_now

from tests.conftest import make_ctx

BUILD_ID = "20260101T101500Z-a1b2c3d4"


def make_bundle(ctx, build_id: str = BUILD_ID) -> BuildRecord:
    bundle = ctx.workspace / "artifacts" / build_id
    (bundle / "images").mkdir(parents=True)
    (bundle / "images" / "boot.img").write_bytes(b"boot-image")
    (bundle / "metadata").mkdir()
    (bundle / "metadata" / "host.json").write_text('{"os": "test"}')
    manifest = {
        "schema_version": 1,
        "build_id": build_id,
        "project": "littleos",
        "device_codename": "testdevice",
        "product_target": "aosp_testdevice-userdebug",
        "android_release": "14",
        "android_tag": "android-14.0.0_r1",
        "manifest_revision": "refs/tags/android-14.0.0_r1",
        "projects": {},
        "device_profile_hash": "d",
        "effective_config_hash": "e",
        "variant": "userdebug",
        "profile": "development",
        "command": ["aosp_testdevice-userdebug", "userdebug"],
        "release_signed": False,
        "host": {"os": "test", "python": "3.12"},
        "vendor": [],
        "artifacts": collect_files(bundle),
        "started_at": utc_now(),
        "finished_at": utc_now(),
        "result": "success",
        "warnings": [],
    }
    (bundle / "manifest.json").write_text(json.dumps(manifest, indent=2))
    write_checksums(bundle, collect_files(bundle))
    record = BuildRecord(
        build_id=build_id,
        project="littleos",
        mode="local",
        status="completed",
        started_at=utc_now(),
        finished_at=utc_now(),
        device_codename="testdevice",
        product_target="aosp_testdevice-userdebug",
        android_release="14",
        variant="userdebug",
        profile="development",
        source_lock_hash="s",
        effective_config_hash="e",
        device_profile_hash="d",
        log_path=str(ctx.workspace / "logs" / "builds" / f"{build_id}.log"),
        manifest_path=str(bundle / "manifest.json"),
        checksums_path=str(bundle / "checksums.sha256"),
    )
    ctx.state.ensure_dirs()
    ctx.state.save_build(record)
    return record


def test_publish_list_pull_delete(repo):
    ctx = make_ctx(repo)
    make_bundle(ctx)
    service = ArtifactService(ctx)
    result = service.publish(BUILD_ID)
    assert result["catalogue_entry"]["status"] == "published"
    catalogue = ctx.workspace / "artifacts" / "indexes" / f"{BUILD_ID}.json"
    assert catalogue.exists()

    entries = service.list()
    assert entries[0]["build_id"] == BUILD_ID

    with pytest.raises(LittleOSError) as exc:
        service.publish(BUILD_ID)
    assert exc.value.code == "ARTIFACT_EXISTS"

    shutil.rmtree(ctx.workspace / "artifacts" / BUILD_ID)
    service.pull(BUILD_ID)
    assert verify_checksums(ctx.workspace / "artifacts" / BUILD_ID)
    with pytest.raises(LittleOSError) as exc:
        service.pull(BUILD_ID)
    assert exc.value.code == "ARTIFACT_EXISTS"
    service.pull(BUILD_ID, force=True)

    service.delete(BUILD_ID)
    assert not (ctx.workspace / "artifacts" / BUILD_ID).exists()
    assert not catalogue.exists()


def test_verify_detects_local_tamper(repo):
    ctx = make_ctx(repo)
    make_bundle(ctx)
    (ctx.workspace / "artifacts" / BUILD_ID / "images" / "boot.img").write_bytes(b"tampered")
    with pytest.raises(LittleOSError) as exc:
        ArtifactService(ctx).verify(BUILD_ID)
    assert exc.value.code == "ARTIFACT_INTEGRITY_FAILED"


def test_publish_requires_completed_build(repo):
    ctx = make_ctx(repo)
    record = make_bundle(ctx)
    record.status = "failed"
    ctx.state.save_build(record)
    with pytest.raises(LittleOSError) as exc:
        ArtifactService(ctx).publish(BUILD_ID)
    assert exc.value.code == "BUILD_OUTPUT_MISSING"
