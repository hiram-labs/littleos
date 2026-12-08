from __future__ import annotations

import json
import tarfile
from pathlib import Path
from types import SimpleNamespace

from littleos.cloud.service import CloudService

from tests.conftest import make_ctx, write_project


class _AwsIdentity:
    def __init__(self, lock: dict | None = None) -> None:
        self.lock = lock

    def account_id(self) -> str:
        return "123456789012"

    def _run(self, args: list[str], *, timeout: int | None = None):
        if args[:2] == ["s3", "cp"] and self.lock is not None:
            Path(args[3]).write_text(json.dumps(self.lock), encoding="utf-8")
        return SimpleNamespace(returncode=0, to_dict=lambda: {"args": args})


def test_runner_bundle_excludes_runtime_data(repo):
    (repo / ".venv").mkdir()
    (repo / ".venv" / "marker").write_text("x")
    (repo / "workspace").mkdir()
    (repo / "workspace" / "marker").write_text("x")
    ctx = make_ctx(repo)
    bundle, digest = CloudService(ctx)._runner_bundle()
    assert bundle.exists()
    assert len(digest) == 64
    with tarfile.open(bundle, "r:gz") as archive:
        names = archive.getnames()
    assert "scripts/android/build.sh" in names
    assert not any(name.startswith(".venv") for name in names)
    assert not any(name.startswith("workspace") for name in names)


def test_backend_config_derives_state_bucket(repo):
    ctx = make_ctx(repo)
    service = CloudService(ctx, aws=_AwsIdentity())  # type: ignore[arg-type]
    config = service._backend_config()
    assert config["bucket"] == "littleos-tfstate-123456789012-eu-west-2"
    assert config["key"] == "littleos/development/terraform.tfstate"
    assert config["region"] == "eu-west-2"


def test_backend_config_uses_explicit_bucket(repo):
    write_project(repo, {"cloud": {"terraform_backend": {"bucket": "explicit-state"}}})
    ctx = make_ctx(repo)
    config = CloudService(ctx, aws=_AwsIdentity())._backend_config()  # type: ignore[arg-type]
    assert config["bucket"] == "explicit-state"
    assert config["key"] == "littleos/development/terraform.tfstate"


def test_cloud_defaults_resolve_region_resources(repo):
    ctx = make_ctx(repo)
    service = CloudService(ctx, aws=_AwsIdentity())  # type: ignore[arg-type]
    settings = service.settings()
    assert settings["instance_type"] == "m6i.8xlarge"
    assert settings["artifact_bucket"] == (
        "littleos-artifacts-123456789012-eu-west-2-development"
    )
    assert settings["availability_zone"] == "eu-west-2a"
    assert settings["terraform_backend"]["bucket"] == (
        "littleos-tfstate-123456789012-eu-west-2"
    )


class _RemoteAdapter:
    def __init__(self, lock: dict) -> None:
        self.lock = lock
        self.calls: list[list[str]] = []
        self.deployed: list[str] = []

    def exec_cli(self, args: list[str]) -> str:
        self.calls.append(args)
        return ""

    def deploy_runner(self, command: str) -> None:
        self.deployed.append(command)


def test_cloud_source_sync_saves_remote_lock(repo):
    write_project(repo, {"cloud": {"enabled": True}})
    ctx = make_ctx(repo)
    lock = {
        "schema_version": 1,
        "created_at": "2026-01-01T00:00:00Z",
        "manifest_url": "https://example.invalid/manifest",
        "manifest_branch": "main",
        "manifest_revision": "refs/tags/android-14.0.0_r1",
        "manifest_commit": "abc123",
        "projects": {"platform/build": "deadbeef"},
        "dirty": False,
    }
    adapter = _RemoteAdapter(lock)
    service = CloudService(
        ctx,
        aws=_AwsIdentity(lock),  # type: ignore[arg-type]
        remote=SimpleNamespace(adapter=adapter),  # type: ignore[arg-type]
    )
    result = service.sync_source()
    assert result == lock
    assert adapter.calls == [
        ["source", "sync"],
        ["vendor", "acquire"],
        ["vendor", "verify"],
        ["source", "lock"],
    ]
    assert adapter.deployed and "source-lock.json" in adapter.deployed[0]
    assert ctx.state.load_source_lock() == lock


