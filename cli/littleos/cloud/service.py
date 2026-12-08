"""Cloud lifecycle orchestration over Terraform and AWS adapters."""
from __future__ import annotations

import copy
import json
import shlex
from pathlib import Path
from typing import Any

from ..errors import LittleOSError
from ..logging import utc_now
from ..paths import infrastructure_dir
from .aws import AwsCli
from .naming import (
    artifact_bucket_name,
    default_availability_zone,
    state_bucket_name,
    state_key,
)
from .remote import RemoteRunner, SsmRemoteAdapter
from .terraform import Terraform


class CloudService:
    def __init__(
        self,
        ctx: Any,
        *,
        aws: AwsCli | None = None,
        remote: RemoteRunner | None = None,
        terraform: Terraform | None = None,
    ) -> None:
        self.ctx = ctx
        self.config = ctx.config
        self.aws = aws or AwsCli(ctx)
        self.remote = remote or RemoteRunner(ctx, adapter=SsmRemoteAdapter(ctx, aws=self.aws))
        self._terraform = terraform
        self.environment = str(self.config.get("cloud.environment"))
        self.region = str(self.config.get("cloud.region"))
        self._resolved_cloud: dict[str, Any] | None = None
        self._account: str | None = None

    def _account_id(self) -> str:
        if self._account is None:
            self._account = self.aws.account_id()
        return self._account

    def settings(self) -> dict[str, Any]:
        if self._resolved_cloud is not None:
            return self._resolved_cloud
        cloud = copy.deepcopy(self.config.get("cloud", {}) or {})
        region = str(cloud.get("region") or "")
        project = str(self.config.get("project.name") or "littleos")
        if not cloud.get("artifact_bucket"):
            cloud["artifact_bucket"] = artifact_bucket_name(
                region, self.environment, self._account_id()
            )
        backend = dict(cloud.get("terraform_backend") or {})
        if not backend.get("bucket"):
            backend["bucket"] = state_bucket_name(region, self._account_id())
        if not backend.get("key"):
            backend["key"] = state_key(project, self.environment)
        if not backend.get("region"):
            backend["region"] = region
        cloud["terraform_backend"] = backend
        network = cloud.get("network") or {}
        if not cloud.get("availability_zone") and network.get("mode") == "create":
            cloud["availability_zone"] = default_availability_zone(region)
        self._resolved_cloud = cloud
        return cloud

    @property
    def artifact_bucket(self) -> str:
        return str(self.settings()["artifact_bucket"])

    @property
    def state_bucket(self) -> str:
        return str(self.settings()["terraform_backend"]["bucket"])


    def _tf(self, *, stage: bool = True) -> Terraform:
        if self._terraform is not None:
            return self._terraform
        staging = Terraform(self.ctx, infrastructure_dir(self.ctx.root))
        env_dir = staging.stage_environment(self.environment)
        self._terraform = Terraform(self.ctx, env_dir)
        return self._terraform

    def _backend_config(self) -> dict[str, str]:
        backend = self.settings()["terraform_backend"]
        bucket = backend.get("bucket")
        if not bucket:
            raise LittleOSError(
                "TERRAFORM_BACKEND_MISSING",
                "cloud.terraform_backend.bucket is not configured",
                next_action="run 'littleos cloud bootstrap' and configure the backend",
            )
        return {
            "bucket": str(bucket),
            "key": str(backend.get("key") or state_key("littleos", self.environment)),
            "region": str(backend.get("region") or self.region),
            "encrypt": "true",
        }

    def _require_ready(self, *, need_enabled: bool = True) -> None:
        if need_enabled and not self.config.get("cloud.enabled", False):
            raise LittleOSError(
                "CONFIG_INCOMPLETE",
                "cloud is not enabled",
                next_action="set cloud.enabled=true when you intend to provision AWS resources",
            )
        cloud = self.settings()
        required = {
            "cloud.region": cloud.get("region"),
            "cloud.environment": cloud.get("environment"),
            "cloud.instance_type": cloud.get("instance_type"),
            "cloud.artifact_bucket": cloud.get("artifact_bucket"),
        }
        network = cloud.get("network") or {}
        missing = [key for key, value in required.items() if not value]
        if network.get("mode") == "existing" and not cloud.get("subnet_id"):
            missing.append("cloud.subnet_id")
        if not cloud.get("availability_zone") and network.get("mode") == "create":
            missing.append("cloud.availability_zone")
        if not cloud.get("ami_id"):
            if not cloud.get("ami_owner"):
                missing.append("cloud.ami_id or cloud.ami_owner")
            if not cloud.get("ami_name_filter"):
                missing.append("cloud.ami_name_filter (required when resolving by owner)")
        if missing:
            raise LittleOSError(
                "CONFIG_INCOMPLETE",
                "cloud configuration is incomplete: " + ", ".join(missing),
                next_action="supply concrete values in config/project.json",
            )

    def _variables(self, *, include_storage: bool = True, purge: bool = False) -> dict[str, Any]:
        cloud = self.settings()
        volume = cloud.get("workspace_volume", {})
        network = cloud.get("network", {})
        return {
            "project_name": self.config.get("project.name"),
            "environment": cloud.get("environment"),
            "region": cloud.get("region"),
            "instance_type": cloud.get("instance_type"),
            "ami_id": cloud.get("ami_id"),
            "ami_owner": cloud.get("ami_owner"),
            "ami_name_filter": cloud.get("ami_name_filter"),
            "budget_notification_email": cloud.get("budget_notification_email"),
            "root_volume_gb": cloud.get("root_volume_gb"),
            "workspace_volume_size_gb": volume.get("size_gb"),
            "workspace_volume_type": volume.get("type"),
            "workspace_volume_iops": volume.get("iops"),
            "workspace_volume_throughput": volume.get("throughput_mibps"),
            "availability_zone": cloud.get("availability_zone"),
            "subnet_id": cloud.get("subnet_id"),
            "network_mode": network.get("mode"),
            "network_egress": network.get("egress"),
            "s3_gateway_endpoint": network.get("s3_gateway_endpoint"),
            "vpc_cidr": network.get("vpc_cidr"),
            "subnet_cidr": network.get("subnet_cidr"),
            "artifact_bucket": cloud.get("artifact_bucket"),
            "instance_role_name": cloud.get("instance_role_name"),
            "use_ssm": cloud.get("use_ssm"),
            "public_ip": cloud.get("public_ip"),
            "spot": cloud.get("spot"),
            "down_mode": cloud.get("down_mode"),
            "idle_shutdown_minutes": cloud.get("idle_shutdown_minutes"),
            "budget_monthly_usd": cloud.get("budget_monthly_usd"),
            "include_storage": include_storage,
            "purge_artifacts": purge,
            "artifact_retention_days": self.config.get("artifacts.retention_days"),
            "sse_type": self.config.get("artifacts.sse.type"),
            "kms_key_id": self.config.get("artifacts.sse.kms_key_id"),
            "object_lock_enabled": self.config.get("artifacts.object_lock.enabled"),
            "object_lock_mode": self.config.get("artifacts.object_lock.mode"),
            "object_lock_days": self.config.get("artifacts.object_lock.retention_days"),
        }

    def _write_var_file(self, *, include_storage: bool = True, purge: bool = False) -> Path:
        directory = self.ctx.workspace / "terraform"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.environment}.tfvars.json"
        path.write_text(
            json.dumps(self._variables(include_storage=include_storage, purge=purge), indent=2)
            + "\n",
            encoding="utf-8",
        )
        return path

    def bootstrap(self) -> dict[str, Any]:
        backend = self.settings()["terraform_backend"]
        bucket = backend.get("bucket")
        if not bucket:
            raise LittleOSError(
                "CONFIG_INCOMPLETE",
                "cloud.terraform_backend.bucket must be configured before bootstrap",
            )
        head = self.aws._run(["s3api", "head-bucket", "--bucket", str(bucket)])
        if head.returncode == 0:
            self._verify_state_bucket(str(bucket), backend)
            return {"bucket": bucket, "existing": True}
        if self._terraform is None:
            source = infrastructure_dir(self.ctx.root) / "bootstrap"
            target = self.ctx.workspace / "terraform" / "bootstrap"
            import shutil

            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(source, target)
            tf = Terraform(self.ctx, target)
        else:
            tf = self._terraform
        tf.require_supported_version()
        tf.init()
        var_file = self.ctx.workspace / "terraform" / "bootstrap.tfvars.json"
        var_file.parent.mkdir(parents=True, exist_ok=True)
        var_file.write_text(
            json.dumps(
                {
                    "bucket": bucket,
                    "region": backend.get("region") or self.region,
                    "kms_key_id": backend.get("kms_key_id"),
                    "project_name": self.config.get("project.name"),
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        plan_file = self.ctx.workspace / "terraform" / "bootstrap.tfplan"
        plan = tf.plan(var_file=var_file, out=plan_file)
        if plan.returncode != 0:
            raise LittleOSError(
                "TERRAFORM_PLAN_FAILED",
                "terraform bootstrap plan failed",
                details=plan.to_dict(),
            )
        apply = tf.apply(plan_file)
        if apply.returncode != 0:
            raise LittleOSError(
                "TERRAFORM_PLAN_FAILED",
                "terraform bootstrap apply failed",
                state_changed=True,
                details=apply.to_dict(),
            )
        self._verify_state_bucket(str(bucket), backend)
        return {"bucket": bucket, "state_directory": str(tf.working_dir)}

    def _verify_state_bucket(self, bucket: str, backend: dict[str, Any]) -> None:
        versioning = self.aws._json(
            self.aws._run(
                ["s3api", "get-bucket-versioning", "--bucket", bucket]
            )
        )
        if versioning.get("Status") != "Enabled":
            raise LittleOSError(
                "TERRAFORM_BACKEND_MISSING", f"state bucket {bucket} does not have versioning enabled"
            )
        encryption = self.aws._json(
            self.aws._run(
                ["s3api", "get-bucket-encryption", "--bucket", bucket]
            )
        )
        if not encryption.get("ServerSideEncryptionConfiguration"):
            raise LittleOSError(
                "TERRAFORM_BACKEND_MISSING", f"state bucket {bucket} is not encrypted"
            )
        self.aws._json(
            self.aws._run(
                ["s3api", "get-public-access-block", "--bucket", bucket]
            )
        )

    def validate(self) -> dict[str, Any]:
        self._require_ready(need_enabled=False)
        identity = self.aws.identity()
        tf = self._tf()
        version = tf.require_supported_version()
        quotas: dict[str, Any] = {}
        try:
            instance_type = self.config.get("cloud.instance_type")
            if instance_type:
                quota = self.aws.vcpu_quota()
                needed = self.aws.instance_vcpus(str(instance_type))
                quotas = {"quota": quota, "needed": needed, "sufficient": needed <= quota}
        except LittleOSError:
            quotas = {"error": "unable to read vCPU service quota"}
        tf.init(self._backend_config())
        fmt = tf.fmt_check()
        if fmt.returncode != 0:
            raise LittleOSError(
                "TERRAFORM_PLAN_FAILED",
                "terraform fmt check failed; run 'terraform fmt -recursive infrastructure/aws'",
                details=fmt.to_dict(),
            )
        validation = tf.validate()
        if validation.returncode != 0:
            raise LittleOSError(
                "TERRAFORM_PLAN_FAILED",
                "terraform validate failed",
                details=validation.to_dict(),
            )
        cloud = self.settings()
        return {
            "identity": identity,
            "terraform_version": version,
            "region": self.region,
            "resolved": {
                "instance_type": cloud.get("instance_type"),
                "availability_zone": cloud.get("availability_zone"),
                "ami_id": cloud.get("ami_id"),
                "ami_owner": cloud.get("ami_owner"),
                "ami_name_filter": cloud.get("ami_name_filter"),
                "artifact_bucket": cloud.get("artifact_bucket"),
                "state_bucket": cloud.get("terraform_backend", {}).get("bucket"),
                "state_key": cloud.get("terraform_backend", {}).get("key"),
            },
            "quotas": quotas,
        }

    def _plan(self, *, include_storage: bool = True, purge: bool = False) -> dict[str, Any]:
        backend = self._backend_config()
        tf = self._tf()
        tf.init(backend)
        var_file = self._write_var_file(include_storage=include_storage, purge=purge)
        plan_file = self.ctx.workspace / "terraform" / "plans" / f"{self.environment}.tfplan"
        result = tf.plan(var_file=var_file, out=plan_file)
        if result.returncode != 0:
            raise LittleOSError(
                "TERRAFORM_PLAN_FAILED",
                "terraform plan failed",
                details=result.to_dict(),
            )
        changes = self._summarise_plan(tf.show_json(plan_file))
        return {"plan_file": str(plan_file), "changes": changes, "output": result.stdout}

    def _summarise_plan(self, plan: dict[str, Any]) -> dict[str, int]:
        counts = {"create": 0, "update": 0, "delete": 0, "replace": 0}
        for change in plan.get("resource_changes", []):
            actions = change.get("change", {}).get("actions", [])
            if actions == ["create"]:
                counts["create"] += 1
            elif actions == ["update"]:
                counts["update"] += 1
            elif actions == ["delete"]:
                counts["delete"] += 1
            elif "create" in actions and "delete" in actions:
                counts["replace"] += 1
        return counts

    def plan(self) -> dict[str, Any]:
        self._require_ready(need_enabled=False)
        return self._plan()

    def cost_summary(self) -> dict[str, Any]:
        cloud = self.config.get("cloud", {})
        volume = cloud.get("workspace_volume", {})
        network = cloud.get("network", {})
        return {
            "instance_type": cloud.get("instance_type"),
            "region": cloud.get("region"),
            "spot": bool(cloud.get("spot")),
            "root_volume_gb": cloud.get("root_volume_gb"),
            "workspace_volume_gb": volume.get("size_gb"),
            "workspace_volume_type": volume.get("type"),
            "nat_gateway": network.get("egress") == "nat_gateway",
            "idle_shutdown_minutes": cloud.get("idle_shutdown_minutes"),
            "budget_monthly_usd": cloud.get("budget_monthly_usd"),
            "note": "Actual AWS prices vary; this is a resource summary, not a price quote.",
        }

    def up(self) -> dict[str, Any]:
        self._require_ready()
        planned = self._plan()
        tf = self._tf()
        apply = tf.apply(Path(planned["plan_file"]))
        if apply.returncode != 0:
            raise LittleOSError(
                "TERRAFORM_PLAN_FAILED",
                "terraform apply failed",
                state_changed=True,
                details=apply.to_dict(),
            )
        outputs = tf.output()
        self._wait_for_instance(outputs)
        state = {
            "schema_version": 1,
            "environment": self.environment,
            "region": self.region,
            "instance_id": outputs.get("instance_id"),
            "instance_type": outputs.get("instance_type"),
            "ami_id": outputs.get("ami_id"),
            "volume_id": outputs.get("workspace_volume_id"),
            "availability_zone": outputs.get("availability_zone"),
            "artifact_bucket": outputs.get("artifact_bucket"),
            "state_bucket": self.state_bucket,
            "subnet_id": outputs.get("subnet_id"),
            "ssm_ready": True,
            "terraform_outputs": outputs,
        }
        self.ctx.state.save_cloud_state(state)
        self._validate_terraform_outputs(outputs)
        return {"outputs": outputs, "cost": self.cost_summary(), "changes": planned["changes"]}

    def _validate_terraform_outputs(self, outputs: dict[str, Any]) -> None:
        import jsonschema

        from ..config import load_schema

        schema = load_schema(self.ctx.root, "terraform-outputs.schema.json")
        try:
            jsonschema.Draft202012Validator(schema).validate(outputs)
        except jsonschema.ValidationError as exc:
            raise LittleOSError(
                "CLOUD_INSTANCE_NOT_READY",
                f"Terraform outputs do not match the contract: {exc.message}",
            ) from None

    def _wait_for_instance(self, outputs: dict[str, Any], attempts: int = 60) -> None:
        instance_id = outputs.get("instance_id")
        if not instance_id:
            raise LittleOSError(
                "CLOUD_INSTANCE_NOT_READY", "Terraform did not return an instance ID"
            )
        import time

        for _ in range(attempts):
            info = self.aws.describe_instance(str(instance_id))
            state = info.get("State", {}).get("Name")
            if state == "running" and self.aws.ssm_online(str(instance_id)):
                return
            time.sleep(5)
        raise LittleOSError(
            "CLOUD_INSTANCE_NOT_READY",
            f"instance {instance_id} did not become running with SSM online",
        )

    def prepare(self) -> dict[str, Any]:
        state = self.ctx.state.load_cloud_state()
        if not state or not state.get("instance_id"):
            raise LittleOSError(
                "CLOUD_INSTANCE_NOT_READY", "no cloud instance is recorded; run 'littleos cloud up'"
            )
        config_snapshot = self.config.redacted()
        import base64
        import shlex

        payload = base64.b64encode(json.dumps(config_snapshot).encode("utf-8")).decode("ascii")
        adapter = self.remote.adapter if hasattr(self.remote, "adapter") else None
        if adapter is None:
            raise LittleOSError("INTERNAL_ERROR", "remote adapter is not configured")
        if hasattr(adapter, "deploy_runner"):
            bucket = self.artifact_bucket
            bundle, digest = self._runner_bundle()
            project = str(self.config.get("project.name"))
            key = f"projects/{project}/tooling/runner/{digest}.tar.gz"
            uri = f"s3://{bucket}/{key}"
            upload = self.aws._run(
                ["s3", "cp", str(bundle), uri, "--only-show-errors"], timeout=1800
            )
            if upload.returncode != 0:
                raise LittleOSError(
                    "AWS_PERMISSION_DENIED",
                    f"failed to upload runner bundle to {uri}",
                    details=upload.to_dict(),
                )
            presign = self.aws._run(["s3", "presign", uri, "--expires-in", "3600"])
            if presign.returncode != 0:
                raise LittleOSError(
                    "AWS_PERMISSION_DENIED",
                    f"failed to create a download URL for {uri}",
                    details=presign.to_dict(),
                )
            url = presign.stdout.strip()
            command = (
                "set -Eeuo pipefail\n"
                "tmp=/tmp/littleos-runner.tar.gz\n"
                f"curl -fsSL {shlex.quote(url)} -o \"$tmp\"\n"
                f"echo {shlex.quote(digest + '  ' + '/tmp/littleos-runner.tar.gz')} | sha256sum -c -\n"
                "rm -rf /opt/littleos\n"
                "mkdir -p /opt/littleos\n"
                "tar -xzf \"$tmp\" -C /opt/littleos\n"
                f"bash /opt/littleos/scripts/cloud/prepare_instance.sh {shlex.quote(payload)}\n"
            )
            adapter.deploy_runner(command)
            return {
                "instance_id": state["instance_id"],
                "prepared": True,
                "runner_bundle": uri,
                "runner_sha256": digest,
            }
        adapter.prepare(payload)
        return {"instance_id": state["instance_id"], "prepared": True}

    def sync_source(self) -> dict[str, Any]:
        self._require_ready()
        adapter = self.remote.adapter if hasattr(self.remote, "adapter") else None
        exec_cli = getattr(adapter, "exec_cli", None)
        deploy = getattr(adapter, "deploy_runner", None)
        if exec_cli is None or deploy is None:
            raise LittleOSError(
                "INTERNAL_ERROR", "remote adapter cannot prepare remote source"
            )
        exec_cli(["source", "sync"])
        exec_cli(["vendor", "acquire"])
        exec_cli(["vendor", "verify"])
        exec_cli(["source", "lock"])

        project = str(self.config.get("project.name"))
        key = f"projects/{project}/{self.environment}/state/source-lock.json"
        uri = f"s3://{self.artifact_bucket}/{key}"
        remote_path = "/mnt/littleos/workspace/state/source-lock.json"
        deploy(
            "set -Eeuo pipefail\n"
            f"aws s3 cp {shlex.quote(remote_path)} {shlex.quote(uri)} "
            f"--region {shlex.quote(self.region)} --only-show-errors"
        )
        local_path = self.ctx.workspace / "state" / "source-lock.remote.json"
        local_path.parent.mkdir(parents=True, exist_ok=True)
        download = self.aws._run(
            ["s3", "cp", uri, str(local_path), "--only-show-errors"], timeout=300
        )
        if download.returncode != 0:
            raise LittleOSError(
                "SOURCE_SYNC_FAILED",
                f"failed to download remote source lock from {uri}",
                details=download.to_dict(),
            )
        try:
            lock = json.loads(local_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise LittleOSError(
                "SOURCE_SYNC_FAILED",
                "remote source lock is unreadable",
                details={"error": str(exc)},
            ) from None
        finally:
            local_path.unlink(missing_ok=True)
            self.aws._run(["s3", "rm", uri, "--only-show-errors"], timeout=120)
        if not isinstance(lock, dict) or not lock.get("manifest_commit"):
            raise LittleOSError(
                "SOURCE_SYNC_FAILED", "remote source lock is incomplete"
            )
        self.ctx.state.save_source_lock(lock)
        return lock

    def _runner_bundle(self) -> tuple[Path, str]:
        import os
        import tarfile

        from ..util import sha256_file

        excluded = {
            ".git",
            ".venv",
            "workspace",
            "node_modules",
            "__pycache__",
            ".mypy_cache",
            ".pytest_cache",
            ".ruff_cache",
            ".terraform",
            "dist",
            ".vite",
        }
        cache = self.ctx.workspace / "cache" / "runner"
        cache.mkdir(parents=True, exist_ok=True)
        temp = cache / f".runner-{os.getpid()}.tar.gz"
        with tarfile.open(temp, "w:gz") as archive:
            for path in sorted(self.ctx.root.rglob("*")):
                relative = path.relative_to(self.ctx.root)
                if any(part in excluded or part.endswith(".egg-info") for part in relative.parts):
                    continue
                if path.suffix == ".pyc":
                    continue
                archive.add(path, arcname=relative.as_posix(), recursive=False)
        digest = sha256_file(temp)
        final = cache / f"{digest}.tar.gz"
        temp.replace(final)
        return final, digest

    def status(self) -> dict[str, Any]:
        state = self.ctx.state.load_cloud_state() or {}
        outputs: dict[str, Any] = {}
        tf = self._terraform
        if tf is not None:
            outputs = tf.output()
        instance_state = None
        if state.get("instance_id"):
            try:
                info = self.aws.describe_instance(str(state["instance_id"]))
                instance_state = info.get("State", {}).get("Name")
            except LittleOSError:
                instance_state = "unknown"
        active: list[str] = []
        idle: dict[str, Any] | None = None
        try:
            active = self.remote.active_units()
            idle = self.remote.idle_state()
        except LittleOSError:
            active = []
        return {
            "environment": self.environment,
            "region": self.region,
            "terraform_outputs": outputs or state.get("terraform_outputs"),
            "instance_state": instance_state,
            "ssm_ready": bool(state.get("ssm_ready")),
            "active_build_units": active,
            "idle_shutdown": idle,
        }

    def down(self, *, stop_active_build: bool = False) -> dict[str, Any]:
        state = self.ctx.state.load_cloud_state()
        if not state or not state.get("instance_id"):
            raise LittleOSError(
                "CLOUD_INSTANCE_NOT_READY", "no cloud instance is recorded"
            )
        from ..locks import cloud_lock

        with cloud_lock(self.ctx.workspace, self.ctx.operation.id if self.ctx.operation else None):
            try:
                active = self.remote.active_units()
            except LittleOSError:
                active = []
            if active and not stop_active_build:
                raise LittleOSError(
                    "CLOUD_BUILD_ACTIVE",
                    f"active build unit(s) on the instance: {', '.join(active)}",
                    next_action="wait for completion or pass --stop-active-build with confirmation",
                    details={"active": active},
                )
            instance_id = str(state["instance_id"])
            mode = self.config.get("cloud.down_mode", "stop")
            if mode == "terminate":
                self.aws.terminate_instance(instance_id)
            else:
                self.aws.stop_instance(instance_id)
            state["instance_state"] = "stopping" if mode == "stop" else "shutting-down"
            self.ctx.state.save_cloud_state(state)
            return {
                "instance_id": instance_id,
                "mode": mode,
                "note": "Persistent workspace volume and S3 artifacts are preserved; storage and network costs may continue.",
            }

    def destroy(
        self, *, include_storage: bool = False, purge: bool = False
    ) -> dict[str, Any]:
        backend = self._backend_config()
        tf = self._tf()
        tf.init(backend)
        var_file = self._write_var_file(include_storage=include_storage, purge=purge)
        if include_storage:
            if purge:
                self._purge_bucket()
            else:
                self._ensure_bucket_empty()
        targets = None
        if not include_storage:
            targets = [
                "module.build_instance",
                "module.network",
                "module.iam",
                "module.budget",
            ]
        plan_file = self.ctx.workspace / "terraform" / "plans" / f"{self.environment}.destroy.tfplan"
        plan_result = tf.plan_destroy(var_file=var_file, out=plan_file, targets=targets)
        changes = (
            self._summarise_plan(tf.show_json(plan_file))
            if plan_result.returncode == 0
            else {}
        )
        if plan_result.returncode != 0:
            raise LittleOSError(
                "TERRAFORM_PLAN_FAILED",
                "terraform destroy plan failed",
                details=plan_result.to_dict(),
            )
        destroyed = tf.destroy(plan_file=plan_file)
        if destroyed.returncode != 0:
            raise LittleOSError(
                "TERRAFORM_PLAN_FAILED",
                "terraform destroy failed",
                state_changed=True,
                details=destroyed.to_dict(),
            )
        if include_storage:
            bucket = self.artifact_bucket
            head = self.aws._run(["s3api", "head-bucket", "--bucket", bucket])
            if head.returncode == 0:
                raise LittleOSError(
                    "TERRAFORM_PLAN_FAILED",
                    f"artifact bucket still exists after destroy: {bucket}",
                    next_action=(
                        "check the destroy log and whether the bucket is unmanaged; "
                        "remove it manually only after verifying its contents"
                    ),
                    state_changed=True,
                    details=head.to_dict(),
                )
        state = self.ctx.state.load_cloud_state() or {}
        if include_storage:
            state["instance_id"] = None
            state["volume_id"] = None
        else:
            state["instance_id"] = None
        state["instance_state"] = "destroyed"
        self.ctx.state.save_cloud_state(state)
        retained: dict[str, Any] = {"state_bucket": self.state_bucket}
        if not include_storage:
            retained.update(
                {
                    "artifact_bucket": self.artifact_bucket,
                    "workspace_volume_id": state.get("volume_id"),
                }
            )
        return {
            "changes": changes,
            "include_storage": include_storage,
            "retained": retained,
        }

    def _ensure_bucket_empty(self) -> None:
        bucket = self.artifact_bucket
        if not bucket:
            return
        result = self.aws._run(
            ["s3api", "list-object-versions", "--bucket", str(bucket), "--max-keys", "1"]
        )
        if result.returncode != 0:
            return
        data = self._result_json(result)
        if data.get("Versions") or data.get("DeleteMarkers"):
            raise LittleOSError(
                "CONFIG_INCOMPLETE",
                f"artifact bucket {bucket} is not empty; refusing destruction without --purge",
                next_action="rerun with --include-storage --purge to delete all objects and versions",
            )
        uploads = self.aws._run(
            ["s3api", "list-multipart-uploads", "--bucket", str(bucket)]
        )
        if uploads.returncode == 0 and self._result_json(uploads).get("Uploads"):
            raise LittleOSError(
                "CONFIG_INCOMPLETE",
                f"artifact bucket {bucket} has incomplete uploads; refusing destruction without --purge",
                next_action="rerun with --include-storage --purge to abort uploads",
            )

    def _purge_bucket(self) -> None:
        bucket = self.artifact_bucket
        if not bucket:
            return
        head = self.aws._run(["s3api", "head-bucket", "--bucket", bucket])
        if head.returncode != 0:
            return
        self._abort_multipart_uploads(bucket)
        key_marker: str | None = None
        version_marker: str | None = None
        while True:
            args = [
                "s3api",
                "list-object-versions",
                "--bucket",
                bucket,
                "--max-keys",
                "1000",
            ]
            if key_marker:
                args += ["--key-marker", key_marker]
            if version_marker:
                args += ["--version-id-marker", version_marker]
            result = self.aws._run(args)
            if result.returncode != 0:
                raise LittleOSError(
                    "AWS_PERMISSION_DENIED",
                    f"failed to list object versions in artifact bucket {bucket}",
                    next_action="grant s3:ListBucketVersions and s3:DeleteObjectVersion on the bucket",
                    details=result.to_dict(),
                )
            data = self._result_json(result)
            entries = list(data.get("Versions") or []) + list(
                data.get("DeleteMarkers") or []
            )
            objects = [
                {"Key": str(entry["Key"]), "VersionId": str(entry["VersionId"])}
                for entry in entries
                if isinstance(entry, dict)
                and entry.get("Key")
                and entry.get("VersionId")
            ]
            if objects:
                deleted = self.aws._run(
                    [
                        "s3api",
                        "delete-objects",
                        "--bucket",
                        bucket,
                        "--delete",
                        json.dumps({"Objects": objects, "Quiet": True}),
                    ]
                )
                if deleted.returncode != 0:
                    raise LittleOSError(
                        "AWS_PERMISSION_DENIED",
                        f"failed to delete object versions in artifact bucket {bucket}",
                        next_action=(
                            "grant s3:DeleteObjectVersion on the bucket; object lock "
                            "retention must expire before locked objects can be removed"
                        ),
                        details=deleted.to_dict(),
                    )
            if not data.get("IsTruncated"):
                return
            key_marker = data.get("NextKeyMarker")
            version_marker = data.get("NextVersionIdMarker")
            if not key_marker:
                return

    def _abort_multipart_uploads(self, bucket: str) -> None:
        key_marker: str | None = None
        upload_marker: str | None = None
        while True:
            args = ["s3api", "list-multipart-uploads", "--bucket", bucket]
            if key_marker:
                args += ["--key-marker", key_marker]
            if upload_marker:
                args += ["--upload-id-marker", upload_marker]
            result = self.aws._run(args)
            if result.returncode != 0:
                return
            data = self._result_json(result)
            uploads = data.get("Uploads") or []
            for upload in uploads:
                if not isinstance(upload, dict) or not upload.get("Key"):
                    continue
                aborted = self.aws._run(
                    [
                        "s3api",
                        "abort-multipart-upload",
                        "--bucket",
                        bucket,
                        "--key",
                        str(upload["Key"]),
                        "--upload-id",
                        str(upload.get("UploadId") or ""),
                    ]
                )
                if aborted.returncode != 0:
                    raise LittleOSError(
                        "AWS_PERMISSION_DENIED",
                        f"failed to abort an incomplete upload in artifact bucket {bucket}",
                        next_action="grant s3:AbortMultipartUpload on the bucket",
                        details=aborted.to_dict(),
                    )
            if not data.get("IsTruncated"):
                return
            key_marker = data.get("NextKeyMarker")
            upload_marker = data.get("NextUploadIdMarker")
            if not key_marker:
                return

    @staticmethod
    def _result_json(result: Any) -> dict[str, Any]:
        raw = getattr(result, "stdout", "") or "{}"
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    def recommend(self) -> dict[str, Any]:
        instance_type = self.config.get("cloud.instance_type")
        if not instance_type:
            raise LittleOSError(
                "CONFIG_INCOMPLETE",
                "cloud.instance_type is not configured; no recommendation is made without requirements",
                next_action="configure cloud requirements, then rerun 'littleos cloud recommend'",
            )
        result = self.aws._json(
            self.aws._run(
                [
                    "ec2",
                    "describe-instance-types",
                    "--instance-types",
                    str(instance_type),
                    "--query",
                    "InstanceTypes[0].{vcpus:VCpuInfo.DefaultVCpus,memory:MemoryInfo.SizeInMiB,type:InstanceType}",
                ]
            )
        )
        return {
            "instance_type": instance_type,
            "aws_data": result,
            "timestamp": utc_now(),
            "source": "aws ec2 describe-instance-types",
        }
