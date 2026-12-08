from __future__ import annotations

from typing import Any

import pytest
from littleos.cloud.remote import SsmRemoteAdapter
from littleos.errors import LittleOSError

from tests.conftest import make_ctx


class FakeAws:
    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result
        self.commands: list[str] = []

    def send_command(self, instance_id: str, command: str, **kwargs: Any) -> dict[str, Any]:
        self.commands.append(command)
        return self.result


def test_deploy_runner_wraps_command_in_bash(repo):
    aws = FakeAws({"Status": "Success"})
    adapter = SsmRemoteAdapter(make_ctx(repo), aws=aws, instance_id="i-123")
    adapter.deploy_runner("set -Eeuo pipefail\necho hi")
    assert aws.commands
    assert aws.commands[0].startswith("bash -c ")
    assert "set -Eeuo pipefail" in aws.commands[0]


def test_remote_failure_exposes_full_stderr(repo):
    aws = FakeAws(
        {
            "Status": "Failed",
            "CommandId": "cmd-123",
            "StandardErrorContent": "line one\nline two\nE: broken package\n",
        }
    )
    adapter = SsmRemoteAdapter(make_ctx(repo), aws=aws, instance_id="i-123")
    with pytest.raises(LittleOSError) as caught:
        adapter.deploy_runner("false")
    exc = caught.value
    assert "cmd-123" in exc.message
    assert "E: broken package" in exc.message
    assert "line one" in exc.details["stderr_tail"]
    assert exc.details["command_id"] == "cmd-123"
