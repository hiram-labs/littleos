"""Layered JSON configuration loading and validation."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jsonschema

from .errors import LittleOSError
from .logging import redact
from .paths import config_dir, contracts_dir, repo_root

LAYER_DEFAULTS = "defaults"
LAYER_PROJECT = "project"
LAYER_PROFILE = "profile"
LAYER_ENV = "environment"
LAYER_CLI = "cli"


@dataclass
class Config:
    root: Path
    effective: dict[str, Any]
    provenance: dict[str, str]
    layers: list[str] = field(default_factory=list)
    config_path: Path | None = None
    profile_name: str = "development"
    device_profile_path: Path | None = None
    device_profile: dict[str, Any] | None = None

    def get(self, path: str, default: Any = None) -> Any:
        node: Any = self.effective
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def require(self, path: str) -> Any:
        value = self.get(path)
        if value is None or value == "":
            raise LittleOSError(
                "CONFIG_INCOMPLETE",
                f"required configuration value is missing: {path}",
                next_action=f"set {path} in config/project.json or the selected profile",
            )
        return value

    def hash(self) -> str:
        canonical = json.dumps(self.effective, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def device_profile_hash(self) -> str:
        if self.device_profile is None:
            return "missing"
        canonical = json.dumps(self.device_profile, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def redacted(self) -> dict[str, Any]:
        return redact(copy.deepcopy(self.effective))

    def explain(self, key: str) -> tuple[Any, str | None]:
        value = self.get(key)
        layer = self.provenance.get(key)
        return value, layer


def _read_json(path: Path, code: str = "CONFIG_INVALID") -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        raise LittleOSError(code, f"configuration file not found: {path}") from None
    except json.JSONDecodeError as exc:
        raise LittleOSError(
            "CONFIG_INVALID",
            f"invalid JSON in {path}: {exc.msg} at line {exc.lineno} column {exc.colno}",
        ) from None
    if not isinstance(data, dict):
        raise LittleOSError("CONFIG_INVALID", f"configuration root must be an object: {path}")
    return data


def _deep_merge(
    base: dict[str, Any],
    override: dict[str, Any],
    provenance: dict[str, str],
    layer: str,
    prefix: str = "",
) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value, provenance, layer, path)
        else:
            result[key] = copy.deepcopy(value)
            provenance[path] = layer
            if isinstance(value, list):
                continue
    return result


def _path_exists(data: Any, parts: list[str]) -> bool:
    node = data
    for part in parts:
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


def _parse_env_value(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return raw


def _env_overrides(defaults: dict[str, Any], env: Mapping[str, str]) -> dict[str, Any]:
    overrides: dict[str, Any] = {}
    for name in sorted(env):
        if not name.startswith("LITTLEOS_"):
            continue
        remainder = name[len("LITTLEOS_"):]
        if not remainder:
            continue
        parts = [p.lower() for p in remainder.split("__")]
        if not _path_exists(defaults, parts):
            continue
        value = _parse_env_value(env[name])
        node = overrides
        for part in parts[:-1]:
            node = node.setdefault(part, {})
            if not isinstance(node, dict):
                break
        else:
            node[parts[-1]] = value
    return overrides


def _schema_path(error: jsonschema.ValidationError) -> str:
    parts = [str(p) for p in error.absolute_path]
    return ".".join(parts) if parts else "(root)"


def _short(value: Any) -> str:
    text = json.dumps(value, default=str)
    return text if len(text) <= 120 else text[:117] + "..."


def load_schema(root: Path, name: str) -> dict[str, Any]:
    return _read_json(contracts_dir(root) / name)


def _validate_schema(effective: dict[str, Any], schema: dict[str, Any]) -> None:
    validator = jsonschema.Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(effective), key=lambda e: list(e.absolute_path))
    if not errors:
        return
    error = errors[0]
    path = _schema_path(error)
    if error.validator == "additionalProperties":
        match = re.search(r"'([^']+)' was unexpected", error.message)
        if match:
            path = f"{path}.{match.group(1)}" if path != "(root)" else match.group(1)
    raise LittleOSError(
        "CONFIG_INVALID",
        (
            f"configuration value {path} is invalid: {error.message}; "
            f"got {_short(error.instance)}; expected {_short(error.validator_value)}"
        ),
        next_action=f"correct {path} in the supplying configuration layer",
        details={"path": path, "validator": error.validator},
    )


def _semantic_validate(effective: dict[str, Any]) -> None:
    network = effective.get("cloud", {}).get("network", {})
    if network.get("mode") == "existing" and not effective.get("cloud", {}).get("subnet_id"):
        raise LittleOSError(
            "CONFIG_INCOMPLETE",
            "cloud.subnet_id is required when cloud.network.mode is 'existing'",
            next_action="set cloud.subnet_id to an existing subnet",
        )
    object_lock = effective.get("artifacts", {}).get("object_lock", {})
    if object_lock.get("enabled") and (
        not object_lock.get("mode") or not object_lock.get("retention_days")
    ):
            raise LittleOSError(
                "CONFIG_INCOMPLETE",
                "artifacts.object_lock.mode and retention_days are required when object lock is enabled",
            )
    ccache = effective.get("android", {}).get("ccache", {})
    if ccache.get("enabled") and int(ccache.get("max_size_gb", 0)) <= 0:
        raise LittleOSError(
            "CONFIG_INVALID",
            "android.ccache.max_size_gb must be greater than zero when ccache is enabled",
        )


def load_config(
    *,
    root: Path | None = None,
    config_path: str | Path | None = None,
    profile: str | None = None,
    env: Mapping[str, str] | None = None,
    cli_overrides: dict[str, Any] | None = None,
    validate: bool = True,
) -> Config:
    root = (root or repo_root()).resolve()
    env = os.environ if env is None else env
    defaults_path = config_dir(root) / "default.json"
    defaults = _read_json(defaults_path, code="CONFIG_INCOMPLETE")
    effective = copy.deepcopy(defaults)
    provenance: dict[str, str] = {}
    layers = [LAYER_DEFAULTS]

    explicit_project = config_path is not None
    project_path = Path(config_path).expanduser() if config_path else config_dir(root) / "project.json"
    if not project_path.is_absolute():
        project_path = (root / project_path).resolve()
    if project_path.exists():
        project = _read_json(project_path)
        effective = _deep_merge(effective, project, provenance, LAYER_PROJECT)
        layers.append(LAYER_PROJECT)
    elif explicit_project:
        raise LittleOSError("CONFIG_INVALID", f"configuration file not found: {project_path}")

    selected_profile = profile or effective.get("build", {}).get("profile") or "development"
    profile_path = config_dir(root) / "profiles" / f"{selected_profile}.json"
    if profile_path.exists():
        effective = _deep_merge(
            effective, _read_json(profile_path), provenance, LAYER_PROFILE
        )
        layers.append(f"{LAYER_PROFILE}:{selected_profile}")
    elif profile:
        raise LittleOSError(
            "CONFIG_INVALID",
            f"build profile not found: {selected_profile}",
            next_action=f"create config/profiles/{selected_profile}.json",
        )

    env_layer = _env_overrides(defaults, env)
    if env_layer:
        effective = _deep_merge(effective, env_layer, provenance, LAYER_ENV)
        layers.append(LAYER_ENV)

    if cli_overrides:
        effective = _deep_merge(effective, cli_overrides, provenance, LAYER_CLI)
        layers.append(LAYER_CLI)

    device_name = effective.get("device", {}).get("profile")
    device_path = config_dir(root) / "devices" / f"{device_name}.json" if device_name else None
    device_profile = None
    if device_path is not None and device_path.exists():
        device_profile = _read_json(device_path, code="DEVICE_PROFILE_INCOMPLETE")

    cfg = Config(
        root=root,
        effective=effective,
        provenance=provenance,
        layers=layers,
        config_path=project_path if project_path.exists() else None,
        profile_name=selected_profile,
        device_profile_path=device_path if device_path and device_path.exists() else None,
        device_profile=device_profile,
    )
    if validate:
        _validate_schema(effective, load_schema(root, "project.schema.json"))
        _semantic_validate(effective)
        if device_profile is not None:
            _validate_schema(device_profile, load_schema(root, "device-profile.schema.json"))
    return cfg


def load_device_profile(root: Path, name: str) -> tuple[Path, dict[str, Any]]:
    path = config_dir(root) / "devices" / f"{name}.json"
    if not path.exists():
        raise LittleOSError(
            "DEVICE_PROFILE_INCOMPLETE",
            f"device profile not found: {path}",
            next_action=(
                "create the device profile from config/devices/device.example.json "
                "using verified device-specific facts"
            ),
        )
    data = _read_json(path, code="DEVICE_PROFILE_INCOMPLETE")
    _validate_schema(data, load_schema(root, "device-profile.schema.json"))
    return path, data
