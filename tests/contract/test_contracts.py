from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
from littleos.main import main

SRC = Path(__file__).resolve().parents[2]


def _schemas() -> list[Path]:
    return sorted((SRC / "contracts").glob("*.schema.json")) + sorted(
        (SRC / "contracts" / "cli-output").glob("*.schema.json")
    )


@pytest.mark.parametrize("path", _schemas(), ids=lambda p: p.name)
def test_schemas_are_valid(path):
    jsonschema.Draft202012Validator.check_schema(json.loads(path.read_text()))


def test_default_config_validates():
    import sys

    sys.path.insert(0, str(SRC / "cli"))
    from littleos.config import load_config

    config = load_config(root=SRC, env={})
    assert config.get("schema_version") == 1


def test_project_example_merges_with_defaults():
    import sys

    sys.path.insert(0, str(SRC / "cli"))
    from littleos.config import load_config

    config = load_config(
        root=SRC,
        config_path=SRC / "config" / "project.example.json",
        env={},
    )
    assert config.get("cloud.instance_type") == "m6i.8xlarge"
    assert config.get("cloud.ami_owner") == "099720109477"


def test_example_device_profile_validates():
    schema = json.loads((SRC / "contracts" / "device-profile.schema.json").read_text())
    profile = json.loads(
        (SRC / "config" / "devices" / "device.example.json").read_text()
    )
    jsonschema.Draft202012Validator(schema).validate(profile)


def test_sparse_device_profile_validates():
    schema = json.loads((SRC / "contracts" / "device-profile.schema.json").read_text())
    profile = {"schema_version": 1, "name": None, "codename": None}
    jsonschema.Draft202012Validator(schema).validate(profile)


def test_openapi_document():
    data = json.loads((SRC / "contracts" / "device-api.openapi.json").read_text())
    assert data["openapi"].startswith("3.")
    assert "/api/v1/health" in data["paths"]
    assert "/api/v1/devices/{serial}/packages/install" in data["paths"]


def test_plan_output_conforms(repo, monkeypatch, capsys):
    monkeypatch.setenv("LITTLEOS_ROOT", str(repo))
    assert main(["plan", "build", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    schema = json.loads(
        (SRC / "contracts" / "cli-output" / "plan.schema.json").read_text()
    )
    jsonschema.Draft202012Validator(schema).validate(payload)


def test_config_show_output_conforms(repo, monkeypatch, capsys):
    monkeypatch.setenv("LITTLEOS_ROOT", str(repo))
    assert main(["config", "show", "--effective", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    schema = json.loads(
        (SRC / "contracts" / "cli-output" / "config-show.schema.json").read_text()
    )
    jsonschema.Draft202012Validator(schema).validate(payload)
