"""AWS CLI adapter with structured errors."""
from __future__ import annotations

import json
import time
from typing import Any

from ..errors import LittleOSError
from ..executor import CommandResult, Executor


class AwsCli:
    def __init__(self, ctx: Any, *, executor: Executor | None = None) -> None:
        self.ctx = ctx
        self.executor = executor or ctx.executor
        self.region = ctx.config.get("cloud.region")

    def _run(
        self,
        args: list[str],
        *,
        fail_code: str = "AWS_PERMISSION_DENIED",
        check: bool = False,
        timeout: float = 300,
    ) -> CommandResult:
        base = ["aws", *args, "--output", "json"]
        if self.region:
            base += ["--region", str(self.region)]
        return self.executor.run(base, fail_code=fail_code, check=check, timeout=timeout)

    def _json(self, result: CommandResult) -> Any:
        if result.returncode != 0:
            message = (result.stderr or "").strip()
            code = "AWS_AUTH_FAILED" if "Unable to locate credentials" in message else "AWS_PERMISSION_DENIED"
            raise LittleOSError(code, f"AWS call failed: {message.splitlines()[-1:] or ['unknown error']}")
        return json.loads(result.stdout or "{}")

    def identity(self) -> dict[str, Any]:
        result = self._run(["sts", "get-caller-identity"])
        return self._json(result)

    def account_id(self) -> str:
        account = self.identity().get("Account")
        if not account:
            raise LittleOSError(
                "AWS_AUTH_FAILED", "AWS caller identity did not include an account ID"
            )
        return str(account)

    def instance_vcpus(self, instance_type: str) -> int:
        result = self._run(
            [
                "ec2",
                "describe-instance-types",
                "--instance-types",
                instance_type,
                "--query",
                "InstanceTypes[0].VCpuInfo.DefaultVCpus",
            ]
        )
        data = self._json(result)
        return int(data or 0)

    def vcpu_quota(self) -> float:
        result = self._run(
            [
                "service-quotas",
                "get-service-quota",
                "--service-code",
                "ec2",
                "--quota-code",
                "L-1216C47A",
                "--query",
                "Quota.Value",
            ]
        )
        data = self._json(result)
        return float(data or 0)

    def describe_instance(self, instance_id: str) -> dict[str, Any]:
        result = self._run(
            [
                "ec2",
                "describe-instances",
                "--instance-ids",
                instance_id,
                "--query",
                "Reservations[0].Instances[0]",
            ]
        )
        return self._json(result) or {}

    def describe_volume(self, volume_id: str) -> dict[str, Any]:
        result = self._run(
            ["ec2", "describe-volumes", "--volume-ids", volume_id, "--query", "Volumes[0]"]
        )
        return self._json(result) or {}

    def stop_instance(self, instance_id: str) -> None:
        self._json(self._run(["ec2", "stop-instances", "--instance-ids", instance_id]))

    def terminate_instance(self, instance_id: str) -> None:
        self._json(self._run(["ec2", "terminate-instances", "--instance-ids", instance_id]))

    def ssm_online(self, instance_id: str) -> bool:
        result = self._run(
            [
                "ssm",
                "describe-instance-information",
                "--filters",
                f"Key=InstanceIds,Values={instance_id}",
                "--query",
                "InstanceInformationList[0].PingStatus",
            ]
        )
        if result.returncode != 0:
            return False
        return "Online" in result.stdout

    def send_command(
        self,
        instance_id: str,
        command: str,
        *,
        timeout_seconds: int = 60,
        poll_timeout: int = 120,
    ) -> dict[str, Any]:
        payload = {
            "DocumentName": "AWS-RunShellScript",
            "InstanceIds": [instance_id],
            "Comment": "littleos",
            "TimeoutSeconds": timeout_seconds,
            "Parameters": {"commands": [command]},
        }
        result = self._run(
            ["ssm", "send-command", "--cli-input-json", json.dumps(payload)]
        )
        data = self._json(result)
        command_id = data.get("Command", {}).get("CommandId")
        if not command_id:
            raise LittleOSError("CLOUD_INSTANCE_NOT_READY", "SSM did not return a command ID")
        deadline = time.monotonic() + poll_timeout
        while time.monotonic() < deadline:
            invocation = self._run(
                [
                    "ssm",
                    "get-command-invocation",
                    "--command-id",
                    command_id,
                    "--instance-id",
                    instance_id,
                ]
            )
            if invocation.returncode == 0:
                details = json.loads(invocation.stdout or "{}")
                status = details.get("Status")
                if status not in {"Pending", "InProgress", "Delayed"}:
                    return details
            time.sleep(2)
        raise LittleOSError(
            "CLOUD_INSTANCE_NOT_READY",
            f"SSM command {command_id} did not complete within {poll_timeout}s",
        )
