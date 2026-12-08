"""Deterministic names for AWS resources that need no operator input."""
from __future__ import annotations

import re


def _component(value: object, fallback: str, limit: int) -> str:
    text = re.sub(r"[^a-z0-9-]+", "-", str(value or "").lower()).strip("-")
    text = re.sub(r"-+", "-", text)[:limit].strip("-")
    return text or fallback


def artifact_bucket_name(region: str, environment: str, account_id: str) -> str:
    account = _component(account_id, "account", 12)
    zone = _component(region, "region", 14)
    env = _component(environment, "development", 12)
    return f"littleos-artifacts-{account}-{zone}-{env}"


def state_bucket_name(region: str, account_id: str) -> str:
    account = _component(account_id, "account", 12)
    zone = _component(region, "region", 14)
    return f"littleos-tfstate-{account}-{zone}"


def state_key(project: str, environment: str) -> str:
    name = _component(project, "littleos", 20)
    env = _component(environment, "development", 20)
    return f"{name}/{env}/terraform.tfstate"


def default_availability_zone(region: str) -> str:
    return f"{region}a"