class _DestroyTerraform:
    def __init__(self, returncode: int) -> None:
        self.returncode = returncode
        self.destroyed = False

    def init(self, backend):
        return None

    def plan_destroy(self, *, var_file, out, targets=None):
        from littleos.executor import CommandResult

        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("plan")
        return CommandResult(["terraform", "plan"], 0)

    def show_json(self, plan_file):
        return {}

    def destroy(self, *, plan_file=None, var_file=None, targets=None):
        from littleos.executor import CommandResult

        self.destroyed = True
        return CommandResult(["terraform", "destroy"], self.returncode, stderr="destroy failed")


class _DestroyAws(_AwsIdentity):
    def __init__(self, bucket_exists: bool) -> None:
        super().__init__()
        self.bucket_exists = bucket_exists

    def _run(self, args: list[str], *, timeout: int | None = None):
        from types import SimpleNamespace

        if args[:2] == ["s3api", "head-bucket"]:
            return SimpleNamespace(
                returncode=0 if self.bucket_exists else 1,
                to_dict=lambda: {"args": args},
            )
        return super()._run(args, timeout=timeout)


def test_purge_bucket_deletes_all_versions_and_delete_markers(repo):
    class _VersionedAws(_AwsIdentity):
        def __init__(self) -> None:
            super().__init__()
            self.deleted: list[dict] = []
            self.pages = [
                {
                    "Versions": [{"Key": "builds/a", "VersionId": "v1"}],
                    "DeleteMarkers": [{"Key": "builds/b", "VersionId": "v2"}],
                },
                {},
            ]

        def _run(self, args: list[str], *, timeout: int | None = None):
            if args[:2] == ["s3api", "head-bucket"]:
                return SimpleNamespace(returncode=0, to_dict=lambda: {"args": args})
            if args[:2] == ["s3api", "list-object-versions"]:
                data = self.pages.pop(0) if self.pages else {}
                return SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps(data),
                    to_dict=lambda: {"args": args},
                )
            if args[:2] == ["s3api", "delete-objects"]:
                payload = json.loads(args[args.index("--delete") + 1])
                self.deleted.extend(payload["Objects"])
                return SimpleNamespace(returncode=0, to_dict=lambda: {"args": args})
            return SimpleNamespace(
                returncode=0, stdout="{}", to_dict=lambda: {"args": args}
            )

    ctx = make_ctx(repo)
    aws = _VersionedAws()
    service = CloudService(ctx, aws=aws)  # type: ignore[arg-type]
    service._purge_bucket()
    assert aws.deleted == [
        {"Key": "builds/a", "VersionId": "v1"},
        {"Key": "builds/b", "VersionId": "v2"},
    ]


def test_cloud_destroy_fails_when_terraform_apply_fails(repo):
    import pytest
    from littleos.errors import LittleOSError

    ctx = make_ctx(repo)
    service = CloudService(
        ctx,
        aws=_DestroyAws(bucket_exists=False),  # type: ignore[arg-type]
        terraform=_DestroyTerraform(returncode=1),  # type: ignore[arg-type]
    )
    with pytest.raises(LittleOSError) as caught:
        service.destroy(include_storage=False)
    assert "terraform destroy failed" in caught.value.message
    assert caught.value.state_changed is True
    assert caught.value.details["stderr_tail"] == "destroy failed"


def test_cloud_destroy_fails_when_artifact_bucket_survives(repo):
    import pytest
    from littleos.errors import LittleOSError

    ctx = make_ctx(repo)
    service = CloudService(
        ctx,
        aws=_DestroyAws(bucket_exists=True),  # type: ignore[arg-type]
        terraform=_DestroyTerraform(returncode=0),  # type: ignore[arg-type]
    )
    with pytest.raises(LittleOSError) as caught:
        service.destroy(include_storage=True, purge=True)
    assert "artifact bucket still exists" in caught.value.message
