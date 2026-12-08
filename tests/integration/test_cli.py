from __future__ import annotations

import json

from littleos.main import main


def test_init_then_validate_and_plan(repo, monkeypatch, capsys):
    monkeypatch.setenv("LITTLEOS_ROOT", str(repo))
    assert main(["init"]) == 0
    assert (repo / "config" / "project.json").exists()
    assert (repo / "config" / "devices" / "device.json").exists()
    assert main(["config", "validate"]) == 0
    assert main(["status"]) == 0
    capsys.readouterr()
    assert main(["plan", "cloud", "up"]) == 0
    output = capsys.readouterr().out
    assert "cloud up development eu-west-2" in output


def test_build_fails_closed_without_complete_profile(repo, monkeypatch, capsys):
    monkeypatch.setenv("LITTLEOS_ROOT", str(repo))
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["build", "--json"]) == 6
    payload = json.loads(capsys.readouterr().err)
    assert payload["error"]["code"] == "DEVICE_PROFILE_INCOMPLETE"
    assert payload["error"]["state_changed"] is False


def test_destructive_command_requires_confirmation(repo, monkeypatch, capsys):
    monkeypatch.setenv("LITTLEOS_ROOT", str(repo))
    assert main(["init"]) == 0
    capsys.readouterr()
    code = main(["artifacts", "delete", "20260101T000000Z-abcdef12", "--json"])
    assert code == 10
    payload = json.loads(capsys.readouterr().err)
    assert payload["error"]["code"] == "CONFIRMATION_REQUIRED"


def test_install_requires_hashed_lock(repo, monkeypatch, capsys):
    monkeypatch.setenv("LITTLEOS_ROOT", str(repo))
    code = main(["install"])
    assert code == 4
    assert "hashed lockfile" in capsys.readouterr().err


def test_operations_recorded(repo, monkeypatch, capsys):
    monkeypatch.setenv("LITTLEOS_ROOT", str(repo))
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["host", "cleanup", "--cache"]) == 0
    capsys.readouterr()
    assert main(["operations", "list", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["operations"]
    assert payload["operations"][0]["command"] == "host cleanup"
