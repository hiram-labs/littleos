from __future__ import annotations

import pytest
from littleos.errors import LittleOSError
from littleos.logging import redact

from tests.conftest import make_config, write_project


def test_defaults_load(repo):
    config = make_config(repo)
    assert config.get("project.name") == "littleos"
    assert config.get("cloud.region") == "eu-west-2"
    assert config.get("cloud.instance_type") == "m6i.8xlarge"
    assert config.get("cloud.ami_owner") == "099720109477"
    assert config.get("cloud.ami_name_filter") == (
        "ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"
    )
    assert config.layers[0] == "defaults"


def test_project_overrides_defaults(repo):
    write_project(repo, {"project": {"timezone": "Europe/London"}})
    config = make_config(repo)
    assert config.get("project.timezone") == "Europe/London"
    assert config.explain("project.timezone")[1] == "project"


def test_profile_layer_and_arrays_replaced(repo):
    write_project(repo, {"host": {"packages": ["only-this"]}})
    config = make_config(repo, profile="production")
    assert config.get("android.build_variant") == "user"
    assert config.get("host.packages") == ["only-this"]
    assert any(layer.startswith("profile:") for layer in config.layers)


def test_environment_overrides_and_cli_wins(repo):
    write_project(repo, {"cloud": {"region": "us-east-1"}})
    config = make_config(
        repo,
        env={"LITTLEOS_CLOUD__REGION": "ap-south-1"},
    )
    assert config.get("cloud.region") == "ap-south-1"
    assert config.explain("cloud.region")[1] == "environment"
    config2 = make_config(
        repo,
        env={"LITTLEOS_CLOUD__REGION": "ap-south-1"},
        cli_overrides={"cloud": {"region": "eu-north-1"}},
    )
    assert config2.get("cloud.region") == "eu-north-1"
    assert config2.explain("cloud.region")[1] == "cli"


def test_null_is_explicit_unset(repo):
    write_project(repo, {"android": {"manifest_branch": "main"}})
    config = make_config(repo)
    assert config.get("android.manifest_branch") == "main"
    write_project(repo, {"android": {"manifest_branch": None}})
    config = make_config(repo)
    assert config.get("android.manifest_branch") is None


def test_unknown_key_rejected(repo):
    write_project(repo, {"project": {"mystery": 1}})
    with pytest.raises(LittleOSError) as exc:
        make_config(repo)
    assert exc.value.code == "CONFIG_INVALID"
    assert "project.mystery" in exc.value.message


def test_type_is_not_coerced(repo):
    write_project(repo, {"cloud": {"root_volume_gb": "100"}})
    with pytest.raises(LittleOSError) as exc:
        make_config(repo)
    assert exc.value.code == "CONFIG_INVALID"


def test_environment_unknown_key_ignored(repo):
    config = make_config(repo, env={"LITTLEOS_LOG_LEVEL": "debug"})
    assert "log_level" not in config.effective


def test_redaction():
    data = {"password": "hunter2", "nested": {"token": "abc"}, "name": "keep"}
    assert redact(data) == {
        "password": "***REDACTED***",
        "nested": {"token": "***REDACTED***"},
        "name": "keep",
    }


def test_device_profile_loaded(repo, complete_device):
    config = make_config(repo)
    assert config.device_profile is not None
    assert config.device_profile["codename"] == "testdevice"
    assert config.device_profile_hash() != "missing"
