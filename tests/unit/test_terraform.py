from __future__ import annotations

from littleos.cloud.terraform import Terraform
from littleos.executor import CommandResult

from tests.conftest import RecordingExecutor, make_ctx


def test_terraform_argument_construction(repo, tmp_path):
    ctx = make_ctx(repo)
    executor = RecordingExecutor(
        {("terraform", "version"): CommandResult(["terraform", "version"], 0, "Terraform v1.10.5\n")}
    )
    executor.available = {"terraform"}
    tf = Terraform(ctx, tmp_path / "env", executor=executor)
    assert tf.version() == "1.10.5"
    tf.init({"bucket": "state-bucket", "key": "k", "region": "eu-west-2", "encrypt": "true"})
    call = executor.find("terraform", "init")
    assert call is not None
    assert "-backend-config=bucket=state-bucket" in call
    assert "-input=false" in call
    tf.plan(out=tmp_path / "plan.bin")
    plan_call = executor.find("terraform", "plan")
    assert plan_call is not None
    assert f"-out={tmp_path / 'plan.bin'}" in plan_call


def test_terraform_requires_1_10(repo, tmp_path):
    ctx = make_ctx(repo)
    executor = RecordingExecutor(
        {("terraform", "version"): CommandResult(["terraform", "version"], 0, "Terraform v1.5.7\n")}
    )
    executor.available = {"terraform"}
    tf = Terraform(ctx, tmp_path, executor=executor)
    from littleos.errors import LittleOSError

    try:
        tf.require_supported_version()
    except LittleOSError as exc:
        assert exc.code == "HOST_DEPENDENCY_MISSING"
    else:
        raise AssertionError("expected version failure")


def test_command_failure_details_include_output_tail():
    result = CommandResult(["terraform", "plan"], 1)
    result.stderr = "x" * 5000
    details = result.to_dict()
    assert details["returncode"] == 1
    assert str(details["stderr_tail"]).startswith("...\n")
    assert len(str(details["stderr_tail"])) < 4010
